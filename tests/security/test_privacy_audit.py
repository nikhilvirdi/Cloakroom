"""Adversarial regressions for authenticated vault and privacy boundaries."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from itertools import permutations
from operator import setitem
from pathlib import Path
from threading import Event
from unittest.mock import patch

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from cloakroom.canonical import parse_lossless_json
from cloakroom.cloak import (
    CloakEngine,
    Detector,
    Gazetteer,
    PayloadTripwire,
    PolicyEvaluator,
    gazetteer,
)
from cloakroom.cloak.custom_regex import BoundedRegex, StepBudget
from cloakroom.configuration.models import (
    MAX_CUSTOM_DETECTORS,
    Detectors,
    Entity,
    GazetteerAlias,
    PrivacyPolicy,
    Tiers,
)
from cloakroom.configuration.models import Detector as DetectorConfig
from cloakroom.contracts import (
    BlockedRestore,
    CheckedJson,
    RestoreBlockReason,
    Restored,
    TripwireOutcome,
    Withheld,
)
from cloakroom.errors import PrivacyPipelineError, VaultError
from cloakroom.ports.types import HandleMetadata, VaultRevision
from cloakroom.ports.vault import VaultAllocationPlan
from cloakroom.vault import _keychain, storage
from cloakroom.vault.engine import VaultEngine
from cloakroom.vault.storage import VaultStorage


@pytest.fixture
def vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[VaultEngine]:
    keys: dict[str, str] = {}

    class Keychain:
        def get_password(self, _service: str, username: str) -> str | None:
            return keys.get(username)

        def set_password(self, _service: str, username: str, password: str) -> None:
            keys[username] = password

        def delete_password(self, _service: str, username: str) -> None:
            del keys[username]

    monkeypatch.setattr(storage, "_profile_directory", lambda: tmp_path / "test-profile")
    monkeypatch.setattr(_keychain, "_native_backend", Keychain)
    with VaultStorage.initialize() as active:
        yield VaultEngine(active)


def test_mandatory_candidates_survive_passthrough_overlap_and_detector_injection(
    vault: VaultEngine,
) -> None:
    policy = PrivacyPolicy(
        tiers=Tiers(analytical="pass"),
        detectors=Detectors(
            custom=[
                DetectorConfig(name="wide", entity="AMOUNT", pattern=r"cost [\w.@]+"),
                DetectorConfig(name="private", entity="SECRET", pattern=r"LOCAL-[0-9]{4}"),
            ]
        ),
    )
    engine = CloakEngine(privacy_policy=policy, pseudonymiser=vault, detector=Detector())
    checked = engine.publish({"note": "cost alice@example.test and LOCAL-3419"})
    assert isinstance(checked, CheckedJson)
    assert json.loads(checked.as_json()) == {"note": "cost [EMAIL_1] and [SECRET_1]"}
    restored = vault.restore(checked.as_json())
    assert isinstance(restored, Restored)
    assert restored.restored_arguments == b'{"note":"cost alice@example.test and LOCAL-3419"}'


def test_nested_markdown_cannot_reveal_historical_measurement(vault: VaultEngine) -> None:
    vault.mint_or_reuse("QUANTITY", "15.00 kg")
    engine = CloakEngine(privacy_policy=PrivacyPolicy(), pseudonymiser=vault)

    result = engine.publish({"note": "Recorded **15.0 *kg*** yesterday"})

    assert isinstance(result, CheckedJson)
    published = json.loads(result.as_json())["note"]
    assert "15.0" not in published
    assert "kg" not in published
    assert "[QUANTITY_" in published


def test_masked_overlap_cannot_downgrade_an_identifier(vault: VaultEngine) -> None:
    policy = PrivacyPolicy(
        tiers=Tiers(contextual="mask"),
        detectors=Detectors(
            custom=[DetectorConfig(name="wide", entity="ORG", pattern=r"host [\w.@]+")]
        ),
    )
    engine = CloakEngine(privacy_policy=policy, pseudonymiser=vault)
    assert isinstance(engine.publish({"note": "host alice@example.test"}), Withheld)


def test_gazetteer_rebuild_cannot_mix_matchers_or_publish_stale_policy(
    vault: VaultEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    matcher = Gazetteer()
    matcher.build([("Old Company", "ORG"), ("OldKey", "SECRET")])
    engine = CloakEngine(
        privacy_policy=PrivacyPolicy(),
        pseudonymiser=vault,
        gazetteer=matcher,
        policy_revision="external",
    )
    original = gazetteer._Bucket.iter_matches
    started, replaced = Event(), Event()

    def blocking_first_bucket(
        bucket: gazetteer._Bucket, haystack: str, *, remaining_hint: Callable[[], int]
    ) -> Iterator[tuple[int, int, int]]:
        if bucket._patterns == ("old company",):
            started.set()
            assert replaced.wait(5)
        yield from original(bucket, haystack, remaining_hint=remaining_hint)

    monkeypatch.setattr(gazetteer._Bucket, "iter_matches", blocking_first_bucket)
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(matcher.find_all, "Old Company OldKey New Company NewKey")
        assert started.wait(5)
        try:
            matcher.build([("New Company", "ORG"), ("NewKey", "SECRET")])
        finally:
            replaced.set()
        assert [hit.value for hit in future.result(timeout=5)] == ["Old Company", "OldKey"]

    def rebuild(_candidate: str) -> TripwireOutcome:
        matcher.build([("Visible", "ORG")])
        return TripwireOutcome.CLEAN

    assert isinstance(engine.publish({"note": "Visible"}, tripwire=rebuild), Withheld)


def test_gazetteer_email_domain_contextual_case_preserves_local_case() -> None:
    matcher = Gazetteer()
    matcher.build([("MiX@example.\u039f\u03a3", "EMAIL")])
    first = "MiX@example.\u039f\u03a3"
    unrelated = "mix@example.\u039f\u03a3"
    assert [hit.value for hit in matcher.find_all(f"{first} and {unrelated}")] == [first]


def test_claimed_span_cannot_exempt_unmasked_private_text(vault: VaultEngine) -> None:
    vault.mint_or_reuse("ORG", "Harbor Research")
    tripwire = PayloadTripwire(policy=PolicyEvaluator(PrivacyPolicy()), vault=vault)
    wire = '{"note":"Harbor Research"}'
    assert tripwire(wire) is TripwireOutcome.HIT
    with pytest.raises(PrivacyPipelineError):
        tripwire.check(wire, expected_text=wire, verified_spans={("note",): ((0, 15),)})


def test_custom_rule_construction_budget_applies_at_configuration_boundary() -> None:
    rule = DetectorConfig(name="test", entity="SECRET", pattern="Synthetic")
    with pytest.raises(ValueError):
        Detectors(custom=[rule] * (MAX_CUSTOM_DETECTORS + 1))
    with pytest.raises(PrivacyPipelineError):
        Detector(custom_patterns=[("test", "SECRET", "Synthetic")] * (MAX_CUSTOM_DETECTORS + 1))


def test_restore_permission_callback_failure_blocks_whole_request(vault: VaultEngine) -> None:
    placeholder = vault.mint_or_reuse("PERSON", "Synthetic Subject")

    def malformed_permissions(_path: tuple[str | int, ...]) -> bool:
        raise RuntimeError("synthetic diagnostic")

    result = vault.restore({"subject": placeholder}, is_path_permitted=malformed_permissions)
    assert result == BlockedRestore(RestoreBlockReason.INVALID_PLACEHOLDER)


def test_numeric_identifier_and_explicit_scalar_types_round_trip(vault: VaultEngine) -> None:
    engine = CloakEngine(
        privacy_policy=PrivacyPolicy(
            field_policy={"records": {"flag": "SECRET", "quoted": "SECRET"}}
        ),
        pseudonymiser=vault,
    )
    published = engine.publish(
        {"card": 4111111111111111, "flag": False, "quoted": "false"}, server_id="records"
    )
    assert isinstance(published, CheckedJson)
    tokens = json.loads(published.as_json())
    assert re.fullmatch(r"\[ACCT_[1-9]\d*\]", tokens["card"])
    assert tokens["flag"] != tokens["quoted"]
    restored = vault.restore(published.as_json())
    assert isinstance(restored, Restored)
    assert restored.restored_arguments == b'{"card":4111111111111111,"flag":false,"quoted":"false"}'


def test_historical_analytics_protect_supported_representations_only(vault: VaultEngine) -> None:
    vault.mint_or_reuse("AMOUNT", b"12.50", measure="USD")
    vault.mint_or_reuse("QUANTITY", "15.00 kg")
    vault.mint_or_reuse("DATE", "30/11/2026", date_format="%d/%m/%Y")
    engine = CloakEngine(
        privacy_policy=PrivacyPolicy(tiers=Tiers(analytical="pass")), pseudonymiser=vault
    )
    for payload, entity, original in (
        ({"reading": 12.5}, "AMOUNT", "12.5"),
        ({"reading": "12.5"}, "AMOUNT", "12.5"),
        ({"reading": "observed 12.5."}, "AMOUNT", "12.5"),
        ({"reading": "observed 15.0 kg, today"}, "QUANTITY", "15.0"),
        ({"reading": "observed 2026-11-30 today"}, "DATE", "2026-11-30"),
    ):
        wire = json.dumps(payload, separators=(",", ":")).encode()
        result = engine.publish(parse_lossless_json(wire))
        assert isinstance(result, CheckedJson)
        encoded = result.as_json()
        assert original not in encoded
        assert re.search(rf"\[{entity}_[1-9]\d*\]", encoded)
        restored = vault.restore(encoded)
        assert isinstance(restored, Restored)
        assert restored.restored_arguments == wire
    spaced_compound = {"reading": "15.0" + " " * 200 + "kg"}
    spaced = engine.publish(spaced_compound)
    assert isinstance(spaced, CheckedJson)
    spaced_restore = vault.restore(spaced.as_json())
    assert isinstance(spaced_restore, Restored)
    assert json.loads(spaced_restore.restored_arguments) == spaced_compound

    allowed = engine.publish({"note": "15 and 112.5 are visible"})
    assert isinstance(allowed, CheckedJson)
    assert json.loads(allowed.as_json()) == {"note": "15 and 112.5 are visible"}

    vault.mint_or_reuse("AMOUNT", b"12.50", measure="EUR")
    assert isinstance(engine.publish(parse_lossless_json(b'{"reading":12.5}')), Withheld)


def test_same_generation_mint_racing_final_check_withholds(vault: VaultEngine) -> None:
    engine = CloakEngine(
        privacy_policy=PrivacyPolicy(tiers=Tiers(contextual="pass")), pseudonymiser=vault
    )
    scanned, minted = Event(), Event()

    def after_builtin(_candidate: str) -> TripwireOutcome:
        scanned.set()
        assert minted.wait(5)
        return TripwireOutcome.CLEAN

    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(
            engine.publish, {"note": "Harbor Research"}, tripwire=after_builtin
        )
        assert scanned.wait(5)
        before = vault.current_state()
        try:
            vault.mint_or_reuse("ORG", "Harbor Research")
            after = vault.current_state()
            assert after == (before[0], before[1] + 1)
        finally:
            minted.set()
        assert isinstance(future.result(timeout=5), Withheld)


def test_concurrent_allocation_stales_publication_before_session_issuance(
    vault: VaultEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = CloakEngine(privacy_policy=PrivacyPolicy(), pseudonymiser=vault)
    materialize = vault.materialize

    def race_materialization(
        plan: VaultAllocationPlan, issued: tuple[HandleMetadata, ...]
    ) -> VaultRevision:
        vault.mint_or_reuse("ORG", "Concurrent Research")
        return materialize(plan, issued)

    monkeypatch.setattr(vault, "materialize", race_materialization)
    result = engine.publish(
        {"recipient": "reader@example.test"},
        session_id="current-session",
        origin_entry_id="source",
    )
    assert isinstance(result, Withheld)
    assert vault._storage.list_entries() == (("ORG", 1),)
    assert vault._storage._session_metadata("current-session", [("EMAIL", 1)]) == (None,)


def test_policy_fingerprint_includes_rules_and_atomic_gazetteer_revision(
    vault: VaultEngine,
) -> None:
    gaze = Gazetteer()
    plain = CloakEngine(privacy_policy=PrivacyPolicy(), pseudonymiser=vault, gazetteer=gaze)
    original = plain.policy_revision()
    field_policy = PrivacyPolicy(field_policy={"records": {"note": "SECRET"}})
    field = CloakEngine(privacy_policy=field_policy, pseudonymiser=vault, gazetteer=gaze)
    pattern_policy = PrivacyPolicy(
        detectors=Detectors(custom=[DetectorConfig(name="local", entity="SECRET", pattern="LOCAL")])
    )
    pattern = CloakEngine(privacy_policy=pattern_policy, pseudonymiser=vault, gazetteer=gaze)
    assert len({original, field.policy_revision(), pattern.policy_revision()}) == 3
    field_revision = field.policy_revision()
    field_policy.field_policy["records"]["note"] = "AMOUNT"
    assert field.policy.rules_for_server("records") == {"note": "SECRET"}
    with pytest.raises(TypeError):
        setitem(field.policy.rules_for_server("records"), "note", "AMOUNT")  # type: ignore[call-overload]
    assert field.policy_revision() == field_revision
    gaze.build([("Harbor Research", "ORG")])
    assert plain.policy_revision() != original
    assert isinstance(plain.publish({"note": "hello"}, expected_policy_revision=original), Withheld)


@pytest.mark.parametrize(
    ("pattern", "haystack"),
    [
        ("b?(?<=a)b", "bb ab b ab"),
        ("(?ai)[A-Z]+", "abc İıſK xy"),
        ("(?i)[a-z]+", "abc İıſK xy"),
        ("(?ai)k", "K\u212a k"),
        ("(?i)k", "K\u212a k"),
        ("item$", "some item\n"),
        ("(?m)item$", "some item\nnew item\n"),
        ("a{1,3}?", "aa aaaa"),
        ("foo|foobar", "foobar foo"),
        ("foobar|foo", "foobar foo"),
    ],
)
def test_bounded_regex_matches_supported_python_semantics(pattern: str, haystack: str) -> None:
    assert BoundedRegex(pattern).find_spans(
        haystack, step_budget=StepBudget(100_000), match_budget_consume=lambda: None
    ) == [match.span() for match in re.finditer(pattern, haystack)]


def test_unsuccessful_regex_predicates_charge_work_and_config_uses_same_grammar() -> None:
    with pytest.raises(ValueError, match="unsupported or invalid regular expression"):
        DetectorConfig(name="backref", entity="SECRET", pattern=r"(a)\1")
    assert (
        BoundedRegex("[ABCDEF]Z").find_spans(
            "a" * 50, step_budget=StepBudget(10_000), match_budget_consume=lambda: None
        )
        == []
    )
    with pytest.raises(PrivacyPipelineError):
        BoundedRegex("[ABCDEF]Z").find_spans(
            "a" * 50, step_budget=StepBudget(40), match_budget_consume=lambda: None
        )


@pytest.mark.parametrize(("canonical", "input_value"), [("ガッツ", "ｶﾞｯﾂ"), ("ﾊﾟﾝ", "パン")])
def test_gazetteer_kana_compatibility_preserves_original_span(
    canonical: str, input_value: str
) -> None:
    matcher = Gazetteer()
    matcher.build([(canonical, "ORG")])
    text = f"x {input_value} y"
    assert [(m.start, m.end, m.value) for m in matcher.find_all(text)] == [
        (2, 2 + len(input_value), input_value)
    ]


def test_matcher_construction_is_atomic_and_fallback_stores_only_terminal_outputs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    matcher = Gazetteer()
    matcher.build([("Original", "ORG")])
    revision = matcher.revision
    monkeypatch.setattr(gazetteer, "_MAX_PATTERN_CHARS", 10)
    with pytest.raises(PrivacyPipelineError):
        matcher.build([("New word", "ORG"), ("Other word", "ORG")])
    assert matcher.revision == revision
    assert [m.value for m in matcher.find_all("Original and New word")] == ["Original"]

    patterns = {"x" * count: {("SECRET", str(count))} for count in range(1, 33)}
    bucket = gazetteer._Bucket(patterns)
    matches = list(bucket._iter_streaming("x" * 32))
    assert len(matches) == 32 * 33 // 2
    assert bucket._streaming_ac is not None
    assert sum(map(len, bucket._streaming_ac[2])) == 32

    monkeypatch.setattr(gazetteer, "_MAX_STREAMING_NODES", 10)
    unbuilt = gazetteer._Bucket(patterns)
    with pytest.raises(PrivacyPipelineError):
        next(unbuilt._iter_streaming("x" * 32))
    assert unbuilt._streaming_ac is None


def test_discarded_media_and_encrypted_snapshot_share_aggregate_budget(vault: VaultEngine) -> None:
    engine = CloakEngine(
        privacy_policy=PrivacyPolicy(), pseudonymiser=vault, max_aggregate_nodes=25
    )
    payload = {"content": {"type": "image", "data": "ABC", "nested": [None] * 40}}
    assert isinstance(engine.publish(payload), Withheld)
    char_engine = CloakEngine(
        privacy_policy=PrivacyPolicy(), pseudonymiser=vault, max_aggregate_chars=100
    )
    assert isinstance(
        char_engine.publish({"content": {"type": "image", "data": "A" * 100}}), Withheld
    )

    first = vault.mint_or_reuse("PERSON", "Synthetic Subject")
    with pytest.raises(VaultError):
        vault.protected_entries(max_entries=10, max_bytes=5)
    result = vault.restore({"subject": first})
    assert isinstance(result, Restored)
    assert result.restored_arguments == b'{"subject":"Synthetic Subject"}'


@pytest.mark.parametrize(
    ("entity", "original", "surface"),
    [
        ("AMOUNT", "USD 12.50", '"USD 12.5"'),
        ("AMOUNT", "USD 12.50", "'12.500 USD'"),
        ("AMOUNT", "USD 12.50", "\u00abUSD 1.25e1\u00bb"),
        ("QUANTITY", "15.00 kg", "\u201c15.0 kg\u201d"),
        ("QUANTITY", "15.00 kg", "`kg 15.0`"),
    ],
)
def test_quoted_historical_compounds_are_restorable(
    vault: VaultEngine, entity: Entity, original: str, surface: str
) -> None:
    vault.mint_or_reuse(entity, original)
    engine = CloakEngine(
        privacy_policy=PrivacyPolicy(tiers=Tiers(analytical="pass")), pseudonymiser=vault
    )
    payload = {"note": f"Observed {surface} in the sample"}
    checked = engine.publish(payload)
    assert isinstance(checked, CheckedJson)
    assert f"[{entity}_" in checked.as_json()
    assert "12.5" not in checked.as_json() and "15.0" not in checked.as_json()
    restored = vault.restore(checked.as_json())
    assert isinstance(restored, Restored)
    assert json.loads(restored.restored_arguments) == payload
    unprotected = {"note": 'Observed "12.5 EUR", "15.0 g", and "15.0"'}
    result = engine.publish(unprotected)
    assert isinstance(result, CheckedJson)
    assert json.loads(result.as_json()) == unprotected


@pytest.mark.parametrize("original", ["[SECRET_1]", "SECRET_1", "unrelated"])
def test_publication_blocks_tokens_that_spell_protected_originals(
    vault: VaultEngine, original: str
) -> None:
    engine = CloakEngine(
        privacy_policy=PrivacyPolicy(field_policy={"srv": {"secret": "SECRET"}}),
        pseudonymiser=vault,
    )
    result = engine.publish({"secret": original}, server_id="srv")
    if original == "unrelated":
        assert isinstance(result, CheckedJson)
        assert json.loads(result.as_json()) == {"secret": "[SECRET_1]"}
    else:
        assert isinstance(result, Withheld)


def test_other_mapping_cannot_publish_a_configured_original_as_its_token(
    vault: VaultEngine,
) -> None:
    gaz = Gazetteer()
    gaz.build([("[PERSON_1]", "SECRET")])
    engine = CloakEngine(
        privacy_policy=PrivacyPolicy(field_policy={"srv": {"subject": "PERSON"}}),
        pseudonymiser=vault,
        gazetteer=gaz,
    )
    assert isinstance(engine.publish({"subject": "Sample Name"}, server_id="srv"), Withheld)


@pytest.mark.parametrize(
    "text",
    [
        "see <data:image/png;base64,QUJDRA==>",
        "`DATA:audio/wav;base64,QUJDRA==`",
        "[sample](<data:application/zip,%00%01>)",
        "see \u201cdata:;charset=UTF-8;base64,QUJDRA==\u201d",
        "data:text/plain;charset=utf-8;base64,QUJDRA==",
        "data:application/vnd.example+bin;base64,QUJDRA==",
        "see data:text/plain;charset=%3A;base64,QUJDRA==",
    ],
)
def test_inline_binary_data_uri_boundaries(vault: VaultEngine, text: str) -> None:
    engine = CloakEngine(privacy_policy=PrivacyPolicy(), pseudonymiser=vault)
    assert isinstance(engine.publish({"note": text}), Withheld)


def test_plain_text_and_scheme_names_survive_inline_data_checks(vault: VaultEngine) -> None:
    engine = CloakEngine(privacy_policy=PrivacyPolicy(), pseudonymiser=vault)
    payload = {"note": "<data:text/plain,example> metadata:image/png and data:pending"}
    checked = engine.publish(payload)
    assert isinstance(checked, CheckedJson)
    assert json.loads(checked.as_json()) == payload


def test_field_policies_cannot_downgrade_detected_or_known_identifiers(vault: VaultEngine) -> None:
    policy = PrivacyPolicy(
        field_policy={"srv": {"label": "PERSON", "recipient": "EMAIL"}},
        detectors=Detectors(
            custom=[DetectorConfig(name="internal", entity="SECRET", pattern=r"PRIVATE-\d{4}")]
        ),
    )
    gaz = Gazetteer()
    gaz.build([("Local Reference", "MED_ID")])
    vault.mint_or_reuse("ACCT", "Synthetic Ledger Reference")
    engine = CloakEngine(privacy_policy=policy, pseudonymiser=vault, gazetteer=gaz)
    for value in (
        "case@example.test",
        ["note with case@example.test"],
        "ref PRIVATE-1234",
        "Local Reference",
        "Synthetic Ledger Reference",
    ):
        assert isinstance(engine.publish({"label": value}, server_id="srv"), Withheld)
    checked = engine.publish(
        {"label": "Synthetic Name", "recipient": "case@example.test"}, server_id="srv"
    )
    assert isinstance(checked, CheckedJson)
    restored = vault.restore(checked.as_json())
    assert isinstance(restored, Restored)
    assert restored.contains_identifier_tier
    assert json.loads(restored.restored_arguments)["recipient"] == "case@example.test"


@pytest.mark.parametrize("preexisting", [True, False])
@pytest.mark.parametrize("separate_gazetteer", [True, False])
def test_typed_aliases_keep_identifier_protection(
    vault: VaultEngine, preexisting: bool, separate_gazetteer: bool
) -> None:
    canonical, alias = "Private Reference", "Local Variant"
    vault = VaultEngine(
        vault._storage,
        aliases=[GazetteerAlias(entity="SECRET", canonical=canonical, variants=[alias])],
    )
    if preexisting:
        vault.mint_or_reuse("SECRET", canonical)
    gaze = Gazetteer() if separate_gazetteer else None
    if gaze is not None:
        gaze.build([(alias, "ORG")])
    policy = PrivacyPolicy(
        field_policy={"srv": {"private": "SECRET"}},
        detectors=Detectors(custom=[DetectorConfig(name="org", entity="ORG", pattern=alias)]),
    )
    engine = CloakEngine(privacy_policy=policy, pseudonymiser=vault, gazetteer=gaze)
    published = engine.publish({"private": canonical, "name": alias}, server_id="srv")
    assert isinstance(published, CheckedJson)
    for field, token in json.loads(published.as_json()).items():
        assert re.fullmatch(r"\[SECRET_[0-9]+\]", token)
        restored = vault.restore({"value": token})
        assert isinstance(restored, Restored) and restored.contains_identifier_tier
        assert json.loads(restored.restored_arguments)["value"] == (
            canonical if field == "private" else alias
        )


def test_large_historical_values_do_not_block_unrelated_responses(
    vault: VaultEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Exercise the same overflow and fallback paths with a small deterministic fixture.
    monkeypatch.setattr(gazetteer, "_CHUNK_RAW_MATCH_LIMIT", 128)
    monkeypatch.setattr(gazetteer, "_MIN_CHUNK_STRIDE", 16)
    monkeypatch.setattr(gazetteer, "_MAX_STREAMING_NODES", 64)
    engine = CloakEngine(
        privacy_policy=PrivacyPolicy(field_policy={"srv": {"secret": "SECRET"}}),
        pseudonymiser=vault,
    )
    vault.mint_or_reuse("SECRET", "Local Reference")
    original = "!" * 80
    protected = engine.publish({"secret": original}, server_id="srv")
    assert isinstance(protected, CheckedJson)
    assert json.loads(protected.as_json()) == {"secret": "[SECRET_2]"}
    result = engine.publish({"note": "Local Reference is ready", "summary": "hello"})
    assert isinstance(result, CheckedJson)
    assert json.loads(result.as_json()) == {
        "note": "[SECRET_1] is ready",
        "summary": "hello",
    }
    result = engine.publish({"note": original})
    assert isinstance(result, CheckedJson)
    assert json.loads(result.as_json()) == {"note": "[SECRET_2]"}
    assert isinstance(engine.publish({"answer": "ready"}), CheckedJson)


@pytest.mark.parametrize(
    "pattern",
    [r"[\b]PRIVATE-[0-9]{4}", r"[\b-\t]+", r"[^\b]+", r"\bPRIVATE-[0-9]{4}\b"],
)
def test_regex_class_escapes_match_python_and_configuration(pattern: str) -> None:
    rule = DetectorConfig(name="control", entity="SECRET", pattern=pattern)
    text = "b \bPRIVATE-1234 \t PRIVATE-4567"
    actual = BoundedRegex(rule.pattern).find_spans(
        text, step_budget=StepBudget(100_000), match_budget_consume=lambda: None
    )
    assert actual == [match.span() for match in re.finditer(pattern, text)]


def test_historical_localized_date_keeps_the_authenticated_identity(vault: VaultEngine) -> None:
    localized = "30/11/2026"
    source = vault.mint_or_reuse("DATE", localized, date_format="%d/%m/%Y", identity_scope="old")
    engine = CloakEngine(
        privacy_policy=PrivacyPolicy(tiers=Tiers(analytical="pass")), pseudonymiser=vault
    )
    same = engine.publish({"note": f"Date: {localized}."}, identity_scope="old")
    assert isinstance(same, CheckedJson)
    assert json.loads(same.as_json()) == {"note": f"Date: {source}."}
    new = engine.publish({"date": localized}, identity_scope="new")
    assert isinstance(new, CheckedJson)
    assert json.loads(new.as_json()) == {"date": "[DATE_2]"}
    assert (
        vault.mint_or_reuse("DATE", localized, date_format="%d/%m/%Y", identity_scope="new")
        == "[DATE_2]"
    )
    restored = vault.restore(new.as_json())
    assert isinstance(restored, Restored)
    assert json.loads(restored.restored_arguments) == {"date": localized}
    untouched = engine.publish({"date": "29/11/2026"}, identity_scope="new")
    assert isinstance(untouched, CheckedJson)
    assert json.loads(untouched.as_json()) == {"date": "29/11/2026"}


def test_ambiguous_localized_date_is_withheld_without_guessing(vault: VaultEngine) -> None:
    value = "02/03/2026"
    vault.mint_or_reuse("DATE", value, date_format="%d/%m/%Y", identity_scope="day-first")
    vault.mint_or_reuse("DATE", value, date_format="%m/%d/%Y", identity_scope="month-first")
    engine = CloakEngine(
        privacy_policy=PrivacyPolicy(tiers=Tiers(analytical="pass")), pseudonymiser=vault
    )
    assert isinstance(engine.publish({"date": value}), Withheld)


def test_stale_localized_date_identity_cannot_reenter_a_wiped_vault(vault: VaultEngine) -> None:
    value = "30/11/2026"
    vault.mint_or_reuse("DATE", value, date_format="%d/%m/%Y", identity_scope="old")
    generation, _, entries = vault.protected_entries(max_entries=4, max_bytes=1024)
    _, canonical, _, _ = entries[0]

    vault.wipe()
    current = vault.current_state()
    assert current[0] != generation and current[1] == 0
    with pytest.raises(VaultError):
        vault._mint_historical_date(
            value, canonical, identity_scope="new", generation_id=generation
        )
    assert vault.current_state() == current


@pytest.mark.parametrize(
    ("opening", "closing"),
    [
        ("**\u201c", "\u201d**"),
        ("__\u00ab", "\u00bb__"),
        ("~~\u300c", "\u300d~~"),
        ("\x60\u300e", "\u300f\x60"),
        ("\u2039\u00ab", "\u00bb\u203a"),
        ("\u3010\u275d", "\u275e\u3011"),
    ],
)
@pytest.mark.parametrize(
    ("entity", "stored", "equivalent"),
    [
        ("AMOUNT", "USD 12.50", "USD +1.25e1"),
        ("QUANTITY", "15.00 m/s", "15.0 m/s"),
    ],
)
def test_analytical_delimiter_classes(
    vault: VaultEngine, entity: Entity, stored: str, equivalent: str, opening: str, closing: str
) -> None:
    vault.mint_or_reuse(entity, stored)
    engine = CloakEngine(
        privacy_policy=PrivacyPolicy(tiers=Tiers(analytical="pass")), pseudonymiser=vault
    )
    for variant in (
        f"Before {opening}{equivalent}{closing}\uff0c after",
        f"Before {opening}{equivalent}{closing}\u3002",
    ):
        original = {"note": variant}
        result = engine.publish(original)
        assert isinstance(result, CheckedJson)
        assert f"[{entity}_" in result.as_json() and equivalent not in result.as_json()
        restored = vault.restore(result.as_json())
        assert isinstance(restored, Restored)
        assert json.loads(restored.restored_arguments) == original

    different = {
        "note": (
            f"{opening}15.0 m/s\u00b2{closing} and {opening}EUR +1.25e1{closing} and "
            f"{opening}15.0 m/s%{closing} and {opening}15.0 m/s/{closing}"
        )
    }
    visible = engine.publish(different)
    assert isinstance(visible, CheckedJson)
    assert json.loads(visible.as_json()) == different


@pytest.mark.parametrize(
    ("entity", "stored", "note"),
    [
        ("AMOUNT", "USD 12.50", "\u8a18\u9332\uff1a\u300cUSD 12.5\u300d\u3001\u6b21"),
        ("QUANTITY", "15.00 kg", "\u8a18\u9332\uff1a\u300c15.0 kg\u300d\u3001\u6b21"),
        ("QUANTITY", "15.00 kg", "\u8a18\u9332 15.0 kg\uff0c\u6b21"),
        ("AMOUNT", "USD 12.50", "\u8a18\u9332\uff1aUSD 12.5"),
        ("QUANTITY", "15.00 kg", "Reported __15.0 kg__"),
    ],
)
def test_analytical_delimiters_preserve_adjacent_prose(
    vault: VaultEngine, entity: Entity, stored: str, note: str
) -> None:
    vault.mint_or_reuse(entity, stored)
    engine = CloakEngine(privacy_policy=PrivacyPolicy(), pseudonymiser=vault)
    result = engine.publish({"note": note})
    assert isinstance(result, CheckedJson)
    assert f"[{entity}_" in result.as_json()
    assert "12.5" not in result.as_json() and "15.0" not in result.as_json()
    restored = vault.restore(result.as_json())
    assert isinstance(restored, Restored)
    assert json.loads(restored.restored_arguments) == {"note": note}


@pytest.mark.parametrize("media", ["", "text/plain", "text/csv;charset=UTF-8", "application/json"])
@pytest.mark.parametrize(
    "body",
    [
        "%00%01%7F",
        "%FF%FE",
        "%C0%AF",
        "%ED%A0%80",
        "%1B[31m",
        "%E2%80%AE",
        "%G0",
        "trailing%",
        "test%40example.test",
        "(visible)%00",
    ],
)
def test_decoded_data_uri_payload_classes(vault: VaultEngine, media: str, body: str) -> None:
    engine = CloakEngine(privacy_policy=PrivacyPolicy(), pseudonymiser=vault)
    uri = f"data:{media},{body}"
    assert isinstance(engine.publish({"note": f"[example](<{uri}>)"}), Withheld)
    assert isinstance(engine.publish({"outer": [{uri: "example"}]}), Withheld)


@pytest.mark.parametrize(
    ("header", "body"),
    [
        ("text/plain;charset=utf-16", "ordinary"),
        ("text/plain;charset=US-ASCII", "\u00e9"),
        ("text/plain;charset=UTF-8;charset=ascii", "ordinary"),
        ("text/plain;comment=" + "a" * 300, "ordinary"),
    ],
)
def test_inline_data_header_limits_and_encoding(vault: VaultEngine, header: str, body: str) -> None:
    engine = CloakEngine(privacy_policy=PrivacyPolicy(), pseudonymiser=vault)
    assert isinstance(engine.publish({"note": f"<data:{header},{body}>"}), Withheld)


@pytest.mark.parametrize(("size", "expected"), [(8, CheckedJson), (9, Withheld)])
def test_inline_decoded_data_limits(
    vault: VaultEngine, monkeypatch: pytest.MonkeyPatch, size: int, expected: type[object]
) -> None:
    from cloakroom.cloak import content_filter

    monkeypatch.setattr(content_filter, "_MAX_INLINE_DATA_BYTES", 16)
    engine = CloakEngine(privacy_policy=PrivacyPolicy(), pseudonymiser=vault)
    body = "\u00e9" * size
    payload = {"note": f"<data:text/plain,{body}>"}
    result = engine.publish(payload)
    assert isinstance(result, expected)
    if isinstance(result, CheckedJson):
        assert json.loads(result.as_json()) == payload


@pytest.mark.parametrize("in_key", (False, True))
def test_inline_data_size_is_checked_after_masking(
    vault: VaultEngine, monkeypatch: pytest.MonkeyPatch, in_key: bool
) -> None:
    from cloakroom.cloak import content_filter

    monkeypatch.setattr(content_filter, "_MAX_INLINE_DATA_BYTES", 64)
    email = "a@b.co"
    body = "x" * (63 - len(email) - 1) + "," + email
    text = f"<data:text/plain,{body}>"
    content_filter.validate_inline_data(text, lambda _: None)
    payload = {text: "fixture"} if in_key else {"note": text}
    engine = CloakEngine(privacy_policy=PrivacyPolicy(), pseudonymiser=vault)

    assert isinstance(engine.publish(payload), Withheld)


@pytest.mark.parametrize("keys", list(permutations(("lower", "higher", "context"))))
@pytest.mark.parametrize(
    ("higher_type", "lower", "higher", "context"),
    [
        ("SECRET", "Synthetic Ledger Label", "Synthetic Ledger Label", "ordinary prose"),
        ("ACCT", "44752081", "4475 2081", "ordinary prose"),
        ("SECRET", "private-subject", "unrelated value", "ID:private-subject"),
    ],
)
def test_identifier_plan_rejects_every_field_order_before_minting(
    vault: VaultEngine,
    keys: tuple[str, ...],
    higher_type: Entity,
    lower: str,
    higher: str,
    context: str,
) -> None:
    policy = PrivacyPolicy(
        field_policy={"srv": {"label": "PERSON", "secret": higher_type}},
        detectors=Detectors(
            custom=[
                DetectorConfig(
                    name="context-id", entity="SECRET", pattern=r"(?<=ID:)private-subject"
                )
            ]
        ),
    )
    data: dict[str, object] = {
        "lower": [{"label": lower}],
        "higher": {"secret": [higher]},
        "context": context,
    }
    engine = CloakEngine(privacy_policy=policy, pseudonymiser=vault)
    before = vault.current_state()
    assert isinstance(engine.publish({key: data[key] for key in keys}, server_id="srv"), Withheld)
    assert vault.current_state() == before


@pytest.mark.parametrize("order", [("a", "b", "c", "d"), ("d", "c", "b", "a")])
def test_identifier_plan_keeps_successful_allocations_deterministic(
    vault: VaultEngine, order: tuple[str, ...]
) -> None:
    engine = CloakEngine(
        privacy_policy=PrivacyPolicy(field_policy={"srv": {"a": "PERSON", "b": "PERSON"}}),
        pseudonymiser=vault,
    )
    data = {
        "a": "Example Alpha",
        "b": "Example Beta",
        "c": "one@example.test",
        "d": "two@example.test",
    }
    result = engine.publish({key: data[key] for key in order}, server_id="srv")
    assert isinstance(result, CheckedJson)
    assert json.loads(result.as_json()) == {
        "a": "[PERSON_1]",
        "b": "[PERSON_2]",
        "c": "[EMAIL_1]",
        "d": "[EMAIL_2]",
    }
    restored = vault.restore(result.as_json())
    assert isinstance(restored, Restored) and restored.contains_identifier_tier
    assert json.loads(restored.restored_arguments) == data


_FORMAT_MARKERS = [("**", "**"), ("_", "_"), ("~~", "~~"), ("\x60", "\x60")]
_QUOTE_MARKERS = [
    ("\u201c", "\u201d"),
    ("\u00ab", "\u00bb"),
    ("\u00ab\u00a0", "\u00a0\u00bb"),
    ("\u00bb", "\u00ab"),
    ("\u201e", "\u201c"),
    ("\u300c", "\u300d"),
    ('"', '"'),
]
_FORMATS = st.tuples(st.sampled_from(_FORMAT_MARKERS), st.sampled_from([("", ""), *_QUOTE_MARKERS]))
_VAULT_PROPERTIES = settings(
    database=None,
    deadline=None,
    max_examples=36,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)


def _formatted(value: str, markers: tuple[tuple[str, str], tuple[str, str]]) -> str:
    for opening, closing in markers:
        value = opening + value + closing
    return value


@_VAULT_PROPERTIES
@given(
    value=st.integers(min_value=11, max_value=899),
    number_style=_FORMATS,
    unit_style=_FORMATS,
    separator=st.sampled_from(["", " ", "  ", "\u2009"]),
    amount=st.booleans(),
)
@example(
    value=15,
    number_style=(("**", "**"), ("", "")),
    unit_style=(("**", "**"), ("", "")),
    separator=" ",
    amount=False,
)
@example(
    value=12,
    number_style=(("_", "_"), ("", "")),
    unit_style=(("**", "**"), ("", "")),
    separator=" ",
    amount=True,
)
def test_independently_formatted_analytics_preserve_source_and_identity(
    vault: VaultEngine,
    value: int,
    number_style: tuple[tuple[str, str], tuple[str, str]],
    unit_style: tuple[tuple[str, str], tuple[str, str]],
    separator: str,
    amount: bool,
) -> None:
    entity: Entity = "AMOUNT" if amount else "QUANTITY"
    unit = "USD" if amount else "m/s"
    base_number = f"{value}.5" if amount else f"{value}.0"
    stored = f"{unit} {base_number}0" if amount else f"{base_number}0 {unit}"
    canonical, _ = vault._canonicalizer.prepare(entity, stored)
    vault.mint_or_reuse(entity, stored)
    number = _formatted(base_number, number_style)
    measure = _formatted(unit, unit_style)
    # Consecutive runs of the same delimiter are a single Markdown token.
    first, second = (unit_style, number_style) if amount else (number_style, unit_style)
    preceding = first[1][1] or first[0][1]
    following = second[1][0] or second[0][0]
    if not separator and preceding == following and preceding in {"**", "_", "~~", "\x60"}:
        separator = " "
    formatted = f"{measure}{separator}{number}" if amount else f"{number}{separator}{measure}"
    assert vault._canonicalizer.prepare(entity, formatted)[0] == canonical
    note = f"\u8a18\u9332\uff1a{formatted}\u3001next"
    engine = CloakEngine(privacy_policy=PrivacyPolicy(), pseudonymiser=vault)
    result = engine.publish({"note": note})
    assert isinstance(result, CheckedJson)
    assert re.fullmatch(
        rf"\u8a18\u9332\uff1a\[{entity}_[0-9]+\]\u3001next",
        json.loads(result.as_json())["note"],
    )
    restored = vault.restore(result.as_json())
    assert isinstance(restored, Restored)
    assert json.loads(restored.restored_arguments) == {"note": note}


@settings(
    database=None,
    deadline=None,
    max_examples=72,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(
    form=st.sampled_from([("<", ">"), ('"', '"'), ("\x60", "\x60"), ("see ", ""), ("", "")]),
    header=st.sampled_from(["", "text/plain", "text/csv;charset=UTF-8", "text/plain;base64"]),
    body=st.sampled_from(["ok%00", "ok%FF", "%E2%80%AE", "x" * 129, "safe<unsafe%7F"]),
    ignored=st.sampled_from(["\r", "\t", "\n", "\r\n", "\t\r\n"]),
    where=st.integers(min_value=1, max_value=40),
)
@example(form=("<", ">"), header="text/plain", body="safe%FF", ignored="\t", where=3)
@example(form=("see ", ""), header="text/plain", body="safe<unsafe%7F", ignored="\n", where=17)
def test_data_uris_use_normalized_url_extent(
    vault: VaultEngine,
    monkeypatch: pytest.MonkeyPatch,
    form: tuple[str, str],
    header: str,
    body: str,
    ignored: str,
    where: int,
) -> None:
    from cloakroom.cloak import content_filter

    monkeypatch.setattr(content_filter, "_MAX_INLINE_DATA_BYTES", 128)
    uri = f"data:{header},{body}"
    edit = where % len(uri)
    assert 0 <= edit < len(uri)
    mutated = uri[:edit] + ignored + uri[edit:]
    assert mutated.translate({9: None, 10: None, 13: None}) == uri
    engine = CloakEngine(privacy_policy=PrivacyPolicy(), pseudonymiser=vault)
    for candidate in (uri, mutated):
        text = f"{form[0]}{candidate}{form[1]}"
        assert isinstance(engine.publish({"note": text}), Withheld)
        assert isinstance(engine.publish({"outer": [{text: "sample"}]}), Withheld)
    safe = {"note": "<data:text/plain," + "x" * 128 + ">"}
    result = engine.publish(safe)
    assert isinstance(result, CheckedJson)
    assert json.loads(result.as_json()) == safe


@_VAULT_PROPERTIES
@given(
    suffix=st.integers(min_value=10, max_value=999),
    order=st.permutations(("field", "note", "marker")),
    source=st.sampled_from(("field", "gazetteer", "vault", "builtin", "custom")),
)
def test_rejected_cross_occurrence_plan_makes_no_vault_calls(
    vault: VaultEngine, suffix: int, order: list[str], source: str
) -> None:
    secret = f"sample-{suffix}@example.test" if source == "builtin" else f"Sample-{source}-{suffix}"
    marker = "ID:" + secret if source == "custom" else "ordinary note"
    gaze = Gazetteer()
    if source == "gazetteer":
        gaze.build([(secret, "SECRET")])
    if source == "vault":
        vault.mint_or_reuse("SECRET", secret)
    policy = PrivacyPolicy(
        field_policy={"srv": {"private": "PERSON", "credential": "SECRET"}},
        detectors=Detectors(
            custom=[
                DetectorConfig(name="enclosing-org", entity="ORG", pattern=r"office \S+"),
                DetectorConfig(
                    name="context-id", entity="SECRET", pattern=r"(?<=ID:)Sample-custom-[0-9]+"
                ),
            ]
        ),
    )
    tree: dict[str, object] = {
        "field": {"private": f"Synthetic Name {suffix}"},
        "note": [{"message": f"office {secret}"}],
        "marker": {"credential": secret} if source == "field" else marker,
    }
    start = vault.current_state()
    entries = vault._storage.list_entries()
    engine = CloakEngine(privacy_policy=policy, pseudonymiser=vault, gazetteer=gaze)
    with patch.object(vault._storage, "mint_or_reuse", wraps=vault._storage.mint_or_reuse) as mint:
        assert isinstance(
            engine.publish({key: tree[key] for key in order}, server_id="srv"), Withheld
        )
    mint.assert_not_called()
    assert vault.current_state() == start
    assert vault._storage.list_entries() == entries


@_VAULT_PROPERTIES
@given(
    suffix=st.integers(min_value=10, max_value=999), order=st.permutations(("id", "remark", "raw"))
)
def test_stronger_classification_applies_to_all_exact_occurrences(
    vault: VaultEngine, suffix: int, order: list[str]
) -> None:
    secret = f"Office-{suffix}"
    policy = PrivacyPolicy(
        field_policy={"srv": {"id": "SECRET"}},
        detectors=Detectors(
            custom=[
                DetectorConfig(name="context-org", entity="ORG", pattern=r"(?<=Org:)Office-[0-9]+")
            ]
        ),
    )
    original = {"id": secret, "remark": "Org:" + secret, "raw": secret}
    permuted = {key: original[key] for key in order}
    engine = CloakEngine(privacy_policy=policy, pseudonymiser=vault)
    result = engine.publish(permuted, server_id="srv")
    assert isinstance(result, CheckedJson)
    masked = json.loads(result.as_json())
    assert re.fullmatch(r"\[SECRET_[0-9]+\]", masked["id"])
    assert masked == {"id": masked["id"], "remark": "Org:" + masked["id"], "raw": masked["id"]}
    restored = vault.restore(result.as_json())
    assert isinstance(restored, Restored) and restored.contains_identifier_tier
    assert json.loads(restored.restored_arguments) == original
