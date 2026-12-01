"""Bounded Pike NFA regular-expression compiler and executor for custom detectors."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from cloakroom.errors import PrivacyPipelineError

_DEFAULT_MAX_PATTERN_CHARS: Final[int] = 512
_DEFAULT_MAX_CUSTOM_STATES: Final[int] = 256
_MAX_QUANTIFIER_REPEAT: Final[int] = 128
_FLAG_CHARS: Final[frozenset[str]] = frozenset({"i", "m", "s", "a"})
_SIMPLE_ESCAPES: Final[dict[str, str]] = {
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "f": "\f",
    "v": "\v",
    "a": "\a",
}

CharPred = Callable[[str], bool]


class StepBudget:
    """Deterministic NFA step budget shared across custom regex executions in one scan."""

    __slots__ = ("consumed", "remaining")

    def __init__(self, limit: int) -> None:
        self.consumed = 0
        self.remaining = limit

    def consume(self, count: int = 1) -> None:
        self.remaining -= count
        if self.remaining < 0:
            raise PrivacyPipelineError() from None
        self.consumed += count


@dataclass(frozen=True, slots=True)
class _Flags:
    ignorecase: bool = False
    multiline: bool = False
    dotall: bool = False
    ascii_only: bool = False

    def with_letters(self, letters: str) -> _Flags:
        ic = self.ignorecase
        ml = self.multiline
        ds = self.dotall
        ao = self.ascii_only
        for ch in letters:
            if ch == "i":
                ic = True
            elif ch == "m":
                ml = True
            elif ch == "s":
                ds = True
            elif ch == "a":
                ao = True
            else:
                raise PrivacyPipelineError() from None
        return _Flags(ignorecase=ic, multiline=ml, dotall=ds, ascii_only=ao)


def _is_word_char(ch: str, *, ascii_only: bool) -> bool:
    if ascii_only:
        return ("a" <= ch <= "z") or ("A" <= ch <= "Z") or ("0" <= ch <= "9") or ch == "_"
    return ch == "_" or ch.isalnum()


def _is_digit_char(ch: str, *, ascii_only: bool) -> bool:
    if ascii_only:
        return "0" <= ch <= "9"
    return ch.isdigit()


def _category_pred(code: str, *, ascii_only: bool) -> CharPred:
    if code == "d":
        return lambda ch: _is_digit_char(ch, ascii_only=ascii_only)
    if code == "D":
        return lambda ch: not _is_digit_char(ch, ascii_only=ascii_only)
    if code == "w":
        return lambda ch: _is_word_char(ch, ascii_only=ascii_only)
    if code == "W":
        return lambda ch: not _is_word_char(ch, ascii_only=ascii_only)
    if code == "s":
        return lambda ch: (" \t\n\r\f\v".find(ch) != -1) if ascii_only else ch.isspace()
    if code == "S":
        return lambda ch: (" \t\n\r\f\v".find(ch) == -1) if ascii_only else not ch.isspace()
    raise PrivacyPipelineError() from None


def _literal_pred(ch: str, *, ignorecase: bool, ascii_only: bool) -> CharPred:
    if not ignorecase:
        return lambda candidate: candidate == ch
    # The stdlib only evaluates a single escaped character here.
    pattern = re.compile(re.escape(ch), re.I | (re.A if ascii_only else 0))
    return lambda candidate: pattern.fullmatch(candidate) is not None


def _range_pred(start: str, end: str, *, ignorecase: bool, ascii_only: bool) -> CharPred:
    if not ignorecase:
        return lambda ch: ord(start) <= ord(ch) <= ord(end)
    pattern = re.compile(
        f"[{re.escape(start)}-{re.escape(end)}]", re.I | (re.A if ascii_only else 0)
    )
    return lambda candidate: pattern.fullmatch(candidate) is not None


def _class_pred(items: tuple[CharPred, ...], *, negated: bool) -> CharPred:
    if not negated:
        return lambda ch: any(pred(ch) for pred in items)
    return lambda ch: not any(pred(ch) for pred in items)


# --- AST nodes ---
class _Node:
    __slots__ = ()


@dataclass(frozen=True, slots=True)
class _CharNode(_Node):
    pred: CharPred
    is_any: bool = False
    work: int = 1


@dataclass(frozen=True, slots=True)
class _AnchorNode(_Node):
    kind: str  # ^ $ \A \Z \b \B
    multiline: bool = False
    ascii_only: bool = False


@dataclass(frozen=True, slots=True)
class _LookNode(_Node):
    positive: bool
    lookbehind: bool
    items: tuple[_CharNode, ...]


@dataclass(frozen=True, slots=True)
class _SeqNode(_Node):
    parts: tuple[_Node, ...]


@dataclass(frozen=True, slots=True)
class _AltNode(_Node):
    branches: tuple[_Node, ...]


@dataclass(frozen=True, slots=True)
class _RepeatNode(_Node):
    body: _Node
    minimum: int
    maximum: int | None
    greedy: bool


def _can_match_empty_ast(node: _Node) -> bool:
    """Return True if any path through ``node`` can match without consuming a character."""
    if isinstance(node, _CharNode):
        return False
    if isinstance(node, (_AnchorNode, _LookNode)):
        return True
    if isinstance(node, _SeqNode):
        return all(_can_match_empty_ast(part) for part in node.parts)
    if isinstance(node, _AltNode):
        return any(_can_match_empty_ast(branch) for branch in node.branches)
    if isinstance(node, _RepeatNode):
        return node.minimum == 0 or _can_match_empty_ast(node.body)
    return True


def _fixed_look_items(node: _Node) -> tuple[_CharNode, ...]:
    if isinstance(node, _CharNode):
        return (node,)
    if isinstance(node, _SeqNode):
        preds: list[_CharNode] = []
        for part in node.parts:
            preds.extend(_fixed_look_items(part))
            if len(preds) > _MAX_QUANTIFIER_REPEAT:
                raise PrivacyPipelineError() from None
        return tuple(preds)
    if isinstance(node, _RepeatNode) and node.maximum is not None and node.minimum == node.maximum:
        inner = _fixed_look_items(node.body)
        if node.minimum == 0 or len(inner) * node.minimum > _MAX_QUANTIFIER_REPEAT:
            raise PrivacyPipelineError() from None
        return inner * node.minimum
    raise PrivacyPipelineError() from None


class _Parser:
    """Recursive-descent parser for a bounded linear-time regex subset."""

    def __init__(self, pattern: str) -> None:
        self._pattern = pattern
        self._pos = 0
        self._len = len(pattern)
        self._global_flags = _Flags()

    def parse(self) -> tuple[_Node, _Flags]:
        if self._pattern.startswith("(?"):
            # Consume optional leading global inline flags like (?i) or (?ai).
            saved = self._pos
            flags_read = self._try_global_flags()
            if flags_read is not None:
                self._global_flags = flags_read
            else:
                self._pos = saved
        ast = self._parse_alt(self._global_flags)
        if self._pos != self._len:
            raise PrivacyPipelineError() from None
        return ast, self._global_flags

    def _try_global_flags(self) -> _Flags | None:
        if not self._pattern.startswith("(?", self._pos):
            return None
        cursor = self._pos + 2
        if cursor >= self._len or self._pattern[cursor] not in _FLAG_CHARS:
            return None
        letters: list[str] = []
        while cursor < self._len and self._pattern[cursor] in _FLAG_CHARS:
            letters.append(self._pattern[cursor])
            cursor += 1
        if cursor < self._len and self._pattern[cursor] == ")":
            self._pos = cursor + 1
            return _Flags().with_letters("".join(letters))
        return None

    def _parse_alt(self, flags: _Flags) -> _Node:
        branches = [self._parse_seq(flags)]
        while self._pos < self._len and self._pattern[self._pos] == "|":
            self._pos += 1
            branches.append(self._parse_seq(flags))
        if len(branches) == 1:
            return branches[0]
        return _AltNode(tuple(branches))

    def _parse_seq(self, flags: _Flags) -> _Node:
        items: list[_Node] = []
        while self._pos < self._len and self._pattern[self._pos] not in "|)":
            atom = self._parse_atom(flags)
            if self._pos < self._len and self._pattern[self._pos] in "*+?{":
                atom = self._parse_quantifier(atom)
            items.append(atom)
        if not items:
            # Empty alternation branch or empty group is rejected to prevent 0-width storms.
            raise PrivacyPipelineError() from None
        if len(items) == 1:
            return items[0]
        return _SeqNode(tuple(items))

    def _parse_quantifier(self, body: _Node) -> _Node:
        if isinstance(body, (_AnchorNode, _LookNode)):
            raise PrivacyPipelineError() from None
        ch = self._pattern[self._pos]
        minimum = 0
        maximum: int | None = None
        if ch == "*":
            self._pos += 1
            minimum, maximum = 0, None
        elif ch == "+":
            self._pos += 1
            minimum, maximum = 1, None
        elif ch == "?":
            self._pos += 1
            minimum, maximum = 0, 1
        elif ch == "{":
            minimum, maximum = self._parse_brace_bounds()
        if self._pos < self._len and self._pattern[self._pos] == "+":
            # Possessive quantifiers are rejected cleanly.
            raise PrivacyPipelineError() from None
        greedy = True
        if self._pos < self._len and self._pattern[self._pos] == "?":
            self._pos += 1
            greedy = False
        if self._pos < self._len and self._pattern[self._pos] in "*+?{":
            raise PrivacyPipelineError() from None
        return _RepeatNode(body=body, minimum=minimum, maximum=maximum, greedy=greedy)

    def _parse_brace_bounds(self) -> tuple[int, int | None]:
        close = self._pattern.find("}", self._pos + 1)
        if close == -1:
            raise PrivacyPipelineError() from None
        spec = self._pattern[self._pos + 1 : close]
        self._pos = close + 1
        if "," not in spec:
            if not spec.isdigit():
                raise PrivacyPipelineError() from None
            val = int(spec)
            if not 0 <= val <= _MAX_QUANTIFIER_REPEAT:
                raise PrivacyPipelineError() from None
            return val, val
        left, right = spec.split(",", 1)
        if not left.isdigit() or (right and not right.isdigit()):
            raise PrivacyPipelineError() from None
        low = int(left)
        high = int(right) if right else None
        if low > _MAX_QUANTIFIER_REPEAT or (
            high is not None and (high > _MAX_QUANTIFIER_REPEAT or high < low)
        ):
            raise PrivacyPipelineError() from None
        return low, high

    def _parse_atom(self, flags: _Flags) -> _Node:
        ch = self._pattern[self._pos]
        if ch == ".":
            self._pos += 1
            pred: CharPred = (lambda _c: True) if flags.dotall else (lambda c: c != "\n")
            return _CharNode(pred=pred, is_any=True)
        if ch == "^":
            self._pos += 1
            return _AnchorNode("^", multiline=flags.multiline)
        if ch == "$":
            self._pos += 1
            return _AnchorNode("$", multiline=flags.multiline)
        if ch == "[":
            return self._parse_char_class(flags)
        if ch == "(":
            return self._parse_group(flags)
        if ch == "\\":
            return self._parse_escape(flags)
        if ch in "*+?{":
            raise PrivacyPipelineError() from None
        self._pos += 1
        return _CharNode(
            pred=_literal_pred(ch, ignorecase=flags.ignorecase, ascii_only=flags.ascii_only)
        )

    def _parse_group(self, flags: _Flags) -> _Node:
        self._pos += 1  # consume '('
        if self._pos >= self._len:
            raise PrivacyPipelineError() from None
        if self._pattern[self._pos] != "?":
            inner = self._parse_alt(flags)
            self._expect_close()
            return inner

        self._pos += 1  # consume '?'
        if self._pos >= self._len:
            raise PrivacyPipelineError() from None
        nxt = self._pattern[self._pos]
        if nxt == ":":
            self._pos += 1
            inner = self._parse_alt(flags)
            self._expect_close()
            return inner
        if self._pattern.startswith("=", self._pos) or self._pattern.startswith("!", self._pos):
            positive = nxt == "="
            self._pos += 1
            inner = self._parse_alt(flags)
            self._expect_close()
            return _LookNode(positive=positive, lookbehind=False, items=_fixed_look_items(inner))
        if self._pattern.startswith("<=", self._pos) or self._pattern.startswith("<!", self._pos):
            positive = self._pattern[self._pos + 1] == "="
            self._pos += 2
            inner = self._parse_alt(flags)
            self._expect_close()
            return _LookNode(positive=positive, lookbehind=True, items=_fixed_look_items(inner))
        if nxt in _FLAG_CHARS:
            letters: list[str] = []
            while self._pos < self._len and self._pattern[self._pos] in _FLAG_CHARS:
                letters.append(self._pattern[self._pos])
                self._pos += 1
            if self._pos >= self._len or self._pattern[self._pos] != ":":
                raise PrivacyPipelineError() from None
            self._pos += 1
            inner = self._parse_alt(flags.with_letters("".join(letters)))
            self._expect_close()
            return inner
        raise PrivacyPipelineError() from None

    def _expect_close(self) -> None:
        if self._pos >= self._len or self._pattern[self._pos] != ")":
            raise PrivacyPipelineError() from None
        self._pos += 1

    def _parse_escape(self, flags: _Flags) -> _Node:
        self._pos += 1
        if self._pos >= self._len:
            raise PrivacyPipelineError() from None
        esc = self._pattern[self._pos]
        self._pos += 1
        if esc in ("A", "Z"):
            return _AnchorNode(esc)
        if esc in ("b", "B"):
            return _AnchorNode(esc, ascii_only=flags.ascii_only)
        if esc in ("d", "D", "w", "W", "s", "S"):
            return _CharNode(pred=_category_pred(esc, ascii_only=flags.ascii_only))
        if esc in _SIMPLE_ESCAPES:
            return _CharNode(
                pred=_literal_pred(
                    _SIMPLE_ESCAPES[esc], ignorecase=flags.ignorecase, ascii_only=flags.ascii_only
                )
            )
        if esc == "x":
            return _CharNode(
                pred=_literal_pred(
                    self._read_hex_char(2), ignorecase=flags.ignorecase, ascii_only=flags.ascii_only
                )
            )
        if esc == "u":
            return _CharNode(
                pred=_literal_pred(
                    self._read_hex_char(4), ignorecase=flags.ignorecase, ascii_only=flags.ascii_only
                )
            )
        if esc == "U":
            return _CharNode(
                pred=_literal_pred(
                    self._read_hex_char(8), ignorecase=flags.ignorecase, ascii_only=flags.ascii_only
                )
            )
        if esc.isdigit() or esc in ("k", "g", "p", "P"):
            # Reject backreferences and unsupported property/group escapes.
            raise PrivacyPipelineError() from None
        return _CharNode(
            pred=_literal_pred(esc, ignorecase=flags.ignorecase, ascii_only=flags.ascii_only)
        )

    def _read_hex_char(self, count: int) -> str:
        end = self._pos + count
        if end > self._len:
            raise PrivacyPipelineError() from None
        hex_digits = self._pattern[self._pos : end]
        self._pos = end
        ch: str | None = None
        try:
            code = int(hex_digits, 16)
            candidate = chr(code)
            candidate.encode("utf-8")
            ch = candidate
        except (ValueError, UnicodeEncodeError):
            ch = None
        if ch is None:
            raise PrivacyPipelineError() from None
        return ch

    def _parse_char_class(self, flags: _Flags) -> _Node:
        self._pos += 1  # consume '['
        negated = False
        if self._pos < self._len and self._pattern[self._pos] == "^":
            negated = True
            self._pos += 1

        preds: list[CharPred] = []
        tokens: list[tuple[str, str | CharPred]] = []
        first = True
        while self._pos < self._len:
            ch = self._pattern[self._pos]
            if ch == "]" and not first:
                self._pos += 1
                break
            first = False
            if ch == "\\":
                self._pos += 1
                if self._pos >= self._len:
                    raise PrivacyPipelineError() from None
                esc = self._pattern[self._pos]
                self._pos += 1
                if esc in ("d", "D", "w", "W", "s", "S"):
                    tokens.append(("pred", _category_pred(esc, ascii_only=flags.ascii_only)))
                elif esc == "b":
                    tokens.append(("char", "\b"))
                elif esc in _SIMPLE_ESCAPES:
                    tokens.append(("char", _SIMPLE_ESCAPES[esc]))
                elif esc == "x":
                    tokens.append(("char", self._read_hex_char(2)))
                elif esc == "u":
                    tokens.append(("char", self._read_hex_char(4)))
                elif esc == "U":
                    tokens.append(("char", self._read_hex_char(8)))
                elif esc.isdigit():
                    raise PrivacyPipelineError() from None
                else:
                    tokens.append(("esc", esc))
            elif ch == "-":
                self._pos += 1
                tokens.append(("dash", "-"))
            else:
                self._pos += 1
                tokens.append(("char", ch))
        else:
            raise PrivacyPipelineError() from None

        if not tokens:
            raise PrivacyPipelineError() from None

        idx = 0
        while idx < len(tokens):
            kind, value = tokens[idx]
            if (
                kind in ("char", "esc")
                and idx + 2 < len(tokens)
                and tokens[idx + 1] == ("dash", "-")
                and tokens[idx + 2][0] in ("char", "esc")
            ):
                start_ch = value
                end_ch = tokens[idx + 2][1]
                assert isinstance(start_ch, str) and isinstance(end_ch, str)
                if ord(start_ch) > ord(end_ch):
                    raise PrivacyPipelineError() from None
                preds.append(
                    _range_pred(
                        start_ch, end_ch, ignorecase=flags.ignorecase, ascii_only=flags.ascii_only
                    )
                )
                idx += 3
            elif kind in ("char", "esc", "dash"):
                assert isinstance(value, str)
                preds.append(
                    _literal_pred(value, ignorecase=flags.ignorecase, ascii_only=flags.ascii_only)
                )
                idx += 1
            else:
                assert callable(value)
                preds.append(value)
                idx += 1

        return _CharNode(
            pred=_class_pred(tuple(preds), negated=negated), is_any=negated, work=len(preds)
        )


# --- NFA states & compiler ---
@dataclass(frozen=True, slots=True)
class _SplitState:
    out1: int
    out2: int


@dataclass(frozen=True, slots=True)
class _CharState:
    pred: CharPred
    out: int
    is_any: bool = False
    work: int = 1


@dataclass(frozen=True, slots=True)
class _CheckState:
    check: Callable[[str, int], bool]
    out: int
    work: int = 1


@dataclass(frozen=True, slots=True)
class _MatchState:
    pass


_State = _SplitState | _CharState | _CheckState | _MatchState


def _anchor_checker(node: _AnchorNode) -> Callable[[str, int], bool]:
    kind = node.kind
    if kind == "^":
        if not node.multiline:
            return lambda _t, p: p == 0
        return lambda t, p: p == 0 or t[p - 1] == "\n"
    if kind == "$":
        if not node.multiline:
            return lambda t, p: p == len(t) or (p + 1 == len(t) and t[p] == "\n")
        return lambda t, p: p == len(t) or t[p] == "\n"
    if kind == "A":
        return lambda _t, p: p == 0
    if kind == "Z":
        return lambda t, p: p == len(t)
    ascii_only = node.ascii_only
    if kind == "b":
        return lambda t, p: (
            len(t) > 0
            and (
                (p > 0 and _is_word_char(t[p - 1], ascii_only=ascii_only))
                != (p < len(t) and _is_word_char(t[p], ascii_only=ascii_only))
            )
        )
    return lambda t, p: (
        (p > 0 and _is_word_char(t[p - 1], ascii_only=ascii_only))
        == (p < len(t) and _is_word_char(t[p], ascii_only=ascii_only))
    )


def _look_checker(node: _LookNode) -> Callable[[str, int], bool]:
    items = node.items
    width = len(items)
    positive = node.positive
    if node.lookbehind:

        def _behind(text: str, pos: int) -> bool:
            if pos < width:
                matched = False
            else:
                start = pos - width
                matched = all(item.pred(text[start + idx]) for idx, item in enumerate(items))
            return matched if positive else not matched

        return _behind

    def _ahead(text: str, pos: int) -> bool:
        if pos + width > len(text):
            matched = False
        else:
            matched = all(item.pred(text[pos + idx]) for idx, item in enumerate(items))
        return matched if positive else not matched

    return _ahead


class _Compiler:
    """Thompson NFA builder enforcing a hard maximum state budget."""

    def __init__(self, max_states: int) -> None:
        self._max_states = max_states
        self._states: list[_State] = []

    def _alloc(self, state: _State) -> int:
        if len(self._states) >= self._max_states:
            raise PrivacyPipelineError() from None
        idx = len(self._states)
        self._states.append(state)
        return idx

    def compile(self, root: _Node) -> tuple[int, tuple[_State, ...]]:
        match_id = self._alloc(_MatchState())
        start_id = self._emit(root, match_id)
        return start_id, tuple(self._states)

    def _emit(self, node: _Node, target: int) -> int:
        if isinstance(node, _CharNode):
            return self._alloc(
                _CharState(pred=node.pred, out=target, is_any=node.is_any, work=node.work)
            )
        if isinstance(node, _AnchorNode):
            return self._alloc(_CheckState(check=_anchor_checker(node), out=target))
        if isinstance(node, _LookNode):
            return self._alloc(
                _CheckState(
                    check=_look_checker(node),
                    out=target,
                    work=sum(item.work for item in node.items),
                )
            )
        if isinstance(node, _SeqNode):
            current = target
            for part in reversed(node.parts):
                current = self._emit(part, current)
            return current
        if isinstance(node, _AltNode):
            # Build binary split chain preserving left-to-right branch priority.
            branch_starts = [self._emit(branch, target) for branch in node.branches]
            current = branch_starts[-1]
            for branch_start in reversed(branch_starts[:-1]):
                current = self._alloc(_SplitState(out1=branch_start, out2=current))
            return current
        if isinstance(node, _RepeatNode):
            return self._emit_repeat(node, target)
        raise PrivacyPipelineError() from None

    def _emit_repeat(self, node: _RepeatNode, target: int) -> int:
        # Build optional tail for [minimum, maximum] first, then prepend required `minimum` copies.
        tail = target
        if node.maximum is None:
            loop_placeholder = self._alloc(_SplitState(out1=-1, out2=-1))
            body_entry = self._emit(node.body, loop_placeholder)
            self._states[loop_placeholder] = (
                _SplitState(out1=body_entry, out2=target)
                if node.greedy
                else _SplitState(out1=target, out2=body_entry)
            )
            tail = loop_placeholder
        else:
            optional_count = node.maximum - node.minimum
            for _ in range(optional_count):
                body_entry = self._emit(node.body, tail)
                tail = (
                    self._alloc(_SplitState(out1=body_entry, out2=tail))
                    if node.greedy
                    else self._alloc(_SplitState(out1=tail, out2=body_entry))
                )

        current = tail
        for _ in range(node.minimum):
            current = self._emit(node.body, current)
        return current


class BoundedRegex:
    """Linear-time, bounded-step compiled regular expression for custom identifier detection."""

    def __init__(
        self,
        pattern: str,
        *,
        max_pattern_chars: int = _DEFAULT_MAX_PATTERN_CHARS,
        max_states: int = _DEFAULT_MAX_CUSTOM_STATES,
    ) -> None:
        if type(pattern) is not str or not pattern.strip() or len(pattern) > max_pattern_chars:
            raise PrivacyPipelineError() from None
        valid_pattern = False
        try:
            pattern.encode("utf-8")
            re.compile(pattern)
            valid_pattern = True
        except (UnicodeEncodeError, re.error, OverflowError, RecursionError):
            valid_pattern = False
        if not valid_pattern:
            raise PrivacyPipelineError() from None

        ast, _ = _Parser(pattern).parse()
        if _can_match_empty_ast(ast):
            raise PrivacyPipelineError() from None
        start_id, states = _Compiler(max_states).compile(ast)
        self._start = start_id
        self._states = states
        self._starter_preds = self._compute_starters()

    @property
    def state_count(self) -> int:
        return len(self._states)

    def _compute_starters(self) -> tuple[_CharState, ...] | None:
        """Collect sound initial character predicates for fast skipping when no NFA thread is active."""
        preds: list[_CharState] = []
        seen: set[int] = set()
        stack = [self._start]
        while stack:
            state_id = stack.pop()
            if state_id in seen:
                continue
            seen.add(state_id)
            state = self._states[state_id]
            if isinstance(state, _CharState):
                if state.is_any:
                    return None
                preds.append(state)
            elif isinstance(state, _SplitState):
                stack.append(state.out2)
                stack.append(state.out1)
            elif isinstance(state, _CheckState):
                stack.append(state.out)
        return tuple(preds)

    def _add_closure(
        self,
        threads: list[tuple[int, int]],
        seen: dict[int, int],
        step_stamp: int,
        state_id: int,
        match_start: int,
        text: str,
        pos: int,
        budget: StepBudget,
    ) -> None:
        stack = [state_id]
        while stack:
            sid = stack.pop()
            budget.consume()
            if seen.get(sid) == step_stamp:
                continue
            seen[sid] = step_stamp
            state = self._states[sid]
            if isinstance(state, _SplitState):
                # Push out2 before out1 so higher-priority out1 is popped first.
                stack.append(state.out2)
                stack.append(state.out1)
            elif isinstance(state, _CheckState):
                budget.consume(state.work)
                if state.check(text, pos):
                    stack.append(state.out)
            else:
                threads.append((sid, match_start))

    def _can_start_at(self, text: str, pos: int, budget: StepBudget) -> bool:
        preds = self._starter_preds
        if preds is None:
            return True
        if pos >= len(text):
            return False
        ch = text[pos]
        for state in preds:
            budget.consume(state.work)
            if state.pred(ch):
                return True
        return False

    def find_spans(
        self,
        text: str,
        *,
        step_budget: StepBudget,
        match_budget_consume: Callable[[], None],
    ) -> list[tuple[int, int]]:
        """Return non-overlapping ``(start, end)`` spans via a single-pass bounded Pike NFA."""
        n = len(text)
        results: list[tuple[int, int]] = []
        seen: dict[int, int] = {}
        stamp = 0
        search_from = 0

        while search_from < n:
            if not self._can_start_at(text, search_from, step_budget):
                search_from += 1
                continue

            active: list[tuple[int, int]] = []
            best_start: int | None = None
            best_end: int | None = None
            pos = search_from

            while pos <= n:
                if (
                    not active
                    and pos > search_from
                    and best_start is None
                    and (pos >= n or not self._can_start_at(text, pos, step_budget))
                ):
                    break

                stamp += 1
                for existing_sid, _ in active:
                    step_budget.consume()
                    seen[existing_sid] = stamp
                if (
                    pos < n
                    and (best_start is None or pos == best_start)
                    and self._can_start_at(text, pos, step_budget)
                ):
                    self._add_closure(active, seen, stamp, self._start, pos, text, pos, step_budget)
                if not active:
                    break

                # Inspect matches in priority order; keep only higher-priority continuations once matched.
                next_active: list[tuple[int, int]] = []
                for sid, mstart in active:
                    if best_start is not None and mstart > best_start:
                        break
                    state = self._states[sid]
                    if isinstance(state, _MatchState):
                        if (
                            best_start is None
                            or mstart < best_start
                            or (mstart == best_start and pos > (best_end or 0))
                        ):
                            best_start = mstart
                            best_end = pos
                        break
                    if pos < n and isinstance(state, _CharState):
                        step_budget.consume(state.work)
                        if not state.pred(text[pos]):
                            continue
                        self._add_closure(
                            next_active,
                            seen,
                            stamp + 1,
                            state.out,
                            mstart,
                            text,
                            pos + 1,
                            step_budget,
                        )

                # Even an unsuccessful continuation has written the next stamp.
                stamp += 1
                if not next_active:
                    break
                active = next_active
                pos += 1

            if best_start is not None and best_end is not None and best_end > best_start:
                match_budget_consume()
                results.append((best_start, best_end))
                search_from = best_end
            elif pos > search_from:
                search_from = pos + 1
            else:
                search_from += 1

        return results
