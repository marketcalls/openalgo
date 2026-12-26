"""Loads any broker's real plugin over a fake network, for tests of what it sends."""

from __future__ import annotations

import contextlib
import copy
import importlib
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from types import ModuleType, SimpleNamespace

import httpx
import pytest

import restx_api  # noqa: F401  loads the services in the order the app does

# isort: split

from utils import httpx_client
from utils.lazy import LazyInit

TOKEN = "3045"


def fake_sleep_here(monkeypatch: pytest.MonkeyPatch, fake: Callable[[float], object]) -> None:
    """Fake ``time.sleep`` for the calling thread; threads of other tests keep the real one."""
    here, real = threading.get_ident(), time.sleep

    def sleep(seconds: float) -> None:
        (fake if threading.get_ident() == here else real)(seconds)

    monkeypatch.setattr(time, "sleep", sleep)


class _Payload(dict):
    """A broker's order payload: whatever field a plugin reads is there."""

    def __missing__(self, key: str) -> str:
        return "1"


class _MasterContract:
    """A master contract that has one row for every symbol."""

    def __enter__(self) -> _MasterContract:
        return self

    def __exit__(self, *_error: object) -> None:
        return None

    def __getattr__(self, _name: str) -> Callable[..., _MasterContract]:
        return lambda *_args, **_kwargs: self

    def first(self) -> SimpleNamespace:
        return SimpleNamespace(brsymbol="SBIN", token=TOKEN, lotsize=1, exchange="NSE")

    def count(self) -> int:
        return 1


def _keep_bookings_in_the_test(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """Let a pacer book turns in a copy of its state, which ends with the test.

    A test that skips the waits books turns ahead of the real clock. Under
    gthread the pacer refuses a request whose turn is too far away.
    """
    for part in ("rate_limiter", "rate_limit"):
        module = sys.modules.get(f"broker.{name}.api.{part}")
        if module is None:
            continue
        limiters = [value for value in vars(module).values() if hasattr(value, "_reserved")]
        for owner in (module, *limiters):
            for key, value in list(vars(owner).items()):
                is_state = key.startswith("_") and not key.startswith("__")
                if is_state and isinstance(value, dict | deque | set | float):
                    # A table of limiters holds locks, which cannot be copied.
                    with contextlib.suppress(TypeError):
                        monkeypatch.setattr(owner, key, copy.deepcopy(value))


def load_plugin(monkeypatch: pytest.MonkeyPatch, name: str, part: str = "order_api") -> ModuleType:
    """One module of a plugin's ``api``, with its symbol and account lookups answered."""
    import database.auth_db as auth_db
    import database.token_db as token_db

    is_dhan = name.startswith("dhan")
    monkeypatch.setenv("BROKER_API_KEY", "ID:::KEY" if is_dhan else "USER01:::CLIENT01:::CODE01")
    monkeypatch.setenv("BROKER_API_SECRET", "SECRET01")
    module = importlib.import_module(f"broker.{name}.api.{part}")
    _keep_bookings_in_the_test(monkeypatch, name)
    lookups = {
        "get_br_symbol": lambda *_args: "SBIN-EQ",
        "get_token": lambda *_args: TOKEN,
        "get_oa_symbol": lambda *_args: "SBIN",
        "transform_data": lambda data, *_args, **_kwargs: _Payload(quantity=data["quantity"]),
        "resolve_instrument": lambda *_args: SimpleNamespace(
            instrumenttype="SPOT", brsymbol="B-SBIN", lotsize=1
        ),
        "_resolve_lotsize": lambda *_args: (1, None),
        "resolve_uid": lambda *_args: "USER01",
        "get_user_id": lambda *_args: "USER01",
        "verify_api_key": lambda *_args: "user",
    }
    for lookup, fake in lookups.items():
        for owner in (module, token_db, auth_db):
            if hasattr(owner, lookup):
                monkeypatch.setattr(owner, lookup, fake)
    # A plugin's own pacing outlives a test: it counts in module state.
    for pacer in ("consume", "apply_rate_limit"):
        if hasattr(module, pacer):
            monkeypatch.setattr(module, pacer, lambda *_args, **_kwargs: None)
    if name == "coindcx":
        import broker.coindcx.api.client as coindcx_client

        monkeypatch.setattr(coindcx_client, "consume", lambda *_args: None)
        monkeypatch.setattr(coindcx_client, "penalize", lambda *_args: 1.0)
    if name == "groww":
        import broker.groww.database.master_contract_db as master

        monkeypatch.setattr(master, "db_session", _MasterContract)
    return module


def use_network(
    monkeypatch: pytest.MonkeyPatch, answer: Callable[[httpx.Request], httpx.Response]
) -> None:
    """Answer every request of the shared client, below its own transport and hooks."""

    def respond(_transport: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        request.read()
        response = answer(request)
        response.request = request
        return response

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", respond)
    client = LazyInit(httpx_client._create_http_client, name="fake")
    monkeypatch.setattr(httpx_client, "_client", client)
