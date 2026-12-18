"""The API keys a trader saves for an engine (``EngineSpec.keys``), sealed in
OpenAlgo's vault under ``engine:<kind>:<variable>``.

Security invariant: a saved key reaches only the environment of the engine's
own children, for every purpose but its version probe; the vault masks it in
every log line; nothing here writes it to a file. A saved key that does not
open refuses the engine's turns rather than letting them run without it.
"""

from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass
from typing import Any

from flask import has_request_context

from database.agent_vault import SecretUnreadable
from services.agent.engines.spec import EngineKey, EngineSpec
from utils import real_threading
from utils.db_sessions import session_cleanup

#: How long the keys read from the vault are used before it is read again.
HELD_FOR_S = 300.0
MAX_KEY_CHARS = 1024
_KEY = re.compile(rf"[\x21-\x7e]{{8,{MAX_KEY_CHARS}}}")
_NO_KEYS = ("version", "path_probe", "kill")


class KeyRefused(Exception):
    """A key that was not saved or removed, with the sentence for the trader."""

    def __init__(self, sentence: str, status: int = 400) -> None:
        super().__init__(sentence)
        self.sentence = sentence
        self.status = status


@dataclass(frozen=True)
class _Held:
    values: dict[str, str]
    unreadable: tuple[str, ...]
    read_at: float


_held: dict[str, _Held] = {}
_lock = real_threading.Lock()


def key_of(spec: EngineSpec, env: str) -> EngineKey:
    """The key of ``spec`` read from ``env``.

    Raises:
        KeyRefused: 404 when ``spec`` takes no key by that name.
    """
    for key in spec.keys:
        if key.env == env:
            return key
    raise KeyRefused(f"{spec.title} takes no key named {env[:64]} in OpenAlgo.", 404)


def _read(spec: EngineSpec) -> _Held:
    from database import agent_db

    values: dict[str, str] = {}
    unreadable: list[str] = []
    for key in spec.keys:
        try:
            value = agent_db.read_secret(agent_db.engine_secret_name(spec.kind, key.env))
        except SecretUnreadable:
            unreadable.append(key.env)
            continue
        if value:
            values[key.env] = value
    return _Held(values, tuple(unreadable), time.monotonic())


def _held_for(spec: EngineSpec) -> _Held:
    if not spec.keys:
        return _Held({}, (), 0.0)
    with _lock:
        held = _held.get(spec.kind)
    if held is not None and time.monotonic() - held.read_at < HELD_FOR_S:
        return held
    if has_request_context():
        held = _read(spec)
    else:
        with session_cleanup():
            held = _read(spec)
    with _lock:
        _held[spec.kind] = held
    return held


def forget(kind: str | None = None) -> None:
    """Read the vault again for ``kind``, or for every engine."""
    with _lock:
        if kind is None:
            _held.clear()
        else:
            _held.pop(kind, None)


def for_child(spec: EngineSpec, purpose: str) -> dict[str, str]:
    """The saved keys a child of ``spec`` started for ``purpose`` gets: none for
    its version probe."""
    if purpose in _NO_KEYS:
        return {}
    return dict(_held_for(spec).values)


def signature(spec: EngineSpec) -> str:
    """Which keys are saved for ``spec`` and what they are, as a digest that
    changes with any of them and tells nothing of them."""
    held = _held_for(spec)
    digest = hashlib.sha256()
    for env in sorted(held.values):
        digest.update(f"{env}={held.values[env]}\n".encode())
    for env in held.unreadable:
        digest.update(f"{env}!\n".encode())
    return digest.hexdigest()


def refusal(spec: EngineSpec) -> str | None:
    """Why a turn of ``spec`` must not start because of a saved key, or None."""
    held = _held_for(spec)
    if not held.unreadable:
        return None
    provider = key_of(spec, held.unreadable[0]).provider
    return (
        f"The {provider} key saved for {spec.title} does not open on this install. "
        "Save it again in Agent settings, or remove it."
    )


def states(spec: EngineSpec) -> list[dict[str, Any]]:
    """``EngineKeyState`` for each key ``spec`` takes: whether one is saved and
    opens here, and its fingerprint, never the key."""
    from database import agent_db

    names = [agent_db.engine_secret_name(spec.kind, key.env) for key in spec.keys]
    rows = agent_db.describe_secrets(names)
    out: list[dict[str, Any]] = []
    for key, name in zip(spec.keys, names, strict=True):
        row = rows.get(name)
        readable = bool(row and row["readable"])
        out.append(
            {
                "env": key.env,
                "provider": key.provider,
                "saved": row is not None,
                "readable": readable if row is not None else None,
                "fingerprint": row["fingerprint"] if row is not None and readable else None,
            }
        )
    return out


def save(spec: EngineSpec, env: str, value: object) -> EngineKey:
    """Seal ``value`` as ``spec``'s key ``env``.

    Raises:
        KeyRefused: 404 for a name ``spec`` does not take, 400 for a value that
            is not one key, 500 when the vault saved nothing.
    """
    from database import agent_db

    key = key_of(spec, env)
    text = value.strip() if isinstance(value, str) else ""
    if not _KEY.fullmatch(text):
        raise KeyRefused(
            f"Paste the whole {key.provider} key: one line of 8 to {MAX_KEY_CHARS} "
            "characters, with no spaces."
        )
    saved, failure = agent_db.set_secret(agent_db.engine_secret_name(spec.kind, env), text)
    forget(spec.kind)
    if not saved:
        raise KeyRefused(failure or "OpenAlgo could not save the key. Try again.", 500)
    return key


def remove(spec: EngineSpec, env: str) -> EngineKey:
    """Remove ``spec``'s key ``env`` from the vault.

    Raises:
        KeyRefused: 404 for a name ``spec`` does not take, 500 when it stays.
    """
    from database import agent_db

    key = key_of(spec, env)
    name = agent_db.engine_secret_name(spec.kind, env)
    removed = agent_db.delete_secret(name)
    forget(spec.kind)
    if not removed and agent_db.has_secret(name):
        raise KeyRefused("OpenAlgo could not remove the key. Try again.", 500)
    return key
