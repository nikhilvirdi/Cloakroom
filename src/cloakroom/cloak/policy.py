"""Privacy tier enforcement and recursive server-scoped field policies."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final, get_args

from cloakroom.canonical import _Number, render_lossless_json
from cloakroom.configuration.models import Entity, PrivacyPolicy
from cloakroom.contracts import CloakedEntity
from cloakroom.errors import PrivacyPipelineError

_ENTITIES: Final[frozenset[str]] = frozenset(get_args(Entity))
_IDENTIFIER_ENTITIES: Final[frozenset[str]] = frozenset(
    {"EMAIL", "PHONE", "ACCT", "GOVID", "MED_ID", "SECRET"}
)
_ANALYTICAL_ENTITIES: Final[frozenset[str]] = frozenset({"AMOUNT", "DATE", "QUANTITY"})
_ENTITY_ALTERNATION: Final[str] = "|".join(sorted(_ENTITIES))
_PLACEHOLDER_RE: Final[re.Pattern[str]] = re.compile(
    rf"\[({_ENTITY_ALTERNATION})_([1-9][0-9]{{0,18}})\]"
)
_MAX_PLACEHOLDER_NUMBER: Final[int] = (1 << 63) - 1

MaskFn = Callable[[Entity, str | int | bytes], str]
FieldMintFn = Callable[[Entity, str | int | bytes, str | None, str | None], str]


@dataclass(frozen=True, repr=False, slots=True)
class _FieldProtection:
    path: tuple[str | int, ...]
    entity: Entity
    value: str | int | bytes
    measure: str | None
    date_format: str | None

    @property
    def text(self) -> str:
        return self.value.decode("ascii") if type(self.value) is bytes else str(self.value)


def _replace_planned_fields(node: object, placeholders: Mapping[_FieldProtection, str]) -> object:
    if type(node) is _FieldProtection:
        return placeholders[node]
    if type(node) is dict:
        for key, value in node.items():
            node[key] = _replace_planned_fields(value, placeholders)
    elif type(node) is list:
        for index, value in enumerate(node):
            node[index] = _replace_planned_fields(value, placeholders)
    return node


def validate_entity_type(entity_type: object) -> Entity:
    """Validate that ``entity_type`` is one of the configured canonical entities."""
    if type(entity_type) is not str or entity_type not in _ENTITIES:
        raise PrivacyPipelineError() from None
    return entity_type  # type: ignore[return-value]


def tier_for_entity(entity_type: object) -> str:
    """Return the fixed privacy tier for a valid entity type."""
    entity = validate_entity_type(entity_type)
    if entity in _IDENTIFIER_ENTITIES:
        return "identifier"
    if entity in _ANALYTICAL_ENTITIES:
        return "analytical"
    return "contextual"


def validate_placeholder(placeholder: object, expected_entity: Entity) -> str:
    """Ensure a pseudonymiser returns an exact canonical placeholder for ``expected_entity``."""
    if type(placeholder) is not str:
        raise PrivacyPipelineError() from None
    match = _PLACEHOLDER_RE.fullmatch(placeholder)
    if match is None or match.group(1) != expected_entity:
        raise PrivacyPipelineError() from None
    if int(match.group(2)) > _MAX_PLACEHOLDER_NUMBER:
        raise PrivacyPipelineError() from None
    return placeholder


@dataclass(frozen=True, slots=True)
class FieldPolicyResult:
    """Output of applying server-scoped field policy to a filtered tree."""

    payload: object
    entities: tuple[CloakedEntity, ...]
    masked_paths: frozenset[tuple[str | int, ...]]


class PolicyEvaluator:
    """Enforce mandatory identifier masking, explicit protections, and field-level rules."""

    def __init__(
        self,
        privacy_policy: PrivacyPolicy,
        *,
        field_measures: Mapping[str, Mapping[str, str]] | None = None,
        field_date_formats: Mapping[str, Mapping[str, str]] | None = None,
    ) -> None:
        if not isinstance(privacy_policy, PrivacyPolicy):
            raise PrivacyPipelineError() from None
        tiers = privacy_policy.tiers
        if tiers.identifiers != "mask":
            raise PrivacyPipelineError() from None
        if tiers.contextual not in ("mask", "pass") or tiers.analytical not in ("mask", "pass"):
            raise PrivacyPipelineError() from None

        self._mask_contextual = tiers.contextual == "mask"
        self._mask_analytical = tiers.analytical == "mask"
        field_policies: dict[str, Mapping[str, Entity]] = {}

        if not isinstance(privacy_policy.field_policy, Mapping):
            raise PrivacyPipelineError() from None
        for server_id, mapping in privacy_policy.field_policy.items():
            if (
                type(server_id) is not str
                or not server_id.strip()
                or not isinstance(mapping, Mapping)
            ):
                raise PrivacyPipelineError() from None
            rules: dict[str, Entity] = {}
            for field_name, entity_type in mapping.items():
                if type(field_name) is not str or not field_name.strip():
                    raise PrivacyPipelineError() from None
                rules[field_name] = validate_entity_type(entity_type)
            field_policies[server_id] = MappingProxyType(rules)
        self._field_policies: Mapping[str, Mapping[str, Entity]] = MappingProxyType(field_policies)

        self._field_measures = self._validate_field_context(field_measures, allow_empty=True)
        self._field_date_formats = self._validate_field_context(
            field_date_formats, allow_empty=False
        )

    @staticmethod
    def _validate_field_context(
        mapping: Mapping[str, Mapping[str, str]] | None,
        *,
        allow_empty: bool,
    ) -> Mapping[str, Mapping[str, str]]:
        if mapping is None:
            return MappingProxyType({})
        if not isinstance(mapping, Mapping):
            raise PrivacyPipelineError() from None
        validated: dict[str, Mapping[str, str]] = {}
        for server_id, fields in mapping.items():
            if (
                type(server_id) is not str
                or not server_id.strip()
                or not isinstance(fields, Mapping)
            ):
                raise PrivacyPipelineError() from None
            server_rules: dict[str, str] = {}
            for field_name, setting in fields.items():
                if (
                    type(field_name) is not str
                    or not field_name.strip()
                    or type(setting) is not str
                    or (not allow_empty and not setting.strip())
                ):
                    raise PrivacyPipelineError() from None
                server_rules[field_name] = setting
            validated[server_id] = MappingProxyType(server_rules)
        return MappingProxyType(validated)

    @property
    def mask_identifiers(self) -> bool:
        """Identifier masking is mandatory and cannot be disabled."""
        return True

    @property
    def mask_contextual(self) -> bool:
        return self._mask_contextual

    @property
    def mask_analytical(self) -> bool:
        return self._mask_analytical

    @property
    def field_policies(self) -> Mapping[str, Mapping[str, Entity]]:
        return self._field_policies

    def rules_for_server(self, server_id: str) -> Mapping[str, Entity]:
        """Return configured field policy rules scoped strictly to ``server_id``."""
        if type(server_id) is not str:
            raise PrivacyPipelineError() from None
        return self._field_policies.get(server_id, {})

    def server_field_names(self, server_id: str) -> frozenset[str]:
        """Return configured schema field keys for ``server_id``."""
        return frozenset(self.rules_for_server(server_id).keys())

    @property
    def field_measures(self) -> Mapping[str, Mapping[str, str]]:
        """Expose validated per-server analytical measures."""
        return self._field_measures

    @property
    def field_date_formats(self) -> Mapping[str, Mapping[str, str]]:
        """Expose validated per-server date formats."""
        return self._field_date_formats

    def should_mask(self, entity_type: object, *, explicit: bool = False) -> bool:
        """Evaluate tier precedence: explicit protection and identifiers always mask."""
        tier = tier_for_entity(entity_type)
        if explicit or tier == "identifier":
            return True
        if tier == "contextual":
            return self._mask_contextual
        return self._mask_analytical

    def apply_field_policy(
        self,
        payload: object,
        *,
        server_id: str,
        mint: MaskFn,
        mint_field: FieldMintFn | None = None,
        validate_plan: Callable[[Sequence[_FieldProtection]], None] | None = None,
        verified_paths: frozenset[tuple[str | int, ...]] = frozenset(),
        node_budget_consume: Callable[[], None] | None = None,
        entity_budget_consume: Callable[[], None] | None = None,
    ) -> FieldPolicyResult:
        """Recursively mask configured fields for ``server_id``, overriding tier settings."""
        masked, plan, masked_paths = self._plan_field_policy(
            payload,
            server_id=server_id,
            verified_paths=verified_paths,
            node_budget_consume=node_budget_consume,
            entity_budget_consume=entity_budget_consume,
        )
        if validate_plan is not None and plan:
            validate_plan(plan)
        return self._mint_field_plan(masked, plan, masked_paths, mint=mint, mint_field=mint_field)

    def _plan_field_policy(
        self,
        payload: object,
        *,
        server_id: str,
        verified_paths: frozenset[tuple[str | int, ...]],
        node_budget_consume: Callable[[], None] | None,
        entity_budget_consume: Callable[[], None] | None,
    ) -> tuple[object, list[_FieldProtection], set[tuple[str | int, ...]]]:
        if not isinstance(verified_paths, frozenset):
            raise PrivacyPipelineError() from None
        rules = self.rules_for_server(server_id)
        if not rules:
            if verified_paths:
                raise PrivacyPipelineError() from None
            return payload, [], set()

        measures = self._field_measures.get(server_id, {})
        date_formats = self._field_date_formats.get(server_id, {})
        plan: list[_FieldProtection] = []
        masked_paths: set[tuple[str | int, ...]] = set()
        masked = self._walk(
            payload,
            rules=rules,
            measures=measures,
            date_formats=date_formats,
            inherited=None,
            inherited_field=None,
            path=(),
            plan=plan,
            masked_paths=masked_paths,
            verified_paths=verified_paths,
            node_budget_consume=node_budget_consume,
            entity_budget_consume=entity_budget_consume,
        )
        return masked, plan, masked_paths

    @staticmethod
    def _mint_field_plan(
        masked: object,
        plan: Sequence[_FieldProtection],
        masked_paths: set[tuple[str | int, ...]],
        *,
        mint: MaskFn,
        mint_field: FieldMintFn | None,
    ) -> FieldPolicyResult:
        placeholders: dict[_FieldProtection, str] = {}
        entities: list[CloakedEntity] = []
        for field in plan:
            try:
                if mint_field is not None:
                    token = mint_field(field.entity, field.value, field.measure, field.date_format)
                elif field.measure is not None or field.date_format is not None:
                    raise PrivacyPipelineError() from None
                else:
                    token = mint(field.entity, field.value)
            except Exception:
                raise PrivacyPipelineError() from None
            token = validate_placeholder(token, field.entity)
            placeholders[field] = token
            masked_paths.add(field.path)
            entities.append(
                CloakedEntity(token, field.entity, tier_for_entity(field.entity), "field_policy")
            )
        return FieldPolicyResult(
            payload=_replace_planned_fields(masked, placeholders) if placeholders else masked,
            entities=tuple(entities),
            masked_paths=frozenset(masked_paths),
        )

    def _walk(
        self,
        node: object,
        *,
        rules: Mapping[str, Entity],
        measures: Mapping[str, str],
        date_formats: Mapping[str, str],
        inherited: Entity | None,
        inherited_field: str | None,
        path: tuple[str | int, ...],
        plan: list[_FieldProtection],
        masked_paths: set[tuple[str | int, ...]],
        verified_paths: frozenset[tuple[str | int, ...]],
        node_budget_consume: Callable[[], None] | None,
        entity_budget_consume: Callable[[], None] | None,
    ) -> object:
        if node_budget_consume is not None:
            node_budget_consume()

        if type(node) is dict:
            result: dict[str, object] = {}
            if any(type(key) is not str for key in node):
                raise PrivacyPipelineError() from None
            for key in sorted(node):
                if key in rules:
                    rule: Entity | None = rules[key]
                    next_field: str | None = key
                else:
                    rule = inherited
                    next_field = inherited_field
                result[key] = self._walk(
                    node[key],
                    rules=rules,
                    measures=measures,
                    date_formats=date_formats,
                    inherited=rule,
                    inherited_field=next_field,
                    path=(*path, key),
                    plan=plan,
                    masked_paths=masked_paths,
                    verified_paths=verified_paths,
                    node_budget_consume=node_budget_consume,
                    entity_budget_consume=entity_budget_consume,
                )
            return result

        if type(node) is list:
            return [
                self._walk(
                    item,
                    rules=rules,
                    measures=measures,
                    date_formats=date_formats,
                    inherited=inherited,
                    inherited_field=inherited_field,
                    path=(*path, index),
                    plan=plan,
                    masked_paths=masked_paths,
                    verified_paths=verified_paths,
                    node_budget_consume=node_budget_consume,
                    entity_budget_consume=entity_budget_consume,
                )
                for index, item in enumerate(node)
            ]

        if inherited is None:
            return node
        if node is None:
            return None

        # Only bypass minting when the current path carries an authenticated gateway placeholder.
        if path in verified_paths:
            if type(node) is not str:
                raise PrivacyPipelineError() from None
            existing = _PLACEHOLDER_RE.fullmatch(node)
            if existing is None or existing.group(1) != inherited:
                raise PrivacyPipelineError() from None
            masked_paths.add(path)
            return node

        raw_value = self._scalar_for_vault(node)
        if raw_value is None:
            return node

        if entity_budget_consume is not None:
            entity_budget_consume()

        measure = measures.get(inherited_field) if inherited_field is not None else None
        date_format = date_formats.get(inherited_field) if inherited_field is not None else None
        field = _FieldProtection(path, inherited, raw_value, measure, date_format)
        plan.append(field)
        return field

    @staticmethod
    def _scalar_for_vault(node: object) -> str | int | bytes | None:
        if type(node) is str:
            return node if node.strip() else None
        if type(node) in (_Number, int, bool):
            return render_lossless_json(node)
        raise PrivacyPipelineError() from None
