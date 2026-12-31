"""A dashboard's written figures as text: the rows and the numbers its cards show.

Each component is read by the rules ``@openuidev/dashboard-library`` 1.1.1
draws it by: a waterfall's running total is worked out, a ranking is sorted
and cut, a search and a page size hide rows, and each figure keeps its own
format and unit. A part that cannot be written as text, such as a figure read
from data or one that depends on a choice, is named instead, so a report says
what is only in the view.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from services.agent import openui_lang
from services.agent.openui_lang import Node, NotConstant
from services.agent.openui_library import DASHBOARD, library
from services.agent.openui_names import Budget, Loops, TooLarge, resolved
from services.agent.shown_numbers import Format, shown, shown_changes, shown_list

__all__ = ["DashboardText", "read_dashboard"]

Number = int | float

_LABEL = "Label"
_VALUE = "Value"
#: The most cells, blank ones included, a grid is written whole with.
_GRID_CELLS = 5_000
#: The most parts a chart of a whole draws, and how many it keeps beside "Other".
_WHOLE_PARTS = (8, 7)
_SPLIT_PARTS = (3, 3)
_FUNNEL_SEGMENTS = 8
_TABLE_PAGE = 10
#: Table cells that are small drawings, not text.
_DRAWN_KIND = "sparkline"
_DATE = re.compile(r"\s*(?:\d{4}-\d{2}|\d{1,2}/\d{1,2}/\d{4})")
_GROUPED_DIGITS = re.compile(r"\d[\d,]*,\d+")


@dataclass(frozen=True)
class DashboardText:
    """What a dashboard shows as text, and the names of what stays in the view."""

    #: Tables of text cells: ``heading``, ``columns``, ``rows``, ``foot`` (rows
    #: that stay at the end) and ``dropped`` (rows the view hides).
    tables: list[dict[str, Any]]
    only_in_view: list[str]


@dataclass
class _Rows:
    """One component as text."""

    headers: Sequence[str]
    rows: Sequence[Sequence[str]]
    foot: Sequence[Sequence[str]] = ()
    hidden: int = 0
    #: The names of the parts that could not be read.
    unread: list[str] = field(default_factory=list)
    #: Tables of its parts, each with its heading.
    parts: list[tuple[str, _Rows]] = field(default_factory=list)


@dataclass(frozen=True)
class _Part:
    """One component call, its arguments read by name.

    Every reading method raises :class:`NotConstant` for an argument the
    program does not write out.
    """

    program: openui_lang.Program
    call: openui_lang.Call
    args: Mapping[str, Node]

    def value(self, name: str) -> Any:
        node = self.args.get(name)
        if node is None:
            return None
        return openui_lang.constant(node, self.program.statements, fields=True)

    def starting_value(self, name: str) -> Any:
        """:meth:`value`, a ``$variable`` read as what it starts as."""
        node = self.args.get(name)
        if isinstance(node, openui_lang.State):
            statement = self.program.statements.get(f"${node.name}")
            node = statement.value if statement is not None else None
            return None if node is None else openui_lang.constant(node, self.program.statements)
        return self.value(name)

    def text(self, name: str) -> str:
        value = self.value(name)
        return value if isinstance(value, str) else ""

    def readable_text(self, name: str) -> str:
        """:meth:`text`, empty when it is not written out."""
        try:
            return self.text(name)
        except NotConstant:
            return ""

    def entries(self, name: str) -> list[Any]:
        values = self.value(name)
        if not isinstance(values, list):
            raise NotConstant(name)
        return values

    def labels(self, name: str = "labels") -> list[str]:
        return [_label(value) for value in self.entries(name)]

    def numbers(self, name: str = "values") -> list[Number | None]:
        values = self.entries(name)
        if not all(value is None or _is_number(value) for value in values):
            raise NotConstant(name)
        return values

    def number(self, name: str) -> Number | None:
        value = self.value(name)
        return value if _is_number(value) else None

    def format(self, name: str = "format") -> Format:
        value = self.value(name)
        return value if isinstance(value, (str, dict)) else None


def read_dashboard(program: openui_lang.Program) -> DashboardText:
    """What the dashboard ``program`` draws shows as text, in the order it is drawn."""
    try:
        written_out = Loops(program, Budget()).out
    except TooLarge:
        return DashboardText([], ["the whole dashboard"])
    reader = _Reader(written_out)
    reader.read()
    return DashboardText(reader.tables, reader.only_in_view())


@dataclass
class _Reader:
    program: openui_lang.Program
    tables: list[dict[str, Any]] = field(default_factory=list)
    #: The title of the Card, or for headline numbers the Section, being read.
    title: str = ""
    section: str = ""
    #: Whether a table already stands under :attr:`title`.
    titled: bool = False
    _unread: list[str] = field(default_factory=list)
    _parameters: Mapping[str, Any] = field(default_factory=lambda: library(DASHBOARD)["parameters"])

    def read(self) -> None:
        entry = self.program.statements[str(self.program.entry)].value
        for call, sure in self._calls(entry):
            part = self._part(call)
            if call.name == "Section":
                self.section = part.readable_text("title")
                self._enter(self.section)
            elif call.name == "Card":
                self._enter(part.readable_text("title"))
            elif call.name in _READERS:
                if call.name == "Kpis":
                    self._enter(self.section)
                self._read_part(part, sure)

    def only_in_view(self) -> list[str]:
        """The names of what was not read, a card that was read in part as such."""
        read = {table["heading"] for table in self.tables}
        named = (f"part of {name}" if name in read else name for name in self._unread)
        return list(dict.fromkeys(named))

    def _enter(self, title: str) -> None:
        self.title, self.titled = title, False

    def _read_part(self, part: _Part, sure: bool) -> None:
        try:
            if not sure:
                raise NotConstant(part.call.name)
            found = _READERS[part.call.name](self, part)
        except NotConstant:
            self._unread.extend(self._names(part))
            return
        self._add(found, self.title)
        self._unread.extend(self._within(name) for name in found.unread)
        for heading, rows in found.parts:
            self._add(rows, heading)
        if not found.rows and found.hidden:
            self._unread.extend(self._names(part))

    def _add(self, found: _Rows, heading: str) -> None:
        if not found.rows:
            return
        repeated = heading == self.title and self.titled
        self.titled = self.titled or heading == self.title
        self.tables.append(
            {
                "columns": [{"key": header, "label": header} for header in found.headers],
                "rows": [list(row) for row in found.rows],
                "foot": [list(row) for row in found.foot],
                "dropped": found.hidden,
                "heading": "" if repeated else heading,
            }
        )

    def _names(self, part: _Part) -> list[str]:
        """What a part nothing was read of is called: its own labels, its card or its kind."""
        facts = self._listed_parts(part, *_FACTS.get(part.call.name, ("", "")))
        labels = [label for fact, _sure in facts if (label := fact.readable_text("label"))]
        if labels:
            return [self._within(label) for label in labels]
        return [self.title or part.readable_text("label") or _kind(part.call.name)]

    def _within(self, name: str) -> str:
        return f"{name} in {self.title}" if self.title else name

    def _part(self, call: openui_lang.Call) -> _Part:
        parameters = self._parameters.get(call.name)
        names = [entry["name"] for entry in parameters] if isinstance(parameters, list) else []
        return _Part(self.program, call, dict(zip(names, call.args, strict=False)))

    def parts(self, part: _Part, argument: str, name: str) -> list[tuple[_Part, bool]]:
        """The ``name`` components an argument lists, and whether each is surely drawn.

        Raises:
            NotConstant: It lists something else than ``name`` components.
        """
        found = self._listed_parts(part, argument, name)
        if not found and part.value(argument):
            raise NotConstant(argument)
        return found

    def _listed_parts(self, part: _Part, argument: str, name: str) -> list[tuple[_Part, bool]]:
        listed = part.args.get(argument)
        calls = [] if listed is None else self._calls(listed, in_one_list=True)
        return [(self._part(call), sure) for call, sure in calls if call.name == name]

    def _calls(
        self, start: Node, *, in_one_list: bool = False
    ) -> Iterator[tuple[openui_lang.Call, bool]]:
        """The component calls ``start`` draws, in order.

        A call comes with False when the program does not say whether it is
        drawn: its test or its list depends on data or on a choice.

        Args:
            in_one_list: ``start`` is a list of facts, series or columns, of
                which dashboard-library 1.1.1 draws no list inside the list.
        """
        seen: set[tuple[str, bool]] = set()
        pending: list[tuple[Node, bool]] = [(start, True)]
        inner = self._inner_lists(start) if in_one_list else frozenset()
        while pending:
            node, sure = pending.pop()
            if id(node) in inner:
                continue
            if isinstance(node, openui_lang.Ref):
                statement = self.program.statements.get(node.name)
                if (
                    statement is not None
                    and statement.kind == "value"
                    and (node.name, sure) not in seen
                ):
                    seen.add((node.name, sure))
                    pending.append((statement.value, sure))
                continue
            if isinstance(node, openui_lang.Call) and openui_lang.is_component(node):
                yield node, sure
            pending.extend(reversed([(part, sure and drawn) for part, drawn in self._drawn(node)]))

    def _inner_lists(self, listed: Node) -> frozenset[int]:
        """The ``id()`` of each list that is itself an item of ``listed``."""
        whole = resolved(self.program, listed)
        items = whole.items if isinstance(whole, openui_lang.Arr) else ()
        found = (resolved(self.program, item) for item in items)
        return frozenset(id(item) for item in found if isinstance(item, openui_lang.Arr))

    def _drawn(self, node: Node) -> list[tuple[Node, bool]]:
        try:
            if isinstance(node, openui_lang.Ternary):
                chosen = node.then if self._holds(node.condition) else node.otherwise
                return [(chosen, True)]
            if isinstance(node, openui_lang.Binary) and node.op in ("&&", "||"):
                passed = self._holds(node.left)
                return [(node.right if passed == (node.op == "&&") else node.left, True)]
        except NotConstant:
            return [(part, False) for part in openui_lang.children(node)]
        listed = isinstance(node, openui_lang.Arr) or openui_lang.is_component(node)
        return [(part, listed) for part in openui_lang.children(node)]

    def _holds(self, condition: Node) -> bool:
        value = openui_lang.constant(condition, self.program.statements, fields=True)
        return openui_lang.truthy(value)

    def ranking(self, part: _Part) -> _Rows:
        return _ranked(part, _together(part.labels(), part.numbers()), part.format())

    def world_map(self, part: _Part) -> _Rows:
        named = _together(part.labels(), part.numbers())
        rows = list({label.strip().casefold(): [label, value] for label, value in named}.values())
        known = [value for _label, value in rows if value is not None]
        if part.value("view") != "total" or any(value < 0 for value in known):
            return _ranked(part, rows, part.format())
        whole = sum(known) or 1
        shares = [[name, None if value is None else value / whole * 100] for name, value in rows]
        return _ranked(part, shares, "percent")

    def point_map(self, part: _Part) -> _Rows:
        listed = _together(
            part.labels(), part.numbers(), part.numbers("lats"), part.numbers("lons")
        )
        rows = [row[:2] for row in listed if None not in row]
        found = _values(rows, part.format(), hidden=len(listed) - len(rows))
        found.headers = [_LABEL, part.text("valueLabel") or _VALUE]
        return found

    def whole(self, part: _Part) -> _Rows:
        return _of_a_whole(part, _WHOLE_PARTS)

    def treemap(self, part: _Part) -> _Rows:
        return _of_a_whole(part, None)

    def waterfall(self, part: _Part) -> _Rows:
        steps, fmt = _together(part.labels(), part.numbers()), part.format()
        subtotals = {_label(name) for name in part.value("subtotals") or ()}
        running: Number = 0
        rows = []
        for at, (label, value) in enumerate(steps):
            if at and label in subtotals:
                rows.append([label, shown(running, fmt)])
                continue
            change = value or 0
            running = running + change if at else change
            rows.append([label, ("+" if at and change >= 0 else "") + shown(change, fmt)])
        end = [part.text("endLabel") or "End", shown(running, fmt)]
        return _Rows([_LABEL, _VALUE], rows, [end] if rows else [])

    def funnel(self, part: _Part) -> _Rows:
        names, lists, unread = self._series(part, "segments")
        headers = [_LABEL, _VALUE, *names[:_FUNNEL_SEGMENTS]]
        columns = [part.numbers(), *lists[:_FUNNEL_SEGMENTS]]
        fmts = [part.format()] * len(columns)
        return _listed(headers, part.labels(), columns, fmts, unread=unread)

    def series(self, part: _Part) -> _Rows:
        names, lists, unread = self._series(part, "series")
        if not names:
            raise NotConstant("series")
        labels, forecast = part.labels(), part.value("forecastFrom")
        if forecast in labels[1:]:
            start = labels.index(forecast)
            labels = [
                f"{label} (forecast)" if at >= start else label for at, label in enumerate(labels)
            ]
        fmts = [part.format()] * len(lists)
        return _listed([_LABEL, *names], labels, lists, fmts, unread=unread)

    def _series(
        self, part: _Part, argument: str
    ) -> tuple[list[str], list[list[Number | None]], list[str]]:
        """The names and values of the Series that can be read, and the names of the others."""
        names, lists, unread = [], [], []
        for at, (one, sure) in enumerate(self.parts(part, argument, "Series"), 1):
            name = one.readable_text("name") or f"Series {at}"
            try:
                values = one.numbers() if sure else None
            except NotConstant:
                values = None
            if values is None:
                unread.append(name)
            else:
                names.append(name)
                lists.append(values)
        return names, lists, unread

    def scatter(self, part: _Part) -> _Rows:
        headers = [part.text("xLabel") or "X", part.text("yLabel") or "Y"]
        columns = [part.numbers("xs"), part.numbers("ys")]
        fmts = [part.format("xFormat"), part.format("yFormat")]
        if part.value("sizes") is not None:
            headers.append(part.text("sizeLabel") or "Size")
            columns.append(part.numbers("sizes"))
            fmts.append("number")
        return _listed([_LABEL, *headers], part.labels(), columns, fmts, drawn=2)

    def dumbbell(self, part: _Part) -> _Rows:
        headers = [part.text("beforeLabel") or "Before", part.text("afterLabel") or "After"]
        columns = [part.numbers("before"), part.numbers("after")]
        return _listed([_LABEL, *headers], part.labels(), columns, [part.format()] * 2, drawn=2)

    def intervals(self, part: _Part) -> _Rows:
        columns = [part.numbers(name) for name in ("estimates", "lows", "highs")]
        headers = [_LABEL, "Estimate", "Low", "High"]
        return _listed(headers, part.labels(), columns, [part.format()] * 3, drawn=3)

    def distribution(self, part: _Part) -> _Rows:
        columns = [part.numbers(name) for name in ("mins", "q1s", "medians", "q3s", "maxes")]
        headers = [_LABEL, "Min", "Lower quartile", "Median", "Upper quartile", "Max"]
        return _listed(headers, part.labels(), columns, [part.format()] * 5)

    def flow(self, part: _Part) -> _Rows:
        listed = _together(part.labels("from"), part.labels("to"), part.numbers())
        links = _drawn_links(listed)
        texts = shown_list([value for _from, _to, value in links], part.format())
        rows = [[start, end, text] for (start, end, _value), text in zip(links, texts, strict=True)]
        return _Rows(["From", "To", _VALUE], rows, hidden=len(listed) - len(links))

    def heatmap(self, part: _Part) -> _Rows:
        cells = _cells(part.labels("rows"), part.labels("columns"), part.numbers())
        known = [value for value in cells.values() if value is not None]
        view = part.value("view")
        shares = part.value("midpoint") is None and all(value >= 0 for value in known)
        if not shares or view not in ("total", "row"):
            return _grid(cells, part.format())
        whole: dict[str, Number] = {}
        for (row, _column), value in cells.items():
            name = row if view == "row" else ""
            whole[name] = whole.get(name, 0) + (value or 0)
        read = {
            (row, column): None
            if value is None
            else value / (whole[row if view == "row" else ""] or 1) * 100
            for (row, column), value in cells.items()
        }
        return _grid(read, "percent")

    def cohorts(self, part: _Part) -> _Rows:
        fmt = part.format() or "percent"
        names = part.labels("cohorts")
        cells = _cells(names, part.labels("periods"), part.numbers())
        sizes: dict[str, Number | None] = {}
        if part.value("sizes") is not None and fmt == "percent":
            for name, size in _together(names, part.numbers("sizes")):
                sizes.setdefault(name, size)
        if sizes and part.value("showValues") is True and part.value("view") == "people":
            cells = {
                (name, period): _people(sizes.get(name), value)
                for (name, period), value in cells.items()
            }
            fmt = "number"
        return _grid(cells, fmt, {name: shown(size, "number") for name, size in sizes.items()})

    def statuses(self, part: _Part) -> _Rows:
        return _grid(_cells(part.labels(), part.labels("periods"), part.labels("states")), None)

    def goal(self, part: _Part) -> _Rows:
        fmt = part.format()
        value, target = part.value("value"), part.value("target")
        row = [_label(part.value("label")), shown(value, fmt), shown(target, fmt)]
        return _Rows([_LABEL, _VALUE, "Target"], [row])

    def stat(self, part: _Part) -> _Rows:
        return _facts([{_LABEL: part.text("label") or _VALUE, **_fact(part)}])

    def facts(self, part: _Part) -> _Rows:
        """Headline numbers or key values: those that can be read, and the names of the others."""
        rows, unread, splits = [], [], []
        argument, name = _FACTS[part.call.name]
        for one, sure in self.parts(part, argument, name):
            label = one.readable_text("label")
            try:
                if not sure:
                    raise NotConstant(label)
                fact = {_LABEL: _label(one.value("label")), **_fact(one)}
                chart = self._headline_chart(one)
            except NotConstant:
                unread.append(label or _kind(name))
                continue
            if isinstance(chart, _Rows):
                splits.append((label, chart))
            else:
                fact.update(chart)
            rows.append(fact)
        found = _facts(rows)
        found.unread, found.parts = unread, splits
        return found

    def _headline_chart(self, fact: _Part) -> _Rows | dict[str, str]:
        """The numbers of a Kpi's small chart: its target, its count of good periods or its parts."""
        node = fact.args.get("chart")
        if node is None or not _is_number(fact.value("value")):
            return {}
        for call, sure in self._calls(node):
            chart = self._part(call)
            if not sure:
                raise NotConstant(call.name)
            if call.name == "Split":
                return _shares(chart)
            if call.name == "Progress":
                target = chart.number("target")
                return {} if target is None else {"Target": shown(target, fact.format())}
            if call.name == "States":
                return {"Status": _good_of(chart.entries("states"))}
        return {}

    def table(self, part: _Part) -> _Rows:
        columns, unread = [], []
        for at, (one, sure) in enumerate(self.parts(part, "columns", "Column"), 1):
            try:
                if not sure:
                    raise NotConstant(one.call.name)
                columns.append(_Column.read(one, at))
            except NotConstant:
                unread.append(one.readable_text("label") or f"Column {at}")
        if unread and not any(column.has_figures for column in columns):
            raise NotConstant("columns")
        found = _paged(part, columns, complete=not unread)
        found.unread = unread
        return found


@dataclass(frozen=True)
class _Column:
    """One Column of a Table: its values, and the text each is drawn as."""

    label: str
    kind: str
    format: Format
    total: str
    values: list[Any]

    @classmethod
    def read(cls, part: _Part, position: int) -> _Column:
        kind = part.text("kind")
        values = part.entries("values")
        if kind == _DRAWN_KIND:
            raise NotConstant(kind)
        if not all(_scalar(v) or (isinstance(v, list) and all(map(_scalar, v))) for v in values):
            raise NotConstant("values")
        label = part.text("label") or f"Column {position}"
        return cls(label, kind, part.format(), part.text("total"), values)

    @property
    def has_figures(self) -> bool:
        return any(_is_number(value) for value in self.values)

    @property
    def holds_dates(self) -> bool:
        """Whether the cells are drawn as dates (``Apr 2``), which a search also reads."""
        written = [value for value in self.values if isinstance(value, str)]
        return self.kind == "date" or any(map(_DATE.match, written))

    def texts(self, values: Sequence[Any]) -> list[str]:
        plain = [self._listed(value) if isinstance(value, list) else value for value in values]
        if self.kind == "delta":
            return shown_changes(plain, self.format)
        return shown_list(plain, self.format or ("percent" if self.kind == "progress" else None))

    def _listed(self, value: list[Any]) -> str:
        if self.kind == "states":
            return _good_of(value)
        return ", ".join(tag for tag in value if isinstance(tag, str) and tag)

    def matches(self, value: Any, text: str, search: str) -> bool:
        """Whether a table's search finds this cell, by its value or by the text it is drawn as."""
        if value is None or self.kind == "states":
            return False
        drawn = _GROUPED_DIGITS.sub(lambda digits: _by_thousands(digits[0]), text)
        return any(search in found.lower() for found in (_label(value), text, drawn))


def _paged(part: _Part, columns: Sequence[_Column], *, complete: bool) -> _Rows:
    """The first page of a Table after its search and its groups, then its totals.

    Args:
        complete: Whether every Column was read, which a search needs.
    """
    count = max((len(column.values) for column in columns), default=0)
    values = [column.values + [None] * (count - len(column.values)) for column in columns]
    texts = [column.texts(cells) for column, cells in zip(columns, values, strict=True)]
    order = list(range(count))
    search = part.starting_value("search")
    if isinstance(search, str) and search.strip():
        if not complete or any(column.holds_dates for column in columns):
            raise NotConstant("search")
        order = [
            row
            for row in order
            if any(
                column.matches(cells[row], drawn[row], search.strip().lower())
                for column, cells, drawn in zip(columns, values, texts, strict=True)
            )
        ]
    group = part.value("groupBy")
    if group:
        order = _grouped(order, group, columns, values)
    size = part.number("pageSize")
    page = order[: _TABLE_PAGE if size is None else max(0, int(size))]
    totals = [column.total for column in columns] if part.value("totals") is True else []
    foot = [_totals(columns, values, order)] if any(totals) and page else []
    rows = [[drawn[row] for drawn in texts] for row in page]
    headers = [column.label for column in columns]
    return _Rows(headers, rows, foot, hidden=count - len(page))


def _grouped(
    order: list[int], group: Any, columns: Sequence[_Column], values: Sequence[list[Any]]
) -> list[int]:
    """``order`` with the rows of a group together, groups in order of first appearance."""
    for column, cells in zip(columns, values, strict=True):
        if column.label == group:
            names = list(dict.fromkeys(_label(cells[row]) for row in order))
            return sorted(order, key=lambda row: names.index(_label(cells[row])))
    raise NotConstant("groupBy")


def _totals(
    columns: Sequence[_Column], values: Sequence[list[Any]], order: Sequence[int]
) -> list[str]:
    labelled = next((at for at, column in enumerate(columns) if not column.total), None)
    row = []
    for at, (column, cells) in enumerate(zip(columns, values, strict=True)):
        numbers = [cells[line] for line in order if _is_number(cells[line])]
        if at == labelled:
            row.append("Total")
        elif column.total == "sum" or (column.total == "average" and numbers):
            total = sum(numbers) / (len(numbers) if column.total == "average" else 1)
            row.append(shown_list([*numbers, total], column.format)[-1])
        else:
            row.append("")
    return row


def _by_thousands(digits: str) -> str:
    return f"{int(digits.replace(',', '')):,}"


def _fact(part: _Part) -> dict[str, str]:
    """A headline number's value and the one it is compared with."""
    value, fmt = part.value("value"), part.format()
    if not _scalar(value):
        raise NotConstant("value")
    fact = {_VALUE: shown(value, fmt)}
    previous = part.number("previous")
    if previous is not None and _is_number(value):
        fact["Previous"] = shown(previous, fmt)
    return fact


def _facts(rows: Sequence[Mapping[str, str]]) -> _Rows:
    extra = [name for name in ("Previous", "Target", "Status") if any(name in row for row in rows)]
    headers = [_LABEL, _VALUE, *extra]
    return _Rows(headers, [[row.get(header, "") for header in headers] for row in rows])


def _ranked(part: _Part, rows: Sequence[Sequence[Any]], fmt: Format) -> _Rows:
    """The values of a ranking, highest first, cut at its limit."""
    known = sorted((row for row in rows if row[1] is not None), key=lambda row: -row[1])
    limit = part.number("limit")
    kept = known if limit is None else known[: max(0, int(limit))]
    return _values(kept, fmt, hidden=len(rows) - len(kept))


def _values(rows: Sequence[Sequence[Any]], fmt: Format, *, hidden: int = 0) -> _Rows:
    texts = shown_list([value for _name, value in rows], fmt)
    cells = [[name, text] for (name, _value), text in zip(rows, texts, strict=True)]
    return _Rows([_LABEL, _VALUE], cells, hidden=hidden)


def _folded(part: _Part, most: tuple[int, int] | None) -> tuple[list[list[Any]], int]:
    """The parts of a whole that are drawn, the smallest as one, and how many are not drawn."""
    parts = _together(part.labels(), part.numbers())
    drawn = [[name, value] for name, value in parts if value is not None and value > 0]
    hidden = len(parts) - len(drawn)
    if most is None or len(drawn) <= most[0]:
        return drawn, hidden
    largest = sorted(range(len(drawn)), key=lambda at: -drawn[at][1])[: most[1]]
    folded = [value for at, (_name, value) in enumerate(drawn) if at not in largest]
    kept = [drawn[at] for at in sorted(largest)]
    return [*kept, [f"Other ({len(folded)} parts)", sum(folded)]], hidden


def _of_a_whole(part: _Part, most: tuple[int, int] | None) -> _Rows:
    drawn, hidden = _folded(part, most)
    return _values(drawn, part.format(), hidden=hidden)


def _shares(part: _Part) -> _Rows:
    """What a headline number is made of, each part as its share."""
    drawn, hidden = _folded(part, _SPLIT_PARTS)
    whole = sum(value for _name, value in drawn)
    found = _values(
        [[name, value / whole * 100] for name, value in drawn], "percent", hidden=hidden
    )
    found.headers = ["Part", "Share"]
    return found


def _listed(
    headers: Sequence[str],
    labels: Sequence[str],
    columns: Sequence[Sequence[Number | None]],
    fmts: Sequence[Format],
    *,
    drawn: int = 0,
    unread: Sequence[str] = (),
) -> _Rows:
    """Lists that go together, each a column in its own format.

    Args:
        drawn: How many of the first columns a row needs to be drawn at all.
    """
    listed = _together(labels, *columns)
    rows = [row for row in listed if None not in row[1 : drawn + 1]]
    texts = [shown_list([row[at] for row in rows], fmt) for at, fmt in enumerate(fmts, 1)]
    cells = [[row[0], *(text[at] for text in texts)] for at, row in enumerate(rows)]
    return _Rows(headers, cells, hidden=len(listed) - len(rows), unread=list(unread))


def _cells(
    rows: Sequence[str], columns: Sequence[str], values: Sequence[Any]
) -> dict[tuple[str, str], Any]:
    return {(row, column): value for row, column, value in _together(rows, columns, values)}


def _grid(
    cells: Mapping[tuple[str, str], Any], fmt: Format, sizes: Mapping[str, str] | None = None
) -> _Rows:
    """A grid in order of first appearance, or a row for each cell when it is mostly blank."""
    rows = list(dict.fromkeys(row for row, _column in cells))
    columns = list(dict.fromkeys(column for _row, column in cells))
    texts = dict(zip(cells, shown_list(list(cells.values()), fmt), strict=True))
    if len(rows) * len(columns) > _GRID_CELLS:
        each = [[row, column, text] for (row, column), text in texts.items()]
        return _Rows(["Row", "Column", _VALUE], each)
    nothing = shown(None)
    size = {row: [sizes.get(row, nothing)] for row in rows} if sizes else {}
    filled = [
        [row, *size.get(row, ()), *(texts.get((row, column), nothing) for column in columns)]
        for row in rows
    ]
    return _Rows([_LABEL, *(["Size"] if sizes else []), *columns], filled)


def _people(size: Number | None, share: Number | None) -> Number | None:
    if size is None or share is None:
        return None
    return int(size * share / 100 + 0.5)


def _drawn_links(listed: Sequence[Sequence[Any]]) -> list[Sequence[Any]]:
    """The links a Flow draws: those with both ends and a value above zero that close no loop."""
    following: dict[str, set[str]] = {}

    def reaches(start: str, end: str) -> bool:
        seen, pending = {start}, [start]
        while pending:
            at = pending.pop()
            if at == end:
                return True
            fresh = following.get(at, set()) - seen
            seen |= fresh
            pending.extend(fresh)
        return False

    links = []
    for link in listed:
        start, end, value = link
        if not start or not end or value is None or value <= 0 or reaches(end, start):
            continue
        following.setdefault(start, set()).add(end)
        links.append(link)
    return links


def _together(*lists: Sequence[Any]) -> list[list[Any]]:
    """Rows of lists that go together; NotConstant when they differ in length."""
    if len({len(values) for values in lists}) > 1:
        raise NotConstant("lists of different lengths")
    return [list(row) for row in zip(*lists, strict=True)]


def _good_of(states: Sequence[Any]) -> str:
    return f"{sum(state == 'good' for state in states)} of {len(states)} good"


def _kind(name: str) -> str:
    """What a component without a title is called: ``TimeSeries`` is "time series"."""
    return _KINDS.get(name) or re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name).lower()


def _label(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _scalar(value: Any) -> bool:
    return value is None or isinstance(value, (str, int, float, bool))


_KINDS = {
    "GeoMap": "map",
    "Kpi": "headline number",
    "Kpis": "headline numbers",
    "PointMap": "map",
}
#: Components that list labelled values: the argument with the list, and what it lists.
_FACTS = {"Kpis": ("items", "Kpi"), "KeyValues": ("rows", "KeyValue")}

_READERS: dict[str, Callable[[_Reader, _Part], _Rows]] = {
    "Bars": _Reader.series,
    "Cohorts": _Reader.cohorts,
    "Distribution": _Reader.distribution,
    "Donut": _Reader.whole,
    "Dumbbell": _Reader.dumbbell,
    "Flow": _Reader.flow,
    "Funnel": _Reader.funnel,
    "GeoMap": _Reader.world_map,
    "Goal": _Reader.goal,
    "Heatmap": _Reader.heatmap,
    "Intervals": _Reader.intervals,
    "KeyValues": _Reader.facts,
    "Kpis": _Reader.facts,
    "Leaderboard": _Reader.ranking,
    "PointMap": _Reader.point_map,
    "Scatter": _Reader.scatter,
    "SegmentedBar": _Reader.whole,
    "SmallMultiples": _Reader.series,
    "Stat": _Reader.stat,
    "StatusTimeline": _Reader.statuses,
    "Table": _Reader.table,
    "TimeSeries": _Reader.series,
    "Treemap": _Reader.treemap,
    "Waterfall": _Reader.waterfall,
}
