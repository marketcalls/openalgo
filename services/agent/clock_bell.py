"""The bell that wakes the agent clock before its next tick, when work arrives."""

from __future__ import annotations

import threading

_bell = threading.Event()


def ring() -> None:
    _bell.set()


def wait(seconds: float) -> None:
    """Wait for a ring or ``seconds``, whichever comes first."""
    _bell.wait(seconds)
    _bell.clear()
