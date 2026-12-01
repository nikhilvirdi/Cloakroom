"""``cloak replay``: export from a real ledger, then strict and diff replay of a second run."""

from __future__ import annotations

import json
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
import yaml
from harness.isolation import isolated_profile

from cloakroom import cli
from cloakroom.configuration import load_configuration
from cloakroom.configuration.models import TimeoutProfile
from cloakroom.configuration.paths import RuntimePaths
from cloakroom.gateway import RequestContext, ServerSpec
from cloakroom.gateway.daemon_lock import ensure_private_directory
from cloakroom.pipeline import InMemoryApprovals, PipelineConfig, compose_pipeline
from cloakroom.ports import CanonicalPayload
from cloakroom.replay import Cassette, CassetteEntry
from cloakroom.snapshots import SnapshotStore

REPO = Path(__file__).resolve().parents[2]
PACK = REPO / "packs" / "paperwork"
CORPUS = REPO / "data" / "synthetic" / "medical_bill"
POLICY = r"""
detectors:
  custom:
    - {name: account_number, entity: ACCT, pattern: '\b\d{14}\b'}
"""
GAZETTEER = """
self:
  names: ["Ananya Sharma"]
"""


@pytest.fixture
def profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    with isolated_profile(tmp_path, monkeypatch) as root:
        yield root


def entry(
    index: int, tool: str, arguments: dict[str, Any], status: str = "COMMITTED"
) -> CassetteEntry:
    return CassetteEntry(
        index,
        index + 1,
        tool,
        status,
        "R0",
        "LOCAL_CLOSED",
        "a" * 64,
        "b" * 64,
        None,
        (),
        arguments,
        {"content": [{"type": "text", "text": f"result {index}"}], "isError": False},
    )


def write_cassette(
    path: Path, calls: list[tuple[str, dict[str, Any]]], *, denied: int = -1
) -> Path:
    entries = tuple(
        entry(i, tool, arguments, "DENIED" if i == denied else "COMMITTED")
        for i, (tool, arguments) in enumerate(calls)
    )
    path.write_text(Cassette("t", {}, entries).to_json(), encoding="utf-8")
    return path


RUN = [
    ("documents.read_document", {"path": "[ACCT_1]"}),
    ("documents.read_document", {"path": "b.txt"}),
    ("documents.write_note", {"filename": "n.txt", "content": "x"}),
]


def run(capsys: pytest.CaptureFixture[str], *arguments: str) -> tuple[int, str, str]:
    code = cli.main(list(arguments))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_strict_replay_of_an_identical_run_is_clean(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    recorded = write_cassette(tmp_path / "a.json", RUN)
    again = write_cassette(tmp_path / "b.json", RUN)
    code, out, _ = run(capsys, "replay", "strict", str(recorded), "--against", str(again), "--json")
    report = json.loads(out)
    assert code == 0 and report["first_divergence_index"] is None
    assert report["matched_calls"] == 3


def test_strict_replay_reports_the_exact_divergence_and_exits_nonzero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    recorded = write_cassette(tmp_path / "a.json", RUN)
    changed = [RUN[0], ("documents.read_document", {"path": "other.txt"}), RUN[2]]
    again = write_cassette(tmp_path / "b.json", changed)
    code, out, _ = run(capsys, "replay", "strict", str(recorded), "--against", str(again), "--json")
    report = json.loads(out)
    assert code == 1 and report["first_divergence_index"] == 1
    assert report["divergence"]["diffs"][0]["path"] == "$.path"
    code, text, _ = run(capsys, "replay", "strict", str(recorded), "--against", str(again))
    assert code == 1 and "First divergence index: 1" in text


def test_diff_replay_flags_unseen_calls_and_a_clean_run_exits_zero(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    recorded = write_cassette(tmp_path / "a.json", RUN)
    clean = write_cassette(tmp_path / "same.json", list(reversed(RUN)))
    code, out, _ = run(capsys, "replay", "diff", str(recorded), "--against", str(clean), "--json")
    assert code == 0 and json.loads(out)["unseen_calls"] == 0

    extra = write_cassette(
        tmp_path / "extra.json", [*RUN, ("mail_sender.send_mail", {"to": "[EMAIL_1]"})]
    )
    code, out, _ = run(capsys, "replay", "diff", str(recorded), "--against", str(extra), "--json")
    report = json.loads(out)
    assert code == 1 and report["unseen_calls"] == 1 and report["unseen_call_rate"] == 0.25
    assert report["unseen_by_tool"] == {"mail_sender.send_mail": 1}


def test_a_replayed_protected_value_is_withheld_from_the_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "config"
    config.mkdir()
    for name, text in (
        ("servers.yaml", "servers: {}\n"),
        ("privacy_policy.yaml", "{}\n"),
        ("gazetteer.yaml", GAZETTEER),
    ):
        (config / name).write_text(text, encoding="utf-8")
    recorded = write_cassette(tmp_path / "a.json", RUN)
    leaky = write_cassette(
        tmp_path / "b.json", [("documents.read_document", {"path": "Ananya Sharma"})]
    )
    code, out, _ = run(
        capsys,
        "replay",
        "strict",
        str(recorded),
        "--against",
        str(leaky),
        "--config-dir",
        str(config),
        "--json",
    )
    assert code == 1 and "Ananya Sharma" not in out and "[WITHHELD]" in out


@pytest.mark.parametrize("content", ["", "not json", '{"format": "other"}'])
def test_an_invalid_cassette_is_refused_without_a_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], content: str
) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text(content, encoding="utf-8")
    good = write_cassette(tmp_path / "a.json", RUN)
    code, out, err = run(capsys, "replay", "diff", str(bad), "--against", str(good))
    assert code == 1 and not out and "not a valid cassette" in err
    code, _, err = run(
        capsys, "replay", "diff", str(tmp_path / "missing.json"), "--against", str(good)
    )
    assert code == 1 and "could not be read" in err


def test_replay_arguments_are_validated(capsys: pytest.CaptureFixture[str]) -> None:
    for arguments in (["replay"], ["replay", "strict", "a.json"], ["replay", "export"]):
        with pytest.raises(SystemExit) as refused:
            cli.main(arguments)
        assert refused.value.code == 2
    capsys.readouterr()


def test_export_from_a_real_ledger_is_cloaked_and_refuses_leaks_and_overwrites(
    profile: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import asyncio

    async def record() -> RuntimePaths:
        paths = RuntimePaths((tmp_path / "cloak").absolute())
        ensure_private_directory(paths.root)
        documents = tmp_path / "documents"
        shutil.copytree(CORPUS / "documents", documents)
        paths.tool_bindings.write_text(
            (PACK / "bindings.yaml").read_text("utf-8"), encoding="utf-8"
        )
        config = tmp_path / "config"
        config.mkdir()
        (config / "servers.yaml").write_text("servers: {}\n", encoding="utf-8")
        (config / "privacy_policy.yaml").write_text(POLICY, encoding="utf-8")
        (config / "gazetteer.yaml").write_text(GAZETTEER, encoding="utf-8")
        configuration = load_configuration(config_dir=config)
        spec = ServerSpec(sys.executable, (str(PACK / "documents" / "server.py"), str(documents)))
        composed = compose_pipeline(
            paths,
            servers={"documents": spec},
            approvals=InMemoryApprovals(),
            bindings_path=paths.tool_bindings,
            privacy_policy=configuration.privacy_policy,
            gazetteer=configuration.gazetteer,
            config=PipelineConfig(
                timeouts=TimeoutProfile(
                    host_wait_seconds=10, approval_ttl_seconds=120, downstream_timeout_seconds=30
                ),
                snapshot_roots={"documents": documents},
            ),
            snapshot_store=SnapshotStore(paths.snapshots_dir, key=bytes(range(32))),
        )
        try:
            composed.pipeline.start()
            await composed.pool.list_tools("documents")
            for name in ("hospital_bill.txt", "insurance_note.txt"):
                ctx = RequestContext(uuid4().hex, uuid4().hex, "t")
                await composed.pipeline.call_tool(
                    ctx, "documents.read_document", CanonicalPayload({"path": name})
                )
        finally:
            await composed.aclose()
        return paths

    paths = asyncio.run(record())
    config = tmp_path / "config"
    out = tmp_path / "run.cassette.json"
    code, text, _ = run(
        capsys,
        "replay",
        "export",
        "--root",
        str(paths.root),
        "--out",
        str(out),
        "--config-dir",
        str(config),
        "--name",
        "bill",
    )
    assert code == 0 and "Wrote 2 cloaked entries" in text
    document = out.read_text(encoding="utf-8")
    for secret in ("50100234567890", "Ananya Sharma", "ananya.sharma@example.test"):
        assert secret not in document, "a cassette is meant to be shared"
    assert Cassette.from_json(document).name == "bill"

    # Replaying the same ledger's cassette against itself is clean.
    code, out_text, _ = run(capsys, "replay", "strict", str(out), "--against", str(out), "--json")
    assert code == 0 and json.loads(out_text)["matched_calls"] == 2

    # Never over an existing file.
    code, _, err = run(capsys, "replay", "export", "--root", str(paths.root), "--out", str(out))
    assert code == 1 and "already exists" in err

    # A value the user protects that survives into the export refuses the whole export.
    (config / "gazetteer.yaml").write_text(
        yaml.safe_dump({"extra": [{"value": "hospital_bill.txt", "entity": "ORG"}]}),
        encoding="utf-8",
    )
    refused = tmp_path / "refused.json"
    code, _, err = run(
        capsys,
        "replay",
        "export",
        "--root",
        str(paths.root),
        "--out",
        str(refused),
        "--config-dir",
        str(config),
    )
    assert code == 1 and "nothing was written" in err and "hospital_bill" not in err
    assert not refused.exists()

    code, _, err = run(
        capsys,
        "replay",
        "export",
        "--root",
        str(tmp_path / "empty"),
        "--out",
        str(tmp_path / "x.json"),
    )
    assert code == 1 and "No ledger" in err


def test_engine_scanner_flags_real_identifiers_and_passes_placeholders() -> None:
    from cloakroom.cloak import Gazetteer as GazetteerMatcher
    from cloakroom.configuration.models import Gazetteer as GazetteerConfig
    from cloakroom.pipeline.replay_support import EngineScanner

    matcher = GazetteerMatcher.from_config(
        GazetteerConfig.model_validate({"self": {"names": ["Ananya Sharma"]}})
    )
    scanner = EngineScanner(matcher)
    assert any("EMAIL" in kind for kind in scanner.find("write to ananya.sharma@example.test"))
    assert scanner.find("PAN ABCDE1234F on file") == ["detector:GOVID"]
    assert scanner.find("call +91 90000 00001") == ["detector:PHONE"]
    assert scanner.find("Ananya Sharma owes money") == ["gazetteer:PERSON"]
    clean = [
        "[ACCT_1] owes [PERSON_2] at [EMAIL_3]",
        '{"path": "hospital_bill.txt", "content": "Total billed Rs 48,500"}',
        "claim CLM-2026-00417 submitted 2026-03-02",
    ]
    for text in clean:
        assert scanner.find(text) == [], text
    assert EngineScanner().find("no gazetteer, no names") == []
