"""The nine-stage v2.1 execution pipeline (Native Passthrough mode).

Stages, in order, for every ``tools/call``:

1. Pin      registry + DriftWatch: quarantined or unknown tools never dispatch
2. Dedup    ledger reservation: in-flight retries and post-commit repeats (R2-R4 only)
3. Handles  vault: any handle not issued to this session is ``UNKNOWN_HANDLE``
4. Policy   pure PolicyPort over handles, taint, binding, and egress
5. Approval REQUIRE_APPROVAL waits on an injected resolver, bound to the canonical hash
6. Snapshot R2 only: pre-state captured before any dispatch
7. Dispatch durable DISPATCHED, hydrate the exact bytes, one downstream call, no retry
8. Outcome  ledger outcome plus post-state checksum
9. Publish  escape, cloak, taint the session, attach any pending rollback notice
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import quote, unquote
from uuid import uuid4

from cloakroom.cloak import WITHHELD_BLOCK_TEXT, CloakEngine
from cloakroom.configuration.models import TimeoutProfile
from cloakroom.contracts import Withheld
from cloakroom.errors import (
    DispatcherError,
    ErrorCode,
    LedgerError,
    PolicyError,
    RegistryError,
    SnapshotError,
    VaultError,
)
from cloakroom.gateway.client_pool import DownstreamError, UncertainOutcomeError
from cloakroom.gateway.protocol import GATEWAY_ERROR, INVALID_PARAMS, ProtocolError, RequestContext
from cloakroom.gateway.protocol import Session as GatewaySession
from cloakroom.policy.egress import extract_destinations
from cloakroom.policy.taint import TaintTracker
from cloakroom.ports import (
    ApprovalChallenge,
    ApprovalDecision,
    CanonicalPayload,
    DispatcherPort,
    DispatchOutcome,
    DispatchRequest,
    HydratedPreview,
    HydratorPort,
    Integrity,
    LedgerPort,
    PinStatus,
    PolicyAction,
    PolicyPort,
    PreparedCall,
    RegistryPort,
    ReservationStatus,
    RestrictedHydrationPort,
    ReversibilityClass,
    SnapshotPort,
    SnapshotReceipt,
    SnapshotTarget,
    TaintSource,
    ToolBinding,
    ToolRequest,
    VaultPort,
    WalEntry,
    WalStatus,
)
from cloakroom.ports.execution import SnapshotAuthorization

_HANDLE = re.compile(r"\[[A-Z_]+_[0-9]+\]")
_SERVER_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
RESOURCE_PREFIX = "cloak://res/"
DIFF_URI = re.compile(r"cloak://tx/([0-9a-f]{32})/diff")

META_TOOLS: tuple[dict[str, Any], ...] = (
    {
        "name": "tx_begin",
        "description": "Start a new transaction group for later undo. Taint is not reset.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "tx_undo",
        "description": "Undo the committed local file and database writes of a transaction.",
        "inputSchema": {
            "type": "object",
            "properties": {"tx_id": {"type": "string"}},
            "additionalProperties": False,
        },
    },
    {
        "name": "inspect_status",
        "description": "Report the status of an earlier call or approval by id.",
        "inputSchema": {
            "type": "object",
            "properties": {"id": {"type": "string"}},
            "required": ["id"],
            "additionalProperties": False,
        },
    },
)


class ApprovalResolver(Protocol):
    """The local review channel (Control Room). It never sees raw arguments, only a preview."""

    async def await_decision(
        self, challenge: ApprovalChallenge, preview: HydratedPreview, wait_seconds: float
    ) -> ApprovalDecision | None:
        """Return the operator's decision, or None if none arrived within ``wait_seconds``."""
        ...


class InMemoryApprovals:
    """Deterministic resolver for tests and headless runs; a human channel replaces it."""

    def __init__(self, approver: str = "local_user") -> None:
        self.approver = approver
        self.challenges: dict[str, tuple[ApprovalChallenge, HydratedPreview]] = {}
        self._decisions: dict[str, bool] = {}

    def approve(self, entry_id: str) -> None:
        self._decisions[entry_id] = True

    def deny(self, entry_id: str) -> None:
        self._decisions[entry_id] = False

    async def await_decision(
        self, challenge: ApprovalChallenge, preview: HydratedPreview, wait_seconds: float
    ) -> ApprovalDecision | None:
        entry_id = challenge.call.entry_id
        self.challenges[entry_id] = (challenge, preview)
        verdict = self._decisions.get(entry_id)
        if verdict is None:
            return None
        return ApprovalDecision(
            entry_id, challenge.call.hydrated_payload_hash, self.approver, verdict
        )


@dataclass(frozen=True, slots=True)
class PipelineConfig:
    """Deadlines and the filesystem roots that relative snapshot locators resolve under."""

    timeouts: TimeoutProfile = field(default_factory=TimeoutProfile)
    snapshot_roots: Mapping[str, Path] = field(default_factory=dict)


@dataclass(slots=True)
class _Tool:
    definition: dict[str, Any]
    schema_hash: str
    quarantined: bool


@dataclass(slots=True)
class _Pending:
    request_id: str | int
    prepared: PreparedCall
    challenge: ApprovalChallenge
    preview: HydratedPreview


@dataclass(eq=False)
class _SessionState:
    taint: TaintTracker = field(default_factory=TaintTracker)
    tx_id: str = field(default_factory=lambda: uuid4().hex)
    notices: list[str] = field(default_factory=list)
    diffs: dict[str, str] = field(default_factory=dict)
    pending: dict[str, _Pending] = field(default_factory=dict)
    status: dict[str, str] = field(default_factory=dict)


def _blocked(code: ErrorCode, message: str) -> ProtocolError:
    return ProtocolError(GATEWAY_ERROR, message, code)


def _tool_error(code: str, message: str, **extra: str) -> dict[str, Any]:
    """A tool-level failure the host model can read, with machine-readable detail."""
    return {
        "content": [{"type": "text", "text": f"{code}: {message}"}],
        "isError": True,
        "structuredContent": {"code": code, **extra},
    }


def _text_result(text: str, **structured: str) -> dict[str, Any]:
    result: dict[str, Any] = {"content": [{"type": "text", "text": text}], "isError": False}
    if structured:
        result["structuredContent"] = dict(structured)
    return result


def _handle_tokens(value: object) -> list[str]:
    found: dict[str, None] = {}

    def walk(node: object) -> None:
        if type(node) is str:
            for token in _HANDLE.findall(node):
                found[token] = None
        elif type(node) is list:
            for item in node:
                walk(item)
        elif type(node) is dict:
            for key, item in node.items():
                walk(key)
                walk(item)

    walk(value)
    return list(found)


def _map_strings(node: object, transform: Callable[[str], str]) -> object:
    if type(node) is str:
        return transform(node)
    if type(node) is list:
        return [_map_strings(item, transform) for item in node]
    if type(node) is dict:
        return {key: _map_strings(item, transform) for key, item in node.items()}
    return node


class Pipeline:
    """Composition root implementing the gateway's ``PipelineHandler`` over injected ports."""

    def __init__(
        self,
        *,
        servers: tuple[str, ...],
        registry: RegistryPort,
        policy: PolicyPort,
        ledger: LedgerPort,
        snapshots: SnapshotPort,
        vault: VaultPort,
        restricted: RestrictedHydrationPort,
        hydrator: HydratorPort,
        dispatcher: DispatcherPort,
        cloak: CloakEngine,
        approvals: ApprovalResolver,
        config: PipelineConfig | None = None,
    ) -> None:
        if any(_SERVER_ID.fullmatch(server) is None for server in servers):
            raise ValueError("server ids may use letters, digits, '_' and '-' only")
        self._servers = servers
        self._registry = registry
        self._policy = policy
        self._ledger = ledger
        self._snapshots = snapshots
        self._vault = vault
        self._restricted = restricted
        self._hydrator = hydrator
        self._dispatcher = dispatcher
        self._cloak = cloak
        self._approvals = approvals
        self._config = config or PipelineConfig()
        self._tools: dict[tuple[str, str], _Tool] = {}
        self._listed: set[str] = set()
        self._sessions: dict[str, _SessionState] = {}

    # -- lifecycle ------------------------------------------------------------------------------

    def start(self) -> list[WalEntry]:
        """Recover after a crash: DISPATCHED becomes UNCERTAIN and nothing is resent."""
        return self._ledger.recover_on_startup()

    def invalidate_tools(self, server_id: str) -> None:
        """Forget a server's tool list so the next use re-verifies every pin."""
        self._listed.discard(server_id)
        for key in [key for key in self._tools if key[0] == server_id]:
            del self._tools[key]

    async def session_closed(self, session_id: str) -> None:
        self._sessions.pop(session_id, None)

    async def on_notification(
        self, session: GatewaySession, method: str, params: Mapping[str, Any]
    ) -> None:
        return None

    def _state(self, session_id: str) -> _SessionState:
        return self._sessions.setdefault(session_id, _SessionState())

    # -- stage 1: tool discovery and pinning ----------------------------------------------------

    async def _refresh(self, server_id: str) -> None:
        if server_id in self._listed:
            return
        try:
            listed = await self._dispatcher.list_tools(server_id)
        except DispatcherError:
            raise _blocked(ErrorCode.CLOAKED_ERROR, "Downstream server unavailable.") from None
        for tool in listed:
            name = tool["name"]
            schema = tool.get("inputSchema")
            schema = schema if type(schema) is dict else {}
            description = tool.get("description")
            description = description if type(description) is str else ""
            try:
                verdict = self._registry.verify_pin(server_id, name, schema, description)
                quarantined = verdict.status is PinStatus.QUARANTINED_SCHEMA_DRIFT
                digest = verdict.structural_schema_hash
            except RegistryError:
                quarantined, digest = True, ""
            if len(digest) != 64:
                digest = sha256(
                    json.dumps(schema, sort_keys=True, separators=(",", ":")).encode()
                ).hexdigest()
            self._tools[(server_id, name)] = _Tool(dict(tool), digest, quarantined)
        self._listed.add(server_id)

    async def list_tools(self, ctx: RequestContext) -> dict[str, Any]:
        tools: list[dict[str, Any]] = []
        for server_id in self._servers:
            try:
                await self._refresh(server_id)
            except ProtocolError:
                continue  # an unreachable server contributes nothing
            for (server, name), tool in sorted(self._tools.items()):
                if server == server_id and not tool.quarantined:
                    tools.append({**tool.definition, "name": f"{server}.{name}"})
        return {"tools": [*tools, *META_TOOLS]}

    # -- tools/call -----------------------------------------------------------------------------

    async def call_tool(
        self, ctx: RequestContext, name: str, arguments: CanonicalPayload
    ) -> dict[str, Any]:
        state = self._state(ctx.session_id)
        # A notice queued by this very call (tx_undo) waits for the next response.
        due, state.notices = state.notices, []
        try:
            if name in {tool["name"] for tool in META_TOOLS}:
                result = await self._meta(ctx, state, name, arguments)
            else:
                result = await self._invoke(ctx, state, name, arguments)
        except BaseException:
            state.notices = [*due, *state.notices]  # an error response does not consume it
            raise
        if due and type(result.get("content")) is list:
            result["content"] = [{"type": "text", "text": "\n".join(due)}, *result["content"]]
        elif due:
            state.notices = [*due, *state.notices]
        return result

    async def _invoke(
        self, ctx: RequestContext, state: _SessionState, name: str, arguments: CanonicalPayload
    ) -> dict[str, Any]:
        server_id, _, tool_name = name.partition(".")
        if server_id not in self._servers or not tool_name:
            raise ProtocolError(INVALID_PARAMS, "Unknown tool.")
        await self._refresh(server_id)
        tool = self._tools.get((server_id, tool_name))
        if tool is None:
            raise ProtocolError(INVALID_PARAMS, "Unknown tool.")
        if tool.quarantined:
            raise _blocked(
                ErrorCode.QUARANTINED_SCHEMA_DRIFT, "Tool definition changed; quarantined."
            )
        try:
            binding = self._registry.get_binding(server_id, tool_name)
        except RegistryError:
            raise _blocked(ErrorCode.POLICY_BLOCKED, "Tool is not bound.") from None

        request = ToolRequest(
            ctx.session_id,
            ctx.request_id,
            state.tx_id,
            server_id,
            tool_name,
            tool.schema_hash,
            binding.pin_sha256,
            binding.r_class,
            binding.sink_class,
            arguments,
        )
        # Stage 2: dedup.
        try:
            reservation = self._ledger.reserve_request(request)
        except LedgerError:
            raise _blocked(
                ErrorCode.UNCERTAIN_OUTCOME, "An identical action is unresolved."
            ) from None
        entry_id = reservation.entry_id
        if reservation.status is ReservationStatus.DUPLICATE:
            raise ProtocolError(
                GATEWAY_ERROR,
                "Identical action already committed.",
                ErrorCode.DUPLICATE_OF_RECEIPT,
            )
        if reservation.status is ReservationStatus.EXISTING:
            existing = self._ledger.check_inflight_retry(ctx.session_id, ctx.request_id)
            if existing is None or existing.status in (WalStatus.DISPATCHED, WalStatus.UNCERTAIN):
                raise _blocked(ErrorCode.UNCERTAIN_OUTCOME, "The action is already in flight.")
            if existing.status is not WalStatus.RESERVED:
                return await self._resume(ctx, state, binding, entry_id)

        # Stages 3-4: handles, then policy.
        try:
            args = json.loads(arguments.as_bytes())
            handles = tuple(
                self._vault.validate_session_handles(ctx.session_id, _handle_tokens(args))
            )
        except VaultError:
            self._abort(entry_id)
            raise _blocked(ErrorCode.UNKNOWN_HANDLE, "Unknown handle.") from None
        try:
            decision = self._policy.decide(
                handles,
                state.taint.get_active_sources(),
                (),
                binding,
                extract_destinations(args, binding.egress_fields),
                self._ledger.get_trusted_contacts(),
            )
        except (PolicyError, LedgerError):
            self._abort(entry_id)
            raise _blocked(ErrorCode.POLICY_BLOCKED, "Policy could not be evaluated.") from None
        if decision.action is PolicyAction.HARD_DENY:
            self._abort(entry_id)
            state.status[entry_id] = "DENIED"
            raise _blocked(ErrorCode.POLICY_BLOCKED, "Blocked by policy.")
        try:
            prepared = self._restricted.prepare(
                request, entry_id=entry_id, policy_action=decision.action
            )
        except VaultError:
            self._abort(entry_id)
            raise _blocked(ErrorCode.UNKNOWN_HANDLE, "Unknown handle.") from None

        # Stage 5: approval gate.
        if decision.action is PolicyAction.ALLOW:
            self._ledger.record_prepared(prepared)
        else:
            challenge = ApprovalChallenge(
                prepared,
                datetime.now(UTC) + timedelta(seconds=self._config.timeouts.approval_ttl_seconds),
            )
            self._ledger.request_approval(challenge)
            preview = self._restricted.preview(challenge)
            state.pending[entry_id] = _Pending(ctx.request_id, prepared, challenge, preview)
            state.status[entry_id] = "AWAITING_APPROVAL"
            if not await self._approved(state, entry_id):
                return self._pending_result(entry_id)
        return await self._dispatch(ctx, state, binding, request, prepared, entry_id)

    async def _resume(
        self, ctx: RequestContext, state: _SessionState, binding: ToolBinding, entry_id: str
    ) -> dict[str, Any]:
        """A host retry of a call that is waiting for, or already holds, an approval."""
        pending = state.pending.get(entry_id)
        if pending is None:
            raise _blocked(ErrorCode.PENDING_APPROVAL, "Approval is pending; poll inspect_status.")
        if not await self._approved(state, entry_id):
            return self._pending_result(entry_id)
        return await self._dispatch(
            ctx, state, binding, pending.prepared.request, pending.prepared, entry_id
        )

    @staticmethod
    def _pending_result(entry_id: str) -> dict[str, Any]:
        return _tool_error(
            "PENDING_APPROVAL",
            "Waiting for local approval; repeat the call or poll inspect_status.",
            approval_id=entry_id,
        )

    async def _approved(self, state: _SessionState, entry_id: str) -> bool:
        """True once approved; False while pending; raises if denied."""
        pending = state.pending[entry_id]
        current = self._ledger.check_inflight_retry(
            pending.prepared.request.session_id, pending.request_id
        )
        if current is not None and current.status is WalStatus.APPROVED:
            return True
        decision = await self._approvals.await_decision(
            pending.challenge, pending.preview, float(self._config.timeouts.host_wait_seconds)
        )
        if decision is None:
            return False
        try:
            if not pending.challenge.matches(decision):
                raise LedgerError() from None
            resolved = self._ledger.resolve_approval(decision)
        except LedgerError:
            state.pending.pop(entry_id, None)
            state.status[entry_id] = "DENIED"
            raise _blocked(ErrorCode.ACTION_DENIED_BY_USER, "Approval was refused.") from None
        if resolved.status is not WalStatus.APPROVED:
            state.pending.pop(entry_id, None)
            state.status[entry_id] = "DENIED"
            raise _blocked(ErrorCode.ACTION_DENIED_BY_USER, "Action denied by the user.")
        state.status[entry_id] = "APPROVED"
        return True

    def _current_call(self, state: _SessionState, prepared: PreparedCall) -> PreparedCall:
        """Re-prepare an approved call at the current vault revision.

        Other calls may have advanced the vault while the approval waited. The approval is
        bound to the hash of the exact bytes, so an identical re-hydration is rebound; any
        difference means the approved content no longer exists and the approval is void.
        """
        entry_id = prepared.entry_id
        try:
            fresh = self._restricted.prepare(
                prepared.request, entry_id=entry_id, policy_action=prepared.policy_action
            )
            if fresh.vault_revision == prepared.vault_revision:
                return prepared
            if fresh.hydrated_payload_hash != prepared.hydrated_payload_hash:
                raise LedgerError() from None
            self._ledger.rebind_prepared(prepared, fresh)
        except (LedgerError, VaultError):
            state.pending.pop(entry_id, None)
            raise _blocked(
                ErrorCode.ACTION_DENIED_BY_USER, "Approved content changed; approval void."
            ) from None
        return fresh

    def _abort(self, entry_id: str) -> None:
        with suppress(LedgerError):  # past RESERVED: expiry or recovery will close it
            self._ledger.deny_request(entry_id)

    # -- stages 6-9 -----------------------------------------------------------------------------

    def _rooted_target(
        self, permit: SnapshotAuthorization, binding: ToolBinding, resolved: SnapshotTarget
    ) -> SnapshotTarget:
        """Anchor a relative locator under the server's configured root, refusing escapes."""
        locator = resolved.locator_for_snapshot()
        root = self._config.snapshot_roots.get(binding.server_id)
        if root is None:
            raise SnapshotError() from None
        base = root.resolve()
        candidate = (base / locator).resolve()
        if Path(locator).anchor or not candidate.is_relative_to(base):
            raise SnapshotError() from None
        return SnapshotTarget(permit, resolved.kind, str(candidate))

    async def _dispatch(
        self,
        ctx: RequestContext,
        state: _SessionState,
        binding: ToolBinding,
        request: ToolRequest,
        prepared: PreparedCall,
        entry_id: str,
    ) -> dict[str, Any]:
        if prepared.policy_action is PolicyAction.REQUIRE_APPROVAL:
            prepared = self._current_call(state, prepared)
        receipt: SnapshotReceipt | None = None
        target: SnapshotTarget | None = None
        if binding.r_class is ReversibilityClass.R2:  # stage 6
            try:
                permit = self._ledger.authorize_snapshot(prepared)
                resolved = self._restricted.resolve_snapshot_target(permit, binding)
                target = self._rooted_target(permit, binding, resolved)
                receipt = self._snapshots.capture_pre_state(target)
            except (LedgerError, SnapshotError, VaultError):
                self._abort(entry_id)
                raise _blocked(
                    ErrorCode.POLICY_BLOCKED, "Pre-state snapshot unavailable."
                ) from None

        # Stage 7: durable DISPATCHED first, then the one and only downstream call.
        try:
            authorization = self._ledger.authorize_dispatch(DispatchRequest(prepared, receipt))
        except LedgerError:
            state.pending.pop(entry_id, None)
            raise _blocked(
                ErrorCode.ACTION_DENIED_BY_USER, "Approval expired or was consumed."
            ) from None
        state.pending.pop(entry_id, None)
        try:
            payload = self._hydrator.hydrate_verified(authorization)
        except (LedgerError, VaultError):
            self._ledger.record_outcome(DispatchOutcome(entry_id, WalStatus.FAILED))
            raise _blocked(ErrorCode.UNKNOWN_HANDLE, "Arguments could not be verified.") from None
        try:
            raw = await self._dispatcher.call_tool(
                authorization, payload, float(self._config.timeouts.downstream_timeout_seconds)
            )
        except UncertainOutcomeError:
            self._ledger.record_outcome(DispatchOutcome(entry_id, WalStatus.UNCERTAIN))
            state.status[entry_id] = "UNCERTAIN"
            raise _blocked(
                ErrorCode.UNCERTAIN_OUTCOME, "Outcome is uncertain; not retried."
            ) from None
        except DownstreamError as error:
            self._ledger.record_outcome(DispatchOutcome(entry_id, WalStatus.FAILED))
            state.status[entry_id] = "FAILED"
            return self._publish_error(ctx, entry_id, binding, error.payload)
        except DispatcherError:
            self._ledger.record_outcome(DispatchOutcome(entry_id, WalStatus.FAILED))
            state.status[entry_id] = "FAILED"
            raise _blocked(ErrorCode.CLOAKED_ERROR, "Downstream server unavailable.") from None

        # Stage 8: outcome.
        failed = raw.get("isError") is True
        if failed:
            self._ledger.record_outcome(DispatchOutcome(entry_id, WalStatus.FAILED))
            state.status[entry_id] = "FAILED"
        else:
            try:
                post = self._snapshots.compute_post_checksum(target) if target is not None else None
            except SnapshotError:
                self._ledger.record_outcome(DispatchOutcome(entry_id, WalStatus.UNCERTAIN))
                state.status[entry_id] = "UNCERTAIN"
                raise _blocked(
                    ErrorCode.UNCERTAIN_OUTCOME, "Post-state could not be verified."
                ) from None
            self._ledger.record_outcome(DispatchOutcome(entry_id, WalStatus.COMMITTED, post))
            state.status[entry_id] = "COMMITTED"
        return self._publish(ctx, state, entry_id, binding, raw)

    # -- stage 9: escape, cloak, taint ------------------------------------------------------------

    def _publish(
        self,
        ctx: RequestContext,
        state: _SessionState,
        entry_id: str,
        binding: ToolBinding | None,
        raw: dict[str, Any],
        *,
        record: bool = True,
    ) -> dict[str, Any]:
        escaped = _map_strings(raw, self._cloak.escape_untrusted_text)
        published = self._cloak.publish(
            escaped,
            session_id=ctx.session_id,
            origin_entry_id=entry_id,
            integrity=Integrity.UNTRUSTED,
            binding=binding,
        )
        if isinstance(published, Withheld):
            return {
                "content": [{"type": "text", "text": WITHHELD_BLOCK_TEXT}],
                "isError": True,
            }
        if record:
            self._ledger.record_cloaked_result(entry_id, published)
        # Data coming back from reads and resources can carry planted instructions. The fixed
        # confirmation of a local write adds no foreign content, so it does not taint.
        if binding is None or binding.r_class in (ReversibilityClass.R0, ReversibilityClass.R1):
            tool_id = f"{binding.server_id}.{binding.tool_name}" if binding else "cloak.resource"
            state.taint.add_source(
                TaintSource(entry_id, tool_id, Integrity.UNTRUSTED, datetime.now(UTC))
            )
        result: dict[str, Any] = json.loads(published.as_json())
        return result

    def _publish_error(
        self, ctx: RequestContext, entry_id: str, binding: ToolBinding, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """A server's own error text is cloaked like any other untrusted output."""
        published = self._cloak.publish(
            {"error": _map_strings(payload, self._cloak.escape_untrusted_text)},
            session_id=ctx.session_id,
            origin_entry_id=entry_id,
            integrity=Integrity.UNTRUSTED,
            binding=binding,
        )
        text = "Downstream error." if isinstance(published, Withheld) else published.as_json()
        return {
            "content": [{"type": "text", "text": text}],
            "isError": True,
            "structuredContent": {"code": ErrorCode.CLOAKED_ERROR.value},
        }

    # -- meta tools -----------------------------------------------------------------------------

    async def _meta(
        self, ctx: RequestContext, state: _SessionState, name: str, arguments: CanonicalPayload
    ) -> dict[str, Any]:
        args = json.loads(arguments.as_bytes())
        if any(type(value) is not str for value in args.values()):
            raise ProtocolError(INVALID_PARAMS, "Invalid params.")
        if name == "tx_begin":
            state.tx_id = uuid4().hex  # taint is deliberately left untouched
            return _text_result(f"Transaction {state.tx_id} started.", tx_id=state.tx_id)
        if name == "inspect_status":
            identifier = args.get("id", "")
            return _text_result(
                f"{identifier}: {self._status_of(ctx, state, identifier)}",
                id=identifier,
                status=self._status_of(ctx, state, identifier),
            )
        return self._undo(ctx, state, args.get("tx_id") or state.tx_id)

    def _status_of(self, ctx: RequestContext, state: _SessionState, identifier: str) -> str:
        pending = state.pending.get(identifier)
        if pending is not None:
            live = self._ledger.check_inflight_retry(ctx.session_id, pending.request_id)
            if live is not None:
                return live.status.value
        return state.status.get(identifier, "UNKNOWN")

    def _undo(self, ctx: RequestContext, state: _SessionState, tx_id: str) -> dict[str, Any]:
        # History comes from the signed ledger, so it survives a daemon restart. A host may
        # only undo what its own session did; the Control Room gets the unrestricted path.
        entries = [
            entry
            for entry in self._ledger.committed_r2_entries(tx_id)
            if entry.session_id == ctx.session_id
        ]
        if not entries:
            return _text_result(
                f"Nothing to undo in transaction {tx_id}.", status="NOTHING_TO_UNDO"
            )
        report = self._snapshots.verify_and_restore_lifo(entries)
        if report.status == "COMPENSATED":
            for row_id in report.restored_entry_ids:
                self._ledger.record_compensation(row_id, WalStatus.COMPENSATED)
            if report.synthetic_notice and report.restored_entry_ids:
                state.notices.append(report.synthetic_notice)
            return _text_result(
                f"Undid {len(report.restored_entry_ids)} action(s) in transaction {tx_id}.",
                status="COMPENSATED",
            )
        if report.status == "CONFLICT_STALE_STATE":
            # Nothing was written. The entries stay COMMITTED so the undo can be retried.
            state.diffs[tx_id] = report.conflict_diff or ""
            return _tool_error(
                ErrorCode.CONFLICT_STALE_STATE.value,
                "A target changed after the action; nothing was restored.",
                diff=f"cloak://tx/{tx_id}/diff",
            )
        return _tool_error("COMPENSATION_FAILED", "Undo could not be verified; nothing was lost.")

    # -- resources and prompts ------------------------------------------------------------------

    async def list_resources(self, ctx: RequestContext) -> dict[str, Any]:
        return {"resources": []}

    async def read_resource(self, ctx: RequestContext, uri: str) -> dict[str, Any]:
        state = self._state(ctx.session_id)
        origin = f"resource-{uuid4().hex}"
        diff = DIFF_URI.fullmatch(uri)
        if diff is not None:
            text = state.diffs.get(diff.group(1))
            if text is None:
                raise ProtocolError(INVALID_PARAMS, "Unknown resource.")
        elif uri.startswith(RESOURCE_PREFIX):
            server_id, _, encoded = uri.removeprefix(RESOURCE_PREFIX).partition("/")
            if server_id not in self._servers or not encoded:
                raise ProtocolError(INVALID_PARAMS, "Unknown resource.")
            try:
                raw = await self._dispatcher.read_resource(
                    server_id,
                    unquote(encoded),
                    float(self._config.timeouts.downstream_timeout_seconds),
                )
            except DispatcherError:
                raise _blocked(ErrorCode.CLOAKED_ERROR, "Downstream server unavailable.") from None
            return self._publish_resource(ctx, state, origin, {"contents": raw.get("contents", [])})
        else:
            raise ProtocolError(INVALID_PARAMS, "Unknown resource.")
        # The diff holds real file content, so it is cloaked before it can reach the host.
        return self._publish_resource(
            ctx,
            state,
            origin,
            {"contents": [{"uri": uri, "mimeType": "text/plain", "text": text}]},
        )

    def _publish_resource(
        self, ctx: RequestContext, state: _SessionState, origin: str, raw: dict[str, Any]
    ) -> dict[str, Any]:
        result = self._publish(ctx, state, origin, None, raw, record=False)
        if result.get("isError"):
            raise _blocked(ErrorCode.CLOAKED_ERROR, "Resource withheld by the privacy filter.")
        return result

    async def list_prompts(self, ctx: RequestContext) -> dict[str, Any]:
        return {"prompts": []}

    async def get_prompt(
        self, ctx: RequestContext, name: str, arguments: Mapping[str, str]
    ) -> dict[str, Any]:
        raise _blocked(ErrorCode.POLICY_BLOCKED, "Prompts are not exposed.")

    def resource_uri(self, server_id: str, uri: str) -> str:
        """The host-visible URI under which a downstream resource is read."""
        return f"{RESOURCE_PREFIX}{server_id}/{quote(uri, safe='')}"
