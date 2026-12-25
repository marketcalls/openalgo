"""This OpenAlgo install's own name among the installs that share an account's engine folders.

Two OpenAlgo installs under one account share the scratch root. An engine whose
data belongs to one install alone (``EngineSpec.private_home_per_instance``)
keeps it under this name, so neither install reads or deletes the other's.
"""

from __future__ import annotations

import re
import secrets

from utils import real_threading

INSTANCE = re.compile(r"[0-9a-f]{12}")

_lock = real_threading.Lock()
_known: str | None = None


class InstanceUnknown(Exception):
    """The install's name could not be read or stored."""


def instance_id() -> str:
    """The name stored for this install, made once on first use.

    Raises:
        InstanceUnknown: The settings table could not be read or written, or
            holds a value of another shape.
    """
    global _known
    with _lock:
        if _known is not None:
            return _known
    from database import agent_db

    stored = agent_db.setting_once(agent_db.SETTING_ENGINE_INSTANCE, secrets.token_hex(6))
    if stored is None or not INSTANCE.fullmatch(stored):
        raise InstanceUnknown("this install's engine name could not be read")
    with _lock:
        _known = stored
    return stored


def forget() -> None:
    """Forget the name read in this process. For tests."""
    global _known
    with _lock:
        _known = None
