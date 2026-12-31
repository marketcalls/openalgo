"""OpenCode's sign-ins as the trader knows them, and how each last failed.

opencode 1.19.6 answers each model through one sign-in, named by the model id's
provider: ``opencode/<model>`` through OpenCode Zen and ``opencode-go/<model>``
through OpenCode Go, both OpenCode's own. ``opencode auth list`` shows each
stored sign-in by its models.dev name ("OpenCode", "OpenCode Go", "OpenAI",
"Baseten"), which in lower case with dashes for spaces is the provider id.

This module keeps the sign-ins the last listing gave, by name and type only,
and in memory the last failure real turns met on each provider. A turn on that
provider that answers clears it, and so does any change of sign-ins.
"""

from __future__ import annotations

import time
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from typing import Any

from utils import real_threading

TITLE = "OpenCode"
OWN = {"opencode": "OpenCode Zen", "opencode-go": "OpenCode Go"}

#: What each failure says, next to its sign-in's models.
FAILURE_WORDS = {
    "key_expired": "key expired",
    "key_refused": "key refused",
    "plan": "plan or subscription refused",
    "free_limit": "free usage limit reached",
    "limit": "usage limit reached",
}


@dataclass(frozen=True)
class SignIn:
    """One sign-in ``opencode auth list`` showed: ``name`` as the trader knows it,
    ``product`` without what kind of sign-in it is, ``type`` ``api``, ``oauth``
    or ``wellknown``."""

    provider: str
    name: str
    product: str
    type: str


@dataclass(frozen=True)
class Failure:
    """The last failure of a real turn on one provider, one of
    :data:`FAILURE_WORDS`, at ``at`` (``time.time()``)."""

    reason: str
    at: float


@dataclass
class _State:
    lock: Any = field(default_factory=real_threading.Lock)
    signins: tuple[SignIn, ...] = ()
    failures: dict[str, Failure] = field(default_factory=dict)


_STATE = _State()


def provider_id(name: str) -> str:
    return "-".join(name.lower().split())


def _shown(provider: str, name: str, kind: str) -> str:
    if provider in OWN:
        return OWN[provider]
    if provider == "openai" and kind == "oauth":
        return "OpenAI (ChatGPT)"
    return name


def remember(rows: Iterable[tuple[str, str]]) -> None:
    """Keep the sign-ins one listing gave as ``(name, type)`` rows. A change of
    sign-ins forgets every failure, since a new key may have fixed it."""
    remember_providers((provider_id(name), name, kind) for name, kind in rows)


def remember_providers(rows: Iterable[tuple[str, str, str]]) -> None:
    """:func:`remember` for a listing that names each provider's id, as
    ``(provider, name, type)`` rows."""
    signins = tuple(
        SignIn(provider, _shown(provider, name, kind), OWN.get(provider, name), kind)
        for provider, name, kind in rows
    )
    with _STATE.lock:
        if signins != _STATE.signins:
            _STATE.failures.clear()
        _STATE.signins = signins


def forget() -> None:
    with _STATE.lock:
        _STATE.signins = ()
        _STATE.failures.clear()


def signins() -> tuple[SignIn, ...]:
    with _STATE.lock:
        return _STATE.signins


def provider_of(model: str | None) -> str | None:
    return model.split("/", 1)[0] if model and "/" in model else None


def name_of(provider: str) -> str:
    """The sign-in ``provider`` answers through, as the trader knows it."""
    if provider in OWN:
        return OWN[provider]
    for signin in signins():
        if signin.provider == provider:
            return signin.name
    return provider


def missing(model: str, listed: Collection[str]) -> str | None:
    """The sign-in ``model`` answers through when the last listing has none for
    its provider and ``listed`` does not offer it, by name; else None. OpenCode
    Zen's free models are listed with no sign-in, so they never miss one."""
    provider = provider_of(model)
    if provider is None or model in listed:
        return None
    if any(signin.provider == provider for signin in signins()):
        return None
    return name_of(provider)


def short(model: str) -> str:
    """``model`` without its provider."""
    return model.split("/", 1)[1] if "/" in model else model


def label(model: str) -> str:
    """``model`` by its sign-in: "OpenCode Zen: gpt-6.2-astra"."""
    provider = provider_of(model)
    return f"{name_of(provider)}: {short(model)}" if provider else model


def row_name(model: str | None) -> str:
    """The name an added model row gets: OpenCode's own sign-ins name OpenCode,
    another provider's says it runs through OpenCode."""
    if model is None:
        return f"{TITLE}: its default model"
    if provider_of(model) in OWN:
        return label(model)
    return f"{TITLE} via {label(model)}"


def shown_row_name(stored: str, model: str | None) -> str:
    """The name a row shows: :func:`row_name` while it still has the name OpenAlgo
    gave it when it was added, so a renamed row keeps the trader's name."""
    given = {f"{TITLE}: {model}", row_name(model)} if model else {row_name(model)}
    return row_name(model) if stored in given else stored


def record(model: str | None, reason: str | None) -> None:
    """How a real turn on ``model`` ended for its sign-in: one of
    :data:`FAILURE_WORDS`, or None when it answered."""
    provider = provider_of(model)
    if provider is None:
        return
    with _STATE.lock:
        if reason is None:
            _STATE.failures.pop(provider, None)
        elif reason in FAILURE_WORDS:
            _STATE.failures[provider] = Failure(reason, time.time())


def others(provider: str | None) -> list[str]:
    """The other sign-ins, by product, in the listing's order."""
    return [signin.product for signin in signins() if signin.provider != provider]


def snapshot() -> list[dict[str, object]]:
    """Each sign-in, and each provider a failure was met on, by name and type
    only, with its last failure."""
    with _STATE.lock:
        listed = list(_STATE.signins)
        failures = dict(_STATE.failures)
    rows: list[dict[str, object]] = []
    for signin in listed:
        rows.append(
            _row(signin.provider, signin.name, signin.type, failures.pop(signin.provider, None))
        )
    for provider, failure in failures.items():
        rows.append(_row(provider, name_of(provider), None, failure))
    return rows


def _row(provider: str, name: str, kind: str | None, failure: Failure | None) -> dict[str, object]:
    return {
        "provider": provider,
        "name": name,
        "type": kind,
        "failure": None
        if failure is None
        else {"reason": failure.reason, "words": FAILURE_WORDS[failure.reason], "at": failure.at},
    }
