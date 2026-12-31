"""Count the SQL statements a piece of work runs, and keep the slow ones.

The hook listens on every SQLAlchemy engine in the process, so work done on
another thread (an agent turn runs on one of its own) is counted too. A
statement is kept as its first characters only, never with its parameters,
which may hold a credential.
"""

from __future__ import annotations

import threading
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import event
from sqlalchemy.engine import Engine

STATEMENT_CHARS = 160


@dataclass(frozen=True)
class SlowQuery:
    scope: str
    ms: float
    statement: str


@dataclass
class QueryCounter:
    """Counts statements per scope while active; ``slow_ms`` marks the ones worth reading."""

    slow_ms: float = 50.0
    counts: Counter[str] = field(default_factory=Counter)
    slow: list[SlowQuery] = field(default_factory=list)
    _scope: str = "outside"
    _lock: Any = field(default_factory=threading.Lock)
    _starts: dict[int, float] = field(default_factory=dict)

    def _before(self, conn: Any, cursor: Any, statement: str, *_args: Any) -> None:
        with self._lock:
            self._starts[id(cursor)] = time.perf_counter()

    def _after(self, conn: Any, cursor: Any, statement: str, *_args: Any) -> None:
        with self._lock:
            started = self._starts.pop(id(cursor), None)
            self.counts[self._scope] += 1
            if started is None:
                return
            ms = (time.perf_counter() - started) * 1000.0
            if ms >= self.slow_ms:
                text = " ".join(statement.split())[:STATEMENT_CHARS]
                self.slow.append(SlowQuery(self._scope, round(ms, 2), text))

    def __enter__(self) -> QueryCounter:
        event.listen(Engine, "before_cursor_execute", self._before)
        event.listen(Engine, "after_cursor_execute", self._after)
        return self

    def __exit__(self, *_exc: object) -> None:
        event.remove(Engine, "before_cursor_execute", self._before)
        event.remove(Engine, "after_cursor_execute", self._after)

    @contextmanager
    def scope(self, label: str) -> Iterator[None]:
        """Count the statements run inside the block, on any thread, under ``label``."""
        with self._lock:
            previous, self._scope = self._scope, label
        try:
            yield
        finally:
            with self._lock:
                self._scope = previous

    def total(self, label: str) -> int:
        return self.counts.get(label, 0)
