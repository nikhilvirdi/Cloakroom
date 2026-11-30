"""Unit and adversarial regression tests for the Aho-Corasick Gazetteer."""

from __future__ import annotations

import pytest

from cloakroom.cloak import Gazetteer, GazetteerMatch, TextSpan
from cloakroom.configuration.models import (
    Gazetteer as GazetteerConfig,
)
from cloakroom.configuration.models import (
    GazetteerAlias,
    PersonalValues,
    PrivateValue,
)
from cloakroom.errors import PrivacyPipelineError


def test_gazetteer_unicode_expansion_and_contraction_offset_mapping() -> None:
    gaz = Gazetteer()
    gaz.build(
        [
            ("İstanbul", "ADDR"),
            ("Strasse", "ADDR"),
            ("file", "ORG"),
            ("Café", "ORG"),
            ("Aarav Sharma", "PERSON"),
        ]
    )

    text = "In İstanbul and Straße, ﬁle at Cafe\u0301 for Aarav   \n  Sharma!"
    matches = gaz.find_all(text)
    assert matches == [
        GazetteerMatch("İstanbul", "ADDR", 3, 11),
        GazetteerMatch("Straße", "ADDR", 16, 22),
        GazetteerMatch("ﬁle", "ORG", 24, 27),
        GazetteerMatch("Cafe\u0301", "ORG", 31, 36),
        GazetteerMatch("Aarav   \n  Sharma", "PERSON", 41, 58),
    ]
    for match in matches:
        assert text[match.start : match.end] == match.value


def test_gazetteer_rejects_mid_cluster_partial_splits() -> None:
    gaz = Gazetteer()
    gaz.build([("stras", "ORG"), ("f", "ORG"), ("cafe", "ORG")])

    # Expanded ('ß' -> 'ss', 'ﬁ' -> 'fi') and contracted ('e\u0301' -> 'é') clusters cannot split.
    assert gaz.find_all("Straße ﬁle Cafe\u0301") == []


def test_gazetteer_canonical_buckets_and_typed_normalization_parity() -> None:
    gaz = Gazetteer()
    gaz.build(
        [
            ("Dr. Aarav Sharma", "PERSON"),
            ("10 mW", "QUANTITY"),
            ("Alice@EXAMPLE.COM", "EMAIL"),
            ("+1 (555) 234-5678", "PHONE"),
            ("4401-9283-71", "ACCT"),
            ("MRN-4402", "MED_ID"),
            ("Tok-AbC", "SECRET"),
        ]
    )

    # PERSON matches with or without titles; QUANTITY is case-sensitive.
    assert gaz.find_all("Prof. Aarav Sharma saw Mr. Aarav Sharma at 10 mW vs 10 MW") == [
        GazetteerMatch("Aarav Sharma", "PERSON", 6, 18),
        GazetteerMatch("Aarav Sharma", "PERSON", 27, 39),
        GazetteerMatch("10 mW", "QUANTITY", 43, 48),
    ]

    # EMAIL local part is case-sensitive while domain is case-insensitive.
    assert gaz.find_all("Mail Alice@example.com or alice@example.com") == [
        GazetteerMatch("Alice@example.com", "EMAIL", 5, 22),
    ]

    # PHONE allows dots/parens/spaces/dashes; ACCT only allows dashes/spaces; MED_ID nonnumeric exact.
    assert gaz.find_all(
        "tel +1 555.234.5678 acct 4401 9283 71 not 4401.9283.71 MRN-4402 mrn-4402"
    ) == [
        GazetteerMatch("+1 555.234.5678", "PHONE", 4, 19),
        GazetteerMatch("4401 9283 71", "ACCT", 25, 37),
        GazetteerMatch("MRN-4402", "MED_ID", 55, 63),
    ]

    # SECRET is exact case-sensitive and ignores NFKC compatibility folding.
    assert gaz.find_all("Tok-AbC tok-abc \uff34\uff4f\uff4b-\uff21\uff42\uff23") == [
        GazetteerMatch("Tok-AbC", "SECRET", 0, 7),
    ]


def test_gazetteer_boundaries_and_placeholder_spoofing_not_exempted() -> None:
    gaz = Gazetteer()
    gaz.build([("Alice", "PERSON"), ("1234567890", "PHONE"), ("PERSON_1", "SECRET")])

    # Reject mid-word and mid-number fragments while permitting apostrophes, paths, and brackets.
    text = "malice alice2 012345678901 Alice's /Users/Alice/doc [PERSON_1] [Alice]"
    assert gaz.find_all(text) == [
        GazetteerMatch("Alice", "PERSON", 27, 32),
        GazetteerMatch("Alice", "PERSON", 42, 47),
        GazetteerMatch("PERSON_1", "SECRET", 53, 61),
        GazetteerMatch("Alice", "PERSON", 64, 69),
    ]


def test_gazetteer_from_config_aliases_conflicts_duplicates_and_priority() -> None:
    config = GazetteerConfig(
        self=PersonalValues(
            names=["Aarav Sharma", "aarav sharma"],  # Duplicate entries collapse cleanly.
            addresses=["221B Baker St"],
            employer="Lakeview Corp",
        ),
        extra=[
            PrivateValue(value="Jordan", entity="ORG"),
            PrivateValue(value="Jordan", entity="PERSON"),
        ],
        aliases=[
            GazetteerAlias(
                entity="PERSON",
                canonical="Aarav Sharma",
                variants=["A. Sharma", "Dr. A. Sh."],
            )
        ],
    )
    gaz = Gazetteer.from_config(config)
    assert gaz.stage == "gazetteer"

    matches = gaz.find_all("Jordan met A. Sharma and A. Sh. at Lakeview   Corp")
    assert matches == [
        GazetteerMatch("Jordan", "PERSON", 0, 6),  # PERSON beats ORG deterministically.
        GazetteerMatch("A. Sharma", "PERSON", 11, 20),
        GazetteerMatch("A. Sh.", "PERSON", 25, 31),
        GazetteerMatch("Lakeview   Corp", "ORG", 35, 50),
    ]
    assert gaz.scan("Jordan") == [TextSpan("Jordan", "PERSON", 0, 6, explicit=True)]

    # Conflicting intra-entity aliases fail closed even when constructed directly.
    conflicting_aliases = [
        GazetteerAlias(entity="PERSON", canonical="Alice Example", variants=["A. Example"]),
        GazetteerAlias(entity="PERSON", canonical="Bob Example", variants=["a. example"]),
    ]
    with pytest.raises(PrivacyPipelineError) as conflict_err:
        Gazetteer().build([("Alice Example", "PERSON")], aliases=conflicting_aliases)
    assert conflict_err.value.__context__ is None

    # Duplicate canonical group within an entity also fails closed.
    dup_groups = [
        GazetteerAlias(entity="ORG", canonical="Acme", variants=["Acme One"]),
        GazetteerAlias(entity="ORG", canonical="acme", variants=["Acme Two"]),
    ]
    with pytest.raises(PrivacyPipelineError):
        Gazetteer().build([], aliases=dup_groups)


def test_gazetteer_containment_and_crossing_overlap_fail_closed() -> None:
    gaz = Gazetteer()
    gaz.build(
        [
            ("Alice", "PERSON"),
            ("Alice Cooper", "PERSON"),
            ("Cooper", "PERSON"),
            ("John Doe", "PERSON"),
            ("Doe Smith", "ORG"),
        ]
    )

    # Longest enclosing span subsumes both prefix and suffix safely.
    assert gaz.find_all("Welcome Alice Cooper") == [GazetteerMatch("Alice Cooper", "PERSON", 8, 20)]

    # True crossing overlap between two matched entities must fail closed.
    with pytest.raises(PrivacyPipelineError) as overlap_err:
        gaz.find_all("John Doe Smith arrived")
    assert overlap_err.value.__context__ is None


def test_gazetteer_bounds_and_invalid_inputs_fail_closed() -> None:
    gaz = Gazetteer(max_input_chars=32, max_scan_matches=2)
    gaz.build([("Alice", "PERSON")])

    assert gaz.find_all("") == []
    assert gaz.find_all("Alice and Alice") == [
        GazetteerMatch("Alice", "PERSON", 0, 5),
        GazetteerMatch("Alice", "PERSON", 10, 15),
    ]

    with pytest.raises(PrivacyPipelineError):
        gaz.find_all("Alice and Alice and Alice")
    with pytest.raises(PrivacyPipelineError):
        gaz.find_all("a" * 33)
    with pytest.raises(PrivacyPipelineError):
        gaz.find_all("bad\ud800surrogate")
    with pytest.raises(PrivacyPipelineError):
        gaz.find_all(b"Alice")  # type: ignore[arg-type]

    # Empty gazetteer still enforces type and size bounds fail-closed.
    empty_gaz = Gazetteer(max_input_chars=5)
    assert empty_gaz.find_all("hello") == []
    with pytest.raises(PrivacyPipelineError):
        empty_gaz.find_all("hello!")

    for bad_limit in (0, -1, True):
        with pytest.raises(PrivacyPipelineError):
            Gazetteer(max_input_chars=bad_limit)
        with pytest.raises(PrivacyPipelineError):
            Gazetteer(max_scan_matches=bad_limit)
    for bad_entries in ("not-a-seq", [("bad",)], [("   ", "PERSON")], [("ok", "BAD_TYPE")]):
        with pytest.raises(PrivacyPipelineError):
            Gazetteer().build(bad_entries)  # type: ignore[arg-type]


def test_gazetteer_budget_caps_before_materialization() -> None:
    """Budget enforcement must bound per-chunk materialization without dropping valid trailing matches."""
    # 1. Rejected raw substring hits ("tab") must NOT truncate or drop trailing valid matches ("ab").
    gaz_tail = Gazetteer(max_input_chars=10_000, max_scan_matches=5)
    gaz_tail.build([("ab", "ORG")])
    tail_text = ("tab " * 100) + " ab and ab"
    tail_matches = gaz_tail.find_all(tail_text)
    assert [m.value for m in tail_matches] == ["ab", "ab"]
    for m in tail_matches:
        assert tail_text[m.start : m.end] == m.value

    # 2. Tight match budget aborts in early chunks before scanning/materializing full input.
    gaz_exact = Gazetteer(max_input_chars=400_000, max_scan_matches=5)
    gaz_exact.build([("SECRET_TOKEN", "SECRET")])
    exact_bucket = gaz_exact._snapshot[1][-1]
    real_automaton = exact_bucket.automaton
    assert real_automaton is not None
    base_automaton = real_automaton
    chunk_calls: list[tuple[int, int]] = []

    class _SpyAutomaton:
        def find_matches_as_indexes(
            self, haystack: str, overlapping: bool = False
        ) -> list[tuple[int, int, int]]:
            hits = base_automaton.find_matches_as_indexes(haystack, overlapping=overlapping)
            chunk_calls.append((len(haystack), len(hits)))
            return hits

    exact_bucket.automaton = _SpyAutomaton()  # type: ignore[assignment]
    huge_secret_text = " SECRET_TOKEN" * 20_000
    with pytest.raises(PrivacyPipelineError):
        gaz_exact.find_all(huge_secret_text)
    assert len(chunk_calls) == 1
    scanned_chars, materialized_hits = chunk_calls[0]
    assert scanned_chars < 1_000
    assert materialized_hits < 100

    # 3. Ultra-dense overlapping patterns fall back to lazy streaming AC and bound raw work cleanly.
    dense_gaz = Gazetteer(max_input_chars=100_000, max_scan_matches=10)
    dense_gaz.build([("a" * k, "ORG") for k in range(1, 300)])
    assert [m.value for m in dense_gaz.find_all(" aa aaaa ")] == ["aa", "aaaa"]
    with pytest.raises(PrivacyPipelineError):
        dense_gaz.find_all("a" * 5_000)


def test_gazetteer_chunk_boundary_spanning_matches() -> None:
    """Matches straddling internal chunk strides must be detected cleanly without duplicates."""
    from cloakroom.cloak.gazetteer import _MIN_CHUNK_STRIDE

    gaz = Gazetteer(max_input_chars=20_000, max_scan_matches=4)
    gaz.build([("BRIDGE_TOKEN", "ORG")])
    assert gaz.find_all("x " * 127 + "BRIDGE_TOKEN" + " y" * 200) == [
        GazetteerMatch("BRIDGE_TOKEN", "ORG", 254, 266)
    ]
    assert _MIN_CHUNK_STRIDE == 256


def test_gazetteer_unicode_normalization_parity_length_changing_transforms() -> None:
    """Cluster-by-cluster normalization must match vault normalize_entity including Hangul Jamo."""
    from cloakroom.vault.identity import normalize_entity

    gaz = Gazetteer()
    gaz.build(
        [
            ("ßtraße", "ADDR"),  # German sharp-s: casefold ß→ss, Straße→Strasse
            ("ﬁrst Corp", "ORG"),  # Latin ligature fi: NFKC ﬁ→fi
            ("Café", "ORG"),  # e + combining acute: NFC contracts to é
            ("각", "ORG"),  # Hangul syllable: decomposed L+V+T and LV+T must match
            ("가", "ORG"),  # Compatibility Jamo under NFKC composes to 가
            ("각 10", "QUANTITY"),  # QUANTITY uses NFC-only Jamo composition
            ("10 mW", "QUANTITY"),  # QUANTITY: NFC-only, case-sensitive
        ]
    )

    result1 = gaz.find_all("SStrasse str ßtraße test")
    assert result1 == [
        GazetteerMatch("SStrasse", "ADDR", 0, 8),
        GazetteerMatch("ßtraße", "ADDR", 13, 19),
    ]
    for m in result1:
        assert "SStrasse str ßtraße test"[m.start : m.end] == m.value

    # ﬁ→fi, e+\u0301→é, Hangul L+V+T ('\u1100\u1161\u11a8'), LV+T ('\uac00\u11a8'), Compat ('\u3131\u314f')
    unicode_text = "ﬁrst Corp met Cafe\u0301 in \u1100\u1161\u11a8 and \uac00\u11a8 and \u3131\u314f at first Corp"
    assert gaz.find_all(unicode_text) == [
        GazetteerMatch("ﬁrst Corp", "ORG", 0, 9),
        GazetteerMatch("Cafe\u0301", "ORG", 14, 19),
        GazetteerMatch("\u1100\u1161\u11a8", "ORG", 23, 26),
        GazetteerMatch("\uac00\u11a8", "ORG", 31, 33),
        GazetteerMatch("\u3131\u314f", "ORG", 38, 40),
        GazetteerMatch("first Corp", "ORG", 44, 54),
    ]
    assert normalize_entity("ORG", "\u1100\u1161\u11a8") == "각"
    assert normalize_entity("ORG", "\u3131\u314f") == "가"

    # QUANTITY composes conjoining Jamo via NFC and stays case-sensitive.
    assert gaz.find_all("\u1100\u1161\u11a8 10 vs 10 mW vs 10 MW") == [
        GazetteerMatch("\u1100\u1161\u11a8 10", "QUANTITY", 0, 6),
        GazetteerMatch("10 mW", "QUANTITY", 10, 15),
    ]


def test_gazetteer_digit_separator_overpermissiveness_filtered_by_verify() -> None:
    """Over-permissive _DIGIT_SEPARATORS must not cause false positives for ACCT/GOVID/MED_ID.

    _project_digits accepts '().-' as separators for all digit entities, but vault's
    normalize_entity uses only '-' for ACCT/GOVID/MED_ID.  The _verify_normalized_equal
    callback must filter any match whose projected form does not round-trip through the
    vault canonicalizer to the registered key.
    """
    gaz = Gazetteer()
    gaz.build(
        [
            ("12345678", "ACCT"),  # Canonical: digits only
            ("+12345678901", "PHONE"),  # PHONE allows ().-
        ]
    )

    # Dash-separated ACCT is accepted (vault normalises dash away).
    assert gaz.find_all("acct 1234-5678") == [GazetteerMatch("1234-5678", "ACCT", 5, 14)]

    # Dot-separated ACCT is NOT accepted: vault preserves dot → key mismatch.
    assert gaz.find_all("acct 1234.5678") == []

    # Parenthesis-separated ACCT is NOT accepted for the same reason.
    assert gaz.find_all("acct 1234(5678") == []

    # PHONE with dot separators IS accepted (vault normalises dots for PHONE).
    assert gaz.find_all("call +1.234.567.8901 now") == [
        GazetteerMatch("+1.234.567.8901", "PHONE", 5, 20)
    ]
