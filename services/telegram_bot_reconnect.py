"""When the Telegram bot tries Telegram again, and what the Telegram page reads.

The bot keeps trying to reach Telegram for as long as the trader has it
started. These are the pieces of that which need no thread or lock: how long
to wait before the next attempt, the log line for a failed one, and the
connection status the page shows while it settles.
"""

from __future__ import annotations

import math
import warnings
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import TYPE_CHECKING, TypedDict

if TYPE_CHECKING:
    from telegram.error import RetryAfter

#: Seconds before the second attempt; each failed attempt doubles the wait.
FIRST_RETRY_SECONDS = 10.0

#: The longest wait between two attempts after a network error.
MAX_RETRY_SECONDS = 300.0

#: The shortest wait, even when Telegram's flood control names less.
MIN_RETRY_SECONDS = 1.0

#: Doubling stops here: the wait has long reached its cap by then, and an
#: outage lasting days must not overflow the arithmetic.
_MAX_DOUBLINGS = 16


class ConnectionState(StrEnum):
    """Where the bot stands with Telegram."""

    STOPPED = "stopped"
    STOPPING = "stopping"
    CONNECTING = "connecting"
    RUNNING = "running"
    RETRYING = "retrying"
    FLOOD_CONTROL = "flood_control"
    TOKEN_REJECTED = "token_rejected"


class ConnectionStatus(TypedDict):
    """The ``connection`` field of the bot status the Telegram page reads.

    ``state`` is a :class:`ConnectionState` value. ``attempt`` counts the
    failed attempts to reach Telegram since the bot was started, and
    ``retry_in_seconds`` is the wait until the next one while ``state`` is
    ``retrying`` or ``flood_control`` (Telegram asked the bot to wait), else
    None.
    """

    state: str
    attempt: int
    retry_in_seconds: int | None


@dataclass(frozen=True)
class RetryWait:
    """The wait after a failed attempt to reach Telegram.

    Attributes:
        attempt: Failed attempts so far, this one included.
        retry_at: The ``time.monotonic()`` reading of the next attempt.
        flood_control: Telegram named the wait, so Start Bot cannot shorten it.
    """

    attempt: int
    retry_at: float
    flood_control: bool = False


def retry_delay(attempt: int) -> float:
    """Seconds to wait after the ``attempt``-th failed attempt in a row.

    Args:
        attempt: Failed attempts so far, counted from 1.

    Returns:
        10 seconds after the first, doubling each time, never above
        :data:`MAX_RETRY_SECONDS`.
    """
    doublings = min(max(attempt - 1, 0), _MAX_DOUBLINGS)
    return min(FIRST_RETRY_SECONDS * 2**doublings, MAX_RETRY_SECONDS)


def flood_control_delay(error: RetryAfter) -> float:
    """Seconds Telegram's flood control asked the bot to wait.

    Args:
        error: The flood-control answer.

    Returns:
        The wait Telegram named, at least :data:`MIN_RETRY_SECONDS`.
    """
    from telegram.warnings import PTBDeprecationWarning

    # python-telegram-bot 22.2 deprecated reading retry_after as a number and
    # warns on every read unless PTB_TIMEDELTA is set; the value is the same.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", PTBDeprecationWarning)
        named = error.retry_after
    seconds = named.total_seconds() if isinstance(named, timedelta) else float(named)
    return max(seconds, MIN_RETRY_SECONDS)


def retry_warning(*, resumed: bool, flood_control: bool, attempt: int, seconds: float) -> str:
    """The log line for a failed attempt to reach Telegram.

    Args:
        resumed: The bot is coming back after a restart rather than from a
            Start Bot press.
        flood_control: Telegram asked the bot to wait, rather than not
            answering.
        attempt: Failed attempts so far.
        seconds: The wait before the next attempt.

    Returns:
        One sentence naming the cause, the next attempt and what the trader
        can do now.
    """
    subject = "Telegram bot was running before the restart and" if resumed else "Telegram bot"
    if flood_control:
        return (
            f"{subject} was told by Telegram to wait before connecting (attempt {attempt}). "
            f"Trying again in {round(seconds)} s, as Telegram asked."
        )
    return (
        f"{subject} could not reach Telegram (attempt {attempt}). Trying again in "
        f"{round(seconds)} s; Start Bot on /telegram tries now."
    )


def flood_control_answer(seconds_left: float) -> str:
    """What Start Bot answers while Telegram's flood control holds the bot back.

    Args:
        seconds_left: The time left before the attempt Telegram allows.

    Returns:
        One sentence with the wait left, in whole seconds.
    """
    return (
        "Telegram asked the bot to wait before connecting again. It tries again on its "
        f"own in {max(1, math.ceil(seconds_left))} s."
    )


def describe_connection(
    *,
    running: bool,
    thread_alive: bool,
    stopping: bool,
    wait: RetryWait | None,
    token_rejected: bool,
    now: float,
) -> ConnectionStatus:
    """The connection status for the Telegram page.

    Args:
        running: The bot is polling Telegram.
        thread_alive: The bot's thread is alive: connecting, waiting to try
            again, or stopping.
        stopping: Stop Bot was pressed for the bot this thread runs.
        wait: The wait between two attempts, when the bot is in one.
        token_rejected: Telegram refused the token, which ended the attempts.
        now: The current ``time.monotonic()`` reading.

    Returns:
        The state, the failed attempts so far and the seconds to the next one.
    """
    if thread_alive and stopping:
        return {"state": ConnectionState.STOPPING.value, "attempt": 0, "retry_in_seconds": None}
    if thread_alive and not running and wait is not None:
        state = ConnectionState.FLOOD_CONTROL if wait.flood_control else ConnectionState.RETRYING
        return {
            "state": state.value,
            "attempt": wait.attempt,
            "retry_in_seconds": max(0, math.ceil(wait.retry_at - now)),
        }
    if running:
        state = ConnectionState.RUNNING
    elif thread_alive:
        state = ConnectionState.CONNECTING
    elif token_rejected:
        state = ConnectionState.TOKEN_REJECTED
    else:
        state = ConnectionState.STOPPED
    return {"state": state.value, "attempt": 0, "retry_in_seconds": None}
