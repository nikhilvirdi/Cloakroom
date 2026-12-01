"""Egress destination extractor with homoglyph and IDNA/punycode normalization.

A-04: Extracts concrete destinations from tool arguments via egress_fields,
normalizes IDNA/punycode, detects homoglyphs, and flags unknown domains.
"""

from __future__ import annotations

import unicodedata
from typing import Any

import idna

from cloakroom.errors import PolicyError


def extract_destinations(
    arguments: dict[str, Any], egress_fields: tuple[str, ...]
) -> tuple[str, ...]:
    """
    Extract destination addresses from tool arguments via JSONPath-like field paths.

    Args:
        arguments: Tool call arguments dict
        egress_fields: Tuple of field paths (e.g., "to", "recipient.email")

    Returns:
        Tuple of extracted destination strings
    """
    destinations: list[str] = []

    for field_path in egress_fields:
        value = _extract_field(arguments, field_path)
        if value is not None:
            # Support both single values and lists
            if isinstance(value, (list, tuple)):
                destinations.extend(str(v) for v in value if v)
            elif value:
                destinations.append(str(value))

    return tuple(destinations)


def _extract_field(data: dict[str, Any], path: str) -> Any:
    """
    Extract field from nested dict via dot-separated path.

    Args:
        data: Dictionary to extract from
        path: Dot-separated field path (e.g., "recipient.email")

    Returns:
        Extracted value or None if path doesn't exist
    """
    parts = path.split(".")
    current: Any = data

    for part in parts:
        if not isinstance(current, dict):
            return None
        current = current.get(part)
        if current is None:
            return None

    return current


def normalize_domain(domain: str) -> str:
    """
    Normalize domain via IDNA/punycode encoding.

    Args:
        domain: Domain name (may contain Unicode), or email address

    Returns:
        ASCII punycode-encoded domain (or normalized email)

    Raises:
        PolicyError: If IDNA encoding fails
    """
    # Handle email addresses - extract domain part
    if "@" in domain:
        local, domain_part = domain.rsplit("@", 1)
        try:
            normalized_domain = idna.encode(domain_part).decode("ascii")
            return f"{local}@{normalized_domain}"
        except (idna.IDNAError, UnicodeError):
            raise PolicyError() from None

    # Handle plain domains
    try:
        return idna.encode(domain).decode("ascii")
    except (idna.IDNAError, UnicodeError):
        raise PolicyError() from None


def detect_homoglyph(text: str) -> bool:
    """
    Detect potential homoglyph/confusable characters.

    Checks if text contains characters from multiple scripts that could
    be used for visual spoofing (e.g., Cyrillic 'a' (U+0430) vs Latin 'a').

    Args:
        text: Text to check

    Returns:
        True if potential homoglyph detected
    """
    if not text:
        return False

    # Collect unique script categories (excluding Common and Inherited)
    scripts: set[str] = set()

    for char in text:
        if char.isalnum():
            script = unicodedata.name(char, "").split()[0] if ord(char) > 127 else "LATIN"
            # Ignore common punctuation/numbers
            if script not in ("DIGIT", "COMMON", "INHERITED", ""):
                scripts.add(script)

    # If multiple distinct scripts present, flag as potential homoglyph
    return len(scripts) > 1


def check_destinations(
    destinations: tuple[str, ...], trusted_contacts: frozenset[str]
) -> tuple[str, ...]:
    """
    Check destinations against trusted contacts and detect anomalies.

    Args:
        destinations: Extracted destination addresses
        trusted_contacts: User-promoted trusted contact set (normalized)

    Returns:
        Tuple of flags: "UNKNOWN_DOMAIN", "HOMOGLYPH_WARNING"
    """
    flags: list[str] = []

    for dest in destinations:
        # Try to normalize destination
        try:
            normalized = normalize_domain(dest)
        except PolicyError:
            # Invalid IDNA encoding - flag as unknown
            if "UNKNOWN_DOMAIN" not in flags:
                flags.append("UNKNOWN_DOMAIN")
            continue

        # Check if destination is trusted (check both normalized and original)
        if (
            normalized not in trusted_contacts
            and dest not in trusted_contacts
            and "UNKNOWN_DOMAIN" not in flags
        ):
            flags.append("UNKNOWN_DOMAIN")

        # Check for homoglyph spoofing
        if detect_homoglyph(dest) and "HOMOGLYPH_WARNING" not in flags:
            flags.append("HOMOGLYPH_WARNING")

    # Return sorted unique flags
    return tuple(sorted(flags))
