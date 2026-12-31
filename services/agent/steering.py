"""Messages the trader sends into an API model's running turn.

:mod:`services.agent.steering_rounds` adds them to the run between model
rounds, so a message never lands inside a tool batch. One that arrives while
the model writes its final answer is still taken in: the run ends, and the
turn carries on with a run of that message in the same agno session before it
reports that it is done. Once a turn has stopped taking messages (it paused
for an approval, asked the trader a question, failed or was stopped), a later
message is refused and waits in the conversation's queue instead.
"""

from __future__ import annotations

from utils import real_threading


class Steering:
    """One API turn's messages sent while it runs, from the request side to the run's thread.

    The request side calls :meth:`put`; the run's thread calls :meth:`take`
    between rounds and :meth:`settle` when a run ends. Every method holds the
    lock only for list bookkeeping.
    """

    def __init__(self, conversation_id: int) -> None:
        self.conversation_id = conversation_id
        self._lock = real_threading.Lock()
        self._pending: list[str] = []
        self._taken: list[str] = []
        self._open = True
        self._run_id = ""
        self._cancelled = False

    def put(self, text: str) -> bool:
        """Hand a message to the running turn; False once it takes no more."""
        with self._lock:
            if not self._open:
                return False
            self._pending.append(text)
            return True

    @property
    def open(self) -> bool:
        """Whether the turn still takes messages."""
        with self._lock:
            return self._open

    def pending(self) -> bool:
        with self._lock:
            return bool(self._pending)

    def take(self) -> list[str]:
        """The messages to add before the next model round, kept for :meth:`taken`."""
        with self._lock:
            texts, self._pending = self._pending, []
            self._taken.extend(texts)
            return texts

    def taken(self) -> list[str]:
        """The messages added since the last call, in order, each to be recorded once."""
        with self._lock:
            texts, self._taken = self._taken, []
            return texts

    def settle(self) -> list[str]:
        """At the end of a run: the messages still to take in, or close the turn to more.

        Atomic, so a message is either returned here or refused by :meth:`put`.
        """
        with self._lock:
            if self._pending and not self._cancelled:
                texts, self._pending = self._pending, []
                return texts
            self._open = False
            return []

    def close(self) -> list[str]:
        """Take no more messages; the ones never taken in, for the queue."""
        with self._lock:
            self._open = False
            texts, self._pending = self._pending, []
            return texts

    def cancel(self) -> str:
        """Close the turn to more messages and to a follow-on run; the agno run to cancel."""
        with self._lock:
            self._cancelled = True
            self._open = False
            return self._run_id

    @property
    def cancelled(self) -> bool:
        with self._lock:
            return self._cancelled

    def running(self, run_id: str) -> None:
        """Note the agno run now driving the turn, for a stop to reach it."""
        with self._lock:
            self._run_id = run_id


_registry_lock = real_threading.Lock()
_turns: dict[int, Steering] = {}
_by_first_run: dict[str, Steering] = {}


def open_turn(conversation_id: int) -> Steering:
    """Register the API turn starting in ``conversation_id``, replacing any ended one."""
    steering = Steering(conversation_id)
    with _registry_lock:
        _turns[conversation_id] = steering
    return steering


def name_turn(steering: Steering, run_id: str) -> None:
    """Remember the id the turn's first run reported, which the page stops it by."""
    with _registry_lock:
        if run_id and run_id not in _by_first_run:
            _by_first_run[run_id] = steering


def end_turn(steering: Steering) -> list[str]:
    """Unregister a turn that ended; the messages it never took in."""
    left = steering.close()
    with _registry_lock:
        if _turns.get(steering.conversation_id) is steering:
            del _turns[steering.conversation_id]
        for run_id in [key for key, value in _by_first_run.items() if value is steering]:
            del _by_first_run[run_id]
    return left


def steer(conversation_id: int, text: str) -> bool:
    """Send ``text`` into the API turn running in ``conversation_id``; False when none takes it."""
    with _registry_lock:
        steering = _turns.get(conversation_id)
    return steering is not None and steering.put(text)


def accepts(conversation_id: int) -> bool:
    """Whether an API turn runs in ``conversation_id`` that takes messages now."""
    with _registry_lock:
        steering = _turns.get(conversation_id)
    return steering is not None and steering.open


def run_to_cancel(run_id: str) -> str:
    """The agno run to cancel for a turn the page knows by its first run's id.

    Marks the turn cancelled, so it starts no follow-on run.
    """
    with _registry_lock:
        steering = _by_first_run.get(run_id)
    if steering is None:
        return run_id
    return steering.cancel() or run_id


def _reset_for_tests() -> None:
    with _registry_lock:
        _turns.clear()
        _by_first_run.clear()
