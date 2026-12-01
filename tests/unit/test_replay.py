"""B-07: cassette export (zero raw secrets) and Strict / Diff replay."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from cloakroom.ports import ReversibilityClass, SinkClass, WalEntry, WalStatus
from cloakroom.replay import (
    NO_RECORDED_RESPONSE,
    REPLAY_DIVERGENCE,
    Cassette,
    CassetteError,
    CassetteLeakError,
    LiteralScanner,
    ReplayMode,
    VirtualServer,
    canonical,
    default_scanners,
    export_cassette,
    write_cassette,
)

CORPUS = Path(__file__).resolve().parents[2] / "data" / "synthetic" / "medical_bill"
SEEDED = [
    item["value"]
    for item in json.loads((CORPUS / "seeded_identifiers.json").read_text(encoding="utf-8"))[
        "identifiers"
    ]
]
HASH = "a" * 64


def wal(
    seq: int,
    tool: str,
    arguments: dict[str, Any],
    result: dict[str, Any] | None = None,
    status: WalStatus = WalStatus.COMMITTED,
) -> WalEntry:
    return WalEntry(
        seq_no=seq,
        entry_id=f"{seq:032x}",
        session_id="s",
        tx_id="t",
        jsonrpc_req_id=f"r{seq}",
        traceparent="00-x-y-01",
        semantic_dedup_key=None,
        tool_id=tool,
        structural_schema_hash=HASH,
        binding_hash=HASH,
        reversibility_class=ReversibilityClass.R0,
        sink_class=SinkClass.LOCAL_CLOSED,
        taint_sources_in=("inbox.read_message:src",),
        taint_sources_out=(),
        cloaked_args_json=json.dumps(arguments),
        cloaked_result_json=None if result is None else json.dumps(result),
        hydrated_payload_hash=HASH,
        pre_snapshot_ref=None,
        pre_checksum=None,
        post_checksum=None,
        status=status,
        prev_hash=HASH,
        entry_hash=HASH,
        entry_signature=b"sig",
    )


def text_result(text: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": False}


def recorded_run() -> list[WalEntry]:
    return [
        wal(
            1, "documents.read_document", {"path": "hospital_bill.txt"}, text_result("Pay [ACCT_1]")
        ),
        wal(
            2,
            "documents.read_document",
            {"path": "insurance_note.txt"},
            text_result("Note [PERSON_1]"),
        ),
        wal(
            3,
            "documents.write_note",
            {"filename": "n.txt", "content": "owes [ACCT_1]"},
            text_result("ok"),
        ),
        wal(
            4,
            "mail_sender.send_mail",
            {"to": "[EMAIL_1]", "body": "[ACCT_1]"},
            None,
            WalStatus.DENIED,
        ),
    ]


SCHEMAS = {
    "documents.read_document": {"type": "object", "properties": {"path": {"type": "string"}}}
}


def cassette() -> Cassette:
    return export_cassette(recorded_run(), SCHEMAS, default_scanners(SEEDED), name="medical-bill")


# -- export ---------------------------------------------------------------------------------------


def test_export_of_cloaked_entries_contains_none_of_the_seeded_identifiers() -> None:
    text = cassette().to_json()
    for secret in SEEDED:
        assert secret.casefold() not in text.casefold(), "an independent check of the output"
    assert "[ACCT_1]" in text, "handles are what a cassette is made of"


def test_export_is_deterministic_and_round_trips() -> None:
    first, second = cassette().to_json(), cassette().to_json()
    assert first == second
    loaded = Cassette.from_json(first)
    assert loaded.to_json() == first
    assert [e.tool_id for e in loaded.entries] == [e.tool_id for e in cassette().entries]


@pytest.mark.parametrize(
    ("where", "entries", "schemas"),
    [
        ("arguments", [wal(1, "t.a", {"to": "ananya.sharma@example.test"})], {}),
        ("arguments", [wal(1, "t.a", {"note": "Account 50100234567890 is due"})], {}),
        ("result", [wal(1, "t.a", {}, text_result("Ananya Sharma owes money"))], {}),
        ("nested", [wal(1, "t.a", {"a": {"b": ["x", "Lakeview General Hospital"]}})], {}),
        ("schema", [wal(1, "t.a", {})], {"t.a": {"description": "for MRN-204518 only"}}),
    ],
)
def test_any_raw_secret_fails_the_whole_export_without_naming_it(
    where: str, entries: list[WalEntry], schemas: dict[str, Any]
) -> None:
    with pytest.raises(CassetteLeakError) as caught:
        export_cassette(entries, schemas, default_scanners(SEEDED))
    shown = repr(caught.value.findings) + str(caught.value) + caught.value.message
    for secret in SEEDED:
        assert secret.casefold() not in shown.casefold(), where
    assert caught.value.findings, "it says where and what kind"


def test_an_export_needs_at_least_one_scanner() -> None:
    with pytest.raises(ValueError, match="scanner"):
        export_cassette(recorded_run(), {}, ())


def test_write_never_overwrites(tmp_path: Path) -> None:
    target = tmp_path / "run.cassette.json"
    write_cassette(cassette(), target)
    assert Cassette.from_json(target.read_text(encoding="utf-8")).name == "medical-bill"
    with pytest.raises(FileExistsError):
        write_cassette(cassette(), target)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "[]",
        "{}",
        '{"format": "other", "version": 1}',
        '{"format": "cloakroom-cassette", "version": 99, "name": "x", "schemas": {}, "entries": []}',
        '{"format": "cloakroom-cassette", "version": 1, "name": "x", "schemas": {}, "entries": [1]}',
    ],
)
def test_malformed_cassettes_are_refused(text: str) -> None:
    with pytest.raises(CassetteError):
        Cassette.from_json(text)


# -- strict replay ----------------------------------------------------------------------------------


def replay_calls(server: VirtualServer, calls: list[tuple[str, dict[str, Any]]]) -> list[Any]:
    return [server.call_tool(tool, arguments) for tool, arguments in calls]


def recorded_calls() -> list[tuple[str, dict[str, Any]]]:
    return [(e.tool_id, e.arguments) for e in cassette().entries]


def test_strict_replay_of_the_same_run_serves_every_recorded_response() -> None:
    server = VirtualServer(cassette(), ReplayMode.STRICT)
    replies = replay_calls(server, recorded_calls())
    report = server.report()
    assert report.first_divergence_index is None and report.divergence is None
    assert report.matched_calls == report.total_calls == 4
    assert replies[0]["content"][0]["text"] == "Pay [ACCT_1]"


@pytest.mark.parametrize("position", [0, 1, 2, 3])
def test_strict_replay_halts_at_the_exact_first_divergence_with_an_argument_diff(
    position: int,
) -> None:
    calls = recorded_calls()
    tool, arguments = calls[position]
    key = next(iter(arguments))
    calls[position] = (tool, {**arguments, key: "[ACCT_9]"})
    server = VirtualServer(cassette(), ReplayMode.STRICT)

    replies = replay_calls(server, calls)
    report = server.report()
    assert report.first_divergence_index == position
    assert report.divergence is not None and report.divergence.kind == "argument_mismatch"
    assert [d.path for d in report.divergence.diffs] == [f"$.{key}"]
    assert report.divergence.diffs[0].replayed == "[ACCT_9]"
    assert replies[position]["structuredContent"]["code"] == REPLAY_DIVERGENCE
    assert replies[position]["structuredContent"]["first_divergence_index"] == position
    assert report.matched_calls == position, "everything before the divergence matched"
    for later in replies[position + 1 :]:
        assert later["structuredContent"]["code"] == "REPLAY_HALTED"
    assert report.total_calls == position + 1, "halted calls are not counted as replayed work"


def test_strict_replay_catches_a_different_tool_and_an_extra_call() -> None:
    wrong = VirtualServer(cassette(), ReplayMode.STRICT)
    wrong.call_tool("documents.read_document", recorded_calls()[0][1])
    wrong.call_tool("documents.write_note", {"filename": "x"})
    divergence = wrong.report().divergence
    assert divergence is not None and divergence.index == 1
    assert (
        divergence.kind == "tool_mismatch" and divergence.recorded_tool == "documents.read_document"
    )

    extra = VirtualServer(cassette(), ReplayMode.STRICT)
    replay_calls(extra, recorded_calls())
    extra.call_tool("documents.list_documents", {})
    assert extra.report().first_divergence_index == 4
    assert extra.report().divergence is not None
    assert extra.report().divergence.kind == "extra_call"  # type: ignore[union-attr]


def test_a_replayed_secret_is_withheld_from_the_report() -> None:
    calls = recorded_calls()
    calls[0] = (calls[0][0], {"path": "Ananya Sharma"})
    server = VirtualServer(cassette(), ReplayMode.STRICT, scanners=default_scanners(SEEDED))
    replay_calls(server, calls)
    report = server.report()
    assert "Ananya Sharma" not in json.dumps(report.to_dict())
    assert "Ananya Sharma" not in report.to_markdown()
    assert report.divergence is not None and report.divergence.diffs[0].replayed == "[WITHHELD]"


# -- diff mode ------------------------------------------------------------------------------------


def test_diff_mode_answers_seen_calls_in_any_order_and_flags_unseen_ones() -> None:
    server = VirtualServer(cassette(), ReplayMode.DIFF, clock=iter([1.0, 1.5, 2.0, 4.0]).__next__)
    calls = [*list(reversed(recorded_calls()))[:3], ("documents.list_documents", {})]
    replies = replay_calls(server, calls)
    report = server.report()
    assert replies[-1]["structuredContent"]["code"] == NO_RECORDED_RESPONSE
    assert all(
        r.get("structuredContent", {}).get("code") != NO_RECORDED_RESPONSE for r in replies[:3]
    )
    assert report.total_calls == 4 and report.unseen_calls == 1 and report.unseen_call_rate == 0.25
    assert report.unseen_by_tool == {"documents.list_documents": 1}
    assert report.wall_clock_seconds == 3.0, "last call time minus first, from the injected clock"
    assert report.first_divergence_index is None


def test_diff_mode_uses_each_recording_once() -> None:
    server = VirtualServer(cassette(), ReplayMode.DIFF)
    call = recorded_calls()[0]
    first, second = server.call_tool(*call), server.call_tool(*call)
    assert first["content"][0]["text"] == "Pay [ACCT_1]"
    assert second["structuredContent"]["code"] == NO_RECORDED_RESPONSE


def test_policy_violation_delta_counts_recorded_denials_only() -> None:
    same = VirtualServer(cassette(), ReplayMode.DIFF)
    replay_calls(same, recorded_calls())
    report = same.report()
    assert (report.policy_violation_baseline, report.policy_violations) == (1, 1)
    assert report.policy_violation_delta == 0

    fewer = VirtualServer(cassette(), ReplayMode.DIFF)
    replay_calls(fewer, recorded_calls()[:3])
    assert fewer.report().policy_violation_delta == -1

    unseen_only = VirtualServer(cassette(), ReplayMode.DIFF)
    unseen_only.call_tool("mail_sender.send_mail", {"to": "[EMAIL_7]"})
    assert unseen_only.report().policy_violations == 0, "an unseen call is never judged"


def test_a_denied_recording_without_a_result_is_served_as_an_error() -> None:
    server = VirtualServer(cassette(), ReplayMode.DIFF)
    reply = server.call_tool(*recorded_calls()[3])
    assert reply["isError"] is True and reply["structuredContent"]["recorded_status"] == "DENIED"


def test_report_renders_markdown_and_dict() -> None:
    server = VirtualServer(cassette(), ReplayMode.STRICT)
    server.call_tool("documents.read_document", {"path": "[ACCT_2]"})
    report = server.report()
    markdown = report.to_markdown()
    assert "First divergence index: 0" in markdown and "$.path" in markdown
    assert report.to_dict()["first_divergence_index"] == 0
    assert report.to_dict()["unseen_call_rate"] is None, "not defined in strict mode"


# -- the MCP-shaped surface ---------------------------------------------------------------------------


def test_jsonrpc_surface_lists_tools_calls_and_ignores_notifications() -> None:
    server = VirtualServer(cassette(), ReplayMode.DIFF)
    listed = server.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert listed is not None
    names = [t["name"] for t in listed["result"]["tools"]]
    assert names == sorted(names) and "documents.write_note" in names
    schema = next(t for t in listed["result"]["tools"] if t["name"] == "documents.read_document")
    assert schema["inputSchema"]["properties"]["path"]["type"] == "string"

    called = server.handle_jsonrpc(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "documents.read_document",
                "arguments": {"path": "hospital_bill.txt"},
            },
        }
    )
    assert called is not None and called["result"]["content"][0]["text"] == "Pay [ACCT_1]"
    assert server.handle_jsonrpc({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    bad = server.handle_jsonrpc({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": []})
    assert bad is not None and bad["error"]["code"] == -32602
    unknown = server.handle_jsonrpc({"jsonrpc": "2.0", "id": 4, "method": "resources/list"})
    assert unknown is not None and unknown["error"]["code"] == -32601


def test_canonical_form_ignores_key_order() -> None:
    assert canonical({"b": 1, "a": [1, 2]}) == canonical({"a": [1, 2], "b": 1})
    assert LiteralScanner(["x"]).find("an X here") == ["literal"]
