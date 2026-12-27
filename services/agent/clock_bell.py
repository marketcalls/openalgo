"""The bell that wakes the agent clock before its next tick, when work arrives."""

from __future__ import annotations

import threading

from utils import real_threading
from utils.logging import get_logger

logger = get_logger(__name__)

_bell = threading.Event()


def ring() -> None:
    _bell.set()


def ring_from_any_thread() -> None:
    """:func:`ring` for a caller on a real thread, which may not touch the hub's own event."""
    try:
        real_threading.submit_to_hub(ring)
    except real_threading.HubQueueFull:
        logger.warning("The agent clock was not woken early; it runs on its next tick")


def wait(seconds: float) -> None:
    """Wait for a ring or ``seconds``, whichever comes first."""
    _bell.wait(seconds)
    _bell.clear()
