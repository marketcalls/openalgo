"""Where the agent's background runs wait for a free slot, and the slots they run in.

Every run the server starts on its own waits here: a routine's run of any
kind, a check-back, a fired watch's turn, a webhook's or an event's run, Run
now, and the safety Test of an engine just signed in or whose program changed. However OpenAlgo runs (eventlet, gthread or the development server),
no more than these run at once:

- :data:`MAX_AI_TURNS` AI turns, an API model's and an engine's together;
- of those, :data:`MAX_ENGINE_TURNS_PER_KIND` on any one engine and
  :data:`MAX_ENGINE_TURNS` on engines in all, which ``engines.run`` also holds
  each engine's processes to;
- :data:`MAX_CODE_RUNS` code runs and checks running their Python.

A trader's own chat takes none of these slots and never waits here: it keeps
the stream slots of ``blueprints.agent`` and the engine slots of
``engines.run``, which count only the trader's own turns.

The queue is the database. On each tick the clock reads what has come due
(``routines``, ``check_backs``, ``routine_calls``, ``engines.retest``) through
:func:`offer`, which starts it earliest first. What finds no free slot is left
as it is, still due, and offered again on the next tick, so a restart loses
none of it, and the compare-and-set claims that start a run still start each
one once. Only how long each has waited, where it stands, and what a check
that found something carries to the turn it wakes (:func:`handing_back`), is
kept in memory. A run that waits :data:`MAX_WAIT` for a slot, or whose
routine's next time comes while it waits, is recorded skipped with
:data:`WAITED_TOO_LONG`, never run late; an engine's safety Test keeps its
place instead. The Automations page is told (``events.routines_changed``) once
an offer when a routine's run began to wait, moved up in line or stopped
waiting, so its card shows where it stands. Starts are at least
:data:`START_SPACING` apart, so runs due in the same minute do not reach the
broker and the model in the same second.

A turn holds its slot until that turn ends, a turn waiting on the trader
included, and passes it to a turn that resumes it after approving its own
orders (``live_turns`` calls back here as a turn ends); a code run holds its
slot until its job ends. The bookkeeping is dict
arithmetic under one real lock, never held across I/O, so a greenlet never
waits on it for longer than that, and under eventlet the cap is logical: it
starts no thread of its own.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from services.agent import clock_bell, events, live_turns
from services.agent.unattended import TurnStart, TurnStarter
from utils import real_threading
from utils.logging import get_logger

logger = get_logger(__name__)

MAX_AI_TURNS = 2
MAX_ENGINE_TURNS_PER_KIND = 1
MAX_ENGINE_TURNS = 2
MAX_CODE_RUNS = 2
START_SPACING = timedelta(seconds=3)
MAX_WAIT = timedelta(minutes=10)

WAITED_TOO_LONG = "Skipped: it waited too long behind other runs."

ROUTINE = "routine"
RUN = "run"
CHECK_BACK = "check_back"
RETEST = "engine_retest"
SOURCES = frozenset({ROUTINE, RUN, CHECK_BACK, RETEST})


class Lane(StrEnum):
    """What a background run needs a slot for."""

    AI = "ai"
    CODE = "code"


@dataclass(frozen=True)
class Owner:
    """Whose run it is: the bot a new chat opens under, or the chat a turn answers in."""

    user_id: str
    bot_id: int | None = None
    conversation_id: int | None = None


#: The engine kind a background turn of an owner runs on, or None for an API model.
EngineOf = Callable[[Owner], str | None]


def _api_model(_owner: Owner) -> str | None:
    return None


@dataclass(frozen=True)
class Work:
    """One run that has come due, offered to the queue on a tick.

    Attributes:
        key: Names it from tick to tick while it waits: :func:`key` of its
            source and id.
        due: When it came due, naive UTC; the earliest starts first.
        lane: The slot it needs.
        owner: Whose it is, for the engine its turn runs on.
        start: Claims it and starts it holding the slot; whether it started.
            A turn holds the slot through :meth:`Slot.starter`, a code run
            through :meth:`Slot.keep`; otherwise the slot is freed on return.
        skip: Records it as not run at the due time given, with the reason.
        routine_id: Its routine, for the Automations page.
        newer_due_replaces: A newer due time under the same key is another
            run, which replaces the one that waited, as a scheduled
            routine's next time does; otherwise it is the same run put off,
            as a check-back is while its chat answers, and waits afresh.
        engine: The engine its turn runs on when that is not its owner's
            bot's, as an engine's safety Test.
        goes_stale: Whether it is skipped once it has waited :data:`MAX_WAIT`;
            an engine's safety Test is not, as nothing it does depends on
            when it runs and the engine answers no chat until it has.
        held: It may not start yet though it is still due, as a call's run
            whose routine's previous run still answers: it keeps its place
            and what it carries, and needs no slot meanwhile.
    """

    key: str
    due: datetime
    lane: Lane
    owner: Owner
    start: Callable[[Slot], bool]
    skip: Callable[[datetime, str], None]
    routine_id: int | None = None
    newer_due_replaces: bool = False
    engine: str | None = None
    goes_stale: bool = True
    held: bool = False


def key(source: str, ident: int | str) -> str:
    """The key of a routine's scheduled time, a waiting run, a check-back or an engine's Test."""
    return f"{source}:{ident}"


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


class Slot:
    """One background run's place among the running ones."""

    def __init__(self, lane: Lane, engine: str | None) -> None:
        self.lane = lane
        self.engine = engine
        self._released = False
        self._kept = False
        self._turn: live_turns.LiveTurn | None = None

    @property
    def turn(self) -> live_turns.LiveTurn | None:
        """The background turn that holds the slot until it ends."""
        return self._turn

    def pass_to(self, turn: live_turns.LiveTurn) -> None:
        """Hold the slot for ``turn`` from now on, the turn that resumes the one it held it for.
        Under ``_lock``."""
        self._turn = turn

    def keep(self) -> None:
        """Hold the slot past the start, until :meth:`release`, as a code run's job does."""
        with _lock:
            self._kept = True

    def starter(self, start_turn: TurnStarter) -> TurnStarter:
        """``start_turn``, whose turn holds this slot until it ends."""

        def start(
            user_id: str, conversation_id: int, message: str, options: dict, origin: str
        ) -> TurnStart:
            outcome = start_turn(user_id, conversation_id, message, options, origin)
            if outcome.started:
                self._follow(conversation_id, user_id)
            return outcome

        return start

    def _follow(self, conversation_id: int, user_id: str) -> None:
        """Hold the slot until the background turn the start registered ends; one slot a turn."""
        _listen_for_turn_ends()
        turn = live_turns.following(conversation_id, user_id)
        with _lock:
            if self._released:
                return
            self._kept = True
            holds = (
                turn is not None
                and turn.background
                and not turn.finished
                and all(slot.turn is not turn for slot in _state.running.values())
            )
            if holds:
                self._turn = turn
        if not holds:
            self.release()

    def done_starting(self) -> None:
        """Free the slot unless the start left a turn or a job holding it."""
        with _lock:
            kept = self._kept
        if not kept:
            self.release()

    def release(self) -> None:
        """Free the slot, waking the clock for a run that waits. Only the first call counts."""
        with _lock:
            if self._released:
                return
            self._released = True
            _state.running.pop(id(self), None)
            wake = self._kept and bool(_state.waiting)
        if wake:
            clock_bell.ring()


class _Waits(StrEnum):
    SLOT = "slot"
    SPACING = "spacing"
    HELD = "held"


@dataclass
class _Waiting:
    """A run waiting, and for what.

    ``noted`` orders it against the reads of an offer: the count of notes when
    it was last known due, or None while it is being given back
    (:func:`handing_back`). An offer drops it as no longer due only when it
    was noted before that offer read what is due.
    """

    due: datetime
    since: datetime
    lane: Lane
    routine_id: int | None
    waits: _Waits = _Waits.SLOT
    carried: object | None = None
    noted: int | None = 0


@dataclass
class _State:
    running: dict[int, Slot] = field(default_factory=dict)
    waiting: dict[str, _Waiting] = field(default_factory=dict)
    last_start: datetime | None = None
    told_full: bool = False
    listening: bool = False
    engine_of: EngineOf = _api_model
    notes: int = 0
    offering: int = 0


_lock = real_threading.Lock()
_state = _State()


def resolve_engines_with(engine_of: EngineOf) -> None:
    """Read which engine a background turn runs on with ``engine_of``, from now on."""
    with _lock:
        _state.engine_of = engine_of


def _engine(owner: Owner) -> str | None:
    with _lock:
        engine_of = _state.engine_of
    try:
        return engine_of(owner)
    except Exception:
        logger.exception("Could not read which model a background run of %s uses", owner.user_id)
        return None


def _room(lane: Lane, engine: str | None) -> bool:
    """Whether a slot of ``lane``, on ``engine`` when given, is free. Under ``_lock``."""
    slots = _state.running.values()
    if lane is Lane.CODE:
        return sum(slot.lane is Lane.CODE for slot in slots) < MAX_CODE_RUNS
    turns = [slot for slot in slots if slot.lane is Lane.AI]
    if len(turns) >= MAX_AI_TURNS:
        return False
    if engine is None:
        return True
    engines = [slot.engine for slot in turns if slot.engine is not None]
    return len(engines) < MAX_ENGINE_TURNS and engines.count(engine) < MAX_ENGINE_TURNS_PER_KIND


def _lane_has_room(lane: Lane) -> bool:
    with _lock:
        return _room(lane, None)


def _take(lane: Lane, owner: Owner, engine: str | None = None) -> Slot | None:
    """A slot of ``lane`` for ``owner``'s run, on ``engine`` when given, or None when none is free.

    Without ``engine``, the owner's is read outside the lock, only when the
    lane has room, and the room is checked again with it under the lock that
    takes the slot.
    """
    if engine is None and lane is Lane.AI and _lane_has_room(lane):
        engine = _engine(owner)
    with _lock:
        if not _room(lane, engine):
            return None
        slot = Slot(lane, engine)
        _state.running[id(slot)] = slot
        return slot


def claim(lane: Lane, owner: Owner, engine: str | None = None) -> Slot | None:
    """A slot for a run started outside the clock's order, as Run now's; None when none is free.

    The caller calls :meth:`Slot.done_starting` once it has tried to start.
    """
    slot = _take(lane, owner, engine)
    if slot is not None:
        now = _utcnow()
        with _lock:
            _state.last_start = now
    return slot


def full_sentence(lane: Lane) -> str:
    """Why Run now did not start, and what to do."""
    if lane is Lane.CODE:
        return (
            f"{MAX_CODE_RUNS} routines are already running their code. "
            "Run it again when one finishes."
        )
    return f"{MAX_AI_TURNS} background runs are already answering. Run it again when one finishes."


@dataclass
class Place:
    """A started run's place in line while it is given back; see :func:`handing_back`."""

    kept: bool = True


@contextmanager
def handing_back(
    work_key: str,
    due: datetime,
    lane: Lane,
    routine_id: int | None,
    now: datetime,
    carried: object | None = None,
) -> Iterator[Place]:
    """Keep a started run's place in line while the block gives it back to be due again, with
    ``carried`` for its next start, as a check that found something waits for an AI slot.

    The place is there before the run is due again, so an offer that reads it
    due finds ``carried`` (:func:`carried`); and it is noted only once the block
    ends, so an offer that read before then keeps it rather than drop it as no
    longer due. It waits for a slot of ``lane`` from ``now``, or from when it
    began to wait for ``due``. The block sets :attr:`Place.kept` false when the
    run started after all.
    """
    place = Place()
    with _lock:
        lines = _lines()
        before = _state.waiting.get(work_key)
        since = before.since if before is not None and before.due == due else now
        waiting = _Waiting(due, since, lane, routine_id, carried=carried, noted=None)
        _state.waiting[work_key] = waiting
    try:
        yield place
    finally:
        with _lock:
            if _state.waiting.get(work_key) is waiting:
                if place.kept:
                    _state.notes += 1
                    waiting.noted = _state.notes
                else:
                    del _state.waiting[work_key]
            tell = _state.offering == 0 and _lines() != lines
        if tell:
            events.routines_changed()


def carried(work_key: str, due: datetime) -> object | None:
    """What a run waiting for ``due`` carries to its start (:func:`handing_back`), or None."""
    with _lock:
        waiting = _state.waiting.get(work_key)
        return waiting.carried if waiting is not None and waiting.due == due else None


def _spaced(now: datetime) -> bool:
    """Whether the last start was too recent for another. Under ``_lock``.

    A clock set back makes the last start look ahead of now, which lets the
    next one start rather than wait for the clock to catch up.
    """
    last = _state.last_start
    return last is not None and last <= now < last + START_SPACING


def _skip(work: Work, due: datetime) -> None:
    try:
        work.skip(due, WAITED_TOO_LONG)
    except Exception:
        logger.exception("Could not record that %s waited too long", work.key)


def _waited_since(work: Work) -> datetime | None:
    """When ``work`` began to wait, after recording a time its routine has passed by.

    A due time that moved starts a wait of its own; the time that waited is
    recorded skipped when the newer one replaces it.
    """
    with _lock:
        waiting = _state.waiting.get(work.key)
        moved = waiting is not None and waiting.due != work.due
        if moved:
            del _state.waiting[work.key]
    if waiting is None:
        return None
    if moved:
        if work.newer_due_replaces:
            _skip(work, waiting.due)
        return None
    return waiting.since


def _attempt(work: Work, now: datetime) -> bool | None:
    """Start ``work`` in a free slot: whether it started, or None when no slot was free."""
    slot = _take(work.lane, work.owner, work.engine)
    if slot is None:
        return None
    with _lock:
        waited = _state.waiting.get(work.key)
    started = False
    try:
        started = work.start(slot)
    except Exception:
        logger.exception("Could not start the background run %s", work.key)
    finally:
        if started:
            slot.done_starting()
        else:
            slot.release()
    if started:
        with _lock:
            _state.last_start = now
            if _state.waiting.get(work.key) is waited:
                _state.waiting.pop(work.key, None)
    return started


@dataclass
class _Left:
    """What one offer left waiting, by what each waits for."""

    waits: dict[str, _Waits] = field(default_factory=dict)
    works: list[Work] = field(default_factory=list)

    def add(self, work: Work, waits: _Waits) -> None:
        self.works.append(work)
        self.waits[work.key] = waits


def offer(
    read_due: Callable[[], Iterable[Work]], now: datetime, sources: Collection[str] = SOURCES
) -> int:
    """Read what ``sources`` have due with ``read_due``, and start what the slots have room for,
    earliest first; how many started.

    A run of ``sources`` the read did not find is no longer due and stops
    waiting, unless it was given back to wait after the read began
    (:func:`handing_back`). The Automations page is told once when a
    routine's place in line changed.
    """
    _reap()
    with _lock:
        read_at = _state.notes
        _state.offering += 1
        lines = _lines()
    try:
        return _start_due(list(read_due()), now, sources, read_at)
    finally:
        with _lock:
            _state.offering -= 1
            moved = _lines() != lines
        if moved:
            events.routines_changed()


def _start_due(works: list[Work], now: datetime, sources: Collection[str], read_at: int) -> int:
    started = 0
    left = _Left()
    offered: set[str] = set()
    for work in sorted(works, key=lambda work: (work.due, work.key)):
        offered.add(work.key)
        since = _waited_since(work)
        if work.goes_stale and since is not None and now - since >= MAX_WAIT:
            with _lock:
                _state.waiting.pop(work.key, None)
            _skip(work, work.due)
            continue
        if work.held:
            left.add(work, _Waits.HELD)
            continue
        with _lock:
            spaced = _spaced(now)
            full = not _room(work.lane, work.engine)
        if spaced:
            left.add(work, _Waits.SLOT if full else _Waits.SPACING)
            continue
        outcome = _attempt(work, now)
        if outcome is None:
            left.add(work, _Waits.SLOT)
        elif outcome:
            started += 1
    _keep_waiting(left, now, offered, sources, read_at)
    return started


def _keep_waiting(
    left: _Left, now: datetime, offered: set[str], sources: Collection[str], read_at: int
) -> None:
    """Note each run left waiting, and drop what is no longer due."""
    with _lock:
        gone = [
            work_key
            for work_key, waiting in _state.waiting.items()
            if work_key.partition(":")[0] in sources
            and work_key not in offered
            and waiting.noted is not None
            and waiting.noted <= read_at
        ]
        for work_key in gone:
            del _state.waiting[work_key]
        for work in left.works:
            before = _state.waiting.get(work.key)
            _state.waiting[work.key] = _Waiting(
                work.due,
                before.since if before is not None else now,
                work.lane,
                work.routine_id,
                left.waits[work.key],
                before.carried if before is not None else None,
                read_at,
            )
        for_slot = sum(waiting.waits is _Waits.SLOT for waiting in _state.waiting.values())
        tell = for_slot > 0 and not _state.told_full
        _state.told_full = for_slot > 0
        running = _counts()
    if tell:
        logger.info(
            "Background runs are at their limit: %s AI turns and %s code runs running, "
            "%s more waiting for a free slot",
            running["ai"],
            running["code"],
            for_slot,
        )


def wait_seconds(now: datetime, longest: float) -> float:
    """How long the clock may sleep: less than ``longest`` when a run waits only for the spacing."""
    with _lock:
        last = _state.last_start
        spacing_only = any(waiting.waits is _Waits.SPACING for waiting in _state.waiting.values())
    if last is None or not spacing_only:
        return longest
    return min(longest, max((last + START_SPACING - now).total_seconds(), 0.0))


def _reap() -> None:
    """Settle the slots of turns that ended without the call from ``live_turns``."""
    with _lock:
        ended = [
            slot.turn
            for slot in _state.running.values()
            if slot.turn is not None and slot.turn.finished
        ]
    for turn in ended:
        _turn_ended(turn)


def _turn_ended(turn: live_turns.LiveTurn) -> None:
    """Free the slot ``turn`` held, or pass it on to the background turn that resumes it.

    A turn that resumes it, as after approving its own orders, begins in the
    same chat before it ends and holds no slot of its own; any other turn
    there holds its own, so this one's is freed.
    """
    after = live_turns.following(turn.conversation_id, turn.user_id)
    with _lock:
        held = [slot for slot in _state.running.values() if slot.turn is turn]
        resumed = (
            after is not None
            and after is not turn
            and after.background
            and not after.finished
            and all(slot.turn is not after for slot in _state.running.values())
        )
        if held and resumed and after is not None:
            held.pop().pass_to(after)
    for slot in held:
        slot.release()


def _listen_for_turn_ends() -> None:
    with _lock:
        if _state.listening:
            return
        _state.listening = True
    live_turns.on_finish(_turn_ended)


def _counts() -> dict[str, Any]:
    """Running slots by kind. Under ``_lock``."""
    slots = list(_state.running.values())
    engines: dict[str, int] = {}
    for slot in slots:
        if slot.engine is not None:
            engines[slot.engine] = engines.get(slot.engine, 0) + 1
    return {
        "ai": sum(slot.lane is Lane.AI for slot in slots),
        "engines": engines,
        "code": sum(slot.lane is Lane.CODE for slot in slots),
    }


def status() -> dict[str, Any]:
    """Running and waiting counts by kind, with the caps, for diagnostics."""
    with _lock:
        running = _counts()
        queued = {
            str(lane): sum(
                waiting.lane is lane and waiting.waits is not _Waits.HELD
                for waiting in _state.waiting.values()
            )
            for lane in Lane
        }
    return {
        "running": running,
        "queued": queued,
        "caps": {
            "ai": MAX_AI_TURNS,
            "engine_per_kind": MAX_ENGINE_TURNS_PER_KIND,
            "engines": MAX_ENGINE_TURNS,
            "code": MAX_CODE_RUNS,
        },
    }


def _lines() -> dict[int, int]:
    """How many runs wait ahead, in its lane, of each routine's earliest run waiting for a
    slot. A run waiting only for the spacing between starts, held, or being given back has
    no place in line. Under ``_lock``."""
    earliest: dict[int, tuple[datetime, int]] = {}
    for lane in Lane:
        line = sorted(
            (
                (work_key, waiting)
                for work_key, waiting in _state.waiting.items()
                if waiting.lane is lane
                and waiting.waits is _Waits.SLOT
                and waiting.noted is not None
            ),
            key=lambda entry: (entry[1].due, entry[0]),
        )
        for ahead, (_key, waiting) in enumerate(line):
            routine_id = waiting.routine_id
            if routine_id is None:
                continue
            known = earliest.get(routine_id)
            if known is None or waiting.due < known[0]:
                earliest[routine_id] = (waiting.due, ahead)
    return {routine_id: ahead for routine_id, (_due, ahead) in earliest.items()}


def waiting_line(routine_id: int) -> dict[str, Any] | None:
    """Where a routine's run waits for a slot, for its card; None when none waits."""
    with _lock:
        ahead = _lines().get(routine_id)
    if ahead is None:
        return None
    return {"ahead": ahead, "line": f"Waiting for a free slot ({ahead} ahead)"}


def _reset_for_tests() -> None:
    with _lock:
        vars(_state).update(vars(_State(listening=_state.listening)))
