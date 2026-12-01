"""Presentation projection for analytical measurements with exact source spans."""

from __future__ import annotations

from dataclasses import dataclass
from unicodedata import category, name

from cloakroom.errors import VaultError

_MARKDOWN = "*_~\x60"
_MAX_NESTING = 64


@dataclass(repr=False, slots=True)
class MeasurementView:
    """Semantic text and the source edges owned by paired presentation markers."""

    text: str
    _openings: dict[int, int]
    _closings: dict[int, int]

    def source_span(self, start: int, end: int) -> tuple[int, int]:
        while start in self._openings:
            start = self._openings[start]
        while end in self._closings:
            end = self._closings[end]
        return start, end


def measurement_projection(text: str) -> MeasurementView:
    """Blank paired formatting without moving text or removing unit punctuation."""
    stack: list[tuple[str, int, int]] = []
    projected: list[str] | None = None
    openings: dict[int, int] = {}
    closings: dict[int, int] = {}
    start = 0
    while start < len(text):
        char = text[start]
        end = start + 1
        left = text[start - 1] if start else ""
        spaced_quotes = False
        if char in _MARKDOWN:
            while end < len(text) and text[end] == char:
                end += 1
            if char == "~" and end - start < 2:
                start = end
                continue
            marker = text[start:end]
            opens = closes = True
        elif char in "\"'":
            marker = char
            opens = closes = True
        else:
            kind = category(char)
            label = name(char, "") if kind in {"Pi", "Pf", "Ps", "Pe", "So"} else ""
            spaced_quotes = "QUOTATION MARK" in label
            if not spaced_quotes and "CORNER BRACKET" not in label:
                start = end
                continue
            marker = label
            for direction in ("LEFT-POINTING ", "RIGHT-POINTING ", "LEFT ", "RIGHT "):
                marker = marker.replace(direction, "")
            if spaced_quotes:
                # Quotation direction and inner spacing vary by locale.
                marker = marker.replace("LOW-9 ", "").replace("TURNED ", "")
                opens = closes = True
            else:
                opens = kind == "Ps"
                closes = kind == "Pe"

        right = text[end] if end < len(text) else ""
        if char == "*" and left and not left.isspace() and stack:
            run_length = end - start
            nested_lengths: list[int] = []
            nested_length = 0
            for nested_marker, _, _ in reversed(stack):
                if nested_marker != "*" * len(nested_marker):
                    break
                nested_lengths.append(len(nested_marker))
                nested_length += len(nested_marker)
                if nested_length >= run_length:
                    break
            if nested_length == run_length and len(nested_lengths) > 1:
                closing = start
                while closing < end:
                    marker, opening, first = stack.pop()
                    closing_end = closing + len(marker)
                    last = closing
                    while first < last and text[first].isspace():
                        first += 1
                    while last > first and text[last - 1].isspace():
                        last -= 1
                    if first < last:
                        if projected is None:
                            projected = list(text)
                        projected[opening:first] = " " * (first - opening)
                        projected[last:closing_end] = " " * (closing_end - last)
                        openings[first] = opening
                        closings[last] = closing_end
                    closing = closing_end
                start = end
                continue
        if left == "\\" or (
            (char in _MARKDOWN or char in "'\u2019") and left.isalnum() and right.isalnum()
        ):
            start = end
            continue
        if (
            closes
            and left
            and (spaced_quotes or not left.isspace())
            and stack
            and stack[-1][0] == marker
        ):
            _, opening, first = stack.pop()
            last = start
            while first < last and text[first].isspace():
                first += 1
            while last > first and text[last - 1].isspace():
                last -= 1
            if first < last:
                if projected is None:
                    projected = list(text)
                projected[opening:first] = " " * (first - opening)
                projected[last:end] = " " * (end - last)
                openings[first] = opening
                closings[last] = end
        elif opens and right and (spaced_quotes or not right.isspace()):
            if len(stack) == _MAX_NESTING:
                raise VaultError() from None
            stack.append((marker, start, end))
        start = end
    return MeasurementView(text if projected is None else "".join(projected), openings, closings)
