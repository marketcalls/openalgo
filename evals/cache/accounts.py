"""Scratch accounts for the freshness cases: a user, an API key and a broker session, and spies on the feed.

Every name and secret here is made up per run and lives in the suite's
scratch databases. Build them after :func:`evals.common.world.prepare`.
"""

from __future__ import annotations

import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

BROKER = "zerodha"
OTHER_BROKER = "fyers"


@dataclass(frozen=True)
class Account:
    """One trader: login name and password, API key, broker session token and feed token."""

    name: str
    password: str
    api_key: str
    token: str
    feed_token: str


def init_databases() -> None:
    from database import auth_db, settings_db, traffic_db, user_db

    auth_db.init_db()
    user_db.init_db()
    settings_db.init_db()
    traffic_db.init_logs_db()


def semi_auto() -> Any:
    """The order mode an account reads back after a switch to semi-auto."""
    from database.order_mode import OrderMode

    return OrderMode.SEMI_AUTO


def clear_caches() -> None:
    """Empty every in-process cache an account case reads, so a case starts cold."""
    from database import auth_db, settings_db, user_db
    from utils import broker_keys

    for cache in (
        auth_db.auth_cache,
        auth_db.feed_token_cache,
        auth_db.broker_cache,
        auth_db.verified_api_key_cache,
        auth_db.invalid_api_key_cache,
        auth_db.order_mode_cache,
        auth_db._session_revocation_cache,
        user_db.username_cache,
    ):
        cache.clear()
    settings_db.clear_settings_cache()
    broker_keys.forget_logged_in_broker()
    for module in (auth_db, user_db, settings_db):
        module.db_session.remove()


def new_account(prefix: str, *, broker: str = BROKER) -> Account:
    """A user with a password, an API key and a stored broker session, all new."""
    from database import auth_db, user_db

    init_databases()
    tag = secrets.token_hex(4)
    account = Account(
        name=f"{prefix}-{tag}",
        password=f"Pw-{secrets.token_urlsafe(12)}-9a",
        api_key=secrets.token_hex(32),
        token=f"tok-{secrets.token_hex(8)}",
        feed_token=f"feed-{secrets.token_hex(8)}",
    )
    with quiet_feed():
        user_db.add_user(account.name, f"{account.name}@example.invalid", account.password)
        auth_db.upsert_api_key(account.name, account.api_key)
        auth_db.upsert_auth(
            account.name, account.token, broker, feed_token=account.feed_token, user_id="AB1234"
        )
    clear_caches()
    return account


@dataclass
class FeedSpy:
    """What a broker session change did to the shared feed: pool teardowns, order feeds, publishes."""

    pool_teardowns: list[tuple[Any, ...]] = field(default_factory=list)
    order_feed: list[tuple[str, Any]] = field(default_factory=list)
    published: list[tuple[str, str]] = field(default_factory=list)


@contextmanager
def quiet_feed(*, publish: bool = False) -> Iterator[FeedSpy]:
    """Record, rather than run, the feed teardown a token change starts.

    The pool teardown and the order feed would start broker adapters. The ZMQ
    publish goes to this run's own bus when ``publish`` is True, and is
    recorded either way.
    """
    import database.cache_invalidation as invalidation
    import services.order_update_service as order_updates
    import websocket_proxy.broker_factory as broker_factory

    spy = FeedSpy()
    publisher = invalidation.CacheInvalidationPublisher
    real_publish = publisher.publish_invalidation

    def record_publish(
        self: Any, user_id: str, cache_type: str = invalidation.ALL_CACHE_TYPE
    ) -> bool:
        spy.published.append((user_id, cache_type))
        return real_publish(self, user_id, cache_type) if publish else True

    def teardown(*args: Any, **kwargs: Any) -> int:
        spy.pool_teardowns.append(args)
        return 0

    def order_feed(kind: str) -> Any:
        def record(*args: Any, **kwargs: Any) -> bool:
            spy.order_feed.append((kind, args))
            return True

        return record

    with patched(
        (broker_factory, "cleanup_pools_for_user", teardown),
        (order_updates, "start_order_update_adapter", order_feed("start")),
        (order_updates, "stop_order_update_adapter", order_feed("stop")),
        (publisher, "publish_invalidation", record_publish),
    ):
        yield spy


@contextmanager
def patched(*swaps: tuple[Any, str, Any]) -> Iterator[None]:
    """Set each (owner, attribute, value) for the block and put every original back after it."""
    saved = [(owner, name, getattr(owner, name)) for owner, name, _value in swaps]
    for owner, name, value in swaps:
        setattr(owner, name, value)
    try:
        yield
    finally:
        for owner, name, original in reversed(saved):
            setattr(owner, name, original)


_app: Any = None


def auth_app() -> Any:
    """The real auth blueprint on a Flask app with Socket.IO, rate limits off, for logout and password change."""
    global _app
    if _app is None:
        import blueprints.auth as auth_routes
        from evals.common.app import blueprint_app
        from extensions import socketio
        from limiter import limiter

        limiter.enabled = False
        _app = blueprint_app(auth_routes.auth_bp, name="openalgo-evals-cache")
        socketio.init_app(_app)
    return _app


def signed_in(app: Any, account: Account) -> Any:
    """A test client whose session is logged in to ``account`` with its broker."""
    from evals.common.app import sign_in

    client = sign_in(app.test_client(), account.name)
    with client.session_transaction() as cookie:
        cookie["broker"] = BROKER
        cookie["session_id"] = secrets.token_hex(8)
    return client
