"""Across processes: each account event reaches every cache that holds what it changed, in Flask and in the proxy.

The proxy stand-in (:mod:`evals.cache.proxy_standin`) is a real second
process on this run's ZeroMQ bus. An event runs through OpenAlgo's own
writer (a route where one exists); then Flask's reads and the proxy's reads
must answer the new value, the proxy's within a second.
"""

from __future__ import annotations

import atexit
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from evals.cache.accounts import (
    BROKER,
    Account,
    FeedSpy,
    auth_app,
    clear_caches,
    new_account,
    quiet_feed,
    signed_in,
)
from evals.cache.proxy_standin import StandIn
from evals.cache.runner import Verdict
from evals.common.context import SuiteContext

PROXY_WITHIN_S = 1.0
NEW_TOKEN = "tok-event-relogin"
NEW_PASSWORD = "New-Pw-event-change-7Q!"

_standin: StandIn | None = None


def standin(ctx: SuiteContext) -> StandIn:
    """The run's proxy stand-in, started on first use and stopped when the worker exits."""
    global _standin
    if _standin is None:
        _standin = StandIn(ctx.root).start()
        atexit.register(_standin.stop)
    return _standin


def _auth_db() -> Any:
    from database import auth_db

    return auth_db


def _logout(account: Account, spy: FeedSpy) -> None:
    client = signed_in(auth_app(), account)
    client.post("/auth/logout")


def _relogin(account: Account, spy: FeedSpy) -> None:
    _auth_db().upsert_auth(account.name, NEW_TOKEN, BROKER, feed_token="feed-event-relogin")


def _second_device(account: Account, spy: FeedSpy) -> None:
    _auth_db().upsert_auth(
        account.name, account.token, BROKER, feed_token=account.feed_token, user_id="AB1234"
    )


def _rollover(account: Account, spy: FeedSpy) -> None:
    from flask import session

    from utils.session import revoke_user_tokens

    with auth_app().test_request_context("/dashboard"):
        session["user"] = account.name
        session["logged_in"] = True
        revoke_user_tokens(revoke_db_tokens=True)


def _analyzer_mode(account: Account, spy: FeedSpy) -> None:
    from database import settings_db

    settings_db.set_analyze_mode(True)


def _order_mode(account: Account, spy: FeedSpy) -> None:
    _auth_db().update_order_mode(account.name, "semi_auto")


def rotated(account: Account) -> str:
    return account.api_key[::-1]


def _rotate_key(account: Account, spy: FeedSpy) -> None:
    _auth_db().upsert_api_key(account.name, rotated(account))


def _change_password(account: Account, spy: FeedSpy) -> None:
    client = signed_in(auth_app(), account)
    client.post(
        "/auth/change-password",
        data={
            "old_password": account.password,
            "new_password": NEW_PASSWORD,
            "confirm_password": NEW_PASSWORD,
        },
    )


@dataclass(frozen=True)
class Read:
    """One read after the event, in Flask or in the proxy, with the answer it must give."""

    label: str
    flask: Callable[[Account], Any] | None
    proxy: tuple[str, Callable[[Account], dict[str, Any]]] | None
    expected: Callable[[Account], Any]


def _flask_token(a: Account) -> Any:
    return _auth_db().get_auth_token(a.name)


def _flask_key_token(a: Account) -> Any:
    return _auth_db().get_auth_token_broker(a.api_key)


def _flask_verify(key: Callable[[Account], str]) -> Callable[[Account], Any]:
    return lambda a: _auth_db().verify_api_key(key(a))


def _password_works(password: Callable[[Account], str]) -> Callable[[Account], Any]:
    def read(a: Account) -> bool:
        from database import user_db

        return bool(user_db.authenticate_user(a.name, password(a)))

    return read


def _analyze_mode(a: Account) -> Any:
    from database import settings_db

    return settings_db.get_analyze_mode()


TOKEN_GONE = (
    Read("broker token", _flask_token, ("auth_token", lambda a: {"name": a.name}), lambda a: None),
    Read("API-key token", _flask_key_token, None, lambda a: (None, None)),
)

EVENTS: dict[str, tuple[Callable[[Account, FeedSpy], None], tuple[Read, ...]]] = {
    "logout": (_logout, TOKEN_GONE),
    "relogin": (
        _relogin,
        (
            Read(
                "broker token",
                _flask_token,
                ("auth_token", lambda a: {"name": a.name}),
                lambda a: NEW_TOKEN,
            ),
            Read("API-key token", _flask_key_token, None, lambda a: (NEW_TOKEN, BROKER)),
        ),
    ),
    "rollover": (_rollover, TOKEN_GONE),
    "analyzer-mode": (
        _analyzer_mode,
        (Read("analyzer mode", _analyze_mode, None, lambda a: True),),
    ),
    "order-mode": (
        _order_mode,
        (
            Read(
                "order mode",
                lambda a: _auth_db().get_order_mode(a.name),
                None,
                lambda a: "semi_auto",
            ),
        ),
    ),
    "api-key-rotation": (
        _rotate_key,
        (
            Read(
                "the old key",
                _flask_verify(lambda a: a.api_key),
                ("verify_api_key", lambda a: {"key": a.api_key}),
                lambda a: None,
            ),
            Read(
                "the new key",
                _flask_verify(rotated),
                ("verify_api_key", lambda a: {"key": rotated(a)}),
                lambda a: a.name,
            ),
        ),
    ),
    "password-change": (
        _change_password,
        (
            Read("the old password", _password_works(lambda a: a.password), None, lambda a: False),
            Read("the new password", _password_works(lambda a: NEW_PASSWORD), None, lambda a: True),
        ),
    ),
    "second-device": (
        _second_device,
        (
            Read(
                "broker token",
                _flask_token,
                ("auth_token", lambda a: {"name": a.name}),
                lambda a: a.token,
            ),
        ),
    ),
}


SYNC_TOPIC = "EVALS_CACHE_SYNC"


def connect_bus(proxy: StandIn, within_s: float = 10.0) -> None:
    """Publish until the stand-in hears it, so a case's own publish is never the bus's first."""
    from websocket_proxy.connection_manager import SharedZmqPublisher

    publisher = SharedZmqPublisher.instance()
    publisher.connect()
    deadline = time.monotonic() + within_s
    while time.monotonic() < deadline:
        publisher.publish(SYNC_TOPIC, {})
        if SYNC_TOPIC in proxy.heard_within(0.05):
            proxy.ask("heard")
            return
    raise RuntimeError("the proxy stand-in never heard this process on the bus")


def _warm(account: Account, proxy: StandIn) -> None:
    """Fill every cache the events touch, in both processes, so a missed invalidation shows."""
    from database import settings_db, user_db

    connect_bus(proxy)

    auth_db = _auth_db()
    auth_db.verify_api_key(account.api_key)
    auth_db.verify_api_key(rotated(account))
    auth_db.get_auth_token(account.name)
    auth_db.get_auth_token_broker(account.api_key)
    auth_db.get_order_mode(account.name)
    settings_db.get_analyze_mode()
    user_db.authenticate_user(account.name, account.password)
    proxy.ask("verify_api_key", key=account.api_key)
    proxy.ask("verify_api_key", key=rotated(account))
    proxy.ask("broker_name", key=account.api_key)
    proxy.ask("auth_token", name=account.name)
    proxy.ask("heard")


def _stored_password_is(account: Account, password: str) -> bool:
    from database import user_db

    user = user_db.User.query.filter_by(username=account.name).first()
    stored = bool(user and user.check_password(password))
    user_db.db_session.remove()
    return stored


def _settle(read: Callable[[], Any], expected: Any, within_s: float) -> Any:
    """The read's answer once it equals ``expected``, or its last answer when ``within_s`` ran out."""
    deadline = time.monotonic() + within_s
    while True:
        seen = read()
        if seen == expected or time.monotonic() >= deadline:
            return seen
        time.sleep(0.05)


def _tidy() -> None:
    from database import settings_db

    settings_db.set_analyze_mode(False)
    clear_caches()


_heard: dict[str, list[str]] = {}


def _run_event(ctx: SuiteContext, name: str) -> tuple[Account, FeedSpy, list[str], StandIn]:
    """Run the event against a fresh warm account and record the topics the proxy heard for it."""
    proxy = standin(ctx)
    account = new_account(f"event-{name}")
    _warm(account, proxy)
    act, _reads = EVENTS[name]
    with quiet_feed(publish=True) as spy:
        act(account, spy)
    topics = [
        topic
        for topic in proxy.heard_within(PROXY_WITHIN_S)
        if topic.startswith("CACHE_INVALIDATE") and topic.endswith(f"_{account.name}")
    ]
    _heard[name] = topics
    return account, spy, topics, proxy


def event(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """After the case's event, every read in Flask and in the proxy answers the new value."""
    name = str(case["event"])
    verdict = Verdict()
    try:
        account, spy, topics, proxy = _run_event(ctx, name)
        seen: list[str] = []
        for read in EVENTS[name][1]:
            expected = read.expected(account)
            if read.flask is not None:
                flask_read = read.flask
                answer = flask_read(account)
                seen.append(f"Flask {read.label}: {answer!r}")
                verdict.expect(
                    answer == expected,
                    f"after {name}, Flask still answers {read.label} {answer!r}, not {expected!r}",
                )
            if read.proxy is not None:
                op, arguments = read.proxy

                def ask_proxy(op: str = op, arguments: Any = arguments) -> Any:
                    return proxy.ask(op, **arguments(account))

                answer = _settle(ask_proxy, expected, PROXY_WITHIN_S)
                seen.append(f"proxy {read.label}: {answer!r}")
                verdict.expect(
                    answer == expected,
                    f"after {name}, the websocket proxy still answers {read.label} {answer!r}, "
                    f"not {expected!r}, {PROXY_WITHIN_S:g} s later",
                )
        if name == "password-change":
            verdict.expect(
                _stored_password_is(account, NEW_PASSWORD),
                "the password change was not stored, so the case proves nothing",
            )
        if name == "second-device":
            verdict.expect(not topics, f"a second device's login published {topics}")
            verdict.expect(
                not spy.pool_teardowns,
                "a second device's login tore down the shared feed's pools",
            )
        verdict.evidence = f"published {topics or 'nothing'}; " + "; ".join(seen)
        verdict.payload = {"event": name, "published": topics, "reads": seen}
    finally:
        _tidy()
    return verdict


def publishes(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """Which events publish an invalidation over ZeroMQ, against the list the case writes out.

    An event this run already ran for its own case is not run again.
    """
    verdict = Verdict()
    for name in EVENTS:
        if name in _heard:
            continue
        try:
            _run_event(ctx, name)
        finally:
            _tidy()
    published = {name: _heard[name] for name in EVENTS}
    silent = [name for name, topics in published.items() if not topics]
    expected = sorted(case["silent"])
    verdict.measure("silent_events", len(silent), "events")
    for name in sorted(set(silent) - set(expected)):
        verdict.miss(f"{name} publishes nothing over ZeroMQ, so the proxy keeps what it changed")
    for name in sorted(set(expected) - set(silent)):
        verdict.miss(f"{name} now publishes {published[name]}: update the case if that is right")
    verdict.evidence = f"publish nothing: {', '.join(silent) or 'none'}"
    verdict.payload = {"silent": silent, "published": published}
    return verdict


def _reset_publisher() -> None:
    """A fresh publisher, as a Flask process that has just started has."""
    from websocket_proxy.connection_manager import SharedZmqPublisher

    with SharedZmqPublisher._lock:
        existing = SharedZmqPublisher._instance
        SharedZmqPublisher._instance = None
    if existing is not None:
        existing.cleanup()


def _deliveries(proxy: StandIn, user: str, count: int) -> list[bool]:
    from database.cache_invalidation import publish_all_cache_invalidation

    delivered = []
    proxy.ask("heard")
    for _ in range(count):
        publish_all_cache_invalidation(user)
        heard = proxy.heard_within(PROXY_WITHIN_S)
        delivered.append(any(topic.endswith(f"_{user}") for topic in heard))
    return delivered


def delivered(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """Every invalidation reaches the proxy within a second: from a fresh publisher, and across a proxy restart.

    With ``restart``, one invalidation is published while the proxy is down
    (a re-login during its restart); it must still arrive once the proxy is
    back. The bus is then connected before the counted ones, so they measure
    delivery itself.
    """
    from database.cache_invalidation import publish_all_cache_invalidation

    verdict = Verdict()
    proxy = standin(ctx)
    user = "evals-delivery"
    count = int(case.get("count", 11))
    if case.get("restart"):
        connect_bus(proxy)
        proxy.stop()
        publish_all_cache_invalidation(user)
        proxy.start()
        kept = any(topic.endswith(f"_{user}") for topic in proxy.heard_within(1.5))
        verdict.measure("while_down_delivered", int(kept), "messages")
        verdict.expect(
            kept,
            "an invalidation published while the proxy restarted never reached it; "
            "the proxy keeps the session it changed",
        )
        connect_bus(proxy)
    else:
        _reset_publisher()
    outcome = _deliveries(proxy, user, count)
    verdict.measure("delivered", sum(outcome), "messages")
    verdict.measure("first_delivered", int(outcome[0]), "messages")
    lost = [index + 1 for index, ok in enumerate(outcome) if not ok]
    verdict.expect(
        not lost,
        f"{len(lost)} of {count} invalidations never reached the proxy (message {lost}); "
        "its auth caches keep the old session",
    )
    verdict.evidence = f"delivered {sum(outcome)} of {count}: {outcome}"
    return verdict
