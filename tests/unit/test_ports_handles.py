"""Unit tests for handle formatting helper."""

from cloakroom.ports.handles import format_handle


def test_format_handle_without_suffix() -> None:
    """Format handle without suffix produces [TYPE_N] format."""
    assert format_handle("ACCT", 1) == "[ACCT_1]"
    assert format_handle("PERSON", 42) == "[PERSON_42]"
    assert format_handle("SECRET", 999) == "[SECRET_999]"


def test_format_handle_with_suffix() -> None:
    """Format handle with suffix produces [TYPE_N#suffix] format."""
    assert format_handle("ACCT", 1, "k3f") == "[ACCT_1#k3f]"
    assert format_handle("PERSON", 42, "xyz") == "[PERSON_42#xyz]"


def test_format_handle_zero_sequence() -> None:
    """Format handle with zero sequence number."""
    assert format_handle("ACCT", 0) == "[ACCT_0]"
    assert format_handle("ACCT", 0, "abc") == "[ACCT_0#abc]"
