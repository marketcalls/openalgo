"""Which figures of a view its author wrote, rather than read with a Query.

A figure is written wherever a number in the program can reach the screen as
the value itself: a literal, a ``$variable``'s starting value, one branch of a
choice, a fallback beside a read, an operand of a sum, an argument a function
passes on. A number that only decides, counts or scales does not: a
condition, a comparison, a row index, the decimals of a round, a factor on a
read. ``frontend/src/lib/agent/writtenFigures.ts`` answers the same question in
the browser, and ``test/fixtures/agent_views/typed_figures.json`` holds both to
the same cases.

:func:`refusal` is the rule ``render_ui`` applies to a dashboard:

* a price, a candle, volume, open interest, a Greek or P&L is never written
  (:mod:`services.agent.market_labels` reads the label);
* a ``$variable`` holds what the trader picks, never a figure.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from services.agent import openui_lang
from services.agent.market_labels import (
    names_market_figure,
    names_market_figures,
    names_ordinary_figure,
)
from services.agent.openui_lang import Node, Program

__all__ = ["Held", "held", "is_figure_text", "refusal", "resolved", "texts"]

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

_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
_DATE = re.compile(
    rf"\d{{4}}-\d{{2}}(?:-\d{{2}})?|\d{{1,2}}[\s-]?{_MONTH}(?:[\s,'-]*\d{{2,4}})?\b|\d{{1,2}}:\d{{2}}",
    re.IGNORECASE,
)
_UNIT = (
    r"%|k|m|l|b|t|bn|mn|tn|cr|crores?|lakhs?|lacs?|thousand|million|billion|trillion|bps|x|pts?"
    r"|points?|lots?|shares?|contracts?|rs|inr|rupees"
)
_NUMBER_FIRST = re.compile(
    rf"[\s(+~<>\u2212-]*(?:rs\.?|inr|usd|[\u20b9$])?\s*[+\u2212-]?\s*\d[\d,.]*(?:(?:{_UNIT})\b|(?![^\W\d_]))",
    re.IGNORECASE,
)
_NAME_AFTER = re.compile(rf"\s*(?!(?:{_UNIT})\b)(?:[A-Z]{{3,}}|CE|PE)\b")


def is_figure_text(text: str) -> bool:
    """Whether text drawn as a figure is a number: ``"24,500.50"``, ``"Rs 24k"``.

    A date, a time and a name that begins with digits (``"360 ONE"``, a strike's
    ``"24000 CE"``) are not.
    """
    if _DATE.match(text.strip()):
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


@dataclass
class _Reader:
    program: Program
    seen: set[tuple[str, str | None, bool]] = field(default_factory=set)

    def named(self, node: Node, key: str | None, state: bool) -> tuple[Node, bool] | None:
        """What a name or a ``$variable`` stands for, once for each way it is reached."""
        is_state = isinstance(node, openui_lang.State)
        name = f"${node.name}" if is_state else node.name  # type: ignore[union-attr]
        statement = self.program.statements.get(name)
        reached = (name, key, state or is_state)
        if statement is None or statement.kind not in ("value", "state") or reached in self.seen:
            return None
        self.seen.add(reached)
        return statement.value, state or is_state

    def values(self, node: Node, state: bool = False) -> Iterator[Held]:
        if isinstance(node, openui_lang.Lit):
            yield Held(node.value, state)
        elif isinstance(node, openui_lang.Ref | openui_lang.State):
            target = self.named(node, None, state)
            if target is not None:
                yield from self.values(*target)
        elif isinstance(node, openui_lang.Binary):
            yield from self._binary(node, state)
        elif isinstance(node, openui_lang.Member):
            yield from self.fields(node.target, node.field, state)
        elif isinstance(node, openui_lang.Call):
            if node.at:
                yield from self._function(node, state)
        else:
            for part in _value_parts(node):
                yield from self.values(part, state)

    def _binary(self, node: openui_lang.Binary, state: bool) -> Iterator[Held]:
        if node.op in _COMPARISONS:
            return
        if node.op == "&&":
            yield from self.values(node.right, state)
            return
        if node.op == "+":
            try:
                yield Held(openui_lang.constant(node, self.program.statements), state)
                return
            except openui_lang.NotConstant:
                pass
        if node.op in _SCALES and (
            _reads(self.program, node.left) or _reads(self.program, node.right)
        ):
            return
        yield from self.values(node.left, state)
        yield from self.values(node.right, state)

    def _function(self, node: openui_lang.Call, state: bool) -> Iterator[Held]:
        if node.name in _PASSES_ON and node.args:
            yield from self.values(node.args[0], state)
        elif node.name == "Each" and len(node.args) > 2:
            listed, variable, drawn = node.args[:3]
            yield from self.values(drawn, state)
            name = variable.value if isinstance(variable, openui_lang.Lit) else None
            if any(
                isinstance(part, openui_lang.Ref) and part.name == name
                for part in openui_lang.walk(drawn)
            ):
                yield from self.values(listed, state)

    def fields(self, node: Node, key: str, state: bool) -> Iterator[Held]:
        """What ``node.key`` can show: that field of an object, or of each object in a list."""
        if isinstance(node, openui_lang.Obj):
            for name, value in node.entries:
                if name == key:
                    yield from self.values(value, state)
        elif isinstance(node, openui_lang.Ref | openui_lang.State):
            target = self.named(node, key, state)
            if target is not None:
                yield from self.fields(target[0], key, target[1])
        elif isinstance(node, openui_lang.Member | openui_lang.Index):
            yield from self.fields(node.target, key, state)
        elif not isinstance(node, openui_lang.Call) or node.at:
            for child in openui_lang.children(node):
                yield from self.fields(child, key, state)


def _reads(program: Program, node: Node) -> bool:
    """Whether a Query's answer can reach ``node``'s value."""
    seen: set[str] = set()
    pending = [node]
    while pending:
        part = pending.pop()
        if isinstance(part, openui_lang.Ref | openui_lang.State):
            name = f"${part.name}" if isinstance(part, openui_lang.State) else part.name
            statement = program.statements.get(name)
            if statement is None or name in seen:
                continue
            if statement.kind == "query":
                return True
            seen.add(name)
            pending.append(statement.value)
        elif isinstance(part, openui_lang.Binary) and part.op in _COMPARISONS:
            continue
        else:
            pending += _value_parts(part)
    return False


def held(program: Program, node: Node | None) -> list[Held]:
    """Every literal of the program that ``node`` can show as its value, or part of it."""
    return [] if node is None else list(_Reader(program).values(node))


def texts(program: Program, node: Node | None) -> list[str]:
    """Every piece of written text ``node`` can show."""
    return [part.value for part in held(program, node) if isinstance(part.value, str)]


def _holds_figure(program: Program, node: Node | None) -> bool:
    return any(part.is_figure for part in held(program, node))


def resolved(program: Program, node: Node) -> Node:
    """The expression a name stands for, or ``node`` itself."""
    for _step in range(openui_lang.LITERAL_CHAIN):
        if not isinstance(node, openui_lang.Ref) or node.name not in program.statements:
            break
        node = program.statements[node.name].value
    return node


def _items(program: Program, node: Node | None) -> tuple[Node, ...]:
    listed = resolved(program, node) if node is not None else None
    return listed.items if isinstance(listed, openui_lang.Arr) else ()


@dataclass(frozen=True)
class _Rule:
    program: Program
    signatures: dict[str, Any]

    def arguments(self, call: openui_lang.Call) -> dict[str, Node]:
        parameters = self.signatures.get(call.name)
        if call.at or not isinstance(parameters, list):
            return {}
        return dict(zip((entry["name"] for entry in parameters), call.args, strict=False))

    def figures(self, call: openui_lang.Call) -> dict[str, Node]:
        if call.name in _CONTROLS:
            return {}
        args = self.arguments(call)
        return {name: node for name, node in args.items() if name in _FIGURE_PARAMETERS}

    def writes(self, call: openui_lang.Call) -> bool:
        return any(_holds_figure(self.program, node) for node in self.figures(call).values())

    def parts(self, node: Node) -> Iterator[openui_lang.Call]:
        """The components drawn under ``node``, each name followed once."""
        seen: set[str] = set()
        pending = [node]
        while pending:
            for part in openui_lang.walk(pending.pop()):
                if isinstance(part, openui_lang.Call) and openui_lang.is_component(part):
                    yield part
                elif isinstance(part, openui_lang.Ref) and part.name not in seen:
                    seen.add(part.name)
                    statement = self.program.statements.get(part.name)
                    if statement is not None and statement.kind == "value":
                        pending.append(statement.value)

    def named_ordinary(self, call: openui_lang.Call) -> bool:
        args = self.arguments(call)
        return any(
            names_ordinary_figure(text)
            for name in ("label", "name")
            for text in texts(self.program, args.get(name))
        )

    def market_label(self, call: openui_lang.Call) -> str | None:
        """The first label of ``call`` that names a market figure whose number is written."""
        args = self.arguments(call)
        for name in _NAMES:
            for text in texts(self.program, args.get(name)):
                if names_market_figure(text) and any(
                    self.writes(part) and (part is call or not self.named_ordinary(part))
                    for part in self.parts(call)
                ):
                    return text
        for name, figures in _AXIS_NAMES.items():
            for text in texts(self.program, args.get(name)):
                if names_market_figure(text) and _holds_figure(self.program, args.get(figures)):
                    return text
        return self.market_entry(call, args)

    def market_entry(self, call: openui_lang.Call, args: dict[str, Node]) -> str | None:
        """The first row, column or entry label that names a market figure written beside it."""
        lists = [
            *self.figures(call).values(),
            *(
                node
                for part in _items(self.program, args.get("series"))
                if isinstance(series := resolved(self.program, part), openui_lang.Call)
                for node in self.figures(series).values()
            ),
        ]
        for name in _ENTRY_NAMES:
            for position, text in self.market_positions(args.get(name)):
                if any(self.entry_written(node, position) for node in lists):
                    return text
        if call.name == "Heatmap":
            for position, text in self.market_positions(args.get("columns")):
                rows = _items(self.program, args.get("values"))
                if any(self.entry_written(row, position) for row in rows):
                    return text
        if call.name == "Table":
            return self.market_row(args)
        return None

    def market_row(self, args: dict[str, Node]) -> str | None:
        columns = [
            self.arguments(column).get("values")
            for part in _items(self.program, args.get("columns"))
            if isinstance(column := resolved(self.program, part), openui_lang.Call)
        ]
        for labels in columns:
            for position, text in self.market_positions(labels):
                if any(
                    self.entry_written(values, position)
                    for values in columns
                    if values is not None and values is not labels
                ):
                    return text
        return None

    def market_positions(self, node: Node | None) -> list[tuple[int, str]]:
        labels = [" ".join(texts(self.program, item)[:1]) for item in _items(self.program, node)]
        flags = names_market_figures(labels)
        return [(at, labels[at]) for at, market in enumerate(flags) if market]

    def entry_written(self, node: Node, position: int) -> bool:
        items = _items(self.program, node)
        if not items:
            return _holds_figure(self.program, node)
        return position < len(items) and _holds_figure(self.program, items[position])

    def state_figure(self, call: openui_lang.Call) -> str | None:
        for name, node in self.figures(call).items():
            if any(part.through_state and part.is_figure for part in held(self.program, node)):
                return name
        return None


def refusal(program: Program, signatures: dict[str, Any]) -> tuple[str, str] | None:
    """Why a dashboard may not show the figures it writes, and how to fix it.

    Args:
        program: The parsed program.
        signatures: Each dashboard component's parameters, in order.

    Returns:
        The reason and the fix, or None when every written figure may be drawn.
    """
    rule = _Rule(program, signatures)
    for _statement, call in program.calls():
        if not openui_lang.is_component(call):
            continue
        label = rule.market_label(call)
        if label is not None:
            return (
                f"its {call.name} {label[:60]!r} holds typed figures, and a price, a candle or "
                "anything worked out from them, volume, open interest, a Greek or P&L is "
                "never typed",
                'Read it with a Query and pass what it read, e.g. q = Query("multi_quotes", '
                '{symbols: [...]}, {results: []}) and Column("LTP", q.results.ltp), with no '
                "number as a fallback; or draw it with a market component in a root = Col( view.",
            )
        parameter = rule.state_figure(call)
        if parameter is not None:
            return (
                f"its {call.name} takes {parameter} from a $variable that starts as a number, "
                "and a $variable holds what the trader picks, never a figure",
                "Read the figure with a Query. If it came from a web page or the operator, "
                f"write it in {parameter} itself, where it is labelled.",
            )
    return None
