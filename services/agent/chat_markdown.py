"""The agent's markdown as a chat app shows it on a phone.

The agent answers in markdown. WhatsApp has a smaller markup of its own, and
the agent's Telegram replies are plain text, so :func:`messages` turns an
answer into what each app shows, then cuts it into messages:

- WhatsApp: ``**bold**`` and ``__bold__`` become ``*bold*``, a heading a bold
  line, ``*italic*`` and ``_italic_`` become ``_italic_``, ``~~strike~~``
  becomes ``~strike~``, and code keeps its backticks. A code block becomes a
  monospace block, the three backticks against its first and last lines as
  WhatsApp's help shows them, and without its language name.
- Slack: the same marks as WhatsApp, which Slack's own formatting shares.
- Discord: ``**bold**``, ``_italic_`` and ``~~strike~~``, and a monospace
  block's fences on lines of their own, since Discord reads words right after
  an opening fence as the block's language.
- Plain text: the same markers are dropped, and a code block keeps its lines
  without its fences.
- All: ``[text](url)`` becomes "text (url)".

Neither app draws a table. On WhatsApp a table whose padded rows fit one line
of a phone becomes an aligned table in a monospace block: its header, a rule of
hyphens, then the rows, text columns to the left and number columns to the
right. Any other table, and every table in plain text, whose font is not
monospace, is laid out as lines:

- a two-column table becomes one ``Label: value`` line per row, the value in
  bold, under its header when the header says more than "Field" and "Value";
- a wider table becomes one block per row: the first cell in bold as the row's
  title, then a ``Header: value`` line for each other cell that has a value,
  with a blank line between rows.

What the layout puts in bold or in monospace (a heading, a row's title, a
value, an aligned table) holds plain words, since WhatsApp draws nothing nested
inside either. A message ends between two rows of a table and never inside an
aligned table or a code block, unless one alone is longer than a message.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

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


@dataclass(frozen=True)
class Markup:
    """The marks a chat app draws bold, italic, struck-through and code text with.

    An empty mark draws nothing: the words are shown as they are.
    """

    bold_mark: str = ""
    italic_mark: str = ""
    strike_mark: str = ""
    code_mark: str = ""
    fence: str = ""
    fence_alone: bool = False

    def bold(self, words: str) -> str:
        """``words`` in bold."""
        return _marked(words, self.bold_mark)

    def italic(self, words: str) -> str:
        """``words`` in italics."""
        return _marked(words, self.italic_mark)

    def strike(self, words: str) -> str:
        """``words`` struck through."""
        return _marked(words, self.strike_mark)

    def code(self, words: str) -> str:
        """``words`` as code."""
        return _marked(words, self.code_mark)


def _marked(words: str, mark: str) -> str:
    """``words`` between two ``mark``s, or as they are where the mark would not hold."""
    if not mark or not words or mark in words:
        return words
    return f"{mark}{words}{mark}"


WHATSAPP = Markup(bold_mark="*", italic_mark="_", strike_mark="~", code_mark="`", fence="```")
SLACK = WHATSAPP
DISCORD = Markup(
    bold_mark="**", italic_mark="_", strike_mark="~~", code_mark="`", fence="```", fence_alone=True
)
PLAIN = Markup()


@dataclass(frozen=True)
class Table:
    """A markdown table's cells as written: its header, then each row, all as wide as the header."""

    header: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]


@dataclass(frozen=True)
class CodeBlock:
    """The lines of a fenced code block, between its fences."""

    lines: tuple[str, ...]


Part = str | Table | CodeBlock


def messages(text: str, limit: int, markup: Markup) -> list[str]:
    """``text`` in ``markup``, as messages of at most ``limit`` characters.

    A message ends between two table rows, and never inside a code block or a
    row, unless one alone is longer than ``limit``.
    """
    out: list[str] = []
    current: list[str] = []
    size = 0
    for part in _parts(text):
        for group in _groups(part, markup, limit):
            grown = size + _size(group)
            if current and grown > limit + 1:
                out.extend(pieces("\n".join(current), limit))
                current, grown = [], _size(group)
            current.extend(group)
            size = grown
    out.extend(pieces("\n".join(current), limit))
    return out


def pieces(text: str, limit: int) -> list[str]:
    """``text`` cut into messages of at most ``limit`` characters, at line breaks where it can."""
    rest = text.strip()
    out: list[str] = []
    while len(rest) > limit:
        cut = rest.rfind("\n", 0, limit)
        cut = cut if cut > limit // 2 else limit
        out.append(rest[:cut].rstrip())
        rest = rest[cut:].lstrip("\n")
    if rest:
        out.append(rest)
    return out


def _size(lines: list[str]) -> int:
    """The characters ``lines`` add to a message, a line break after each."""
    return sum(len(line) + 1 for line in lines)


_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")
_PIPE = re.compile(r"(?<!\\)\|")
_DELIMITER_CELL = re.compile(r":?-+:?")


def _parts(text: str) -> list[Part]:
    """``text`` as its lines, with each code block and each table gathered into one part."""
    lines = text.split("\n")
    parts: list[Part] = []
    index = 0
    while index < len(lines):
        part, spans = _part_at(lines, index)
        parts.append(part)
        index += spans
    return parts


def _part_at(lines: list[str], start: int) -> tuple[Part, int]:
    """The part that starts at ``lines[start]``, and how many lines it spans."""
    fence = _FENCE.match(lines[start])
    if fence:
        return _code_at(lines, start, fence.group(1))
    table = _table_at(lines, start)
    if table is None:
        return lines[start], 1
    return table, len(table.rows) + 2


def _code_at(lines: list[str], start: int, fence: str) -> tuple[CodeBlock, int]:
    """The code block ``fence`` opens at ``lines[start]``; never closed, it runs to the end."""
    for end in range(start + 1, len(lines)):
        closing = lines[end].strip()
        if len(closing) >= len(fence) and set(closing) == {fence[0]}:
            return CodeBlock(tuple(lines[start + 1 : end])), end - start + 1
    return CodeBlock(tuple(lines[start + 1 :])), len(lines) - start


def _table_at(lines: list[str], start: int) -> Table | None:
    """The table whose header is ``lines[start]``, if there is one.

    A header and its delimiter row with no row under them are left as written.
    """
    if start + 2 >= len(lines) or not _PIPE.search(lines[start]):
        return None
    header = _cells(lines[start])
    if not _is_delimiter(lines[start + 1], len(header)):
        return None
    end = start + 2
    while end < len(lines) and _PIPE.search(lines[end]):
        end += 1
    if end == start + 2:
        return None
    return Table(tuple(header), tuple(_row(line, len(header)) for line in lines[start + 2 : end]))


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


def _groups(part: Part, markup: Markup, limit: int) -> list[list[str]]:
    """The lines ``part`` becomes, in groups a message never ends inside."""
    if isinstance(part, Table):
        return _table_groups(part, markup, limit)
    if isinstance(part, CodeBlock):
        return [_monospace(list(part.lines), markup)]
    return [[_line(part, markup)]]


def _monospace(lines: list[str], markup: Markup) -> list[str]:
    """``lines`` in a monospace block, its fences against the first and the last line or,
    with ``fence_alone``, on lines of their own."""
    if not markup.fence or not lines:
        return lines
    if markup.fence_alone:
        return [markup.fence, *lines, markup.fence]
    fenced = [f"{markup.fence}{lines[0]}", *lines[1:]]
    fenced[-1] = f"{fenced[-1]}{markup.fence}"
    return fenced


_HEADING = re.compile(r" {0,3}#{1,6}[ \t]+(?P<text>.*?)(?:[ \t]+#+)?[ \t]*")


def _line(line: str, markup: Markup) -> str:
    heading = _HEADING.fullmatch(line)
    if heading:
        return markup.bold(_inline(heading["text"], PLAIN))
    return _inline(line, markup)


_INLINE = re.compile(
    r"(?P<code>(?P<ticks>`+)(?P<code_text>.+?)(?P=ticks))"
    r"|(?P<escaped>\\(?P<escaped_char>[\\`*_{}\[\]()#+\-.!|~<>]))"
    r"|(?P<image>!\[(?P<alt>[^\]]*)\]\([^)]*\))"
    r"|(?P<link>\[(?P<link_text>[^\]]+)\]\((?P<href>[^)\s]+)(?:\s+\"[^\"]*\")?\))"
    r"|(?P<autolink><(?P<auto>(?:https?|mailto):[^>\s]+)>)"
    r"|(?P<url>https?://[^\s<>]+)"
    r"|(?P<bold_italic>\*\*\*(?=[^\s*])(?P<bold_italic_text>.+?)(?<=[^\s*])\*\*\*)"
    r"|(?P<bold>\*\*(?=[^\s*])(?P<bold_text>.+?)(?<=[^\s*])\*\*"
    r"|(?<!\w)__(?=[^\s_])(?P<bold_under_text>.+?)(?<=[^\s_])__(?!\w))"
    r"|(?P<strike>~~(?=\S)(?P<strike_text>.+?)(?<=\S)~~)"
    r"|(?P<italic>(?<![\w*])\*(?=[^\s*])(?P<italic_text>.+?)(?<=[^\s*])\*(?![\w*])"
    r"|(?<![\w_])_(?=[^\s_])(?P<italic_under_text>.+?)(?<=[^\s_])_(?![\w_]))"
)


def _inline(markdown: str, markup: Markup) -> str:
    """One line's inline markdown in ``markup``; a link's address and a bare one kept whole."""
    return _INLINE.sub(lambda match: _token(match, markup), markdown)


def _token(match: re.Match[str], markup: Markup) -> str:
    for name, render in _RENDERERS:
        if match[name] is not None:
            return render(match, markup)
    return match[0]


def _code(match: re.Match[str], markup: Markup) -> str:
    return markup.code(match["code_text"].strip())


def _escaped(match: re.Match[str], _markup: Markup) -> str:
    return match["escaped_char"]


def _image(match: re.Match[str], _markup: Markup) -> str:
    return match["alt"]


def _link(match: re.Match[str], markup: Markup) -> str:
    words, address = _inline(match["link_text"], markup).strip(), match["href"]
    return address if words == address else f"{words} ({address})"


def _autolink(match: re.Match[str], _markup: Markup) -> str:
    return match["auto"]


def _url(match: re.Match[str], _markup: Markup) -> str:
    return match["url"]


def _bold_italic(match: re.Match[str], markup: Markup) -> str:
    return markup.bold(markup.italic(_inline(match["bold_italic_text"], markup)))


def _bold(match: re.Match[str], markup: Markup) -> str:
    text = match["bold_text"] if match["bold_text"] is not None else match["bold_under_text"]
    return markup.bold(_inline(text, markup))


def _strike(match: re.Match[str], markup: Markup) -> str:
    return markup.strike(_inline(match["strike_text"], markup))


def _italic(match: re.Match[str], markup: Markup) -> str:
    text = match["italic_text"] if match["italic_text"] is not None else match["italic_under_text"]
    return markup.italic(_inline(text, markup))


_RENDERERS: tuple[tuple[str, Callable[[re.Match[str], Markup], str]], ...] = (
    ("code", _code),
    ("escaped", _escaped),
    ("image", _image),
    ("link", _link),
    ("autolink", _autolink),
    ("url", _url),
    ("bold_italic", _bold_italic),
    ("bold", _bold),
    ("strike", _strike),
    ("italic", _italic),
)

_BREAK = re.compile(r"<br\s*/?>", re.IGNORECASE)


@dataclass(frozen=True)
class _Words:
    """A cell as shown, and as plain words, which is what a phone's line width counts."""

    shown: str
    plain: str


def _cell_words(cell: str, markup: Markup) -> str:
    """A cell in ``markup`` on one line; its line breaks become semicolons."""
    lines = (" ".join(_inline(line, markup).split()) for line in _BREAK.split(cell))
    return "; ".join(line for line in lines if line)


def _words(cell: str, markup: Markup) -> _Words:
    return _Words(_cell_words(cell, markup), _cell_words(cell, PLAIN))


def _bold_words(cell: str, markup: Markup) -> _Words:
    plain = _cell_words(cell, PLAIN)
    return _Words(markup.bold(plain), plain)


def _table_groups(table: Table, markup: Markup, limit: int) -> list[list[str]]:
    aligned = _aligned(table) if markup.fence else None
    if aligned is not None:
        fenced = _monospace(aligned, markup)
        if _size(fenced) <= limit:
            return [fenced]
    if len(table.header) > 2:
        return _wide_groups(table, markup)
    if len(table.header) == 2:
        groups = [_pair(_words(label, markup), _value(cell, markup)) for label, cell in table.rows]
    else:
        groups = [[_cell_words(value, markup)] for (value,) in table.rows]
    groups = [group for group in groups if any(group)]
    heading = _heading(table.header)
    if heading and groups:
        groups[0] = [markup.bold(heading), *groups[0]]
    return groups


#: A cell a number column holds: digits with Indian or Western commas, a
#: sign, a decimal point, a percent, a currency sign, brackets and spaces.
_NUMBER = re.compile(r"[\s\d,.%()+\-\u2212\u20b9$]*\d[\s\d,.%()+\-\u2212\u20b9$]*")


def _aligned(table: Table) -> list[str] | None:
    """The table as aligned rows under its header and a rule; None when a padded row is
    wider than one line of a phone, or a cell holds a backtick that would end the block."""
    header = [_cell_words(cell, PLAIN) for cell in table.header]
    rows = [
        cells
        for cells in ([_cell_words(cell, PLAIN) for cell in row] for row in table.rows)
        if any(cells)
    ]
    if not rows or any("`" in cell for cells in [header, *rows] for cell in cells):
        return None
    widths = [
        max(_display_width(cell) for cell in column) for column in zip(header, *rows, strict=True)
    ]
    if sum(widths) + len(widths) - 1 > PHONE_LINE_CHARS:
        return None
    numbers = [
        any(column) and all(_NUMBER.fullmatch(cell) for cell in column if cell)
        for column in zip(*rows, strict=True)
    ]
    return [
        _padded(header, widths, numbers),
        " ".join("-" * width for width in widths),
        *(_padded(cells, widths, numbers) for cells in rows),
    ]


def _padded(cells: list[str], widths: list[int], numbers: list[bool]) -> str:
    """One aligned row: a number column's cells to the right, the others to the left."""
    padded = []
    for cell, width, number in zip(cells, widths, numbers, strict=True):
        gap = " " * (width - _display_width(cell))
        padded.append(f"{gap}{cell}" if number else f"{cell}{gap}")
    return " ".join(padded).rstrip()


def _display_width(text: str) -> int:
    """How many monospace cells ``text`` takes: two for a wide character such as a CJK
    one, none for a combining mark or a zero-width format character."""
    width = 0
    for char in text:
        if unicodedata.combining(char) or unicodedata.category(char) in ("Mn", "Me", "Cf"):
            continue
        width += 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
    return width


def _value(cell: str, markup: Markup) -> _Words:
    """A two-column table's value in bold; a dash when it is empty."""
    value = _bold_words(cell, markup)
    return value if value.plain else _Words(NO_VALUE, NO_VALUE)


def _heading(header: tuple[str, ...]) -> str | None:
    """What a table of one or two columns says above its rows: each header that is not a
    plain word such as "Item" or "Value"."""
    words = (_cell_words(cell, PLAIN) for cell in header)
    return ": ".join(word for word in words if word.lower() not in PLAIN_HEADERS) or None


def _wide_groups(table: Table, markup: Markup) -> list[list[str]]:
    """One block per row: its first cell as the title, then a line per other cell with a value."""
    headers = [_words(cell, markup) for cell in table.header[1:]]
    groups: list[list[str]] = []
    for row in table.rows:
        title = _bold_words(row[0], markup)
        block = [title.shown] if title.plain else []
        for header, cell in zip(headers, row[1:], strict=True):
            value = _words(cell, markup)
            if value.plain:
                block.extend(_pair(header, value))
        if block:
            groups.append(["", *block] if groups else block)
    return groups


def _pair(label: _Words, value: _Words) -> list[str]:
    """``Label: value`` on one line, or the label above its value when both are too wide for
    one line of a phone. A row with neither is no lines."""
    if not label.plain:
        return [value.shown] if value.plain and value.plain != NO_VALUE else []
    if len(label.plain) + len(": ") + len(value.plain) <= PHONE_LINE_CHARS:
        return [f"{label.shown}: {value.shown}"]
    return [f"{label.shown}:", value.shown]
