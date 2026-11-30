"""Shared span models, entity precedence, and fail-closed overlap resolution."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final, NamedTuple, Protocol, TypeVar

from cloakroom.errors import PrivacyPipelineError

ENTITY_PRIORITY: Final[dict[str, int]] = {
    "SECRET": 12,
    "EMAIL": 11,
    "GOVID": 10,
    "ACCT": 9,
    "MED_ID": 8,
    "PHONE": 7,
    "PERSON": 6,
    "ORG": 5,
    "ADDR": 4,
    "AMOUNT": 3,
    "DATE": 2,
    "QUANTITY": 1,
}


class TextSpan(NamedTuple):
    """Span match emitted by a scanner stage (such as a Gazetteer or detector adapter)."""

    value: str
    entity_type: str
    start: int
    end: int
    explicit: bool = False
    measure: str | None = None


class _SpanLike(Protocol):
    @property
    def entity_type(self) -> str: ...

    @property
    def start(self) -> int: ...

    @property
    def end(self) -> int: ...


_SpanT = TypeVar("_SpanT", bound=_SpanLike)


def resolve_overlaps(spans: Sequence[_SpanT]) -> list[_SpanT]:
    """Select non-overlapping spans in O(M log M), failing closed on crossing overlaps.

    Contained spans are subsumed when the enclosing placeholder preserves identifier protection.
    Crossing spans or a mandatory identifier inside a lower tier cannot be split safely and
    raise ``PrivacyPipelineError``.
    """
    if not spans:
        return []

    ordered = sorted(
        spans,
        key=lambda s: (s.start, -(s.end - s.start), -ENTITY_PRIORITY.get(s.entity_type, 0)),
    )
    selected: list[_SpanT] = []
    for candidate in ordered:
        if not selected:
            selected.append(candidate)
            continue

        previous = selected[-1]
        if candidate.start >= previous.end:
            selected.append(candidate)
        elif candidate.end <= previous.end:
            if (
                ENTITY_PRIORITY.get(candidate.entity_type, 0)
                >= ENTITY_PRIORITY["PHONE"]
                > ENTITY_PRIORITY.get(previous.entity_type, 0)
            ):
                raise PrivacyPipelineError() from None
        else:
            raise PrivacyPipelineError() from None

    return selected
