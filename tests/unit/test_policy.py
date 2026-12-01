"""Unit tests for policy engine (A-04).

Tests cover 100% branch coverage of policy/engine.py with table-driven approach
for all policy matrix rules.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from cloakroom.errors import PolicyError
from cloakroom.policy.egress import (
    check_destinations,
    detect_homoglyph,
    extract_destinations,
    normalize_domain,
)
from cloakroom.policy.engine import PolicyEngine
from cloakroom.policy.taint import TaintTracker, check_declassification_grant
from cloakroom.ports.types import (
    Confidentiality,
    DeclassificationGrant,
    HandleMetadata,
    Integrity,
    PolicyAction,
    ReversibilityClass,
    SinkClass,
    TaintSource,
    ToolBinding,
)


class TestEgressExtraction:
    """Test egress destination extraction and normalization."""

    def test_extract_single_destination(self) -> None:
        """Extract single destination from simple field."""
        args = {"to": "alice@example.com"}
        destinations = extract_destinations(args, ("to",))
        assert destinations == ("alice@example.com",)

    def test_extract_nested_destination(self) -> None:
        """Extract destination from nested field path."""
        args = {"recipient": {"email": "bob@test.org"}}
        destinations = extract_destinations(args, ("recipient.email",))
        assert destinations == ("bob@test.org",)

    def test_extract_list_destinations(self) -> None:
        """Extract multiple destinations from list field."""
        args = {"recipients": ["a@x.com", "b@y.com"]}
        destinations = extract_destinations(args, ("recipients",))
        assert set(destinations) == {"a@x.com", "b@y.com"}

    def test_extract_missing_field(self) -> None:
        """Missing field returns empty tuple."""
        args = {"other": "value"}
        destinations = extract_destinations(args, ("nonexistent",))
        assert destinations == ()

    def test_normalize_ascii_domain(self) -> None:
        """ASCII domain normalization is identity."""
        assert normalize_domain("example.com") == "example.com"

    def test_normalize_unicode_domain(self) -> None:
        """Unicode domain encodes to punycode."""
        normalized = normalize_domain("münchen.de")
        assert normalized.startswith("xn--")

    def test_normalize_invalid_domain_raises(self) -> None:
        """Invalid IDNA encoding raises PolicyError."""
        with pytest.raises(PolicyError):
            normalize_domain("invalid..domain")

    def test_detect_homoglyph_mixed_scripts(self) -> None:
        """Mixed Latin and Cyrillic triggers homoglyph warning."""
        # Cyrillic 'a' (U+0430) looks like Latin 'a'
        assert detect_homoglyph("p\u0430ypal.com") is True

    def test_detect_homoglyph_single_script(self) -> None:
        """Single script has no homoglyph."""
        assert detect_homoglyph("paypal.com") is False

    def test_check_destinations_trusted(self) -> None:
        """Trusted destination has no flags."""
        trusted: frozenset[str] = frozenset(["alice@example.com"])
        flags = check_destinations(("alice@example.com",), trusted)
        assert flags == ()

    def test_check_destinations_unknown(self) -> None:
        """Unknown destination flagged."""
        trusted = frozenset(["alice@example.com"])
        flags = check_destinations(("evil@unknown.com",), trusted)
        assert "UNKNOWN_DOMAIN" in flags

    def test_check_destinations_homoglyph(self) -> None:
        """Homoglyph spoofing flagged."""
        trusted: frozenset[str] = frozenset()
        # Mixed scripts
        flags = check_destinations(("p\u0430ypal.com",), trusted)
        assert "HOMOGLYPH_WARNING" in flags


class TestTaintTracker:
    """Test per-session taint tracking."""

    def test_add_and_get_sources(self) -> None:
        """Add sources and retrieve active ones."""
        tracker = TaintTracker()
        source = TaintSource(
            source_id="src1",
            tool_id="tool1",
            integrity=Integrity.UNTRUSTED,
            introduced_at=datetime.now(UTC),
        )
        tracker.add_source(source)
        assert tracker.get_active_sources() == (source,)

    def test_dismiss_source_requires_confirmation(self) -> None:
        """Dismiss source requires user_confirmed=True."""
        tracker = TaintTracker()
        source = TaintSource(
            source_id="src1",
            tool_id="tool1",
            integrity=Integrity.UNTRUSTED,
            introduced_at=datetime.now(UTC),
        )
        tracker.add_source(source)

        # user_confirmed=False raises
        with pytest.raises(PolicyError):
            tracker.dismiss_source("src1", user_confirmed=False)

        # user_confirmed=True succeeds
        tracker.dismiss_source("src1", user_confirmed=True)
        assert tracker.get_active_sources() == ()

    def test_dismiss_unknown_source_raises(self) -> None:
        """Dismissing unknown source raises PolicyError."""
        tracker = TaintTracker()
        with pytest.raises(PolicyError):
            tracker.dismiss_source("unknown", user_confirmed=True)

    def test_reset_clean_context_requires_confirmation(self) -> None:
        """Reset requires user_confirmed=True."""
        tracker = TaintTracker()
        source = TaintSource(
            source_id="src1",
            tool_id="tool1",
            integrity=Integrity.UNTRUSTED,
            introduced_at=datetime.now(UTC),
        )
        tracker.add_source(source)

        # user_confirmed=False raises
        with pytest.raises(PolicyError):
            tracker.reset_clean_context(user_confirmed=False)

        # user_confirmed=True succeeds
        tracker.reset_clean_context(user_confirmed=True)
        assert tracker.get_active_sources() == ()

    def test_has_untrusted_taint(self) -> None:
        """Detect UNTRUSTED taint sources."""
        tracker = TaintTracker()
        assert tracker.has_untrusted_taint() is False

        source = TaintSource(
            source_id="src1",
            tool_id="tool1",
            integrity=Integrity.UNTRUSTED,
            introduced_at=datetime.now(UTC),
        )
        tracker.add_source(source)
        assert tracker.has_untrusted_taint() is True

    def test_has_confidential_taint(self) -> None:
        """Detect LOCAL_VERIFIED taint sources."""
        tracker = TaintTracker()
        assert tracker.has_confidential_taint() is False

        source = TaintSource(
            source_id="src1",
            tool_id="tool1",
            integrity=Integrity.LOCAL_VERIFIED,
            introduced_at=datetime.now(UTC),
        )
        tracker.add_source(source)
        assert tracker.has_confidential_taint() is True

    def test_declassification_grant_valid(self) -> None:
        """Valid grant within TTL returns True."""
        now = datetime.now(UTC)
        grant = DeclassificationGrant(
            grant_id="grant1",
            scope="destination",
            target_value="resource_id",
            expires_at=now + timedelta(hours=1),
            approved_by="user@example.com",
        )
        assert (
            check_declassification_grant(
                (grant,), "resource_id", "destination", now
            )
            is True
        )

    def test_declassification_grant_expired(self) -> None:
        """Expired grant returns False."""
        now = datetime.now(UTC)
        past = now - timedelta(hours=2)
        grant = DeclassificationGrant(
            grant_id="grant1",
            scope="destination",
            target_value="resource_id",
            expires_at=past + timedelta(hours=1),
            approved_by="user@example.com",
        )
        assert (
            check_declassification_grant(
                (grant,), "resource_id", "destination", now
            )
            is False
        )

    def test_declassification_grant_wrong_target(self) -> None:
        """Grant for different target returns False."""
        now = datetime.now(UTC)
        grant = DeclassificationGrant(
            grant_id="grant1",
            scope="destination",
            target_value="other_resource",
            expires_at=now + timedelta(hours=1),
            approved_by="user@example.com",
        )
        assert (
            check_declassification_grant(
                (grant,), "resource_id", "destination", now
            )
            is False
        )


class TestPolicyEngine:
    """Test pure policy engine with 100% branch coverage."""

    def _make_binding(
        self,
        r_class: ReversibilityClass = ReversibilityClass.R2,
        sink_class: SinkClass = SinkClass.LOCAL_CLOSED,
        sandboxed_scratch: bool = False,
    ) -> ToolBinding:
        """Helper to create ToolBinding."""
        return ToolBinding(
            server_id="test_server",
            tool_name="test_tool",
            r_class=r_class,
            sink_class=sink_class,
            egress_fields=(),
            snapshot_kind="none",
            snapshot_target=None,
            quiescence_model="unsafe",
            sandboxed_scratch=sandboxed_scratch,
            inverse_tool=None,
            inverse_arg_map={},
            reconcile_probe=None,
            content_policy="withhold_non_text",
            dynamic_description_patterns=(),
        )

    def _make_handle(
        self,
        confidentiality: Confidentiality = Confidentiality.PUBLIC,
        integrity: Integrity = Integrity.LOCAL_VERIFIED,
    ) -> HandleMetadata:
        """Helper to create HandleMetadata."""
        return HandleMetadata(
            handle_token="[SECRET_1]",
            session_id="session1",
            entity_type="file",
            confidentiality=confidentiality,
            integrity=integrity,
            origin_entry_id="entry1",
            allowed_sinks=frozenset([SinkClass.LOCAL_CLOSED]),
        )

    def _make_taint_source(
        self, integrity: Integrity = Integrity.UNTRUSTED, dismissed: bool = False
    ) -> TaintSource:
        """Helper to create TaintSource."""
        return TaintSource(
            source_id="src1",
            tool_id="tool1",
            integrity=integrity,
            introduced_at=datetime.now(UTC),
            dismissed_by_user=dismissed,
        )

    def test_r4_always_requires_approval(self) -> None:
        """Rule 1: R4 always requires approval."""
        engine = PolicyEngine()
        binding = self._make_binding(r_class=ReversibilityClass.R4)

        decision = engine.decide(
            handles=(),
            taint_sources=(),
            grants=(),
            binding=binding,
            egress_destinations=(),
            trusted_contacts=frozenset(),
        )

        assert decision.action == PolicyAction.REQUIRE_APPROVAL
        assert decision.reason_code == "R4_REQUIRES_APPROVAL"

    def test_confidential_to_open_world_hard_deny(self) -> None:
        """Rule 2: CONFIDENTIAL → OPEN_WORLD ⇒ HARD_DENY."""
        engine = PolicyEngine()
        handle = self._make_handle(confidentiality=Confidentiality.CONFIDENTIAL)
        binding = self._make_binding(
            r_class=ReversibilityClass.R0, sink_class=SinkClass.OPEN_WORLD
        )

        decision = engine.decide(
            handles=(handle,),
            taint_sources=(),
            grants=(),
            binding=binding,
            egress_destinations=(),
            trusted_contacts=frozenset(),
        )

        assert decision.action == PolicyAction.HARD_DENY
        assert decision.reason_code == "CONFIDENTIAL_TO_OPEN_WORLD"

    def test_confidential_untrusted_to_external_hard_deny(self) -> None:
        """Rule 3: CONFIDENTIAL + UNTRUSTED → untrusted EXTERNAL ⇒ HARD_DENY."""
        engine = PolicyEngine()
        handle = self._make_handle(confidentiality=Confidentiality.CONFIDENTIAL)
        taint = self._make_taint_source(integrity=Integrity.UNTRUSTED)
        binding = self._make_binding(r_class=ReversibilityClass.R2)

        decision = engine.decide(
            handles=(handle,),
            taint_sources=(taint,),
            grants=(),
            binding=binding,
            egress_destinations=("evil@unknown.com",),
            trusted_contacts=frozenset(),
        )

        assert decision.action == PolicyAction.HARD_DENY
        assert decision.reason_code == "CONFIDENTIAL_UNTRUSTED_TO_EXTERNAL"
        assert "UNKNOWN_DOMAIN" in decision.destination_flags

    def test_untrusted_to_r2_write_requires_approval(self) -> None:
        """Rule 4: UNTRUSTED → R2 write ⇒ REQUIRE_APPROVAL (no sandbox)."""
        engine = PolicyEngine()
        taint = self._make_taint_source(integrity=Integrity.UNTRUSTED)
        binding = self._make_binding(
            r_class=ReversibilityClass.R2, sandboxed_scratch=False
        )

        decision = engine.decide(
            handles=(),
            taint_sources=(taint,),
            grants=(),
            binding=binding,
            egress_destinations=(),
            trusted_contacts=frozenset(),
        )

        assert decision.action == PolicyAction.REQUIRE_APPROVAL
        assert decision.reason_code == "UNTRUSTED_TO_REVERSIBLE_WRITE"

    def test_untrusted_to_r2_sandboxed_allowed(self) -> None:
        """Rule 4 exception: UNTRUSTED → R2 sandboxed_scratch ⇒ ALLOW."""
        engine = PolicyEngine()
        taint = self._make_taint_source(integrity=Integrity.UNTRUSTED)
        binding = self._make_binding(
            r_class=ReversibilityClass.R2, sandboxed_scratch=True
        )

        decision = engine.decide(
            handles=(),
            taint_sources=(taint,),
            grants=(),
            binding=binding,
            egress_destinations=(),
            trusted_contacts=frozenset(),
        )

        assert decision.action == PolicyAction.ALLOW
        assert decision.reason_code == "TRUSTED_LOCAL_OPERATION"

    def test_trusted_r0_local_closed_allowed(self) -> None:
        """Rule 5: Trusted R0 on LOCAL_CLOSED ⇒ ALLOW."""
        engine = PolicyEngine()
        binding = self._make_binding(
            r_class=ReversibilityClass.R0, sink_class=SinkClass.LOCAL_CLOSED
        )

        decision = engine.decide(
            handles=(),
            taint_sources=(),
            grants=(),
            binding=binding,
            egress_destinations=(),
            trusted_contacts=frozenset(),
        )

        assert decision.action == PolicyAction.ALLOW
        assert decision.reason_code == "TRUSTED_LOCAL_OPERATION"

    def test_trusted_r2_local_device_allowed(self) -> None:
        """Rule 5: Trusted R2 on LOCAL_DEVICE ⇒ ALLOW."""
        engine = PolicyEngine()
        binding = self._make_binding(
            r_class=ReversibilityClass.R2, sink_class=SinkClass.LOCAL_DEVICE
        )

        decision = engine.decide(
            handles=(),
            taint_sources=(),
            grants=(),
            binding=binding,
            egress_destinations=(),
            trusted_contacts=frozenset(),
        )

        assert decision.action == PolicyAction.ALLOW
        assert decision.reason_code == "TRUSTED_LOCAL_OPERATION"

    def test_r1_confidential_to_open_world_hard_deny(self) -> None:
        """Rule 6: R1 + CONFIDENTIAL + OPEN_WORLD ⇒ HARD_DENY (via Rule 2)."""
        engine = PolicyEngine()
        handle = self._make_handle(confidentiality=Confidentiality.CONFIDENTIAL)
        binding = self._make_binding(
            r_class=ReversibilityClass.R1, sink_class=SinkClass.OPEN_WORLD
        )

        decision = engine.decide(
            handles=(handle,),
            taint_sources=(),
            grants=(),
            binding=binding,
            egress_destinations=(),
            trusted_contacts=frozenset(),
        )

        assert decision.action == PolicyAction.HARD_DENY
        # Rule 2 catches CONFIDENTIAL → OPEN_WORLD before R1-specific logic
        assert decision.reason_code == "CONFIDENTIAL_TO_OPEN_WORLD"

    def test_r1_no_confidential_allowed(self) -> None:
        """Rule 6: R1 without CONFIDENTIAL ⇒ ALLOW."""
        engine = PolicyEngine()
        binding = self._make_binding(r_class=ReversibilityClass.R1)

        decision = engine.decide(
            handles=(),
            taint_sources=(),
            grants=(),
            binding=binding,
            egress_destinations=(),
            trusted_contacts=frozenset(),
        )

        assert decision.action == PolicyAction.ALLOW
        assert decision.reason_code == "UNTRUSTED_READ_ALLOWED"

    def test_r3_requires_approval(self) -> None:
        """Rule 7: R3 ⇒ REQUIRE_APPROVAL."""
        engine = PolicyEngine()
        binding = self._make_binding(r_class=ReversibilityClass.R3)

        decision = engine.decide(
            handles=(),
            taint_sources=(),
            grants=(),
            binding=binding,
            egress_destinations=(),
            trusted_contacts=frozenset(),
        )

        assert decision.action == PolicyAction.REQUIRE_APPROVAL
        assert decision.reason_code == "R3_REQUIRES_APPROVAL"

    def test_dismissed_taint_ignored(self) -> None:
        """Dismissed taint sources don't affect policy."""
        engine = PolicyEngine()
        taint = self._make_taint_source(integrity=Integrity.UNTRUSTED, dismissed=True)
        binding = self._make_binding(r_class=ReversibilityClass.R2)

        decision = engine.decide(
            handles=(),
            taint_sources=(taint,),
            grants=(),
            binding=binding,
            egress_destinations=(),
            trusted_contacts=frozenset(),
        )

        # Without active untrusted taint, R2 on LOCAL_CLOSED should be ALLOW
        assert decision.action == PolicyAction.ALLOW
        assert decision.reason_code == "TRUSTED_LOCAL_OPERATION"

    def test_taint_lineage_included(self) -> None:
        """Taint lineage is included in decision."""
        engine = PolicyEngine()
        taint = self._make_taint_source(integrity=Integrity.UNTRUSTED)
        binding = self._make_binding(r_class=ReversibilityClass.R2)

        decision = engine.decide(
            handles=(),
            taint_sources=(taint,),
            grants=(),
            binding=binding,
            egress_destinations=(),
            trusted_contacts=frozenset(),
        )

        assert len(decision.taint_lineage) > 0
        assert "tool1:src1" in decision.taint_lineage

    def test_untrusted_to_r3_requires_approval(self) -> None:
        """UNTRUSTED → R3 write requires approval (Rule 4 catches it)."""
        engine = PolicyEngine()
        taint = self._make_taint_source(integrity=Integrity.UNTRUSTED)
        binding = self._make_binding(r_class=ReversibilityClass.R3)

        decision = engine.decide(
            handles=(),
            taint_sources=(taint,),
            grants=(),
            binding=binding,
            egress_destinations=(),
            trusted_contacts=frozenset(),
        )

        assert decision.action == PolicyAction.REQUIRE_APPROVAL
        # Rule 4 catches R3 with untrusted taint before Rule 7
        assert decision.reason_code == "UNTRUSTED_TO_REVERSIBLE_WRITE"

    def test_confidential_untrusted_no_external_allowed(self) -> None:
        """CONFIDENTIAL + UNTRUSTED without external egress can be allowed."""
        engine = PolicyEngine()
        handle = self._make_handle(confidentiality=Confidentiality.CONFIDENTIAL)
        taint = self._make_taint_source(integrity=Integrity.UNTRUSTED)
        binding = self._make_binding(
            r_class=ReversibilityClass.R2,
            sink_class=SinkClass.LOCAL_CLOSED,
            sandboxed_scratch=True,
        )

        decision = engine.decide(
            handles=(handle,),
            taint_sources=(taint,),
            grants=(),
            binding=binding,
            egress_destinations=(),  # No external destinations
            trusted_contacts=frozenset(),
        )

        # With sandboxed_scratch and no external destinations, should ALLOW
        assert decision.action == PolicyAction.ALLOW
        assert decision.reason_code == "TRUSTED_LOCAL_OPERATION"

    def test_r0_local_device_allowed(self) -> None:
        """R0 on LOCAL_DEVICE is allowed."""
        engine = PolicyEngine()
        binding = self._make_binding(
            r_class=ReversibilityClass.R0, sink_class=SinkClass.LOCAL_DEVICE
        )

        decision = engine.decide(
            handles=(),
            taint_sources=(),
            grants=(),
            binding=binding,
            egress_destinations=(),
            trusted_contacts=frozenset(),
        )

        assert decision.action == PolicyAction.ALLOW
        assert decision.reason_code == "TRUSTED_LOCAL_OPERATION"

    def test_untrusted_taint_r0_local_closed_no_sandbox_fallback(self) -> None:
        """UNTRUSTED taint with R0 LOCAL_CLOSED without sandboxed_scratch falls to default."""
        engine = PolicyEngine()
        taint = self._make_taint_source(integrity=Integrity.UNTRUSTED)
        binding = self._make_binding(
            r_class=ReversibilityClass.R0,
            sink_class=SinkClass.LOCAL_CLOSED,
            sandboxed_scratch=False,
        )

        decision = engine.decide(
            handles=(),
            taint_sources=(taint,),
            grants=(),
            binding=binding,
            egress_destinations=(),
            trusted_contacts=frozenset(),
        )

        # Rule 5's inner check fails (has_untrusted and not sandboxed_scratch)
        # Falls through to default
        assert decision.action == PolicyAction.REQUIRE_APPROVAL
        assert decision.reason_code == "DEFAULT_REQUIRE_APPROVAL"

    def test_r1_local_closed_allowed(self) -> None:
        """R1 on LOCAL_CLOSED without confidential is allowed."""
        engine = PolicyEngine()
        binding = self._make_binding(
            r_class=ReversibilityClass.R1,
            sink_class=SinkClass.LOCAL_CLOSED,
        )

        decision = engine.decide(
            handles=(),
            taint_sources=(),
            grants=(),
            binding=binding,
            egress_destinations=(),
            trusted_contacts=frozenset(),
        )

        assert decision.action == PolicyAction.ALLOW
        assert decision.reason_code == "UNTRUSTED_READ_ALLOWED"

    def test_r2_untrusted_no_sandboxed_local_device(self) -> None:
        """R2 with untrusted on LOCAL_DEVICE without sandboxed_scratch requires approval."""
        engine = PolicyEngine()
        taint = self._make_taint_source(integrity=Integrity.UNTRUSTED)
        binding = self._make_binding(
            r_class=ReversibilityClass.R2,
            sink_class=SinkClass.LOCAL_DEVICE,
            sandboxed_scratch=False,
        )

        decision = engine.decide(
            handles=(),
            taint_sources=(taint,),
            grants=(),
            binding=binding,
            egress_destinations=(),
            trusted_contacts=frozenset(),
        )

        # Rule 4 applies: UNTRUSTED → R2 without sandboxed_scratch
        assert decision.action == PolicyAction.REQUIRE_APPROVAL
        assert decision.reason_code == "UNTRUSTED_TO_REVERSIBLE_WRITE"

    def test_r1_confidential_local_closed_allowed(self) -> None:
        """R1 + CONFIDENTIAL on LOCAL_CLOSED is allowed (Rule 2 doesn't apply)."""
        engine = PolicyEngine()
        handle = self._make_handle(confidentiality=Confidentiality.CONFIDENTIAL)
        binding = self._make_binding(
            r_class=ReversibilityClass.R1,
            sink_class=SinkClass.LOCAL_CLOSED,
        )

        decision = engine.decide(
            handles=(handle,),
            taint_sources=(),
            grants=(),
            binding=binding,
            egress_destinations=(),
            trusted_contacts=frozenset(),
        )

        # Rule 2 (CONFIDENTIAL → OPEN_WORLD) doesn't apply since sink is LOCAL_CLOSED
        # Rule 6 R1-specific check: confidential but not OPEN_WORLD → allow
        assert decision.action == PolicyAction.ALLOW
        assert decision.reason_code == "UNTRUSTED_READ_ALLOWED"
