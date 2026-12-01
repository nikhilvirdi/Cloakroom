"""Comparison normalization shared by the vault and configured aliases."""

import re
from unicodedata import decimal, normalize

from cloakroom.errors import VaultError

_TITLE = re.compile(r"^(?:(?:dr|mr|mrs|ms|prof|shri|smt)\.?\s+)+")


def _text_key(value: str) -> str:
    return " ".join(normalize("NFKC", normalize("NFKC", value).casefold()).split())


def _digits(value: str, separators: str) -> str | None:
    digits: list[str] = []
    for char in value:
        if char in separators or char.isspace():
            continue
        number = decimal(char, None)
        if number is None:
            return None
        digits.append(str(number))
    return "".join(digits) or None


def normalize_entity(entity: str, value: str) -> str:
    if not value or not value.strip() or any(0xD800 <= ord(char) <= 0xDFFF for char in value):
        raise VaultError() from None
    if entity == "PERSON":
        return _TITLE.sub("", _text_key(value))
    if entity == "QUANTITY":
        # Case can distinguish units such as mW from MW.
        return " ".join(normalize("NFC", value).split())
    if entity in ("ORG", "ADDR", "DATE", "AMOUNT"):
        return _text_key(value)
    if entity == "EMAIL":
        local, separator, domain = value.strip().rpartition("@")
        if (
            not separator
            or not local
            or not domain
            or "@" in local
            or any(char.isspace() or ord(char) < 32 for char in local + domain)
        ):
            raise VaultError() from None
        return local + "@" + normalize("NFC", domain.lower())
    if entity == "PHONE":
        text = value.strip()
        plus = text.startswith("+")
        digits = _digits(text[1:] if plus else text, "().-")
        if digits is not None:
            return ("+" if plus else "") + digits
    if entity in ("ACCT", "GOVID", "MED_ID"):
        return _digits(value, "-") or value
    # Secrets and nonnumeric identifier formats have no inferred equivalences.
    return value
