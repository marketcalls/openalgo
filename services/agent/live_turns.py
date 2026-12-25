"""Turns that outlive the page that asked them.

A chat turn is drained by the server, not by the response that asked for it.
The SSE text that ``stream.py`` produces is read by a drive started here, which
keeps every ``data:`` frame on the turn's tape and runs the recorder to the
end, so the answer is stored whether or not anybody is still watching. A
response is a follower of the tape: it replays the frames after a position and
then follows the live ones, so a page that reloads, or comes back to a chat,
asks for the turn again from frame zero and draws the whole answer.

Which world the drive runs in
-----------------------------

Under gunicorn's eventlet worker the drive is a **greenlet**. The pump it reads
from polls a real queue with ``time.sleep``, which eventlet has patched into a
hub switch, and a hub switch on a real thread is the ``Cannot switch to a
different thread`` wedge ``stream.py`` explains. Everywhere else (gthread, the
dev server) it is a daemon **thread**, and the pump's sleep is a real one.

Either way the tape's lock is real and is never held across a yield: under
eventlet only greenlets touch it and none can be switched out inside it, and
under gthread it is an ordinary short critical section between threads.

What a follower is not
----------------------

A follower's position is a count of ``data:`` frames, not an SSE event id: the
page's frame reader already counts what it applied, and a heartbeat carries
nothing to resume from. A follower going away stops nothing on the chat
surface. On the other surfaces the turn is cancelled once its last follower
leaves, as it always was, because a chart panel or a voice session that is
gone has nobody to come back to it.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from services.agent import events
from services.agent.frames import Done, DoneReason, Error, ErrorKind, heartbeat, sse
from utils import real_threading
from utils.db_sessions import remove_all_scoped_sessions
from utils.keyed_locks import KeyedLocks
from utils.logging import get_logger
from utils.runtime import spawn_background

logger = get_logger(__name__)

#: How long a finished turn's tape stays readable, for a page that asked again
#: just as it ended.
FINISHED_KEPT_SECONDS = 120.0

#: The most a tape keeps. A turn past it goes on and is stored as usual, but no
#: follower can be given the whole answer any more, so each is told to wait for
#: the stored one.
MAX_TAPE_BYTES = 32 * 1024 * 1024

#: How often an idle follower looks at the tape again.
FOLLOW_POLL_SECONDS = 0.02

#: A comment line goes out after this long without a frame, so a proxy keeps
#: the connection open while a model thinks.
FOLLOW_HEARTBEAT_SECONDS = 15.0

#: A follower yields to the hub after this many frames of a burst.
YIELD_EVERY_FRAMES = 32

#: What a follower says when the tape no longer holds the frames it needs.
TAPE_FULL_MESSAGE = (
    "This answer is too long to show again while it runs. It appears in the chat when it finishes."
)


#: The frames whose ids a turn keeps track of.
_START = "start"
_REQUEST = "engine_request"
_REQUEST_RESOLVED = "engine_request_resolved"
_QUESTION = "question"
_CONFIRM = "confirm"


def _frame_of(chunk: str, kinds: tuple[str, ...]) -> dict[str, Any] | None:
    """The frame in ``chunk`` when it is one of ``kinds``, else None, cheaply."""
    if not any(f'"{kind}"' in chunk for kind in kinds):
        return None
    try:
        frame = json.loads(chunk[len("data: ") :])
    except ValueError:
        return None
    return frame if isinstance(frame, dict) and frame.get("type") in kinds else None


@dataclass
class LiveTurn:
    """One running turn's tape, and who is following it.

    Attributes:
        conversation_id: The conversation the turn answers in.
        user_id: The owner; only they can follow it.
        keep_unwatched: Whether the turn goes on with nobody following.
        waits_unwatched: Whether it also goes on, with nobody following, while
            a request waits on the trader: a turn the server started, whose
            requests the trader answers from the Inbox until they expire.
        cancel: Stops the run at once, given its run id once known. Called
            when the turn is abandoned, so a run waiting on the trader does not
            wait for the pump's next heartbeat to find out.
        background: Whether the server started it on its own, as a routine's
            run or a check-back, rather than for the trader's words. The
            Automations page is told each time one begins or stops waiting
            on the trader (:attr:`waits_on_trader`).
    """

    conversation_id: int
    user_id: str
    keep_unwatched: bool
    cancel: Callable[[str | None], None] | None = None
    waits_unwatched: bool = False
    background: bool = False
    run_id: str | None = field(default=None, init=False)
    _frames: list[str] = field(default_factory=list, init=False)
    _size: int = field(default=0, init=False)
    _overflowed: bool = field(default=False, init=False)
    _finished_at: float | None = field(default=None, init=False)
    _followers: int = field(default=0, init=False)
    _waiting: set[str] = field(default_factory=set, init=False)
    _answered: bool = field(default=False, init=False)
    _paused: bool = field(default=False, init=False)
    _asked: bool = field(default=False, init=False)
    _stopping: bool = field(default=False, init=False)
    _abandoned: bool = field(default=False, init=False)
    _ended_told: bool = field(default=False, init=False)
    _lock: Any = field(default_factory=real_threading.Lock, init=False)
    _stored: Any = field(default_factory=real_threading.Event, init=False)

    @property
    def finished(self) -> bool:
        """Whether the turn has ended and its answer is stored."""
        return self._finished_at is not None

    @property
    def answered(self) -> bool:
        """Whether its answer is stored, though the drive may not have ended yet."""
        return self._answered or self._finished_at is not None

    def mark_answered(self, *, paused: bool = False, asked: bool = False) -> None:
        """Note that the recorder stored the answer, and whether it ended on a card for the trader.

        The card's frame reaches the tape after this, so a turn that ``paused``
        or ``asked`` already reads as waiting on the trader from here on.
        """
        if paused:
            self._paused = True
        if asked:
            self._asked = True
        self._answered = True
        self._stored.set()
        self._tell_ended()

    def _tell_ended(self) -> None:
        with self._lock:
            if self._ended_told:
                return
            self._ended_told = True
        events.turn_ended(self.conversation_id)

    @property
    def paused(self) -> bool:
        """Whether the turn ended waiting for the trader to approve its tools."""
        return self._paused

    @property
    def asked(self) -> bool:
        """Whether the turn put questions to the trader, which their next message answers."""
        return self._asked

    @property
    def waits_on_person(self) -> bool:
        """Whether the turn waits on the trader's choice: an approval or a request to answer."""
        with self._lock:
            return self._paused or bool(self._waiting)

    @property
    def stopping(self) -> bool:
        """Whether the turn was asked to stop and is winding down."""
        return self._stopping or self._abandoned

    @property
    def abandoned(self) -> bool:
        """Whether the drive should stop reading: nobody follows a turn that needs them."""
        return self._abandoned

    def append(self, chunk: str) -> None:
        """Keep one ``data:`` chunk, unless the tape is full."""
        frame = _frame_of(chunk, (_START, _REQUEST, _REQUEST_RESOLVED, _CONFIRM, _QUESTION))
        with self._lock:
            waited = bool(self._waiting)
            self._note(frame)
            waits_changed = bool(self._waiting) != waited
            if not self._overflowed:
                if self._size + len(chunk) > MAX_TAPE_BYTES:
                    self._overflowed = True
                    self._frames.clear()
                else:
                    self._frames.append(chunk)
                    self._size += len(chunk)
            abandon = self._needs_follower_now()
        if waits_changed and self.background:
            events.routines_changed()
        if abandon:
            self.abandon()

    @property
    def waits_on_trader(self) -> bool:
        """Whether a request of the running turn waits for the trader to answer it."""
        with self._lock:
            return bool(self._waiting) and self._finished_at is None

    def _note(self, frame: dict[str, Any] | None) -> None:
        if frame is None:
            return
        kind = frame.get("type")
        if kind == _START and self.run_id is None:
            self.run_id = str(frame.get("run_id") or "") or None
        elif kind == _REQUEST and frame.get("answered_by") is None:
            self._waiting.add(str(frame.get("request_id")))
        elif kind == _REQUEST_RESOLVED:
            self._waiting.discard(str(frame.get("request_id")))
        elif kind == _CONFIRM:
            self._paused = True
        elif kind == _QUESTION:
            self._asked = True

    def _needs_follower_now(self) -> bool:
        """Whether nobody follows a turn that cannot go on without someone."""
        return (
            self._followers == 0
            and self._finished_at is None
            and (not self.keep_unwatched or (bool(self._waiting) and not self.waits_unwatched))
        )

    def frames_after(self, position: int) -> tuple[list[str], bool, bool]:
        """The frames after ``position``, whether the turn ended, and whether the tape is full."""
        with self._lock:
            return self._frames[position:], self._finished_at is not None, self._overflowed

    def finish(self) -> None:
        with self._lock:
            self._finished_at = time.monotonic()
            waited = bool(self._waiting)
        self._stored.set()
        self._tell_ended()
        if waited and self.background:
            events.routines_changed()
        _tell_finished(self)

    def expired(self, now: float) -> bool:
        return self._finished_at is not None and now - self._finished_at > FINISHED_KEPT_SECONDS

    def mark_stopping(self) -> None:
        """Note that the run was asked to stop; the drive still records its end."""
        self._stopping = True

    def abandon(self) -> None:
        """Stop the run because nobody is left who could answer it, or it was deleted.

        The drive also stops reading, and closing the turn's text stops a run
        that ``cancel`` could not reach before its ``start`` frame named it.
        """
        with self._lock:
            if self._abandoned or self._finished_at is not None:
                return
            self._abandoned = True
        if self.cancel is None:
            return
        try:
            self.cancel(self.run_id)
        except Exception:
            logger.exception("Could not cancel the turn in conversation %s", self.conversation_id)

    def go_on_unfollowed(self) -> None:
        """Let the turn go on with nobody following, as a turn the server starts does."""
        with self._lock:
            self.keep_unwatched = True

    def _join(self) -> None:
        with self._lock:
            self._followers += 1

    def _leave(self) -> None:
        with self._lock:
            self._followers -= 1
            abandon = self._needs_follower_now()
        if abandon:
            self.abandon()

    def follow(self, after: int = 0) -> Follower:
        """A follower for a response: the frames after ``after``, then the live ones.

        It counts as following from now, not from its first read, so a turn
        that has to be watched is not given up in the moment before the
        response starts.

        Args:
            after: How many ``data:`` frames the follower already has.
        """
        return Follower(self, after)

    def drive(
        self,
        chunks: Iterator[str],
        *,
        wrap: Callable[[Callable[[], None]], Callable[[], None]] | None = None,
        then: Callable[[LiveTurn], None] | None = None,
    ) -> Follower:
        """Read ``chunks`` to its end on the server, followed by the page that asked.

        Args:
            chunks: The turn's SSE text, recorder included: reading it to the
                end is what stores the answer.
            wrap: Applied to the drive before it starts, to carry the request's
                context into it.
            then: Run once the answer is stored, or failed to be, and before
                the tape ends, so a turn it starts in the same conversation is
                there to follow by the time this turn's followers are told it
                ended.

        Returns:
            The asking page's follower, counted before the turn's first frame.
        """
        follower = self.follow()

        def drive() -> None:
            try:
                for chunk in chunks:
                    if chunk.startswith("data: "):
                        self.append(chunk)
                    if self._abandoned:
                        break
            except Exception:
                logger.exception("Agent turn for conversation %s failed", self.conversation_id)
            finally:
                # Closing a generator that stopped early unwinds the pump, which
                # cancels the run, and the recorder, which stores what it had.
                close = getattr(chunks, "close", None)
                if close is not None:
                    try:
                        close()
                    except Exception:
                        logger.exception(
                            "Could not close the turn in conversation %s", self.conversation_id
                        )
                self.mark_answered()
                if then is not None:
                    try:
                        then(self)
                    except Exception:
                        logger.exception(
                            "Could not finish the turn in conversation %s", self.conversation_id
                        )
                self.finish()
                remove_all_scoped_sessions()

        spawn_background(
            wrap(drive) if wrap is not None else drive, f"agent-turn-{self.conversation_id}"
        )
        return follower

    def frames_from(self, position: int) -> Generator[str, None, None]:
        """``data:`` frames from ``position`` to the end, and comment lines while quiet."""
        # Commit the response head now, as the pump does for a new turn.
        yield heartbeat()
        quiet_since = time.monotonic()
        written = 0
        while True:
            chunks, finished, overflowed = self.frames_after(position)
            if overflowed:
                yield sse(Error(message=TAPE_FULL_MESSAGE, kind=ErrorKind.INTERNAL))
                yield sse(Done(reason=DoneReason.INCOMPLETE))
                return
            if chunks:
                for chunk in chunks:
                    yield chunk
                    written += 1
                    if written % YIELD_EVERY_FRAMES == 0:
                        time.sleep(0)
                position += len(chunks)
                quiet_since = time.monotonic()
                continue
            if finished:
                return
            if time.monotonic() - quiet_since >= FOLLOW_HEARTBEAT_SECONDS:
                quiet_since = time.monotonic()
                yield heartbeat()
            time.sleep(FOLLOW_POLL_SECONDS)


class Follower:
    """A response's view of a turn, which stops following when it is closed.

    A WSGI server calls ``close`` on every response body, read or not, which a
    bare generator that was never started would not notice.
    """

    def __init__(self, turn: LiveTurn, after: int) -> None:
        self.turn = turn
        self._frames = turn.frames_from(max(after, 0))
        self._closed = False
        turn._join()

    def __iter__(self) -> Follower:
        return self

    def __next__(self) -> str:
        return next(self._frames)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._frames.close()
        self.turn._leave()


_turns: dict[int, LiveTurn] = {}
#: Each conversation's turns whose answer may not be stored yet, a stopped one
#: a newer turn replaced in ``_turns`` included (:func:`while_settled`).
_unstored: dict[int, list[LiveTurn]] = {}
#: Each conversation's turns reading the chat before they register (:class:`Readings`).
_reading: dict[int, set[object]] = {}
_registry_lock = real_threading.Lock()
#: One per conversation, held while a turn registers there and while what may
#: only be written between turns is (:func:`while_idle`).
_claims = KeyedLocks(name="agent-turn-claims")
_finish_listeners: list[Callable[[LiveTurn], None]] = []


def on_finish(listener: Callable[[LiveTurn], None]) -> None:
    """Call ``listener(turn)`` each time a turn finishes, from its drive."""
    with _registry_lock:
        if listener not in _finish_listeners:
            _finish_listeners.append(listener)


def _tell_finished(turn: LiveTurn) -> None:
    with _registry_lock:
        listeners = list(_finish_listeners)
    for listener in listeners:
        try:
            listener(turn)
        except Exception:
            logger.exception(
                "A listener failed as the turn in conversation %s finished", turn.conversation_id
            )


def _purge(now: float) -> None:
    for conversation_id in [key for key, turn in _turns.items() if turn.expired(now)]:
        del _turns[conversation_id]


def running(conversation_id: int, user_id: str) -> LiveTurn | None:
    """The turn in a conversation of ``user_id`` whose answer is not stored yet, or None.

    A turn whose answer is stored is not running, though its drive may still be
    ending: the tape it leaves behind is only for :func:`following`.
    """
    turn = following(conversation_id, user_id)
    return turn if turn is not None and not turn.answered else None


def read_settled[T](conversation_id: int, user_id: str, read: Callable[[], T]) -> tuple[T, bool]:
    """``read()`` of the stored conversation, and whether a turn runs that it lacks the answer of.

    An answer stored while ``read`` ran is read again, so a page given the
    result neither misses that answer nor follows the turn and draws it twice.
    """
    was_running = running(conversation_id, user_id) is not None
    result = read()
    if was_running and running(conversation_id, user_id) is None:
        return read(), False
    return result, was_running


def go_on_unfollowed(conversation_id: int, user_id: str) -> None:
    """Let the turn running in a conversation go on once its response is closed.

    For a turn the server started for the trader, who answered from somewhere
    other than the conversation's own page: an approval or an answer from the
    Inbox. A chat's turn goes on anyway; a chart panel's would stop.
    """
    turn = running(conversation_id, user_id)
    if turn is not None:
        turn.go_on_unfollowed()


def following(conversation_id: int, user_id: str) -> LiveTurn | None:
    """The turn to follow in a conversation, running or just finished, or None."""
    with _registry_lock:
        _purge(time.monotonic())
        turn = _turns.get(conversation_id)
    return turn if turn is not None and turn.user_id == user_id else None


def busy(conversation_id: int, user_id: str) -> bool:
    """Whether a conversation has a turn running that was not asked to stop.

    A turn being stopped still records its end, but a new question need not
    wait for it: the trader pressed Stop to ask something else.
    """
    turn = running(conversation_id, user_id)
    return turn is not None and not turn.stopping


def _unstored_turns(conversation_id: int) -> list[LiveTurn]:
    """The conversation's turns whose answer is not stored yet. Takes ``_registry_lock`` held."""
    kept = [turn for turn in _unstored.pop(conversation_id, ()) if not turn.answered]
    if kept:
        _unstored[conversation_id] = kept
    return kept


class Readings:
    """The chats a turn being started reads before it registers, from :func:`readings`."""

    def __init__(self) -> None:
        self._taken: list[tuple[int, object]] = []

    def take(self, conversation_id: int) -> object:
        """Note that the turn begins reading the chat it will answer in; its mark for :func:`begin`.

        Taken under the conversation's claim, so a fresh start (:func:`while_settled`)
        either ends before the turn reads the chat or sees it reading and refuses.
        """
        mark = object()
        with _claims.hold(conversation_id), _registry_lock:
            _reading.setdefault(conversation_id, set()).add(mark)
        self._taken.append((conversation_id, mark))
        return mark

    def release(self) -> None:
        with _registry_lock:
            for conversation_id, mark in self._taken:
                _stop_reading(conversation_id, mark)
        self._taken.clear()


@contextmanager
def readings() -> Iterator[Readings]:
    """Marks for a turn being started, each cleared by :func:`begin` or when this ends."""
    taken = Readings()
    try:
        yield taken
    finally:
        taken.release()


def starting(conversation_id: int) -> bool:
    """Whether a turn reads the chat and has not registered yet (:class:`Readings`)."""
    with _registry_lock:
        return bool(_reading.get(conversation_id))


def _stop_reading(conversation_id: int, mark: object) -> None:
    """Takes ``_registry_lock`` held."""
    marks = _reading.get(conversation_id)
    if marks is None:
        return
    marks.discard(mark)
    if not marks:
        del _reading[conversation_id]


@contextmanager
def while_settled(conversation_id: int, user_id: str, timeout: float) -> Iterator[bool]:
    """Whether no turn runs in a conversation and every stopped one has stored its answer,
    with no turn registering there until the block ends.

    For a write no turn may straddle, such as a fresh start: a turn the trader
    stopped still stores its answer and binds its session as it ends, so this
    waits up to ``timeout`` seconds for it. False at once while a turn runs
    that was not asked to stop.
    """
    deadline = time.monotonic() + timeout
    with _claims.try_hold(conversation_id, timeout=timeout) as held:
        if not held or busy(conversation_id, user_id) or starting(conversation_id):
            yield False
            return
        with _registry_lock:
            ending = _unstored_turns(conversation_id)
        yield all(
            real_threading.wait_for(turn._stored, max(0.0, deadline - time.monotonic()))
            for turn in ending
        )


@contextmanager
def while_idle(conversation_id: int, user_id: str, timeout: float | None = None) -> Iterator[bool]:
    """Whether no turn runs in a conversation, with no turn registering there until the block ends.

    For a write that belongs between turns, such as a routine's report: the
    check and the write hold one claim, which :func:`begin` takes too. False
    also when the claim was not had within ``timeout`` seconds.
    """
    with _claims.try_hold(conversation_id, timeout=timeout) as held:
        yield held and not busy(conversation_id, user_id)


def mark_stopping(run_id: str) -> None:
    """Note that the run ``run_id`` was asked to stop, wherever it is."""
    with _registry_lock:
        turns = [turn for turn in _turns.values() if turn.run_id == run_id]
    for turn in turns:
        turn.mark_stopping()


def stop(conversation_id: int, user_id: str) -> None:
    """Stop the turn running in a conversation, as when it is deleted."""
    turn = running(conversation_id, user_id)
    if turn is not None:
        turn.abandon()


def running_ids(user_id: str) -> set[int]:
    """The conversations of ``user_id`` with a turn still running."""
    with _registry_lock:
        _purge(time.monotonic())
        return {
            key for key, turn in _turns.items() if turn.user_id == user_id and not turn.answered
        }


def begin(
    conversation_id: int,
    user_id: str,
    *,
    keep_unwatched: bool,
    waits_unwatched: bool = False,
    cancel: Callable[[str | None], None] | None = None,
    background: bool = False,
    read_mark: object | None = None,
) -> LiveTurn:
    """Register a turn in a conversation, to be driven with :meth:`LiveTurn.drive`.

    Args:
        conversation_id: The conversation the turn answers in.
        user_id: Its owner.
        keep_unwatched: Whether the turn goes on once nobody follows it.
        waits_unwatched: Whether it goes on unfollowed while a request waits;
            see :class:`LiveTurn`.
        cancel: Stops the run at once when it is abandoned; see :class:`LiveTurn`.
        background: The server started it on its own; see :class:`LiveTurn`.
        read_mark: The turn's mark from :meth:`Readings.take`, which it clears.
    """
    turn = LiveTurn(conversation_id, user_id, keep_unwatched, cancel, waits_unwatched, background)
    with _claims.hold(conversation_id), _registry_lock:
        _purge(time.monotonic())
        _turns[conversation_id] = turn
        _unstored[conversation_id] = [*_unstored_turns(conversation_id), turn]
        if read_mark is not None:
            _stop_reading(conversation_id, read_mark)
    events.turn_started(conversation_id)
    return turn


def start(
    conversation_id: int,
    user_id: str,
    chunks: Iterator[str],
    *,
    keep_unwatched: bool,
    cancel: Callable[[str | None], None] | None = None,
    wrap: Callable[[Callable[[], None]], Callable[[], None]] | None = None,
) -> Follower:
    """Register a turn and drive ``chunks``; see :func:`begin` and :meth:`LiveTurn.drive`."""
    turn = begin(conversation_id, user_id, keep_unwatched=keep_unwatched, cancel=cancel)
    return turn.drive(chunks, wrap=wrap)


def _reset_for_tests() -> None:
    with _registry_lock:
        _turns.clear()
        _unstored.clear()
        _reading.clear()
