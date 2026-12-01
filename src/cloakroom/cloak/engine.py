"""Privacy pipeline engine coordinating filtering, field policies, gazetteer, detectors, tripwire, and restoration."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from hashlib import sha256
from typing import Any, NamedTuple, Protocol, runtime_checkable
from uuid import uuid4

from cloakroom._privacy.custom_regex import StepBudget
from cloakroom._privacy.encoding import _HANDLE_START, _MAX_ENTRIES, _MAX_INVENTORY_BYTES
from cloakroom.canonical import _Number, canonical_object, parse_lossless_json, render_lossless_json
from cloakroom.cloak._spans import TextSpan as TextSpan
from cloakroom.cloak._spans import resolve_overlaps
from cloakroom.cloak.content_filter import ContentFilter, is_supported_media
from cloakroom.cloak.detectors import Detection, Detector
from cloakroom.cloak.escaping import escape_literal_handles, neutralize_untrusted_markdown
from cloakroom.cloak.gazetteer import Gazetteer
from cloakroom.cloak.policy import (
    PolicyEvaluator,
    _FieldProtection,
    tier_for_entity,
    validate_entity_type,
    validate_placeholder,
)
from cloakroom.cloak.tripwire import (
    _DEFAULT_MAX_AGGREGATE_CHARS,
    _DEFAULT_MAX_AGGREGATE_ENTITIES,
    _DEFAULT_MAX_AGGREGATE_MATCHES,
    _DEFAULT_MAX_AGGREGATE_NODES,
    _DEFAULT_MAX_CUSTOM_STEPS,
    DICT_KEY_SENTINEL,
    PayloadTripwire,
    PipelineBudget,
    PipelinePath,
    ProtectedVault,
    SpanIntervals,
    _VaultScanner,
    classify_span_overlap,
    validate_verified_spans,
)
from cloakroom.configuration.models import Entity, GazetteerAlias, PrivacyPolicy
from cloakroom.contracts import (
    BlockedRestore,
    CheckedJson,
    CloakCandidate,
    CloakedEntity,
    CloakResult,
    RestoreBlockReason,
    Restored,
    RestoreResult,
    TripwireOutcome,
    Withheld,
    WithholdReason,
    _OpaqueRecord,
    check_for_publication,
)
from cloakroom.errors import GatewayError, PolicyError, PrivacyPipelineError, VaultError
from cloakroom.ports.types import (
    Confidentiality,
    HandleMetadata,
    Integrity,
    SinkClass,
    ToolBinding,
    VaultRevision,
)
from cloakroom.ports.vault import VaultAllocationPlan

_TreePath = tuple[str | int, ...]
_SpanMap = dict[PipelinePath, SpanIntervals]


class Pseudonymiser(Protocol):
    """Typed boundary for deterministic placeholder minting or reuse (satisfied by VaultEngine)."""

    def mint_or_reuse(
        self,
        entity: Entity,
        value: str | int | bytes,
        *,
        measure: str | None = None,
        date_format: str | None = None,
        identity_scope: str | None = None,
    ) -> str: ...


@runtime_checkable
class RestorableVault(Protocol):
    """Typed boundary for authenticated restoration and vault summary operations."""

    def current_state(self) -> tuple[str, int]: ...

    def is_current_generation(self, generation_id: str) -> bool: ...

    def restore(
        self,
        arguments: object,
        *,
        validate_arguments: Callable[[bytes], bool] | None = None,
        is_path_permitted: Callable[[tuple[str | int, ...]], bool] | None = None,
    ) -> RestoreResult: ...

    def list_vault_summary(self) -> list[dict[str, Any]]: ...


class _CloakAllocation(VaultAllocationPlan, ProtectedVault, Protocol):
    def _mint_historical_date(
        self, value: str, canonical: bytes, *, identity_scope: str | None, generation_id: str
    ) -> str: ...


@runtime_checkable
class _PlanningVault(Pseudonymiser, ProtectedVault, Protocol):
    def preview_mints(
        self,
        session_id: str | None = None,
        *,
        max_entries: int,
        max_bytes: int,
    ) -> _CloakAllocation: ...

    def materialize(
        self, plan: VaultAllocationPlan, issued_handles: tuple[HandleMetadata, ...]
    ) -> VaultRevision: ...


class TextScanner(Protocol):
    """Boundary for text-level detection stages (Gazetteer, detectors, or future NER)."""

    @property
    def stage(self) -> str: ...

    def scan(self, text: str) -> Sequence[TextSpan | Detection]: ...


class _BuiltinDetectorScanner:
    """Adapter exposing ``cloak.detectors.Detector`` through the ``TextScanner`` boundary."""

    stage: str = "detector"

    def __init__(self, detector: Detector, policy: PolicyEvaluator) -> None:
        self._detector = detector
        self._policy = policy

    def scan(self, text: str) -> Sequence[Detection]:
        return self._detector.detect_all(text, should_mask=self._policy.should_mask)

    def scan_with_budget(
        self,
        text: str,
        *,
        step_budget: StepBudget,
        match_budget_consume: Callable[[], None],
        identifiers_only: bool,
    ) -> Sequence[Detection]:
        detections, _ = self._detector._scan(
            text,
            step_budget=step_budget,
            match_budget_consume=match_budget_consume,
            should_mask=(lambda entity: tier_for_entity(entity) == "identifier")
            if identifiers_only
            else self._policy.should_mask,
            resolve=False,
        )
        return detections


class _TaggedSpan(NamedTuple):
    """Candidate text span tagged with its originating pipeline stage."""

    value: str
    entity_type: str
    start: int
    end: int
    explicit: bool
    stage: str
    measure: str | None


@dataclass(repr=False, slots=True)
class _TextAnalysis:
    text: str
    verified: list[tuple[int, int]]
    spans: list[_TaggedSpan]
    numeric: bool
    historical_dates: dict[str, tuple[str, bytes]] = dataclass_field(default_factory=dict)


class CloakPassResult(_OpaqueRecord):
    """Sanitized result paired with provenance entity metadata (never retains raw input)."""

    __slots__ = ("entities", "replaced_blocks", "result")

    result: CloakResult
    entities: tuple[CloakedEntity, ...]
    replaced_blocks: int

    def __init__(
        self,
        result: CloakResult,
        entities: tuple[CloakedEntity, ...] = (),
        *,
        replaced_blocks: int = 0,
    ) -> None:
        object.__setattr__(self, "result", result)
        object.__setattr__(self, "entities", entities)
        object.__setattr__(self, "replaced_blocks", replaced_blocks)


def _canonical_policy_revision(
    policy: PolicyEvaluator,
    detector_rules: Sequence[tuple[str, str, str]],
    extension_revision: str,
) -> str:
    payload = {
        "tiers": [policy.mask_identifiers, policy.mask_contextual, policy.mask_analytical],
        "fields": {srv: dict(fields) for srv, fields in policy.field_policies.items()},
        "detectors": [list(rule) for rule in detector_rules],
        "extensions": extension_revision,
        "field_measures": {srv: dict(fields) for srv, fields in policy.field_measures.items()},
        "field_date_formats": {
            srv: dict(fields) for srv, fields in policy.field_date_formats.items()
        },
    }
    return sha256(b"cloakroom.policy.v1\x00" + canonical_object(payload)).hexdigest()


def _count_tree_nodes(node: object, budget: PipelineBudget) -> None:
    budget.consume_node()
    if type(node) is dict:
        for val in node.values():
            _count_tree_nodes(val, budget)
    elif type(node) is list:
        for item in node:
            _count_tree_nodes(item, budget)


def _sanitize_source(value: object, integrity: Integrity, *, allow_media: bool) -> object:
    def sanitize(text: str) -> str:
        text = _HANDLE_START.sub(lambda match: "⟦" + match[0][1:], text)
        if integrity is Integrity.UNTRUSTED:
            text = neutralize_untrusted_markdown(text)
        return text

    if type(value) is str:
        return sanitize(value)
    if type(value) is list:
        return [_sanitize_source(item, integrity, allow_media=allow_media) for item in value]
    if type(value) is dict:
        if allow_media and is_supported_media(value):
            return value
        result: dict[str, object] = {}
        for key, item in value.items():
            clean = sanitize(key)
            if clean in result:
                raise PrivacyPipelineError() from None
            result[clean] = _sanitize_source(item, integrity, allow_media=allow_media)
        return result
    return value


class CloakEngine:
    """Fail-closed privacy pipeline coordinating filtering, policies, gazetteer, detectors, tripwire, and restoration."""

    def __init__(
        self,
        *,
        privacy_policy: PrivacyPolicy,
        pseudonymiser: Pseudonymiser,
        gazetteer: Gazetteer | None = None,
        detector: Detector | None = None,
        scanners: Sequence[TextScanner] = (),
        include_builtin_detector: bool = True,
        max_custom_steps: int | None = None,
        max_custom_states: int | None = None,
        field_measures: Mapping[str, Mapping[str, str]] | None = None,
        field_date_formats: Mapping[str, Mapping[str, str]] | None = None,
        policy_revision: str | Callable[[], str] | None = None,
        max_aggregate_nodes: int = _DEFAULT_MAX_AGGREGATE_NODES,
        max_aggregate_chars: int = _DEFAULT_MAX_AGGREGATE_CHARS,
        max_aggregate_entities: int = _DEFAULT_MAX_AGGREGATE_ENTITIES,
        max_aggregate_matches: int = _DEFAULT_MAX_AGGREGATE_MATCHES,
    ) -> None:
        self._policy = PolicyEvaluator(
            privacy_policy,
            field_measures=field_measures,
            field_date_formats=field_date_formats,
        )
        self._pseudonymiser = pseudonymiser
        self._filter = ContentFilter()

        if gazetteer is not None and not isinstance(gazetteer, Gazetteer):
            raise PrivacyPipelineError() from None
        if not isinstance(scanners, Sequence) or isinstance(scanners, (str, bytes)):
            raise PrivacyPipelineError() from None
        if max_custom_steps is not None and (
            type(max_custom_steps) is not int or max_custom_steps < 1
        ):
            raise PrivacyPipelineError() from None
        if max_custom_states is not None and (
            type(max_custom_states) is not int or max_custom_states < 1
        ):
            raise PrivacyPipelineError() from None
        for limit in (
            max_aggregate_nodes,
            max_aggregate_chars,
            max_aggregate_entities,
            max_aggregate_matches,
        ):
            if type(limit) is not int or limit < 1:
                raise PrivacyPipelineError() from None

        self._policy_revision_provider: Callable[[], str]
        if type(policy_revision) is str:
            if not policy_revision.strip():
                raise PrivacyPipelineError() from None
            fixed_rev_str = policy_revision
            self._policy_revision_provider = lambda: fixed_rev_str
        elif callable(policy_revision):
            self._policy_revision_provider = policy_revision
        elif policy_revision is not None:
            raise PrivacyPipelineError() from None

        custom_patterns = [
            (rule.name, rule.entity, rule.pattern) for rule in privacy_policy.detectors.custom
        ]

        pipeline_scanners: list[TextScanner] = []
        if gazetteer is not None:
            pipeline_scanners.append(gazetteer)
        pipeline_scanners.extend(scanners)

        active_detector: Detector | None = None
        if detector is not None:
            if type(detector) is not Detector:
                raise PrivacyPipelineError() from None
            active_detector = detector.with_configured_rules(custom_patterns)
            pipeline_scanners.append(_BuiltinDetectorScanner(active_detector, self._policy))
        elif include_builtin_detector:
            detector_kwargs: dict[str, int] = {}
            if max_custom_steps is not None:
                detector_kwargs["max_custom_steps"] = max_custom_steps
            if max_custom_states is not None:
                detector_kwargs["max_custom_states"] = max_custom_states
            active_detector = Detector(custom_patterns=custom_patterns or None, **detector_kwargs)
            pipeline_scanners.append(_BuiltinDetectorScanner(active_detector, self._policy))
        elif custom_patterns:
            # Fail closed instead of silently ignoring configured custom detectors.
            raise PrivacyPipelineError() from None

        if policy_revision is None:
            fixed_revision = _canonical_policy_revision(
                self._policy,
                active_detector.configured_rules if active_detector is not None else (),
                uuid4().hex if scanners or detector is not None else str(include_builtin_detector),
            )
            self._policy_revision_provider = lambda: (
                fixed_revision + ":" + gazetteer.revision
                if gazetteer is not None
                else fixed_revision
            )

        self._scanners: tuple[TextScanner, ...] = tuple(pipeline_scanners)
        self._gazetteer = gazetteer
        self._max_aggregate_nodes = max_aggregate_nodes
        self._max_aggregate_chars = max_aggregate_chars
        self._max_aggregate_entities = max_aggregate_entities
        self._max_aggregate_matches = max_aggregate_matches
        self._max_custom_steps = (
            max_custom_steps
            if max_custom_steps is not None
            else (
                active_detector.max_custom_steps
                if active_detector is not None
                else _DEFAULT_MAX_CUSTOM_STEPS
            )
        )

        vault_aliases: tuple[GazetteerAlias, ...] = ()
        if isinstance(pseudonymiser, ProtectedVault):
            raw_aliases = getattr(pseudonymiser, "aliases", ())
            if isinstance(raw_aliases, tuple) and all(
                isinstance(item, GazetteerAlias) for item in raw_aliases
            ):
                vault_aliases = raw_aliases

        self._identifier_aliases = tuple(
            group for group in vault_aliases if tier_for_entity(group.entity) == "identifier"
        )
        self._tripwire = PayloadTripwire(
            policy=self._policy,
            gazetteer=gazetteer,
            detector=active_detector,
            vault=pseudonymiser if isinstance(pseudonymiser, ProtectedVault) else None,
            aliases=vault_aliases,
            policy_revision_provider=self.policy_revision,
        )

    @property
    def policy(self) -> PolicyEvaluator:
        """Expose validated policy rules for inspection or test assertions."""
        return self._policy

    def policy_revision(self) -> str:
        """Return the current validated policy revision identifier."""
        try:
            rev = self._policy_revision_provider()
        except Exception:
            raise PrivacyPipelineError() from None
        if type(rev) is not str or not rev.strip():
            raise PrivacyPipelineError() from None
        return rev

    def escape_untrusted_text(self, text: str) -> str:
        """
        Escape literal handle-shaped tokens in untrusted text before cloaking.

        Distinguish literal handle-like text from vault-issued placeholders.

        This should be called by the gateway/dispatcher on tool results with
        Integrity.UNTRUSTED before passing them to cloak().

        Args:
            text: Untrusted text that may contain handle-shaped tokens.

        Returns:
            Text with handle-shaped tokens escaped.

        Example:
            >>> engine = CloakEngine(...)
            >>> untrusted = tool_result["content"]
            >>> safe = engine.escape_untrusted_text(untrusted)
            >>> result = engine.cloak(safe, server_id="...", tool_name="...")
        """
        if not text or type(text) is not str:
            return text
        return escape_literal_handles(text)

    def _new_budget(self) -> PipelineBudget:
        return PipelineBudget(
            max_nodes=self._max_aggregate_nodes,
            max_scan_chars=self._max_aggregate_chars,
            max_entities=self._max_aggregate_entities,
            max_scan_matches=self._max_aggregate_matches,
            max_custom_steps=self._max_custom_steps,
        )

    def _current_vault_generation(self) -> str | None:
        if isinstance(self._pseudonymiser, ProtectedVault):
            try:
                generation_id, _ = self._pseudonymiser.current_state()
            except Exception:
                raise PrivacyPipelineError() from None
            if type(generation_id) is not str or not generation_id:
                raise PrivacyPipelineError() from None
            return generation_id
        return None

    def _verify_revisions(
        self,
        *,
        expected_policy_revision: str | None = None,
        expected_vault_generation_id: str | None = None,
    ) -> tuple[str, str | None]:
        current_policy = self.policy_revision()
        if expected_policy_revision is not None and (
            type(expected_policy_revision) is not str or current_policy != expected_policy_revision
        ):
            raise PrivacyPipelineError() from None
        current_gen = self._current_vault_generation()
        if expected_vault_generation_id is not None and (
            type(expected_vault_generation_id) is not str
            or current_gen != expected_vault_generation_id
        ):
            raise PrivacyPipelineError() from None
        return current_policy, current_gen

    def cloak(
        self,
        payload: object,
        *,
        server_id: str = "",
        tool_name: str = "",
        identity_scope: str | None = None,
        expected_policy_revision: str | None = None,
        expected_vault_generation_id: str | None = None,
    ) -> CloakResult:
        """Filter, mask, and encode ``payload`` into a ``CloakCandidate`` or ``Withheld``."""
        return self.cloak_with_metadata(
            payload,
            server_id=server_id,
            tool_name=tool_name,
            identity_scope=identity_scope,
            expected_policy_revision=expected_policy_revision,
            expected_vault_generation_id=expected_vault_generation_id,
        ).result

    def cloak_json(
        self,
        document: bytes | str,
        *,
        server_id: str = "",
        tool_name: str = "",
        identity_scope: str | None = None,
        expected_policy_revision: str | None = None,
        expected_vault_generation_id: str | None = None,
    ) -> CloakResult:
        """Parse UTF-8 JSON losslessly and cloak it, failing closed on malformed input."""
        return self.cloak_json_with_metadata(
            document,
            server_id=server_id,
            tool_name=tool_name,
            identity_scope=identity_scope,
            expected_policy_revision=expected_policy_revision,
            expected_vault_generation_id=expected_vault_generation_id,
        ).result

    def cloak_json_with_metadata(
        self,
        document: bytes | str,
        *,
        server_id: str = "",
        tool_name: str = "",
        identity_scope: str | None = None,
        expected_policy_revision: str | None = None,
        expected_vault_generation_id: str | None = None,
    ) -> CloakPassResult:
        """Parse UTF-8 JSON losslessly and return sanitized output plus provenance metadata."""
        try:
            raw = document.encode("utf-8") if isinstance(document, str) else document
            parsed = parse_lossless_json(raw)
        except (UnicodeError, PolicyError):
            return CloakPassResult(Withheld(WithholdReason.PIPELINE_FAILURE))
        return self.cloak_with_metadata(
            parsed,
            server_id=server_id,
            tool_name=tool_name,
            identity_scope=identity_scope,
            expected_policy_revision=expected_policy_revision,
            expected_vault_generation_id=expected_vault_generation_id,
        )

    def cloak_with_metadata(
        self,
        payload: object,
        *,
        server_id: str = "",
        tool_name: str = "",
        identity_scope: str | None = None,
        expected_policy_revision: str | None = None,
        expected_vault_generation_id: str | None = None,
    ) -> CloakPassResult:
        """Execute content filtering, field policies, and configured scanners fail-closed."""
        try:
            plan = self._allocation_plan(None)
            result, _, _, _ = self._cloak_internal(
                payload,
                server_id=server_id,
                tool_name=tool_name,
                identity_scope=identity_scope,
                verified_paths=frozenset(),
                verified_spans={},
                budget=self._new_budget(),
                expected_policy_revision=expected_policy_revision,
                expected_vault_generation_id=expected_vault_generation_id,
                allocation=plan,
            )
            if plan is not None and type(result.result) is CloakCandidate:
                self._commit_plan(plan, ())
            return result
        except (PrivacyPipelineError, VaultError):
            return CloakPassResult(Withheld(WithholdReason.PIPELINE_FAILURE))

    def _allocation_plan(self, session_id: str | None) -> _CloakAllocation | None:
        vault = self._pseudonymiser
        if isinstance(vault, _PlanningVault):
            return vault.preview_mints(
                session_id, max_entries=_MAX_ENTRIES, max_bytes=_MAX_INVENTORY_BYTES
            )
        if session_id is not None or isinstance(vault, ProtectedVault):
            raise PrivacyPipelineError() from None
        return None

    def _commit_plan(self, plan: _CloakAllocation, issued: tuple[HandleMetadata, ...]) -> None:
        vault = self._pseudonymiser
        if not isinstance(vault, _PlanningVault):
            raise PrivacyPipelineError() from None
        vault.materialize(plan, issued)

    def publish(
        self,
        payload: object,
        *,
        tripwire: Callable[[str], TripwireOutcome] | None = None,
        server_id: str = "",
        tool_name: str = "",
        identity_scope: str | None = None,
        expected_policy_revision: str | None = None,
        expected_vault_generation_id: str | None = None,
        session_id: str | None = None,
        origin_entry_id: str | None = None,
        integrity: Integrity = Integrity.UNTRUSTED,
        binding: ToolBinding | None = None,
    ) -> CheckedJson | Withheld:
        """Verify the exact output before committing any mappings or session handles."""
        try:
            if type(integrity) is not Integrity:
                raise PrivacyPipelineError() from None
            if (session_id is None) != (origin_entry_id is None):
                raise PrivacyPipelineError() from None
            if binding is not None:
                if (
                    type(binding) is not ToolBinding
                    or server_id not in ("", binding.server_id)
                    or tool_name not in ("", binding.tool_name)
                ):
                    raise PrivacyPipelineError() from None
                server_id, tool_name = binding.server_id, binding.tool_name
            allow_media = binding is not None and binding.content_policy == "allow_media"
            budget = self._new_budget()
            gaze = self._gazetteer
            gaze_revision = gaze.revision if gaze is not None else None
            start_policy, start_generation = self._verify_revisions(
                expected_policy_revision=expected_policy_revision,
                expected_vault_generation_id=expected_vault_generation_id,
            )
            allocation = self._allocation_plan(session_id)
        except (PrivacyPipelineError, VaultError):
            return Withheld(WithholdReason.PIPELINE_FAILURE)

        def cloak_pass(
            value: object,
            paths: frozenset[_TreePath],
            spans: _SpanMap,
            *,
            source_integrity: Integrity | None = None,
        ) -> tuple[CloakPassResult, str | None, frozenset[_TreePath], _SpanMap]:
            return self._cloak_internal(
                value,
                server_id=server_id,
                tool_name=tool_name,
                identity_scope=identity_scope,
                verified_paths=paths,
                verified_spans=spans,
                budget=budget,
                expected_policy_revision=start_policy,
                expected_vault_generation_id=start_generation,
                allocation=allocation,
                source_integrity=source_integrity,
                allow_media=allow_media,
            )

        pass1, active_text, active_paths, active_spans = cloak_pass(
            payload, frozenset(), {}, source_integrity=integrity if session_id is not None else None
        )
        entities = {item.placeholder: item for item in pass1.entities}

        def check(text: str) -> TripwireOutcome:
            self._verify_revisions(
                expected_policy_revision=start_policy,
                expected_vault_generation_id=start_generation,
            )
            outcome = self._tripwire.check(
                text,
                expected_text=active_text,
                verified_spans=active_spans,
                expected_policy_revision=start_policy,
                expected_vault_generation_id=start_generation,
                budget=budget,
                plan=allocation,
                allow_media=allow_media,
            )
            return tripwire(text) if outcome is TripwireOutcome.CLEAN and tripwire else outcome

        def recloak(text: str) -> CloakResult:
            nonlocal active_text, active_paths, active_spans
            result, active_text, active_paths, active_spans = cloak_pass(
                parse_lossless_json(text.encode("utf-8")),
                active_paths if text == active_text else frozenset(),
                active_spans if text == active_text else {},
            )
            entities.update((item.placeholder, item) for item in result.entities)
            return result.result

        published = check_for_publication(pass1.result, tripwire=check, recloak=recloak)
        if type(published) is CheckedJson:
            try:
                self._verify_revisions(
                    expected_policy_revision=start_policy,
                    expected_vault_generation_id=start_generation,
                )
                if gaze is not None and gaze.revision != gaze_revision:
                    raise PrivacyPipelineError() from None
                if allocation is not None:
                    issued: tuple[HandleMetadata, ...] = ()
                    if session_id is not None and origin_entry_id is not None:
                        issued = tuple(
                            HandleMetadata(
                                item.placeholder,
                                session_id,
                                item.entity_type,
                                Confidentiality.INTERNAL
                                if item.tier == "analytical"
                                else Confidentiality.CONFIDENTIAL,
                                integrity,
                                origin_entry_id,
                                frozenset({SinkClass.LOCAL_CLOSED}),
                            )
                            for item in entities.values()
                        )
                    self._commit_plan(allocation, issued)
            except (PrivacyPipelineError, VaultError):
                return Withheld(WithholdReason.PIPELINE_FAILURE)
        return published

    def restore(
        self,
        arguments: object,
        *,
        permitted_paths: AbstractSet[_TreePath] | None = None,
        is_path_permitted: Callable[[_TreePath], bool] | None = None,
        validate_arguments: Callable[[bytes], bool] | None = None,
        expected_policy_revision: str | None = None,
        expected_vault_generation_id: str | None = None,
    ) -> RestoreResult:
        """Restore placeholders via the active vault generation with policy and position checks."""
        if not isinstance(self._pseudonymiser, RestorableVault):
            return BlockedRestore(RestoreBlockReason.VAULT_UNAVAILABLE)

        try:
            start_policy_rev, start_gen_id = self._verify_revisions(
                expected_policy_revision=expected_policy_revision,
                expected_vault_generation_id=expected_vault_generation_id,
            )
            if start_gen_id is None:
                return BlockedRestore(RestoreBlockReason.VAULT_UNAVAILABLE)
        except PrivacyPipelineError:
            return BlockedRestore(RestoreBlockReason.VAULT_UNAVAILABLE)

        try:
            canonical_bytes = canonical_object(arguments)
            parsed = parse_lossless_json(canonical_bytes)
            _count_tree_nodes(parsed, self._new_budget())
        except (PolicyError, PrivacyPipelineError):
            return BlockedRestore(RestoreBlockReason.INVALID_PLACEHOLDER)

        path_checker: Callable[[_TreePath], bool] | None = None
        if permitted_paths is not None or is_path_permitted is not None:

            def _is_permitted(path: _TreePath) -> bool:
                if permitted_paths is not None and path not in permitted_paths:
                    return False
                return is_path_permitted(path) if is_path_permitted is not None else True

            path_checker = _is_permitted

        try:
            result = self._pseudonymiser.restore(
                canonical_bytes,
                validate_arguments=validate_arguments,
                is_path_permitted=path_checker,
            )
        except VaultError:
            return BlockedRestore(RestoreBlockReason.VAULT_UNAVAILABLE)
        except Exception:
            return BlockedRestore(RestoreBlockReason.VAULT_UNAVAILABLE)

        if type(result) is not Restored:
            return result

        try:
            self._verify_revisions(
                expected_policy_revision=start_policy_rev,
                expected_vault_generation_id=start_gen_id,
            )
        except PrivacyPipelineError:
            return BlockedRestore(RestoreBlockReason.VAULT_UNAVAILABLE)

        if (
            result.vault_generation_id != start_gen_id
            or not self._pseudonymiser.is_current_generation(start_gen_id)
        ):
            return BlockedRestore(RestoreBlockReason.VAULT_UNAVAILABLE)
        return result

    def list_vault_summary(self) -> list[dict[str, Any]]:
        """Return non-secret placeholder summaries from the active vault generation."""
        if not isinstance(self._pseudonymiser, RestorableVault):
            raise PrivacyPipelineError() from None
        try:
            return self._pseudonymiser.list_vault_summary()
        except Exception:
            raise PrivacyPipelineError() from None

    def _cloak_internal(
        self,
        payload: object,
        *,
        server_id: str,
        tool_name: str,
        identity_scope: str | None,
        verified_paths: frozenset[_TreePath],
        verified_spans: Mapping[PipelinePath, Sequence[tuple[int, int]]],
        budget: PipelineBudget,
        expected_policy_revision: str | None,
        expected_vault_generation_id: str | None,
        allocation: _CloakAllocation | None,
        source_integrity: Integrity | None = None,
        allow_media: bool = False,
    ) -> tuple[CloakPassResult, str | None, frozenset[_TreePath], _SpanMap]:
        if (
            type(server_id) is not str
            or type(tool_name) is not str
            or (
                identity_scope is not None
                and (type(identity_scope) is not str or not identity_scope)
            )
        ):
            return (
                CloakPassResult(Withheld(WithholdReason.PIPELINE_FAILURE)),
                None,
                frozenset(),
                {},
            )
        try:
            gaze = self._gazetteer
            gaze_revision = gaze.revision if gaze is not None else None
            start_policy_rev, start_gen_id = self._verify_revisions(
                expected_policy_revision=expected_policy_revision,
                expected_vault_generation_id=expected_vault_generation_id,
            )
            filtered = self._filter.filter(
                payload,
                consume_node=budget.consume_node,
                consume_chars=budget.consume_chars,
                allow_media=allow_media,
            )

            data = (
                _sanitize_source(filtered.payload, source_integrity, allow_media=allow_media)
                if source_integrity is not None
                else filtered.payload
            )
            vault = self._pseudonymiser
            minter: Pseudonymiser = allocation if allocation is not None else vault
            stored: _VaultScanner | None = None
            scanners: list[TextScanner] = list(self._scanners)
            if isinstance(vault, ProtectedVault):
                generation, stored = self._tripwire.vault_scanner(budget, plan=allocation)
                if generation != start_gen_id:
                    raise PrivacyPipelineError() from None
                scanners.append(stored)

            prepared, fields, verified_fields = self._policy._plan_field_policy(
                data,
                server_id=server_id,
                verified_paths=verified_paths,
                node_budget_consume=budget.consume_node,
                entity_budget_consume=budget.consume_entity,
            )
            protected_keys = self._policy.server_field_names(server_id)
            plans = self._analyze_payload(
                data,
                fields=fields,
                verified_fields=verified_fields,
                protected_keys=protected_keys,
                verified_spans=verified_spans,
                scanners=scanners,
                vault_scanner=stored,
                budget=budget,
                allow_media=allow_media,
            )
            self._verify_revisions(
                expected_policy_revision=start_policy_rev,
                expected_vault_generation_id=start_gen_id,
            )
            if gaze is not None and gaze.revision != gaze_revision:
                raise PrivacyPipelineError() from None
            if (
                stored is not None
                and isinstance(vault, ProtectedVault)
                and allocation is None
                and vault.current_state() != stored.state
            ):
                raise PrivacyPipelineError() from None

            field_result = self._policy._mint_field_plan(
                prepared,
                fields,
                verified_fields,
                mint=lambda entity, value: self._mint_value(
                    minter, entity, value, identity_scope=identity_scope
                ),
                mint_field=lambda entity, value, measure, date_format: self._mint_value(
                    minter,
                    entity,
                    value,
                    measure=measure,
                    date_format=date_format,
                    identity_scope=identity_scope,
                ),
            )
            entities = list(field_result.entities)
            out_masked_paths: set[_TreePath] = set()
            out_spans: _SpanMap = {}
            cloaked_tree = self._scan_tree(
                field_result.payload,
                masked_paths=field_result.masked_paths,
                protected_field_keys=protected_keys,
                out_masked_paths=out_masked_paths,
                out_spans=out_spans,
                orig_path=(),
                out_path=(),
                entities=entities,
                plans=plans,
                identity_scope=identity_scope,
                minter=minter,
                allocation=allocation,
                allow_media=allow_media,
            )
            self._verify_revisions(
                expected_policy_revision=start_policy_rev,
                expected_vault_generation_id=start_gen_id,
            )
            if gaze is not None and gaze.revision != gaze_revision:
                raise PrivacyPipelineError() from None
            rendered = render_lossless_json(cloaked_tree).decode("utf-8")
            candidate = CloakCandidate(rendered)
            return (
                CloakPassResult(
                    candidate,
                    tuple(entities),
                    replaced_blocks=filtered.replaced_blocks,
                ),
                rendered,
                frozenset(out_masked_paths),
                out_spans,
            )
        except (Exception, PolicyError, GatewayError, PrivacyPipelineError, VaultError):
            return (
                CloakPassResult(Withheld(WithholdReason.PIPELINE_FAILURE)),
                None,
                frozenset(),
                {},
            )

    def _analyze_payload(
        self,
        payload: object,
        *,
        fields: Sequence[_FieldProtection],
        verified_fields: AbstractSet[_TreePath],
        protected_keys: AbstractSet[str],
        verified_spans: Mapping[PipelinePath, Sequence[tuple[int, int]]],
        scanners: Sequence[TextScanner],
        vault_scanner: _VaultScanner | None,
        budget: PipelineBudget,
        allow_media: bool,
    ) -> dict[PipelinePath, _TextAnalysis]:
        """Classify all observations and settle conflicts before any vault mutation."""
        field_by_path: dict[PipelinePath, _FieldProtection] = {
            field.path: field for field in fields
        }
        identifiers: set[tuple[str, str]] = set()
        for protection in fields:
            if tier_for_entity(protection.entity) == "identifier":
                budget.consume_chars(len(protection.text))
                identifiers.add((protection.text, protection.entity))
        plans: dict[PipelinePath, _TextAnalysis] = {}

        def observe(text: str, path: PipelinePath, *, numeric: bool = False) -> None:
            verified = validate_verified_spans(text, verified_spans.get(path, ()))
            budget.consume_chars(len(text))
            candidates = self._observe_text(
                text, verified, scanners, budget, identifiers_only=path in field_by_path
            )
            identifiers.update(
                (item.value, item.entity_type)
                for item in candidates
                if tier_for_entity(item.entity_type) == "identifier"
            )
            plans[path] = _TextAnalysis(text, verified, candidates, numeric)

        def walk(node: object, path: _TreePath) -> None:
            budget.consume_node()
            if path in verified_fields:
                return
            if type(node) is dict:
                if allow_media and is_supported_media(node):
                    if not protected_keys.isdisjoint(node):
                        raise PrivacyPipelineError() from None
                    return
                for key in sorted(node):
                    observe(key, (*path, DICT_KEY_SENTINEL, key))
                    walk(node[key], (*path, key))
            elif type(node) is list:
                for index, item in enumerate(node):
                    walk(item, (*path, index))
            elif path in field_by_path:
                observe(field_by_path[path].text, path)
            elif type(node) is str:
                observe(node, path)
            elif type(node) in (_Number, int):
                observe(render_lossless_json(node).decode("ascii"), path, numeric=True)

        walk(payload, ())
        mandatory = Gazetteer()
        if identifiers or self._identifier_aliases:
            mandatory.build(sorted(identifiers), aliases=self._identifier_aliases)

        for path, plan in plans.items():
            field = field_by_path.get(path)
            if field is not None and tier_for_entity(field.entity) == "identifier":
                continue
            for hit in mandatory.find_all(
                plan.text, match_budget_consume=budget.consume_match, resolve=False
            ):
                if not classify_span_overlap(hit.start, hit.end, plan.verified):
                    plan.spans.append(
                        _TaggedSpan(
                            hit.value, hit.entity_type, hit.start, hit.end, True, "gazetteer", None
                        )
                    )
            is_schema_key = (
                len(path) >= 2 and path[-2] is DICT_KEY_SENTINEL and path[-1] in protected_keys
            )
            if field is not None or is_schema_key:
                if plan.spans:
                    raise PrivacyPipelineError() from None
                continue
            plan.spans = resolve_overlaps(plan.spans)
            for span in plan.spans:
                if plan.numeric and (span.start != 0 or span.end != len(plan.text)):
                    raise PrivacyPipelineError() from None
                if span.entity_type == "DATE" and vault_scanner is not None:
                    identity = vault_scanner.date_identity(span.value)
                    if identity is not None:
                        plan.historical_dates[span.value] = identity
                budget.consume_entity()
        return plans

    @staticmethod
    def _mint_value(
        minter: Pseudonymiser,
        entity: Entity,
        value: str | int | bytes,
        *,
        measure: str | None = None,
        date_format: str | None = None,
        identity_scope: str | None = None,
    ) -> str:
        placeholder = minter.mint_or_reuse(
            entity,
            value,
            measure=measure,
            date_format=date_format,
            identity_scope=identity_scope,
        )
        return validate_placeholder(placeholder, entity)

    def _scan_tree(
        self,
        node: object,
        *,
        masked_paths: frozenset[_TreePath],
        protected_field_keys: frozenset[str],
        out_masked_paths: set[_TreePath],
        out_spans: _SpanMap,
        orig_path: _TreePath,
        out_path: _TreePath,
        entities: list[CloakedEntity],
        plans: Mapping[PipelinePath, _TextAnalysis],
        identity_scope: str | None,
        minter: Pseudonymiser,
        allocation: _CloakAllocation | None,
        allow_media: bool,
    ) -> object:
        if type(node) is dict:
            if allow_media and is_supported_media(node):
                return node
            result: dict[str, object] = {}
            if any(type(key) is not str for key in node):
                raise PrivacyPipelineError() from None
            for key in sorted(node):
                val = node[key]
                if key in protected_field_keys:
                    out_key = key
                else:
                    out_key, new_key_verified = self._cloak_string(
                        plans[(*orig_path, DICT_KEY_SENTINEL, key)],
                        entities=entities,
                        identity_scope=identity_scope,
                        minter=minter,
                        allocation=allocation,
                    )
                    if new_key_verified:
                        out_spans[(*out_path, DICT_KEY_SENTINEL, out_key)] = tuple(new_key_verified)
                if out_key in result:
                    # Two distinct keys collapsed into the same placeholder: fail closed.
                    raise PrivacyPipelineError() from None
                result[out_key] = self._scan_tree(
                    val,
                    masked_paths=masked_paths,
                    protected_field_keys=protected_field_keys,
                    out_masked_paths=out_masked_paths,
                    out_spans=out_spans,
                    orig_path=(*orig_path, key),
                    out_path=(*out_path, out_key),
                    entities=entities,
                    plans=plans,
                    allow_media=allow_media,
                    identity_scope=identity_scope,
                    minter=minter,
                    allocation=allocation,
                )
            return result

        if type(node) is list:
            return [
                self._scan_tree(
                    item,
                    masked_paths=masked_paths,
                    protected_field_keys=protected_field_keys,
                    out_masked_paths=out_masked_paths,
                    out_spans=out_spans,
                    orig_path=(*orig_path, index),
                    out_path=(*out_path, index),
                    entities=entities,
                    plans=plans,
                    allow_media=allow_media,
                    identity_scope=identity_scope,
                    minter=minter,
                    allocation=allocation,
                )
                for index, item in enumerate(node)
            ]

        if orig_path in masked_paths:
            if type(node) is not str:
                raise PrivacyPipelineError() from None
            out_masked_paths.add(out_path)
            out_spans[out_path] = ((0, len(node)),)
            return node
        plan = plans.get(orig_path)
        if plan is None:
            return node
        rewritten, new_verified = self._cloak_string(
            plan,
            entities=entities,
            identity_scope=identity_scope,
            minter=minter,
            allocation=allocation,
        )
        if new_verified:
            out_spans[out_path] = tuple(new_verified)
        return node if plan.numeric and not new_verified else rewritten

    def _observe_text(
        self,
        text: str,
        verified: Sequence[tuple[int, int]],
        scanners: Sequence[TextScanner],
        budget: PipelineBudget,
        *,
        identifiers_only: bool,
    ) -> list[_TaggedSpan]:
        if not text:
            return []
        candidates: list[_TaggedSpan] = []
        for scanner in scanners:
            stage = scanner.stage
            if type(stage) is not str or not stage:
                raise PrivacyPipelineError() from None
            raw_spans: Sequence[TextSpan | Detection]
            if isinstance(scanner, Gazetteer):
                raw_spans = scanner.scan(
                    text, match_budget_consume=budget.consume_match, resolve=False
                )
            elif isinstance(scanner, _BuiltinDetectorScanner):
                raw_spans = scanner.scan_with_budget(
                    text,
                    step_budget=budget.step_budget,
                    match_budget_consume=budget.consume_match,
                    identifiers_only=identifiers_only,
                )
            elif isinstance(scanner, _VaultScanner):
                raw_spans = scanner.scan(text, resolve=False)
            else:
                raw_spans = scanner.scan(text)
            for entry in raw_spans:
                span = self._coerce_span(entry, text)
                if classify_span_overlap(span.start, span.end, verified):
                    continue
                if identifiers_only and tier_for_entity(span.entity_type) != "identifier":
                    continue
                if self._policy.should_mask(span.entity_type, explicit=span.explicit):
                    candidates.append(
                        _TaggedSpan(
                            value=span.value,
                            entity_type=span.entity_type,
                            start=span.start,
                            end=span.end,
                            explicit=span.explicit,
                            stage=stage,
                            measure=span.measure,
                        )
                    )

        return candidates

    def _cloak_string(
        self,
        plan: _TextAnalysis,
        *,
        entities: list[CloakedEntity],
        identity_scope: str | None,
        minter: Pseudonymiser,
        allocation: _CloakAllocation | None,
    ) -> tuple[str, list[tuple[int, int]]]:
        text, validated_verified, selected, numeric = (
            plan.text,
            plan.verified,
            plan.spans,
            plan.numeric,
        )
        if not selected:
            return text, validated_verified

        def _mint_and_record(item: _TaggedSpan) -> str:
            entity = validate_entity_type(item.entity_type)
            value = item.value.encode("ascii") if numeric else item.value
            historical_date = plan.historical_dates.get(item.value) if entity == "DATE" else None
            if historical_date is not None:
                if allocation is None:
                    raise PrivacyPipelineError() from None
                generation_id, canonical_date = historical_date
                placeholder = validate_placeholder(
                    allocation._mint_historical_date(
                        item.value,
                        canonical_date,
                        identity_scope=identity_scope,
                        generation_id=generation_id,
                    ),
                    entity,
                )
            else:
                placeholder = self._mint_value(
                    minter, entity, value, measure=item.measure, identity_scope=identity_scope
                )
            entities.append(
                CloakedEntity(
                    placeholder=placeholder,
                    entity_type=entity,
                    tier=tier_for_entity(entity),
                    stage=item.stage,
                )
            )
            return placeholder

        events: list[tuple[int, int, str | None]] = [
            (p_start, p_end, None) for p_start, p_end in validated_verified
        ]
        for item in selected:
            events.append((item.start, item.end, _mint_and_record(item)))
        events.sort(key=lambda event: event[0])

        parts: list[str] = []
        new_verified: list[tuple[int, int]] = []
        cursor = 0
        out_offset = 0
        for start, end, replacement in events:
            if start > cursor:
                prefix = text[cursor:start]
                parts.append(prefix)
                out_offset += len(prefix)
            if replacement is None:
                preserved = text[start:end]
                parts.append(preserved)
                new_verified.append((out_offset, out_offset + len(preserved)))
                out_offset += len(preserved)
            else:
                parts.append(replacement)
                new_verified.append((out_offset, out_offset + len(replacement)))
                out_offset += len(replacement)
            cursor = end
        if cursor < len(text):
            parts.append(text[cursor:])
        return "".join(parts), new_verified

    @staticmethod
    def _coerce_span(entry: TextSpan | Detection, text: str) -> TextSpan:
        if type(entry) is Detection:
            span = TextSpan(entry.value, entry.entity_type, entry.start, entry.end, explicit=False)
        elif type(entry) is TextSpan and type(entry.explicit) is bool:
            span = entry
        else:
            raise PrivacyPipelineError() from None

        validate_entity_type(span.entity_type)
        if (
            type(span.value) is not str
            or type(span.start) is not int
            or type(span.end) is not int
            or not 0 <= span.start < span.end <= len(text)
            or text[span.start : span.end] != span.value
        ):
            raise PrivacyPipelineError() from None
        return span
