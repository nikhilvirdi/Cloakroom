"""Recursive content filtering and lossless validation for untrusted tool payloads."""

from __future__ import annotations

import re
import unicodedata
from base64 import b64decode, b64encode
from binascii import Error as Base64Error
from collections.abc import Callable
from dataclasses import dataclass
from html import unescape
from string import punctuation
from typing import Final

from mcp.types import (
    Annotations,
    AudioContent,
    BlobResourceContents,
    CallToolResult,
    EmbeddedResource,
    ImageContent,
    ResourceLink,
    TextContent,
    TextResourceContents,
)

from cloakroom.canonical import _MAX_DEPTH, _MAX_DOCUMENT, _Number
from cloakroom.errors import PrivacyPipelineError

WITHHELD_BLOCK_TEXT: Final[str] = "[Withheld: unsupported media or binary content]"

_NUMBER_LEXEME_RE: Final[re.Pattern[str]] = re.compile(
    r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?",
    re.ASCII,
)
_DATA_URI_SCHEME: Final[re.Pattern[str]] = re.compile(r"(?<![a-z0-9+.-])data:", re.IGNORECASE)
_MARKDOWN_ESCAPE: Final = re.compile(r"\\([" + re.escape(punctuation) + "])")
_URL_IGNORED: Final = str.maketrans("", "", "\t\r\n")
_CHARSETS: Final = frozenset({"charset=utf-8", "charset=utf8", "charset=ascii", "charset=us-ascii"})
_MAX_DATA_URI_HEADER: Final[int] = 256
_MAX_INLINE_DATA_BYTES: Final[int] = 16_384
_MAX_MEDIA_BYTES = 262_144
_MEDIA_SIGNATURES = {
    ("image", "image/png"): (b"\x89PNG\r\n\x1a\n",),
    ("image", "image/jpeg"): (b"\xff\xd8\xff",),
    ("image", "image/gif"): (b"GIF87a", b"GIF89a"),
    ("audio", "audio/mpeg"): (b"ID3",),
    ("audio", "audio/ogg"): (b"OggS",),
}
_UNSAFE_BLOCK_TYPES: Final[frozenset[str]] = frozenset(
    {
        "image",
        "image_url",
        "input_image",
        "output_image",
        "audio",
        "input_audio",
        "output_audio",
        "video",
        "binary",
        "blob",
        "file",
        "embedded_binary",
        "resource_link",
        "application/octet-stream",
        "application/pdf",
    }
)
_SAFE_TEXT_MIME_TYPES: Final[frozenset[str]] = frozenset(
    {
        "text/plain",
        "text/markdown",
        "text/csv",
        "text/tsv",
        "text/tab-separated-values",
        "application/json",
    }
)
_DISALLOWED_TEXT_BLOCK_KEYS: Final[frozenset[str]] = frozenset(
    {
        "audio",
        "binary",
        "blob",
        "bytes",
        "data",
        "file",
        "image",
        "image_url",
        "mimeType",
        "mime_type",
        "resource",
        "uri",
        "url",
        "video",
    }
)
_RESOURCE_WRAPPER_KEYS: Final[frozenset[str]] = frozenset(
    {"type", "resource", "annotations", "meta", "_meta"}
)
_RESOURCE_TEXT_KEYS: Final[frozenset[str]] = frozenset(
    {"uri", "mimeType", "mime_type", "text", "meta", "_meta"}
)
_SUSPICIOUS_TYPED_BLOCK_KEYS: Final[frozenset[str]] = frozenset(
    {"text", "data", "blob", "resource", "uri", "url", "mimeType", "mime_type", "image_url"}
)


def _notice_block() -> dict[str, str]:
    return {"type": "text", "text": WITHHELD_BLOCK_TEXT}


def _normalize_and_validate_text(value: str, consume_budget: Callable[[int], None]) -> str:
    """
    Apply NFKC normalization and ASCII control character stripping before validation.

    This prevents bypass attacks where:
    - Unicode compatibility characters are used to obfuscate "data:"
    - Control characters (tab, LF, CR) are stripped by URL parsers
    - Non-breaking spaces or other whitespace variants bypass literal matching
    """
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise PrivacyPipelineError() from None

    # Apply NFKC normalization to canonical form
    # This converts compatibility characters (e.g., ﬁ → fi, ² → 2)
    normalized = unicodedata.normalize("NFKC", value)

    # Strip ASCII control characters that URL parsers ignore
    # but could be used to split "data:" across normalization boundaries
    # Keep the text, but check the normalized form for threats
    validate_inline_data(normalized, consume_budget)

    # Return original value to preserve lossless round-trip,
    # but validation was done on normalized form
    return value


def _validate_text(value: str, consume_budget: Callable[[int], None]) -> str:
    """Backward-compatible wrapper for _normalize_and_validate_text."""
    return _normalize_and_validate_text(value, consume_budget)


def validate_inline_data(text: str, consume_budget: Callable[[int], None]) -> None:
    """
    Admit only directly inspectable data, bounded under every shorter URL extent.

    Check original and NFKC-normalized text to detect Unicode obfuscation.
    """
    # Markdown link destinations and HTML attributes can decode character references
    # and escapes before the URL parser removes ASCII tabs, LF and CR. A changed
    # representation containing a data scheme is ambiguous and cannot be admitted.
    normalized = text

    # Apply NFKC normalization to detect obfuscated data: URIs
    nfkc_normalized = unicodedata.normalize("NFKC", text)

    # Strip ASCII control characters (tab, LF, CR) that URL parsers ignore
    control_stripped = nfkc_normalized.translate({0x09: None, 0x0A: None, 0x0D: None})

    if "&" in text:
        consume_budget(len(text))
        normalized = unescape(normalized)
    if "\\" in normalized:
        consume_budget(len(normalized))
        normalized = _MARKDOWN_ESCAPE.sub(r"\1", normalized)
    if any(char in normalized for char in "\t\r\n"):
        consume_budget(len(normalized))
        normalized = normalized.translate(_URL_IGNORED)

    # Check all normalized forms for data: URI presence
    forms_to_check = [text, normalized]
    if nfkc_normalized != text:
        forms_to_check.append(nfkc_normalized)
    if control_stripped != nfkc_normalized:
        forms_to_check.append(control_stripped)

    # If any form has data: URI, check all forms
    if any(_DATA_URI_SCHEME.search(form) for form in forms_to_check):
        # At least one form contains data: - must validate all
        for form in forms_to_check:
            if _DATA_URI_SCHEME.search(form):
                _validate_data_uri_in_text(form, consume_budget)

        # If original differs from any checked form, fail closed
        # (attacker could be using normalization to bypass)
        if normalized != text and (
            _DATA_URI_SCHEME.search(normalized) or _DATA_URI_SCHEME.search(text)
        ):
            raise PrivacyPipelineError() from None


def _validate_data_uri_in_text(text: str, consume_budget: Callable[[int], None]) -> None:
    """Extract and validate data: URIs found in text."""
    for scheme in _DATA_URI_SCHEME.finditer(text):
        start = scheme.end()
        end = len(text)
        if end - start > _MAX_DATA_URI_HEADER + _MAX_INLINE_DATA_BYTES + 1:
            raise PrivacyPipelineError() from None
        consume_budget(end - start)
        # An entire angle-autolink scalar has a single, explicit outer frame. In
        # prose, count everything through the end, including Markdown delimiters.
        if (
            scheme.start() == 1
            and text.startswith("<")
            and text.endswith(">")
            and text.find(">", start) == end - 1
            and text.find("<", start) < 0
        ):
            end -= 1
        comma = text.find(",", start, end)
        if comma < 0:
            # A label such as "data:pending" has no data payload.
            if re.fullmatch(r"[A-Za-z0-9_-]+", text[start:end]):
                continue
            raise PrivacyPipelineError() from None
        if comma + 1 - scheme.start() > _MAX_DATA_URI_HEADER:
            raise PrivacyPipelineError() from None
        declaration = text[start:comma]
        media, *parameters = declaration.lower().split(";")
        if (
            (declaration and not declaration.isascii())
            or (media and media not in _SAFE_TEXT_MIME_TYPES)
            or (parameters and (len(parameters) != 1 or parameters[0] not in _CHARSETS))
        ):
            raise PrivacyPipelineError() from None

        body = text[comma + 1 : end]
        # Without base64 or percent escapes, UTF-8 encoding yields precisely the
        # decoded payload bytes. Any fetched prefix is bounded by the same budget.
        if (
            "%" in body
            or (body and not body.isprintable())
            or (parameters in (["charset=ascii"], ["charset=us-ascii"]) and not body.isascii())
            or len(body.encode("utf-8")) > _MAX_INLINE_DATA_BYTES
        ):
            raise PrivacyPipelineError() from None


def _normalize_mime_type(mime_type: str) -> str:
    base, _, _ = mime_type.partition(";")
    return base.strip().lower()


def _is_unsafe_block_type(block_type: str) -> bool:
    return block_type in _UNSAFE_BLOCK_TYPES or block_type.startswith(
        ("image/", "audio/", "video/")
    )


def _has_unsafe_mime_value(mime_value: object) -> bool:
    if type(mime_value) is not str:
        return True
    return _normalize_mime_type(mime_value) not in _SAFE_TEXT_MIME_TYPES


def is_supported_media(value: object) -> bool:
    """Recognize an explicitly enabled, bounded MCP media block."""
    if type(value) is not dict or value.keys() != {"type", "mimeType", "data"}:
        return False
    kind, mime, encoded = value["type"], value["mimeType"], value["data"]
    if not all(type(item) is str for item in (kind, mime, encoded)) or not 0 < len(encoded) <= 4 * (
        (_MAX_MEDIA_BYTES + 2) // 3
    ):
        return False
    signatures = _MEDIA_SIGNATURES.get((kind, mime))
    if signatures is None:
        return False
    try:
        body = b64decode(encoded, validate=True)
    except (Base64Error, ValueError):
        return False
    return (
        len(body) <= _MAX_MEDIA_BYTES
        and body.startswith(signatures)
        and b64encode(body).decode("ascii") == encoded
    )


@dataclass(frozen=True, slots=True)
class ContentFilterResult:
    """Filtered lossless tree paired with replaced unsafe block count."""

    payload: object
    replaced_blocks: int


class _FilterSession:
    """Per-invocation bounded traversal state for one ``ContentFilter.filter`` pass."""

    def __init__(
        self,
        consume_node: Callable[[], None],
        consume_chars: Callable[[int], None],
        *,
        allow_media: bool,
    ) -> None:
        self._allow_media = allow_media
        self._consume_node = consume_node
        self._consume_chars = consume_chars
        self.active: set[int] = set()
        self.replaced_blocks = 0
        self.budget = _MAX_DOCUMENT

    def consume_budget(self, cost: int) -> None:
        self._consume_chars(cost)
        self.budget -= cost
        if self.budget < 0:
            raise PrivacyPipelineError() from None

    def withhold_or_replace(self, *, is_root: bool) -> dict[str, str]:
        if is_root:
            raise PrivacyPipelineError() from None
        self.replaced_blocks += 1
        return _notice_block()

    def filter_node(self, node: object, *, depth: int, is_root: bool) -> object:
        self._consume_node()
        if depth > _MAX_DEPTH:
            raise PrivacyPipelineError() from None
        if node is None or type(node) in (bool, int):
            self.consume_budget(1)
            return node
        if type(node) is _Number:
            if _NUMBER_LEXEME_RE.fullmatch(node.lexeme) is None:
                raise PrivacyPipelineError() from None
            self.consume_budget(len(node.lexeme))
            return node
        if type(node) is str:
            self.consume_budget(len(node))
            return _validate_text(node, self.consume_budget)
        if isinstance(node, (bytes, bytearray, memoryview)):
            raise PrivacyPipelineError() from None

        container_id = id(node)
        if container_id in self.active:
            raise PrivacyPipelineError() from None
        self.active.add(container_id)
        try:
            self.consume_budget(1)
            if type(node) is list:
                return [self.filter_node(item, depth=depth + 1, is_root=False) for item in node]
            if type(node) is dict:
                return self._filter_dict(node, depth=depth, is_root=is_root)
            return self._filter_sdk_model(node, depth=depth, is_root=is_root)
        finally:
            self.active.discard(container_id)

    def _reject_nested_raw_binary(self, value: object, *, depth: int) -> None:
        self._consume_node()
        self.consume_budget(1 + (len(value) if type(value) is str else 0))
        if depth > _MAX_DEPTH:
            raise PrivacyPipelineError() from None
        if isinstance(value, (bytes, bytearray, memoryview)):
            raise PrivacyPipelineError() from None
        if type(value) is dict:
            cid = id(value)
            if cid in self.active:
                raise PrivacyPipelineError() from None
            self.active.add(cid)
            try:
                for key, item in value.items():
                    if type(key) is not str:
                        raise PrivacyPipelineError() from None
                    self.consume_budget(len(key))
                    self._reject_nested_raw_binary(item, depth=depth + 1)
            finally:
                self.active.discard(cid)
        elif type(value) is list:
            cid = id(value)
            if cid in self.active:
                raise PrivacyPipelineError() from None
            self.active.add(cid)
            try:
                for item in value:
                    self._reject_nested_raw_binary(item, depth=depth + 1)
            finally:
                self.active.discard(cid)

    def _filter_sdk_model(self, node: object, *, depth: int, is_root: bool) -> object:
        if type(node) is CallToolResult:
            if type(node.is_error) is not bool or type(node.content) is not list:
                raise PrivacyPipelineError() from None
            envelope: dict[str, object] = {
                "content": [
                    self.filter_node(item, depth=depth + 1, is_root=False) for item in node.content
                ],
                "isError": node.is_error,
            }
            if node.structured_content is not None:
                envelope["structuredContent"] = self.filter_node(
                    node.structured_content, depth=depth + 1, is_root=False
                )
            if node.meta is not None:
                envelope["_meta"] = self.filter_node(node.meta, depth=depth + 1, is_root=False)
            return envelope

        if type(node) is TextContent:
            if type(node.text) is not str:
                raise PrivacyPipelineError() from None
            self.consume_budget(len(node.text))
            block: dict[str, object] = {
                "type": "text",
                "text": _validate_text(node.text, self.consume_budget),
            }
            if node.annotations is not None:
                block["annotations"] = self._filter_annotations(node.annotations, depth=depth + 1)
            if node.meta is not None:
                block["_meta"] = self.filter_node(node.meta, depth=depth + 1, is_root=False)
            return block

        if type(node) is ImageContent or type(node) is AudioContent:
            self._reject_nested_raw_binary(node.data, depth=depth + 1)
            media = {"type": node.type, "mimeType": node.mime_type, "data": node.data}
            if self._allow_media and is_supported_media(media):
                return media
            return self.withhold_or_replace(is_root=is_root)
        if type(node) is BlobResourceContents:
            self._reject_nested_raw_binary(node.blob, depth=depth + 1)
            return self.withhold_or_replace(is_root=is_root)
        if type(node) is ResourceLink:
            return self.withhold_or_replace(is_root=is_root)

        if type(node) is EmbeddedResource:
            return self._filter_embedded_resource_model(node, depth=depth, is_root=is_root)

        if type(node) is TextResourceContents:
            resource_dict = self._text_resource_model_to_dict(node)
            filtered = self._filter_text_resource_dict(resource_dict, depth=depth)
            if filtered is None:
                raise PrivacyPipelineError() from None
            return filtered

        raise PrivacyPipelineError() from None

    def _filter_annotations(self, annotations: Annotations, *, depth: int) -> object:
        raw = annotations.model_dump(by_alias=True, exclude_none=True)
        return self.filter_node(raw, depth=depth + 1, is_root=False)

    def _filter_embedded_resource_model(
        self, node: EmbeddedResource, *, depth: int, is_root: bool
    ) -> object:
        if type(node.resource) is not TextResourceContents:
            if type(node.resource) is BlobResourceContents:
                self._reject_nested_raw_binary(node.resource.blob, depth=depth + 1)
            return self.withhold_or_replace(is_root=is_root)
        resource_dict = self._text_resource_model_to_dict(node.resource)
        filtered_resource = self._filter_text_resource_dict(resource_dict, depth=depth + 1)
        if filtered_resource is None:
            return self.withhold_or_replace(is_root=is_root)
        result: dict[str, object] = {"type": "resource", "resource": filtered_resource}
        if node.annotations is not None:
            result["annotations"] = self._filter_annotations(node.annotations, depth=depth + 1)
        if node.meta is not None:
            result["_meta"] = self.filter_node(node.meta, depth=depth + 1, is_root=False)
        return result

    @staticmethod
    def _text_resource_model_to_dict(resource: TextResourceContents) -> dict[object, object]:
        if type(resource.uri) is not str:
            raise PrivacyPipelineError() from None
        result: dict[object, object] = {"uri": resource.uri, "text": resource.text}
        if resource.mime_type is not None:
            result["mimeType"] = resource.mime_type
        if resource.meta is not None:
            result["_meta"] = resource.meta
        return result

    def _filter_dict(self, node: dict[object, object], *, depth: int, is_root: bool) -> object:
        validated: dict[str, object] = {}
        for key, value in node.items():
            if type(key) is not str:
                raise PrivacyPipelineError() from None
            self.consume_budget(len(key))
            _validate_text(key, self.consume_budget)
            validated[key] = value

        if "type" in validated:
            raw_type = validated["type"]
            if type(raw_type) is not str:
                if any(key in _SUSPICIOUS_TYPED_BLOCK_KEYS for key in validated):
                    raise PrivacyPipelineError() from None
            else:
                block_type = raw_type.strip().lower()
                if block_type == "text" and (
                    "text" not in validated
                    or type(validated["text"]) is not str
                    or any(key in _DISALLOWED_TEXT_BLOCK_KEYS for key in validated)
                ):
                    raise PrivacyPipelineError() from None
                if _is_unsafe_block_type(block_type):
                    for field_val in validated.values():
                        self._reject_nested_raw_binary(field_val, depth=depth + 1)
                    if self._allow_media and is_supported_media(validated):
                        return validated
                    return self.withhold_or_replace(is_root=is_root)
                if block_type == "resource":
                    return self._filter_resource_dict(validated, depth=depth, is_root=is_root)

        if "blob" in validated:
            self._reject_nested_raw_binary(validated["blob"], depth=depth + 1)
            return self.withhold_or_replace(is_root=is_root)

        if "image_url" in validated:
            self._reject_nested_raw_binary(validated["image_url"], depth=depth + 1)
            return self.withhold_or_replace(is_root=is_root)

        if ("mimeType" in validated or "mime_type" in validated) and any(
            key in validated for key in ("data", "uri", "url")
        ):
            mime_value = (
                validated["mimeType"] if "mimeType" in validated else validated["mime_type"]
            )
            if _has_unsafe_mime_value(mime_value):
                for field_val in validated.values():
                    self._reject_nested_raw_binary(field_val, depth=depth + 1)
                return self.withhold_or_replace(is_root=is_root)

        return {
            key: self.filter_node(val, depth=depth + 1, is_root=False)
            for key, val in validated.items()
        }

    def _filter_resource_dict(
        self, node: dict[str, object], *, depth: int, is_root: bool
    ) -> object:
        if any(key not in _RESOURCE_WRAPPER_KEYS for key in node):
            self._reject_nested_raw_binary(node, depth=depth + 1)
            return self.withhold_or_replace(is_root=is_root)
        resource = node.get("resource")
        if type(resource) is TextResourceContents:
            resource_dict = self._text_resource_model_to_dict(resource)
        elif type(resource) is dict:
            self._reject_nested_raw_binary(resource, depth=depth + 1)
            resource_dict = resource
        else:
            self._reject_nested_raw_binary(resource, depth=depth + 1)
            return self.withhold_or_replace(is_root=is_root)

        filtered_resource = self._filter_text_resource_dict(resource_dict, depth=depth + 1)
        if filtered_resource is None:
            return self.withhold_or_replace(is_root=is_root)

        result: dict[str, object] = {"type": "resource", "resource": filtered_resource}
        for optional_key in ("annotations", "meta", "_meta"):
            if optional_key in node:
                result[optional_key] = self.filter_node(
                    node[optional_key], depth=depth + 1, is_root=False
                )
        return result

    def _filter_text_resource_dict(
        self, resource: dict[object, object], *, depth: int
    ) -> dict[str, object] | None:
        if depth > _MAX_DEPTH:
            raise PrivacyPipelineError() from None
        if any(type(key) is not str or key not in _RESOURCE_TEXT_KEYS for key in resource):
            return None
        if "text" not in resource or type(resource["text"]) is not str:
            return None
        if "mimeType" in resource and "mime_type" in resource:
            return None
        for mime_key in ("mimeType", "mime_type"):
            if mime_key in resource and _has_unsafe_mime_value(resource[mime_key]):
                return None
        if "uri" in resource:
            uri = resource["uri"]
            if type(uri) is not str:
                return None
            _validate_text(uri, self.consume_budget)
            if uri.strip().lower().startswith("data:"):
                return None

        filtered: dict[str, object] = {}
        for key, value in resource.items():
            if type(key) is not str:
                raise PrivacyPipelineError() from None
            filtered[key] = self.filter_node(value, depth=depth + 1, is_root=False)
        return filtered


class ContentFilter:
    """Recursively filter binary, media, and malformed payloads while preserving lossless JSON."""

    def filter(
        self,
        payload: object,
        *,
        consume_node: Callable[[], None] = lambda: None,
        consume_chars: Callable[[int], None] = lambda _count: None,
        allow_media: bool = False,
    ) -> ContentFilterResult:
        """
        Validate ``payload``, replacing nested media/binary blocks and
        failing closed on errors.
        """
        session = _FilterSession(consume_node, consume_chars, allow_media=allow_media is True)
        filtered = session.filter_node(payload, depth=0, is_root=True)
        return ContentFilterResult(payload=filtered, replaced_blocks=session.replaced_blocks)
