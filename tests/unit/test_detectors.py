"""Unit and adversarial regression tests for built-in detectors."""

from __future__ import annotations

import re
import tracemalloc
from collections.abc import Callable

import pytest

from cloakroom.cloak.detectors import (
    Detection,
    Detector,
    _qualifies_generic_secret,
    _resolve_overlaps,
    _validate_luhn,
    _validate_verhoeff,
)
from cloakroom.errors import PrivacyPipelineError

_VERHOEFF_D = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 2, 3, 4, 0, 6, 7, 8, 9, 5),
    (2, 3, 4, 0, 1, 7, 8, 9, 5, 6),
    (3, 4, 0, 1, 2, 8, 9, 5, 6, 7),
    (4, 0, 1, 2, 3, 9, 5, 6, 7, 8),
    (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2),
    (7, 6, 5, 9, 8, 2, 1, 0, 4, 3),
    (8, 7, 6, 5, 9, 3, 2, 1, 0, 4),
    (9, 8, 7, 6, 5, 4, 3, 2, 1, 0),
)
_VERHOEFF_P = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 5, 7, 6, 2, 8, 3, 0, 9, 4),
    (5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
    (8, 9, 1, 6, 0, 4, 3, 5, 2, 7),
    (9, 4, 5, 3, 1, 2, 6, 8, 7, 0),
    (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5),
    (7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)
_VERHOEFF_INV = (0, 4, 3, 2, 1, 5, 6, 7, 8, 9)


def _make_verhoeff(prefix11: str) -> str:
    c = 0
    for index, digit in enumerate(reversed(prefix11)):
        c = _VERHOEFF_D[c][_VERHOEFF_P[(index + 1) % 8][int(digit)]]
    return prefix11 + str(_VERHOEFF_INV[c])


def _make_luhn(prefix: str) -> str:
    total = 0
    for index, digit in enumerate(reversed(prefix)):
        val = int(digit)
        if index % 2 == 0:
            val *= 2
            if val > 9:
                val -= 9
        total += val
    check = (10 - (total % 10)) % 10
    return prefix + str(check)


def test_verhoeff_validation_accepts_valid_and_rejects_invalid_and_unicode() -> None:
    valid = _make_verhoeff("23456789012")
    assert _validate_verhoeff(valid)

    # Corrupt check digit and transpose adjacent digits (Verhoeff catches all transpositions).
    bad_check = valid[:-1] + str((int(valid[-1]) + 1) % 10)
    transposed = valid[:-2] + valid[-1] + valid[-2]
    assert not _validate_verhoeff(bad_check)
    assert not _validate_verhoeff(transposed)
    assert not _validate_verhoeff("000000000000")
    assert not _validate_verhoeff(valid[:-1])
    assert not _validate_verhoeff("२३४५६७८९०१२३")


def test_luhn_validation_accepts_13_to_19_digits_and_rejects_invalid() -> None:
    for prefix in ("411111111111", "37828224631000", "453201511283036", "400012345678901234"):
        valid = _make_luhn(prefix)
        assert _validate_luhn(valid)
        bad = valid[:-1] + str((int(valid[-1]) + 1) % 10)
        assert not _validate_luhn(bad)

    assert not _validate_luhn("0" * 16)
    assert not _validate_luhn(_make_luhn("41111111111"))  # 12 digits (< 13)
    assert not _validate_luhn(_make_luhn("4000123456789012345"))  # 20 digits (> 19)
    assert not _validate_luhn("⁴" * 16)


def test_aadhaar_detection_formats_and_card_prefix_isolation() -> None:
    detector = Detector()
    aadhaar = _make_verhoeff("49123456789")
    grouped_space = f"{aadhaar[:4]} {aadhaar[4:8]} {aadhaar[8:]}"
    grouped_dash = f"{aadhaar[:4]}-{aadhaar[4:8]}-{aadhaar[8:]}"

    assert detector.detect_all(f"IDs: {aadhaar}, {grouped_space}, {grouped_dash}.") == [
        Detection(aadhaar, "GOVID", 5, 17),
        Detection(grouped_space, "GOVID", 19, 33),
        Detection(grouped_dash, "GOVID", 35, 49),
    ]

    # A 16-digit card whose first 12 digits happen to pass Verhoeff must still be detected as ACCT, not GOVID.
    card = _make_luhn(aadhaar + "123")
    card_grouped = f"{card[:4]}-{card[4:8]}-{card[8:12]}-{card[12:]}"
    assert detector.detect_all(f"Card: {card_grouped}") == [
        Detection(card_grouped, "ACCT", 6, 25),
    ]
    assert detector.detect_all(f"Ref: {aadhaar}999") == []


def test_card_detection_groupings_and_non_cards() -> None:
    detector = Detector()
    c13 = _make_luhn("411111111111")
    c15 = _make_luhn("37828224631000")
    c16 = _make_luhn("453201511283036")
    c19 = _make_luhn("400012345678901234")

    amex = f"{c15[:4]} {c15[4:10]} {c15[10:]}"
    visa16 = f"{c16[:4]}-{c16[4:8]}-{c16[8:12]}-{c16[12:]}"
    long19 = f"{c19[:4]} {c19[4:8]} {c19[8:12]} {c19[12:16]} {c19[16:]}"

    assert detector.detect_all(f"{c13}; {amex}; {visa16}; {long19}") == [
        Detection(c13, "ACCT", 0, 13),
        Detection(amex, "ACCT", 15, 32),
        Detection(visa16, "ACCT", 34, 53),
        Detection(long19, "ACCT", 55, 78),
    ]

    # Invalid checksum, 20 digits, and plain analytical amounts/dates must not trigger.
    bad_card = visa16[:-1] + str((int(visa16[-1]) + 1) % 10)
    assert detector.detect_all(f"{bad_card} 12345678901234567890 Rs 48,500 2026-10-15") == []


def test_phone_detection_captures_country_prefixes_and_avoids_account_false_positives() -> None:
    detector = Detector()
    text = (
        "Call 9876543210, +91 9876543210, +91-98765-43210, (+91) 98765 43210, "
        "tel:+1-415-555-0199, or +44 20 7946 0958."
    )
    detections = detector.detect_all(text)
    assert [(d.value, d.entity_type) for d in detections] == [
        ("9876543210", "PHONE"),
        ("+91 9876543210", "PHONE"),
        ("+91-98765-43210", "PHONE"),
        ("(+91) 98765 43210", "PHONE"),
        ("+1-415-555-0199", "PHONE"),
        ("+44 20 7946 0958", "PHONE"),
    ]
    for det in detections:
        assert text[det.start : det.end] == det.value

    # Bare 10-digit account numbers starting < 6, short +amounts, unformatted <10-digit +numbers, and scientific notation pass.
    assert (
        detector.detect_all("Account 4401928371 debited +48500 on +12345678 items 1.5e+10000000")
        == []
    )

    # Space-separated phone numbers and trailing counts must both still be detected.
    assert [(d.value, d.entity_type) for d in detector.detect_all("9876543210 9876543211 2")] == [
        ("9876543210", "PHONE"),
        ("9876543211", "PHONE"),
    ]


def test_pan_ifsc_email_and_secret_detection_and_false_positive_guards() -> None:
    detector = Detector()
    text = (
        "PAN ABCDE1234F, IFSC HDFC0001234, Email billing+v1@lakeview.example., "
        "Key sk_test_1234567890abcdefghijklmnop, GH ghp_1234567890ABCDEFGHIJKLMNOP, "
        "Slack xoxb-1234567890-abcdefg-HIJKLMNOP"
    )
    assert [(d.value, d.entity_type) for d in detector.detect_all(text)] == [
        ("ABCDE1234F", "GOVID"),
        ("HDFC0001234", "ACCT"),
        ("billing+v1@lakeview.example", "EMAIL"),
        ("sk_test_1234567890abcdefghijklmnop", "SECRET"),
        ("ghp_1234567890ABCDEFGHIJKLMNOP", "SECRET"),
        ("xoxb-1234567890-abcdefg-HIJKLMNOP", "SECRET"),
    ]

    # Snake-case identifiers, mid-word suffixes, malformed emails, and placeholders must not false-trigger.
    clean = (
        "api_configuration_loader_helper token_normal_snake_case_name "
        "secret_configuration_loader_helper monkey_1234567890abcdefghijklmn "
        "foo..bar@example.com [PERSON_1] [ACCT_1] [SECRET_1]"
    )
    assert detector.detect_all(clean) == []


def test_secret_qualification_avoids_false_negatives_for_mandatory_masking() -> None:
    detector = Detector()
    payload = (
        "lowercase_api=api_abcdefghijklmnopqrstuvwxyz "
        "lowercase_token=token_abcdefghijklmnopqrstuvwxyz "
        "lowercase_key=key_prod_abcdefghijklmnopqrstuvwxyz "
        "lowercase_secret=secret_abcdefghijklmnopqrstuvwxyz "
        "uppercase_token=TOKEN_ABCDEFGHIJKLMNOPQRSTUVWXYZ "
        "mixed_case_token=token_AbCdEfGhIjKlMnOpQrSt "
        "lower_upper_token=token_aBcDeFgHiJkLmNoPqRsT "
        "nested_auth=auth_token_1234567890abcdefghijklmn "
        "nested_api=my_api_key_1234567890abcdefghijklmn "
        "prefixed_sk=prefix-sk_mock_placeholder_fixture_01 "
        "gh_fg=github_pat_11ABCDEFG0123456789_abcdefghijklmnop "
        "aws_sts=ASIAIOSFODNN7EXAMPLE"
    )
    detections = detector.detect_all(payload)
    assert [(d.value, d.entity_type) for d in detections] == [
        ("api_abcdefghijklmnopqrstuvwxyz", "SECRET"),
        ("token_abcdefghijklmnopqrstuvwxyz", "SECRET"),
        ("key_prod_abcdefghijklmnopqrstuvwxyz", "SECRET"),
        ("secret_abcdefghijklmnopqrstuvwxyz", "SECRET"),
        ("TOKEN_ABCDEFGHIJKLMNOPQRSTUVWXYZ", "SECRET"),
        ("token_AbCdEfGhIjKlMnOpQrSt", "SECRET"),
        ("token_aBcDeFgHiJkLmNoPqRsT", "SECRET"),
        ("token_1234567890abcdefghijklmn", "SECRET"),
        ("api_key_1234567890abcdefghijklmn", "SECRET"),
        ("sk_mock_placeholder_fixture_01", "SECRET"),
        ("github_pat_11ABCDEFG0123456789_abcdefghijklmnop", "SECRET"),
        ("ASIAIOSFODNN7EXAMPLE", "SECRET"),
    ]


def test_overlapping_spans_are_resolved_deterministically() -> None:
    detector = Detector()
    # Email local/domain containing a PAN-like or IFSC-like token is resolved to the longer EMAIL span.
    text = "Contact ABCDE1234F@HDFC0001234.example now"
    detections = detector.detect_all(text)
    assert detections == [
        Detection("ABCDE1234F@HDFC0001234.example", "EMAIL", 8, 38),
    ]

    # Contained SECRET inside EMAIL masks the entire span without leaking characters.
    multi = "sk_live_AbCdEf1234567890GhIjKl-test@example.com"
    assert detector.detect_all(multi) == [
        Detection("sk_live_AbCdEf1234567890GhIjKl-test@example.com", "EMAIL", 0, 47),
    ]

    # Exact-span ties select higher entity priority and outer spans subsume inner spans.
    assert _resolve_overlaps(
        [
            Detection("x", "EMAIL", 0, 30),
            Detection("x", "SECRET", 0, 30),
        ]
    ) == [Detection("x", "SECRET", 0, 30)]
    assert _resolve_overlaps(
        [
            Detection("outer", "EMAIL", 0, 40),
            Detection("left", "ACCT", 2, 20),
            Detection("right", "GOVID", 10, 35),
        ]
    ) == [Detection("outer", "EMAIL", 0, 40)]


def test_partial_overlaps_fail_closed_without_exposing_spans() -> None:
    detector = Detector()
    card = _make_luhn("453201511283036")
    card_spaced = f"{card[:4]} {card[4:8]} {card[8:12]} {card[12:]}"
    aadhaar = _make_verhoeff("49123456789")
    aadhaar_spaced = f"{aadhaar[:4]} {aadhaar[4:8]} {aadhaar[8:]}"

    partial_overlap_payloads = [
        f"{card_spaced}@very-long-domain.example.com",
        f"{aadhaar_spaced}@very-long-domain.example.com",
        "+91 98765 43210@very-long-domain.example.com",
        "+44 20 7946 0958@very-long-domain.example.com",
    ]
    for payload in partial_overlap_payloads:
        with pytest.raises(PrivacyPipelineError) as failure:
            detector.detect_all(payload)
        assert failure.value.__context__ is None


def test_custom_patterns_and_budget_validation_fail_closed() -> None:
    assert Detector(custom_patterns=None).detect_all("") == []
    assert Detector(custom_patterns=[]).detect_all("") == []

    custom_detector = Detector(custom_patterns=[("uhid", "MED_ID", r"[A-Z]{2}-\d{5}")])
    assert custom_detector.detect_all("Order LH-99214 and XX-00001") == [
        Detection("LH-99214", "MED_ID", 6, 14),
        Detection("XX-00001", "MED_ID", 19, 27),
    ]

    with pytest.raises(PrivacyPipelineError) as invalid_failure:
        Detector(custom_patterns=[("broken-secret-pattern", "MED_ID", "[")])
    assert "broken-secret-pattern" not in str(invalid_failure.value)
    assert invalid_failure.value.__context__ is None

    for bad_pattern in (
        r"a*",
        r"(|a)",
        r"(?<=9)a?",
        r"(?=foo)(?:bar)?",
        r"\b",
        r"\1",
        r"(?P<id>a+)",
        r"(?=foo+)",
        r"(?<=a|ab)c",
        r"a{1,200}",
        "   ",
    ):
        with pytest.raises(PrivacyPipelineError) as unsafe_failure:
            Detector(custom_patterns=[("unsafe-rule", "SECRET", bad_pattern)])
        assert unsafe_failure.value.__context__ is None

    for bad_entry in (
        (" ", "MED_ID", r"[A-Z]{2}-\d{4}"),
        ("bad-entity", "UNKNOWN", r"[A-Z]{2}-\d{4}"),
        ("wrong-arity", "MED_ID"),
    ):
        with pytest.raises(PrivacyPipelineError):
            Detector(custom_patterns=[bad_entry])  # type: ignore[list-item]

    with pytest.raises(PrivacyPipelineError):
        Detector(custom_patterns="not-a-sequence")  # type: ignore[arg-type]

    for bad_limit in (0, -5, True):
        with pytest.raises(PrivacyPipelineError):
            Detector(max_input_chars=bad_limit)
        with pytest.raises(PrivacyPipelineError):
            Detector(max_scan_matches=bad_limit)
        with pytest.raises(PrivacyPipelineError):
            Detector(max_custom_pattern_chars=bad_limit)
        with pytest.raises(PrivacyPipelineError):
            Detector(max_custom_states=bad_limit)
        with pytest.raises(PrivacyPipelineError):
            Detector(max_custom_steps=bad_limit)

    with pytest.raises(PrivacyPipelineError):
        Detector(custom_patterns=[("too-long", "SECRET", "a" * 20)], max_custom_pattern_chars=10)
    with pytest.raises(PrivacyPipelineError):
        Detector(custom_patterns=[("too-many-states", "SECRET", r"[A-Z]{10}")], max_custom_states=8)


def test_custom_regex_linear_execution_budget_and_overlap_safety() -> None:
    # Catastrophic backtracking pattern executes linearly under Pike NFA and stays bounded.
    redos_detector = Detector(
        custom_patterns=[("redos", "SECRET", r"(a+)+b")],
        max_custom_steps=250_000,
    )
    assert redos_detector.detect_all("a" * 5_000) == []
    assert redos_detector.detect_all("xx " + ("a" * 40) + "b yy") == [
        Detection(("a" * 40) + "b", "SECRET", 3, 44)
    ]

    # Step budget exhaustion fails closed without exposing partial detections.
    tight_detector = Detector(
        custom_patterns=[("wide", "ORG", r"(a+)+b")],
        max_custom_steps=40,
    )
    with pytest.raises(PrivacyPipelineError) as step_failure:
        tight_detector.detect_all("a" * 100)
    assert step_failure.value.__context__ is None

    # Fixed lookarounds, lazy quantifiers, inline flags, and alternation precedence work cleanly.
    rich_detector = Detector(
        custom_patterns=[
            ("prefix_code", "MED_ID", r"(?<![A-Za-z0-9])[A-Z]{3}(?=\d{2})"),
            ("alt_lazy", "ORG", r"(?i)org-[a-z]+?"),
            ("multiline_tag", "GOVID", r"(?m)^TAG-\d{3}$"),
        ]
    )
    assert rich_detector.detect_all("TAG-101\nABC12 xABC12 ORG-ab\nTAG-202") == [
        Detection("TAG-101", "GOVID", 0, 7),
        Detection("ABC", "MED_ID", 8, 11),
        Detection("ORG-a", "ORG", 21, 26),
        Detection("TAG-202", "GOVID", 28, 35),
    ]

    # Custom match subsumed by built-in SECRET preserves full key; crossing overlap fails closed.
    contained_detector = Detector(custom_patterns=[("inner", "ORG", r"[A-Z]{4}\d{4}")])
    secret_text = "token=sk_live_ABCD1234EFGH567890"
    assert contained_detector.detect_all(secret_text) == [
        Detection("sk_live_ABCD1234EFGH567890", "SECRET", 6, 32)
    ]

    crossing_detector = Detector(custom_patterns=[("cross", "ORG", r"9876-PART")])
    with pytest.raises(PrivacyPipelineError) as cross_failure:
        crossing_detector.detect_all("Call 9876549876-PART")
    assert cross_failure.value.__context__ is None

    # Shared match budget covers built-in and custom detections together.
    shared_budget_detector = Detector(
        custom_patterns=[("tag", "MED_ID", r"ID-\d{4}")],
        max_scan_matches=2,
    )
    assert len(shared_budget_detector.detect_all("ID-1001 billing@acme.example")) == 2
    with pytest.raises(PrivacyPipelineError):
        shared_budget_detector.detect_all("ID-1001 ID-1002 billing@acme.example")


def test_custom_regex_stamp_collision_drops_lookbehind_matches() -> None:
    detector_a = Detector(custom_patterns=[("rule_a", "SECRET", r"(?m)c??(?<=a)b")])
    assert detector_a.detect_all("111c 2bc1_cab1b_b1") == [
        Detection("b", "SECRET", 12, 13),
    ]

    detector_b = Detector(custom_patterns=[("rule_b", "MED_ID", r"b??(?<=a)b{1,2}b*")])
    assert detector_b.detect_all("babbcbaab__a_a_b\ncb1") == [
        Detection("bb", "MED_ID", 2, 4),
        Detection("b", "MED_ID", 8, 9),
    ]


def test_bounded_input_size_and_scanning_work_fail_closed() -> None:
    default_detector = Detector()
    assert default_detector.detect_all("a" * 1_048_576) == []
    with pytest.raises(PrivacyPipelineError) as size_failure:
        default_detector.detect_all("a" * 1_048_577)
    assert size_failure.value.__context__ is None

    # Candidate match flood under default 1 MiB input size trips the default scan-work budget.
    with pytest.raises(PrivacyPipelineError) as default_budget_failure:
        default_detector.detect_all("9876543210 " * 10_001)
    assert default_budget_failure.value.__context__ is None

    # Failed-checksum candidates still count toward bounded scan work.
    bounded = Detector(max_input_chars=2_000, max_scan_matches=10)
    assert len(bounded.detect_all("9876543210 " * 10)) == 10
    with pytest.raises(PrivacyPipelineError) as match_failure:
        bounded.detect_all("9876543210 " * 11)
    assert match_failure.value.__context__ is None
    with pytest.raises(PrivacyPipelineError):
        bounded.detect_all("123456789012 " * 11)
    with pytest.raises(PrivacyPipelineError):
        bounded.detect_all("x" * 2_001)


def test_non_string_input_fails_closed() -> None:
    detector = Detector()
    with pytest.raises(PrivacyPipelineError) as failure:
        detector.detect_all(b"synthetic-secret-bytes")  # type: ignore[arg-type]
    assert "synthetic-secret-bytes" not in str(failure.value)
    assert failure.value.__context__ is None


def test_adversarial_long_inputs_enforce_deterministic_execution_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    def spy_pipeline(
        pipeline: tuple[tuple[re.Pattern[str], Callable[[re.Match[str]], Detection | None]], ...],
    ) -> tuple[tuple[re.Pattern[str], Callable[[re.Match[str]], Detection | None]], ...]:
        wrapped: list[tuple[re.Pattern[str], Callable[[re.Match[str]], Detection | None]]] = []
        for pattern, matcher in pipeline:

            def _wrapped(
                match: re.Match[str],
                inner: Callable[[re.Match[str]], Detection | None] = matcher,
            ) -> Detection | None:
                nonlocal calls
                calls += 1
                return inner(match)

            wrapped.append((pattern, _wrapped))
        return tuple(wrapped)

    monkeypatch.setattr(Detector, "_PIPELINE", spy_pipeline(Detector._PIPELINE))

    # Input-size limit fails closed prior to invoking any regex candidate matcher.
    calls = 0
    with pytest.raises(PrivacyPipelineError):
        Detector(max_input_chars=1_000).detect_all("x" * 1_001)
    assert calls == 0

    # Long adversarial payloads must not explode into O(N) candidate match storms.
    detector = Detector()
    long_cases: list[tuple[str, int]] = [
        ("sk_" + "a_" * 50_000 + "!", 2),
        ("api_" + "a_" * 50_000 + "!", 2),
        ("api_" + "x" * 100_000 + "!", 2),
        ("user@" + "a." * 20_000 + "example", 2),
        ("user@" + "ab." * 20_000 + "a!", 2),
        ("1234-" * 20_000 + "9999", 2),
        ("9876543210 " * 5_000, 5_000),
    ]
    for payload, max_expected_candidates in long_cases:
        calls = 0
        _, consumed = detector._scan(payload)
        assert consumed == calls <= max_expected_candidates

    # Cross-pattern shared scan budget enforces hard cutoff across mixed candidate types.
    bounded = Detector(max_input_chars=2_000, max_scan_matches=4)
    at_limit = "a@b.cd 9876543210 123456789012 ABCDE1234F"
    calls = 0
    _, consumed = bounded._scan(at_limit)
    assert consumed == calls == 4

    over_limit = at_limit + " HDFC0001234"
    calls = 0
    with pytest.raises(PrivacyPipelineError):
        bounded.detect_all(over_limit)
    assert calls == 4

    # Generic-secret body inspection operates in O(1) extra memory without splitting huge inputs.
    tracemalloc.start()
    try:
        _, baseline = tracemalloc.get_traced_memory()
        assert not _qualifies_generic_secret("a_" * 50_000)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak - baseline < 128 * 1024
