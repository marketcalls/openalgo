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
_ENTRY_NAMES = ("labels", "rows")

#: Functions that pass their first argument's figures on.
_PASSES_ON = frozenset(
    {
        *("Round", "Abs", "Floor", "Ceil", "Sum", "Avg", "Min", "Max", "First", "Last"),
        *("Filter", "Sort"),
    }
)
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


def _value_parts(node: Node) -> Iterator[Node]:
    """The parts of a list, an object or a choice that can show as its value."""
    if isinstance(node, openui_lang.Ternary):
        yield from (node.then, node.otherwise)
    elif isinstance(node, openui_lang.Index):
        yield node.target
    elif not (isinstance(node, openui_lang.Unary) and node.op == "!"):
        yield from openui_lang.children(node)


class TooLarge(Exception):
    """The program reuses its lists and names more than one check may follow."""


#: Nodes one program's check may visit. A view of the longest markup visits a
#: tenth of this; a list reused by hundreds of parts would multiply without end.
MAX_STEPS = 300_000
#: How long a chain of ``$variables``, each starting as the next, is read.
MAX_VARIABLE_CHAIN = 4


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

    ``variables`` counts the ``$variables`` followed to reach a node.
    """

    program: Program
    budget: _Budget
    seen: set[tuple[str, str | None, bool]] = field(default_factory=set)

    def named(self, node: Node, key: str | None, variables: int) -> tuple[Node, int] | None:
        """What a name or a ``$variable`` stands for, and how many ``$variables`` led there."""
        is_state = isinstance(node, openui_lang.State)
        name = f"${node.name}" if is_state else node.name  # type: ignore[union-attr]
        statement = self.program.statements.get(name)
        variables += is_state
        reached = (name, key, variables > 0)
        if statement is None or statement.kind not in ("value", "state") or reached in self.seen:
            return None
        if variables > MAX_VARIABLE_CHAIN:
            raise TooLarge
        self.seen.add(reached)
        return statement.value, variables

    def values(self, node: Node, variables: int = 0) -> Iterator[Held]:
        self.budget.spend()
        if isinstance(node, openui_lang.Lit):
            yield Held(node.value, variables > 0)
        elif isinstance(node, openui_lang.Ref | openui_lang.State):
            target = self.named(node, None, variables)
            if target is not None:
                yield from self.values(*target)
        elif isinstance(node, openui_lang.Binary):
            yield from self._binary(node, variables)
        elif isinstance(node, openui_lang.Member):
            yield from self.fields(node.target, node.field, variables)
        elif isinstance(node, openui_lang.Call):
            if node.at:
                yield from self._function(node, variables)
        else:
            for part in _value_parts(node):
                yield from self.values(part, variables)

    def _binary(self, node: openui_lang.Binary, variables: int) -> Iterator[Held]:
        if node.op in _COMPARISONS:
            return
        if node.op == "&&":
            yield from self.values(node.right, variables)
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
            yield from self.values(part, variables)

    def _joined(self, node: Node) -> str | float | None:
        """Literals added or joined by ``+``; None when anything else is among them."""
        self.budget.spend()
        node = resolved(self.program, node)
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

    def _function(self, node: openui_lang.Call, variables: int) -> Iterator[Held]:
        if node.name in _PASSES_ON and node.args:
            yield from self.values(node.args[0], variables)
        elif node.name == "Each" and len(node.args) > 2:
            yield from self.values(node.args[2], variables)
            yield from self._looped(node, variables)

    def _looped(self, node: openui_lang.Call, variables: int) -> Iterator[Held]:
        """The list an ``@Each`` goes over, when what it draws reads its loop variable."""
        listed, variable, drawn = node.args[:3]
        name = variable.value if isinstance(variable, openui_lang.Lit) else None
        for part in openui_lang.walk(drawn):
            self.budget.spend()
            if isinstance(part, openui_lang.Ref) and part.name == name:
                yield from self.values(listed, variables)
                return

    def fields(self, node: Node, key: str, variables: int) -> Iterator[Held]:
        """What ``node.key`` can show: that field of an object, or of each object in a list."""
        self.budget.spend()
        if isinstance(node, openui_lang.Obj):
            for name, value in node.entries:
                if name == key:
                    yield from self.values(value, variables)
        elif isinstance(node, openui_lang.Ref | openui_lang.State):
            target = self.named(node, key, variables)
            if target is not None:
                yield from self.fields(target[0], key, target[1])
        elif isinstance(node, openui_lang.Member | openui_lang.Index):
            yield from self.fields(node.target, key, variables)
        elif isinstance(node, openui_lang.Call):
            yield from self._fields_of_call(node, key, variables)
        else:
            for child in openui_lang.children(node):
                yield from self.fields(child, key, variables)

    def _fields_of_call(self, node: openui_lang.Call, key: str, variables: int) -> Iterator[Held]:
        if node.name == "Each" and len(node.args) > 2:
            yield from self.fields(node.args[2], key, variables)
            yield from self._looped(node, variables)
        elif node.name in _PASSES_ON and node.args:
            yield from self.fields(node.args[0], key, variables)

    def reads(self, node: Node) -> bool:
        """Whether a Query's answer can reach ``node``'s value."""
        seen: set[str] = set()
        pending = [node]
        while pending:
            self.budget.spend()
            part = pending.pop()
            if isinstance(part, openui_lang.Ref | openui_lang.State):
                name = f"${part.name}" if isinstance(part, openui_lang.State) else part.name
                statement = self.program.statements.get(name)
                if statement is None or name in seen:
                    continue
                if statement.kind == "query":
                    return True
                seen.add(name)
                pending.append(statement.value)
            elif not (isinstance(part, openui_lang.Binary) and part.op in _COMPARISONS):
                pending += _value_parts(part)
        return False


def resolved(program: Program, node: Node) -> Node:
    """The expression a name stands for, or ``node`` itself."""
    for _step in range(openui_lang.LITERAL_CHAIN):
        if not isinstance(node, openui_lang.Ref) or node.name not in program.statements:
            break
        node = program.statements[node.name].value
    return node


@dataclass
class Figures:
    """The figures of one dashboard, read within one budget for the whole program.

    Every method may raise :class:`TooLarge`.
    """

    program: Program
    #: Each dashboard component's parameters, in order.
    signatures: dict[str, Any]
    budget: _Budget = field(default_factory=_Budget)
    _written: dict[int, tuple[bool, bool]] = field(default_factory=dict)
    _named_parts: dict[str, bool] = field(default_factory=dict)
    _entries: dict[int, tuple[bool, ...]] = field(default_factory=dict)
    _markets: dict[int, list[tuple[int, str]]] = field(default_factory=dict)

    def held(self, node: Node | None) -> list[Held]:
        """Every literal of the program that ``node`` can show as its value, or part of it."""
        if node is None:
            return []
        return list(_Reader(self.program, self.budget).values(node))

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
        node = resolved(self.program, node)
        if id(node) not in self._written:
            figures = [part for part in self.held(node) if part.is_figure]
            through_state = any(part.through_state for part in figures)
            self._written[id(node)] = (bool(figures), through_state)
        return self._written[id(node)]

    def _items(self, node: Node | None) -> tuple[Node, ...]:
        listed = resolved(self.program, node) if node is not None else None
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
            series = resolved(self.program, part)
            if isinstance(series, openui_lang.Call):
                lists += self._figures(series).values()
        for name in _ENTRY_NAMES:
            found = self._written_beside(args.get(name), lists)
            if found is not None:
                return found
        if call.name == "Heatmap":
            return self._written_beside(args.get("columns"), self._items(args.get("values")))
        if call.name == "Table":
            return self._market_row(args)
        return None

    def _market_row(self, args: dict[str, Node]) -> str | None:
        columns = [
            values
            for part in self._items(args.get("columns"))
            if isinstance(column := resolved(self.program, part), openui_lang.Call)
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
        distinct = {id(resolved(self.program, node)): node for node in lists}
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
        listed = resolved(self.program, node)
        if id(listed) not in self._entries:
            items = self._items(listed) or (listed,)
            self._entries[id(listed)] = tuple(self._writes(item)[0] for item in items)
        return self._entries[id(listed)]

    def _market_positions(self, node: Node) -> list[tuple[int, str]]:
        listed = resolved(self.program, node)
        if id(listed) not in self._markets:
            labels = [" ".join(self.texts(item)[:1]) for item in self._items(listed)]
            flags = names_market_figures(labels)
            self._markets[id(listed)] = [(at, labels[at]) for at, one in enumerate(flags) if one]
        return self._markets[id(listed)]
