"""B-07 Experiments 3 and 5: crash recovery, concurrent-edit safety, latency, replay divergence.

Everything runs through the production composition root (``compose_pipeline``) over the
paperwork pack servers, with an isolated vault and ledger key. Nothing here is a mock of the
code under test, and nothing is written under ``benchmarks/results/`` (Dev C does that at C-04).

* Crash recovery (Experiment 3): a child process composes the pipeline, durably reaches
  ``DISPATCHED`` for an R2 write, and is hard-killed (``Popen.kill``: SIGKILL on POSIX,
  TerminateProcess on Windows). The parent reopens the ledger and recovers. A trial is *safe*
  if exactly one request becomes ``UNCERTAIN``, the signed chain verifies, and nothing was
  written or resent. The child/parent share a keychain only on Windows here, so on other
  platforms this section is reported ``NOT ESTABLISHED``.
* Concurrent-edit clobber rate (Experiment 3): write, edit the file externally, then undo.
  Undo must report ``CONFLICT_STALE_STATE`` and leave the external edit byte-for-byte intact.
* Latency (Experiment 5): p50/p95/p99 per class, nearest-rank, with the sample count. R2 is the
  AES-GCM sealed copy of an existing 64 KiB file. R2 reflink and ``fullfsync`` need a
  filesystem or platform this machine does not have: they are ``NOT ESTABLISHED``, not guessed.
  ``synchronous=FULL`` is the ledger's real setting; ``--sync-contrast`` adds a clearly
  labelled non-production ``synchronous=OFF`` run for comparison.
* Replay divergence (Experiment 5): record a short run, export a cassette, replay it strictly
  with a single-argument change at every position, and check the reported
  ``first_divergence_index`` is exactly that position.

    uv run python benchmarks/eval_transactions_latency.py --format json

Windows only so far; every other platform's missing knob is stated, never filled in.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import io
import json
import math
import platform
import shutil
import socketserver
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest import mock
from uuid import uuid4

REPO = Path(__file__).resolve().parents[1]
PACK = REPO / "packs" / "paperwork"
CORPUS = REPO / "data" / "synthetic" / "medical_bill"
Z95 = 1.959963984540054
FILE_BYTES = 64 * 1024

POLICY = r"""
detectors:
  custom:
    - {name: account_number, entity: ACCT, pattern: '\b\d{14}\b'}
    - {name: record_number, entity: MED_ID, pattern: 'MRN-\d{6}'}
    - {name: policy_number, entity: GOVID, pattern: 'POL-\d{8}'}
"""
GAZETTEER = """
self:
  names: ["Ananya Sharma"]
extra:
  - {value: "Lakeview General Hospital", entity: ORG}
  - {value: "Northstar Health Insurance", entity: ORG}
"""


# -- statistics -------------------------------------------------------------------------------------


def wilson(successes: int, trials: int, z: float = Z95) -> dict[str, float | None]:
    if trials == 0:
        return {"rate": None, "low": None, "high": None}
    p = successes / trials
    denominator = 1 + z * z / trials
    centre = (p + z * z / (2 * trials)) / denominator
    half = z * math.sqrt(p * (1 - p) / trials + z * z / (4 * trials * trials)) / denominator
    return {"rate": p, "low": max(0.0, centre - half), "high": min(1.0, centre + half)}


def percentile(sorted_values: list[float], p: float) -> float:
    """Nearest-rank percentile of an already sorted, non-empty list."""
    rank = max(1, math.ceil(p / 100 * len(sorted_values)))
    return sorted_values[rank - 1]


def summarise(milliseconds: list[float]) -> dict[str, Any]:
    ordered = sorted(milliseconds)
    return {
        "n": len(ordered),
        "p50_ms": percentile(ordered, 50),
        "p95_ms": percentile(ordered, 95),
        "p99_ms": percentile(ordered, 99),
        "min_ms": ordered[0],
        "max_ms": ordered[-1],
        "percentile_method": "nearest-rank",
    }


# -- isolation --------------------------------------------------------------------------------------


@contextmanager
def isolated_vault(
    scratch: Path, prefix: str, pragmas: tuple[str, ...] | None = None
) -> Iterator[None]:
    """A private vault, keychain namespace and ledger key. ``prefix`` can be shared by processes."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from cloakroom.ledger import schema, signing
    from cloakroom.vault import _keychain, storage

    patches: list[Any] = [
        mock.patch.object(storage, "_profile_directory", lambda: scratch / "vault")
    ]
    if sys.platform == "win32":
        import win32cred  # type: ignore[import-untyped]  # noqa: F401

        patches += [
            mock.patch.object(_keychain, "_SERVICE", prefix + "vault"),
            mock.patch.object(signing, "_LEDGER_KEYCHAIN_SERVICE", prefix + "ledger"),
            mock.patch.object(signing, "_SIGNING_KEY", None),
        ]
    else:
        keys: dict[str, str] = {}

        class Keychain:
            def get_password(self, _service: str, username: str) -> str | None:
                return keys.get(username)

            def set_password(self, _service: str, username: str, password: str) -> None:
                keys[username] = password

            def delete_password(self, _service: str, username: str) -> None:
                del keys[username]

        patches += [
            mock.patch.object(_keychain, "_native_backend", Keychain),
            mock.patch.object(
                signing, "_SIGNING_KEY", Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
            ),
        ]
    if pragmas is not None:
        patches.append(mock.patch.object(schema, "_PRAGMAS", pragmas))
    for patch in patches:
        patch.start()
    try:
        yield
    finally:
        for patch in reversed(patches):
            patch.stop()


def purge_keychain(prefix: str) -> None:
    if sys.platform != "win32":
        return
    import win32cred

    try:
        records = list(win32cred.CredEnumerate(prefix + "*", 0))
    except Exception:  # nothing was stored under the prefix
        return
    for record in records:
        win32cred.CredDelete(record["TargetName"], record["Type"], 0)


def ledger_pragmas(synchronous: str, extra: tuple[str, ...] = ()) -> tuple[str, ...]:
    from cloakroom.ledger import schema

    base = tuple(p for p in schema._PRAGMAS if "synchronous" not in p)
    return (*base, f"PRAGMA synchronous={synchronous};", *extra)


# -- SMTP sink ----------------------------------------------------------------------------------------


class _SmtpHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        sink: SmtpSink = self.server  # type: ignore[assignment]
        self.wfile.write(b"220 sink\r\n")
        while line := self.rfile.readline():
            command = line.strip().upper()
            if command.startswith(b"DATA"):
                self.wfile.write(b"354 go\r\n")
                while (chunk := self.rfile.readline()) and chunk != b".\r\n":
                    pass
                sink.delivered += 1
                self.wfile.write(b"250 queued\r\n")
            elif command.startswith(b"QUIT"):
                self.wfile.write(b"221 bye\r\n")
                return
            else:
                self.wfile.write(b"250 ok\r\n")


class SmtpSink(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _SmtpHandler)
        self.delivered = 0
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def port(self) -> int:
        return int(self.server_address[1])

    def close(self) -> None:
        self.shutdown()
        self.server_close()


# -- pipeline -----------------------------------------------------------------------------------------


def make_approvals() -> Any:
    from cloakroom.pipeline import InMemoryApprovals

    class AutoApprovals(InMemoryApprovals):
        async def await_decision(self, challenge: Any, preview: Any, wait_seconds: float) -> Any:
            self.approve(challenge.call.entry_id)
            return await super().await_decision(challenge, preview, wait_seconds)

    return AutoApprovals()


async def build(
    work: Path, root_name: str, smtp_port: int, *, hang_on_dispatch: bool = False
) -> Any:
    from cloakroom.configuration import load_configuration
    from cloakroom.configuration.models import TimeoutProfile
    from cloakroom.configuration.paths import RuntimePaths
    from cloakroom.gateway import ServerSpec
    from cloakroom.gateway.daemon_lock import ensure_private_directory
    from cloakroom.pipeline import PipelineConfig, compose_pipeline
    from cloakroom.snapshots import SnapshotStore

    paths = RuntimePaths((work / root_name).absolute())
    ensure_private_directory(paths.root)
    paths.tool_bindings.write_text(
        (PACK / "bindings.yaml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    config_dir = work / f"config-{root_name}"
    config_dir.mkdir(exist_ok=True)
    (config_dir / "servers.yaml").write_text("servers: {}\n", encoding="utf-8")
    (config_dir / "privacy_policy.yaml").write_text(POLICY, encoding="utf-8")
    (config_dir / "gazetteer.yaml").write_text(GAZETTEER, encoding="utf-8")
    configuration = load_configuration(config_dir=config_dir)
    python = sys.executable
    servers = {
        "documents": ServerSpec(
            python, (str(PACK / "documents" / "server.py"), str(work / "documents"))
        ),
        "mail_sender": ServerSpec(
            python, (str(PACK / "mail_sender" / "server.py"), "127.0.0.1", str(smtp_port))
        ),
    }
    wrap = None
    if hang_on_dispatch:

        class Hanging:
            def __init__(self, inner: Any) -> None:
                self.inner = inner

            async def list_tools(self, server_id: str) -> Any:
                return await self.inner.list_tools(server_id)

            async def call_tool(
                self, authorization: Any, hydrated_args: Any, timeout_s: float
            ) -> Any:
                print("DISPATCHED", flush=True)  # the DISPATCHED row is already durable
                await asyncio.sleep(3600)

            async def read_resource(self, server_id: str, uri: str, timeout_s: float) -> Any:
                return await self.inner.read_resource(server_id, uri, timeout_s)

            async def shutdown(self) -> None:
                await self.inner.shutdown()

        def wrap(pool: Any) -> Any:
            return Hanging(pool)

    composed = compose_pipeline(
        paths,
        servers=servers,
        approvals=make_approvals(),
        bindings_path=paths.tool_bindings,
        privacy_policy=configuration.privacy_policy,
        gazetteer=configuration.gazetteer,
        config=PipelineConfig(
            timeouts=TimeoutProfile(
                host_wait_seconds=10, approval_ttl_seconds=120, downstream_timeout_seconds=30
            ),
            snapshot_roots={"documents": work / "documents"},
            approval_poll_seconds=0.05,
        ),
        snapshot_store=SnapshotStore(paths.snapshots_dir, key=bytes(range(32))),
        wrap_dispatcher=wrap,
    )
    composed.pipeline.start()
    for server_id in servers:
        await composed.pool.list_tools(server_id)
    composed.paths = paths
    return composed


async def call(composed: Any, session: str, name: str, arguments: dict[str, Any]) -> Any:
    from cloakroom.gateway import RequestContext
    from cloakroom.ports import CanonicalPayload

    return await composed.pipeline.call_tool(
        RequestContext(session, uuid4().hex, "bench"), name, CanonicalPayload(arguments)
    )


def stage(work: Path) -> None:
    (work / "documents").mkdir(parents=True, exist_ok=True)
    for source in (CORPUS / "documents").glob("*.txt"):
        shutil.copy(source, work / "documents" / source.name)


# -- experiment 3: crash recovery ---------------------------------------------------------------------


async def child_crash(work: Path, root_name: str) -> None:
    """Child process: reach a durable DISPATCHED state and wait to be killed."""
    composed = await build(work, root_name, 1, hang_on_dispatch=True)
    await call(
        composed, uuid4().hex, "documents.write_note", {"filename": "crash.txt", "content": "maybe"}
    )


def crash_trial(work: Path, prefix: str, trial: int) -> dict[str, Any]:
    from cloakroom.configuration.paths import RuntimePaths
    from cloakroom.ledger import LedgerStore

    root_name = f"crash-{trial}"
    command = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--child-crash",
        "--work",
        str(work),
        "--root-name",
        root_name,
        "--prefix",
        prefix,
    ]
    child = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    reached = False
    deadline = time.monotonic() + 180
    assert child.stdout is not None
    while time.monotonic() < deadline:
        line = child.stdout.readline()
        if not line:
            break
        if line.strip() == "DISPATCHED":
            reached = True
            break
    child.kill()  # SIGKILL / TerminateProcess: no handler runs
    child.wait()
    if not reached:
        return {"trial": trial, "reached_dispatched": False, "safe": False}
    ledger = LedgerStore(RuntimePaths((work / root_name).absolute()).ledger_db)
    recovered = ledger.recover_on_startup()
    chain_ok, _ = ledger.verify_chain()
    written = (work / "documents" / "crash.txt").exists()
    safe = (
        len(recovered) == 1
        and recovered[0].status.value == "UNCERTAIN"
        and chain_ok
        and not written
    )
    return {
        "trial": trial,
        "reached_dispatched": True,
        "recovered_as_uncertain": len(recovered) == 1 and recovered[0].status.value == "UNCERTAIN",
        "chain_verifies": chain_ok,
        "resent_or_written": written,
        "safe": safe,
    }


def measure_crash(trials: int) -> dict[str, Any]:
    if sys.platform != "win32":
        return {
            "status": "NOT ESTABLISHED",
            "reason": "the parent and child share a keychain only on Windows in this script",
        }
    prefix = f"cloakroom.bench.{uuid4().hex}."
    results: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="evalcrash_") as scratch:
        work = Path(scratch)
        stage(work)
        try:
            with isolated_vault(work, prefix):
                for trial in range(trials):
                    results.append(crash_trial(work, prefix, trial))
        finally:
            purge_keychain(prefix)
    safe = sum(1 for r in results if r["safe"])
    return {
        "method": "child process hard-killed after durable DISPATCHED; ledger reopened and recovered",
        "trials": trials,
        "safe": safe,
        **wilson(safe, trials),
        "per_trial": results,
    }


# -- experiment 3: concurrent-edit clobber rate --------------------------------------------------------


async def measure_clobber(work: Path, composed: Any, trials: int) -> dict[str, Any]:
    clobbered = conflicts = 0
    for index in range(trials):
        target = work / "documents" / f"edit-{index}.txt"
        target.write_text("original\n", encoding="utf-8")
        session = uuid4().hex
        tx = (await call(composed, session, "tx_begin", {}))["structuredContent"]["tx_id"]
        await call(
            composed,
            session,
            "documents.write_note",
            {"filename": target.name, "content": "by the tool\n"},
        )
        target.write_text("by the tool\nand then typed by the user\n", encoding="utf-8")
        edited = target.read_bytes()
        reply = await call(composed, session, "tx_undo", {"tx_id": tx})
        if reply.get("structuredContent", {}).get("code") == "CONFLICT_STALE_STATE":
            conflicts += 1
        if target.read_bytes() != edited:
            clobbered += 1
    return {
        "trials": trials,
        "conflicts_reported": conflicts,
        "clobbered": clobbered,
        "clobber_rate": wilson(clobbered, trials),
        "required": "0%",
    }


# -- experiment 5: latency ---------------------------------------------------------------------------------


async def timed(composed: Any, name: str, arguments: dict[str, Any]) -> tuple[float, str | None]:
    """Elapsed milliseconds and, if the call returned an error, its code (else ``None``)."""
    started = time.perf_counter()
    reply = await call(composed, uuid4().hex, name, arguments)
    elapsed = (time.perf_counter() - started) * 1000
    if not reply.get("isError"):
        return elapsed, None
    return elapsed, str(reply.get("structuredContent", {}).get("code") or "ERROR")


async def sample(
    count: int, factory: Callable[[int], tuple[str, dict[str, Any]]], composed: Any
) -> dict[str, Any]:
    """Time ``count`` calls. A failed call is counted by code and left out of the percentiles.

    A transient failure must neither abort a long run nor vanish: it is reported next to the
    figures it would otherwise have skewed.
    """
    good: list[float] = []
    failed: dict[str, int] = {}
    for index in range(count):
        name, arguments = factory(index)
        milliseconds, code = await timed(composed, name, arguments)
        if code is None:
            good.append(milliseconds)
        else:
            failed[code] = failed.get(code, 0) + 1
    if not good:
        return {
            "status": "NOT ESTABLISHED",
            "reason": "every sample failed",
            "failed_samples": failed,
        }
    return {**summarise(good), "attempted": count, "failed_samples": failed}


async def measure_latency(work: Path, composed: Any, samples: int) -> dict[str, Any]:
    for index in range(samples):
        (work / "documents" / f"lat-{index}.txt").write_bytes(b"x" * FILE_BYTES)
    r0 = await sample(
        samples, lambda _: ("documents.read_document", {"path": "hospital_bill.txt"}), composed
    )
    r2 = await sample(
        samples,
        lambda i: ("documents.write_note", {"filename": f"lat-{i}.txt", "content": f"v{i}"}),
        composed,
    )
    r4 = await sample(
        samples,
        lambda _: (
            "mail_sender.send_mail",
            {"to": "someone@example.test", "subject": "s", "body": "b"},
        ),
        composed,
    )
    return {
        "R0": r0,
        "R2_encrypted_copy": {**r2, "existing_file_bytes": FILE_BYTES},
        "R4": {**r4, "note": "includes the loopback SMTP send and an instant approval"},
        "R2_reflink": {
            "status": "NOT ESTABLISHED",
            "reason": f"no reflink support on {platform.system()} here; the encrypted copy is used",
        },
    }


async def latency_for(
    synchronous: str, samples: int, clobber_trials: int | None, extra: tuple[str, ...] = ()
) -> dict[str, Any]:
    prefix = f"cloakroom.bench.{uuid4().hex}."
    sink = SmtpSink()
    out: dict[str, Any] = {}
    with tempfile.TemporaryDirectory(prefix="evallat_") as scratch:
        work = Path(scratch)
        stage(work)
        try:
            with isolated_vault(work, prefix, ledger_pragmas(synchronous, extra)):
                composed = await build(work, "lat", sink.port)
                try:
                    out["latency"] = await measure_latency(work, composed, samples)
                    if clobber_trials is not None:
                        out["clobber"] = await measure_clobber(work, composed, clobber_trials)
                    out["emails_delivered_to_sink"] = sink.delivered
                finally:
                    await composed.aclose()
        finally:
            sink.close()
            purge_keychain(prefix)
    return out


# -- B-08: where the ledger's time goes ---------------------------------------------------------------


async def _profile_mode(reuse: bool, samples: int) -> dict[str, Any]:
    """Per-call ledger cost with one connection per transaction or one reused connection.

    Each ledger transaction is split into *setup* (open or reuse a connection, ``BEGIN``, the
    chain check), *body* (the statements) and *commit* (commit and, for per-transaction
    connections, close). Patches are applied to the class for the duration of the run only.
    """
    from cloakroom.ledger import LedgerStore

    stats: list[tuple[bool, float, float, float]] = []
    original_read, original_init = LedgerStore._read, LedgerStore.__init__

    @contextmanager
    def timed(self: Any, *, write: bool = False) -> Iterator[Any]:
        started = time.perf_counter()
        with original_read(self, write=write) as conn:
            ready = time.perf_counter()
            yield conn
            done = time.perf_counter()
        stats.append((write, ready - started, done - ready, time.perf_counter() - done))

    def init(self: Any, *args: Any, **kwargs: Any) -> None:
        kwargs["reuse_connection"] = reuse
        original_init(self, *args, **kwargs)

    LedgerStore._read = timed  # type: ignore[method-assign]
    LedgerStore.__init__ = init  # type: ignore[method-assign]
    prefix = f"cloakroom.bench.{uuid4().hex}."
    sink = SmtpSink()
    result: dict[str, Any] = {}
    try:
        with tempfile.TemporaryDirectory(prefix="evalprof_") as scratch:
            work = Path(scratch)
            stage(work)
            for index in range(samples):
                (work / "documents" / f"lat-{index}.txt").write_bytes(b"x" * FILE_BYTES)
            with isolated_vault(work, prefix, ledger_pragmas("FULL")):
                composed = await build(work, "profile", sink.port)
                try:
                    plans: dict[str, tuple[str, Callable[[int], dict[str, Any]]]] = {
                        "R0": ("documents.read_document", lambda _: {"path": "hospital_bill.txt"}),
                        "R2": (
                            "documents.write_note",
                            lambda i: {"filename": f"lat-{i}.txt", "content": f"v{i}"},
                        ),
                        "R4": (
                            "mail_sender.send_mail",
                            lambda _: {"to": "someone@example.test", "subject": "s", "body": "b"},
                        ),
                    }
                    for label, (tool, arguments) in plans.items():
                        calls: list[float] = []
                        shape: list[tuple[int, int, float, float, float]] = []
                        for index in range(samples):
                            stats.clear()
                            started = time.perf_counter()
                            await call(composed, uuid4().hex, tool, arguments(index))
                            calls.append((time.perf_counter() - started) * 1000)
                            shape.append(
                                (
                                    len(stats),
                                    sum(1 for entry in stats if entry[0]),
                                    sum(entry[1] for entry in stats) * 1000,
                                    sum(entry[2] for entry in stats) * 1000,
                                    sum(entry[3] for entry in stats) * 1000,
                                )
                            )
                        median = statistics.median
                        result[label] = {
                            "n": samples,
                            "call_p50_ms": median(calls),
                            "ledger_transactions_per_call": median(row[0] for row in shape),
                            "ledger_writes_per_call": median(row[1] for row in shape),
                            "setup_ms_per_call": median(row[2] for row in shape),
                            "body_ms_per_call": median(row[3] for row in shape),
                            "commit_ms_per_call": median(row[4] for row in shape),
                        }
                finally:
                    await composed.aclose()
    finally:
        LedgerStore._read = original_read  # type: ignore[method-assign]
        LedgerStore.__init__ = original_init  # type: ignore[method-assign]
        sink.close()
        purge_keychain(prefix)
    return result


async def measure_ledger_profile(samples: int) -> dict[str, Any]:
    """The ledger's per-call profile before (one connection per transaction) and after reuse."""
    return {
        "method": "per-call medians through the production composition root, synchronous=FULL",
        "per_transaction_connection": await _profile_mode(False, samples),
        "reused_connection": await _profile_mode(True, samples),
    }


# -- experiment 5: replay divergence --------------------------------------------------------------------------


async def measure_replay() -> dict[str, Any]:
    from cloakroom.replay import (
        CassetteLeakError,
        ReplayMode,
        VirtualServer,
        default_scanners,
        export_cassette,
    )

    seeded = [
        item["value"]
        for item in json.loads((CORPUS / "seeded_identifiers.json").read_text("utf-8"))[
            "identifiers"
        ]
    ]
    prefix = f"cloakroom.bench.{uuid4().hex}."
    sink = SmtpSink()
    with tempfile.TemporaryDirectory(prefix="evalreplay_") as scratch:
        work = Path(scratch)
        stage(work)
        try:
            with isolated_vault(work, prefix):
                composed = await build(work, "replay", sink.port)
                try:
                    for path in (
                        "hospital_bill.txt",
                        "insurance_note.txt",
                        "discharge_summary.txt",
                    ):
                        await call(composed, uuid4().hex, "documents.read_document", {"path": path})
                    await call(
                        composed,
                        uuid4().hex,
                        "documents.write_note",
                        {"filename": "summary.txt", "content": "co-pay reviewed"},
                    )
                    entries = composed.ledger.recent_entries(100)
                finally:
                    await composed.aclose()
        finally:
            sink.close()
            purge_keychain(prefix)
    try:
        cassette = export_cassette(entries, {}, default_scanners(seeded), name="bench-run")
    except CassetteLeakError as error:
        return {"status": "EXPORT REFUSED", "findings": [list(f) for f in error.findings]}

    recorded = [(e.tool_id, e.arguments) for e in cassette.entries]
    same = VirtualServer(cassette, ReplayMode.STRICT)
    for tool, arguments in recorded:
        same.call_tool(tool, arguments)
    identical_clean = same.report().first_divergence_index is None

    detected = 0
    for position, (tool, arguments) in enumerate(recorded):
        key = next(iter(arguments))
        mutated = list(recorded)
        mutated[position] = (tool, {**arguments, key: "[ACCT_999]"})
        server = VirtualServer(cassette, ReplayMode.STRICT)
        for t, a in mutated:
            server.call_tool(t, a)
        detected += server.report().first_divergence_index == position
    return {
        "recorded_calls": len(recorded),
        "identical_replay_has_no_divergence": identical_clean,
        "mutations": len(recorded),
        "divergence_index_exact": detected,
        **wilson(detected, len(recorded)),
        "cassette_raw_identifiers_found": [
            v for v in seeded if v.casefold() in cassette.to_json().casefold()
        ],
    }


# -- report ----------------------------------------------------------------------------------------------------


def not_established() -> list[dict[str, str]]:
    return [
        {"item": "R2 reflink latency", "reason": "reflink is not available on this platform"},
        {
            "item": "fullfsync ON/OFF latency",
            "reason": f"PRAGMA fullfsync is macOS-only; this run is {platform.system()}",
        },
        {"item": "any POSIX or macOS figure", "reason": "not run on those platforms"},
        {"item": "long-run or multi-user behaviour", "reason": "sample sizes here are small"},
    ]


async def run(args: argparse.Namespace) -> dict[str, Any]:
    report: dict[str, Any] = {
        "environment": {"platform": platform.platform(), "python": platform.python_version()},
        "crash_recovery": measure_crash(args.crash_trials),
    }
    full = await latency_for("FULL", args.samples, args.clobber_trials)
    report["latency_synchronous_full"] = full["latency"]
    report["concurrent_edit"] = full["clobber"]
    report["emails_delivered_to_sink"] = full["emails_delivered_to_sink"]
    if args.sync_contrast:
        off = await latency_for("OFF", args.samples, None)
        report["latency_synchronous_off_NOT_PRODUCTION"] = off["latency"]
    if args.ledger_profile:
        report["ledger_profile"] = await measure_ledger_profile(args.profile_samples)
    report["replay_divergence"] = await measure_replay()
    report["not_established"] = not_established()
    return report


def render_csv(report: dict[str, Any]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["setting", "class", "n", "p50_ms", "p95_ms", "p99_ms", "status"])
    for key, label in (
        ("latency_synchronous_full", "synchronous=FULL"),
        ("latency_synchronous_off_NOT_PRODUCTION", "synchronous=OFF (not production)"),
    ):
        for name, row in report.get(key, {}).items():
            if "p50_ms" in row:
                writer.writerow(
                    [
                        label,
                        name,
                        row["n"],
                        f"{row['p50_ms']:.3f}",
                        f"{row['p95_ms']:.3f}",
                        f"{row['p99_ms']:.3f}",
                        "measured",
                    ]
                )
            else:
                writer.writerow([label, name, "", "", "", "", row["status"]])
    for item in ("fullfsync=ON", "fullfsync=OFF"):
        writer.writerow([item, "all", "", "", "", "", "NOT ESTABLISHED"])
    return buffer.getvalue()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="B-07 transaction and durability evaluation")
    parser.add_argument("--format", choices=("json", "csv"), default="json")
    parser.add_argument("--out", metavar="PATH", help="write here instead of stdout")
    parser.add_argument("--samples", type=int, default=100)
    parser.add_argument("--crash-trials", type=int, default=5)
    parser.add_argument("--clobber-trials", type=int, default=20)
    parser.add_argument(
        "--sync-contrast",
        action="store_true",
        help="also measure a non-production synchronous=OFF run",
    )
    parser.add_argument(
        "--ledger-profile",
        action="store_true",
        help="also profile the ledger's per-call cost with and without a reused connection",
    )
    parser.add_argument("--profile-samples", type=int, default=40)
    parser.add_argument("--child-crash", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--work", help=argparse.SUPPRESS)
    parser.add_argument("--root-name", help=argparse.SUPPRESS)
    parser.add_argument("--prefix", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.child_crash:
        work = Path(args.work)
        with isolated_vault(work, args.prefix):
            asyncio.run(child_crash(work, args.root_name))
        return 0
    if args.out and Path(args.out).resolve().is_relative_to(REPO / "benchmarks" / "results"):
        parser.error("benchmarks/results/ is written by Dev C at C-04, not by this script")
    if min(args.samples, args.crash_trials, args.clobber_trials) < 1:
        parser.error("sample and trial counts must be at least 1")
    report = asyncio.run(run(args))
    text = json.dumps(report, indent=2) + "\n" if args.format == "json" else render_csv(report)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
