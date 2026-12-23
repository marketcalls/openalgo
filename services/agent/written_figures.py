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
from services.agent.openui_names import (
    MAX_PATH,
    Budget,
    Loops,
    TooLarge,
    index_key,
    settled,
)

__all__ = ["Figures", "Held", "is_figure_text"]

#: What ``openui-components.json`` says a parameter holds when it draws figures.
_FIGURE = "figure"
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
_YEAR = r"(?:199\d|20\d\d)"
_UNIT = (
    r"%|k|m|l|b|t|bn|mn|tn|cr|crores?|lakhs?|lacs?|thousand|million|billion|trillion|bps|x|pts?"
    r"|points?|lots?|shares?|contracts?|rs|inr|rupees"
)
#: Dates, times, trading symbols, strikes and names that end in a word
#: (``360 ONE``), which are not figures.
_NAMES_WITH_NUMBERS = re.compile(
    rf"{_YEAR}-(?:0[1-9]|1[0-2])(?:-\d{{2}})?\b"
    rf"|\b\d{{1,2}}[\s-]?{_MONTH}(?:[\s,'-]*(?:{_YEAR}|[0-4]\d))?\b"
    rf"|\b{_MONTH}[\s,'-]*(?:\d{{1,2}},?\s+)?{_YEAR}\b"
    rf"|\b(?:in|since|during|year|fy|cy|q[1-4]|h[12])\s?{_YEAR}\b"
    r"|\b\d{1,2}:\d{2}\b"
    r"|\b[a-z][a-z0-9&-]*\d{2}[a-z]{3}\d{2}[0-9.]*(?:ce|pe|fut)\b",
    re.IGNORECASE,
)
_NAME_AFTER = re.compile(rf"\b\d[\d,.]*\s*(?!(?i:{_UNIT})\b)(?:[A-Z]{{3,}}|CE|PE)\b")
#: An index named by how many shares it holds, or an average named by its period.
_INDEXES_AND_AVERAGES = re.compile(
    r"(?:(?<!\bbank\s)\bnifty(?:\s(?:next|midcap|smallcap|largemidcap|midsmallcap|microcap|alpha"
    r"|quality))*\s(?:50|100|150|200|250|400|500)"
    r"|\bbse\s(?:100|200|500|(?:150|250|400)\s(?:large|mid|small)+cap)"
    r"|\bs&p\s(?:bse\s)?(?:100|200|400|500|600)"
    r"|\b(?:nasdaq\s100|ftse\s(?:100|250)|nikkei\s225|kospi\s200|asx\s200|csi\s300"
    r"|stoxx\s600|russell\s[123]000)"
    r"|\b\d{1,3}[\s-]?(?:(?:day|week)[\s-]?)?(?:[sewd]?ma|dema|tema)s?"
    r"|\b\d{1,3}[\s-](?:day|week)[\s-](?:simple\s|exponential\s|weighted\s)?(?:moving\s)?"
    rf"(?:average|avg))(?![^\W_]|[.,]\d|\s*(?:%|(?:{_UNIT})\b))",
    re.IGNORECASE,
)
#: Text that is a number: ``24,500.50``, ``Rs 24k``, ``(24.5)``.
_NUMBER_FIRST = re.compile(
    rf"[\s(+~<>\u2212-]*(?:(?:rs\.?|inr|usd|[\u20b9$])[\s+\u2212-]*)?\.?\d[\d,.]*(?:(?:{_UNIT})\b|(?![^\W\d_]))",
    re.IGNORECASE,
)
#: A figure's name that starts with its period: "52-week high", "50 day average".
_PERIOD_NAME = re.compile(
    r"^\s*\d+[\s-]?(?:day|week|wk|month|year|yr|w)(?=[\s-]+[^\W\d_])", re.IGNORECASE
)
#: A figure anywhere in a text: three digits, a decimal, grouped digits, a power of ten, a
#: percentage or a currency.
_FIGURE_INSIDE = re.compile(
    r"\d{3,}|\d[.,]\d|(?<![^\W_])\de[+-]?\d+(?![^\W_])|\d\s*%"
    r"|(?:\brs\.?|\binr|[\u20b9$])\s*\d",
    re.IGNORECASE,
)
#: A number of one or two digits standing alone or with its unit: ``about 14``, ``near 22x``.
_SHORT_NUMBER = re.compile(
    rf"(?<![^\W_])(?<![^\W_][-+/])\d{{1,2}}(?:(?P<unit>\s*(?:{_UNIT}))(?![^\W_])|(?![^\W_]))",
    re.IGNORECASE,
)
#: What stands before a short number that is part of a name: ``Leg 2``, ``NIFTY 50``, ``1 of 5``.
_NUMBERED_NAME = re.compile(
    r"(?:(?<![^\W_])(?:account|basket|batch|bottom|bucket|cac|case|category|chapter|class|day|dax"
    r"|dow|expiry|fund|group|item|leg|midcap|model|month|nifty(?:\s+next)?|no|option|part|phase"
    r"|plan|portfolio|quarter|region|scenario|section|sensex|series|set|site|slot|smallcap|stage"
    r"|step|stoxx|strategy|team|tier|top|type|v|version|week|year|zone)|\d\s+of)[\s.#]*$",
    re.IGNORECASE,
)
#: What stands after a short number that names a period: ``Rolling 20 day average``.
_PERIOD_AFTER = re.compile(
    r"[\s-]?(?:(?:day|week|wk|month|year|yr|w|bar|period)[\s-]+[^\W\d_]"
    r"|(?:[sew]ma|dma|ma)(?![^\W\d_]))",
    re.IGNORECASE,
)


def is_figure_text(text: str) -> bool:
    """Whether text drawn as a figure is a number, or holds one: ``"Rs 24k"``, ``"about 14"``.

    A date, a time and a name with digits in it (``"52-week high"``, ``"360 ONE"``,
    ``"NIFTY 50"``, a strike's ``"24000 CE"``) are not.
    """
    rest = _NAMES_WITH_NUMBERS.sub("", text)
    rest = _INDEXES_AND_AVERAGES.sub("", _NAME_AFTER.sub("", rest))
    rest = _PERIOD_NAME.sub("", rest)
    return (
        _NUMBER_FIRST.match(rest) is not None
        or _FIGURE_INSIDE.search(rest) is not None
        or _holds_short_figure(rest)
    )


def _holds_short_figure(text: str) -> bool:
    return any(
        number["unit"] is not None
        or not (
            _NUMBERED_NAME.search(text[: number.start()]) or _PERIOD_AFTER.match(text, number.end())
        )
        for number in _SHORT_NUMBER.finditer(text)
    )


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
        yield node.target, (_At(index_key(node.index)), *path)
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


#: How long a chain of ``$variables``, each starting as the next, is read.
MAX_VARIABLE_CHAIN = 4


@dataclass
class _Reader:
    """Reads what one expression can show, each name once for each way it is reached.

    ``variables`` counts the ``$variables`` followed to reach a node, and
    ``path`` is the fields and indexes still to follow into it.
    """

    program: Program
    budget: Budget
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
            # A factor beside a read is only labelled: the browser says it was typed. The left of
            # a remainder is no factor: it is drawn as it is whenever it is the smaller one.
            is_drawn = node.op == "%"
            parts = [
                part for at, part in enumerate(parts) if self.reads(part) or (is_drawn and at == 0)
            ] or parts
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
            elif isinstance(part, openui_lang.Binary) and part.op == "&&":
                pending.append((part.right, path))
            elif not (isinstance(part, openui_lang.Binary) and part.op in _COMPARISONS):
                pending += _parts(part, path)
        return False


@dataclass
class Figures:
    """The figures of one dashboard, read within one budget for the whole program.

    Every method may raise :class:`TooLarge`.
    """

    #: The dashboard's program, its loops over written lists written out.
    program: Program
    #: Each dashboard component's parameters, in order.
    signatures: dict[str, Any]
    budget: Budget = field(default_factory=Budget)
    _loops: Loops = field(init=False)
    _stands_for: dict[int, tuple[Node, Node]] = field(default_factory=dict)
    _written: dict[int, tuple[bool, bool]] = field(default_factory=dict)
    _named_parts: dict[str, bool] = field(default_factory=dict)
    _entries: dict[int, tuple[bool, ...]] = field(default_factory=dict)
    _markets: dict[int, list[tuple[int, str]]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self._loops = Loops(self.program, self.budget)
        self.program = self._loops.out

    def held(self, node: Node | None) -> list[Held]:
        """Every literal of the program that ``node`` can show as its value, or part of it."""
        return self._literals(self._loops.written_out(node)) if node is not None else []

    def _literals(self, node: Node | None) -> list[Held]:
        """:meth:`held` for a node of :attr:`program`, which has its loops written out."""
        return [] if node is None else list(_Reader(self.program, self.budget).values(node))

    def _settled(self, node: Node) -> Node:
        """:func:`settled`, once for each node: the other caches are keyed by its answers."""
        if id(node) not in self._stands_for:
            self._stands_for[id(node)] = (node, settled(self.program, self.budget, node))
        return self._stands_for[id(node)][1]

    def texts(self, node: Node | None) -> list[str]:
        """Every piece of written text ``node`` can show."""
        return [part.value for part in self._literals(node) if isinstance(part.value, str)]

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
            figures = [part for part in self._literals(node) if part.is_figure]
            through_state = any(part.through_state for part in figures)
            self._written[id(node)] = (bool(figures), through_state)
        return self._written[id(node)]

    def _items(self, node: Node | None) -> tuple[Node, ...]:
        listed = self._settled(node) if node is not None else None
        return listed.items if isinstance(listed, openui_lang.Arr) else ()

    def _arguments(self, call: openui_lang.Call) -> dict[str, Node]:
        return dict(zip(self._holds(call), call.args, strict=False))

    def _holds(self, call: openui_lang.Call) -> dict[str, str | None]:
        """What each parameter of a component holds, in the order a call passes them."""
        parameters = self.signatures.get(call.name)
        if call.at or not isinstance(parameters, list):
            return {}
        return {entry["name"]: entry.get("holds") for entry in parameters}

    def _figures(self, call: openui_lang.Call) -> dict[str, Node]:
        holds = self._holds(call)
        return {
            name: node for name, node in self._arguments(call).items() if holds[name] == _FIGURE
        }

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
