"""A drawn view's table as text: plain lines for a chat app, Markdown for a report.

A chat app cannot draw a chart, and a routine's report is written into a chat
as text, so each gets the view's table: the stored figures, grouped the Indian
way, times as dates, and rows of every result the view drew.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from services.agent.data_shapes import VIEW_KIND
from services.agent.data_table import TIME, is_number, time_labels, time_value

__all__ = ["TEXT_ROWS", "as_markdown", "as_text", "indian_grouped", "tables_drawn"]

#: Rows a chat app's text table shows, shared among the results a view drew.
TEXT_ROWS = 15
#: The fewest rows each result keeps when several share :data:`TEXT_ROWS`.
_ROWS_EACH = 3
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
    for line in _closing(spec):
        lines.extend(["", line])
    return "\n".join(lines)


def _markdown_cell(text: str) -> str:
    """One cell as Markdown text that stays text: no link, emphasis, code, HTML or bare address."""
    escaped = _MARKDOWN.sub(r"\\\1", " ".join(text.split()))
    return escaped.replace("://", r":\/\/").replace("www.", r"www\.")


def tables_drawn(frames: Iterable[Mapping[str, Any]]) -> list[str]:
    """The Markdown table of each view among a turn's stored ``viz`` frames, in order."""
    return [
        as_markdown(spec, str(frame.get("title") or ""))
        for frame in frames
        if frame.get("kind") == VIEW_KIND and isinstance(spec := frame.get("spec"), Mapping)
    ]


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
