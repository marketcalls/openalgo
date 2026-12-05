"""Whole NDJSON lines from a child's stdout, bounded in memory.

A line over :data:`MAX_LINE_BYTES` is dropped with one warning per reader, and
a child that writes more than ``output_cap`` bytes in all raises
:class:`OutputOverflow`. Nothing a child writes is logged: a line can carry an
email or a path.

Reads never block (:class:`~services.agent.engines.procs.PipeReader`), but the
callers poll in a loop, so a reader is used only from a real thread from
``utils.real_threading``, never from the eventlet hub.
"""

from __future__ import annotations

import json
from typing import Any

from services.agent.engines.procs import PipeReader
from utils.logging import get_logger

logger = get_logger(__name__)

MAX_LINE_BYTES = 1024 * 1024
READ_CHUNK = 64 * 1024


class OutputOverflow(Exception):
    """The child wrote more than the reader keeps."""


def decode_object(line: bytes) -> dict[str, Any] | None:
    """The line as a JSON object, or None for anything else."""
    try:
        message = json.loads(line)
    except (ValueError, RecursionError):
        return None
    return message if isinstance(message, dict) else None


class LineReader:
    """One child's output pipe, split into lines.

    Args:
        stream: The child's piped stdout.
        output_cap: Bytes the child may write in all.
    """

    def __init__(self, stream: Any, *, output_cap: int) -> None:
        self._reader = PipeReader(stream)
        self._pending = bytearray()
        self._read_total = 0
        self._output_cap = output_cap
        self._dropping_line = False
        self._warned_long_line = False

    @property
    def eof(self) -> bool:
        """The child closed the pipe. Lines already read may still be waiting."""
        return self._reader.eof

    def pull(self) -> bool:
        """Read what the pipe holds now. True when anything arrived.

        Raises:
            OutputOverflow: The child has now written more than ``output_cap``.
        """
        data = self._reader.read(READ_CHUNK)
        if not data:
            return False
        self._read_total += len(data)
        if self._read_total > self._output_cap:
            raise OutputOverflow(f"the child wrote more than {self._output_cap} bytes")
        self._pending += data
        return True

    def take(self) -> bytes | None:
        """The next whole line, ``b""`` for a dropped one, or None until more arrives."""
        end = self._pending.find(b"\n")
        if end < 0:
            if len(self._pending) > MAX_LINE_BYTES:
                self._pending.clear()
                self._dropping_line = True
                self._warn_long_line()
            return None
        line = bytes(self._pending[:end])
        del self._pending[: end + 1]
        if self._dropping_line or end > MAX_LINE_BYTES:
            self._dropping_line = False
            self._warn_long_line()
            return b""
        return line

    def _warn_long_line(self) -> None:
        if not self._warned_long_line:
            self._warned_long_line = True
            logger.warning(f"An engine wrote a line over {MAX_LINE_BYTES} bytes; it was dropped")
