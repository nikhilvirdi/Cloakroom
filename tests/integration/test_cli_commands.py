"""The maintenance and lifecycle subcommands: refusals, the daemon-stopped lock, and exit codes."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path

import pytest
from harness.isolation import isolated_profile

from cloakroom import cli
from cloakroom.configuration.paths import RuntimePaths
from cloakroom.gateway.daemon_lock import DaemonLock, ensure_private_directory
from cloakroom.pipeline.maintenance import (
    MaintenanceError,
    daemon_stopped,
    parse_duration,
    purge_vault,
    rotate_key,
)
from cloakroom.vault.storage import VaultStorage


@pytest.fixture
def profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    with isolated_profile(tmp_path, monkeypatch) as root:
        yield root


@pytest.fixture
def root(profile: Path) -> Path:
    runtime = profile / "cloak"
    ensure_private_directory(runtime)
    return runtime


def run(capsys: pytest.CaptureFixture[str], *arguments: str) -> tuple[int, str, str]:
    code = cli.main(list(arguments))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_serve_requires_stdio_and_prints_no_arguments(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as refused:
        cli.main(["serve"])
    captured = capsys.readouterr()
    assert refused.value.code == 2 and "invalid arguments" in captured.err.lower()
    assert not captured.out


@pytest.mark.parametrize(
    "arguments",
    [("verify",), ("undo", "0" * 32)],
)
def test_ledger_commands_refuse_when_no_ledger_exists(
    capsys: pytest.CaptureFixture[str], root: Path, arguments: tuple[str, ...]
) -> None:
    code, _, err = run(capsys, *arguments, "--root", str(root))
    assert code == 1 and ("No ledger" in err or "could not be read" in err)


@pytest.mark.parametrize("text", ["", "0d", "10", "d", "-3d", "5w", "1.5h"])
def test_durations_are_strict(text: str) -> None:
    with pytest.raises(MaintenanceError):
        parse_duration(text)


def test_duration_units() -> None:
    assert parse_duration("30d").total_seconds() == 30 * 86400
    assert parse_duration("12h").total_seconds() == 12 * 3600


def test_vault_maintenance_refuses_while_cloakd_holds_the_lock(root: Path) -> None:
    paths = RuntimePaths(root)
    lock = DaemonLock(paths.daemon_lock)
    lock.acquire()
    try:
        for attempt in (
            lambda: rotate_key(paths),
            lambda: purge_vault(paths, parse_duration("1d")),
        ):
            with pytest.raises(MaintenanceError) as refused:
                attempt()
            assert "cloakd is running" in refused.value.reason
    finally:
        lock.release()
    with daemon_stopped(paths):  # and the lock is free again afterwards
        pass


def test_destructive_commands_need_a_terminal_or_yes(
    capsys: pytest.CaptureFixture[str], root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("sys.stdin", type("NoTty", (), {"isatty": lambda self: False})())
    code, out, err = run(capsys, "vault", "purge", "--older-than", "30d", "--root", str(root))
    assert code == 1 and "Refusing without --yes" in err and not out
    code, _, err = run(capsys, "key", "rotate", "--retire-placeholders", "--root", str(root))
    assert code == 1 and "Refusing without --yes" in err


def test_key_commands_run_end_to_end_and_never_take_secrets_on_the_command_line(
    capsys: pytest.CaptureFixture[str], root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with VaultStorage.initialize():
        pass
    code, out, _ = run(capsys, "key", "rotate", "--root", str(root))
    assert code == 0 and "rewrapped" in out

    code, out, _ = run(
        capsys, "vault", "purge", "--older-than", "30d", "--yes", "--root", str(root)
    )
    assert code == 0 and "Retired 0 mapping(s)" in out

    answers = iter(["correct horse", "correct horse"])
    monkeypatch.setattr("getpass.getpass", lambda _prompt="": next(answers))
    target = root.parent / "recovery.bin"
    code, out, _ = run(capsys, "key", "export", "--output", str(target), "--root", str(root))
    assert code == 0 and target.is_file() and target.stat().st_size > 0
    assert "correct horse" not in out

    # An existing file is never overwritten, and a mismatched passphrase writes nothing.
    answers = iter(["a", "a"])
    code, _, err = run(capsys, "key", "export", "--output", str(target), "--root", str(root))
    assert code == 1 and "already exists" in err
    answers = iter(["a", "b"])
    other = root.parent / "second.bin"
    code, _, err = run(capsys, "key", "export", "--output", str(other), "--root", str(root))
    assert code == 1 and "differ" in err and not other.exists()


def test_a_second_daemon_exits_with_the_busy_code(
    capsys: pytest.CaptureFixture[str], root: Path, tmp_path: Path
) -> None:
    config = tmp_path / "config"
    config.mkdir()
    for name in ("servers.yaml", "privacy_policy.yaml", "gazetteer.yaml"):
        (config / name).write_text("{}\n", encoding="utf-8")
    lock = DaemonLock(RuntimePaths(root).daemon_lock)
    lock.acquire()
    try:
        code = asyncio.run(_daemon_exit(root, config))
    finally:
        lock.release()
    assert code == cli.EXIT_BUSY


async def _daemon_exit(root: Path, config: Path) -> int:
    return await asyncio.to_thread(
        cli.main,
        ["daemon", "--root", str(root), "--config-dir", str(config), "--no-control-room"],
    )


def _fill_ledger(path: Path, count: int) -> None:
    from uuid import uuid4

    from cloakroom.ledger import LedgerStore

    store = LedgerStore(path)
    for _ in range(count):
        store.append_transition(
            {
                "session_id": "s",
                "tx_id": uuid4().hex,
                "jsonrpc_req_id": str(uuid4()),
                "traceparent": "00-" + uuid4().hex + "-" + uuid4().hex[:16] + "-01",
                "tool_id": "server.tool",
                "structural_schema_hash": "a" * 64,
                "binding_hash": "b" * 64,
                "reversibility_class": "R2",
                "sink_class": "LOCAL_CLOSED",
                "cloaked_args_json": "{}",
                "status": "AWAITING_APPROVAL",
            }
        )
    store.close()


def test_anchor_and_verify_against_anchors_from_the_command_line(
    capsys: pytest.CaptureFixture[str], root: Path, tmp_path: Path
) -> None:
    anchors = tmp_path / "elsewhere" / "anchors.jsonl"
    code, _, err = run(capsys, "anchor", "--anchor-file", str(anchors), "--root", str(root))
    assert code == 1 and "No ledger" in err

    _fill_ledger(RuntimePaths(root).ledger_db, 4)
    code, out, _ = run(capsys, "anchor", "--anchor-file", str(anchors), "--root", str(root))
    assert code == 0 and "entry 4" in out
    code, out, _ = run(capsys, "anchor", "--anchor-file", str(anchors), "--root", str(root))
    assert code == 0 and "Nothing new" in out

    code, out, _ = run(capsys, "verify", "--anchor-file", str(anchors), "--root", str(root))
    assert code == 0 and "1 anchored checkpoint" in out
    code, out, _ = run(capsys, "verify", "--root", str(root))
    assert code == 0 and "anchor" not in out, "without --anchor-file nothing changes"

    lines = anchors.read_text(encoding="utf-8").splitlines()
    anchors.write_text(lines[0].replace('"seq_no":4', '"seq_no":3') + "\n", encoding="utf-8")
    code, _, err = run(capsys, "verify", "--anchor-file", str(anchors), "--root", str(root))
    assert code == 1 and "Anchor check failed" in err


def test_daemon_and_verify_accept_the_anchor_options(capsys: pytest.CaptureFixture[str]) -> None:
    parser = cli._build_parser()
    parsed = parser.parse_args(["daemon", "--anchor-file", "a.jsonl", "--anchor-interval", "60"])
    assert parsed.anchor_file == "a.jsonl" and parsed.anchor_interval == 60.0
    assert parser.parse_args(["verify", "--anchor-file", "a.jsonl"]).anchor_file == "a.jsonl"
    capsys.readouterr()
