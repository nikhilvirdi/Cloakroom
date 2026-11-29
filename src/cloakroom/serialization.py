"""Allowlisted JSON projections for MCP results, events, and audit storage."""

import json

from cloakroom.contracts import CheckedJson, GatewayEvent, Withheld
from cloakroom.errors import GatewayError


def _encode_object(fields: dict[str, object], checked: dict[str, CheckedJson]) -> str:
    try:
        members = [
            f"{json.dumps(key)}:{json.dumps(value, ensure_ascii=True, allow_nan=False)}"
            for key, value in fields.items()
        ]
    except (TypeError, ValueError, RecursionError):
        pass
    else:
        members.extend(f"{json.dumps(key)}:{value.as_json()}" for key, value in checked.items())
        return "{" + ",".join(members) + "}"
    raise GatewayError() from None


def serialize_mcp_result(payload: CheckedJson, *, is_error: bool = False) -> str:
    """Encode the MCP result body with the same checked value in both representations."""
    if type(payload) is not CheckedJson or not payload.is_object or type(is_error) is not bool:
        raise GatewayError() from None
    return _encode_object(
        {
            "content": [{"type": "text", "text": payload.as_json()}],
            "isError": is_error,
        },
        {"structuredContent": payload},
    )


def _tool_failure(message: str) -> str:
    return _encode_object(
        {"content": [{"type": "text", "text": message}], "isError": True},
        {},
    )


def serialize_mcp_failure() -> str:
    """Encode a fixed failure without accepting exception text or metadata."""
    return _tool_failure(GatewayError.message)


def serialize_mcp_withholding(result: Withheld) -> str:
    """Encode the fixed notice for a withheld payload."""
    if type(result) is not Withheld:
        raise GatewayError() from None
    return _tool_failure("Payload withheld.")


def _serialize_event(event: GatewayEvent, *, include_catalog: bool) -> str:
    if type(event) is not GatewayEvent:
        raise GatewayError() from None
    fields: dict[str, object] = {
        "event_id": str(event.event_id),
        "event_type": event.event_type.value,
        "timestamp": event.timestamp.isoformat(),
        "entity_count": event.entity_count,
        "latency_ms": event.latency_ms,
    }
    if event.effect is not None:
        fields["effect"] = event.effect.value
    if event.cloud_view is not None:
        fields["tripwire_passed"] = True
    if event.decision is not None:
        fields["decision"] = event.decision.value
    checked = {}
    if event.tool_id is not None:
        checked["tool_id"] = event.tool_id
    if event.cloud_view is not None:
        checked["cloud_view"] = event.cloud_view
    if event.approval is not None:
        checked["approval_id"] = event.approval.approval_id
        fields["approval_status"] = event.approval.status.value
    metrics = event.catalog_metrics
    if include_catalog and metrics is not None:
        fields["catalog_metrics"] = {
            "exposed_tools": metrics.exposed_tools,
            "total_tools": metrics.total_tools,
            "exposed_tokens_approx": metrics.exposed_tokens_approx,
            "total_tokens_approx": metrics.total_tokens_approx,
        }
    return _encode_object(fields, checked)


def serialize_gateway_event(event: GatewayEvent) -> str:
    """Encode only public event fields for the Control Room."""
    return _serialize_event(event, include_catalog=True)


def serialize_audit_record(event: GatewayEvent) -> str:
    """Encode the persisted call record without private review data or live catalog metrics."""
    return _serialize_event(event, include_catalog=False)
