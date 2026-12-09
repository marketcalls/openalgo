"""Markdown tables laid out for a phone, for the chat apps.

The agent answers in markdown. WhatsApp and Telegram draw no tables, and a
phone wraps a padded monospace block, so a table reaches the trader as rows of
pipes that never line up. :func:`messages` lays each table out for a narrow
screen and leaves every other line of the answer as it was:

- a two-column table becomes one ``Label: value`` line per row, the value in
  bold, under its header when the header says more than "Field" and "Value";
- a wider table becomes one block per row: the first cell in bold as the
  row's title, then a ``Header: value`` line for each other cell that has a
  value, with a blank line between rows.

A cell's own markdown (bold, italic, code, links, line breaks) becomes plain
words, since the layout decides what is bold and WhatsApp nests nothing inside
its bold. A table inside a fenced code block is left as written.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from services.agent.chat_bridge import pieces

#: About what a 360 px wide phone shows on one line of a chat at the default
#: text size, in WhatsApp and in Telegram.
PHONE_LINE_CHARS = 32

#: Header words that say nothing about a two-column table's values.
PLAIN_HEADERS = frozenset(
    {
        "",
        "attribute",
        "description",
        "detail",
        "details",
        "field",
        "item",
        "key",
        "metric",
        "name",
        "parameter",
        "particulars",
        "property",
        "value",
        "values",
    }
)

#: Shown for an empty value in a two-column table, so its label is not lost.
NO_VALUE = "-"

_PIPE = re.compile(r"(?<!\\)\|")
_DELIMITER_CELL = re.compile(r":?-+:?")
_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")
_CODE_SPAN = re.compile(r"(`+)(.+?)\1")
_BREAK = re.compile(r"<br\s*/?>", re.IGNORECASE)
_IMAGE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]+)\]\((\S+?)(?:\s+\"[^\"]*\")?\)")
_AUTOLINK = re.compile(r"<(https?://[^>\s]+)>")
_STRONG = re.compile(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1")
_STAR_EMPHASIS = re.compile(r"(?<![\w*])\*(?=\S)(.+?)(?<=\S)\*(?![\w*])")
_UNDERSCORE_EMPHASIS = re.compile(r"(?<![\w_])_(?=\S)(.+?)(?<=\S)_(?![\w_])")


@dataclass(frozen=True)
class Markup:
    """How a chat app shows bold: WhatsApp between asterisks, plain text not at all."""

    bold_mark: str

    def bold(self, words: str) -> str:
        """``words`` in bold, or as they are where bold cannot hold them."""
        mark = self.bold_mark
        if not mark or not words or mark in words:
            return words
        return f"{mark}{words}{mark}"


WHATSAPP = Markup("*")
PLAIN = Markup("")


@dataclass(frozen=True)
class Table:
    """A markdown table's cells as written: its header, then each row, all as wide as the header."""

    header: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]


def messages(text: str, limit: int, markup: Markup) -> list[str]:
    """``text`` as messages of at most ``limit`` characters, each table laid out for a phone.

    A message ends between two rows of a table, never inside one; only a row
    longer than a whole message is cut. An answer with no table is cut by
    :func:`services.agent.chat_bridge.pieces`, exactly as before.
    """
    parts = _parts(text)
    if not any(isinstance(part, Table) for part in parts):
        return pieces(text, limit)
    out: list[str] = []
    current: list[str] = []
    size = 0
    for part in parts:
        for group in _groups(part, markup):
            grown = size + _size(group)
            if current and grown > limit + 1:
                out.extend(pieces("\n".join(current), limit))
                current, grown = [], _size(group)
            current.extend(group)
            size = grown
    out.extend(pieces("\n".join(current), limit))
    return out


def _size(lines: list[str]) -> int:
    """The characters ``lines`` add to a message, a line break after each."""
    return sum(len(line) + 1 for line in lines)


def _parts(text: str) -> list[str | Table]:
    """The lines of ``text``, each table outside a code block gathered into one :class:`Table`."""
    lines = text.split("\n")
    in_code = _code_lines(lines)
    parts: list[str | Table] = []
    index = 0
    while index < len(lines):
        table, spans = (None, 1) if in_code[index] else _table_at(lines, index, in_code)
        parts.append(lines[index] if table is None else table)
        index += spans
    return parts


def _code_lines(lines: list[str]) -> list[bool]:
    """Whether each line belongs to a fenced code block, its fences included."""
    flags: list[bool] = []
    fence: str | None = None
    for line in lines:
        opened = _FENCE.match(line)
        marker = opened.group(1) if opened else None
        if fence is None:
            flags.append(marker is not None)
            fence = marker
            continue
        flags.append(True)
        if marker is not None and marker[0] == fence[0] and len(marker) >= len(fence):
            fence = None
    return flags


def _table_at(lines: list[str], start: int, in_code: list[bool]) -> tuple[Table | None, int]:
    """The table whose header is ``lines[start]``, and how many lines it spans; None and 1 if none.

    A header and its delimiter row with no row under them are left as written.
    """
    if start + 2 >= len(lines) or not _PIPE.search(lines[start]) or in_code[start + 1]:
        return None, 1
    header = _cells(lines[start])
    if not _is_delimiter(lines[start + 1], len(header)):
        return None, 1
    end = start + 2
    while end < len(lines) and not in_code[end] and _PIPE.search(lines[end]):
        end += 1
    if end == start + 2:
        return None, 1
    rows = tuple(_row(line, len(header)) for line in lines[start + 2 : end])
    return Table(tuple(header), rows), end - start


def _cells(line: str) -> list[str]:
    body = line.strip().removeprefix("|")
    if body.endswith("|") and not body.endswith("\\|"):
        body = body[:-1]
    return [cell.strip() for cell in _PIPE.split(body)]


def _is_delimiter(line: str, columns: int) -> bool:
    if not _PIPE.search(line):
        return False
    cells = _cells(line)
    return len(cells) == columns and all(_DELIMITER_CELL.fullmatch(cell) for cell in cells)


def _row(line: str, columns: int) -> tuple[str, ...]:
    """A row as wide as its header: short rows end in empty cells, and cells past the
    header's last column stay in it, so a value holding a stray pipe is never dropped."""
    cells = _cells(line)
    if len(cells) > columns:
        cells = [*cells[: columns - 1], " | ".join(cells[columns - 1 :])]
    return tuple(cells + [""] * (columns - len(cells)))


def _cell_words(cell: str) -> str:
    """A cell's markdown as the plain words a reader sees; its line breaks become semicolons."""
    lines = (_line_words(line) for line in _BREAK.split(cell))
    return "; ".join(line for line in lines if line)


def _line_words(markdown: str) -> str:
    """One line of a cell as plain words, code spans kept as typed."""
    words: list[str] = []
    end = 0
    for span in _CODE_SPAN.finditer(markdown):
        words.extend((_plain(markdown[end : span.start()]), span.group(2).strip()))
        end = span.end()
    words.append(_plain(markdown[end:]))
    return " ".join("".join(words).split())


def _plain(markdown: str) -> str:
    text = _IMAGE.sub(r"\1", markdown)
    text = _LINK.sub(_link_words, text)
    text = _AUTOLINK.sub(r"\1", text)
    text = _STRONG.sub(r"\2", text)
    text = _STAR_EMPHASIS.sub(r"\1", text)
    text = _UNDERSCORE_EMPHASIS.sub(r"\1", text)
    return text.replace("\\|", "|")


def _link_words(link: re.Match[str]) -> str:
    words, address = link.group(1).strip(), link.group(2)
    return address if words == address else f"{words} ({address})"


def _groups(part: str | Table, markup: Markup) -> list[list[str]]:
    """The lines ``part`` becomes, in groups a message never ends inside."""
    if isinstance(part, str):
        return [[part]]
    if len(part.header) > 2:
        return _wide_groups(part, markup)
    rows = [tuple(_cell_words(cell) for cell in row) for row in part.rows]
    if len(part.header) == 2:
        groups = [
            _pair(label, value or NO_VALUE, markup, bold_value=bool(value))
            for label, value in rows
            if label or value
        ]
    else:
        groups = [[value] for (value,) in rows if value]
    heading = _heading(part.header)
    if heading and groups:
        groups[0] = [markup.bold(heading), *groups[0]]
    return groups


def _heading(header: tuple[str, ...]) -> str | None:
    """What a table of one or two columns says above its rows: its value header, unless
    that is a plain word such as "Value", with the label header when that says more."""
    *label, value = (_cell_words(cell) for cell in header)
    if value.lower() in PLAIN_HEADERS:
        return None
    if not label or label[0].lower() in PLAIN_HEADERS:
        return value
    return f"{label[0]}: {value}"


def _wide_groups(table: Table, markup: Markup) -> list[list[str]]:
    """One block per row: its first cell as the title, then a line per other cell with a value."""
    headers = [_cell_words(cell) for cell in table.header[1:]]
    groups: list[list[str]] = []
    for row in table.rows:
        title = _cell_words(row[0])
        block = [markup.bold(title)] if title else []
        for header, cell in zip(headers, row[1:], strict=True):
            value = _cell_words(cell)
            if value:
                block.extend(_pair(header, value, markup, bold_value=False))
        if block:
            groups.append(["", *block] if groups else block)
    return groups


def _pair(label: str, value: str, markup: Markup, *, bold_value: bool) -> list[str]:
    """``Label: value`` on one line, or the label above its value when both are too wide for
    one line of a phone."""
    shown = markup.bold(value) if bold_value else value
    if not label:
        return [shown]
    if len(label) + len(": ") + len(value) <= PHONE_LINE_CHARS:
        return [f"{label}: {shown}"]
    return [f"{label}:", shown]
