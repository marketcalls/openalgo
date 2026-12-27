"""A clock moved forward for some modules only, for a case about something that lapses.

The suite cannot wait ten minutes for a broker login to lapse. Each module
that decides a lapse reads ``datetime`` from its own namespace, so a case
replaces that name, for the modules it names and for the length of a block,
with a ``datetime`` whose ``now`` and ``utcnow`` read later. Nothing else in
the process sees the change.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta, tzinfo
from types import ModuleType


def later_datetime(shift: timedelta) -> type[datetime]:
    """A ``datetime`` class whose clock reads ``shift`` ahead."""

    class Later(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> datetime:  # type: ignore[override]  # a plain datetime, moved
            return datetime.now(tz) + shift

        @classmethod
        def utcnow(cls) -> datetime:  # type: ignore[override]  # as above
            return datetime.now(UTC).replace(tzinfo=None) + shift

    return Later


@contextmanager
def moved(minutes: float, *modules: ModuleType) -> Iterator[None]:
    """For the block, ``modules`` read a clock ``minutes`` ahead of the real one."""
    later = later_datetime(timedelta(minutes=minutes))
    saved = [(module, module.datetime) for module in modules]
    for module, _ in saved:
        module.datetime = later  # type: ignore[attr-defined]  # each module imported the name itself
    try:
        yield
    finally:
        for module, original in saved:
            module.datetime = original  # type: ignore[attr-defined]  # as above
