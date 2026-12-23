"""Which figures of a view its author wrote, rather than read with a Query.

A figure is written wherever a number in the program can reach the screen as
the value itself: a literal, a ``$variable``'s starting value, one branch of a
choice, a fallback beside a read, an operand of a sum, an argument a function
passes on. A number that only decides or counts does not: a condition, a
comparison, a row index, the decimals of a round. A factor on a read is not
refused here, and the browser labels it.
``frontend/src/lib/agent/writtenFigures.ts`` answers the same question in the
browser, and ``test/fixtures/agent_views/typed_figures.json`` holds both to the
same cases.

:meth:`Figures.refusal` is the rule ``render_ui`` applies to a dashboard:

* a price, a candle, volume, open interest, a Greek or P&L is never written
  (:mod:`services.agent.market_labels` reads the label);
* a ``$variable`` holds what the trader picks, never a figure.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from typing import Any

from services.agent import openui_lang
from services.agent.market_labels import (
    names_market_figure,
    names_market_figures,
    names_ordinary_figure,
)
from services.agent.openui_lang import Node, Program

__all__ = ["Figures", "Held", "TooLarge", "is_figure_text", "resolved"]

#: The parameters of a dashboard component that hold its figures.
_FIGURE_PARAMETERS = frozenset(
    {
        *("values", "value", "previous", "target", "pace", "baseline", "xs", "ys", "sizes"),
        *("before", "after", "estimates", "lows", "highs", "mins", "q1s", "medians", "q3s"),
        "maxes",
    }
)
#: Filters, whose ``value`` is what the trader picked.
_CONTROLS = frozenset(
    {
        *("ChipFilter", "CompareToggle", "DateRangeFilter", "MultiSelectFilter", "PeriodPicker"),
        "SelectFilter",
    }
)
#: Parameters that name every figure of their component and of the parts inside it.
_NAMES = ("label", "name", "title", "subtitle", "description")
#: Parameters that name one figure parameter of the same component.
_AXIS_NAMES = {
    "xLabel": "xs",
    "yLabel": "ys",
    "sizeLabel": "sizes",
    "beforeLabel": "before",
    "afterLabel": "after",
    "valueLabel": "values",
    "centerLabel": "values",
    "endLabel": "values",
    "baselineLabel": "baseline",
}
#: Parameters that name one entry of each figure list.
_ENTRY_NAMES = ("labels", "rows", "columns", "cohorts", "periods")

#: Functions that pass their first argument's figures on.
_PASSES_ON = frozenset(
    {
        *("Round", "Abs", "Floor", "Ceil", "Sum", "Avg", "Min", "Max", "First", "Last"),
        *("Filter", "Sort"),
    }
)
#: Those of them that answer one item of a list.
_PICKS_ITEM = frozenset({"First", "Last"})
_COMPARISONS = frozenset({"==", "!=", ">", "<", ">=", "<="})
_SCALES = frozenset({"*", "/", "%"})

_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_YEAR = r"(?:199\d|20[0-4]\d)"
_DATE = re.compile(
    rf"{_YEAR}-(?:0[1-9]|1[0-2])(?:-\d{{2}})?\b"
    rf"|\d{{1,2}}[\s-]?{_MONTH}(?:[\s,'-]*(?:{_YEAR}|[0-4]\d))?\b"
    r"|\d{1,2}:\d{2}",
    re.IGNORECASE,
)
_UNIT = (
    r"%|k|m|l|b|t|bn|mn|tn|cr|crores?|lakhs?|lacs?|thousand|million|billion|trillion|bps|x|pts?"
    r"|points?|lots?|shares?|contracts?|rs|inr|rupees"
)
_NUMBER_FIRST = re.compile(
    rf"[\s(+~<>\u2212-]*(?:(?:rs\.?|inr|usd|[\u20b9$])[\s+\u2212-]*)?\d[\d,.]*(?:(?:{_UNIT})\b|(?![^\W\d_]))",
    re.IGNORECASE,
)
_NAME_AFTER = re.compile(rf"\s*(?!(?:{_UNIT})\b)(?:[A-Z]{{3,}}|CE|PE)\b")
#: A figure's name that starts with its period: "52-week high", "50 day average".
_PERIOD_NAME = re.compile(
    r"\s*\d+[\s-]?(?:day|week|wk|month|year|yr|w)[\s-]+[^\W\d_]", re.IGNORECASE
)


def is_figure_text(text: str) -> bool:
    """Whether text drawn as a figure is a number: ``"24,500.50"``, ``"Rs 24k"``.

    A date, a time and a name that begins with digits (``"52-week high"``, ``"360 ONE"``,
    a strike's ``"24000 CE"``) are not.
    """
    if _DATE.match(text.strip()) or _PERIOD_NAME.match(text):
        return False
    number = _NUMBER_FIRST.match(text)
    return number is not None and _NAME_AFTER.match(text, number.end()) is None


@dataclass(frozen=True)
class Held:
    """A literal a value can show, and whether it came through a ``$variable``."""

    value: Any
    through_state: bool = False

    @property
    def is_figure(self) -> bool:
        if isinstance(self.value, str):
            return is_figure_text(self.value)
        return isinstance(self.value, (int, float)) and not isinstance(self.value, bool)


@dataclass(frozen=True)
class _At:
    """An index into a value: the entry it names, or None when only the drawn view knows it."""

    key: str | None = None


#: The fields and indexes still to follow into a value: ``.quote[0].ltp``.
_Path = tuple[str | _At, ...]


def _index_key(index: Node) -> str | None:
    value = index.value if isinstance(index, openui_lang.Lit) else None
    return str(value) if isinstance(value, (str, int)) and not isinstance(value, bool) else None


def _in_item(path: _Path) -> _Path:
    """``path`` as one item of a list is followed.

    A field of a list is that field of every item, so the first index picks an
    item, wherever it stands: ``rows.quote[0].ltp`` is ``quote.ltp`` of a row.
    """
    at = next((at for at, step in enumerate(path) if isinstance(step, _At)), None)
    return path if at is None else (*path[:at], *path[at + 1 :])


def _entries(node: openui_lang.Obj, path: _Path) -> Iterator[tuple[Node, _Path]]:
    for name, value in node.entries:
        if not path or path[0] in (name, _At(name), _At()):
            yield value, path[1:]


def _passed_on(node: openui_lang.Call, path: _Path) -> tuple[Node, _Path] | None:
    """The argument of a function that its answer shows, with the path to follow into it."""
    if node.name == "Each" and len(node.args) > 2:
        return node.args[2], _in_item(path)
    if node.name in _PASSES_ON and node.args:
        return node.args[0], (_At(), *path) if node.name in _PICKS_ITEM else path
    return None


def _parts(node: Node, path: _Path) -> Iterator[tuple[Node, _Path]]:
    """What can show as ``node``'s value at ``path``, each part with the path left in it."""
    if isinstance(node, openui_lang.Member):
        yield node.target, (node.field, *path)
    elif isinstance(node, openui_lang.Index):
        yield node.target, (_At(_index_key(node.index)), *path)
    elif isinstance(node, openui_lang.Obj):
        yield from _entries(node, path)
    elif isinstance(node, openui_lang.Arr):
        yield from ((item, _in_item(path)) for item in node.items)
    elif isinstance(node, openui_lang.Ternary):
        yield from ((node.then, path), (node.otherwise, path))
    elif isinstance(node, openui_lang.Call):
        passed = _passed_on(node, path)
        if passed is not None:
            yield passed
    elif not (isinstance(node, openui_lang.Unary) and node.op == "!"):
        yield from ((part, path) for part in openui_lang.children(node))


class TooLarge(Exception):
    """The program reuses its lists and names more than one check may follow."""


#: Nodes one program's check may visit. A view of the longest markup visits a
#: tenth of this; a list reused by hundreds of parts would multiply without end.
MAX_STEPS = 300_000
#: How long a chain of ``$variables``, each starting as the next, is read.
MAX_VARIABLE_CHAIN = 4
#: How many fields and indexes into one value are followed.
MAX_PATH = 32


@dataclass
class _Budget:
    left: int = MAX_STEPS

    def spend(self, steps: int = 1) -> None:
        self.left -= steps
        if self.left < 0:
            raise TooLarge


@dataclass
class _Reader:
    """Reads what one expression can show, each name once for each way it is reached.

    ``variables`` counts the ``$variables`` followed to reach a node, and
    ``path`` is the fields and indexes still to follow into it.
    """

    program: Program
    budget: _Budget
    seen: set[tuple[str, _Path, bool]] = field(default_factory=set)

    def named(self, node: Node, path: _Path, variables: int) -> tuple[Node, int] | None:
        """What a name or a ``$variable`` stands for, and how many ``$variables`` led there."""
        is_state = isinstance(node, openui_lang.State)
        name = f"${node.name}" if is_state else node.name  # type: ignore[union-attr]
        statement = self.program.statements.get(name)
        variables += is_state
        reached = (name, path, variables > 0)
        if statement is None or statement.kind not in ("value", "state") or reached in self.seen:
            return None
        if variables > MAX_VARIABLE_CHAIN:
            raise TooLarge
        self.seen.add(reached)
        return statement.value, variables

    def values(self, node: Node, variables: int = 0, path: _Path = ()) -> Iterator[Held]:
        self.budget.spend()
        if len(path) > MAX_PATH:
            raise TooLarge
        if isinstance(node, openui_lang.Lit):
            if not any(isinstance(step, str) for step in path):
                yield Held(node.value, variables > 0)
        elif isinstance(node, openui_lang.Ref | openui_lang.State):
            target = self.named(node, path, variables)
            if target is not None:
                yield from self.values(*target, path)
        elif isinstance(node, openui_lang.Binary):
            yield from self._binary(node, variables, path)
        elif isinstance(node, openui_lang.Call) and openui_lang.is_component(node):
            if path:
                # A drawn part is an object too: ``card.props.value`` is its argument.
                for argument in node.args:
                    yield from self.values(argument, variables)
        else:
            for part, left in _parts(node, path):
                yield from self.values(part, variables, left)
            if isinstance(node, openui_lang.Call) and node.name == "Each":
                yield from self._looped(node, variables)

    def _binary(self, node: openui_lang.Binary, variables: int, path: _Path) -> Iterator[Held]:
        if node.op in _COMPARISONS:
            return
        if node.op == "&&":
            yield from self.values(node.right, variables, path)
            return
        if node.op == "+":
            joined = self._joined(node)
            if joined is not None:
                yield Held(joined, variables > 0)
                return
        parts = [node.left, node.right]
        if node.op in _SCALES:
            # A factor beside a read is only labelled: the browser says it was typed.
            parts = [part for part in parts if self.reads(part)] or parts
        for part in parts:
            yield from self.values(part, variables, path)

    def _joined(self, node: Node) -> str | float | None:
        """Literals added or joined by ``+``; None when anything else is among them."""
        self.budget.spend()
        node = settled(self.program, self.budget, node)
        if isinstance(node, openui_lang.Lit):
            written = isinstance(node.value, (str, int, float)) and not isinstance(node.value, bool)
            return node.value if written else None
        if not isinstance(node, openui_lang.Binary) or node.op != "+":
            return None
        left, right = self._joined(node.left), self._joined(node.right)
        if left is None or right is None:
            return None
        if isinstance(left, str) or isinstance(right, str):
            return f"{left}{right}"
        return left + right

    def _looped(self, node: openui_lang.Call, variables: int) -> Iterator[Held]:
        """The list an ``@Each`` goes over, when what it draws reads its loop variable."""
        if len(node.args) < 3:
            return
        listed, variable, drawn = node.args[:3]
        name = variable.value if isinstance(variable, openui_lang.Lit) else None
        for part in openui_lang.walk(drawn):
            self.budget.spend()
            if isinstance(part, openui_lang.Ref) and part.name == name:
                yield from self.values(listed, variables)
                return

    def reads(self, node: Node) -> bool:
        """Whether a Query's answer can reach ``node``'s value."""
        seen: set[tuple[str, _Path]] = set()
        pending: list[tuple[Node, _Path]] = [(node, ())]
        while pending:
            self.budget.spend()
            part, path = pending.pop()
            if len(path) > MAX_PATH:
                raise TooLarge
            if isinstance(part, openui_lang.Ref | openui_lang.State):
                name = f"${part.name}" if isinstance(part, openui_lang.State) else part.name
                statement = self.program.statements.get(name)
                if statement is None or (name, path) in seen:
                    continue
                if statement.kind == "query":
                    return True
                seen.add((name, path))
                pending.append((statement.value, path))
            elif isinstance(part, openui_lang.Call) and (not path or part.name == "Each"):
                pending += [(argument, ()) for argument in part.args]
            elif not (isinstance(part, openui_lang.Binary) and part.op in _COMPARISONS):
                pending += _parts(part, path)
        return False


def resolved(program: Program, node: Node) -> Node:
    """The expression a name stands for, or ``node`` itself."""
    for _step in range(openui_lang.LITERAL_CHAIN):
        if not isinstance(node, openui_lang.Ref) or node.name not in program.statements:
            break
        node = program.statements[node.name].value
    return node


def settled(program: Program, budget: _Budget, node: Node, depth: int = 0) -> Node:
    """The expression a name, or a field or an index of a written value, stands for.

    ``node`` itself when only the drawn view knows it.
    """
    budget.spend()
    node = resolved(program, node)
    if depth > MAX_PATH or not isinstance(node, openui_lang.Member | openui_lang.Index):
        return node
    holder = settled(program, budget, node.target, depth + 1)
    key = node.field if isinstance(node, openui_lang.Member) else _index_key(node.index)
    found: Node | None = None
    if isinstance(holder, openui_lang.Obj):
        budget.spend(len(holder.entries))
        found = dict(holder.entries).get(key) if key is not None else None
    elif isinstance(holder, openui_lang.Arr) and isinstance(node, openui_lang.Member):
        budget.spend(len(holder.items))
        return openui_lang.Arr(tuple(openui_lang.Member(item, node.field) for item in holder.items))
    elif isinstance(holder, openui_lang.Arr) and key is not None and key.isdecimal():
        found = holder.items[int(key)] if int(key) < len(holder.items) else None
    return node if found is None else settled(program, budget, found, depth + 1)


@dataclass
class Figures:
    """The figures of one dashboard, read within one budget for the whole program.

    Every method may raise :class:`TooLarge`.
    """

    program: Program
    #: Each dashboard component's parameters, in order.
    signatures: dict[str, Any]
    budget: _Budget = field(default_factory=_Budget)
    _stands_for: dict[int, tuple[Node, Node]] = field(default_factory=dict)
    _written: dict[int, tuple[bool, bool]] = field(default_factory=dict)
    _named_parts: dict[str, bool] = field(default_factory=dict)
    _entries: dict[int, tuple[bool, ...]] = field(default_factory=dict)
    _markets: dict[int, list[tuple[int, str]]] = field(default_factory=dict)

    def held(self, node: Node | None) -> list[Held]:
        """Every literal of the program that ``node`` can show as its value, or part of it."""
        if node is None:
            return []
        return list(_Reader(self.program, self.budget).values(node))

    def _settled(self, node: Node) -> Node:
        """:func:`settled`, once for each node: the other caches are keyed by its answers."""
        if id(node) not in self._stands_for:
            self._stands_for[id(node)] = (node, settled(self.program, self.budget, node))
        return self._stands_for[id(node)][1]

    def texts(self, node: Node | None) -> list[str]:
        """Every piece of written text ``node`` can show."""
        return [part.value for part in self.held(node) if isinstance(part.value, str)]

    def refusal(self) -> tuple[str, str] | None:
        """Why the dashboard may not show the figures it writes, and how to fix it.

        Returns:
            The reason and the fix, or None when every written figure may be drawn.
        """
        for _statement, call in self.program.calls():
            if not openui_lang.is_component(call):
                continue
            label = self._market_label(call)
            if label is not None:
                return (
                    f"its {call.name} {label[:60]!r} holds typed figures, and a price, a candle "
                    "or anything worked out from them, volume, open interest, a Greek or P&L is "
                    "never typed",
                    'Read it with a Query and pass what it read, e.g. q = Query("multi_quotes", '
                    '{symbols: [...]}, {results: []}) and Column("LTP", q.results.ltp), with no '
                    "number as a fallback; or draw it with a market component in a root = Col( "
                    "view.",
                )
            parameter = self._state_figure(call)
            if parameter is not None:
                return (
                    f"its {call.name} takes {parameter} from a $variable that starts as a number, "
                    "and a $variable holds what the trader picks, never a figure",
                    "Read the figure with a Query. If it came from a web page or the operator, "
                    f"write it in {parameter} itself, where it is labelled.",
                )
        return None

    def _writes(self, node: Node | None) -> tuple[bool, bool]:
        """Whether ``node`` can show a written figure, and one that came through a $variable."""
        if node is None:
            return False, False
        node = self._settled(node)
        if id(node) not in self._written:
            figures = [part for part in self.held(node) if part.is_figure]
            through_state = any(part.through_state for part in figures)
            self._written[id(node)] = (bool(figures), through_state)
        return self._written[id(node)]

    def _items(self, node: Node | None) -> tuple[Node, ...]:
        listed = self._settled(node) if node is not None else None
        return listed.items if isinstance(listed, openui_lang.Arr) else ()

    def _arguments(self, call: openui_lang.Call) -> dict[str, Node]:
        parameters = self.signatures.get(call.name)
        if call.at or not isinstance(parameters, list):
            return {}
        return dict(zip((entry["name"] for entry in parameters), call.args, strict=False))

    def _figures(self, call: openui_lang.Call) -> dict[str, Node]:
        if call.name in _CONTROLS:
            return {}
        args = self._arguments(call)
        return {name: node for name, node in args.items() if name in _FIGURE_PARAMETERS}

    def _state_figure(self, call: openui_lang.Call) -> str | None:
        figures = self._figures(call).items()
        return next((name for name, node in figures if self._writes(node)[1]), None)

    def _part_writes(self, call: openui_lang.Call) -> bool:
        return any(self._writes(node)[0] for node in self._figures(call).values())

    def _names_ordinary(self, call: openui_lang.Call) -> bool:
        args = self._arguments(call)
        labels = (*self.texts(args.get("label")), *self.texts(args.get("name")))
        return any(names_ordinary_figure(label) for label in labels)

    def _written_inside(self, node: Node) -> bool:
        """Whether a component drawn under ``node`` writes a figure its own label does not
        already name as an ordinary one."""
        for part in openui_lang.walk(node):
            self.budget.spend()
            if isinstance(part, openui_lang.Call) and openui_lang.is_component(part):
                if self._part_writes(part) and not self._names_ordinary(part):
                    return True
            elif isinstance(part, openui_lang.Ref) and self._named_part_writes(part.name):
                return True
        return False

    def _named_part_writes(self, name: str) -> bool:
        if name not in self._named_parts:
            # A name read in a loop is refused as undefined, so False only ends the walk.
            self._named_parts[name] = False
            statement = self.program.statements.get(name)
            if statement is not None and statement.kind == "value":
                self._named_parts[name] = self._written_inside(statement.value)
        return self._named_parts[name]

    def _market_label(self, call: openui_lang.Call) -> str | None:
        """The first label of ``call`` that names a market figure whose number is written."""
        args = self._arguments(call)
        for name in _NAMES:
            for text in self.texts(args.get(name)):
                if names_market_figure(text) and (
                    self._part_writes(call) or any(self._written_inside(arg) for arg in call.args)
                ):
                    return text
        for name, figures in _AXIS_NAMES.items():
            for text in self.texts(args.get(name)):
                if names_market_figure(text) and self._writes(args.get(figures))[0]:
                    return text
        return self._market_entry(call, args)

    def _market_entry(self, call: openui_lang.Call, args: dict[str, Node]) -> str | None:
        """The first row, column or entry label that names a market figure written beside it."""
        lists = list(self._figures(call).values())
        for part in self._items(args.get("series")):
            series = self._settled(part)
            if isinstance(series, openui_lang.Call):
                lists += self._figures(series).values()
        for name in _ENTRY_NAMES:
            found = self._written_beside(args.get(name), lists)
            if found is not None:
                return found
        if call.name == "Table":
            return self._market_row(args)
        return None

    def _market_row(self, args: dict[str, Node]) -> str | None:
        columns = [
            values
            for part in self._items(args.get("columns"))
            if isinstance(column := self._settled(part), openui_lang.Call)
            and (values := self._arguments(column).get("values")) is not None
        ]
        for labels in columns:
            found = self._written_beside(labels, columns)
            if found is not None:
                return found
        return None

    def _written_beside(self, labels: Node | None, lists: Iterable[Node]) -> str | None:
        """The first market label of a list whose entry in one of ``lists`` is written."""
        if labels is None:
            return None
        positions = self._market_positions(labels)
        if not positions:
            return None
        distinct = {id(self._settled(node)): node for node in lists}
        for node in distinct.values():
            self.budget.spend(len(positions))
            entries = self._written_entries(node)
            one_answer = not self._items(node)
            for at, text in positions:
                if (one_answer and entries[0]) or (at < len(entries) and entries[at]):
                    return text
        return None

    def _written_entries(self, node: Node) -> tuple[bool, ...]:
        """Which entries of a list are written figures; one answer for anything else."""
        listed = self._settled(node)
        if id(listed) not in self._entries:
            items = self._items(listed) or (listed,)
            self._entries[id(listed)] = tuple(self._writes(item)[0] for item in items)
        return self._entries[id(listed)]

    def _market_positions(self, node: Node) -> list[tuple[int, str]]:
        listed = self._settled(node)
        if id(listed) not in self._markets:
            labels = [" ".join(self.texts(item)[:1]) for item in self._items(listed)]
            flags = names_market_figures(labels)
            self._markets[id(listed)] = [(at, labels[at]) for at, one in enumerate(flags) if one]
        return self._markets[id(listed)]
