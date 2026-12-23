"""Bridge answers shaped for an engine that takes only so much of one answer.

An engine whose spec sets ``Confinement.answer_bytes`` gets every answer in
parts of at most that many UTF-8 bytes, each numbered, split where a Markdown
heading starts when it can, else between paragraphs, then lines, then
characters. Calling the same tool again with the same arguments answers the
next part without running the tool again. Every answer also has its local
paths replaced (:func:`without_local_paths`), and a call repeated after it
failed is told to change something (:data:`REPEATED_FAILURE`).
"""

from __future__ import annotations

import os
import re
import tempfile
from collections.abc import Hashable, Iterable
from pathlib import Path

#: Room each part keeps for the lines that number it.
FRAME_BYTES = 400
LOCAL_PATH = "<local path>"
PROJECT_ROOT = Path(__file__).resolve().parents[3]
REPEATED_FAILURE = (
    "This call is the same as one that just failed, so it fails the same way. Change its "
    "arguments as the message above says, or use another tool."
)

#: One path character, or a space when a later separator shows the path goes on.
_GOES_ON = r"""(?:[^\s"'<>|*?`:]|[ ](?=[^\s"'<>|*?`:\\/]*[\\/]))"""
_WINDOWS_PATH = re.compile(rf"(?<![\w/])(?:[A-Za-z]:[\\/]|\\\\[^\\\s]+\\){_GOES_ON}*")
_POSIX_PATH = re.compile(
    r"(?<![\w:/.])/(?:home|Users|root|tmp|private|var|opt|srv|mnt|media|app|etc|proc|run|usr)"
    rf"(?:/{_GOES_ON}*)?"
)
_HEADING = re.compile(r"(?m)^(?=#{1,6} )")


def _roots() -> list[str]:
    found = {str(Path.home()), tempfile.gettempdir(), os.getcwd(), str(PROJECT_ROOT)}
    return sorted((root for root in found if len(root) > 3), key=len, reverse=True)


def without_local_paths(text: str, roots: Iterable[str] | None = None) -> str:
    """``text`` with every absolute local path replaced by :data:`LOCAL_PATH`."""
    for root in _roots() if roots is None else roots:
        for spelled in {root, root.replace("\\", "/"), root.replace("/", "\\")}:
            text = text.replace(spelled, LOCAL_PATH)
    text = _WINDOWS_PATH.sub(LOCAL_PATH, text)
    return _POSIX_PATH.sub(LOCAL_PATH, text)


def _size(text: str) -> int:
    return len(text.encode("utf-8"))


_SEPARATORS = ("heading", "\n\n", "\n")


def _pieces(text: str, separator: str) -> list[str]:
    """``text`` split before each heading or after each ``separator``, so the
    pieces join back to ``text``."""
    if separator == "heading":
        return [piece for piece in _HEADING.split(text) if piece]
    pieces = [piece + separator for piece in text.split(separator)]
    pieces[-1] = pieces[-1][: -len(separator)]
    return [piece for piece in pieces if piece]


class _Packer:
    """Fills parts of at most ``budget`` bytes in order: a piece that fits in a
    part of its own but not in the current one starts the next part; a piece
    too large for any part is broken at the next finer separator."""

    def __init__(self, budget: int) -> None:
        self.budget = budget
        self.parts: list[str] = []
        self.current = ""

    def add(self, text: str, depth: int = 0) -> None:
        room = self.budget - _size(self.current)
        if _size(text) <= room:
            self.current += text
            return
        if _size(text) <= self.budget:
            self._flush()
            self.current = text
            return
        while depth < len(_SEPARATORS):
            pieces = _pieces(text, _SEPARATORS[depth])
            depth += 1
            if len(pieces) > 1:
                for piece in pieces:
                    self.add(piece, depth)
                return
        self._characters(text)

    def _characters(self, text: str) -> None:
        used = _size(self.current)
        piece = [self.current]
        for char in text:
            width = _size(char)
            if used + width > self.budget:
                self.current = "".join(piece)
                self._flush()
                piece, used = [], 0
            piece.append(char)
            used += width
        self.current = "".join(piece)

    def _flush(self) -> None:
        if self.current:
            self.parts.append(self.current)
        self.current = ""

    def done(self) -> list[str]:
        self._flush()
        return self.parts


#: One labelled block of data (:func:`services.agent.prompts.wrap_untrusted`):
#: its opening tag, its body and its closing tag.
_LABELLED = re.compile(r"\A(<([A-Za-z_][A-Za-z0-9_]*)(?: [^>\n]*)?>\n)(.*)(\n</\2>)\Z", re.DOTALL)


def _packed(text: str, budget: int) -> list[str]:
    packer = _Packer(max(budget, 1))
    packer.add(text)
    return packer.done()


def split(text: str, limit: int) -> list[str]:
    """``text`` in parts that each fit in ``limit`` bytes once numbered. A
    labelled block of data is split inside, and every part carries its opening
    and closing tags, so that part 2 of a web page still reads as third-party."""
    if _size(text) <= limit:
        return [text]
    labelled = _LABELLED.match(text)
    if labelled is not None:
        opening, body, closing = labelled.group(1), labelled.group(3), labelled.group(4)
        budget = limit - FRAME_BYTES - _size(opening) - _size(closing)
        if budget > 0:
            return [opening + part + closing for part in _packed(body, budget)]
    return _packed(text, limit - FRAME_BYTES)


def framed(tool: str, parts: list[str], index: int) -> str:
    """Part ``index`` (from 0) of ``tool``'s answer, numbered and telling how to
    get the next one."""
    total = len(parts)
    if total == 1:
        return parts[0]
    head = f"[Part {index + 1} of {total} of the answer of {tool}.]\n\n"
    if index + 1 < total:
        tail = (
            f"\n\n[Call {tool} again with exactly the same arguments for part {index + 2} of "
            f"{total}.]"
        )
    else:
        tail = f"\n\n[That was the last part, {total} of {total}.]"
    return head + parts[index] + tail


class Parts:
    """One turn's answers still being sent in parts, by call. Not thread safe:
    the bridge holds its lock around every method."""

    def __init__(self, limit: int) -> None:
        self.limit = limit
        self._pending: dict[Hashable, tuple[list[str], int]] = {}
        self._failed: set[Hashable] = set()

    def next_part(self, tool: str, key: Hashable) -> str | None:
        """The next part of the answer ``key`` is being sent in, or None."""
        pending = self._pending.get(key)
        if pending is None:
            return None
        parts, index = pending
        if index + 1 >= len(parts):
            del self._pending[key]
        else:
            self._pending[key] = (parts, index + 1)
        return framed(tool, parts, index)

    def first(self, tool: str, key: Hashable, text: str) -> str:
        """The first part of a fresh answer, the rest kept for the calls to come."""
        parts = split(text, self.limit)
        if len(parts) > 1:
            self._pending[key] = (parts, 1)
        return framed(tool, parts, 0)

    def failed(self, key: Hashable, text: str) -> str:
        """An error answer, told to change course when the same call failed before."""
        if key in self._failed:
            return f"{text}\n\n{REPEATED_FAILURE}"
        self._failed.add(key)
        return text

    def succeeded(self, key: Hashable) -> None:
        self._failed.discard(key)
