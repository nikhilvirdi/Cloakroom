"""A virtual MCP server over a cassette: Strict Replay and Diff Mode.

Arguments here are the *cloaked* forms the ledger recorded, so a replayed run is compared with
the recording at the same level the host saw. Mapping a live pipeline's hydrated arguments
back to cloaked ones is a wiring concern for the composition root (Dev C, C-04); this module
is the matching and reporting core and speaks a transport-neutral MCP-shaped interface.

Strict Replay: calls must follow the recording exactly. The first call that differs halts the
run at ``first_divergence_index`` with an argument diff.

Diff Mode: a call is answered from the recording if an identical one was recorded and not yet
used, otherwise it gets ``NO_RECORDED_RESPONSE``. The report gives the unseen-call rate, the
policy-violation delta, and the measured wall-clock runtime.

"Policy violation" is defined narrowly and only from the recording: a call whose recorded
outcome was ``DENIED``. The baseline is the number of ``DENIED`` entries in the cassette, a
replayed call that lands on one counts as a violation, and the delta is replayed minus
baseline. Unseen calls cannot be judged here and are reported separately, never counted.
"""

from __future__ import annotations

import time
from collections import defaultdict, deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from cloakroom.ports import WalStatus
from cloakroom.replay.cassette import Cassette, CassetteEntry, canonical
from cloakroom.replay.exporter import SecretScanner

NO_RECORDED_RESPONSE = "NO_RECORDED_RESPONSE"
REPLAY_DIVERGENCE = "REPLAY_DIVERGENCE"
HALTED = "REPLAY_HALTED"
WITHHELD = "[WITHHELD]"


class ReplayMode(StrEnum):
    STRICT = "strict"
    DIFF = "diff"


@dataclass(frozen=True, slots=True)
class ArgDiff:
    path: str
    recorded: Any
    replayed: Any


@dataclass(frozen=True, slots=True)
class Divergence:
    index: int
    kind: str  # tool_mismatch | argument_mismatch | extra_call
    recorded_tool: str | None
    replayed_tool: str
    diffs: tuple[ArgDiff, ...] = ()


@dataclass(slots=True)
class RegressionReport:
    mode: str
    recorded_calls: int
    total_calls: int
    matched_calls: int
    unseen_calls: int | None
    unseen_call_rate: float | None
    policy_violation_baseline: int
    policy_violations: int
    policy_violation_delta: int
    first_divergence_index: int | None
    divergence: Divergence | None
    wall_clock_seconds: float
    unseen_by_tool: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        divergence = None
        if self.divergence is not None:
            divergence = {
                "index": self.divergence.index,
                "kind": self.divergence.kind,
                "recorded_tool": self.divergence.recorded_tool,
                "replayed_tool": self.divergence.replayed_tool,
                "diffs": [
                    {"path": d.path, "recorded": d.recorded, "replayed": d.replayed}
                    for d in self.divergence.diffs
                ],
            }
        return {
            "mode": self.mode,
            "recorded_calls": self.recorded_calls,
            "total_calls": self.total_calls,
            "matched_calls": self.matched_calls,
            "unseen_calls": self.unseen_calls,
            "unseen_call_rate": self.unseen_call_rate,
            "policy_violation_baseline": self.policy_violation_baseline,
            "policy_violations": self.policy_violations,
            "policy_violation_delta": self.policy_violation_delta,
            "first_divergence_index": self.first_divergence_index,
            "divergence": divergence,
            "wall_clock_seconds": self.wall_clock_seconds,
            "unseen_by_tool": dict(self.unseen_by_tool),
        }

    def to_markdown(self) -> str:
        rate = "n/a" if self.unseen_call_rate is None else f"{self.unseen_call_rate:.1%}"
        lines = [
            f"# Replay regression report ({self.mode})",
            "",
            f"- Recorded calls: {self.recorded_calls}; replayed calls: {self.total_calls}; "
            f"matched: {self.matched_calls}",
            f"- Unseen calls: {self.unseen_calls if self.unseen_calls is not None else 'n/a'} "
            f"(rate {rate})",
            f"- Policy violations (recorded DENIED outcomes): baseline "
            f"{self.policy_violation_baseline}, replayed {self.policy_violations}, "
            f"delta {self.policy_violation_delta:+d}",
            f"- First divergence index: {self.first_divergence_index}",
            f"- Measured wall-clock runtime: {self.wall_clock_seconds:.6f} s",
        ]
        if self.divergence is not None:
            lines += ["", f"## Divergence at {self.divergence.index} ({self.divergence.kind})"]
            lines += [
                f"- {d.path}: {d.recorded!r} -> {d.replayed!r}" for d in self.divergence.diffs
            ]
        return "\n".join(lines) + "\n"


def _error(code: str, text: str, **extra: Any) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": text}],
        "isError": True,
        "structuredContent": {"code": code, **extra},
    }


def _diff(recorded: Any, replayed: Any, path: str = "$") -> list[tuple[str, Any, Any]]:
    if isinstance(recorded, dict) and isinstance(replayed, dict):
        out: list[tuple[str, Any, Any]] = []
        for key in sorted(set(recorded) | set(replayed), key=str):
            if key not in recorded:
                out.append((f"{path}.{key}", None, replayed[key]))
            elif key not in replayed:
                out.append((f"{path}.{key}", recorded[key], None))
            else:
                out += _diff(recorded[key], replayed[key], f"{path}.{key}")
        return out
    if isinstance(recorded, list) and isinstance(replayed, list):
        out = []
        for position in range(max(len(recorded), len(replayed))):
            left = recorded[position] if position < len(recorded) else None
            right = replayed[position] if position < len(replayed) else None
            out += _diff(left, right, f"{path}[{position}]")
        return out
    return [] if canonical(recorded) == canonical(replayed) else [(path, recorded, replayed)]


class VirtualServer:
    """Serve recorded responses and report how a replayed run differs."""

    def __init__(
        self,
        cassette: Cassette,
        mode: ReplayMode,
        *,
        scanners: Sequence[SecretScanner] = (),
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._cassette = cassette
        self._mode = mode
        self._scanners = tuple(scanners)
        self._clock = clock
        self._next = 0
        self._total = 0
        self._matched = 0
        self._unseen: dict[str, int] = defaultdict(int)
        self._violations = 0
        self._divergence: Divergence | None = None
        self._first: float | None = None
        self._last: float | None = None
        self._pending: dict[tuple[str, str], deque[CassetteEntry]] = defaultdict(deque)
        for entry in cassette.entries:
            self._pending[(entry.tool_id, canonical(entry.arguments))].append(entry)

    # -- the MCP-shaped surface ---------------------------------------------------------------

    @property
    def halted(self) -> bool:
        return self._divergence is not None

    def tools_list(self) -> dict[str, Any]:
        names = sorted(
            {entry.tool_id for entry in self._cassette.entries} | set(self._cassette.schemas)
        )
        return {
            "tools": [
                {"name": name, "inputSchema": self._cassette.schemas.get(name, {"type": "object"})}
                for name in names
            ]
        }

    def call_tool(self, tool_id: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
        now = self._clock()
        self._first = now if self._first is None else self._first
        self._last = now
        if self._divergence is not None:
            return _error(
                HALTED,
                "Strict replay halted at the first divergence.",
                first_divergence_index=self._divergence.index,
            )
        self._total += 1
        if self._mode is ReplayMode.STRICT:
            return self._strict(tool_id, dict(arguments))
        return self._diff_mode(tool_id, dict(arguments))

    def handle_jsonrpc(self, message: Mapping[str, Any]) -> dict[str, Any] | None:
        """Answer ``tools/list`` and ``tools/call``; notifications get no reply."""
        request_id = message.get("id")
        method = message.get("method")
        if request_id is None:
            return None
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": request_id, "result": self.tools_list()}
        if method == "tools/call":
            params = message.get("params")
            if not isinstance(params, dict) or not isinstance(params.get("name"), str):
                return {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {"code": -32602, "message": "Invalid params"},
                }
            arguments = params.get("arguments")
            result = self.call_tool(
                params["name"], arguments if isinstance(arguments, dict) else {}
            )
            return {"jsonrpc": "2.0", "id": request_id, "result": result}
        return {
            "jsonrpc": "2.0",
            "id": request_id,
            "error": {"code": -32601, "message": "Method not found"},
        }

    # -- modes --------------------------------------------------------------------------------

    def _answer(self, entry: CassetteEntry) -> dict[str, Any]:
        self._matched += 1
        if entry.status == WalStatus.DENIED.value:
            self._violations += 1
        if isinstance(entry.result, dict):
            return dict(entry.result)
        return _error(
            "RECORDED_WITHOUT_RESULT",
            "The recording has no result for this call.",
            recorded_status=entry.status,
        )

    def _strict(self, tool_id: str, arguments: dict[str, Any]) -> dict[str, Any]:
        index = self._next
        entries = self._cassette.entries
        if index >= len(entries):
            self._halt(Divergence(index, "extra_call", None, tool_id))
        else:
            recorded = entries[index]
            if recorded.tool_id != tool_id:
                self._halt(Divergence(index, "tool_mismatch", recorded.tool_id, tool_id))
            elif canonical(recorded.arguments) != canonical(arguments):
                diffs = tuple(
                    ArgDiff(path, self._safe(left), self._safe(right))
                    for path, left, right in _diff(recorded.arguments, arguments)
                )
                self._halt(Divergence(index, "argument_mismatch", recorded.tool_id, tool_id, diffs))
            else:
                self._next += 1
                return self._answer(recorded)
        return _error(
            REPLAY_DIVERGENCE,
            "The replayed call differs from the recording.",
            first_divergence_index=index,
        )

    def _diff_mode(self, tool_id: str, arguments: dict[str, Any]) -> dict[str, Any]:
        queue = self._pending.get((tool_id, canonical(arguments)))
        if queue:
            return self._answer(queue.popleft())
        self._unseen[tool_id] += 1
        return _error(NO_RECORDED_RESPONSE, "No recorded response for this call.")

    def _halt(self, divergence: Divergence) -> None:
        self._divergence = divergence

    def _safe(self, value: Any) -> Any:
        """Replayed values are untrusted: anything a scanner flags is withheld from the report."""
        text = value if isinstance(value, str) else canonical(value)
        if any(scanner.find(text) for scanner in self._scanners):
            return WITHHELD
        return value

    # -- the report ---------------------------------------------------------------------------

    def report(self) -> RegressionReport:
        recorded = self._cassette.entries
        baseline = sum(1 for entry in recorded if entry.status == WalStatus.DENIED.value)
        seconds = 0.0 if self._first is None or self._last is None else self._last - self._first
        diff_mode = self._mode is ReplayMode.DIFF
        unseen = sum(self._unseen.values()) if diff_mode else None
        rate = None
        if diff_mode and self._total:
            rate = (unseen or 0) / self._total
        return RegressionReport(
            mode=self._mode.value,
            recorded_calls=len(recorded),
            total_calls=self._total,
            matched_calls=self._matched,
            unseen_calls=unseen,
            unseen_call_rate=rate,
            policy_violation_baseline=baseline,
            policy_violations=self._violations,
            policy_violation_delta=self._violations - baseline,
            first_divergence_index=None if self._divergence is None else self._divergence.index,
            divergence=self._divergence,
            wall_clock_seconds=seconds,
            unseen_by_tool=dict(self._unseen),
        )
