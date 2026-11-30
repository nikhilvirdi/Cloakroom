"""Unit tests for privacy tier precedence, field policy, boundaries, and lossless JSON."""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Callable, Sequence
from decimal import Decimal
from pathlib import Path

import pytest

from cloakroom.cloak import (
    CloakEngine,
    PolicyEvaluator,
    TextSpan,
    tier_for_entity,
    validate_entity_type,
)
from cloakroom.configuration.models import (
    Detector as DetectorConfig,
)
from cloakroom.configuration.models import (
    Detectors,
    Entity,
    PrivacyPolicy,
    Tiers,
)
from cloakroom.contracts import (
    CheckedJson,
    CloakCandidate,
    CloakedEntity,
    Restored,
    TripwireOutcome,
    Withheld,
    WithholdReason,
)
from cloakroom.errors import PrivacyPipelineError
from cloakroom.serialization import serialize_mcp_result
from cloakroom.vault import _keychain, storage
from cloakroom.vault.engine import VaultEngine
from cloakroom.vault.storage import VaultStorage


class _MemoryPseudonymiser:
    def __init__(self) -> None:
        self._counters: dict[Entity, int] = defaultdict(int)
        self._mappings: dict[tuple[Entity, str | int | bytes], str] = {}

    def mint_or_reuse(
        self,
        entity: Entity,
        value: str | int | bytes,
        *,
        measure: str | None = None,
        date_format: str | None = None,
        identity_scope: str | None = None,
    ) -> str:
        key = (entity, value)
        existing = self._mappings.get(key)
        if existing is not None:
            return existing
        self._counters[entity] += 1
        token = f"[{entity}_{self._counters[entity]}]"
        self._mappings[key] = token
        return token


class _StubScanner:
    def __init__(self, stage: str, fn: Callable[[str], Sequence[TextSpan]]) -> None:
        self.stage = stage
        self._fn = fn

    def scan(self, text: str) -> Sequence[TextSpan]:
        return self._fn(text)


def _decode_candidate(candidate: object) -> object:
    assert isinstance(candidate, CloakCandidate)
    return json.loads(candidate._text, parse_float=Decimal)


def test_tier_validation_and_mandatory_identifier_precedence() -> None:
    for identifier in ("EMAIL", "PHONE", "ACCT", "GOVID", "MED_ID", "SECRET"):
        assert tier_for_entity(identifier) == "identifier"
    for contextual in ("PERSON", "ORG", "ADDR"):
        assert tier_for_entity(contextual) == "contextual"
    for analytical in ("AMOUNT", "DATE", "QUANTITY"):
        assert tier_for_entity(analytical) == "analytical"
    assert validate_entity_type("PERSON") == "PERSON"

    for invalid in ("UNKNOWN", "person", "", 123, None):
        with pytest.raises(PrivacyPipelineError):
            tier_for_entity(invalid)

    permissive = PrivacyPolicy(tiers=Tiers(contextual="pass", analytical="pass"))
    evaluator = PolicyEvaluator(permissive)
    assert evaluator.mask_identifiers
    assert not evaluator.mask_contextual
    assert not evaluator.mask_analytical

    # Mandatory identifier masking cannot be disabled by tier configuration.
    assert evaluator.should_mask("EMAIL")
    assert evaluator.should_mask("SECRET")
    assert not evaluator.should_mask("PERSON", explicit=False)
    assert not evaluator.should_mask("AMOUNT", explicit=False)
    # Explicit protections (field rules or explicit gazetteer matches) override tier pass.
    assert evaluator.should_mask("PERSON", explicit=True)
    assert evaluator.should_mask("AMOUNT", explicit=True)

    # Crafted corrupted model bypassing Pydantic validation still fails closed.
    bad_tiers = Tiers.model_construct(
        identifiers="pass",  # type: ignore[arg-type]
        contextual="mask",
        analytical="pass",
    )
    bad_policy = PrivacyPolicy.model_construct(tiers=bad_tiers, field_policy={})
    with pytest.raises(PrivacyPipelineError):
        PolicyEvaluator(bad_policy)


def test_recursive_server_scoped_field_policy_and_non_string_scalars() -> None:
    policy = PrivacyPolicy(
        tiers=Tiers(contextual="pass", analytical="pass"),
        field_policy={
            "documents": {
                "patient_name": "PERSON",
                "account_no": "ACCT",
                "balance": "AMOUNT",
                "sensitive_flag": "SECRET",
            }
        },
    )
    engine = CloakEngine(privacy_policy=policy, pseudonymiser=_MemoryPseudonymiser())

    payload = {
        "patient_name": "Aarav Sharma",
        "optional_blank": "",
        "records": [
            {
                "account_no": [4401928371, "4401928371", 88776655, None, True],
                "nested": {
                    "balance": "Rs. 48,500",
                    "patient_name": {"first": "Aarav", "last": "Sharma", "account_no": 9988},
                },
            }
        ],
        "sensitive_flag": False,
        "public_amount": 52000,
    }

    doc_pass = engine.cloak_with_metadata(payload, server_id="documents")
    assert isinstance(doc_pass.result, CloakCandidate)
    assert doc_pass.entities == (
        CloakedEntity("[PERSON_1]", "PERSON", "contextual", "field_policy"),
        CloakedEntity("[ACCT_1]", "ACCT", "identifier", "field_policy"),
        CloakedEntity("[ACCT_2]", "ACCT", "identifier", "field_policy"),
        CloakedEntity("[ACCT_3]", "ACCT", "identifier", "field_policy"),
        CloakedEntity("[ACCT_4]", "ACCT", "identifier", "field_policy"),
        CloakedEntity("[AMOUNT_1]", "AMOUNT", "analytical", "field_policy"),
        CloakedEntity("[ACCT_5]", "ACCT", "identifier", "field_policy"),
        CloakedEntity("[PERSON_2]", "PERSON", "contextual", "field_policy"),
        CloakedEntity("[PERSON_3]", "PERSON", "contextual", "field_policy"),
        CloakedEntity("[SECRET_1]", "SECRET", "identifier", "field_policy"),
    )
    decoded = _decode_candidate(doc_pass.result)
    assert decoded == {
        "patient_name": "[PERSON_1]",
        "optional_blank": "",
        "records": [
            {
                "account_no": ["[ACCT_1]", "[ACCT_2]", "[ACCT_3]", None, "[ACCT_4]"],
                "nested": {
                    "balance": "[AMOUNT_1]",
                    "patient_name": {
                        "first": "[PERSON_2]",
                        "last": "[PERSON_3]",
                        "account_no": "[ACCT_5]",
                    },
                },
            }
        ],
        "sensitive_flag": "[SECRET_1]",
        "public_amount": 52000,
    }
    # Private config field names never leak into provenance metadata.
    assert "account_no" not in repr(doc_pass.entities)

    # Server rules are strictly scoped to configured server_id; other servers do not inherit them.
    other_result = _decode_candidate(
        engine.cloak({"patient_name": "Aarav Sharma", "sensitive_flag": False}, server_id="bank")
    )
    assert other_result == {"patient_name": "Aarav Sharma", "sensitive_flag": False}


def test_scanner_boundary_precedence_and_placeholder_preservation() -> None:
    def fake_gazetteer(text: str) -> Sequence[TextSpan]:
        spans: list[TextSpan] = []
        idx = text.find("Aarav")
        if idx != -1:
            spans.append(TextSpan("Aarav", "PERSON", idx, idx + 5, explicit=True))
        org_idx = text.find("Lakeview")
        if org_idx != -1:
            spans.append(TextSpan("Lakeview", "ORG", org_idx, org_idx + 8, explicit=False))
        amt_idx = text.find("48500")
        if amt_idx != -1:
            spans.append(TextSpan("48500", "AMOUNT", amt_idx, amt_idx + 5, explicit=False))
        return spans

    policy = PrivacyPolicy(
        tiers=Tiers(contextual="pass", analytical="pass"),
        field_policy={"docs": {"patient_name": "PERSON"}},
    )
    engine = CloakEngine(
        privacy_policy=policy,
        pseudonymiser=_MemoryPseudonymiser(),
        scanners=[_StubScanner("gazetteer", fake_gazetteer)],
    )

    out = engine.cloak_with_metadata(
        {
            "patient_name": "Aarav",
            "note": "Aarav visited Lakeview billing@lakeview.example for 48500",
        },
        server_id="docs",
    )
    decoded = _decode_candidate(out.result)
    assert decoded == {
        "patient_name": "[PERSON_1]",
        "note": "[PERSON_1] visited Lakeview [EMAIL_1] for 48500",
    }
    assert [(e.placeholder, e.entity_type, e.stage) for e in out.entities] == [
        ("[PERSON_1]", "PERSON", "field_policy"),
        ("[PERSON_1]", "PERSON", "gazetteer"),
        ("[EMAIL_1]", "EMAIL", "detector"),
    ]

    # Unverified literal placeholders from untrusted payloads are masked, not exempted.
    echoed = _decode_candidate(
        engine.cloak({"patient_name": "[PERSON_1]", "note": "Ref [PERSON_1] ok"}, server_id="docs")
    )
    assert echoed == {"patient_name": "[PERSON_2]", "note": "Ref [PERSON_1] ok"}


def test_gazetteer_custom_regex_and_verified_recloak_integration() -> None:
    from cloakroom.cloak import Gazetteer
    from cloakroom.configuration.models import (
        Gazetteer as GazetteerConfig,
    )
    from cloakroom.configuration.models import (
        GazetteerAlias,
        PersonalValues,
        PrivateValue,
    )
    from cloakroom.contracts import CheckedJson, TripwireOutcome

    gaz = Gazetteer.from_config(
        GazetteerConfig(
            self=PersonalValues(
                names=["Aarav Sharma", "Aarav"],
                addresses=["221B Baker St"],
                employer="Lakeview Clinic",
            ),
            extra=[PrivateValue(value="sk_cfg_99887766", entity="SECRET")],
            aliases=[
                GazetteerAlias(
                    entity="PERSON",
                    canonical="Aarav Sharma",
                    variants=["A. Sharma", "Dr. A. Sharma"],
                )
            ],
        )
    )
    policy = PrivacyPolicy(
        tiers=Tiers(contextual="pass", analytical="pass"),
        detectors=Detectors(
            custom=[
                DetectorConfig(name="uhid", entity="MED_ID", pattern=r"LH-\d{5}"),
                DetectorConfig(
                    name="placeholder_spoof",
                    entity="SECRET",
                    pattern=r"\[PERSON_[1-9][0-9]*\]",
                ),
            ]
        ),
        field_policy={"docs": {"patient_name": "PERSON"}},
    )
    memory = _MemoryPseudonymiser()
    engine = CloakEngine(privacy_policy=policy, pseudonymiser=memory, gazetteer=gaz)

    assert engine.cloak({"patient_name": "[PERSON_9]"}, server_id="docs") == Withheld(
        WithholdReason.PIPELINE_FAILURE
    )
    pass_result = engine.cloak_with_metadata(
        {
            "patient_name": "Sample Subject",
            "summary": (
                "Meet A. Sharma at Lakeview Clinic (LH-44556) with spoofed [PERSON_99] "
                "or sk_live_Aarav_secretkey99 and aarav@lakeview.example"
            ),
        },
        server_id="docs",
    )
    decoded = _decode_candidate(pass_result.result)
    assert decoded == {
        "patient_name": "[PERSON_1]",
        "summary": (
            "Meet [PERSON_2] at [ORG_1] ([MED_ID_1]) with spoofed [SECRET_1] "
            "or [SECRET_2] and [EMAIL_1]"
        ),
    }

    # Publish RECLOAK pass preserves Pass 1 gateway placeholders while scanning clean text.
    outcomes = iter([TripwireOutcome.HIT, TripwireOutcome.CLEAN])
    tripwire_seen: list[str] = []

    def _tripwire(text: str) -> TripwireOutcome:
        tripwire_seen.append(text)
        return next(outcomes)

    published = engine.publish(
        {
            "patient_name": "Aarav Sharma",
            "note": "Dr. A. Sharma code LH-12345 spoof [PERSON_77]",
        },
        tripwire=_tripwire,
        server_id="docs",
    )
    assert isinstance(published, CheckedJson)
    assert len(tripwire_seen) == 2
    import json

    pub_decoded = json.loads(published.as_json())
    assert pub_decoded == {
        "patient_name": "[PERSON_3]",
        "note": "[PERSON_4] code [MED_ID_2] spoof [SECRET_3]",
    }


def test_lossless_json_and_publication_boundary_integration() -> None:
    policy = PrivacyPolicy(tiers=Tiers(contextual="mask", analytical="pass"))
    engine = CloakEngine(privacy_policy=policy, pseudonymiser=_MemoryPseudonymiser())
    wire = b'{"recipient":"billing@lakeview.example","amount":9007199254740993.000001,"zero":-0.00}'

    candidate = engine.cloak_json(wire)
    assert isinstance(candidate, CloakCandidate)
    assert candidate._text == (
        '{"amount":9007199254740993.000001,"recipient":"[EMAIL_1]","zero":-0.00}'
    )

    calls: list[str] = []

    def tripwire_clean(text: str) -> TripwireOutcome:
        calls.append(text)
        return TripwireOutcome.CLEAN

    checked = engine.publish(
        {
            "recipient": "billing@lakeview.example",
            "total": json.loads(wire),
        },
        tripwire=lambda _: TripwireOutcome.CLEAN,
    )
    # Plain dict passed from json.loads with Python float is rejected as lossy; use cloak_json + check_for_publication or _Number.
    assert checked == Withheld(WithholdReason.PIPELINE_FAILURE)

    # Check publication with lossless parsed input directly via CloakEngine.publish.
    from cloakroom.canonical import parse_lossless_json

    lossless_tree = parse_lossless_json(wire)
    published = engine.publish(lossless_tree, tripwire=tripwire_clean)
    assert isinstance(published, CheckedJson)
    assert calls == ['{"amount":9007199254740993.000001,"recipient":"[EMAIL_1]","zero":-0.00}']
    wire_out = json.loads(serialize_mcp_result(published), parse_float=Decimal)
    assert wire_out["structuredContent"] == {
        "amount": Decimal("9007199254740993.000001"),
        "recipient": "[EMAIL_1]",
        "zero": Decimal("-0.00"),
    }

    # Residual tripwire hit triggers at most one lossless recloak then withholds on second hit.
    recloak_seen: list[str] = []

    def always_hit(text: str) -> TripwireOutcome:
        recloak_seen.append(text)
        return TripwireOutcome.HIT

    withheld = engine.publish(lossless_tree, tripwire=always_hit)
    assert withheld == Withheld(WithholdReason.TRIPWIRE_HIT)
    assert len(recloak_seen) == 2
    assert recloak_seen[0] == recloak_seen[1]


def test_real_vault_engine_integration_and_custom_pattern_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entries: dict[str, str] = {}

    class _MemBackend:
        def get_password(self, _service: str, username: str) -> str | None:
            return entries.get(username)

        def set_password(self, _service: str, username: str, password: str) -> None:
            entries[username] = password

        def delete_password(self, _service: str, username: str) -> None:
            del entries[username]

    monkeypatch.setattr(storage, "_profile_directory", lambda: tmp_path / "vault-prof")
    monkeypatch.setattr(_keychain, "_native_backend", lambda: _MemBackend())

    custom_policy = PrivacyPolicy(
        detectors=Detectors(
            custom=[DetectorConfig(name="uhid", entity="MED_ID", pattern=r"[A-Z]{2}-\d{5}")]
        )
    )
    with pytest.raises(ValueError, match="unsupported or invalid regular expression"):
        DetectorConfig(name="bad", entity="SECRET", pattern=r"a*")

    with VaultStorage.initialize() as vault_session:
        vault = VaultEngine(vault_session)
        custom_engine = CloakEngine(privacy_policy=custom_policy, pseudonymiser=vault)
        custom_out = custom_engine.cloak_json('{"note":"Chart LH-99214 ready"}')
        assert _decode_candidate(custom_out) == {"note": "Chart [MED_ID_1] ready"}
        restored_custom = vault.restore({"note": "[MED_ID_1]"})
        assert not isinstance(restored_custom, Withheld)
        assert getattr(restored_custom, "restored_arguments", b"") == b'{"note":"LH-99214"}'

        policy = PrivacyPolicy(
            tiers=Tiers(contextual="mask", analytical="pass"),
            field_policy={
                "documents": {
                    "patient_name": "PERSON",
                    "account_no": "ACCT",
                    "billed": "AMOUNT",
                }
            },
        )
        engine = CloakEngine(privacy_policy=policy, pseudonymiser=vault)
        out = engine.cloak_json(
            '{"patient_name":"Aarav Sharma","account_no":4401928371,'
            '"billed":"INR 48500","note":"Email billing@lakeview.example, visible 52000"}',
            server_id="documents",
        )
        assert _decode_candidate(out) == {
            "account_no": "[ACCT_1]",
            "billed": "[AMOUNT_1]",
            "note": "Email [EMAIL_1], visible 52000",
            "patient_name": "[PERSON_1]",
        }
        # Reusing VaultEngine restores original values cleanly for verified types.
        restored = vault.restore(
            {"name": "[PERSON_1]", "email": "[EMAIL_1]", "billed": "[AMOUNT_1]"}
        )
        assert not isinstance(restored, Withheld)
        assert getattr(restored, "restored_arguments", b"") == (
            b'{"billed":"INR 48500","email":"billing@lakeview.example","name":"Aarav Sharma"}'
        )

        # Bare analytical number without currency fails closed cleanly instead of guessing currency.
        bare_amount = engine.cloak_json('{"billed":48500}', server_id="documents")
        assert bare_amount == Withheld(WithholdReason.PIPELINE_FAILURE)

        # Invalid server_id/tool_name types fail closed.
        assert engine.cloak({"ok": "text"}, server_id=123) == Withheld(  # type: ignore[arg-type]
            WithholdReason.PIPELINE_FAILURE
        )
        assert engine.cloak({"ok": "text"}, tool_name=123) == Withheld(  # type: ignore[arg-type]
            WithholdReason.PIPELINE_FAILURE
        )

    # First-pass tripwire hit followed by clean recloak emits CheckedJson without duplicating placeholders.
    staged = CloakEngine(
        privacy_policy=PrivacyPolicy(field_policy={"srv": {"email": "EMAIL"}}),
        pseudonymiser=_MemoryPseudonymiser(),
    )
    hits = 0

    def tripwire_once(text: str) -> TripwireOutcome:
        nonlocal hits
        hits += 1
        return TripwireOutcome.HIT if hits == 1 else TripwireOutcome.CLEAN

    recloaked = staged.publish({"email": "billing@lakeview.example"}, tripwire=tripwire_once)
    assert isinstance(recloaked, CheckedJson)
    assert json.loads(recloaked.as_json()) == {"email": "[EMAIL_1]"}


def test_reversible_analytical_masking_identity_scope_and_vault_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:

    entries: dict[str, str] = {}

    class _MemBackend:
        def get_password(self, _service: str, username: str) -> str | None:
            return entries.get(username)

        def set_password(self, _service: str, username: str, password: str) -> None:
            entries[username] = password

        def delete_password(self, _service: str, username: str) -> None:
            del entries[username]

    monkeypatch.setattr(storage, "_profile_directory", lambda: tmp_path / "vault-analytical")
    monkeypatch.setattr(_keychain, "_native_backend", lambda: _MemBackend())

    with VaultStorage.initialize() as vault_session:
        vault = VaultEngine(vault_session)
        policy = PrivacyPolicy(
            tiers=Tiers(contextual="mask", analytical="pass"),
            field_policy={
                "bank": {
                    "billed": "AMOUNT",
                    "tx_date": "DATE",
                    "iso_date": "DATE",
                    "zero_qty": "QUANTITY",
                    "weight": "QUANTITY",
                    "holder": "PERSON",
                }
            },
        )
        engine = CloakEngine(
            privacy_policy=policy,
            pseudonymiser=vault,
            field_measures={"bank": {"billed": "INR", "weight": "kg", "zero_qty": ""}},
            field_date_formats={"bank": {"tx_date": "%d/%m/%Y"}},
        )

        # Bare numeric AMOUNT, dimensionless -0.00 QUANTITY, formatted DATE, and ISO DATE deduplication.
        raw_wire = (
            b'{"billed":9007199254740993.000001,"tx_date":"29/11/2026",'
            b'"iso_date":"2026-11-29","zero_qty":-0.00,"weight":"12.50 kg","holder":"Aarav Sharma"}'
        )
        from cloakroom.canonical import parse_lossless_json

        published = engine.publish(parse_lossless_json(raw_wire), server_id="bank")
        assert isinstance(published, CheckedJson)
        decoded = json.loads(published.as_json())
        assert (
            decoded
            == {
                "billed": "[AMOUNT_1]",
                "iso_date": "[DATE_1]",
                "tx_date": "[DATE_2]",  # Distinct spelling keeps its exact lossless restore representation.
                "weight": "[QUANTITY_1]",
                "zero_qty": "[QUANTITY_2]",
                "holder": "[PERSON_1]",
            }
        )
        # Exact same representation reuses the original token.
        reused = engine.publish({"tx_date": "29/11/2026"}, server_id="bank")
        assert isinstance(reused, CheckedJson)
        assert json.loads(reused.as_json()) == {"tx_date": "[DATE_2]"}

        restored = engine.restore(
            decoded,
            permitted_paths=frozenset(
                {("billed",), ("tx_date",), ("zero_qty",), ("weight",), ("holder",), ("iso_date",)}
            ),
            expected_policy_revision=engine.policy_revision(),
        )
        assert isinstance(restored, Restored)
        assert restored.restored_arguments == (
            b'{"billed":9007199254740993.000001,"holder":"Aarav Sharma",'
            b'"iso_date":"2026-11-29","tx_date":"29/11/2026","weight":"12.50 kg","zero_qty":-0.00}'
        )

        # Contradictory inline currency against field measure fails closed.
        assert engine.publish({"billed": "USD 100"}, server_id="bank") == Withheld(
            WithholdReason.PIPELINE_FAILURE
        )

        # Explicit identity_scope isolates tenant identities cleanly; invalid scopes fail closed.
        p_a = engine.publish(
            {"holder": "Aarav Sharma"}, server_id="bank", identity_scope="tenant-a"
        )
        p_b = engine.publish(
            {"holder": "Aarav Sharma"}, server_id="bank", identity_scope="tenant-b"
        )
        assert isinstance(p_a, CheckedJson) and isinstance(p_b, CheckedJson)
        assert json.loads(p_a.as_json())["holder"] != json.loads(p_b.as_json())["holder"]
        assert engine.cloak(
            {"holder": "Aarav Sharma"}, server_id="bank", identity_scope=""
        ) == Withheld(WithholdReason.PIPELINE_FAILURE)

        # Summary exposes non-secret metadata only and omits plaintext values.
        summary = engine.list_vault_summary()
        assert summary
        summary_text = json.dumps(summary)
        assert "Aarav Sharma" not in summary_text
        assert "9007199254740993" not in summary_text
        assert all({"token", "entity_type", "tier"} == set(item.keys()) for item in summary)

        # Analytical tier = mask masks free-text analytical rules cleanly and restores verbatim.
        masked_analytical = CloakEngine(
            privacy_policy=PrivacyPolicy(
                tiers=Tiers(contextual="mask", analytical="mask"),
                detectors=Detectors(
                    custom=[DetectorConfig(name="inr_amt", entity="AMOUNT", pattern=r"INR [0-9]+")]
                ),
            ),
            pseudonymiser=vault,
        )
        masked_pub = masked_analytical.publish({"note": "Charge INR 48500 on card"})
        assert isinstance(masked_pub, CheckedJson)
        masked_amt_token = json.loads(masked_pub.as_json())["note"].split()[1]
        assert masked_amt_token.startswith("[AMOUNT_")
        restored_free = masked_analytical.restore({"note": masked_amt_token})
        assert isinstance(restored_free, Restored)
        assert restored_free.restored_arguments == b'{"note":"INR 48500"}'


def test_concrete_tripwire_recloak_preserves_historical_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cloakroom.cloak import Gazetteer

    entries: dict[str, str] = {}

    class _MemBackend:
        def get_password(self, _service: str, username: str) -> str | None:
            return entries.get(username)

        def set_password(self, _service: str, username: str, password: str) -> None:
            entries[username] = password

        def delete_password(self, _service: str, username: str) -> None:
            del entries[username]

    monkeypatch.setattr(storage, "_profile_directory", lambda: tmp_path / "vault-tripwire")
    monkeypatch.setattr(_keychain, "_native_backend", lambda: _MemBackend())

    with VaultStorage.initialize() as vault_session:
        vault = VaultEngine(vault_session)
        gaz = Gazetteer()
        gaz.build([("Known Nickname", "PERSON")])
        policy = PrivacyPolicy(
            tiers=Tiers(contextual="pass", analytical="pass"),
            field_policy={"docs": {"patient_name": "PERSON", "secret_amt": "AMOUNT"}},
        )
        engine = CloakEngine(
            privacy_policy=policy,
            pseudonymiser=vault,
            gazetteer=gaz,
            field_measures={"docs": {"secret_amt": "INR"}},
        )

        # 1. Seed a vault-only value via field_policy ("Zorblax Quibble", absent from Gazetteer & detectors).
        seed = engine.publish({"patient_name": "Zorblax Quibble"}, server_id="docs")
        assert isinstance(seed, CheckedJson)
        assert json.loads(seed.as_json()) == {"patient_name": "[PERSON_1]"}

        # 2. Later unconfigured text & dynamic key echo "Zorblax Quibble" and Gazetteer entry.
        # Pass 1 emits Zorblax Quibble; concrete PayloadTripwire detects it against the vault, triggers ONE
        # vault-backed recloak, and Tripwire Pass 2 passes -> CheckedJson without raw leak.
        recovered = engine.publish(
            {
                "summary": "Meet Zorblax Quibble and Known Nickname",
                "dynamic": {"Zorblax Quibble": "note"},
            },
            server_id="other",
        )
        assert isinstance(recovered, CheckedJson)
        assert json.loads(recovered.as_json()) == {
            "summary": "Meet [PERSON_1] and [PERSON_2]",
            "dynamic": {"[PERSON_1]": "note"},
        }

        # The authenticated historical measure allows exact re-cloaking of a known bare number.
        amt_seed = engine.publish({"secret_amt": 48500}, server_id="docs")
        assert isinstance(amt_seed, CheckedJson)
        historical_num = engine.publish({"unmasked_total": 48500}, server_id="other")
        assert isinstance(historical_num, CheckedJson)
        assert json.loads(historical_num.as_json()) == {"unmasked_total": "[AMOUNT_1]"}
        restored = vault.restore(historical_num.as_json())
        assert isinstance(restored, Restored)
        assert restored.restored_arguments == b'{"unmasked_total":48500}'
