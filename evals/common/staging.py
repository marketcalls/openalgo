"""Stage a read-through race deterministically: the reader's load answers, then waits while a writer lands.

A cache read that misses loads from its source and then fills the cache. A
writer that commits and invalidates between that load and that fill is the
race every cache must survive: the fill must not put back the value read
before the change. On a real server it is one interleaving in thousands;
staged, it is every run::

    with stage_call(auth_db, "get_auth_token_dbquery") as stage:
        stage.start(lambda: auth_db.get_auth_token("trader"))  # loads the old row, then waits
        auth_db.upsert_auth("trader", "new-token", "zerodha")   # commits and invalidates
        seen = stage.finish()                                    # the reader fills, or refuses to
    assert auth_db.get_auth_token("trader") == "new-token"

Only the reader's thread is staged, and only its first load: every other
thread, the writer included, reaches the real source.
"""

from __future__ import annotations

import inspect
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import contextmanager
from typing import Any

#: Query methods that run the statement and return rows, where a staged query holds.
TERMINAL_QUERY_METHODS: frozenset[str] = frozenset(
    {"first", "all", "one", "one_or_none", "scalar", "count", "get"}
)


class StagingError(RuntimeError):
    """The staged interleaving did not happen as written."""


class Stage:
    """One staged reader: started on a thread of its own, held after its first load until released."""

    def __init__(self, *, copy: Callable[[Any], Any] | None = None, timeout_s: float = 10.0):
        self.copy = copy
        self.timeout_s = timeout_s
        self.loaded = threading.Event()
        self._release = threading.Event()
        self._reader: int | None = None
        self._pool: ThreadPoolExecutor | None = None
        self._future: Future[Any] | None = None

    def is_reader(self) -> bool:
        return threading.get_ident() == self._reader

    def hold(self, value: Any) -> Any:
        """In the reader, the first time only: keep ``value`` (copied), signal, wait for release."""
        if not self.is_reader() or self.loaded.is_set():
            return value
        held = self.copy(value) if self.copy is not None else value
        self.loaded.set()
        if not self._release.wait(self.timeout_s):
            raise StagingError("the reader was never released")
        return held

    def start(self, read: Callable[[], Any]) -> None:
        """Run ``read`` on a new thread and return once its load has run.

        Raises:
            StagingError: The read finished or failed without reaching the
                staged load, as a read that answered from the cache does.
        """

        def reader() -> Any:
            self._reader = threading.get_ident()
            return read()

        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="staged-reader")
        self._future = self._pool.submit(reader)
        while not self.loaded.wait(0.01):
            if self._future.done():
                raise StagingError(f"the read never reached its staged load: {self._ended()}")

    def _ended(self) -> str:
        assert self._future is not None
        error = self._future.exception()
        return f"it raised {error!r}" if error else f"it returned {self._future.result()!r}"

    def finish(self) -> Any:
        """Release the reader, wait for it, and return what it returned (or raise what it raised)."""
        self._release.set()
        if self._future is None:
            raise StagingError("finish() before start()")
        try:
            return self._future.result(timeout=self.timeout_s)
        except FutureTimeout as error:
            raise StagingError("the reader did not finish after its release") from error

    def abandon(self) -> None:
        self._release.set()
        if self._pool is not None:
            self._pool.shutdown(wait=False)


@contextmanager
def stage_call(
    owner: Any, name: str, *, copy: Callable[[Any], Any] | None = None, timeout_s: float = 10.0
) -> Iterator[Stage]:
    """Stage the reader at ``owner.name``, a function (or any callable attribute) its read calls to load."""
    original = getattr(owner, name)
    stage = Stage(copy=copy, timeout_s=timeout_s)

    def staged(*args: Any, **kwargs: Any) -> Any:
        return stage.hold(original(*args, **kwargs))

    setattr(owner, name, staged)
    try:
        yield stage
    finally:
        setattr(owner, name, original)
        stage.abandon()


class _StagedChain:
    """A query in the staged reader: every step stays staged, and the statement holds once it ran."""

    def __init__(self, query: Any, stage: Stage):
        self._query = query
        self._stage = stage

    def __getattr__(self, name: str) -> Any:
        attribute = getattr(self._query, name)
        if not callable(attribute):
            return attribute

        def step(*args: Any, **kwargs: Any) -> Any:
            out = attribute(*args, **kwargs)
            if name in TERMINAL_QUERY_METHODS:
                return self._stage.hold(out)
            return _StagedChain(out, self._stage) if out.__class__ is self._query.__class__ else out

        return step


@contextmanager
def stage_query(
    model: type, *, copy: Callable[[Any], Any] | None = None, timeout_s: float = 10.0
) -> Iterator[Stage]:
    """Stage the reader at ``model.query`` (a scoped session's query property): it holds once its statement ran."""
    descriptor = inspect.getattr_static(model, "query")
    own = "query" in vars(model)
    stage = Stage(copy=copy, timeout_s=timeout_s)

    class StagedQueryProperty:
        def __get__(self, instance: Any, owner: type) -> Any:
            real = descriptor.__get__(instance, owner)
            return _StagedChain(real, stage) if stage.is_reader() else real

    type.__setattr__(model, "query", StagedQueryProperty())
    try:
        yield stage
    finally:
        if own:
            type.__setattr__(model, "query", descriptor)
        else:
            type.__delattr__(model, "query")
        stage.abandon()
