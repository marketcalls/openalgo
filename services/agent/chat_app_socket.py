"""A chat app's own connection, kept open on a real thread with an asyncio loop of its own.

Slack's Socket Mode and Discord's Gateway are websockets the app opens to the
platform, so OpenAlgo needs no public address for them. Each runs here: the
loop reads the socket, answers what the platform wants answered at once (a
Slack envelope's acknowledgement, a Discord heartbeat or an interaction's
deferral) and hands everything else to the web app with :meth:`Session.hand`,
where the work runs as the web app's own code. A dropped connection is opened
again after a wait that grows to :data:`MAX_RETRY_S`; one the platform refuses
for good (a token it does not accept, an intent not turned on) stops with the
reason, for the settings page.

The loop must be on a real OS thread because asyncio cannot run on a green one
under eventlet, as in :mod:`services.websocket_client` and the Telegram bot.
Everything both worlds touch is a :mod:`utils.real_threading` primitive, and
the web app's code never runs on this thread: under eventlet a hand-off goes to
the hub (:func:`utils.real_threading.submit_to_hub`), elsewhere to a shared
executor.

SECURITY: a token reaches this module only inside a start's ``config`` and is
never logged; a failure is logged by its exception's type, never its text, which can
quote a request.
"""

from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
from websockets.exceptions import WebSocketException

from utils import real_threading
from utils.db_sessions import session_cleanup
from utils.logging import get_logger
from utils.shared_executors import get_executor

logger = get_logger(__name__)

FIRST_RETRY_S = 2.0
MAX_RETRY_S = 120.0
#: A connection that stayed up this long starts its next retry from the first wait.
STEADY_S = 60.0
STOP_JOIN_S = 10.0
STOP_POLL_S = 0.2
HTTP_TIMEOUT_S = 15.0
HAND_OFF_WORKERS = 4

SEEN_EVENTS = 512
STOPPED_UNEXPECTEDLY = (
    "The connection stopped unexpectedly. Disconnect, then connect again; the server log says why."
)
STILL_CLOSING = "The earlier connection is still closing. Press Disconnect again in a moment."
LOST = "The connection dropped. OpenAlgo connects again by itself."
#: What ends one connection and is followed by another: the network, the socket, a frame
#: that does not read, or the platform's API.
DROPPED: tuple[type[Exception], ...] = (
    OSError,
    ValueError,
    LookupError,
    TypeError,
    httpx.HTTPError,
    WebSocketException,
)


class Refused(Exception):
    """The platform refused the connection for good: retrying cannot help.

    ``sentence`` is for the trader, and names what to change.
    """

    def __init__(self, sentence: str) -> None:
        super().__init__(sentence)
        self.sentence = sentence


class Socket(Protocol):
    """The part of a websocket client a connection uses."""

    async def send(self, message: str) -> None:
        """Send one text frame."""

    async def recv(self) -> str | bytes:
        """The next frame; raises once the socket is closed."""

    async def close(self) -> None:
        """Close the socket."""


#: Opens a websocket to ``url``.
Connect = Callable[[str], Awaitable[Socket]]


async def open_websocket(url: str) -> Socket:
    """A websocket to ``url``, with the library's own pings and a bounded frame size."""
    from websockets.asyncio.client import connect

    return await connect(url, max_size=4 * 1024 * 1024, open_timeout=HTTP_TIMEOUT_S)


@dataclass(frozen=True)
class State:
    """How a connection stands, for the settings page.

    Attributes:
        running: Its thread is up, connecting or connected.
        connected: The platform answered and the socket is open.
        problem: Why it is not connected, in the trader's words; empty when nothing is wrong.
    """

    running: bool = False
    connected: bool = False
    problem: str = ""


@dataclass
class _Generation:
    """One start: its config, its stop flag and its thread, so a stop never ends a later start.

    ``over`` says it ended by itself: the platform refused it, or its thread died.
    """

    config: Mapping[str, str]
    stop: Any = field(default_factory=real_threading.Event)
    thread: Any = None
    loop: asyncio.AbstractEventLoop | None = None
    task: asyncio.Task[None] | None = None
    over: bool = False


class _Seen:
    """The ids of the events handed over lately, oldest first."""

    def __init__(self) -> None:
        self._lock = real_threading.Lock()
        self._ids: OrderedDict[str, None] = OrderedDict()

    def first_time(self, event_id: str) -> bool:
        """Whether ``event_id`` is new; it is remembered from now on."""
        if not event_id:
            return True
        with self._lock:
            if event_id in self._ids:
                return False
            self._ids[event_id] = None
            while len(self._ids) > SEEN_EVENTS:
                self._ids.popitem(last=False)
        return True


class Session:
    """What a serve coroutine reads and does for one start of a connection."""

    def __init__(
        self, owner: SocketConnection, generation: _Generation, http: httpx.AsyncClient
    ) -> None:
        self._owner = owner
        self._generation = generation
        self.http = http
        self.kind = owner.kind
        self.up_since: float | None = None

    @property
    def config(self) -> Mapping[str, str]:
        """What this start was given: the app's tokens and its bot's ids."""
        return self._generation.config

    @property
    def stopping(self) -> bool:
        """Whether Disconnect was pressed: the serve coroutine returns."""
        return bool(self._generation.stop.is_set())

    def first_time(self, event_id: str) -> bool:
        """Whether the platform sends ``event_id`` for the first time, on this socket or an
        earlier one of the same connection."""
        return self._owner.seen.first_time(event_id)

    async def open(self, url: str) -> Socket:
        """A websocket to ``url``, through the connection's own opener."""
        return await self._owner.connect(url)

    def connected(self) -> None:
        """Mark the socket open and answered."""
        self.up_since = asyncio.get_running_loop().time()
        self._owner._set(self._generation, State(running=True, connected=True))

    def hand(self, work: Callable[..., None], *args: Any) -> None:
        """Run ``work(*args)`` as the web app's own code, and return at once; nothing once
        Disconnect was pressed.

        ``work`` never raises into this thread: whatever goes wrong is logged there.
        """
        if not self.stopping:
            self._owner.hand(work, *args)


Serve = Callable[[Session], Awaitable[None]]


class SocketConnection:
    """One chat app's connection: started with its tokens, stopped by Disconnect.

    Args:
        kind: ``slack`` or ``discord``.
        serve: Opens the socket and serves it until it closes; raises
            :class:`Refused` when retrying cannot help.
        connect: Opens a websocket; tests pass a fake.
        http: Makes the HTTP client the loop uses; tests pass one on a mock transport.
    """

    def __init__(
        self,
        kind: str,
        serve: Serve,
        *,
        connect: Connect = open_websocket,
        http: Callable[[], httpx.AsyncClient] | None = None,
    ) -> None:
        self.kind = kind
        self._serve = serve
        self.connect = connect
        self._http = http or (lambda: httpx.AsyncClient(timeout=HTTP_TIMEOUT_S))
        self._lock = real_threading.Lock()
        self._current: _Generation | None = None
        self._ending: list[_Generation] = []
        self._state = State()
        self.seen = _Seen()

    def state(self) -> State:
        """How the connection stands now; one Disconnect could not close is still running."""
        with self._lock:
            if self._current is None and any(old.thread.is_alive() for old in self._ending):
                return State(running=True, problem=STILL_CLOSING)
            return self._state

    @property
    def active(self) -> bool:
        """Whether a start is running: not disconnected since, not refused and not ended."""
        with self._lock:
            current = self._current
            return current is not None and not current.over and not current.stop.is_set()

    def start(self, config: Mapping[str, str]) -> bool:
        """Connect with ``config`` (the app's tokens and its bot's ids), ending any earlier
        start first.

        Returns:
            Whether it was started: False when a later start or a stop took its place.
        """
        generation = _Generation(dict(config))
        thread = real_threading.Thread(
            target=self._run_thread,
            args=(generation,),
            name=f"OpenAlgoChatApp-{self.kind}",
            daemon=True,
        )
        with self._lock:
            self._end_current()
            self._current = generation
            self._state = State(running=True)
        self._join_ending(STOP_JOIN_S)
        with self._lock:
            if self._current is not generation:
                return False
            generation.thread = thread
            thread.start()
        return True

    def stop(self, timeout: float = STOP_JOIN_S) -> bool:
        """End the running start, close its socket and wait for its thread.

        Returns:
            Whether every thread it ever started has ended.
        """
        with self._lock:
            self._end_current()
            self._state = State()
        return self._join_ending(timeout)

    def _end_current(self) -> None:
        """Tell the running start to end; called with the lock held."""
        generation, self._current = self._current, None
        if generation is None:
            return
        generation.stop.set()
        if generation.thread is None:
            return
        self._ending.append(generation)
        loop, task = generation.loop, generation.task
        if loop is not None and task is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(task.cancel)
            except RuntimeError:
                logger.debug("The %s loop closed before its stop arrived", self.kind)

    def _join_ending(self, timeout: float) -> bool:
        """Wait for the threads told to end: whether all of them have."""
        with self._lock:
            ending = list(self._ending)
        deadline = time.monotonic() + timeout
        for generation in ending:
            if generation.thread.is_alive():
                real_threading.join(
                    generation.thread, timeout=max(deadline - time.monotonic(), 0.0)
                )
        with self._lock:
            self._ending = [old for old in self._ending if old.thread.is_alive()]
            left = bool(self._ending)
        if left:
            logger.warning("The %s connection did not stop within %s s", self.kind, timeout)
        return not left

    def hand(self, work: Callable[..., None], *args: Any) -> None:
        """Run ``work(*args)`` where the web app's own code runs, without waiting for it."""

        def run() -> None:
            try:
                with session_cleanup():
                    work(*args)
            except Exception:
                logger.exception("A %s event could not be handled", self.kind)

        try:
            if real_threading.is_monkey_patched():
                real_threading.submit_to_hub(run)
            else:
                get_executor(f"chat-app-{self.kind}", HAND_OFF_WORKERS).submit(run)
        except (RuntimeError, real_threading.HubQueueFull):
            logger.warning("A %s event was dropped: OpenAlgo is too busy or stopping", self.kind)

    def _set(self, generation: _Generation, state: State) -> None:
        with self._lock:
            if self._current is generation:
                self._state = state

    def _ended(self, generation: _Generation) -> None:
        """Record that a start's thread is ending; one nobody ended says why."""
        with self._lock:
            generation.over = True
            if self._current is generation and self._state.running:
                self._state = State(problem=STOPPED_UNEXPECTEDLY)

    def _run_thread(self, generation: _Generation) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        generation.loop = loop
        try:
            generation.task = loop.create_task(self._run(generation))
            loop.run_until_complete(generation.task)
        except asyncio.CancelledError:
            logger.debug("The %s connection stopped", self.kind)
        except Exception:
            logger.exception("The %s connection stopped unexpectedly", self.kind)
        finally:
            self._ended(generation)
            try:
                loop.run_until_complete(loop.shutdown_asyncgens())
            finally:
                loop.close()

    async def _run(self, generation: _Generation) -> None:
        delay = FIRST_RETRY_S
        async with self._http() as http:
            while not generation.stop.is_set():
                session = Session(self, generation, http)
                try:
                    await self._serve(session)
                    problem = ""
                except Refused as refused:
                    self._set(generation, State(running=False, problem=refused.sentence))
                    logger.warning("%s refused the connection", self.kind)
                    return
                except asyncio.CancelledError:
                    raise
                except DROPPED as exc:
                    logger.warning("The %s connection dropped: %s", self.kind, type(exc).__name__)
                    problem = LOST
                if generation.stop.is_set():
                    return
                self._set(generation, State(running=True, problem=problem))
                if session.up_since is not None:
                    up_for = asyncio.get_running_loop().time() - session.up_since
                    delay = FIRST_RETRY_S if up_for >= STEADY_S else delay
                await _wait(generation, delay)
                delay = min(delay * 2, MAX_RETRY_S)


async def _wait(generation: _Generation, seconds: float) -> None:
    """Wait ``seconds``, or until Disconnect is pressed."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + seconds
    while not generation.stop.is_set() and loop.time() < deadline:
        await asyncio.sleep(min(STOP_POLL_S, max(deadline - loop.time(), 0.0)))
