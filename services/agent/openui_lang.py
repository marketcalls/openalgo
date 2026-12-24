"""A small reader for OpenUI Lang 1.x, enough for the server to check a view before it is drawn.

OpenUI ships no Python parser. ``render_ui`` needs one so a refusal reaches the
model as a tool error it can fix in one retry, instead of a blank card in the
browser. This covers the language's statements, calls, literals, operators,
member access and the program model (entry, references, orphans) as
``spec/language.md`` of OpenUI 1.0 defines them, and is tested for parity on
that spec's own conformance fixtures (``test/fixtures/openui_spec``).

It does not evaluate a program against data; the browser runs lang-core for
that. Checking each call's arguments against the library's parameters is
``render_ui``'s job (:mod:`services.agent.tools.openui`), on the tree read
here.

A program nested or chained deeper than :data:`MAX_DEPTH` is not read: its
``errors`` carry ``too-deep``, so a crafted program costs a refusal and never
a ``RecursionError`` or a walk that grows with every shared reference.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

__all__ = [
    "ACTIONS",
    "BUILTIN_FUNCTIONS",
    "LITERAL_CHAIN",
    "MAX_DEPTH",
    "RESERVED_CALLS",
    "Arr",
    "Binary",
    "Call",
    "Index",
    "Lit",
    "Member",
    "Node",
    "NotConstant",
    "Obj",
    "Program",
    "Ref",
    "State",
    "Statement",
    "Ternary",
    "Unary",
    "constant",
    "free_names",
    "loop_variable",
    "parse",
    "rebuilt",
    "truthy",
    "walk",
]

RESERVED_CALLS = frozenset({"Query", "Mutation", "Action"})
BUILTIN_FUNCTIONS = frozenset(
    {
        "Count",
        "First",
        "Last",
        "Sum",
        "Avg",
        "Min",
        "Max",
        "Filter",
        "Sort",
        "Round",
        "Abs",
        "Floor",
        "Ceil",
        "Each",
    }
)
ACTIONS = frozenset({"Set", "Reset", "Run", "ToAssistant", "OpenUrl"})

#: How deep one expression may nest, and how long a chain of statements each
#: reading the next may be. A view several cards deep uses a few dozen at most.
MAX_DEPTH = 64
#: Statements the reference walk may visit in one program. Each name is visited
#: once per path that reaches it, so shared references multiply the count.
MAX_FOLLOWS = 10_000

_MARKER = "]]>openui:"
_FENCE = "```"
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_NUMBER = re.compile(r"[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]*)?")
_TWO_CHAR_OPS = ("==", "!=", ">=", "<=", "&&", "||")
_ONE_CHAR = set("=><+-*/%!?:.,()[]{}&|")
_STATEMENT_START = re.compile(r"^\s*\$?[A-Za-z_][A-Za-z0-9_]*\s*=(?!=)")


# ---------------------------------------------------------------------------
# The tree
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Lit:
    value: Any


@dataclass(frozen=True)
class Arr:
    items: tuple[Node, ...]


@dataclass(frozen=True)
class Obj:
    entries: tuple[tuple[str, Node], ...]


@dataclass(frozen=True)
class Ref:
    name: str


@dataclass(frozen=True)
class State:
    name: str


@dataclass(frozen=True)
class Call:
    """A component call (``at`` false) or an ``@`` function or action call."""

    name: str
    args: tuple[Node, ...]
    at: bool = False


@dataclass(frozen=True)
class Member:
    target: Node
    field: str


@dataclass(frozen=True)
class Index:
    target: Node
    index: Node


@dataclass(frozen=True)
class Unary:
    op: str
    operand: Node


@dataclass(frozen=True)
class Binary:
    op: str
    left: Node
    right: Node


@dataclass(frozen=True)
class Ternary:
    condition: Node
    then: Node
    otherwise: Node


@dataclass(frozen=True)
class Assign:
    name: str
    value: Node


Node = Lit | Arr | Obj | Ref | State | Call | Member | Index | Unary | Binary | Ternary | Assign


def children(node: Node) -> Iterator[Node]:
    """The nodes directly under ``node``."""
    if isinstance(node, Arr):
        yield from node.items
    elif isinstance(node, Obj):
        yield from (value for _key, value in node.entries)
    elif isinstance(node, Call):
        yield from node.args
    elif isinstance(node, Member):
        yield node.target
    elif isinstance(node, Index):
        yield node.target
        yield node.index
    elif isinstance(node, Unary):
        yield node.operand
    elif isinstance(node, Binary):
        yield node.left
        yield node.right
    elif isinstance(node, Ternary):
        yield node.condition
        yield node.then
        yield node.otherwise
    elif isinstance(node, Assign):
        yield node.value


def rebuilt(node: Node, change: Callable[[Node], Node]) -> Node:
    """``node`` with ``change`` applied to each node directly under it, or itself when none changed."""
    before = list(children(node))
    after = [change(child) for child in before]
    if all(new is old for new, old in zip(after, before, strict=True)):
        return node
    if isinstance(node, Arr):
        return Arr(tuple(after))
    if isinstance(node, Obj):
        names = (name for name, _value in node.entries)
        return Obj(tuple(zip(names, after, strict=True)))
    if isinstance(node, Call):
        return replace(node, args=tuple(after))
    if isinstance(node, Member):
        return Member(after[0], node.field)
    if isinstance(node, Unary):
        return Unary(node.op, after[0])
    if isinstance(node, Binary):
        return Binary(node.op, *after)
    if isinstance(node, Assign):
        return Assign(node.name, after[0])
    return type(node)(*after)


def walk(node: Node) -> Iterator[Node]:
    """``node`` and every node under it, depth first."""
    stack = [node]
    while stack:
        current = stack.pop()
        yield current
        stack.extend(reversed(list(children(current))))


def depth(node: Node) -> int:
    """How many levels ``node`` spans, itself included."""
    deepest = 0
    stack = [(node, 1)]
    while stack:
        current, level = stack.pop()
        deepest = max(deepest, level)
        stack.extend((child, level + 1) for child in children(current))
    return deepest


def is_component(node: Node) -> bool:
    return isinstance(node, Call) and not node.at and node.name not in RESERVED_CALLS


# ---------------------------------------------------------------------------
# Source text: markers, fences, comments
# ---------------------------------------------------------------------------


def _content(text: str) -> str:
    """The content part of a stored message, or the text when it has no marker lines."""
    if _MARKER not in text:
        return text
    lines = text.split("\n")
    kept: list[str] = []
    inside = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith(_MARKER):
            inside = stripped[len(_MARKER) :] == "content"
            continue
        if inside:
            kept.append(line)
    return "\n".join(kept)


def _quote_state(line: str, in_string: bool) -> bool:
    """Whether a double-quoted string is open at the end of ``line``."""
    escaped = False
    for char in line:
        if escaped:
            escaped = False
        elif char == "\\" and in_string:
            escaped = True
        elif char == '"':
            in_string = not in_string
    return in_string


def _is_fence(line: str) -> bool:
    stripped = line.lstrip()
    if not stripped.startswith(_FENCE):
        return False
    return _FENCE not in stripped[3:]


def _first_code_line_starts_statement(block: list[str]) -> bool:
    for line in block:
        stripped = line.strip()
        if not stripped or stripped.startswith("//") or stripped.startswith("#"):
            continue
        return bool(_STATEMENT_START.match(line))
    return False


def _extract_fences(text: str) -> str:
    lines = text.split("\n")
    blocks: list[list[str]] = []
    outside: list[str] = []
    current: list[str] | None = None
    skipping = False
    in_string = False
    for line in lines:
        if current is None and not skipping:
            if _is_fence(line):
                rest = line.lstrip()[3:]
                tag, _sep, code = rest.partition(" ")
                if tag.strip() == "openui-js":
                    skipping = True
                    continue
                current = [code] if code.strip() else []
                in_string = _quote_state(code, False)
                continue
            outside.append(line)
            continue
        if not in_string and _is_fence(line):
            if skipping:
                skipping = False
            else:
                blocks.append(current or [])
                current = None
            continue
        if skipping:
            continue
        assert current is not None
        current.append(line)
        in_string = _quote_state(line, in_string)
    if current is not None:
        blocks.append(current)
    if not blocks:
        return text
    if _first_code_line_starts_statement(blocks[0]):
        return "\n".join(line for block in blocks for line in block)
    if any(_STATEMENT_START.match(line) for line in outside):
        return "\n".join(outside)
    return "\n".join(line for block in blocks for line in block)


def _strip_comments(text: str) -> str:
    out: list[str] = []
    quote: str | None = None
    i = 0
    while i < len(text):
        char = text[i]
        if quote:
            out.append(char)
            if char == "\\" and i + 1 < len(text):
                out.append(text[i + 1])
                i += 2
                continue
            if char == quote:
                quote = None
            i += 1
            continue
        if char in "\"'":
            quote = char
            out.append(char)
            i += 1
            continue
        if char == "#" or (char == "/" and text[i + 1 : i + 2] == "/"):
            while i < len(text) and text[i] != "\n":
                i += 1
            continue
        out.append(char)
        i += 1
    return "".join(out)


def prepare(text: str) -> str:
    """The program text: markers, fences and comments removed, then trimmed."""
    return _strip_comments(_extract_fences(_content(text.replace("\r\n", "\n")))).strip()


# ---------------------------------------------------------------------------
# Lexing
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Token:
    kind: str
    value: Any
    text: str = ""


_ESCAPES_DOUBLE = {
    '"': '"',
    "\\": "\\",
    "/": "/",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
}
_ESCAPES_SINGLE = {"'": "'", "\\": "\\", "n": "\n", "t": "\t"}


def _read_string(text: str, start: int) -> tuple[str, int]:
    quote = text[start]
    table = _ESCAPES_DOUBLE if quote == '"' else _ESCAPES_SINGLE
    out: list[str] = []
    i = start + 1
    while i < len(text):
        char = text[i]
        if char == quote:
            return "".join(out), i + 1
        if char == "\\" and i + 1 < len(text):
            nxt = text[i + 1]
            if quote == '"' and nxt == "u" and re.fullmatch(r"[0-9a-fA-F]{4}", text[i + 2 : i + 6]):
                out.append(chr(int(text[i + 2 : i + 6], 16)))
                i += 6
                continue
            out.append(table.get(nxt, nxt))
            i += 2
            continue
        out.append(char)
        i += 1
    return "".join(out), i


def _is_value(token: Token | None) -> bool:
    if token is None:
        return False
    if token.kind in ("str", "num", "name", "state"):
        return True
    return token.kind == "op" and token.value in (")", "]")


_KEYWORDS: dict[str, Token] = {
    "true": Token("bool", True),
    "false": Token("bool", False),
    "null": Token("null", None),
}


def _starts_number(text: str, i: int, previous: Token | None) -> bool:
    char = text[i]
    if char.isdigit():
        return True
    return char == "-" and text[i + 1 : i + 2].isdigit() and not _is_value(previous)


def _lex_number(text: str, i: int) -> tuple[Token, int]:
    sign, start = (-1, i + 1) if text[i] == "-" else (1, i)
    match = _NUMBER.match(text, start)
    raw = match.group(0) if match else "0"
    end = match.end() if match else start
    return Token("num", sign * _number(raw), text[i:end]), end


def _lex_word(text: str, i: int) -> tuple[Token, int] | None:
    char = text[i]
    if char in "$@":
        match = _IDENT.match(text, i + 1)
        if match is None:
            return None
        return Token("state" if char == "$" else "fn", match.group(0)), match.end()
    match = _IDENT.match(text, i)
    if match is None:
        return None
    word = match.group(0)
    return _KEYWORDS.get(word, Token("name", word)), match.end()


def _lex_op(text: str, i: int) -> tuple[Token, int] | None:
    pair = text[i : i + 2]
    if pair in _TWO_CHAR_OPS:
        return Token("op", pair), i + 2
    char = text[i]
    if char in _ONE_CHAR:
        return Token("op", {"&": "&&", "|": "||"}.get(char, char)), i + 1
    return None


def tokens(text: str) -> list[Token]:
    """Lex prepared program text. Never fails: an unknown character is skipped."""
    out: list[Token] = []
    i = 0
    while i < len(text):
        char = text[i]
        if char in " \t\r":
            i += 1
            continue
        if char == "\n":
            out.append(Token("newline", "\n"))
            i += 1
            continue
        if char in "\"'":
            value, i = _read_string(text, i)
            out.append(Token("str", value))
            continue
        if _starts_number(text, i, out[-1] if out else None):
            token, i = _lex_number(text, i)
            out.append(token)
            continue
        lexed = _lex_word(text, i) or _lex_op(text, i)
        if lexed is None:
            i += 1
            continue
        token, i = lexed
        out.append(token)
    return out


def _number(raw: str) -> float | int:
    try:
        if re.fullmatch(r"[0-9]+", raw):
            return int(raw)
        return float(raw)
    except ValueError:
        digits = re.match(r"[0-9]+(?:\.[0-9]+)?", raw)
        return float(digits.group(0)) if digits else 0


# ---------------------------------------------------------------------------
# Statements and expressions
# ---------------------------------------------------------------------------


def _split_statements(toks: list[Token]) -> list[list[Token]]:
    """Group tokens into statements, ending one at a newline outside brackets and ternaries."""
    groups: list[list[Token]] = []
    current: list[Token] = []
    depth = 0
    open_ternaries = 0
    for index, token in enumerate(toks):
        if token.kind == "newline":
            if depth > 0:
                continue
            last = current[-1] if current else None
            branch_empty = last is not None and last.kind == "op" and last.value in ("?", ":")
            following = next((t for t in toks[index + 1 :] if t.kind != "newline"), None)
            next_is_question = (
                following is not None and following.kind == "op" and following.value == "?"
            )
            if open_ternaries > 0 or branch_empty or next_is_question:
                continue
            if current:
                groups.append(current)
            current = []
            continue
        if token.kind == "op":
            if token.value in "([{":
                depth += 1
            elif token.value in ")]}":
                depth = max(depth - 1, 0)
            elif token.value == "?" and depth == 0:
                open_ternaries += 1
            elif token.value == ":" and depth == 0 and open_ternaries > 0:
                open_ternaries -= 1
        current.append(token)
    if current:
        groups.append(current)
    return groups


class _ParseError(Exception):
    pass


class _TooDeep(Exception):
    """An expression nests deeper than :data:`MAX_DEPTH`."""


class _Parser:
    def __init__(self, toks: list[Token]) -> None:
        self.toks = toks
        self.pos = 0
        self.level = 0

    def nested(self, parse: Callable[..., Node], *args: Any) -> Node:
        """``parse(*args)`` one level deeper, refusing past :data:`MAX_DEPTH`."""
        outer = self.level
        if outer >= MAX_DEPTH:
            raise _TooDeep
        self.level = outer + 1
        try:
            return parse(*args)
        finally:
            self.level = outer

    def peek(self, offset: int = 0) -> Token | None:
        index = self.pos + offset
        return self.toks[index] if index < len(self.toks) else None

    def take(self) -> Token:
        token = self.peek()
        if token is None:
            raise _ParseError("unexpected end")
        self.pos += 1
        return token

    def at_op(self, *values: str) -> bool:
        token = self.peek()
        return token is not None and token.kind == "op" and token.value in values

    def close(self, value: str) -> None:
        if self.at_op(value):
            self.pos += 1
        elif self.peek() is not None:
            raise _ParseError(f"expected {value}")

    def expression(self) -> Node:
        return self.nested(self._expression)

    def _expression(self) -> Node:
        token, after = self.peek(), self.peek(1)
        if (
            token is not None
            and token.kind == "state"
            and after is not None
            and after.kind == "op"
            and after.value == "="
        ):
            self.pos += 2
            return Assign(token.value, self.expression())
        return self.ternary()

    def ternary(self) -> Node:
        condition = self.binary(0)
        if self.at_op("?"):
            self.pos += 1
            then = self.nested(self.ternary)
            self.close(":")
            otherwise = self.nested(self.ternary) if self.peek() is not None else Lit(None)
            return Ternary(condition, then, otherwise)
        return condition

    _LEVELS: tuple[tuple[str, ...], ...] = (
        ("||",),
        ("&&",),
        ("==", "!="),
        (">", "<", ">=", "<="),
        ("+", "-"),
        ("*", "/", "%"),
    )

    def _binary_level(self) -> int | None:
        token = self.peek()
        if token is None or token.kind != "op":
            return None
        return next((level for level, ops in enumerate(self._LEVELS) if token.value in ops), None)

    def binary(self, lowest: int) -> Node:
        """Operators at ``lowest`` precedence or tighter, left to right."""
        left = self.unary()
        while (level := self._binary_level()) is not None and level >= lowest:
            op = self.take().value
            right = self.nested(self.binary, level + 1)
            left = Binary(op, left, right)
        return left

    def unary(self) -> Node:
        if self.at_op("!", "-"):
            op = self.take().value
            return Unary(op, self.nested(self.unary))
        return self.postfix()

    def postfix(self) -> Node:
        node = self.primary()
        while True:
            if self.at_op("."):
                self.pos += 1
                key = self.key()
                if key is None:
                    break
                node = Member(node, key)
            elif self.at_op("["):
                self.pos += 1
                index = self.expression()
                self.close("]")
                node = Index(node, index)
            else:
                break
        return node

    def key(self) -> str | None:
        token = self.peek()
        if token is None:
            return None
        self.pos += 1
        if token.kind in ("name", "state", "str"):
            return str(token.value)
        if token.kind == "num":
            return token.text or str(token.value)
        if token.kind in ("bool", "null"):
            return {True: "true", False: "false", None: "null"}[token.value]
        return "?"

    def arguments(self, closer: str) -> tuple[Node, ...]:
        items: list[Node] = []
        while self.peek() is not None and not self.at_op(closer):
            if self.at_op(","):
                self.pos += 1
                continue
            items.append(self.expression())
        self.close(closer)
        return tuple(items)

    def primary(self) -> Node:
        token = self.take()
        kind = token.kind
        if kind in ("str", "num", "bool", "null"):
            return Lit(token.value)
        if kind == "op" and token.value == "(":
            inner = self.expression()
            self.close(")")
            return inner
        if kind == "op" and token.value == "[":
            return Arr(self.arguments("]"))
        if kind == "op" and token.value == "{":
            return self.object()
        if kind == "state":
            return State(token.value)
        if kind == "fn":
            if self.at_op("("):
                self.pos += 1
                return Call(token.value, self.arguments(")"), at=True)
            return Call(token.value, (), at=True)
        if kind == "name":
            if token.value[0].isupper() and self.at_op("("):
                self.pos += 1
                return Call(token.value, self.arguments(")"))
            return Ref(token.value)
        raise _ParseError(f"unexpected {token.value!r}")

    def object(self) -> Obj:
        entries: list[tuple[str, Node]] = []
        while self.peek() is not None and not self.at_op("}"):
            if self.at_op(","):
                self.pos += 1
                continue
            key = self.key()
            if key is None:
                break
            self.close(":")
            if self.peek() is None or self.at_op("}"):
                entries.append((key, Lit(None)))
                break
            entries.append((key, self.expression()))
        self.close("}")
        return Obj(tuple(entries))


# ---------------------------------------------------------------------------
# The program
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Statement:
    """One binding. ``kind`` is ``query``, ``mutation``, ``state`` or ``value``."""

    name: str
    value: Node
    kind: str


@dataclass
class Program:
    """A parsed program and what the language's program model says about it.

    Attributes:
        statements: By name, the later definition winning.
        entry: The entry statement's name, or None.
        fallback_entry: True when the entry is the first call of the root
            component rather than a ``root`` statement.
        unresolved: References to missing statements, and references that
            close a cycle, met from the entry and from the state, query and
            mutation statements.
        orphans: Value statements the entry cannot reach.
        errors: ``(code, statement)`` pairs for the checks this module makes:
            ``no-root``, ``parse-failed``, ``unknown-component``,
            ``inline-reserved``, ``unknown-function`` and ``too-deep``. A
            program that is ``too-deep`` is read no further.
    """

    statements: dict[str, Statement] = field(default_factory=dict)
    entry: str | None = None
    fallback_entry: bool = False
    unresolved: list[str] = field(default_factory=list)
    orphans: list[str] = field(default_factory=list)
    errors: list[tuple[str, str | None]] = field(default_factory=list)

    def calls(self) -> Iterator[tuple[str, Call]]:
        """Every call in the program, with the statement it is in."""
        for name, statement in self.statements.items():
            for node in walk(statement.value):
                if isinstance(node, Call):
                    yield name, node

    def queries(self) -> list[Statement]:
        return [s for s in self.statements.values() if s.kind == "query"]

    def strings(self, skip: frozenset[int] = frozenset()) -> Iterator[str]:
        """Every string literal and object key the program holds.

        Args:
            skip: ``id()`` of literal nodes to leave out; equal literals are
                equal nodes, so identity is what tells two of them apart.
        """
        for statement in self.statements.values():
            for node in walk(statement.value):
                if isinstance(node, Lit) and isinstance(node.value, str):
                    if id(node) not in skip:
                        yield node.value
                elif isinstance(node, Obj):
                    yield from (key for key, _value in node.entries)
                elif isinstance(node, Member):
                    yield node.field

    def reachable_components(self) -> set[str]:
        """The component names the entry reaches, through references."""
        found: set[str] = set()
        if self.entry is None:
            return found
        seen: set[str] = set()
        pending = [self.statements[self.entry].value]
        while pending:
            for node in walk(pending.pop()):
                if isinstance(node, Call) and is_component(node):
                    found.add(node.name)
                elif (
                    isinstance(node, Ref) and node.name in self.statements and node.name not in seen
                ):
                    seen.add(node.name)
                    pending.append(self.statements[node.name].value)
        return found


def _kind(name: str, value: Node) -> str:
    if isinstance(value, Call) and not value.at and value.name == "Query":
        return "query"
    if isinstance(value, Call) and not value.at and value.name == "Mutation":
        return "mutation"
    if name.startswith("$"):
        return "state"
    return "value"


def _parse_statement(group: list[Token]) -> Statement | None:
    """One statement, or None when the group is not one.

    Raises:
        _TooDeep: Its expression nests deeper than :data:`MAX_DEPTH`.
    """
    if len(group) < 3:
        return None
    head, equals = group[0], group[1]
    if head.kind not in ("name", "state") or equals.kind != "op" or equals.value != "=":
        return None
    name = head.value if head.kind == "name" else f"${head.value}"
    try:
        value = _Parser(group[2:]).expression()
    except _ParseError:
        return None
    if depth(value) > MAX_DEPTH:
        raise _TooDeep
    return Statement(name, value, _kind(name, value))


def _pick_entry(program: Program, root_component: str | None) -> None:
    if "root" in program.statements:
        program.entry = "root"
        return
    if not root_component:
        return
    for name, statement in program.statements.items():
        value = statement.value
        if statement.kind == "value" and isinstance(value, Call) and not value.at:
            if value.name == root_component:
                program.entry = name
                program.fallback_entry = True
                return


def _resolves_to_component(program: Program, node: Node) -> bool:
    seen: set[str] = set()
    pending = [node]
    while pending:
        for inner in walk(pending.pop()):
            if is_component(inner):
                return True
            if (
                isinstance(inner, Ref)
                and inner.name in program.statements
                and inner.name not in seen
            ):
                seen.add(inner.name)
                pending.append(program.statements[inner.name].value)
    return False


def loop_variable(node: Call) -> str | None:
    """The name an ``@Each`` call gives each item of its list, or None for any other call."""
    if not (node.at and node.name == "Each" and len(node.args) >= 3):
        return None
    name = node.args[1]
    if isinstance(name, Ref):
        return name.name
    return name.value if isinstance(name, Lit) and isinstance(name.value, str) else None


def free_names(node: Node, bound: frozenset[str] = frozenset()) -> Iterator[str]:
    """Every name ``node`` reads that no ``@Each`` around it binds as its loop variable."""
    if isinstance(node, Ref):
        if node.name not in bound:
            yield node.name
        return
    if isinstance(node, Call) and (variable := loop_variable(node)) is not None:
        yield from free_names(node.args[0], bound)
        for arg in node.args[2:]:
            yield from free_names(arg, bound | {variable})
        return
    for child in children(node):
        yield from free_names(child, bound)


@dataclass
class _Walk:
    """What following references from the entry and the reserved statements found."""

    unresolved: list[str] = field(default_factory=list)
    reached: set[str] = field(default_factory=set)
    follows: int = 0


def _follow(program: Program, start: Node, path: tuple[str, ...], found: _Walk) -> None:
    """Follow every name ``start`` reads, through the statements it names.

    Raises:
        _TooDeep: A chain is longer than :data:`MAX_DEPTH`, or the walk passed
            :data:`MAX_FOLLOWS`.
    """
    if len(path) > MAX_DEPTH:
        raise _TooDeep
    for name in list(free_names(start)):
        if name not in program.statements or name in path:
            if name not in found.unresolved:
                found.unresolved.append(name)
            continue
        found.follows += 1
        if found.follows > MAX_FOLLOWS:
            raise _TooDeep
        found.reached.add(name)
        _follow(program, program.statements[name].value, (*path, name), found)


def _inline_reserved(program: Program) -> Iterator[str]:
    for name, statement in program.statements.items():
        for node in walk(statement.value):
            positions: Iterable[Node] = ()
            if isinstance(node, Call) and is_component(node):
                positions = node.args
            elif isinstance(node, Arr):
                positions = node.items
            for value in positions:
                if isinstance(value, Call) and not value.at and value.name in ("Query", "Mutation"):
                    yield name


def parse(
    text: str,
    *,
    components: Iterable[str] | None = None,
    root_component: str | None = None,
    functions: Iterable[str] = (),
    actions: Iterable[str] = (),
) -> Program:
    """Parse a whole program, as at the end of a stream.

    Args:
        text: The program, with or without fences and marker lines.
        components: The library's component names. None skips the
            ``unknown-component`` check.
        root_component: The library's root component, for the fallback entry.
        functions: The library's own ``@`` functions.
        actions: The library's own actions.

    Returns:
        The program.
    """
    program = Program()
    source = prepare(text)
    for group in _split_statements(tokens(source)):
        try:
            statement = _parse_statement(group)
        except _TooDeep:
            program.errors.append(("too-deep", None))
            return program
        if statement is None:
            continue
        program.statements.pop(statement.name, None)
        program.statements[statement.name] = statement

    if source and not program.statements:
        program.errors.append(("parse-failed", None))
        return program

    _pick_entry(program, root_component)
    try:
        _model(program)
    except _TooDeep:
        program.errors.append(("too-deep", program.entry))
        return program
    _check_calls(program, components, set(functions) | set(actions))
    return program


def _model(program: Program) -> None:
    """Fill in the entry's errors, the unresolved references and the orphans.

    Raises:
        _TooDeep: The references chain or branch past the walk's limits.
    """
    found = _Walk()
    if program.entry is not None:
        entry = program.statements[program.entry]
        _follow(program, entry.value, (program.entry,), found)
        if not _resolves_to_component(program, entry.value) or program.fallback_entry:
            program.errors.append(("no-root", program.entry))
    else:
        program.errors.append(("no-root", None))
    for name, statement in program.statements.items():
        if statement.kind != "value":
            _follow(program, statement.value, (name,), found)
    program.unresolved = found.unresolved
    if program.entry is not None:
        program.orphans = [
            name
            for name, statement in program.statements.items()
            if statement.kind == "value" and name != program.entry and name not in found.reached
        ]


def _check_calls(program: Program, components: Iterable[str] | None, own: set[str]) -> None:
    known = None if components is None else set(components)
    callable_names = BUILTIN_FUNCTIONS | ACTIONS | own | {"Action"}
    for name, call in program.calls():
        if call.at and call.name not in callable_names:
            program.errors.append(("unknown-function", name))
        elif not call.at and known is not None and call.name not in RESERVED_CALLS | known:
            program.errors.append(("unknown-component", name))
    program.errors.extend(("inline-reserved", name) for name in _inline_reserved(program))


# ---------------------------------------------------------------------------
# Constant values
# ---------------------------------------------------------------------------


class NotConstant(ValueError):
    """The expression reads state, a reference, a query or a call."""


#: How long a chain of names, each holding the next, :func:`constant` follows.
LITERAL_CHAIN = 8


def constant(
    node: Node, statements: Mapping[str, Statement] | None = None, *, fields: bool = False
) -> Any:
    """The value of an expression made of literals and operators only.

    Args:
        node: The expression.
        statements: A program's statements. With them, a name bound to a value
            statement reads as that statement's value, through at most
            :data:`LITERAL_CHAIN` names and :data:`MAX_FOLLOWS` reads.
        fields: Read a field or an entry of a written value too, as the
            language does: a field of a list is that field of every item.

    Raises:
        NotConstant: It reads anything else: state, a Query, a call, or a name
            that is missing, part of a cycle or past those limits; or it works
            out a number too large for a float.
    """
    return _Literals(statements or {}, fields).value(node, ())


@dataclass
class _Literals:
    statements: Mapping[str, Statement]
    fields: bool = False
    follows: int = 0

    def value(self, node: Node, path: tuple[str, ...]) -> Any:
        if isinstance(node, Lit):
            return node.value
        if isinstance(node, Ref):
            return self.named(node.name, path)
        if isinstance(node, Arr):
            return [self.value(item, path) for item in node.items]
        if isinstance(node, Obj):
            return {key: self.value(value, path) for key, value in node.entries}
        if isinstance(node, Unary):
            value = self.value(node.operand, path)
            return (not truthy(value)) if node.op == "!" else -_num(value)
        if isinstance(node, Binary):
            left, right = self.value(node.left, path), self.value(node.right, path)
            try:
                return _binary(node.op, left, right)
            except OverflowError as too_large:
                raise NotConstant("too large to work out") from too_large
        if isinstance(node, Ternary):
            chosen = node.then if truthy(self.value(node.condition, path)) else node.otherwise
            return self.value(chosen, path)
        if self.fields and isinstance(node, Member):
            return _field(self.value(node.target, path), node.field)
        if self.fields and isinstance(node, Index):
            return _entry(self.value(node.target, path), self.value(node.index, path))
        raise NotConstant(type(node).__name__)

    def named(self, name: str, path: tuple[str, ...]) -> Any:
        statement = self.statements.get(name)
        self.follows += 1
        if (
            statement is None
            or statement.kind != "value"
            or name in path
            or len(path) >= LITERAL_CHAIN
            or self.follows > MAX_FOLLOWS
        ):
            raise NotConstant(name)
        return self.value(statement.value, (*path, name))


def _field(holder: Any, name: str) -> Any:
    if isinstance(holder, dict) and name in holder:
        return holder[name]
    if isinstance(holder, list) and name == "length":
        return len(holder)
    if isinstance(holder, list) and all(isinstance(item, dict) for item in holder):
        return [item.get(name) for item in holder]
    raise NotConstant(name)


def _entry(holder: Any, key: Any) -> Any:
    if isinstance(holder, dict):
        return _field(holder, _text(key))
    at = _num(key)
    if isinstance(holder, list) and isinstance(at, int) and 0 <= at < len(holder):
        return holder[at]
    raise NotConstant("entry")


def truthy(value: Any) -> bool:
    """Whether a value counts as true where the language tests one."""
    return value not in (None, False, 0, "") and value == value


def _num(value: Any) -> float | int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return value
    if value is None:
        return 0
    try:
        number = float(str(value))
    except ValueError:
        return 0
    if not math.isfinite(number):
        return 0
    return int(number) if number.is_integer() else number


def _binary(op: str, left: Any, right: Any) -> Any:
    if op == "&&":
        return right if truthy(left) else left
    if op == "||":
        return left if truthy(left) else right
    if op == "==":
        return left == right
    if op == "!=":
        return left != right
    if op == "+" and (isinstance(left, str) or isinstance(right, str)):
        return f"{'' if left is None else _text(left)}{'' if right is None else _text(right)}"
    a, b = _num(left), _num(right)
    if op == "+":
        return a + b
    if op == "-":
        return a - b
    if op == "*":
        return a * b
    if op == "/":
        return a / b if b else 0
    if op == "%":
        return math.fmod(a, b) if b else 0
    return {">": a > b, "<": a < b, ">=": a >= b, "<=": a <= b}[op]


def _text(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, (list, dict)):
        return json.dumps(value, separators=(",", ":"))
    return str(value)


def empty_shape(value: Any) -> bool:
    """Whether a value holds no data: null, or lists and objects of nothing but those."""
    if value is None:
        return True
    if isinstance(value, list):
        return all(empty_shape(item) for item in value)
    if isinstance(value, Mapping):
        return all(empty_shape(item) for item in value.values())
    return False
