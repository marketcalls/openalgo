"""A drawn view's table as text: plain lines for a chat app, Markdown for a report.

A chat app cannot draw a chart, and a routine's report is written into a chat
as text, so each gets the view's table: the stored figures, grouped the Indian
way, times as dates, and rows of every result the view drew.

A report also carries the figures of a data tool's card (its read's rows; a
book's price, totals and both sides) and of a ``render_ui`` view whose
``Table`` or ``Chart`` rows the model wrote out, or, in a view rooted at
``Dashboard``, whose labels and values, series, Columns, KPIs and key values
it wrote out, each under its Card's title, labelled as typed or with the sites
the view cites. A view that reads its figures with a Query, or a market
component, has no figures in its program, so it adds nothing. A card's title
says when it was read, and that it was read in the analyzer, as the card does.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from services.agent import openui_lang, written_figures
from services.agent.data_shapes import VIEW_KIND, table_spec
from services.agent.data_table import (
    IST,
    TIME,
    Named,
    is_number,
    read_table,
    time_labels,
    time_value,
)
from services.agent.viz_sink import SNAPSHOT_KIND
from utils.logging import get_logger

__all__ = [
    "TEXT_ROWS",
    "TYPED_BY_ASSISTANT",
    "as_markdown",
    "as_text",
    "indian_grouped",
    "tables_drawn",
]

#: Rows a chat app's text table shows, shared among the results a view drew.
TEXT_ROWS = 15
#: The fewest rows each result keeps when several share :data:`TEXT_ROWS`.
_ROWS_EACH = 3
#: The label a view's own figures carry when it cites no page, as the view shows it.
TYPED_BY_ASSISTANT = "Numbers typed by the assistant"
#: Characters that make Markdown links, emphasis, code or HTML out of a cell.
_MARKDOWN = re.compile(r"([\\`*_{}\[\]()<>#!|~])")
#: The registry read a book card shows.
_DEPTH_READ = "depth"

logger = get_logger(__name__)


@dataclass(frozen=True)
class _TextTable:
    heading: str
    headers: list[str]
    rows: list[list[str]]
    left: int


def _spread(rows: Sequence[list[Any]], by_source: bool, limit: int) -> list[list[Any]]:
    """At most ``limit`` rows, shared among the results when the first column names them."""
    if not by_source:
        return list(rows[:limit])
    groups: dict[str, list[list[Any]]] = {}
    for row in rows:
        groups.setdefault(str(row[0]) if row else "", []).append(row)
    each = max(_ROWS_EACH, limit // max(1, len(groups)))
    return [row for group in groups.values() for row in group[:each]]


def _column_text(column: Mapping[str, Any], cells: Sequence[Any]) -> list[str]:
    """A column's cells as text: times as dates, figures as stored with Indian grouping."""
    if column.get("kind") != TIME:
        return [_cell_text(cell) for cell in cells]
    seconds = [time_value(cell) for cell in cells]
    labels = iter(time_labels([second for second in seconds if second is not None]))
    return [
        _cell_text(cell) if second is None else next(labels)
        for cell, second in zip(cells, seconds, strict=True)
    ]


def _one(table: Mapping[str, Any], limit: int, heading: str = "") -> _TextTable:
    columns = [column for column in table.get("columns") or () if isinstance(column, Mapping)]
    rows = [
        row for row in table.get("rows") or () if isinstance(row, list) and len(row) == len(columns)
    ]
    shown = _spread(rows, table.get("by_source") is True, limit)
    texts = [
        _column_text(column, [row[position] for row in shown])
        for position, column in enumerate(columns)
    ]
    dropped = table.get("dropped")
    return _TextTable(
        heading=heading,
        headers=[str(column.get("label") or column.get("key")) for column in columns],
        rows=[list(cells) for cells in zip(*texts, strict=True)],
        left=len(rows) - len(shown) + (dropped if isinstance(dropped, int) else 0),
    )


def _text_tables(spec: Mapping[str, Any]) -> list[_TextTable]:
    found = spec.get("table")
    table: Mapping[str, Any] = found if isinstance(found, Mapping) else {}
    parts = [part for part in table.get("parts") or () if isinstance(part, Mapping)]
    if parts:
        each = max(_ROWS_EACH, TEXT_ROWS // len(parts))
        return [_one(part, each, str(part.get("name") or "")) for part in parts]
    return [_one(table, TEXT_ROWS)]


def _closing(spec: Mapping[str, Any]) -> list[str]:
    """What follows the rows: what each read left out, then why the view is a table.

    Results with columns of their own are a table each, so each says what it
    left out under its result's name.
    """
    reason = spec.get("reason")
    reason = reason if isinstance(reason, str) else ""
    found = spec.get("table")
    table: Mapping[str, Any] = found if isinstance(found, Mapping) else {}
    parts = [part for part in table.get("parts") or () if isinstance(part, Mapping)]
    lines = [
        f"{part.get('name') or 'A result'}: {note}"
        for part in parts
        for note in _left_out(part, "")
    ] or _left_out(table, reason)
    if reason:
        lines.append(f"Shown as a table: {reason}.")
    return lines


def _left_out(table: Mapping[str, Any], reason: str) -> list[str]:
    """A table's lines on what its read left out, but not what ``reason`` already says."""
    cut, hidden = table.get("cut"), table.get("hidden")
    lines = []
    if isinstance(cut, str) and cut and cut not in reason:
        lines.append(f"{cut[:1].upper()}{cut[1:]}.")
    if isinstance(hidden, str) and hidden:
        lines.append(f"{hidden}.")
    return lines


def as_text(spec: Mapping[str, Any], title: str = "") -> str:
    """A drawn view's table as lines a chat app shows, figures as stored, grouped the Indian way."""
    lines = [title] if title else []
    for table in _text_tables(spec):
        if table.heading:
            lines.append(table.heading)
        if table.headers:
            lines.append(" | ".join(table.headers))
        lines.extend(" | ".join(row) for row in table.rows)
        if table.left:
            lines.append(f"and {table.left} more rows")
    lines.extend(_closing(spec))
    return "\n".join(lines)


def as_markdown(spec: Mapping[str, Any], title: str = "") -> str:
    """A drawn view's table as a Markdown table, for a report written into a chat as text."""
    tables = [table for table in _text_tables(spec) if table.headers]
    if not tables:
        return as_text(spec, title)
    return _markdown(title, tables, _closing(spec))


def _markdown(
    title: str, tables: Sequence[_TextTable], closing: Sequence[str], lead: Sequence[str] = ()
) -> str:
    lines = [f"**{_markdown_cell(title)}**", ""] if title else []
    for line in lead:
        lines.extend([_markdown_cell(line), ""])
    for number, table in enumerate(tables):
        if number:
            lines.append("")
        if table.heading:
            lines.extend([f"**{_markdown_cell(table.heading)}**", ""])
        lines.append("| " + " | ".join(_markdown_cell(header) for header in table.headers) + " |")
        lines.append("|" + "---|" * len(table.headers))
        lines.extend(
            "| " + " | ".join(_markdown_cell(cell) for cell in row) + " |" for row in table.rows
        )
        if table.left:
            lines.extend(["", f"and {table.left} more rows"])
    for line in closing:
        lines.extend(["", line])
    return "\n".join(lines)


def _markdown_cell(text: str) -> str:
    """One cell as Markdown text that stays text: no link, emphasis, code, HTML or bare address."""
    escaped = _MARKDOWN.sub(r"\\\1", " ".join(text.split()))
    return escaped.replace("://", r":\/\/").replace("www.", r"www\.")


def tables_drawn(frames: Iterable[Mapping[str, Any]]) -> list[str]:
    """The Markdown tables of a turn's stored views and cards, in the order they were drawn.

    A ``data_view`` gives its table, a ``snapshot`` card the rows its read
    answered, and a stored ``ui`` view the ``Table`` and ``Chart`` rows its
    program writes out. A frame that cannot be read is left out, so a turn's
    end, which sends its report and the next waiting message, never fails here.
    """
    drawn: list[str] = []
    for frame in frames:
        try:
            text = _frame_text(frame)
        except Exception:
            logger.exception("Left a %s frame out of the turn's text tables", frame.get("type"))
            continue
        if text:
            drawn.append(text)
    return drawn


def _frame_text(frame: Mapping[str, Any]) -> str:
    spec = frame.get("spec")
    title = str(frame.get("title") or "")
    if frame.get("type") == "ui":
        pages = frame.get("pages")
        return _typed_view(
            str(frame.get("content") or ""), pages if isinstance(pages, list) else []
        )
    if not isinstance(spec, Mapping):
        return ""
    if frame.get("kind") == VIEW_KIND:
        return as_markdown(spec, title)
    if frame.get("kind") == SNAPSHOT_KIND:
        return _card(spec, _card_title(spec, title))
    return ""


def _card_title(spec: Mapping[str, Any], title: str) -> str:
    """A card's title with what its header and footer add: Analyzer, and when it was read."""
    parts = [title] if title else []
    if spec.get("mode") == "analyze":
        parts.append("Analyzer")
    as_of = spec.get("as_of")
    if is_number(as_of) and not isinstance(as_of, bool):
        try:
            taken = datetime.fromtimestamp(float(as_of), IST)
        except (OverflowError, OSError, ValueError):
            taken = None
        if taken is not None:
            parts.append(f"snapshot {taken:%d %b %Y %H:%M} IST")
    return ", ".join(parts)


def _card(spec: Mapping[str, Any], title: str) -> str:
    """A data tool card's figures as Markdown tables, or empty when its read holds none."""
    data = spec.get("data")
    if spec.get("read") == _DEPTH_READ and isinstance(data, Mapping):
        return _book(data.get("depth"), title)
    table = read_table(data)
    if table is None or not table.rows:
        return ""
    return as_markdown({"table": table_spec([Named(title, table)])}, title)


def _book(depth: Any, title: str) -> str:
    """A book card's last price and totals, then its bids and its asks, each a table."""
    book: Mapping[str, Any] = depth if isinstance(depth, Mapping) else {}
    figures = [
        f"{name} {_cell_text(book[key])}"
        for name, key in (
            ("LTP", "ltp"),
            ("total buy quantity", "totalbuyqty"),
            ("total sell quantity", "totalsellqty"),
        )
        if is_number(book.get(key)) and not isinstance(book.get(key), bool)
    ]
    sides: list[dict[str, Any]] = []
    empty: list[str] = []
    for name, key in (("Bids", "bids"), ("Asks", "asks")):
        table = read_table(book.get(key))
        if table is None or not table.rows:
            empty.append(f"no {name.lower()}")
        else:
            sides.append({**table_spec([Named(name, table)]), "name": name})
    if not figures and not sides:
        return ""
    each = max(_ROWS_EACH, TEXT_ROWS // max(1, len(sides)))
    return _markdown(
        title,
        [_one(side, each, side["name"]) for side in sides],
        [],
        ["; ".join([*figures, *empty])],
    )


#: Dashboard components drawn from a list of labels and one value each.
_LABELLED_VALUES = frozenset(
    {"Donut", "SegmentedBar", "Leaderboard", "Treemap", "Funnel", "Waterfall", "Split"}
)
#: Dashboard components drawn from lists that go together: where the labels are,
#: then each list's position with its header.
_LISTED: dict[str, tuple[int, tuple[tuple[int, str], ...]]] = {
    "GeoMap": (1, ((2, "Value"),)),
    "PointMap": (1, ((4, "Value"),)),
    "Scatter": (0, ((1, "X"), (2, "Y"))),
    "Dumbbell": (0, ((1, "Before"), (2, "After"))),
    "Intervals": (0, ((1, "Estimate"), (2, "Low"), (3, "High"))),
    "Distribution": (
        0,
        ((1, "Min"), (2, "Lower quartile"), (3, "Median"), (4, "Upper quartile"), (5, "Max")),
    ),
    "Flow": (0, ((1, "To"), (2, "Value"))),
}
#: Where a component of :data:`_LISTED` names its own lists, in the same order.
_LISTED_NAMES = {"Scatter": (3, 4), "Dumbbell": (4, 5), "PointMap": (9,)}
#: Dashboard components drawn from three lists with one entry per cell: its row's
#: label, its column's label and its value.
_GRIDS = frozenset({"Heatmap", "Cohorts", "StatusTimeline"})
#: The most cells, blank ones included, a grid is printed whole with.
_GRID_CELLS = 5_000
#: Dashboard components drawn from labels and a list of Series.
_LABELLED_SERIES = frozenset({"TimeSeries", "Bars", "SmallMultiples"})
#: Dashboard components drawn from a list of label and value parts.
_LABELLED_PARTS = {"Kpis": "Kpi", "KeyValues": "KeyValue"}
_LABEL_VALUE = ["Label", "Value"]


def _typed_view(markup: str, pages: Sequence[Any]) -> str:
    """The figures a view's program writes out, as Markdown tables; else empty.

    Where they came from stands first: a channel cuts a long report at its end.
    """
    program = openui_lang.parse(markup)
    if program.entry is None or any(code == "too-deep" for code, _ in program.errors):
        return ""
    view = _Typed(program)
    entry = program.statements[program.entry].value
    if _names_dashboard(program, entry):
        view.read_dashboard()
    else:
        view.read_view()
    if not view.tables:
        return ""
    each = max(_ROWS_EACH, TEXT_ROWS // len(view.tables))
    tables = [_one(table, each, str(table.get("heading") or "")) for table in view.tables]
    return f"{_provenance(pages)}\n\n{_markdown(view.title, tables, [])}"


def _names_dashboard(program: openui_lang.Program, entry: openui_lang.Node) -> bool:
    root = written_figures.resolved(program, entry)
    return isinstance(root, openui_lang.Call) and root.name == "Dashboard"


@dataclass
class _Typed:
    """The figures a view's program writes out, read the way the browser draws them."""

    program: openui_lang.Program
    title: str = ""
    tables: list[dict[str, Any]] = field(default_factory=list)
    heading: str = ""

    def read_view(self) -> None:
        """The Tables and Charts of a view rooted at Col."""
        for call in self.shown_calls():
            if call.name == "Title" and not self.title and call.args:
                self.title = self.text(call.args[0])
            elif call.name == "Table":
                self.add_table(call)
            elif call.name == "Chart":
                self.add_chart(call)

    def read_dashboard(self) -> None:
        """The figures of a dashboard, each table under the title of the Card it is in."""
        for call in self.shown_calls():
            if call.name == "Card":
                self.heading = self.text(call.args[0]) if call.args else ""
            elif call.name in ("Section", "Kpis"):
                self.heading = ""
            try:
                rows, headers = self._dashboard_rows(call)
            except openui_lang.NotConstant:
                continue
            if rows:
                columns = [{"key": text, "label": text} for text in headers]
                self.tables.append({"columns": columns, "rows": rows, "heading": self.heading})
                self.heading = ""

    def _dashboard_rows(self, call: openui_lang.Call) -> tuple[list[list[Any]], list[str]]:
        """The rows and headers of one dashboard component the model wrote its figures out for.

        Raises:
            NotConstant: A figure, a label or a part is not written out, or the lists
                that go together differ in length.
        """
        if call.name in _LABELLED_VALUES and len(call.args) >= 2:
            labels, values = self._scalars(call.args[0]), self._scalars(call.args[1])
            return _zipped([labels, values]), _LABEL_VALUE
        if call.name in _LABELLED_SERIES and len(call.args) >= 2:
            labels = self._scalars(call.args[0])
            parts = self._parts(call.args[1], "Series")
            names = [self.text(part.args[0]) or "Series" for part in parts]
            values = [self._scalars(part.args[1]) for part in parts]
            return _zipped([labels, *values]), ["Label", *names]
        if call.name in _LISTED:
            return self._listed(call)
        if call.name in _GRIDS and len(call.args) >= 3:
            return self._grid(call)
        if call.name == "Goal" and len(call.args) >= 3:
            return [[self._cell(arg) for arg in call.args[:3]]], ["Label", "Value", "Target"]
        if call.name == "Stat" and call.args:
            label = self.text(call.args[4]) if len(call.args) > 4 else ""
            return [[label or "Total", self._cell(call.args[0])]], _LABEL_VALUE
        if call.name in _LABELLED_PARTS and call.args:
            parts = self._parts(call.args[0], _LABELLED_PARTS[call.name])
            labels = [self._cell(part.args[0]) for part in parts]
            values = [self._cell(part.args[1]) for part in parts]
            return _zipped([labels, values]), _LABEL_VALUE
        if call.name == "Table" and call.args:
            parts = self._parts(call.args[0], "Column")
            headers = [self.text(part.args[0]) for part in parts]
            return _zipped([self._scalars(part.args[1]) for part in parts]), headers
        return [], []

    def _listed(self, call: openui_lang.Call) -> tuple[list[list[Any]], list[str]]:
        labels_at, lists = _LISTED[call.name]
        if len(call.args) <= max(at for at, _header in lists):
            return [], []
        headers = [header for _at, header in lists]
        for position, at in enumerate(_LISTED_NAMES.get(call.name, ())):
            if at < len(call.args):
                headers[position] = self.text(call.args[at]) or headers[position]
        columns = [self._scalars(call.args[at]) for at, _header in lists]
        first = "From" if call.name == "Flow" else "Label"
        return _zipped([self._scalars(call.args[labels_at]), *columns]), [first, *headers]

    def _grid(self, call: openui_lang.Call) -> tuple[list[list[Any]], list[str]]:
        """A grid as rows, in order of first appearance; a cell left out is blank.

        One too sparse to print whole is a row for each cell instead.
        """
        cells = _zipped([self._scalars(arg) for arg in call.args[:3]])
        placed = {(_name(row), _name(column)): value for row, column, value in cells}
        labels = list(dict.fromkeys(row for row, _column in placed))
        headers = list(dict.fromkeys(column for _row, column in placed))
        if len(labels) * len(headers) > _GRID_CELLS:
            return [[*names, value] for names, value in placed.items()], ["Row", "Column", "Value"]
        rows = [[row, *(placed.get((row, column)) for column in headers)] for row in labels]
        return rows, ["Label", *headers]

    def _scalars(self, node: openui_lang.Node) -> list[Any]:
        values = self.literal(node)
        if not isinstance(values, list) or not all(_scalar(value) for value in values):
            raise openui_lang.NotConstant("list")
        return values

    def _parts(self, node: openui_lang.Node, name: str) -> list[openui_lang.Call]:
        """The written-out calls of ``name`` a list holds, each with a label and a value."""
        items = self._resolved(node)
        if not isinstance(items, openui_lang.Arr) or not items.items:
            raise openui_lang.NotConstant(name)
        parts = [self._resolved(item) for item in items.items]
        if not all(
            isinstance(part, openui_lang.Call) and part.name == name and len(part.args) >= 2
            for part in parts
        ):
            raise openui_lang.NotConstant(name)
        return [part for part in parts if isinstance(part, openui_lang.Call)]

    def _resolved(self, node: openui_lang.Node) -> openui_lang.Node:
        seen: set[str] = set()
        while isinstance(node, openui_lang.Ref):
            statement = self.program.statements.get(node.name)
            if statement is None or statement.kind != "value" or node.name in seen:
                raise openui_lang.NotConstant(node.name)
            seen.add(node.name)
            node = statement.value
        return node

    def literal(self, node: openui_lang.Node) -> Any:
        """``node``'s value when the model wrote it out, through named values; else NotConstant.

        Raises:
            NotConstant: It reads state, a Query or anything else not written out.
        """
        return openui_lang.constant(node, self.program.statements)

    def text(self, node: openui_lang.Node) -> str:
        """``node``'s text when the model wrote it out; else empty."""
        try:
            value = self.literal(node)
        except openui_lang.NotConstant:
            return ""
        return value if isinstance(value, str) else ""

    def shown_calls(self) -> Iterator[openui_lang.Call]:
        """The component calls the entry shows, in order; a branch only when its test is
        written out, so a figure the view does not show is never sent."""
        seen: set[str] = set()
        pending: list[openui_lang.Node] = [self.program.statements[str(self.program.entry)].value]
        while pending:
            node = pending.pop()
            if isinstance(node, openui_lang.Ref):
                statement = self.program.statements.get(node.name)
                if statement is not None and node.name not in seen and statement.kind == "value":
                    seen.add(node.name)
                    pending.append(statement.value)
                continue
            if isinstance(node, openui_lang.Call) and openui_lang.is_component(node):
                yield node
            pending.extend(reversed(self._shown_parts(node)))

    def _shown_parts(self, node: openui_lang.Node) -> list[openui_lang.Node]:
        try:
            if isinstance(node, openui_lang.Ternary):
                return [
                    node.then
                    if openui_lang.truthy(self.literal(node.condition))
                    else node.otherwise
                ]
            if isinstance(node, openui_lang.Binary) and node.op in ("&&", "||"):
                passed = openui_lang.truthy(self.literal(node.left))
                return [node.right] if passed == (node.op == "&&") else [node.left]
        except openui_lang.NotConstant:
            return []
        return list(openui_lang.children(node))

    def _cell(self, node: openui_lang.Node) -> Any:
        """A cell written out: a literal, or the literal a component such as Badge shows.

        Raises:
            NotConstant: The cell reads anything else.
        """
        if isinstance(node, openui_lang.Call) and openui_lang.is_component(node) and node.args:
            node = node.args[0]
        value = self.literal(node)
        if not _scalar(value):
            raise openui_lang.NotConstant(type(value).__name__)
        return value

    def _rows(self, node: openui_lang.Node) -> list[list[Any]]:
        """A Table's rows, each cell written out.

        Raises:
            NotConstant: A row or a cell is not written out.
        """
        seen: set[str] = set()
        while isinstance(node, openui_lang.Ref):
            statement = self.program.statements.get(node.name)
            if statement is None or statement.kind != "value" or node.name in seen:
                raise openui_lang.NotConstant(node.name)
            seen.add(node.name)
            node = statement.value
        if not isinstance(node, openui_lang.Arr):
            raise openui_lang.NotConstant(type(node).__name__)
        return [self._row(row) for row in node.items]

    def _row(self, row: openui_lang.Node) -> list[Any]:
        if isinstance(row, openui_lang.Arr):
            return [self._cell(cell) for cell in row.items]
        cells = self.literal(row)
        if not isinstance(cells, list) or not all(_scalar(cell) for cell in cells):
            raise openui_lang.NotConstant("row")
        return cells

    def add_table(self, call: openui_lang.Call) -> None:
        if len(call.args) < 2:
            return
        try:
            headers = self.literal(call.args[0])
            rows = self._rows(call.args[1])
        except openui_lang.NotConstant:
            return
        if not rows or not isinstance(headers, list):
            return
        if not all(isinstance(text, str) for text in headers):
            return
        columns = [{"key": text, "label": text} for text in headers]
        self.tables.append(
            {"columns": columns, "rows": [row for row in rows if len(row) == len(columns)]}
        )

    def add_chart(self, call: openui_lang.Call) -> None:
        args = (*call.args, *(openui_lang.Lit(None),) * 8)
        try:
            data, x, series, labels = (self.literal(args[i]) for i in (1, 2, 3, 7))
        except openui_lang.NotConstant:
            return
        if not data or not isinstance(data, list) or not all(isinstance(r, dict) for r in data):
            return
        table = read_table(data)
        if table is None:
            return
        category = _chart_category(data[0], x)
        keys = _chart_series(data[0], category, series)
        names = (
            [label for label in labels if isinstance(label, str)]
            if isinstance(labels, list)
            else []
        )
        by_key = {column.key: column for column in table.columns}
        first = by_key.get(category)
        shown = [by_key[key] for key in keys if key in by_key]
        if not shown:
            return
        columns = [{"key": first.key, "label": first.label, "kind": first.kind}] if first else []
        columns += [
            {"key": column.key, "label": names[i] if i < len(names) else column.label}
            for i, column in enumerate(shown)
        ]
        picked = [table.columns.index(by_key[str(column["key"])]) for column in columns]
        self.tables.append(
            {"columns": columns, "rows": [[row[i] for i in picked] for row in table.rows]}
        )


def _zipped(columns: Sequence[list[Any]]) -> list[list[Any]]:
    """Rows of columns that go together; NotConstant when they differ in length."""
    if not columns or len({len(column) for column in columns}) != 1:
        raise openui_lang.NotConstant("ragged")
    return [list(row) for row in zip(*columns, strict=True)]


def _chart_category(first: Mapping[str, Any], x: Any) -> str:
    """The category a Chart draws along, as the browser picks it when ``x`` is left out."""
    if isinstance(x, str) and x:
        return x
    keys = list(first)
    return next((key for key in keys if isinstance(first[key], str)), keys[0] if keys else "")


def _chart_series(first: Mapping[str, Any], category: str, series: Any) -> list[str]:
    """The fields a Chart draws, as the browser picks them when ``series`` is left out."""
    if isinstance(series, list) and series:
        return [key for key in series if isinstance(key, str) and key]
    return [key for key, value in first.items() if key != category and is_number(value)]


def _name(label: Any) -> str:
    return "" if label is None else str(label)


def _scalar(value: Any) -> bool:
    return value is None or isinstance(value, (str, int, float, bool))


def _provenance(pages: Sequence[Any]) -> str:
    """Where a view's own figures came from, as the view labels them."""
    sites = list(dict.fromkeys(_site(page) for page in pages if isinstance(page, str)))
    sites = [site for site in sites if site]
    if not sites:
        return f"{TYPED_BY_ASSISTANT}:"
    return f"From the web ({', '.join(sites)}):"


def _site(url: str) -> str:
    try:
        host = urlsplit(url).hostname or ""
    except ValueError:
        return ""
    return host.lower().removeprefix("www.")


def _cell_text(cell: Any) -> str:
    if cell is None:
        return "-"
    if isinstance(cell, bool) or not is_number(cell):
        return str(cell)
    return indian_grouped(cell)


def indian_grouped(value: float) -> str:
    """``value`` as stored, its whole part grouped in thousands, then lakhs and crores."""
    text = repr(float(value)) if isinstance(value, float) else str(value)
    if "e" in text or "E" in text:
        return text
    sign = "-" if text.startswith("-") else ""
    whole, _, fraction = text.lstrip("-").partition(".")
    if fraction == "0":
        fraction = ""
    head, tail = whole[:-3], whole[-3:]
    groups: list[str] = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    grouped = ",".join([*groups, tail]) if groups else tail
    return sign + grouped + (f".{fraction}" if fraction else "")
