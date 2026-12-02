"""``restore_issued`` is the operator's local view of one handle; it never reaches a SECRET."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, cast

from cloakroom.vault.hydrator import restore_issued
from cloakroom.vault.storage import VaultStorage


class _Store:
    """Stands in for the vault; fails the test if a SECRET is ever looked up."""

    def __init__(self, held: dict[tuple[str, int], bytes]) -> None:
        self.held = held
        self.asked: list[object] = []

    @contextmanager
    def _restore_snapshot(
        self, tokens: Any, *, session_id: str | None = None, expected: Any = None
    ) -> Iterator[tuple[Any, Any]]:
        self.asked.append((tuple(tokens), session_id))
        assert all(entity != "SECRET" for entity, _ in tokens)
        values = {t: (self.held[t], 1) for t in tokens if t in self.held}
        yield ("generation", 1), (values if len(values) == len(tokens) else None)


def _reveal(store: _Store, token: str) -> str | None:
    return restore_issued(cast(VaultStorage, store), "session-1", token)


def test_a_held_handle_is_shown_and_a_missing_one_is_not() -> None:
    store = _Store({("ACCT", 1): b'"50100234567890"'})
    assert _reveal(store, "[ACCT_1]") == "50100234567890"
    assert store.asked == [((("ACCT", 1),), "session-1")]
    assert _reveal(store, "[ACCT_2]") is None


def test_a_secret_is_refused_before_the_vault_is_asked() -> None:
    store = _Store({("SECRET", 1): b'"hunter2"'})
    assert _reveal(store, "[SECRET_1]") is None
    assert store.asked == []


def test_anything_but_exactly_one_handle_is_refused() -> None:
    store = _Store({("ACCT", 1): b'"a"', ("ACCT", 2): b'"b"'})
    for text in ("[ACCT_1] [ACCT_2]", "x [ACCT_1]", "ACCT_1", "", "[acct_1]"):
        assert _reveal(store, text) is None, text
