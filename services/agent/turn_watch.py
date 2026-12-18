"""What a running turn is doing, read from the frames it sends.

Two guardrails share it, for API models and engines alike, because every turn's
frames pass through ``stream._pump``:

* **The repeat notice.** The same tool called with the same arguments again and
  again is usually a model that is stuck. At the 5th, 10th and 20th identical
  call of one reply the trader is told which call, and that Stop ends it. It
  only tells: the per-run tool-call limit and Stop are what end such a turn.
* **The silence watchdog.** A turn that sends nothing for
  :data:`SILENT_LIMIT_SECONDS` is ended, or after
  :data:`TOOL_SILENT_LIMIT_SECONDS` while one of its tools is still running
  (an image or video from a connector can take minutes). A turn waiting on the
  trader's answer to an engine approval is never ended by silence; the
  approval's own expiry ends that wait.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from services.agent.frames import (
    EngineRequest,
    EngineRequestResolved,
    Frame,
    Notice,
    NoticeLevel,
    Steered,
    ToolEnd,
    ToolStart,
)
from services.agent.tools.base import redact_arguments

SILENT_LIMIT_SECONDS = 600.0
TOOL_SILENT_LIMIT_SECONDS = 1800.0

REPEAT_NOTICE_AT: frozenset[int] = frozenset({5, 10, 20})
#: Distinct calls one reply keeps a count for; the oldest is dropped past it.
MAX_COUNTED_CALLS = 256
#: The longest quoted call in a repeat notice.
QUOTE_MAX = 120


class TurnWatch:
    """The state one turn's frames leave behind, for one pump."""

    def __init__(self, now: float) -> None:
        self._last_frame = now
        self._tools: dict[str, tuple[str, float]] = {}
        self._requests: set[str] = set()
        self._calls: dict[str, int] = {}

    def saw(self, frame: Any, now: float) -> Notice | None:
        """Fold in one frame the turn sent.

        Args:
            frame: What the producer queued; anything but a :class:`Frame` only
                counts as a sign of life.
            now: ``time.monotonic()`` when it was sent.

        Returns:
            A repeat notice to send after it, or None.
        """
        self._last_frame = now
        if not isinstance(frame, Frame):
            return None
        if isinstance(frame, ToolStart):
            self._tools[frame.id] = (frame.name, now)
            return self._repeated(frame.name, frame.args)
        if isinstance(frame, ToolEnd):
            self._tools.pop(frame.id, None)
        elif isinstance(frame, EngineRequest):
            self._requests.add(frame.request_id)
        elif isinstance(frame, EngineRequestResolved):
            self._requests.discard(frame.request_id)
        elif isinstance(frame, Steered):
            self._calls.clear()
        return None

    def silenced(self, now: float) -> str | None:
        """What the turn ends with when it has been silent too long, else None."""
        if self._requests:
            return None
        quiet = now - self._last_frame
        if self._tools:
            if quiet < TOOL_SILENT_LIMIT_SECONDS:
                return None
            name = min(self._tools.values(), key=lambda tool: tool[1])[0]
            return (
                f"This reply waited {_minutes(quiet)} on {name} with nothing back, so "
                "OpenAlgo stopped it. Send your message again to try once more."
            )
        if quiet < SILENT_LIMIT_SECONDS:
            return None
        return (
            f"This reply sent nothing for {_minutes(quiet)}, so OpenAlgo stopped it. "
            "Send your message again to try once more."
        )

    def _repeated(self, name: str, args: Mapping[str, Any]) -> Notice | None:
        key = f"{name}\n{json.dumps(args, sort_keys=True, default=str)}"
        count = self._calls.pop(key, 0) + 1
        if count == 1 and len(self._calls) >= MAX_COUNTED_CALLS:
            self._calls.pop(next(iter(self._calls)))
        self._calls[key] = count
        if count not in REPEAT_NOTICE_AT:
            return None
        return Notice(
            level=NoticeLevel.WARNING,
            message=(
                f"The same call has run {count} times in this reply: {quoted_call(name, args)}. "
                "It may be stuck; Stop ends it."
            ),
        )


def quoted_call(name: str, args: Mapping[str, Any]) -> str:
    """``name(key=value, ...)`` with credentials masked, cut to :data:`QUOTE_MAX`."""
    shown = redact_arguments(args)
    inner = ", ".join(
        f"{key}={json.dumps(value, ensure_ascii=False, default=str)}"
        for key, value in shown.items()
    )
    call = f"{name}({inner})"
    return call if len(call) <= QUOTE_MAX else call[: QUOTE_MAX - 3] + "..."


def _minutes(seconds: float) -> str:
    whole = max(1, round(seconds / 60))
    return "1 minute" if whole == 1 else f"{whole} minutes"
