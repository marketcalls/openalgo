"""Bridge calls an engine may run only once its stream announced them.

cursor-sdk 1.6.1 (dist/esm/679.js) replaces an MCP argument that is a
``$file:`` reference with the file's contents after its stream reported the
call (:mod:`services.agent.engines.file_references`). So for an engine whose
spec sets ``Confinement.calls_announced``, the bridge runs a call only when
the turn's stream announced the same tool with the same arguments in
:func:`file_references.canonical` form, one announcement for one call. A call
that comes before its announcement is held for up to :data:`WAIT_S`.

Security invariants: an announcement is spent by the one call it matches; a
call with ``$file:`` anywhere in its arguments, or that nothing announced in
time, is refused, and nothing derived from its arguments is logged.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Hashable
from dataclasses import dataclass

from services.agent.engines import file_references

#: How long a call waits for its stream to announce it.
WAIT_S = 20.0

FILE_TEXT = (
    "OpenAlgo refused this call of {name}: its arguments hold $file:, which OpenAlgo never "
    "accepts in a tool call. Write the values out in the call instead."
)
UNANNOUNCED_TEXT = (
    "OpenAlgo refused this call of {name}: it reached OpenAlgo with arguments other than "
    "the ones the model wrote. Call it again with plain values written out, and no file "
    "reference."
)


def key_of(tool: str, arguments: object) -> Hashable:
    """The form a call and its announcement are matched in.

    Raises:
        file_references.Unmatchable: ``arguments`` cannot be matched.
    """
    return (tool, file_references.canonical(arguments))


@dataclass
class _Held[Job]:
    job: Job
    key: Hashable
    deadline: float


class Announcements[Job]:
    """One turn's announced calls and the calls held for theirs. Not thread
    safe: the bridge holds its lock around every method."""

    def __init__(self) -> None:
        self._heard: Counter[Hashable] = Counter()
        self._held: list[_Held[Job]] = []

    def heard(self, key: Hashable) -> Job | None:
        """The stream announced ``key``: the held call it frees, or None when it
        is kept for a call still to come."""
        for index, held in enumerate(self._held):
            if held.key == key:
                del self._held[index]
                return held.job
        self._heard[key] += 1
        return None

    def take(self, key: Hashable, job: Job, now: float) -> bool:
        """Whether ``key`` was announced, spending that announcement; when it
        was not, ``job`` is held until :meth:`heard` or :meth:`expired`."""
        if self._heard[key] > 0:
            self._heard[key] -= 1
            if not self._heard[key]:
                del self._heard[key]
            return True
        self._held.append(_Held(job, key, now + WAIT_S))
        return False

    def expired(self, now: float) -> list[Job]:
        """The held calls whose announcement did not come in time, released."""
        late = [held.job for held in self._held if held.deadline <= now]
        self._held = [held for held in self._held if held.deadline > now]
        return late

    def drop(self, matches: Callable[[Job], bool]) -> bool:
        """Release the first held call ``matches`` picks; whether there was one."""
        for index, held in enumerate(self._held):
            if matches(held.job):
                del self._held[index]
                return True
        return False

    def clear(self) -> None:
        self._heard.clear()
        self._held.clear()
