"""Private runtime records and narrow projections shared by Cloakroom components."""

from __future__ import annotations

import json
from _thread import LockType
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from hashlib import sha256
from hmac import compare_digest
from threading import Lock
from typing import Any, NoReturn, Protocol, SupportsIndex
from uuid import UUID

from cloakroom.canonical import canonical_object
from cloakroom.errors import GatewayError, PolicyError


class _OpaqueRecord:
    """Require explicit access to record contents and reject generic serialization."""

    __slots__ = ()

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("Contract records are read-only.")

    def __delattr__(self, name: str) -> NoReturn:
        raise AttributeError("Contract records are read-only.")

    def __repr__(self) -> str:
        return f"<{type(self).__name__}>"

    def __getstate__(self) -> NoReturn:
        raise TypeError("Contract records require an explicit serializer.")

    def __reduce__(self) -> NoReturn:
        self.__getstate__()

    def __reduce_ex__(self, protocol: SupportsIndex) -> NoReturn:
        self.__getstate__()


def _reject_json_constant(_value: str) -> NoReturn:
    raise ValueError("Non-finite JSON number.")


def _ignore_json_number(_value: str) -> None:
    # Shape and Unicode validation do not need to decode numeric lexemes.
    return None


def _unique_json_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON member.")
    return result


class CloakCandidate(_OpaqueRecord):
    """Immutable JSON candidate awaiting the final privacy check."""

    __slots__ = ("_json_type", "_text")

    _json_type: type[object]
    _text: str

    def __init__(self, text: str) -> None:
        if hasattr(self, "_text") or type(text) is not str or "\n" in text or "\r" in text:
            raise GatewayError() from None
        try:
            value = json.loads(
                text,
                parse_constant=_reject_json_constant,
                parse_int=_ignore_json_number,
                parse_float=_ignore_json_number,
                object_pairs_hook=_unique_json_object,
            )
            # Check Unicode after decoding escapes. Keep the original JSON number spelling.
            json.dumps(value, ensure_ascii=False).encode("utf-8")
        except (ValueError, RecursionError):
            pass
        else:
            object.__setattr__(self, "_text", text.strip(" \t"))
            object.__setattr__(self, "_json_type", type(value))
            return
        raise GatewayError() from None


class CheckedJson(_OpaqueRecord):
    """Publishable JSON issued only after checking the candidate's exact text."""

    __slots__ = ("_json_type", "_text")

    _json_type: type[object]
    _text: str

    def __init__(self) -> None:
        raise GatewayError() from None

    @property
    def is_object(self) -> bool:
        """Whether the checked top-level value is a JSON object."""
        return self._json_type is dict

    def as_json(self) -> str:
        """Return the checked representation without a lossy decode/encode cycle."""
        return self._text


class TripwireOutcome(StrEnum):
    CLEAN = "clean"
    HIT = "hit"


class WithholdReason(StrEnum):
    PIPELINE_FAILURE = "pipeline_failure"
    TRIPWIRE_HIT = "tripwire_hit"


@dataclass(frozen=True, slots=True)
class Withheld:
    """A refusal with a fixed reason and no candidate or raw payload."""

    reason: WithholdReason

    def __post_init__(self) -> None:
        if type(self.reason) is not WithholdReason:
            raise GatewayError() from None


CloakResult = CloakCandidate | Withheld


def check_for_publication(
    candidate: CloakResult,
    *,
    tripwire: Callable[[str], TripwireOutcome],
    recloak: Callable[[str], CloakResult] | None = None,
) -> CheckedJson | Withheld:
    """Check an immutable candidate, retrying a residual hit at most once."""
    if type(candidate) is Withheld:
        return candidate
    if type(candidate) is not CloakCandidate:
        return Withheld(WithholdReason.PIPELINE_FAILURE)

    try:
        outcome = tripwire(candidate._text)
        if outcome is TripwireOutcome.HIT and recloak is not None:
            candidate = recloak(candidate._text)
            if type(candidate) is Withheld:
                return candidate
            if type(candidate) is not CloakCandidate:
                return Withheld(WithholdReason.PIPELINE_FAILURE)
            outcome = tripwire(candidate._text)
        if outcome is TripwireOutcome.CLEAN:
            checked = object.__new__(CheckedJson)
            object.__setattr__(checked, "_text", candidate._text)
            object.__setattr__(checked, "_json_type", candidate._json_type)
            return checked
        if outcome is TripwireOutcome.HIT:
            return Withheld(WithholdReason.TRIPWIRE_HIT)
    except Exception:
        # Failed checks and re-cloaking cannot release the candidate or exception text.
        pass
    return Withheld(WithholdReason.PIPELINE_FAILURE)


class EffectClass(StrEnum):
    """Effect classification for tool calls."""

    READ = "read"
    LOCAL_WRITE = "local_write"
    EXTERNAL = "external"
    UNKNOWN = "unknown"


class ApprovalStatus(StrEnum):
    """Status of an approval request."""

    PENDING = "pending"
    APPROVED = "approved"
    DENIED = "denied"
    EXPIRED = "expired"


@dataclass(frozen=True)
class CloakedEntity:
    """Placeholder metadata for the private privacy and restoration path."""

    placeholder: str
    entity_type: str
    tier: str
    stage: str


class Restored(_OpaqueRecord):
    """Private canonical argument bytes after restoration and before dispatch checks."""

    __slots__ = (
        "contains_identifier_tier",
        "restored_arguments",
        "used_placeholders",
        "vault_generation_id",
    )

    contains_identifier_tier: bool
    restored_arguments: bytes
    used_placeholders: tuple[CloakedEntity, ...]
    vault_generation_id: str | None

    def __init__(
        self,
        restored_arguments: dict[str, Any] | str | bytes,
        used_placeholders: Sequence[CloakedEntity],
        contains_identifier_tier: bool,
        *,
        vault_generation_id: str | None = None,
    ) -> None:
        if (
            hasattr(self, "restored_arguments")
            or type(contains_identifier_tier) is not bool
            or (vault_generation_id is not None and type(vault_generation_id) is not str)
        ):
            raise GatewayError() from None
        try:
            arguments = canonical_object(restored_arguments)
        except PolicyError:
            pass
        else:
            object.__setattr__(self, "used_placeholders", tuple(used_placeholders))
            object.__setattr__(self, "contains_identifier_tier", contains_identifier_tier)
            object.__setattr__(self, "vault_generation_id", vault_generation_id)
            object.__setattr__(self, "restored_arguments", arguments)
            return
        raise GatewayError() from None


class RestoreBlockReason(StrEnum):
    INVALID_PLACEHOLDER = "invalid_placeholder"
    VAULT_UNAVAILABLE = "vault_unavailable"


@dataclass(frozen=True, slots=True)
class BlockedRestore:
    """A failed restore. No path from this outcome to executable arguments."""

    reason: RestoreBlockReason

    def __post_init__(self) -> None:
        if type(self.reason) is not RestoreBlockReason:
            raise GatewayError() from None


RestoreResult = Restored | BlockedRestore


@dataclass(frozen=True, slots=True)
class CatalogMetrics:
    """Discovery catalog metrics for the Control Room."""

    exposed_tools: int
    total_tools: int
    exposed_tokens_approx: int
    total_tokens_approx: int

    def __post_init__(self) -> None:
        metrics = (
            self.exposed_tools,
            self.total_tools,
            self.exposed_tokens_approx,
            self.total_tokens_approx,
        )
        if any(type(value) is not int or value < 0 for value in metrics):
            raise GatewayError() from None


def _binding_text(value: str) -> bytes:
    try:
        if type(value) is str and value:
            encoded = value.encode("utf-8")
            if len(encoded) < 2**32:
                return encoded
    except UnicodeError:
        pass
    raise PolicyError() from None


def _frame(value: bytes) -> bytes:
    return len(value).to_bytes(4, "big") + value


def approval_schema_digest(schema: object) -> bytes:
    """Bind the original downstream schema under the separate schema hash purpose."""
    return sha256(b"cloakroom.schema.v1\x00" + canonical_object(schema)).digest()


class ApprovalBinding(_OpaqueRecord):
    """Immutable identity and revision fields supplied by the local gateway authority."""

    __slots__ = (
        "_prefix",
        "approval_id",
        "effect",
        "expires_at_ns",
        "server_identity",
        "tool_name",
    )

    _prefix: bytes
    approval_id: str
    effect: EffectClass
    expires_at_ns: int
    server_identity: str
    tool_name: str

    def __init__(
        self,
        *,
        approval_id: str,
        host_scope_id: str,
        vault_profile_id: str,
        vault_generation_id: str,
        effect: EffectClass,
        policy_revision_id: str,
        execution_revision_id: str,
        server_identity: str,
        connection_epoch_id: str,
        tool_name: str,
        input_schema_digest: bytes,
        process_epoch_id: str,
        expires_at_ns: int,
    ) -> None:
        if (
            hasattr(self, "_prefix")
            or type(effect) is not EffectClass
            or effect not in (EffectClass.EXTERNAL, EffectClass.UNKNOWN)
            or type(input_schema_digest) is not bytes
            or len(input_schema_digest) != 32
            or type(expires_at_ns) is not int
            or not 0 < expires_at_ns < 2**64
        ):
            raise PolicyError() from None
        fields = (
            _binding_text(approval_id),
            _binding_text(host_scope_id),
            _binding_text(vault_profile_id),
            _binding_text(vault_generation_id),
            _binding_text(effect.value),
            _binding_text(policy_revision_id),
            _binding_text(execution_revision_id),
            _binding_text(server_identity),
            _binding_text(connection_epoch_id),
            _binding_text(tool_name),
            input_schema_digest,
            _binding_text(process_epoch_id),
            expires_at_ns.to_bytes(8, "big"),
        )
        object.__setattr__(
            self, "_prefix", b"cloakroom.approval.v1\x00" + b"".join(map(_frame, fields))
        )
        object.__setattr__(self, "approval_id", approval_id)
        object.__setattr__(self, "effect", effect)
        object.__setattr__(self, "expires_at_ns", expires_at_ns)
        object.__setattr__(self, "server_identity", server_identity)
        object.__setattr__(self, "tool_name", tool_name)

    def _digest(self, arguments: bytes, manifest: bytes) -> str:
        return sha256(self._prefix + _frame(arguments) + _frame(manifest)).hexdigest()


class ApprovalRequest(_OpaqueRecord):
    """Private pending snapshot. Review and dispatch share the same canonical bytes."""

    __slots__ = (
        "_binding",
        "_decision_lock",
        "_grant_issued",
        "cloaked_arguments",
        "created_at",
        "payload_hash",
        "restored_arguments",
        "reviewed_action",
        "risk_flags",
    )

    _binding: ApprovalBinding
    _decision_lock: LockType
    _grant_issued: bool
    cloaked_arguments: bytes
    created_at: datetime
    payload_hash: str
    restored_arguments: bytes
    reviewed_action: bytes
    risk_flags: tuple[str, ...]

    def __init__(
        self,
        *,
        binding: ApprovalBinding,
        restored_arguments: object,
        cloaked_arguments: object,
        created_at: datetime,
        reviewed_action: object = b"{}",
        risk_flags: Sequence[str] = (),
    ) -> None:
        if (
            hasattr(self, "_binding")
            or type(binding) is not ApprovalBinding
            or type(created_at) is not datetime
            or created_at.tzinfo is not UTC
            or type(risk_flags) not in (list, tuple)
            or any(type(flag) is not str for flag in risk_flags)
        ):
            raise PolicyError() from None
        arguments = canonical_object(restored_arguments)
        cloaked = canonical_object(cloaked_arguments)
        manifest = canonical_object(reviewed_action)
        object.__setattr__(self, "_binding", binding)
        object.__setattr__(self, "_decision_lock", Lock())
        object.__setattr__(self, "_grant_issued", False)
        object.__setattr__(self, "restored_arguments", arguments)
        object.__setattr__(self, "cloaked_arguments", cloaked)
        object.__setattr__(self, "reviewed_action", manifest)
        object.__setattr__(self, "payload_hash", binding._digest(arguments, manifest))
        object.__setattr__(self, "created_at", created_at)
        object.__setattr__(self, "risk_flags", tuple(risk_flags))

    @property
    def approval_id(self) -> str:
        return self._binding.approval_id

    @property
    def server_identity(self) -> str:
        return self._binding.server_identity

    @property
    def tool_name(self) -> str:
        return self._binding.tool_name

    @property
    def effect(self) -> EffectClass:
        return self._binding.effect

    @property
    def status(self) -> ApprovalStatus:
        with self._decision_lock:
            return ApprovalStatus.APPROVED if self._grant_issued else ApprovalStatus.PENDING

    def _verify(
        self, digest: str, current_binding: ApprovalBinding, now_ns: int, arguments: bytes
    ) -> None:
        if (
            type(current_binding) is not ApprovalBinding
            or type(now_ns) is not int
            or not 0 <= now_ns < self._binding.expires_at_ns
            or not compare_digest(self._binding._prefix, current_binding._prefix)
            or type(digest) is not str
            or len(digest) != 64
            or not digest.isascii()
            or not compare_digest(digest, self.payload_hash)
            or not compare_digest(digest, current_binding._digest(arguments, self.reviewed_action))
        ):
            raise PolicyError() from None

    def approve(
        self, submitted_digest: str, *, current_binding: ApprovalBinding, now_ns: int
    ) -> ApprovedPayload:
        """Bind a decision from the authenticated local authority to this snapshot."""
        self._verify(submitted_digest, current_binding, now_ns, self.restored_arguments)
        with self._decision_lock:
            if self._grant_issued:
                raise PolicyError() from None
            approved = object.__new__(ApprovedPayload)
            object.__setattr__(approved, "_request", self)
            object.__setattr__(approved, "_digest", submitted_digest)
            object.__setattr__(approved, "_handed_off", False)
            object.__setattr__(self, "_grant_issued", True)
            return approved


class ApprovedPayload(_OpaqueRecord):
    """A verified decision whose payload must be rechecked at the final handoff."""

    __slots__ = ("_digest", "_handed_off", "_request")

    _digest: str
    _handed_off: bool
    _request: ApprovalRequest

    def __init__(self) -> None:
        raise PolicyError() from None

    def arguments_for_handoff(
        self, outgoing_arguments: object, *, current_binding: ApprovalBinding, now_ns: int
    ) -> bytes:
        """Recheck and consume the in-memory grant at a reserved dispatch handoff."""
        arguments = canonical_object(outgoing_arguments)
        self._request._verify(self._digest, current_binding, now_ns, arguments)
        with self._request._decision_lock:
            if self._handed_off:
                raise PolicyError() from None
            object.__setattr__(self, "_handed_off", True)
            return arguments


class GatewayEventType(StrEnum):
    """Allowlisted event types."""

    DISCOVERY = "discovery"
    TOOL_CALL = "tool_call"
    APPROVAL_REQUESTED = "approval_requested"
    APPROVAL_RESOLVED = "approval_resolved"
    ERROR = "error"


class GatewayDecision(StrEnum):
    """Static event decisions. Diagnostic exception text has no field here."""

    BLOCKED_UNKNOWN_PLACEHOLDERS = "blocked_unknown_placeholders"
    APPROVED = "approved"
    DENIED = "denied"
    EXPIRED = "expired"
    WITHHELD = "withheld"
    ERROR = "error"


def _is_checked_string(value: object) -> bool:
    return type(value) is CheckedJson and value._json_type is str


@dataclass(frozen=True, slots=True)
class ApprovalSummary:
    """Cloaked correlation label and status for public events and history."""

    approval_id: CheckedJson
    status: ApprovalStatus

    def __post_init__(self) -> None:
        if not _is_checked_string(self.approval_id) or type(self.status) is not ApprovalStatus:
            raise GatewayError() from None


@dataclass(frozen=True, slots=True)
class GatewayEvent:
    """Public event. The event bus has no path to private approvals or restored data."""

    event_id: UUID
    event_type: GatewayEventType
    timestamp: datetime
    tool_id: CheckedJson | None = None
    effect: EffectClass | None = None
    cloud_view: CheckedJson | None = None
    entity_count: int = 0
    latency_ms: float = 0.0
    decision: GatewayDecision | None = None
    approval: ApprovalSummary | None = None
    catalog_metrics: CatalogMetrics | None = None

    def __post_init__(self) -> None:
        if (
            type(self.event_id) is not UUID
            or type(self.event_type) is not GatewayEventType
            or type(self.timestamp) is not datetime
            or self.timestamp.tzinfo is not UTC
            or (self.tool_id is not None and not _is_checked_string(self.tool_id))
            or (self.effect is not None and type(self.effect) is not EffectClass)
            or (self.cloud_view is not None and type(self.cloud_view) is not CheckedJson)
            or type(self.entity_count) is not int
            or self.entity_count < 0
            or type(self.latency_ms) not in (int, float)
            or not 0 <= self.latency_ms < float("inf")
            or (self.decision is GatewayDecision.WITHHELD and self.cloud_view is not None)
            or (self.decision is not None and type(self.decision) is not GatewayDecision)
            or (self.approval is not None and type(self.approval) is not ApprovalSummary)
            or (
                self.catalog_metrics is not None
                and type(self.catalog_metrics) is not CatalogMetrics
            )
        ):
            raise GatewayError() from None


class CloakEngineProtocol(Protocol):
    """Protocol for the cloak pipeline and vault."""

    def cloak(self, payload: Any, *, server_id: str = "", tool_name: str = "") -> CloakResult: ...

    def restore(self, arguments: dict[str, Any]) -> RestoreResult: ...

    def list_vault_summary(self) -> list[dict[str, Any]]: ...


class ApprovalResolverProtocol(Protocol):
    """Status and decisions use a public summary. Preview access is a separate operation."""

    async def resolve(
        self, approval_id: str, *, approved: bool, payload_hash: str
    ) -> ApprovalSummary: ...

    def list_pending(self) -> list[ApprovalSummary]: ...

    def get_preview(self, approval_id: str) -> ApprovalRequest | None:
        """Read a private record only through the authenticated local preview path."""
        ...


class EventBusProtocol(Protocol):
    """Protocol for publication and history of public gateway events."""

    async def publish(self, event: GatewayEvent) -> None: ...

    def get_history(self) -> list[GatewayEvent]: ...


class ControlRoomFactory(Protocol):
    """Protocol for wiring the Control Room to the gateway-owned authority."""

    def __call__(
        self,
        *,
        event_bus: EventBusProtocol,
        approvals: ApprovalResolverProtocol,
        token: str,
    ) -> Any: ...
