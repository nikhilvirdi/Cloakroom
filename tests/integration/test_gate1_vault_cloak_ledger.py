"""Exercise the documents transport and the concrete privacy, vault, and ledger adapters."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import subprocess
import sys
from collections.abc import Iterator
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from importlib import import_module
from pathlib import Path
from uuid import uuid4

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from harness.scripted_host import ScriptedHost

from cloakroom.cloak import CloakEngine
from cloakroom.configuration.models import PrivacyPolicy
from cloakroom.contracts import BlockedRestore, CheckedJson
from cloakroom.errors import (
    DispatcherError,
    LedgerError,
    SnapshotError,
    UnknownHandleError,
    VaultError,
)
from cloakroom.ledger import LedgerStore, signing
from cloakroom.ports import (
    ApprovalChallenge,
    ApprovalDecision,
    CanonicalPayload,
    Confidentiality,
    DispatchAuthorization,
    DispatchOutcome,
    DispatchRequest,
    HydratorPort,
    Integrity,
    LedgerPort,
    PolicyAction,
    RequestId,
    ReservationStatus,
    RestrictedHydrationPort,
    ReversibilityClass,
    SinkClass,
    SnapshotReceipt,
    ToolBinding,
    ToolRequest,
    VaultPort,
    WalStatus,
)
from cloakroom.vault import _keychain, storage
from cloakroom.vault.engine import VaultEngine
from cloakroom.vault.hydrator import Hydrator
from cloakroom.vault.storage import VaultStorage


@pytest.fixture
def profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    monkeypatch.setattr(storage, "_profile_directory", lambda: tmp_path / "vault")
    if sys.platform == "win32":
        prefix = f"cloakroom.test.{uuid4().hex}."
        monkeypatch.setattr(_keychain, "_SERVICE", prefix + "vault")
        monkeypatch.setattr(signing, "_LEDGER_KEYCHAIN_SERVICE", prefix + "ledger")
        monkeypatch.setattr(signing, "_SIGNING_KEY", None)
        credentials = import_module("win32cred")
        try:
            yield tmp_path
        finally:
            for record in credentials.CredEnumerate(prefix + "*", 0):
                credentials.CredDelete(record["TargetName"], record["Type"], 0)
        return

    keys: dict[str, str] = {}

    class Keychain:
        def get_password(self, _service: str, username: str) -> str | None:
            return keys.get(username)

        def set_password(self, _service: str, username: str, password: str) -> None:
            keys[username] = password

        def delete_password(self, _service: str, username: str) -> None:
            del keys[username]

    monkeypatch.setattr(_keychain, "_native_backend", Keychain)
    monkeypatch.setattr(
        signing, "_SIGNING_KEY", Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
    )
    yield tmp_path


def request(
    session: str,
    binding: ToolBinding,
    arguments: CanonicalPayload,
    *,
    req_id: RequestId = 0,
) -> ToolRequest:
    return ToolRequest(
        session,
        req_id,
        "document-transaction",
        binding.server_id,
        binding.tool_name,
        "a" * 64,
        binding.pin_sha256,
        binding.r_class,
        binding.sink_class,
        arguments,
    )


def challenge_for(
    ledger: LedgerPort,
    hydrator: RestrictedHydrationPort,
    call: ToolRequest,
) -> ApprovalChallenge:
    reservation = ledger.reserve_request(call)
    assert reservation.status is ReservationStatus.RESERVED
    prepared = hydrator.prepare(
        call, entry_id=reservation.entry_id, policy_action=PolicyAction.REQUIRE_APPROVAL
    )
    challenge = ApprovalChallenge(prepared, datetime.now(UTC) + timedelta(minutes=5))
    pending = ledger.request_approval(challenge)
    assert pending.hydrated_payload_hash == challenge.call.hydrated_payload_hash
    return challenge


def approve(ledger: LedgerPort, challenge: ApprovalChallenge) -> None:
    decision = ApprovalDecision(
        challenge.call.entry_id, challenge.call.hydrated_payload_hash, "local_user", True
    )
    assert ledger.resolve_approval(decision).status is WalStatus.APPROVED
    with pytest.raises(LedgerError):
        ledger.resolve_approval(decision)


@pytest.mark.asyncio
async def test_documents_publication_approval_and_exact_dispatch(profile: Path) -> None:
    db_path = profile / "ledger.db"
    ledger = LedgerStore(db_path)
    workspace = profile / "documents"
    workspace.mkdir()
    private = "fixture@example.test"
    (workspace / "contact.txt").write_text(private, encoding="utf-8")
    server = Path(__file__).resolve().parents[2] / "packs/paperwork/documents/server.py"
    async with ScriptedHost(sys.executable, str(server), str(workspace)) as host:
        await host.initialize()
        read_binding = ToolBinding(
            "documents", "read_document", ReversibilityClass.R0, SinkClass.LOCAL_CLOSED
        )
        read = request(host.session_id, read_binding, CanonicalPayload({"path": "contact.txt"}))
        # The curated test binding raises the write classification to require approval.
        write_binding = ToolBinding(
            "documents", "write_note", ReversibilityClass.R4, SinkClass.LOCAL_CLOSED
        )
        with VaultStorage.initialize() as active:
            vault = VaultEngine(active)
            vault_port: VaultPort = vault
            restricted: RestrictedHydrationPort = Hydrator(vault, ledger)
            dispatch_hydrator: HydratorPort = Hydrator(vault, ledger)
            engine = CloakEngine(privacy_policy=PrivacyPolicy(), pseudonymiser=vault)

            reservation = ledger.reserve_request(read)
            prepared = restricted.prepare(
                read, entry_id=reservation.entry_id, policy_action=PolicyAction.ALLOW
            )
            ledger.record_prepared(prepared)
            read_dispatch = ledger.authorize_dispatch(DispatchRequest(prepared))
            read_args = read_dispatch.arguments_for_handoff(
                dispatch_hydrator.hydrate_verified(read_dispatch)
            )
            inbound = await host.call_tool("read_document", json.loads(read_args), req_id=0)
            host.assert_success(inbound)
            read_outcome = ledger.record_outcome(
                DispatchOutcome(reservation.entry_id, WalStatus.COMMITTED)
            )
            published = engine.publish(
                inbound,
                session_id=host.session_id,
                origin_entry_id=read_outcome.entry_id,
                binding=read_binding,
            )
            assert isinstance(published, CheckedJson)
            checked = published.as_json()
            assert private not in checked
            token = json.loads(checked)["content"][0]["text"]
            assert token == "[EMAIL_1]"
            (metadata,) = vault_port.validate_session_handles(host.session_id, [token])
            assert metadata.confidentiality is Confidentiality.CONFIDENTIAL
            assert metadata.integrity is Integrity.UNTRUSTED
            assert metadata.origin_entry_id == read_outcome.entry_id
            assert isinstance(vault.restore({"email": token}), BlockedRestore)
            assert ledger.record_cloaked_result(reservation.entry_id, published).jsonrpc_req_id == 0

            write = request(
                host.session_id,
                write_binding,
                CanonicalPayload({"filename": "new.txt", "content": f"Copied {token}"}),
                req_id=2**85,
            )
            challenge = challenge_for(ledger, restricted, write)
            assert ledger.reserve_request(write).status is ReservationStatus.EXISTING
            for invalid in (
                replace(write, session_id="other-session"),
                replace(write, cloaked_args=CanonicalPayload({"content": "[EMAIL_999]"})),
                replace(write, cloaked_args=CanonicalPayload({"content": "[EMAIL_00]"})),
            ):
                with pytest.raises(UnknownHandleError, match=r"^Unknown handle\.$"):
                    restricted.prepare(
                        invalid, entry_id="unused", policy_action=PolicyAction.REQUIRE_APPROVAL
                    )

            expected = CanonicalPayload({"filename": "new.txt", "content": f"Copied {private}"})
            preview = restricted.preview(challenge)
            assert preview.hydrated_payload_hash == expected.sha256
            assert preview.escaped_plain_text.encode("utf-8") == expected.as_bytes()
            assert private not in repr(preview)
            forged = DispatchAuthorization(DispatchRequest(challenge.call))
            with pytest.raises(LedgerError):
                dispatch_hydrator.hydrate_verified(forged)
            with pytest.raises(LedgerError):
                ledger.authorize_dispatch(DispatchRequest(challenge.call))

            approve(ledger, challenge)
            with pytest.raises(LedgerError):
                restricted.preview(challenge)
            tampered = replace(
                challenge.call,
                request=replace(
                    write, cloaked_args=CanonicalPayload({"filename": "unexpected.txt"})
                ),
            )
            with pytest.raises(LedgerError):
                ledger.authorize_dispatch(DispatchRequest(tampered))

            authorization = ledger.authorize_dispatch(DispatchRequest(challenge.call))
            hydrated = dispatch_hydrator.hydrate_verified(authorization)
            assert hydrated.as_bytes() == expected.as_bytes()
            with pytest.raises(DispatcherError):
                authorization.arguments_for_handoff(
                    CanonicalPayload({"filename": "unexpected.txt"})
                )
            wire = authorization.arguments_for_handoff(hydrated)
            with pytest.raises(LedgerError):
                dispatch_hydrator.hydrate_verified(authorization)
            with pytest.raises(DispatcherError):
                authorization.arguments_for_handoff(hydrated)
            with pytest.raises(LedgerError):
                dispatch_hydrator.hydrate_verified(forged)
            with pytest.raises(LedgerError):
                ledger.authorize_dispatch(DispatchRequest(challenge.call))

            assert host.process is not None and host.process.stdin and host.process.stdout
            dispatched = authorization.request.call.request
            host.process.stdin.write(
                b'{"jsonrpc":"2.0","id":'
                + json.dumps(dispatched.request_id).encode()
                + b',"method":"tools/call","params":{"name":'
                + json.dumps(dispatched.tool_name).encode()
                + b',"arguments":'
                + wire
                + b"}}\n"
            )
            await asyncio.wait_for(host.process.stdin.drain(), timeout=5)
            response = json.loads(await asyncio.wait_for(host.process.stdout.readline(), timeout=5))
            assert response["id"] == write.request_id
            host.assert_success(response["result"])
            assert (workspace / "new.txt").read_text(encoding="utf-8") == f"Copied {private}"

            entry_id = challenge.call.entry_id
            outcome = ledger.record_outcome(DispatchOutcome(entry_id, WalStatus.COMMITTED))
            assert type(outcome.jsonrpc_req_id) is int and outcome.jsonrpc_req_id == 2**85
            duplicate = ledger.reserve_request(replace(write, request_id="repeat"))
            assert duplicate.status is ReservationStatus.DUPLICATE
            assert duplicate.entry_id == outcome.entry_id

    if sys.platform == "win32":
        signing._SIGNING_KEY = None  # Reopen using the persisted credential.
    assert LedgerStore(db_path).verify_chain() == (True, None)
    with closing(sqlite3.connect(db_path)) as conn:
        events = conn.execute(
            "SELECT cloaked_args_json, cloaked_result_json FROM wal_entries ORDER BY seq_no"
        ).fetchall()
    assert any(result == checked for _, result in events)
    assert all(
        private not in (args or "") and private not in (result or "") for args, result in events
    )


def test_snapshot_projection_requires_the_pinned_binding_and_current_vault(profile: Path) -> None:
    ledger = LedgerStore(profile / "ledger.db")
    binding = ToolBinding(
        "documents",
        "archive_document",
        ReversibilityClass.R2,
        SinkClass.LOCAL_CLOSED,
        snapshot_kind="fs",
        snapshot_target="$.items[0]['path']",
    )
    with VaultStorage.initialize() as storage_adapter:
        vault = VaultEngine(storage_adapter)
        engine = CloakEngine(privacy_policy=PrivacyPolicy(), pseudonymiser=vault)
        hydrated = Hydrator(vault, ledger)
        path = "case@example.test"
        published = engine.publish(
            {"path": path},
            session_id="snapshot-session",
            origin_entry_id="source",
        )
        assert isinstance(published, CheckedJson)
        token = json.loads(published.as_json())["path"]
        call = request(
            "snapshot-session",
            binding,
            CanonicalPayload({"items": [{"path": token}], "value": "Private context"}),
        )
        challenge = challenge_for(ledger, hydrated, call)
        with pytest.raises(LedgerError):
            ledger.authorize_snapshot(challenge.call)
        approve(ledger, challenge)
        permit = ledger.authorize_snapshot(challenge.call)
        target = hydrated.resolve_snapshot_target(permit, binding)
        assert target.locator_for_snapshot() == path
        assert path not in repr(target)
        with pytest.raises(SnapshotError):
            hydrated.resolve_snapshot_target(permit, replace(binding, snapshot_target="$.value"))

        fake_snapshot = SnapshotReceipt(
            "snapshot-reference",
            "a" * 64,
            "fs",
            challenge.call.entry_id,
            challenge.call.hydrated_payload_hash,
        )
        with pytest.raises(LedgerError):
            ledger.authorize_dispatch(DispatchRequest(challenge.call, fake_snapshot))

        vault.rotate_keys()
        with pytest.raises(VaultError):
            hydrated.resolve_snapshot_target(permit, binding)


def test_lossless_hydration_and_crash_recovery_preserve_the_reserved_call(profile: Path) -> None:
    db_path = profile / "ledger.db"
    ledger = LedgerStore(db_path)
    binding = ToolBinding("documents", "write_note", ReversibilityClass.R4, SinkClass.LOCAL_CLOSED)
    with VaultStorage.initialize() as storage_adapter:
        hydrator = Hydrator(VaultEngine(storage_adapter), ledger)
        call = request(
            "crash-session",
            binding,
            CanonicalPayload(b'{"ratio":1.2345678901234567890123456789,"scale":-0.00e+2}'),
        )
        challenge = challenge_for(ledger, hydrator, call)
        assert (
            hydrator.preview(challenge).escaped_plain_text.encode() == call.cloaked_args.as_bytes()
        )
        approve(ledger, challenge)

    script = """
import os
import sys
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cloakroom.ledger import LedgerStore, signing
from cloakroom.ports import (
    CanonicalPayload, DispatchRequest, PolicyAction, PreparedCall, ReversibilityClass,
    SinkClass, ToolRequest,
)
path, entry_id, generation, revision, digest, pin, service = sys.argv[1:]
if sys.platform == "win32":
    signing._LEDGER_KEYCHAIN_SERVICE = service
else:
    signing._SIGNING_KEY = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
ledger = LedgerStore(Path(path))
args = CanonicalPayload(b'{"ratio":1.2345678901234567890123456789,"scale":-0.00e+2}')
request = ToolRequest(
    "crash-session", 0, "document-transaction", "documents", "write_note",
    "a" * 64, pin, ReversibilityClass.R4, SinkClass.LOCAL_CLOSED, args,
)
call = PreparedCall(entry_id, request, (generation, int(revision)), digest, PolicyAction.REQUIRE_APPROVAL)
ledger.authorize_dispatch(DispatchRequest(call))
os._exit(23)
"""
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            script,
            str(db_path),
            challenge.call.entry_id,
            challenge.call.vault_revision[0],
            str(challenge.call.vault_revision[1]),
            challenge.call.hydrated_payload_hash,
            binding.pin_sha256,
            signing._LEDGER_KEYCHAIN_SERVICE,
        ],
        capture_output=True,
        check=False,
        timeout=15,
    )
    assert completed.returncode == 23, completed.stderr.decode("utf-8", errors="replace")
    restarted = LedgerStore(db_path)
    (recovered,) = restarted.recover_on_startup()
    assert recovered.status is WalStatus.UNCERTAIN
    assert recovered.hydrated_payload_hash == challenge.call.hydrated_payload_hash
    assert restarted.recover_on_startup() == []
    assert restarted.reserve_request(call).status is ReservationStatus.EXISTING
    with pytest.raises(LedgerError):
        restarted.reserve_request(replace(call, request_id=1, idempotency_nonce="new-repeat"))
    with pytest.raises(LedgerError):
        restarted.authorize_dispatch(DispatchRequest(challenge.call))
    assert restarted.verify_chain() == (True, None)
