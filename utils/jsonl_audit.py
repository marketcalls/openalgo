"""A bounded, append-only JSON Lines audit file.

The same shape as ``log/mcp.jsonl`` (``blueprints/mcp_http.py``, which is not
changed): one JSON object per line, and once the file passes ``trim_bytes`` a
write keeps only the last ``max_lines`` lines, written to a temporary file
beside the log and moved over it, so a crash mid-trim leaves the old log whole.
Windows refuses to replace a file another process has open, and there the log
is rewritten in place.

One lock per file, shared by every instance that names it: under the gthread
worker file I/O releases the GIL, so an append landing between a trim's read
and its rewrite would be lost. A plain ``threading.Lock``, as ``mcp.jsonl``'s
is: only the Flask process writes these files, and under eventlet the blocking
file I/O never yields, so it is never contended there.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from datetime import UTC, datetime, timezone
from pathlib import Path

from utils.logging import get_logger

logger = get_logger(__name__)

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock_for(path: Path) -> threading.Lock:
    key = str(path.resolve())
    with _locks_guard:
        lock = _locks.get(key)
        if lock is None:
            lock = _locks[key] = threading.Lock()
        return lock


class BoundedJsonlLog:
    """Append JSON objects to a file that never grows past ``max_lines`` for long."""

    def __init__(self, path: Path, *, max_lines: int = 5000, trim_bytes: int = 2_000_000) -> None:
        self.path = Path(path)
        self.max_lines = max_lines
        self.trim_bytes = trim_bytes
        self._lock = _lock_for(self.path)

    def append(self, entry: dict) -> None:
        """Write one line with ``ts`` added. Best effort: logs a failure, never raises."""
        try:
            record = {"ts": datetime.now(UTC).isoformat(timespec="seconds")}
            record.update(entry)
            line = json.dumps(record, default=str) + "\n"
            with self._lock:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8") as f:
                    f.write(line)
                self._trim_locked()
        except Exception:
            logger.exception(f"Could not write the audit entry to {self.path.name}")

    def _trim_locked(self) -> None:
        try:
            if self.path.stat().st_size <= self.trim_bytes:
                return
            lines = self.path.read_text(encoding="utf-8").splitlines()
            if len(lines) <= self.max_lines:
                return
            kept = "\n".join(lines[-self.max_lines :]) + "\n"
            fd, tmp_name = tempfile.mkstemp(
                dir=str(self.path.parent), prefix=f".{self.path.stem}-", suffix=".tmp"
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as tmp:
                    tmp.write(kept)
                try:
                    os.replace(tmp_name, self.path)
                except PermissionError:
                    self.path.write_text(kept, encoding="utf-8")
            finally:
                if os.path.exists(tmp_name):
                    os.unlink(tmp_name)
        except OSError:
            pass


__all__ = ["BoundedJsonlLog"]
