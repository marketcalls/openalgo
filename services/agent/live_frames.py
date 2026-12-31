"""Frames a tool sends while it is still running, straight onto its turn's stream.

Every other frame of an API turn is made from an agno event after the tool that
caused it returned. A command needs two things before that: its output as it is
written (:class:`~services.agent.frames.ToolOutput`) and, at Ask for approval,
the card that asks the trader (:class:`~services.agent.frames.EngineRequest`)
while the tool waits for the answer.

The request owns one :class:`LiveFrames` in ``ToolContext.extras`` under
:data:`LIVE_KEY`; :func:`services.agent.stream.stream_run` attaches it to the
turn's queue when the turn starts and tells it which call is running. It is
sent from real threads only: the turn's producer and the command's output
reader.

No agno import, so a blueprint can make one without the optional dependency.
"""

from __future__ import annotations

from typing import Any

from services.agent.frames import Frame, ToolOutput
from services.agent.safety.audit import redact_secrets
from services.agent.tools import context_value
from utils import real_threading

LIVE_KEY = "live_frames"
WAIT_SECONDS = 0.05


class LiveFrames:
    """One turn's channel for frames sent while a tool runs."""

    def __init__(self) -> None:
        self._lock = real_threading.Lock()
        self._queue: Any = None
        self._stop: Any = None
        self._call_id: str | None = None

    def attach(self, queue: Any, stop: Any) -> None:
        """Send onto ``queue`` from now on, until ``stop`` is set."""
        with self._lock:
            self._queue, self._stop = queue, stop

    def started(self, call_id: str) -> None:
        with self._lock:
            self._call_id = call_id

    def ended(self) -> None:
        with self._lock:
            self._call_id = None

    @property
    def call_id(self) -> str | None:
        with self._lock:
            return self._call_id

    def stopped(self) -> bool:
        """Whether the turn's stream ended: the trader left or the turn was cut short."""
        with self._lock:
            stop = self._stop
        return stop is not None and stop.is_set()

    def send(self, frame: Frame) -> bool:
        """Queue ``frame``, waiting while the stream is behind; False once it ended or with no stream."""
        with self._lock:
            queue, stop = self._queue, self._stop
        if queue is None or stop is None:
            return False
        while not stop.is_set():
            try:
                queue.put_nowait(frame)
            except real_threading.Full:
                stop.wait(WAIT_SECONDS)
                continue
            return True
        return False

    def output(self, text: str) -> bool:
        """Send the running call's next piece of output, with every secret-shaped value
        replaced, as an engine's command output is."""
        call_id = self.call_id
        if call_id is None or not text:
            return False
        return self.send(ToolOutput(id=call_id, text=redact_secrets(text)))


def live_of(context: Any) -> LiveFrames | None:
    """The turn's channel, or None on a surface that made none."""
    found = context_value(context, LIVE_KEY)
    return found if isinstance(found, LiveFrames) else None
