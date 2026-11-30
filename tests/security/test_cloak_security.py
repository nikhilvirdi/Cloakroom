"""Security regression tests for recursive content filtering and fail-closed cloaking."""

from __future__ import annotations

import json
import pickle
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest
from mcp.types import (
    AudioContent,
    BlobResourceContents,
    CallToolResult,
    EmbeddedResource,
    ImageContent,
    ResourceLink,
    TextContent,
    TextResourceContents,
)

from cloakroom.cloak import (
    WITHHELD_BLOCK_TEXT,
    CloakEngine,
    CloakPassResult,
    ContentFilter,
    TextSpan,
)
from cloakroom.configuration.models import Entity, PrivacyPolicy
from cloakroom.contracts import CloakCandidate, Withheld, WithholdReason
from cloakroom.errors import PrivacyPipelineError

_SECRET = "synthetic-private-value-91827"


class _MemPseudonymiser:
    def __init__(self) -> None:
        self._counts: dict[Entity, int] = {}

    def mint_or_reuse(
        self,
        entity: Entity,
        value: str | int | bytes,
        *,
        measure: str | None = None,
        date_format: str | None = None,
        identity_scope: str | None = None,
    ) -> str:
        next_num = self._counts.get(entity, 0) + 1
        self._counts[entity] = next_num
        return f"[{entity}_{next_num}]"


def _engine(policy: PrivacyPolicy | None = None) -> CloakEngine:
    return CloakEngine(
        privacy_policy=policy or PrivacyPolicy(),
        pseudonymiser=_MemPseudonymiser(),
    )


@pytest.mark.parametrize(
    "payload",
    [
        b"raw-binary-" + _SECRET.encode(),
        bytearray(b"raw-binary-" + _SECRET.encode()),
        memoryview(b"raw-binary"),
        ImageContent(type="image", data=_SECRET, mimeType="image/png"),
        AudioContent(type="audio", data=_SECRET, mimeType="audio/wav"),
        ResourceLink(type="resource_link", name=_SECRET, uri=f"file:///tmp/{_SECRET}.pdf"),
        BlobResourceContents(uri=f"file:///{_SECRET}", blob=_SECRET, mimeType="application/pdf"),
        EmbeddedResource(
            type="resource",
            resource=BlobResourceContents(
                uri=f"file:///{_SECRET}", blob=_SECRET, mimeType="application/octet-stream"
            ),
        ),
        EmbeddedResource(
            type="resource",
            resource=TextResourceContents(
                uri=f"file:///{_SECRET}", mimeType="image/svg+xml", text=_SECRET
            ),
        ),
        {"type": "image", "data": _SECRET, "mimeType": "image/png"},
        {"type": " AUDIO ", "data": _SECRET, "mimeType": "audio/mpeg"},
        {"type": "resource_link", "uri": f"https://example.invalid/{_SECRET}"},
        {"type": "image/png", "data": _SECRET},
        {"blob": _SECRET, "mimeType": "application/octet-stream"},
        {"image_url": {"url": f"https://example.invalid/{_SECRET}"}},
        {"type": "resource", "resource": {"uri": "file:///a", "blob": _SECRET}},
    ],
)
def test_root_binary_media_and_unsafe_resources_are_withheld(payload: object) -> None:
    engine = _engine()
    pass_result = engine.cloak_with_metadata(payload)
    assert pass_result.result == Withheld(WithholdReason.PIPELINE_FAILURE)
    assert _SECRET not in repr(pass_result) + repr(pass_result.result)


def test_call_tool_result_and_nested_blocks_withhold_unsafe_media_and_preserve_error_flag() -> None:
    engine = _engine(PrivacyPolicy(field_policy={"docs": {"patient": "PERSON"}}))
    sdk_result = CallToolResult(
        content=[
            TextContent(type="text", text="Contact billing@lakeview.example"),
            ImageContent(type="image", data=f"img-{_SECRET}", mimeType="image/png"),
            AudioContent(type="audio", data=f"aud-{_SECRET}", mimeType="audio/ogg"),
            ResourceLink(
                type="resource_link", name=_SECRET, uri=f"file:///{_SECRET}", description=_SECRET
            ),
            EmbeddedResource(
                type="resource",
                resource=BlobResourceContents(
                    uri=f"file:///{_SECRET}", blob=_SECRET, mimeType="application/pdf"
                ),
            ),
            EmbeddedResource(
                type="resource",
                resource=TextResourceContents(
                    uri="file:///records/patient_abcde1234f.txt",
                    mimeType="text/plain; charset=utf-8",
                    text="PAN ABCDE1234F confirmed",
                ),
            ),
        ],
        structuredContent={"patient": f"name-{_SECRET}", "amount": 52000},
        isError=True,
    )

    out = engine.cloak_with_metadata(sdk_result, server_id="docs")
    assert isinstance(out.result, CloakCandidate)
    assert out.replaced_blocks == 4
    text_json = out.result._text
    assert _SECRET not in text_json
    assert "ABCDE1234F" not in text_json
    assert "billing@lakeview.example" not in text_json

    decoded = json.loads(text_json)
    assert decoded["isError"] is True
    assert decoded["structuredContent"] == {"patient": "[PERSON_1]", "amount": 52000}
    notice = {"type": "text", "text": WITHHELD_BLOCK_TEXT}
    assert decoded["content"] == [
        {"type": "text", "text": "Contact [EMAIL_1]"},
        notice,
        notice,
        notice,
        notice,
        {
            "type": "resource",
            "resource": {
                "uri": "file:///records/patient_abcde1234f.txt",
                "mimeType": "text/plain; charset=utf-8",
                "text": "PAN [GOVID_1] confirmed",
            },
        },
    ]


@pytest.mark.parametrize(
    "bad_nested",
    [
        {"nested": {"raw": b"secret-bytes"}},
        {"nested": [bytearray(b"secret-bytes")]},
        {"content": [{"type": "image", "data": b"raw-bytes"}]},
        {"content": [{"type": "text", "text": "ok", "blob": _SECRET}]},
        {"content": [{"type": "text", "text": "ok", "data": _SECRET}]},
        {"content": [{"type": "text", "text": 12345}]},
        {"content": [{"type": ["image"], "data": _SECRET}]},
        {"note": f"prefix data:image/png;base64,{_SECRET}"},
        {"note": f"![img](data:application/pdf;base64,{_SECRET})"},
        {"note": f"data:text/html;base64,{_SECRET}"},
        {"nested": {"lossy": 1.25}},
        {"nested": {"bad_set": {_SECRET}}},
        {"nested": (1, 2, _SECRET)},
        {1: _SECRET},
        {"surrogate": f"{_SECRET}\ud800"},
        {"key\ud800": _SECRET},
    ],
)
def test_nested_binary_bypass_attempts_and_malformed_inputs_fail_closed(
    bad_nested: object,
) -> None:
    engine = _engine()
    res = engine.cloak_with_metadata(bad_nested)
    assert res.result == Withheld(WithholdReason.PIPELINE_FAILURE)
    assert _SECRET not in repr(res) + repr(res.result)


def test_disguised_nested_resource_and_mime_blocks_are_replaced_without_leaking() -> None:
    engine = _engine()
    payload = {
        "blocks": [
            {"type": " Text ", "text": "Safe line"},
            {
                "type": "RESOURCE",
                "resource": {"uri": f"data:text/plain,{_SECRET}", "text": _SECRET},
            },
            {
                "type": "resource",
                "resource": {"uri": "file:///a", "mimeType": "text/html", "text": _SECRET},
            },
            {
                "type": "resource",
                "resource": {"uri": "file:///a", "text": _SECRET},
                "extra": _SECRET,
            },
            {"mimeType": "application/pdf", "data": _SECRET},
            {"blob": _SECRET, "type": "custom_wrapper"},
            {"type": "image", "data": _SECRET, "annotations": {"secret": _SECRET}},
        ]
    }
    res = engine.cloak_with_metadata(payload)
    assert isinstance(res.result, CloakCandidate)
    assert _SECRET not in res.result._text
    assert res.replaced_blocks == 6
    decoded = json.loads(res.result._text)
    assert decoded["blocks"][0] == {"type": " Text ", "text": "Safe line"}
    for idx in range(1, 7):
        assert decoded["blocks"][idx] == {"type": "text", "text": WITHHELD_BLOCK_TEXT}


def test_depth_cycles_size_bounds_and_malformed_wire_json_fail_closed() -> None:
    engine = _engine()

    # Cyclic container must fail cleanly without propagating RecursionError.
    cyclic_dict: dict[str, Any] = {"ok": "hello"}
    cyclic_dict["self"] = cyclic_dict
    assert engine.cloak(cyclic_dict) == Withheld(WithholdReason.PIPELINE_FAILURE)

    cyclic_list: list[Any] = []
    cyclic_list.append(cyclic_list)
    assert engine.cloak(cyclic_list) == Withheld(WithholdReason.PIPELINE_FAILURE)

    # DAG sharing (same sub-dict referenced twice without cycle) remains valid.
    shared = {"amount": 10}
    shared_res = engine.cloak({"a": shared, "b": shared})
    assert isinstance(shared_res, CloakCandidate)

    # Excess nesting depth (> 64) fails closed.
    deep: Any = "leaf"
    for _ in range(66):
        deep = {"nest": deep}
    assert engine.cloak(deep) == Withheld(WithholdReason.PIPELINE_FAILURE)

    # Oversized document (> 1 MiB) fails closed before detection work.
    assert engine.cloak({"big": "x" * 1_048_577}) == Withheld(WithholdReason.PIPELINE_FAILURE)

    # Malformed wire JSON fails closed cleanly.
    for bad_wire in (
        f'{{"secret":"{_SECRET}","secr\\u0065t":"dup"}}'.encode(),
        b"\xef\xbb\xbf" + f'{{"k":"{_SECRET}"}}'.encode(),
        f'{{"k":"{_SECRET}"'.encode(),
        b'{"k":NaN}',
        b"\xff\xfe",
    ):
        assert engine.cloak_json(bad_wire) == Withheld(WithholdReason.PIPELINE_FAILURE)


def test_scanner_and_pseudonymiser_faults_fail_closed_without_disclosure() -> None:
    # Failing pseudonymiser must withhold without leaking exception text.
    class _FailingPseudonymiser:
        def mint_or_reuse(self, entity: Entity, value: str | int | bytes, **_: object) -> str:
            raise RuntimeError(f"boom-{_SECRET}")

    failing_engine = CloakEngine(
        privacy_policy=PrivacyPolicy(field_policy={"srv": {"field": "PERSON"}}),
        pseudonymiser=_FailingPseudonymiser(),
    )
    assert failing_engine.cloak({"field": _SECRET}, server_id="srv") == Withheld(
        WithholdReason.PIPELINE_FAILURE
    )
    assert failing_engine.cloak("email alice@example.com") == Withheld(
        WithholdReason.PIPELINE_FAILURE
    )

    # Misbehaving pseudonymiser returning raw value or wrong placeholder entity type fails closed.
    class _EchoPseudonymiser:
        def mint_or_reuse(self, entity: Entity, value: str | int | bytes, **_: object) -> str:
            return "[ORG_1]" if entity == "PERSON" else str(value)

    echo_engine = CloakEngine(
        privacy_policy=PrivacyPolicy(field_policy={"srv": {"field": "PERSON", "id": "ACCT"}}),
        pseudonymiser=_EchoPseudonymiser(),
    )
    assert echo_engine.cloak({"field": _SECRET}, server_id="srv") == Withheld(
        WithholdReason.PIPELINE_FAILURE
    )
    assert echo_engine.cloak({"id": _SECRET}, server_id="srv") == Withheld(
        WithholdReason.PIPELINE_FAILURE
    )

    # Scanner returning crossing overlap or partial placeholder overlap fails closed.
    class _BadScanner:
        stage = "bad"

        def __init__(self, fn: Callable[[str], list[TextSpan]]) -> None:
            self._fn = fn

        def scan(self, text: str) -> list[TextSpan]:
            return self._fn(text)

    overlap_engine = CloakEngine(
        privacy_policy=PrivacyPolicy(),
        pseudonymiser=_MemPseudonymiser(),
        scanners=[
            _BadScanner(
                lambda text: [
                    TextSpan(text[0:6], "PERSON", 0, 6, explicit=True),
                    TextSpan(text[4:10], "ORG", 4, 10, explicit=True),
                ]
            )
        ],
        include_builtin_detector=False,
    )
    assert overlap_engine.cloak("0123456789") == Withheld(WithholdReason.PIPELINE_FAILURE)

    # Untrusted literal placeholder strings are NOT exempt; only verified gateway spans are.
    literal_spoof_engine = CloakEngine(
        privacy_policy=PrivacyPolicy(),
        pseudonymiser=_MemPseudonymiser(),
        scanners=[_BadScanner(lambda text: [TextSpan(text[2:9], "SECRET", 2, 9, explicit=True)])],
        include_builtin_detector=False,
    )
    spoof_out = literal_spoof_engine.cloak("[PERSON_1] trailing")
    assert isinstance(spoof_out, CloakCandidate)
    assert json.loads(spoof_out._text) == "[P[SECRET_1]] trailing"

    # A crossing overlap against an authentic gateway-generated placeholder during RECLOAK fails closed.
    from cloakroom.contracts import TripwireOutcome

    call_count = 0

    class _RecloakCrossingScanner:
        stage = "recloak_bad"

        def scan(self, text: str) -> list[TextSpan]:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return [TextSpan(text[:5], "PERSON", 0, 5, explicit=True)]
            return [TextSpan(text[2:12], "SECRET", 2, 12, explicit=True)]

    verified_overlap_engine = CloakEngine(
        privacy_policy=PrivacyPolicy(),
        pseudonymiser=_MemPseudonymiser(),
        scanners=[_RecloakCrossingScanner()],
        include_builtin_detector=False,
    )
    assert verified_overlap_engine.publish(
        "Alice trailing",
        tripwire=lambda _text: TripwireOutcome.HIT,
    ) == Withheld(WithholdReason.PIPELINE_FAILURE)


def test_gazetteer_placeholder_spoofing_unicode_and_custom_regex_exhaustion_security(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cloakroom.cloak import Gazetteer
    from cloakroom.configuration.models import (
        Detector as DetectorConfig,
    )
    from cloakroom.configuration.models import (
        Detectors,
        GazetteerAlias,
        PersonalValues,
        PrivateValue,
    )
    from cloakroom.configuration.models import (
        Gazetteer as GazetteerConfig,
    )
    from cloakroom.contracts import CheckedJson, TripwireOutcome
    from cloakroom.vault import _keychain, storage
    from cloakroom.vault.engine import VaultEngine
    from cloakroom.vault.storage import VaultStorage

    entries: dict[str, str] = {}

    class _MemBackend:
        def get_password(self, _service: str, username: str) -> str | None:
            return entries.get(username)

        def set_password(self, _service: str, username: str, password: str) -> None:
            entries[username] = password

        def delete_password(self, _service: str, username: str) -> None:
            del entries[username]

    monkeypatch.setattr(storage, "_profile_directory", lambda: tmp_path / "vault-sec")
    monkeypatch.setattr(_keychain, "_native_backend", lambda: _MemBackend())

    canonical_name = "Dr. \u0130srael Y\u0131lmaz"
    gaz_aliases = [
        GazetteerAlias(entity="PERSON", canonical=canonical_name, variants=["I. Yilmaz"])
    ]
    gaz = Gazetteer.from_config(
        GazetteerConfig(
            self=PersonalValues(names=[canonical_name, "Straße Office"]),
            extra=[PrivateValue(value="Cafe\u0301Token", entity="SECRET")],
            aliases=gaz_aliases,
        )
    )

    # 1. Spoofing [PERSON_1] or [SECRET_1] in untrusted payloads cannot evade masking or steal vault entries.
    with VaultStorage.initialize() as session:
        vault = VaultEngine(session, aliases=gaz_aliases)
        policy = PrivacyPolicy(
            detectors=Detectors(
                custom=[
                    DetectorConfig(
                        name="spoof_bracket", entity="SECRET", pattern=r"\[PERSON_[1-9][0-9]*\]"
                    )
                ]
            ),
            field_policy={"srv": {"patient": "PERSON"}},
        )
        engine = CloakEngine(
            privacy_policy=policy,
            pseudonymiser=vault,
            gazetteer=gaz,
            max_custom_steps=50_000,
        )

        # Mint genuine [PERSON_1] first so spoofed literal "[PERSON_1]" gets a distinct placeholder.
        real_first = engine.cloak({"patient": "I. Yilmaz"}, server_id="srv")
        assert isinstance(real_first, CloakCandidate)
        assert json.loads(real_first._text) == {"patient": "[PERSON_1]"}

        assert engine.cloak({"patient": "[PERSON_1]"}, server_id="srv") == Withheld(
            WithholdReason.PIPELINE_FAILURE
        )
        spoofed = engine.cloak(
            {
                "patient": "Sample Name",
                "text": (
                    "Spoofed [PERSON_1] next to I. Yilmaz and "
                    "\u0130srael Y\u0131lmaz and Cafe\u0301Token"
                ),
            },
            server_id="srv",
        )
        assert isinstance(spoofed, CloakCandidate)
        decoded = json.loads(spoofed._text)
        assert decoded["patient"] == "[PERSON_2]"
        assert "[PERSON_2]" not in decoded["text"]
        assert "Yilmaz" not in decoded["text"]
        assert "Y\u0131lmaz" not in decoded["text"]
        assert "Token" not in decoded["text"]
        # Authentic [PERSON_1] in text came from canonical aliases, not from the spoofed bracket.
        assert decoded["text"].count("[PERSON_1]") == 2

        # The literal is now vaulted, so the matching genuine token must also be withheld.
        assert engine.publish({"patient": "I. Yilmaz"}, server_id="srv") == Withheld(
            WithholdReason.TRIPWIRE_HIT
        )

        # A genuinely minted, non-colliding token survives re-cloaking.
        stages = iter([TripwireOutcome.HIT, TripwireOutcome.CLEAN])
        pub = engine.publish(
            {"patient": "Different Patient", "note": "See [PERSON_999]"},
            tripwire=lambda _raw: next(stages),
            server_id="srv",
        )
        assert isinstance(pub, CheckedJson)
        pub_obj = json.loads(pub.as_json())
        assert pub_obj == {"patient": "[PERSON_3]", "note": "See [SECRET_3]"}

    # 2. Crossing partial overlap between Gazetteer and custom regex fails closed cleanly.
    cross_gaz = Gazetteer()
    cross_gaz.build([("John Doe", "PERSON")])
    cross_engine = CloakEngine(
        privacy_policy=PrivacyPolicy(
            detectors=Detectors(
                custom=[DetectorConfig(name="cross", entity="ORG", pattern=r"Doe-\d{4}")]
            )
        ),
        pseudonymiser=_MemPseudonymiser(),
        gazetteer=cross_gaz,
    )
    assert cross_engine.cloak("John Doe-1234") == Withheld(WithholdReason.PIPELINE_FAILURE)

    # 3. Custom regex step-budget exhaustion fails closed without exposing raw input.
    tight_engine = CloakEngine(
        privacy_policy=PrivacyPolicy(
            detectors=Detectors(
                custom=[DetectorConfig(name="heavy", entity="SECRET", pattern=r"(a+)+b")]
            )
        ),
        pseudonymiser=_MemPseudonymiser(),
        max_custom_steps=20,
    )
    assert tight_engine.cloak("a" * 50) == Withheld(WithholdReason.PIPELINE_FAILURE)

    # 4. Built-in custom-pattern requirement without builtin detector enabled fails closed.
    with pytest.raises(PrivacyPipelineError):
        CloakEngine(
            privacy_policy=PrivacyPolicy(
                detectors=Detectors(
                    custom=[DetectorConfig(name="id", entity="MED_ID", pattern=r"LH-\d{4}")]
                )
            ),
            pseudonymiser=_MemPseudonymiser(),
            include_builtin_detector=False,
        )

    # ContentFilter raises sanitized PrivacyPipelineError without exception chaining on root failures.
    with pytest.raises(PrivacyPipelineError) as failure:
        ContentFilter().filter(b"raw-" + _SECRET.encode())
    assert failure.value.__context__ is None
    assert _SECRET not in str(failure.value)


def test_cloak_pass_result_is_opaque_and_refuses_generic_serialization() -> None:
    out = _engine().cloak_with_metadata({"note": _SECRET})
    assert isinstance(out, CloakPassResult)
    assert _SECRET not in repr(out) + str(out)
    with pytest.raises(TypeError):
        asdict(out)  # type: ignore[call-overload]
    with pytest.raises(TypeError):
        pickle.dumps(out)
    with pytest.raises(AttributeError):
        out.result = Withheld(WithholdReason.PIPELINE_FAILURE)


def _vault_profile_setup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> dict[str, str]:
    from cloakroom.vault import _keychain, storage

    entries: dict[str, str] = {}

    class _MemBackend:
        def get_password(self, _service: str, username: str) -> str | None:
            return entries.get(username)

        def set_password(self, _service: str, username: str, password: str) -> None:
            entries[username] = password

        def delete_password(self, _service: str, username: str) -> None:
            del entries[username]

    monkeypatch.setattr(storage, "_profile_directory", lambda: tmp_path / name)
    monkeypatch.setattr(_keychain, "_native_backend", lambda: _MemBackend())
    return entries


def test_dynamic_keys_escaped_json_and_key_collision_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cloakroom.cloak import Gazetteer, PayloadTripwire, PolicyEvaluator
    from cloakroom.configuration.models import GazetteerAlias, Tiers
    from cloakroom.contracts import CheckedJson, TripwireOutcome
    from cloakroom.vault.engine import VaultEngine
    from cloakroom.vault.storage import VaultStorage

    _vault_profile_setup(tmp_path, monkeypatch, "vault-dyn-keys")
    aliases = [
        GazetteerAlias(entity="PERSON", canonical="Aarav Sharma", variants=["Dr. Aarav Sharma"])
    ]
    gaz = Gazetteer()
    gaz.build([("Aarav Sharma", "PERSON")], aliases=aliases)

    with VaultStorage.initialize() as session:
        vault = VaultEngine(session, aliases=aliases)
        policy = PrivacyPolicy(
            tiers=Tiers(contextual="pass", analytical="pass"),
            field_policy={"srv": {"patient_name": "PERSON"}},
        )
        engine = CloakEngine(privacy_policy=policy, pseudonymiser=vault, gazetteer=gaz)

        # Nested dynamic keys containing emails, secrets, and Gazetteer values are masked cleanly,
        # while schema keys under field_policy remain untouched.
        pub = engine.publish(
            {
                "patient_name": "Meera Nair",
                "by_user": {
                    "billing@lakeview.example": {"Dr. Aarav Sharma": "sk_test_1234567890abcdefghij"}
                },
            },
            server_id="srv",
        )
        assert isinstance(pub, CheckedJson)
        decoded = json.loads(pub.as_json())
        assert decoded == {
            "patient_name": "[PERSON_1]",
            "by_user": {"[EMAIL_1]": {"[PERSON_2]": "[SECRET_1]"}},
        }

        # Standalone PayloadTripwire catches uncloaked dynamic keys & JSON \u00xx escape evasion.
        tripwire = PayloadTripwire(
            policy=PolicyEvaluator(policy),
            gazetteer=gaz,
            vault=vault,
        )
        assert tripwire('{"nested":{"\\u0041arav Sharma":"ok"}}') == TripwireOutcome.HIT
        assert tripwire('{"note":"\\u004deera Nair"}') == TripwireOutcome.HIT

        # Two distinct keys mapping to the same placeholder in one object fail closed rather than colliding.
        collided = engine.publish(
            {"Aarav Sharma": 1, "Dr. Aarav Sharma": 2},
            server_id="srv",
        )
        assert collided == Withheld(WithholdReason.PIPELINE_FAILURE)


def test_spoofed_placeholders_and_verified_only_tripwire_exemptions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cloakroom.cloak import Detector, Gazetteer, PayloadTripwire, PolicyEvaluator
    from cloakroom.configuration.models import Detector as DetectorConfig
    from cloakroom.configuration.models import Detectors
    from cloakroom.contracts import CheckedJson, TripwireOutcome
    from cloakroom.vault.engine import VaultEngine
    from cloakroom.vault.storage import VaultStorage

    _vault_profile_setup(tmp_path, monkeypatch, "vault-spoof-tw")
    gaz = Gazetteer()
    gaz.build([("Alice Cooper", "PERSON")])
    policy = PrivacyPolicy(
        detectors=Detectors(
            custom=[
                DetectorConfig(name="spoof", entity="SECRET", pattern=r"\[PERSON_[1-9][0-9]*\]")
            ]
        )
    )

    with VaultStorage.initialize() as session:
        vault = VaultEngine(session)
        det = Detector(custom_patterns=[("spoof", "SECRET", r"\[PERSON_[1-9][0-9]*\]")])
        engine = CloakEngine(
            privacy_policy=policy, pseudonymiser=vault, gazetteer=gaz, detector=det
        )
        tripwire = PayloadTripwire(
            policy=PolicyEvaluator(policy), gazetteer=gaz, detector=det, vault=vault
        )

        # Genuine cloaked pass exempts only verified placeholder spans inside publish().
        pub = engine.publish({"msg": "Alice Cooper saw [PERSON_5]"})
        assert isinstance(pub, CheckedJson)
        assert json.loads(pub.as_json()) == {"msg": "[PERSON_1] saw [SECRET_1]"}
        assert engine.publish({"msg": "Alice Cooper saw [PERSON_1]"}) == Withheld(
            WithholdReason.TRIPWIRE_HIT
        )

        # Untrusted candidate containing literal [PERSON_1] handed directly to tripwire has zero exemptions.
        assert tripwire('{"msg":"[PERSON_1]"}') == TripwireOutcome.HIT
        assert tripwire('{"[PERSON_1]":"ok"}') == TripwireOutcome.HIT

        # Forged verified_spans overlapping partially with a Gazetteer match fails closed.
        with pytest.raises(PrivacyPipelineError) as partial_err:
            tripwire.check(
                '{"msg":"xx Alice Cooper yy"}',
                expected_text='{"msg":"xx Alice Cooper yy"}',
                verified_spans={("msg",): ((3, 8),)},
            )
        assert partial_err.value.__context__ is None


def test_policy_vault_revision_consistency_and_stale_generation_fencing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cloakroom.contracts import (
        BlockedRestore,
        CheckedJson,
        RestoreBlockReason,
        Restored,
        TripwireOutcome,
    )
    from cloakroom.vault.engine import VaultEngine
    from cloakroom.vault.storage import VaultStorage

    _vault_profile_setup(tmp_path, monkeypatch, "vault-revisions")

    with VaultStorage.initialize() as session:
        vault = VaultEngine(session)
        current_policy_rev = "pol-rev-1"
        engine = CloakEngine(
            privacy_policy=PrivacyPolicy(field_policy={"srv": {"name": "PERSON"}}),
            pseudonymiser=vault,
            policy_revision=lambda: current_policy_rev,
        )
        gen1, _ = vault.current_state()

        pub1 = engine.publish(
            {"name": "Alice Cooper"},
            server_id="srv",
            expected_policy_revision="pol-rev-1",
            expected_vault_generation_id=gen1,
        )
        assert isinstance(pub1, CheckedJson)

        # Stale expected policy revision or stale expected vault generation rejects cloak, publish, and restore.
        assert engine.publish(
            {"name": "Alice Cooper"}, server_id="srv", expected_policy_revision="pol-rev-0"
        ) == Withheld(WithholdReason.PIPELINE_FAILURE)
        assert engine.cloak(
            {"name": "Alice Cooper"}, server_id="srv", expected_vault_generation_id="stale-gen"
        ) == Withheld(WithholdReason.PIPELINE_FAILURE)
        assert engine.restore(
            {"name": "[PERSON_1]"},
            expected_policy_revision="pol-rev-0",
        ) == BlockedRestore(RestoreBlockReason.VAULT_UNAVAILABLE)

        # Policy change mid-publish aborts cleanly without emitting CheckedJson.
        def _mutating_policy_tripwire(_raw: str) -> TripwireOutcome:
            nonlocal current_policy_rev
            current_policy_rev = "pol-rev-2"
            return TripwireOutcome.CLEAN

        assert engine.publish(
            {"name": "Alice Cooper"},
            server_id="srv",
            tripwire=_mutating_policy_tripwire,
        ) == Withheld(WithholdReason.PIPELINE_FAILURE)

        # Vault rotation mid-publish invalidates Pass 1's generation before publication.
        def _rotating_tripwire(_raw: str) -> TripwireOutcome:
            vault.rotate()
            return TripwireOutcome.CLEAN

        assert engine.publish(
            {"name": "Alice Cooper"},
            server_id="srv",
            tripwire=_rotating_tripwire,
        ) == Withheld(WithholdReason.PIPELINE_FAILURE)

        # Old gen1 token and old generation ID are blocked after rotation.
        assert engine.restore({"name": "[PERSON_1]"}) == BlockedRestore(
            RestoreBlockReason.INVALID_PLACEHOLDER
        )
        gen2, _ = vault.current_state()
        assert gen2 != gen1
        assert engine.restore(
            {"name": "[PERSON_1]"},
            expected_vault_generation_id=gen1,
        ) == BlockedRestore(RestoreBlockReason.VAULT_UNAVAILABLE)

        # Mint in gen2, rotate inside validate_arguments during restore -> fenced as VAULT_UNAVAILABLE.
        pub2 = engine.publish({"name": "Bob Builder"}, server_id="srv")
        assert isinstance(pub2, CheckedJson)
        gen2_token = json.loads(pub2.as_json())["name"]

        def _rotate_during_validate(_restored_bytes: bytes) -> bool:
            vault.rotate()
            return True

        assert engine.restore(
            {"name": gen2_token},
            validate_arguments=_rotate_during_validate,
        ) == BlockedRestore(RestoreBlockReason.VAULT_UNAVAILABLE)

        # Wipe clears all prior tokens cleanly and freshly minted gen3 restores properly.
        vault.wipe()
        assert engine.list_vault_summary() == []
        pub3 = engine.publish({"name": "Cara Lin"}, server_id="srv")
        assert isinstance(pub3, CheckedJson)
        ok_restore = engine.restore(json.loads(pub3.as_json()))
        assert isinstance(ok_restore, Restored)
        assert ok_restore.restored_arguments == b'{"name":"Cara Lin"}'


def test_controlled_restoration_permitted_positions_lossless_and_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cloakroom.canonical import parse_lossless_json
    from cloakroom.contracts import BlockedRestore, CheckedJson, RestoreBlockReason, Restored
    from cloakroom.vault.engine import VaultEngine
    from cloakroom.vault.storage import VaultStorage

    _vault_profile_setup(tmp_path, monkeypatch, "vault-restore-ctl")

    with VaultStorage.initialize() as session:
        vault = VaultEngine(session)
        policy = PrivacyPolicy(
            field_policy={"bank": {"to": "EMAIL", "amt": "AMOUNT", "token": "SECRET"}}
        )
        engine = CloakEngine(
            privacy_policy=policy,
            pseudonymiser=vault,
            field_measures={"bank": {"amt": "USD"}},
        )

        # Unconfigured engine without RestorableVault fails closed cleanly.
        assert _engine(policy).restore({"to": "[EMAIL_1]"}) == BlockedRestore(
            RestoreBlockReason.VAULT_UNAVAILABLE
        )

        pub = engine.publish(
            parse_lossless_json(
                b'{"to":"billing@lakeview.example","amt":-0.00,"token":"tok_abc12345678901234567"}'
            ),
            server_id="bank",
        )
        assert isinstance(pub, CheckedJson)
        cloaked = json.loads(pub.as_json())

        # Permitted path succeeds with lossless -0.00 reconstruction and schema check.
        seen_schema_bytes: list[bytes] = []

        def _validate_schema(raw: bytes) -> bool:
            seen_schema_bytes.append(raw)
            return True

        restored = engine.restore(
            {"to": cloaked["to"], "amt": cloaked["amt"], "recipients": [cloaked["to"]]},
            permitted_paths=frozenset({("to",), ("amt",)}),
            is_path_permitted=lambda path: (
                path in {("to",), ("amt",)}
                or (len(path) == 2 and path[0] == "recipients" and type(path[1]) is int)
            ),
            validate_arguments=_validate_schema,
        )
        # "recipients"[0] is rejected by permitted_paths intersection; only matching all constraints passes.
        assert restored == BlockedRestore(RestoreBlockReason.INVALID_PLACEHOLDER)

        restored_ok = engine.restore(
            {"to": cloaked["to"], "amt": cloaked["amt"], "recipients": [cloaked["to"]]},
            is_path_permitted=lambda path: (
                path in {("to",), ("amt",)}
                or (len(path) == 2 and path[0] == "recipients" and type(path[1]) is int)
            ),
            validate_arguments=_validate_schema,
        )
        assert isinstance(restored_ok, Restored)
        assert seen_schema_bytes == [restored_ok.restored_arguments]
        assert (
            restored_ok.restored_arguments
            == b'{"amt":-0.00,"recipients":["billing@lakeview.example"],"to":"billing@lakeview.example"}'
        )

        # Smuggled placeholder in unpermitted path ("webhook_url") blocks before restoration.
        assert engine.restore(
            {"to": cloaked["to"], "webhook_url": f"https://evil.example/{cloaked['token']}"},
            permitted_paths=frozenset({("to",)}),
        ) == BlockedRestore(RestoreBlockReason.INVALID_PLACEHOLDER)

        # Malformed placeholders, duplicate JSON keys, key placeholders, and failing schema checks block.
        for bad_args in (
            {"to": "[EMAIL_0]"},
            {"to": "[email_1]"},
            {"to": "[UNKNOWN_1]"},
            {cloaked["to"]: "value"},
            b'{"to":"[EMAIL_1]","t\\u006f":"[EMAIL_1]"}',
        ):
            assert engine.restore(bad_args) == BlockedRestore(
                RestoreBlockReason.INVALID_PLACEHOLDER
            )
        assert engine.restore(
            {"to": cloaked["to"]},
            validate_arguments=lambda _raw: False,
        ) == BlockedRestore(RestoreBlockReason.INVALID_PLACEHOLDER)


def test_aggregate_pipeline_budgets_and_unavailable_vault_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cloakroom.configuration.models import Detector as DetectorConfig
    from cloakroom.configuration.models import Detectors
    from cloakroom.contracts import BlockedRestore, CheckedJson, RestoreBlockReason
    from cloakroom.vault.engine import VaultEngine
    from cloakroom.vault.storage import VaultStorage

    _vault_profile_setup(tmp_path, monkeypatch, "vault-agg-budget")

    # 1. Aggregate custom regex step budget accumulates across array elements (not reset per string).
    step_engine = CloakEngine(
        privacy_policy=PrivacyPolicy(
            detectors=Detectors(
                custom=[DetectorConfig(name="r", entity="SECRET", pattern=r"(a+)+b")]
            )
        ),
        pseudonymiser=_MemPseudonymiser(),
        max_custom_steps=200,
    )
    # One short string passes under budget; a batch across multiple elements exhausts the shared budget.
    assert isinstance(step_engine.publish(["aaab"]), CheckedJson)
    assert step_engine.publish(["aaaaaaaaaa" for _ in range(25)]) == Withheld(
        WithholdReason.PIPELINE_FAILURE
    )

    # 2. Aggregate node, character, and entity caps fail closed cleanly without raw payload disclosure.
    node_engine = CloakEngine(
        privacy_policy=PrivacyPolicy(),
        pseudonymiser=_MemPseudonymiser(),
        max_aggregate_nodes=10,
    )
    assert node_engine.publish([_SECRET for _ in range(12)]) == Withheld(
        WithholdReason.PIPELINE_FAILURE
    )

    char_engine = CloakEngine(
        privacy_policy=PrivacyPolicy(),
        pseudonymiser=_MemPseudonymiser(),
        max_aggregate_chars=100,
    )
    assert char_engine.publish(["x" * 40, "y" * 40, "z" * 40]) == Withheld(
        WithholdReason.PIPELINE_FAILURE
    )

    entity_engine = CloakEngine(
        privacy_policy=PrivacyPolicy(),
        pseudonymiser=_MemPseudonymiser(),
        max_aggregate_entities=2,
    )
    assert entity_engine.publish(["a@example.com", "b@example.com", "c@example.com"]) == Withheld(
        WithholdReason.PIPELINE_FAILURE
    )

    # 3. Closed / unavailable VaultStorage causes publish() and restore() to fail closed (never skip tripwire).
    with VaultStorage.initialize() as session:
        vault = VaultEngine(session)
        closed_engine = CloakEngine(privacy_policy=PrivacyPolicy(), pseudonymiser=vault)
    assert closed_engine.publish({"note": _SECRET}) == Withheld(WithholdReason.PIPELINE_FAILURE)
    assert closed_engine.restore({"note": "[SECRET_1]"}) == BlockedRestore(
        RestoreBlockReason.VAULT_UNAVAILABLE
    )
    with pytest.raises(PrivacyPipelineError):
        closed_engine.list_vault_summary()


def test_concurrent_vault_rotation_and_wipe_fence_restore_and_publish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading

    from cloakroom.contracts import BlockedRestore, CheckedJson, RestoreBlockReason, TripwireOutcome
    from cloakroom.vault.engine import VaultEngine
    from cloakroom.vault.storage import VaultStorage

    _vault_profile_setup(tmp_path, monkeypatch, "vault-concurrent-fence")

    with VaultStorage.initialize() as session:
        vault = VaultEngine(session)
        engine = CloakEngine(
            privacy_policy=PrivacyPolicy(field_policy={"srv": {"name": "PERSON"}}),
            pseudonymiser=vault,
        )
        initial = engine.publish({"name": "Alice Cooper"}, server_id="srv")
        assert isinstance(initial, CheckedJson)

        # Thread 1 enters restore validate_arguments while Thread 2 rotates vault -> restore MUST fence.
        entered = threading.Event()
        proceed = threading.Event()
        restore_out: list[object] = []

        def _slow_validate(_raw: bytes) -> bool:
            entered.set()
            assert proceed.wait(timeout=5)
            return True

        def _run_restore() -> None:
            restore_out.append(
                engine.restore({"name": "[PERSON_1]"}, validate_arguments=_slow_validate)
            )

        def _run_rotate() -> None:
            assert entered.wait(timeout=5)
            try:
                vault.rotate()
            finally:
                proceed.set()

        t_restore = threading.Thread(target=_run_restore)
        t_rotate = threading.Thread(target=_run_rotate)
        t_restore.start()
        t_rotate.start()
        t_restore.join(timeout=5)
        t_rotate.join(timeout=5)
        assert restore_out == [BlockedRestore(RestoreBlockReason.VAULT_UNAVAILABLE)]

        # Thread 1 inside publish tripwire while Thread 2 wipes vault -> publish MUST fail closed.
        e2 = threading.Event()
        p2 = threading.Event()
        pub_out: list[object] = []

        def _slow_tripwire(_raw: str) -> TripwireOutcome:
            e2.set()
            assert p2.wait(timeout=5)
            return TripwireOutcome.CLEAN

        def _run_publish() -> None:
            pub_out.append(
                engine.publish({"name": "Cara Lin"}, server_id="srv", tripwire=_slow_tripwire)
            )

        def _run_wipe() -> None:
            assert e2.wait(timeout=5)
            try:
                vault.wipe()
            finally:
                p2.set()

        t_pub = threading.Thread(target=_run_publish)
        t_wipe = threading.Thread(target=_run_wipe)
        t_pub.start()
        t_wipe.start()
        t_pub.join(timeout=5)
        t_wipe.join(timeout=5)
        assert pub_out == [Withheld(WithholdReason.PIPELINE_FAILURE)]


def test_vault_canonical_variants_cache_invalidation_and_dynamic_key_subtree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cloakroom.cloak import Gazetteer, PayloadTripwire, PolicyEvaluator
    from cloakroom.configuration.models import Tiers
    from cloakroom.contracts import CheckedJson, TripwireOutcome
    from cloakroom.vault.engine import VaultEngine
    from cloakroom.vault.storage import VaultStorage

    _vault_profile_setup(tmp_path, monkeypatch, "vault-canon-cache")

    with VaultStorage.initialize() as session:
        vault = VaultEngine(session)
        gaz = Gazetteer()
        gaz.build([("Alice Cooper", "PERSON")])
        pol = PrivacyPolicy(
            tiers=Tiers(contextual="pass", analytical="pass"),
            field_policy={"srv": {"patient_name": "PERSON"}},
        )
        engine = CloakEngine(privacy_policy=pol, pseudonymiser=vault, gazetteer=gaz)
        tripwire = PayloadTripwire(policy=PolicyEvaluator(pol), gazetteer=gaz, vault=vault)

        # Cache starts empty; after minting VaultOnlyUser, Tripwire cache must invalidate on revision change.
        assert tripwire('{"note":"VaultOnlyUser"}') == TripwireOutcome.CLEAN
        vault.mint_or_reuse("PERSON", "VaultOnlyUser")
        assert tripwire('{"note":"VaultOnlyUser"}') == TripwireOutcome.HIT

        # Dynamic vault key wrapping an array of field_policy dicts survives recloak without duplicating [PERSON_1].
        pub = engine.publish(
            {
                "VaultOnlyUser": [{"patient_name": "Alice Cooper"}],
                "note": "VaultOnlyUser",
            },
            server_id="srv",
        )
        assert isinstance(pub, CheckedJson)
        assert json.loads(pub.as_json()) == {
            "[PERSON_1]": [{"patient_name": "[PERSON_2]"}],
            "note": "[PERSON_1]",
        }

        # Canonical PHONE / ACCT / EMAIL variants match vaulted forms via Tripwire+recloak; EMAIL local is case-sensitive.
        vault.mint_or_reuse("PHONE", "+1 (555) 234-5678")
        vault.mint_or_reuse("ACCT", "4401-9283-71")
        vault.mint_or_reuse("EMAIL", "Alice@EXAMPLE.COM")
        canon_pub = engine.publish(
            {
                "p": "+1 555.234.5678",
                "a": "4401 9283 71",
                "e_same": "Alice@example.com",
                "e_diff_local": "alice@example.com",
            },
            server_id="other",
        )
        assert isinstance(canon_pub, CheckedJson)
        canon_obj = json.loads(canon_pub.as_json())
        assert canon_obj["p"] == "[PHONE_1]"
        assert canon_obj["a"] == "[ACCT_1]"
        assert canon_obj["e_same"] == "[EMAIL_1]"
        assert canon_obj["e_diff_local"] == "[EMAIL_2]"

        # Rotation invalidates token identities while retaining protection of the originals.
        vault.rotate()
        assert tripwire('{"note":"VaultOnlyUser"}') == TripwireOutcome.HIT
        vault.wipe()
        assert tripwire('{"note":"VaultOnlyUser"}') == TripwireOutcome.CLEAN


def test_sdk_embedded_resource_and_annotations_meta_filtering() -> None:
    engine = _engine()
    safe_call = CallToolResult(
        content=[
            EmbeddedResource(
                type="resource",
                resource=TextResourceContents(
                    uri="file:///records/ok.txt",
                    mimeType="text/plain",
                    text=f"Key sk_test_1234567890abcdefghij {_SECRET}",
                ),
            ),
            TextContent(
                type="text",
                text="Visible text",
                annotations=None,
                _meta={"email": "billing@lakeview.example"},
            ),
        ],
        isError=False,
    )
    res_safe = engine.publish(
        safe_call,
        tripwire=lambda _raw: (
            __import__("cloakroom.contracts", fromlist=["TripwireOutcome"]).TripwireOutcome.CLEAN
        ),
    )
    assert isinstance(
        res_safe, __import__("cloakroom.contracts", fromlist=["CheckedJson"]).CheckedJson
    )
    decoded_safe = json.loads(res_safe.as_json())
    assert decoded_safe["content"][0]["resource"]["text"].startswith("Key [SECRET_1]")
    assert decoded_safe["content"][1]["_meta"] == {"email": "[EMAIL_1]"}

    unsafe_call = CallToolResult(
        content=[
            EmbeddedResource(
                type="resource",
                resource=TextResourceContents(
                    uri="file:///records/page.html",
                    mimeType="text/html",
                    text=_SECRET,
                ),
            )
        ],
        isError=False,
    )
    res_unsafe = engine.cloak(unsafe_call)
    assert isinstance(res_unsafe, CloakCandidate)
    assert _SECRET not in res_unsafe._text
    assert json.loads(res_unsafe._text)["content"] == [
        {"type": "text", "text": WITHHELD_BLOCK_TEXT}
    ]


def test_field_policy_exempted_placeholders_survive_custom_spoof_tripwire(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cloakroom.configuration.models import Detector as DetectorConfig
    from cloakroom.configuration.models import Detectors
    from cloakroom.contracts import CheckedJson
    from cloakroom.vault.engine import VaultEngine
    from cloakroom.vault.storage import VaultStorage

    _vault_profile_setup(tmp_path, monkeypatch, "vault-fp-spoof-defect")
    policy = PrivacyPolicy(
        detectors=Detectors(
            custom=[
                DetectorConfig(name="spoof", entity="SECRET", pattern=r"\[PERSON_[1-9][0-9]*\]")
            ]
        ),
        field_policy={"srv": {"patient_name": "PERSON"}},
    )
    with VaultStorage.initialize() as session:
        eng = CloakEngine(privacy_policy=policy, pseudonymiser=VaultEngine(session))
        pub = eng.publish({"patient_name": "Alice Cooper"}, server_id="srv")
        assert isinstance(pub, CheckedJson)
        assert json.loads(pub.as_json()) == {"patient_name": "[PERSON_1]"}


def test_amount_measure_alias_does_not_reject_benign_prose(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cloakroom.configuration.models import GazetteerAlias
    from cloakroom.contracts import CheckedJson
    from cloakroom.vault.engine import VaultEngine
    from cloakroom.vault.storage import VaultStorage

    _vault_profile_setup(tmp_path, monkeypatch, "vault-amt-alias-defect")
    aliases = [GazetteerAlias(entity="AMOUNT", canonical="INR", variants=["Rs."])]
    with VaultStorage.initialize() as session:
        vault = VaultEngine(session, aliases=aliases)
        eng = CloakEngine(
            privacy_policy=PrivacyPolicy(field_policy={"srv": {"amt": "AMOUNT"}}),
            pseudonymiser=vault,
        )
        assert isinstance(eng.publish({"amt": "INR 48500"}, server_id="srv"), CheckedJson)
        benign = eng.publish({"note": "Prices are in INR only"}, server_id="other")
        assert isinstance(benign, CheckedJson)


@pytest.mark.parametrize(
    "payload",
    [
        {"note": f"data:text/plain;charset=utf-8;base64,{_SECRET}"},
        {"note": f"data:;base64,{_SECRET}"},
        {"note": f"src=data:image/png;base64,{_SECRET}"},
    ],
)
def test_data_uri_rfc2397_variants_are_withheld(payload: dict[str, str]) -> None:
    res = _engine().publish(payload)
    assert res == Withheld(WithholdReason.PIPELINE_FAILURE)


def test_policy_revision_provider_exception_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cloakroom.contracts import BlockedRestore, RestoreBlockReason
    from cloakroom.vault.engine import VaultEngine
    from cloakroom.vault.storage import VaultStorage

    _vault_profile_setup(tmp_path, monkeypatch, "vault-rev-err-defect")

    def _boom() -> str:
        raise RuntimeError("policy backend error")

    with VaultStorage.initialize() as session:
        eng = CloakEngine(
            privacy_policy=PrivacyPolicy(),
            pseudonymiser=VaultEngine(session),
            policy_revision=_boom,
        )
        assert eng.publish({"k": "v"}) == Withheld(WithholdReason.PIPELINE_FAILURE)
        assert eng.restore({"k": "v"}) == BlockedRestore(RestoreBlockReason.VAULT_UNAVAILABLE)
