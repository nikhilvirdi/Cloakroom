"""Newline-delimited JSON-RPC framing shared by every gateway transport."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any, Literal, cast

from cloakroom.errors import GatewayError, PolicyError
from cloakroom.ports.payload import parse_lossless_json
from cloakroom.ports.types import RequestId

MAX_FRAME_BYTES = 4 * 1024 * 1024


class FrameError(GatewayError):
    """A frame was not a valid single-line JSON-RPC 2.0 message."""

    message = "Invalid JSON-RPC frame."


@dataclass(frozen=True, slots=True, repr=False)
class Message:
    """A validated JSON-RPC message of one kind."""

    kind: Literal["request", "notification", "response"]
    id: RequestId | None
    method: str | None
    params: Mapping[str, Any] | None
    body: Mapping[str, Any]
    lossless_params: Mapping[str, Any] | None = None


def _reject_constant(_value: str) -> None:
    raise ValueError("Non-finite JSON number.")


def encode(message: Mapping[str, Any]) -> bytes:
    """Serialize one message as a single ASCII line."""
    try:
        return json.dumps(message, allow_nan=False, separators=(",", ":")).encode("ascii") + b"\n"
    except (TypeError, ValueError, RecursionError):
        raise FrameError() from None


def decode_object(line: bytes) -> dict[str, Any]:
    """Parse a plain JSON object, rejecting non-finite numbers and truncated lines."""
    if len(line) > MAX_FRAME_BYTES or not line.endswith(b"\n"):
        raise FrameError() from None
    try:
        value = json.loads(line.decode("utf-8"), parse_constant=_reject_constant)
    except (UnicodeError, ValueError, RecursionError):
        raise FrameError() from None
    if type(value) is not dict:
        raise FrameError() from None
    return value


def request_id_of(value: object) -> RequestId:
    if type(value) is str or type(value) is int:
        return value
    raise FrameError() from None


def classify(body: object) -> Message:
    """Validate JSON-RPC structure. Batches, null ids, and non-object params are rejected."""
    if type(body) is not dict or body.get("jsonrpc") != "2.0":
        raise FrameError() from None
    params = body.get("params")
    if params is not None and type(params) is not dict:
        raise FrameError() from None
    method = body.get("method")
    if method is not None:
        if type(method) is not str or not method:
            raise FrameError() from None
        if "id" in body:
            return Message("request", request_id_of(body["id"]), method, params, body)
        return Message("notification", None, method, params, body)
    if "id" in body and ("result" in body) != ("error" in body):
        return Message("response", request_id_of(body["id"]), None, None, body)
    raise FrameError() from None


def decode_host_frame(line: bytes) -> Message:
    """Parse a host frame without rounding numbers or accepting duplicate members."""
    if len(line) > MAX_FRAME_BYTES or not line.endswith(b"\n"):
        raise FrameError() from None
    try:
        lossless = parse_lossless_json(line)  # rejects duplicate members and non-finite numbers
    except PolicyError:
        raise FrameError() from None
    message = classify(decode_object(line))
    raw = lossless.get("params") if type(lossless) is dict else None
    return replace(message, lossless_params=cast(Mapping[str, Any], raw))


def decode_downstream_frame(line: bytes) -> Message:
    return classify(decode_object(line))
