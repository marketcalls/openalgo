"""A drawn view's table as text: plain lines for a chat app, Markdown for a report.

A chat app cannot draw a chart, and a routine's report is written into a chat
as text, so each gets the view's table: the stored figures, grouped the Indian
way, times as dates, and rows of every result the view drew.

A report also carries the figures of a data tool's card (its read's rows) and
of a ``render_ui`` view whose ``Table`` or ``Chart`` rows the model wrote out,
labelled as typed or with the sites the view cites. A view that reads its
figures with a Query, or a market component, has no figures in its program, so
it adds nothing.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from services.agent import openui_lang
from services.agent.data_shapes import VIEW_KIND, table_spec
from services.agent.data_table import Named, TIME, is_number, read_table, time_labels, time_value
from services.agent.viz_sink import SNAPSHOT_KIND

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


def _markdown(title: str, tables: Sequence[_TextTable], closing: Sequence[str]) -> str:
    lines = [f"**{_markdown_cell(title)}**", ""] if title else []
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
    program writes out.
    """
    drawn: list[str] = []
    for frame in frames:
        spec = frame.get("spec")
        title = str(frame.get("title") or "")
        if frame.get("type") == "ui":
            pages = frame.get("pages")
            typed = _typed_view(
                str(frame.get("content") or ""), pages if isinstance(pages, list) else []
            )
            if typed:
                drawn.append(typed)
        elif not isinstance(spec, Mapping):
            continue
        elif frame.get("kind") == VIEW_KIND:
            drawn.append(as_markdown(spec, title))
        elif frame.get("kind") == SNAPSHOT_KIND:
            card = _card(spec, title)
            if card:
                drawn.append(card)
    return drawn


def _card(spec: Mapping[str, Any], title: str) -> str:
    """A data tool card's figures as a Markdown table, or empty when its read holds none."""
    table = read_table(spec.get("data"))
    if table is None or not table.rows:
        return ""
    return as_markdown({"table": table_spec([Named(title, table)])}, title)


def _typed_view(markup: str, pages: Sequence[Any]) -> str:
    """The Tables and Charts a view's program writes its rows out for, as Markdown; else empty."""
    program = openui_lang.parse(markup)
    if program.entry is None or any(code == "too-deep" for code, _ in program.errors):
        return ""
    title = ""
    found: list[dict[str, Any]] = []
    for call in _calls_from_entry(program):
        if call.name == "Title" and not title and call.args:
            title = _literal_text(call.args[0])
        elif call.name == "Table":
            found.extend(_typed_table(call))
        elif call.name == "Chart":
            found.extend(_typed_chart(call))
    if not found:
        return ""
    each = max(_ROWS_EACH, TEXT_ROWS // len(found))
    return _markdown(title, [_one(table, each) for table in found], [_provenance(pages)])


def _calls_from_entry(program: openui_lang.Program) -> Iterator[openui_lang.Call]:
    """The component calls the entry reaches, in the order the view shows them."""
    seen: set[str] = set()
    pending: list[openui_lang.Node] = [program.statements[str(program.entry)].value]
    while pending:
        node = pending.pop()
        if isinstance(node, openui_lang.Ref):
            statement = program.statements.get(node.name)
            if statement is not None and node.name not in seen and statement.kind == "value":
                seen.add(node.name)
                pending.append(statement.value)
            continue
        if isinstance(node, openui_lang.Call) and openui_lang.is_component(node):
            yield node
        pending.extend(reversed(list(openui_lang.children(node))))


def _literal_text(node: openui_lang.Node) -> str:
    try:
        value = openui_lang.constant(node)
    except openui_lang.NotConstant:
        return ""
    return value if isinstance(value, str) else ""


def _scalar(value: Any) -> bool:
    return value is None or isinstance(value, (str, int, float, bool))


def _literal_cell(node: openui_lang.Node) -> Any:
    """A cell the model wrote out: a literal, or the literal a component such as Badge shows.

    Raises:
        NotConstant: The cell reads anything else.
    """
    if isinstance(node, openui_lang.Call) and openui_lang.is_component(node) and node.args:
        node = node.args[0]
    value = openui_lang.constant(node)
    if not _scalar(value):
        raise openui_lang.NotConstant(type(value).__name__)
    return value


def _typed_table(call: openui_lang.Call) -> list[dict[str, Any]]:
    if len(call.args) < 2 or not isinstance(rows := call.args[1], openui_lang.Arr):
        return []
    try:
        headers = openui_lang.constant(call.args[0])
        cells = [
            [_literal_cell(cell) for cell in row.items]
            for row in rows.items
            if isinstance(row, openui_lang.Arr)
        ]
    except openui_lang.NotConstant:
        return []
    if not isinstance(headers, list) or not all(isinstance(text, str) for text in headers):
        return []
    if not cells or len(cells) != len(rows.items):
        return []
    columns = [{"key": text, "label": text} for text in headers]
    return [{"columns": columns, "rows": [row for row in cells if len(row) == len(columns)]}]


def _typed_chart(call: openui_lang.Call) -> list[dict[str, Any]]:
    args = (*call.args, *(openui_lang.Lit(None),) * 8)
    try:
        data, x, series, labels = (openui_lang.constant(args[i]) for i in (1, 2, 3, 7))
    except openui_lang.NotConstant:
        return []
    if not isinstance(data, list) or not all(isinstance(row, dict) for row in data):
        return []
    table = read_table(data)
    if table is None or not table.rows:
        return []
    by_key = {column.key: column for column in table.columns}
    first = by_key.get(x) if isinstance(x, str) else None
    keys = (
        [key for key in series if isinstance(key, str)]
        if isinstance(series, list)
        else [column.key for column in table.numbers() if column is not first]
    )
    names = (
        [label for label in labels if isinstance(label, str)] if isinstance(labels, list) else []
    )
    shown = [by_key[key] for key in keys if key in by_key]
    columns = [{"key": first.key, "label": first.label, "kind": first.kind}] if first else []
    columns += [
        {"key": column.key, "label": names[i] if i < len(names) else column.label}
        for i, column in enumerate(shown)
    ]
    picked = [table.index(column["key"]) for column in columns]
    rows = [[row[i] for i in picked if i is not None] for row in table.rows]
    return [{"columns": columns, "rows": rows}] if shown else []


def _provenance(pages: Sequence[Any]) -> str:
    """Where a view's own figures came from, as the view labels them."""
    sites = list(dict.fromkeys(_site(page) for page in pages if isinstance(page, str)))
    sites = [site for site in sites if site]
    if not sites:
        return f"{TYPED_BY_ASSISTANT}."
    return f"From the web ({', '.join(sites)})."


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
