"""Reading an uploaded zip, or the files of a chosen folder, within fixed caps.

Every cap is checked from the zip's own headers before a byte is unpacked, and
again while reading: an entry is read to at most one byte past its cap, and
``zipfile`` stops at the size an entry declares and checks its CRC there, so an
entry that lies about its size is refused as damaged rather than read on.

SECURITY: a path that could leave the archive (absolute, a drive, ``..``, a
link) refuses the whole file, because such a file was made to do harm. Only the
paths the caller asks for are read at all.
"""

from __future__ import annotations

import io
import stat
import zipfile
import zlib
from collections.abc import Callable, Mapping
from pathlib import PurePosixPath

from services.agent.transfer.package import FileRefused

MAX_UPLOAD_BYTES = 32 * 1024 * 1024
MAX_ENTRIES = 2_000
MAX_UNPACKED_BYTES = 96 * 1024 * 1024
MAX_ENTRY_BYTES = 48 * 1024 * 1024
#: How much larger than its packed size an entry may unpack to, for an entry past
#: :data:`RATIO_FROM_BYTES`. Chats and skills pack to about a fifth of their size.
MAX_RATIO = 100
RATIO_FROM_BYTES = 1024 * 1024
ZIP_MAGIC = b"PK\x03\x04"
_PACKER_LEFTOVERS = ("__MACOSX/",)
_PACKER_FILES = frozenset({".DS_Store", "Thumbs.db", "desktop.ini"})

DAMAGED = (
    "The zip is damaged, encrypted or packed in a way OpenAlgo does not read. "
    "Make it again from the original, without a password."
)


def is_zip(data: bytes) -> bool:
    return data.startswith(ZIP_MAGIC)


def checked_path(raw: str) -> str:
    """``raw`` as a relative POSIX path inside the archive.

    Raises:
        FileRefused: The path could point outside the archive.
    """
    text = raw.replace("\\", "/")
    path = PurePosixPath(text)
    if (
        not text.strip()
        or text.startswith("/")
        or path.is_absolute()
        or ":" in text
        or "\x00" in text
        or ".." in path.parts
    ):
        raise FileRefused(
            f"The file holds a path that points outside it ({raw[:120]}), so nothing in it "
            "was imported. Use a file OpenAlgo or the assistant made."
        )
    return str(path)


def ignored(path: str) -> bool:
    """Whether ``path`` is what a packer adds beside the files, never part of them."""
    return path.startswith(_PACKER_LEFTOVERS) or PurePosixPath(path).name in _PACKER_FILES


def _too_large(size: int) -> FileRefused:
    return FileRefused(
        f"The file unpacks to {size:,} bytes; an import may unpack to at most "
        f"{MAX_UNPACKED_BYTES:,} bytes. Export again without the chats, or one bot at a time."
    )


def _entry_refusal(info: zipfile.ZipInfo) -> FileRefused | None:
    if stat.S_ISLNK(info.external_attr >> 16):
        return FileRefused(f"The file holds a link ({info.filename[:120]}), which is not allowed.")
    if info.file_size > MAX_ENTRY_BYTES:
        return FileRefused(
            f"{info.filename[:120]} unpacks to {info.file_size:,} bytes; one part of an import "
            f"may be at most {MAX_ENTRY_BYTES:,} bytes."
        )
    if info.file_size > RATIO_FROM_BYTES and info.file_size > MAX_RATIO * max(
        info.compress_size, 1
    ):
        return FileRefused(
            f"{info.filename[:120]} unpacks to more than {MAX_RATIO} times its packed size, "
            "as a file made to fill a disk does. Nothing was imported."
        )
    return None


def _entries(archive: zipfile.ZipFile) -> list[tuple[zipfile.ZipInfo, str]]:
    entries = [
        (info, checked_path(info.filename))
        for info in archive.infolist()
        if not info.is_dir() and not ignored(info.filename.replace("\\", "/"))
    ]
    if len(entries) > MAX_ENTRIES:
        raise FileRefused(
            f"The file holds {len(entries):,} parts; an import holds at most {MAX_ENTRIES:,}."
        )
    declared = sum(info.file_size for info, _path in entries)
    if declared > MAX_UNPACKED_BYTES:
        raise _too_large(declared)
    for info, _path in entries:
        refusal = _entry_refusal(info)
        if refusal is not None:
            raise refusal
    return entries


def _read(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    try:
        with archive.open(info) as handle:
            data = handle.read(MAX_ENTRY_BYTES + 1)
    except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError, NotImplementedError):
        raise FileRefused(DAMAGED) from None
    if len(data) > MAX_ENTRY_BYTES:
        raise FileRefused(DAMAGED)
    return data


def unpacked(data: bytes, wanted: Callable[[str], bool]) -> dict[str, bytes]:
    """The parts of a zip whose path ``wanted`` accepts, every cap checked.

    Every path is checked, read or not: one that could leave the archive
    refuses the whole file.

    Raises:
        FileRefused: The zip is not one, is damaged, breaks a cap or holds a bad path.
    """
    if len(data) > MAX_UPLOAD_BYTES:
        raise FileRefused(
            f"The file is {len(data):,} bytes; an import is at most {MAX_UPLOAD_BYTES:,} bytes."
        )
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, ValueError):
        raise FileRefused(DAMAGED) from None
    with archive:
        found: dict[str, bytes] = {}
        total = 0
        for info, path in _entries(archive):
            if not wanted(path):
                continue
            if path in found:
                raise FileRefused(f"The file holds {path[:120]} twice, so it was not imported.")
            raw = _read(archive, info)
            total += len(raw)
            if total > MAX_UNPACKED_BYTES:
                raise _too_large(total)
            found[path] = raw
        return found


def folder(files: Mapping[str, bytes]) -> dict[str, bytes]:
    """The files of a chosen folder by their relative paths, every cap checked.

    Raises:
        FileRefused: A path could leave the folder, or the files break a cap.
    """
    kept = {checked_path(path): raw for path, raw in files.items() if not ignored(path)}
    if len(kept) > MAX_ENTRIES:
        raise FileRefused(
            f"The folder holds {len(kept):,} files; an import holds at most {MAX_ENTRIES:,}."
        )
    total = sum(len(raw) for raw in kept.values())
    if total > MAX_UPLOAD_BYTES:
        raise FileRefused(
            f"The folder holds {total:,} bytes; an import is at most {MAX_UPLOAD_BYTES:,} bytes."
        )
    return kept
