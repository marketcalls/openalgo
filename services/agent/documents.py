"""Word, Excel and zip files read into a turn as text.

A trader attaches a contract note, a broker statement or a trade log, and the
model gets its text, read here in memory. Nothing is written to disk and no
engine opens the file, so an engine needs no file tool of its own.

Every file here is a zip archive, and an upload is untrusted however small it
is. The reader bounds the archive's directory, each member and everything
decompressed, so a few kilobytes cannot unpack into gigabytes. It bounds every
table a part builds (shared strings, styles, cells in a row), so a part cannot
turn into far more memory than its own size. It stops once the text fills the
turn's limit. Only stored and deflated members are decompressed: Office and
the common zip tools write those two, and no other decompressor needs to see
attacker bytes. The XML parts are parsed as a stream by expat, which expands
no external entity; a part that declares a DOCTYPE or an entity is refused,
which Office never writes.
"""

from __future__ import annotations

import csv
import io
import posixpath
import re
import zipfile
import zlib
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import IO, NoReturn
from xml.parsers import expat

__all__ = [
    "MAX_INLINE_MEMBER_BYTES",
    "MAX_LISTED",
    "MAX_MEMBERS",
    "MAX_MEMBER_BYTES",
    "MAX_SHARED_STRINGS",
    "MAX_UNPACKED_BYTES",
    "MIME_DOCX",
    "MIME_XLSX",
    "MIME_ZIP",
    "ZIP_SIGNATURE",
    "Document",
    "DocumentError",
    "read",
]

MIME_DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
MIME_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MIME_ZIP = "application/zip"
ZIP_SIGNATURE = b"PK\x03\x04"

#: Entries an archive's directory may list.
MAX_MEMBERS = 2_000
#: Bytes one member may decompress to.
MAX_MEMBER_BYTES = 16_000_000
#: Bytes every member read from one file may decompress to, together.
MAX_UNPACKED_BYTES = 48_000_000
#: Members a plain zip's listing names.
MAX_LISTED = 200
#: Bytes a plain zip's text member may have to be shown whole.
MAX_INLINE_MEMBER_BYTES = 16_000
#: Distinct strings a workbook's shared table may hold before reading stops at
#: the first cell that needs one past it.
MAX_SHARED_STRINGS = 200_000

#: Excel's own limits: 16,384 columns (XFD), 64,000 cell styles, and about 250
#: custom number formats.
_MAX_COLUMNS = 16_384
_MAX_STYLES = 64_000
_MAX_NUMBER_FORMATS = 1_000

_CHUNK = 64 * 1024
_ENCRYPTED = 0x1
_READABLE = frozenset({zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED})
_NOT_TEXT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_UNPRINTABLE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_CELL_COLUMN = re.compile(r"[A-Z]{1,3}(?=[0-9])")
_DATE_FORMAT_IDS = frozenset({14, 15, 16, 17, 22})
_TIME_FORMAT_IDS = frozenset({18, 19, 20, 21, 45, 46, 47})
_FORMAT_NOISE = re.compile(r'\[[^\]]*\]|"[^"]*"|\\.|_.')
_PLAIN = (False, False)
_EXCEL_EPOCH = datetime(1899, 12, 30)
_EXCEL_EPOCH_1904 = datetime(1904, 1, 1)
_SECONDS_PER_DAY = 86_400


class DocumentError(ValueError):
    """A file that cannot be read, in words that follow its name."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class Document:
    """What a file read to.

    Attributes:
        mime: :data:`MIME_DOCX`, :data:`MIME_XLSX` or :data:`MIME_ZIP`.
        text: Its text, at most the limit :func:`read` was given.
        truncated: The text stops before the end of the file.
    """

    mime: str
    text: str
    truncated: bool


def read(data: bytes, limit: int) -> Document:
    """Read a zip-based file's text, up to ``limit`` characters.

    Args:
        data: The file, starting with :data:`ZIP_SIGNATURE`.
        limit: The most characters of text to return.

    Raises:
        DocumentError: The archive is damaged, too large unpacked, encrypted,
            or holds XML that is not an Office part.
    """
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, zipfile.LargeZipFile, NotImplementedError, ValueError, OSError):
        raise DocumentError("is not a readable zip, Word or Excel file.") from None
    with archive:
        members = archive.infolist()
        if len(members) > MAX_MEMBERS:
            raise DocumentError(f"holds more than {MAX_MEMBERS} files.")
        names = {member.filename for member in members}
        unpacker = _Unpacker(archive)
        text = _Text(limit)
        if "word/document.xml" in names:
            mime = MIME_DOCX
            _parse(unpacker.open("word/document.xml"), _Word(text))
        elif "xl/workbook.xml" in names:
            mime = MIME_XLSX
            _excel(unpacker, names, text)
        else:
            mime = MIME_ZIP
            _listing(unpacker, members, text)
    return Document(mime, text.value(), text.truncated)


class _Stop(Exception):
    """Reading the current part stops here."""


class _Text:
    """The text read so far, which never grows past its limit."""

    def __init__(self, limit: int) -> None:
        self._parts: list[str] = []
        self.left = limit
        self.truncated = False

    def add(self, piece: str) -> None:
        """Append ``piece``, stopping the read once the limit cuts it."""
        if len(piece) > self.left:
            self._parts.append(piece[: self.left])
            self.left = 0
            self.stop()
        self._parts.append(piece)
        self.left -= len(piece)

    def stop(self) -> NoReturn:
        """End the read here, with more of the file unread."""
        self.truncated = True
        raise _Stop

    def value(self) -> str:
        return "".join(self._parts)


class _Unpacker:
    """Members of one archive, decompressed within :data:`MAX_UNPACKED_BYTES` in all."""

    def __init__(self, archive: zipfile.ZipFile) -> None:
        self._archive = archive
        self._left = MAX_UNPACKED_BYTES

    def open(self, member: str | zipfile.ZipInfo) -> _Member:
        try:
            info = member if isinstance(member, zipfile.ZipInfo) else self._archive.getinfo(member)
        except KeyError:
            raise DocumentError("is missing a part it names.") from None
        if info.flag_bits & _ENCRYPTED:
            raise DocumentError("is password-protected. Remove the password, then attach it.")
        if info.compress_type not in _READABLE:
            raise DocumentError(
                "uses a compression OpenAlgo does not read. Save it again as an ordinary zip."
            )
        try:
            stream = self._archive.open(info)
        except (zipfile.BadZipFile, NotImplementedError, OSError, ValueError):
            raise DocumentError("is damaged.") from None
        return _Member(stream, self)

    def peek(self, info: zipfile.ZipInfo, cap: int) -> bytes | None:
        """A small member's bytes, or None when it is larger, encrypted or unreadable."""
        if info.file_size > cap:
            return None
        try:
            with self.open(info) as member:
                return member.read_all(cap)
        except DocumentError:
            return None

    def take(self, count: int) -> None:
        self._left -= count
        if self._left < 0:
            raise DocumentError(
                f"unpacks to more than {MAX_UNPACKED_BYTES // 1_000_000} MB, "
                "more than OpenAlgo reads from one file."
            )


class _Member:
    """One member's decompressed bytes, counted as they are read."""

    def __init__(self, stream: IO[bytes], unpacker: _Unpacker) -> None:
        self._stream = stream
        self._unpacker = unpacker
        self._read = 0

    def __enter__(self) -> _Member:
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stream.close()

    def chunk(self) -> bytes:
        try:
            piece = self._stream.read(_CHUNK)
        except (zipfile.BadZipFile, zlib.error, EOFError, OSError, ValueError):
            raise DocumentError("is damaged.") from None
        self._read += len(piece)
        if self._read > MAX_MEMBER_BYTES:
            raise DocumentError(
                f"has a part that unpacks to more than {MAX_MEMBER_BYTES // 1_000_000} MB."
            )
        self._unpacker.take(len(piece))
        return piece

    def read_all(self, cap: int) -> bytes | None:
        pieces: list[bytes] = []
        size = 0
        while piece := self.chunk():
            size += len(piece)
            if size > cap:
                return None
            pieces.append(piece)
        return b"".join(pieces)


class _Reader:
    """Expat callbacks for one XML part, by local name: ``w:p`` arrives as ``p``."""

    def start(self, name: str, attrs: dict[str, str]) -> None:
        """An element opened."""

    def end(self, name: str) -> None:
        """An element closed."""

    def data(self, text: str) -> None:
        """Character data inside the current element."""


def _local(name: str) -> str:
    return name.rpartition(":")[2]


def _refuse_declaration(*_args: object) -> None:
    raise DocumentError("has XML with a DOCTYPE or entity declaration, which Office never writes.")


def _parse(member: _Member, reader: _Reader) -> None:
    """Feed one member through ``reader`` until its end or until the reader stops."""
    parser = expat.ParserCreate()
    parser.buffer_text = True
    parser.StartDoctypeDeclHandler = _refuse_declaration
    parser.EntityDeclHandler = _refuse_declaration
    parser.StartElementHandler = lambda name, attrs: reader.start(
        _local(name), {_local(key): value for key, value in attrs.items()} if attrs else attrs
    )
    parser.EndElementHandler = lambda name: reader.end(_local(name))
    parser.CharacterDataHandler = reader.data
    with member:
        try:
            while piece := member.chunk():
                parser.Parse(piece, False)
            parser.Parse(b"", True)
        except _Stop:
            return
        except expat.ExpatError:
            raise DocumentError("is damaged.") from None


class _Word(_Reader):
    """``word/document.xml``: paragraphs as lines, a table row as cells joined by ``|``.

    Text inside ``mc:Fallback`` is skipped: it repeats the text box its
    ``mc:Choice`` already holds.
    """

    def __init__(self, text: _Text) -> None:
        self._text = text
        self._line: list[str] = []
        self._held = 0
        self._runs = 0
        self._in_text = False
        self._fallback = 0
        self._tables = 0
        self._row: list[str] | None = None
        self._cell: list[str] | None = None
        self._blank = True

    def start(self, name: str, attrs: dict[str, str]) -> None:
        if name == "Fallback":
            self._fallback += 1
        elif self._fallback:
            return
        elif name == "r":
            self._runs += 1
        elif name == "t":
            self._in_text = True
        elif name == "tab" and self._runs:
            self._hold("\t")
        elif name in ("br", "cr") and self._runs:
            self._hold("\n")
        elif name == "tbl":
            self._tables += 1
        elif name == "tr" and self._tables == 1:
            self._row = []
        elif name == "tc" and self._tables == 1:
            self._cell = []

    def data(self, text: str) -> None:
        if self._in_text and not self._fallback:
            self._hold(text)

    def end(self, name: str) -> None:
        if name == "Fallback":
            self._fallback -= 1
        elif self._fallback:
            return
        elif name == "r":
            self._runs -= 1
        elif name == "t":
            self._in_text = False
        elif name == "p":
            self._paragraph()
        elif name == "tc" and self._tables == 1 and self._cell is not None:
            if self._row is not None:
                self._row.append(" ".join(self._cell))
                self._held += 3
            self._cell = None
        elif name == "tr" and self._tables == 1 and self._row is not None:
            self._text.add(" | ".join(self._row) + "\n")
            self._held = 0
            self._blank = False
            self._row = None
        elif name == "tbl":
            self._tables -= 1

    def _paragraph(self) -> None:
        line = "".join(self._line)
        self._line = []
        if self._cell is not None:
            if line:
                self._cell.append(line)
                self._held += 1
        else:
            if line or not self._blank:
                self._text.add(line + "\n")
                self._blank = not line
            self._held = 0

    def _hold(self, piece: str) -> None:
        self._line.append(piece)
        self._held += len(piece)
        if self._held > self._text.left:
            self._text.add(self._pending())
            self._text.stop()

    def _pending(self) -> str:
        line = "".join(self._line)
        if self._cell is None:
            return line
        return " | ".join([*(self._row or []), " ".join([*self._cell, line])])


class _Workbook(_Reader):
    def __init__(self) -> None:
        self.sheets: list[tuple[str, str]] = []
        self.date1904 = False

    def start(self, name: str, attrs: dict[str, str]) -> None:
        if name == "sheet" and len(self.sheets) < MAX_MEMBERS:
            self.sheets.append((attrs.get("name", ""), attrs.get("id", "")))
        elif name == "workbookPr":
            self.date1904 = attrs.get("date1904", "").lower() in ("1", "true")


class _Relations(_Reader):
    def __init__(self) -> None:
        self.targets: dict[str, str] = {}

    def start(self, name: str, attrs: dict[str, str]) -> None:
        if name == "Relationship" and "Id" in attrs and len(self.targets) < MAX_MEMBERS:
            self.targets[attrs["Id"]] = attrs.get("Target", "")


class _Styles(_Reader):
    """Which cell styles show a date, a time or both."""

    def __init__(self) -> None:
        self._codes: dict[int, str] = {}
        self._formats: list[int] = []
        self._in_cell_formats = False
        self._kinds: dict[int, tuple[bool, bool]] = {}

    def start(self, name: str, attrs: dict[str, str]) -> None:
        if name == "numFmt" and len(self._codes) < _MAX_NUMBER_FORMATS:
            self._codes[_int(attrs.get("numFmtId"))] = attrs.get("formatCode", "")
        elif name == "cellXfs":
            self._in_cell_formats = True
        elif name == "xf" and self._in_cell_formats and len(self._formats) < _MAX_STYLES:
            self._formats.append(_int(attrs.get("numFmtId")))

    def end(self, name: str) -> None:
        if name == "cellXfs":
            raise _Stop

    def kind(self, style: int) -> tuple[bool, bool]:
        """``(date, time)`` for the cell style at index ``style``."""
        if not 0 <= style < len(self._formats):
            return _PLAIN
        format_id = self._formats[style]
        known = self._kinds.get(format_id)
        if known is None:
            known = self._kinds[format_id] = self._classify(format_id)
        return known

    def _classify(self, format_id: int) -> tuple[bool, bool]:
        if format_id in _DATE_FORMAT_IDS:
            return True, format_id == 22
        if format_id in _TIME_FORMAT_IDS:
            return False, True
        code = _FORMAT_NOISE.sub("", self._codes.get(format_id, "")).lower()
        return ("d" in code or "y" in code), ("h" in code or "s" in code)


class _SharedStrings(_Reader):
    def __init__(self, limit: int) -> None:
        self.strings: list[str] = []
        self.complete = True
        self._limit = limit
        self._parts: list[str] | None = None
        self._length = 0
        self._in_text = False
        self._phonetic = 0

    def start(self, name: str, attrs: dict[str, str]) -> None:
        if name == "si":
            if len(self.strings) >= MAX_SHARED_STRINGS:
                self.complete = False
                raise _Stop
            self._parts = []
            self._length = 0
        elif name == "rPh":
            self._phonetic += 1
        elif name == "t" and not self._phonetic:
            self._in_text = True

    def data(self, text: str) -> None:
        if self._in_text and self._parts is not None and self._length <= self._limit:
            self._parts.append(text)
            self._length += len(text)

    def end(self, name: str) -> None:
        if name == "t":
            self._in_text = False
        elif name == "rPh":
            self._phonetic -= 1
        elif name == "si" and self._parts is not None:
            self.strings.append("".join(self._parts)[: self._limit])
            self._parts = None


class _Sheet(_Reader):
    """One worksheet's rows as CSV lines. Empty cells hold nothing in memory."""

    def __init__(
        self, text: _Text, strings: _SharedStrings, styles: _Styles, epoch: datetime
    ) -> None:
        self._text = text
        self._strings = strings
        self._styles = styles
        self._epoch = epoch
        self._row: dict[int, str] = {}
        self._held = 0
        self._next_column = 0
        self._cell: dict[str, str] = {}
        self._value: list[str] = []
        self._value_length = 0
        self._capture = False

    def start(self, name: str, attrs: dict[str, str]) -> None:
        if name == "row":
            self._row = {}
            self._held = 0
            self._next_column = 0
        elif name == "c":
            self._cell = attrs
            self._value = []
            self._value_length = 0
        elif name in ("v", "t"):
            self._capture = True

    def data(self, text: str) -> None:
        if self._capture and self._value_length <= self._text.left:
            self._value.append(text)
            self._value_length += len(text)

    def end(self, name: str) -> None:
        if name in ("v", "t"):
            self._capture = False
        elif name == "c":
            self._end_cell()
        elif name == "row" and self._row:
            self._text.add(self._line())

    def _end_cell(self) -> None:
        column = _column(self._cell.get("r", ""), self._next_column)
        self._next_column = column + 1
        if column >= _MAX_COLUMNS:
            return
        shown = self._shown("".join(self._value))
        if not shown:
            return
        self._row[column] = shown
        self._held += len(shown) + 1
        if self._held > self._text.left:
            self._text.add(self._line())
            self._text.stop()

    def _line(self) -> str:
        line = io.StringIO()
        csv.writer(line, lineterminator="\n").writerow(
            self._row.get(index, "") for index in range(max(self._row) + 1)
        )
        return line.getvalue()

    def _shown(self, raw: str) -> str:
        kind = self._cell.get("t", "n")
        if kind == "s":
            index = _int(raw, -1)
            if 0 <= index < len(self._strings.strings):
                return self._strings.strings[index]
            if not self._strings.complete:
                self._text.stop()
            return ""
        if kind == "b":
            return "TRUE" if raw == "1" else "FALSE"
        if kind != "n" or not raw:
            return raw
        date, time = self._styles.kind(_int(self._cell.get("s"), 0))
        if not (date or time):
            return raw
        try:
            moment = self._epoch + timedelta(seconds=round(float(raw) * _SECONDS_PER_DAY))
        except (ValueError, OverflowError):
            return raw
        if date and time:
            return moment.strftime("%Y-%m-%d %H:%M:%S")
        return moment.strftime("%Y-%m-%d") if date else moment.strftime("%H:%M:%S")


def _excel(unpacker: _Unpacker, names: set[str], text: _Text) -> None:
    workbook = _Workbook()
    _parse(unpacker.open("xl/workbook.xml"), workbook)
    relations = _Relations()
    if "xl/_rels/workbook.xml.rels" in names:
        _parse(unpacker.open("xl/_rels/workbook.xml.rels"), relations)
    strings = _SharedStrings(text.left)
    if "xl/sharedStrings.xml" in names:
        _parse(unpacker.open("xl/sharedStrings.xml"), strings)
    styles = _Styles()
    if "xl/styles.xml" in names:
        _parse(unpacker.open("xl/styles.xml"), styles)
    epoch = _EXCEL_EPOCH_1904 if workbook.date1904 else _EXCEL_EPOCH
    first = True
    for sheet_name, relation in workbook.sheets:
        path = _part_path(relations.targets.get(relation, ""))
        if path not in names:
            continue
        try:
            text.add(("" if first else "\n") + f"Sheet: {_printable(sheet_name)}\n")
        except _Stop:
            return
        first = False
        _parse(unpacker.open(path), _Sheet(text, strings, styles, epoch))
        if text.truncated:
            return


def _listing(unpacker: _Unpacker, members: list[zipfile.ZipInfo], text: _Text) -> None:
    files = [member for member in members if not member.is_dir()]
    try:
        text.add(f"A zip archive of {len(files)} file{'' if len(files) == 1 else 's'}:\n")
        for member in files[:MAX_LISTED]:
            text.add(f"- {_printable(member.filename)} ({member.file_size} bytes)\n")
        if len(files) > MAX_LISTED:
            text.add(f"- and {len(files) - MAX_LISTED} more\n")
        for member in files:
            body = unpacker.peek(member, MAX_INLINE_MEMBER_BYTES)
            shown = _as_text(body) if body is not None else None
            if shown is not None:
                body_text = shown.rstrip("\n")
                text.add(f"\n--- {_printable(member.filename)} ---\n{body_text}\n")
    except _Stop:
        return


def _part_path(target: str) -> str:
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join("xl", target))


def _column(ref: str, fallback: int) -> int:
    match = _CELL_COLUMN.match(ref)
    if match is None:
        return fallback
    index = 0
    for letter in match.group():
        index = index * 26 + (ord(letter) - ord("A") + 1)
    return index - 1


def _int(value: str | None, default: int = 0) -> int:
    try:
        return int(value) if value is not None else default
    except ValueError:
        return default


def _printable(name: str) -> str:
    return _UNPRINTABLE.sub("?", name)


def _as_text(body: bytes) -> str | None:
    try:
        decoded = body.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return None if _NOT_TEXT.search(decoded) else decoded
