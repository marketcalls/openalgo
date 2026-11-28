"""Devices across the daily 03:00 IST logout.

Design: docs/prd/device-auth.md, "Independence from the daily 03:00 logout".
The logout is applied by the first browser request after the boundary:
``check_session_expiry`` (app.py) finds the cookie's login older than the
boundary and calls ``revoke_user_tokens(revoke_db_tokens=True)``, which
publishes ``CACHE_INVALIDATE_ALL`` and revokes the stored broker token. A
device grant is independent of both the web session and the broker session:
the logout never signs a device out, and afterwards a device behaves exactly as
the same API-key client does, on /api/v1 and on the WebSocket. Crypto installs
never run the logout.

Everything here is the real code against scratch databases: the expiry hook is
the one in app.py (lifted out of ``create_app`` unchanged), ``upsert_auth``,
``revoke_user_tokens``, the API-key and device verifiers, the proxy's handlers
and its ZeroMQ listener. Only the broker (adapter factory), the ZeroMQ socket
and the Socket.IO emitter are stand-ins, and the IST wall clock of
``utils.session`` is frozen as in test/test_websocket_session_expiry.py.

The /api/v1 comparisons need the gate of plan Task 17
(``utils.device_auth.api_gate``); they skip until it is present.
"""

from __future__ import annotations

import ast
import asyncio
import importlib
import json
import logging
from datetime import datetime as real_datetime
from pathlib import Path
from unittest.mock import Mock

import pytest
import pytz
from flask import Blueprint, Flask
from flask import session as flask_session
from flask_restx import Api
from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.pool import NullPool

import database.auth_db as auth_db
import extensions
import utils.session as session_utils
from database import device_auth_db as db
from services import device_auth_service as svc
from test.test_device_auth_db import bind_device_db
from test.test_device_auth_grants import signed_in_device
from test.test_device_auth_tokens import oauth_store  # noqa: F401
from utils import broker_keys, jsonl_audit, oauth_keys
from utils.device_auth import audit, client_ip, tokens
from websocket_proxy import device_auth as ws_device
from websocket_proxy import server as proxy_server
from websocket_proxy.server import WebSocketProxy

ROOT = Path(__file__).resolve().parents[1]
IST = pytz.timezone("Asia/Kolkata")
USER = "trader"
BROKER = "zerodha"
CRYPTO_BROKER = "deltaexchange"
API_KEY = "3f6b1c9e2d4a8b7c0e5f1a2b3c4d5e6f7a8b9c0d1e2f3a4b5c6d7e8f9a0b1c2d"
LAN_DEVICE = "192.168.1.23"
NO_BROKER = {
    "status": "error",
    "code": "BROKER_ERROR",
    "message": "No broker configuration found for user",
}
CREDENTIALS_CHANGED = (1012, "Broker credentials changed")

#: The four endpoints the design names, with a valid body less the key.
ENDPOINTS = (
    ("/api/v1/quotes", {"symbol": "SBIN", "exchange": "NSE"}),
    ("/api/v1/funds", {}),
    ("/api/v1/orderbook", {}),
    (
        "/api/v1/placeorder",
        {
            "strategy": "Test",
            "symbol": "SBIN",
            "action": "BUY",
            "exchange": "NSE",
            "pricetype": "MARKET",
            "product": "MIS",
            "quantity": "1",
        },
    ),
)
LOGGED_OUT_REPLY = {"status": "error", "message": "Invalid openalgo apikey"}


def ist(*args) -> real_datetime:
    return IST.localize(real_datetime(*args))


BEFORE = ist(2026, 11, 28, 2, 50)
AFTER = ist(2026, 11, 28, 3, 5)


# --- fixtures -------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def device_env(monkeypatch, tmp_path, oauth_store):  # noqa: F811
    for key in ("DEVICE_AUTH_ENABLED", "DEVICE_AUTH_WRITE_ENABLED", "DEVICE_AUTH_TRUSTED_PROXIES"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("DISABLE_SESSION_EXPIRY", "false")
    monkeypatch.delenv("SESSION_EXPIRY_TIME", raising=False)
    monkeypatch.setattr(client_ip, "_docker_gateway", lambda: None)
    monkeypatch.setattr(svc, "_has_api_key", lambda username: True)
    monkeypatch.setattr(svc, "publish_device_revoked", lambda gid, user: True)
    monkeypatch.setattr(audit, "_log", jsonl_audit.BoundedJsonlLog(tmp_path / "audit.jsonl"))
    svc._reset_caches_for_tests()
    engine, session = bind_device_db(monkeypatch, tmp_path)
    oauth_keys.ensure_signing_key()
    yield
    # A last use handed to the proxy's writer lands in this test's database.
    ws_device._flush_uses_for_tests()
    svc._reset_caches_for_tests()
    session.remove()
    engine.dispose()


def _clear_auth_caches():
    for cache in (
        auth_db.auth_cache,
        auth_db.feed_token_cache,
        auth_db.broker_cache,
        auth_db.verified_api_key_cache,
        auth_db.invalid_api_key_cache,
        auth_db.order_mode_cache,
        auth_db._session_revocation_cache,
    ):
        cache.clear()
    broker_keys.forget_logged_in_broker()


@pytest.fixture(autouse=True)
def auth_store(monkeypatch, tmp_path):
    """The broker session and the API key in a scratch database, never db/openalgo-test.db."""
    engine = create_engine(
        f"sqlite:///{tmp_path / 'auth.db'}",
        poolclass=NullPool,
        connect_args={"check_same_thread": False},
    )
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    original_query = auth_db.Base.__dict__["query"]
    monkeypatch.setattr(auth_db, "engine", engine)
    monkeypatch.setattr(auth_db, "db_session", session)
    auth_db.Base.query = session.query_property()
    auth_db.Base.metadata.create_all(bind=engine)
    _clear_auth_caches()
    try:
        yield session
    finally:
        session.remove()
        engine.dispose()
        auth_db.Base.query = original_query
        _clear_auth_caches()


class Bus:
    """The ZeroMQ publisher both the cache invalidation and the sign-out use."""

    def __init__(self):
        self.sent = []

    def connect(self):
        return 5555

    def publish(self, topic, message):
        self.sent.append((topic, message))

    def take(self):
        sent, self.sent = self.sent, []
        return sent


@pytest.fixture(autouse=True)
def bus(monkeypatch):
    from websocket_proxy import connection_manager

    publisher = Bus()
    monkeypatch.setattr(
        connection_manager.SharedZmqPublisher, "instance", classmethod(lambda cls: publisher)
    )
    return publisher


@pytest.fixture(autouse=True)
def quiet_side_effects(monkeypatch):
    """What a logout and a login reach beyond the token: caches, Socket.IO, order feeds."""

    class FakeSocketIO:
        def __init__(self):
            self.emitted = []

        def emit(self, event, payload=None, **kwargs):
            self.emitted.append(event)

    socketio = FakeSocketIO()
    monkeypatch.setattr(extensions, "socketio", socketio)
    monkeypatch.setattr("database.master_contract_cache_hook.clear_cache_on_logout", lambda: None)
    monkeypatch.setattr("database.settings_db.clear_settings_cache", lambda: None)
    monkeypatch.setattr("database.telegram_db.clear_telegram_cache", lambda: None)
    monkeypatch.setattr(
        "services.order_update_service.start_order_update_adapter", lambda *a, **k: True
    )
    monkeypatch.setattr("services.order_update_service.stop_order_update_adapter", lambda *a: None)
    return socketio


@pytest.fixture
def clock(monkeypatch):
    """Set the IST wall clock that utils.session reads."""

    def set_to(moment: real_datetime) -> None:
        class Frozen(real_datetime):
            @classmethod
            def now(cls, tz=None):
                return moment.astimezone(tz) if tz else moment.replace(tzinfo=None)

        monkeypatch.setattr(session_utils, "datetime", Frozen)

    return set_to


@pytest.fixture(autouse=True)
def web_session(monkeypatch):
    """Every call of the web session's checks, so device paths can be shown to make none."""
    calls = []
    real_valid = session_utils.is_session_valid
    real_check = session_utils.check_session_validity

    def is_session_valid():
        calls.append("is_session_valid")
        return real_valid()

    def check_session_validity(f):
        calls.append("check_session_validity")
        return real_check(f)

    monkeypatch.setattr(session_utils, "is_session_valid", is_session_valid)
    monkeypatch.setattr(session_utils, "check_session_validity", check_session_validity)
    return calls


def _log_in_broker(broker=BROKER, token="broker-token-day-1"):
    assert auth_db.upsert_auth(USER, token, broker) is not None


@pytest.fixture
def trader(auth_store, bus):
    """The trader's API key and a broker session from yesterday's login."""
    auth_db.upsert_api_key(USER, API_KEY)
    _log_in_broker()
    bus.take()
    _clear_auth_caches()
    return USER


def _auth_row():
    auth_db.db_session.remove()
    return auth_db.Auth.query.filter_by(name=USER).one()


# --- the real expiry hook from app.py -------------------------------------------------


def _check_session_expiry():
    """app.py's check_session_expiry, lifted out of create_app unchanged."""
    tree = ast.parse((ROOT / "app.py").read_text(encoding="utf-8"))
    factory = next(
        n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "create_app"
    )
    hook = next(
        n
        for n in ast.walk(factory)
        if isinstance(n, ast.FunctionDef) and n.name == "check_session_expiry"
    )
    hook.decorator_list = []
    module = ast.Module(body=[hook], type_ignores=[])
    namespace = {"session": flask_session, "logger": logging.getLogger("test.daily_logout")}
    exec(compile(module, str(ROOT / "app.py"), "exec"), namespace)  # noqa: S102
    return namespace["check_session_expiry"]


def _browser_app():
    app = Flask(__name__)
    app.secret_key = "daily-logout-test"
    app.before_request(_check_session_expiry())

    @app.route("/dashboard")
    def dashboard():
        return "ok"

    return app


def _browser_from(login_at: real_datetime):
    client = _browser_app().test_client()
    with client.session_transaction() as sess:
        sess["logged_in"] = True
        sess["user"] = USER
        sess["broker"] = BROKER
        sess["session_id"] = "browser-from-yesterday"
        sess["login_time"] = login_at.isoformat()
    return client


def _first_request_after_the_boundary(clock):
    """The browser from 02:50 IST asks for a page at 03:05 IST."""
    client = _browser_from(BEFORE)
    clock(AFTER)
    response = client.get("/dashboard")
    assert response.status_code == 200
    return client


# --- device table snapshots -----------------------------------------------------------


def _device_rows():
    session = db.db_session
    session.expire_all()
    rows = {}
    for model in (db.DeviceAuthorization, db.DeviceGrant, db.DeviceRefreshToken):
        rows[model.__tablename__] = [
            {column.name: getattr(row, column.name) for column in model.__table__.columns}
            for row in session.query(model).order_by(model.id).all()
        ]
    session.remove()
    return rows


def _refresh(body):
    return svc.refresh(
        refresh_token=body["refresh_token"], client_id="openalgo-mobile", scope=None, ip=LAN_DEVICE
    )


# --- the proxy ----------------------------------------------------------------------------


class FakeSocket:
    def __init__(self, peer=LAN_DEVICE):
        self.remote_address = (peer, 50000)
        self.request = None
        self.sent = []
        self.closed = None

    async def send(self, text):
        self.sent.append(json.loads(text))

    async def close(self, code=1000, reason=""):
        self.closed = (code, reason)


class Adapters:
    """The broker adapter factory: every adapter connects."""

    def __init__(self, monkeypatch):
        self.created = []
        monkeypatch.setattr(proxy_server, "create_broker_adapter", self._create)

    def _create(self, broker_name):
        adapter = Mock()
        adapter.connected = True
        adapter.initialize.return_value = {"status": "success"}
        adapter.connect.return_value = {"status": "success"}
        adapter.is_auth_error.return_value = False
        self.created.append(broker_name)
        return adapter


@pytest.fixture
def adapters(monkeypatch):
    return Adapters(monkeypatch)


def _proxy():
    proxy = WebSocketProxy.__new__(WebSocketProxy)
    proxy.clients = {}
    proxy.subscriptions = {}
    proxy.broker_adapters = {}
    proxy.user_mapping = {}
    proxy._invalidated_clients = set()
    proxy.user_broker_mapping = {}
    proxy.subscription_index = {}
    proxy.order_subscribers = {}
    proxy.last_tick_time = {}
    proxy.last_message_time = {}
    proxy.auth_kind = {}
    proxy.device_sockets = {}
    proxy._device_auth_failures = {}
    proxy.running = True
    proxy._cleanup_stale_throttle_entries = lambda: None
    proxy._log_stale_adapters = lambda: None
    return proxy


async def _settle():
    for _ in range(3):
        await asyncio.sleep(0)


async def _authenticate(proxy, client_id, **message):
    proxy.clients[client_id] = FakeSocket()
    proxy.subscriptions[client_id] = set()
    await proxy.process_client_message(client_id, json.dumps({"action": "authenticate", **message}))
    await _settle()
    return proxy.clients[client_id]


async def _deliver(proxy, published):
    """Run the proxy's own ZeroMQ listener over what the web process published."""
    queue = [[topic.encode(), json.dumps(message).encode()] for topic, message in published]

    class FakeSub:
        async def recv_multipart(self):
            if queue:
                return queue.pop(0)
            proxy.running = False
            raise TimeoutError

    proxy.socket = FakeSub()
    proxy.running = True
    await proxy.zmq_listener()
    proxy.running = True
    await _settle()


async def _disconnect(proxy, *client_ids):
    for client_id in client_ids:
        await proxy.cleanup_client(client_id)


# --- the grant survives the logout job ----------------------------------------------------


def test_the_logout_job_never_touches_a_device(trader, clock, bus, web_session):
    body = signed_in_device()
    access = body["access_token"]
    grant_id = body["device_id"]
    before = _device_rows()

    _first_request_after_the_boundary(clock)

    # The logout ran: the broker token is revoked and the proxy was told.
    assert _auth_row().is_revoked is True
    published = bus.take()
    assert published
    assert {topic for topic, _ in published} == {f"CACHE_INVALIDATE_ALL_{USER}"}
    assert "is_session_valid" in web_session

    # Not a single device row changed.
    assert _device_rows() == before

    web_session.clear()
    # The device is still signed in: grant live, token verifies, refresh rotates.
    svc._reset_caches_for_tests()
    snapshot = svc.live_grant(grant_id)
    assert snapshot is not None and snapshot.username == USER
    assert tokens.verify_device_access_token(access)["did"] == grant_id
    assert ws_device.verify_for_socket(access).grant_id == grant_id
    renewed = _refresh(body)
    assert renewed["device_id"] == grant_id
    assert tokens.verify_device_access_token(renewed["access_token"])["did"] == grant_id

    # Only that refresh wrote: the grant's refresh dates and last use, the old
    # token's rotation and its successor.
    after = _device_rows()
    assert after["device_authorizations"] == before["device_authorizations"]
    [grant_before], [grant_after] = before["device_grants"], after["device_grants"]
    changed = {k for k in grant_before if grant_before[k] != grant_after[k]}
    assert changed <= {
        "expires_at",
        "last_refresh_at",
        "last_used_at",
        "last_used_ip",
        "last_used_via",
    }
    assert grant_after["revoked_at"] is None
    tokens_before, tokens_after = before["device_refresh_tokens"], after["device_refresh_tokens"]
    assert len(tokens_after) == len(tokens_before) + 1
    rotated = tokens_after[0]
    assert rotated["revoke_reason"] == "rotated"
    assert {k for k in rotated if rotated[k] != tokens_before[0][k]} <= {
        "revoked_at",
        "revoke_reason",
        "used_at",
    }
    assert tokens_after[-1]["revoked_at"] is None
    assert web_session == []


def test_the_logout_publishes_nothing_for_devices(trader, clock, bus):
    signed_in_device()
    _first_request_after_the_boundary(clock)

    assert all(topic != "DEVICE_REVOKE" for topic, _ in bus.take())


# --- the WebSocket matches the API key -----------------------------------------------------


def test_the_websocket_matches_the_api_key_across_the_logout(
    trader, clock, bus, adapters, web_session
):
    body = signed_in_device()
    access = body["access_token"]
    proxy = _proxy()

    async def scenario():
        # Yesterday: both signed in and streaming.
        device = await _authenticate(proxy, 1, access_token=access)
        key = await _authenticate(proxy, 2, api_key=API_KEY)
        assert device.sent[-1]["status"] == "success"
        assert device.sent[-1]["auth_method"] == "device"
        assert key.sent[-1]["status"] == "success"
        assert adapters.created == [BROKER]

        # 03:05: the first browser request runs the logout.
        _first_request_after_the_boundary(clock)
        await _deliver(proxy, bus.take())
        assert device.closed == CREDENTIALS_CHANGED
        assert key.closed == CREDENTIALS_CHANGED
        await _disconnect(proxy, 1, 2)

        # Reconnect while the broker is logged out: both told, both stay open.
        device = await _authenticate(proxy, 3, access_token=access)
        key = await _authenticate(proxy, 4, api_key=API_KEY)
        assert key.sent == [NO_BROKER]
        assert device.sent == [NO_BROKER]
        assert device.closed is None and key.closed is None
        assert proxy.auth_kind[3] == "device"
        assert proxy.device_sockets[3].grant_id == body["device_id"]
        assert proxy.auth_kind[4] == "api_key"
        assert adapters.created == [BROKER]

        # The device state still applies: scopes, the sweep, revocation.
        await proxy.process_client_message(3, json.dumps({"action": "place_order"}))
        assert device.sent[-1]["code"] == "NOT_PERMITTED"
        proxy._sweep_device_sockets()
        await _settle()
        assert device.closed is None

        # The trader logs in to the broker again: both close with 1012.
        _log_in_broker(token="broker-token-day-2")
        await _deliver(proxy, bus.take())
        assert device.closed == CREDENTIALS_CHANGED
        assert key.closed == CREDENTIALS_CHANGED
        await _disconnect(proxy, 3, 4)

        # And on reconnect both authenticate and the adapter attaches.
        device = await _authenticate(proxy, 5, access_token=access)
        key = await _authenticate(proxy, 6, api_key=API_KEY)
        assert device.sent[-1]["status"] == "success"
        assert device.sent[-1]["broker"] == BROKER
        assert key.sent[-1]["status"] == "success"
        assert adapters.created == [BROKER, BROKER]
        assert USER in proxy.broker_adapters
        return device, key

    web_session.clear()
    asyncio.run(scenario())
    # Only the browser request asked the web session anything.
    assert set(web_session) == {"is_session_valid"}
    assert web_session.count("is_session_valid") == 1


def test_a_logged_out_device_socket_is_still_signed_out_at_once(trader, clock, bus, adapters):
    body = signed_in_device()
    proxy = _proxy()

    async def scenario():
        _first_request_after_the_boundary(clock)
        bus.take()
        device = await _authenticate(proxy, 1, access_token=body["access_token"])
        assert device.sent == [NO_BROKER]
        proxy._handle_device_revoke(
            json.dumps({"action": "device_revoked", "grant_id": body["device_id"], "user_id": USER})
        )
        await _settle()
        return device

    device = asyncio.run(scenario())

    assert device.closed == (4403, "device signed out")


# --- crypto installs never run the logout ---------------------------------------------------


@pytest.fixture(params=["switch", "plugin"])
def crypto_install(request, monkeypatch, auth_store, bus):
    """A crypto install, by DISABLE_SESSION_EXPIRY or by the logged-in broker's plugin.json."""
    auth_db.upsert_api_key(USER, API_KEY)
    if request.param == "switch":
        monkeypatch.setenv("DISABLE_SESSION_EXPIRY", "true")
        broker = BROKER
    else:
        broker = CRYPTO_BROKER
        assert broker_keys.broker_type(broker) == "crypto"
    _log_in_broker(broker=broker)
    bus.take()
    _clear_auth_caches()
    return broker


def test_a_crypto_install_revokes_nothing_and_devices_keep_streaming(
    crypto_install, clock, bus, adapters
):
    body = signed_in_device()
    proxy = _proxy()
    before = _device_rows()

    async def scenario():
        device = await _authenticate(proxy, 1, access_token=body["access_token"])
        assert device.sent[-1]["status"] == "success"

        _first_request_after_the_boundary(clock)
        await _deliver(proxy, bus.take())
        assert device.closed is None

        later = await _authenticate(proxy, 2, access_token=body["access_token"])
        assert later.sent[-1]["status"] == "success"
        assert later.sent[-1]["broker"] == crypto_install
        return device

    asyncio.run(scenario())

    assert _auth_row().is_revoked is False
    assert bus.take() == []
    renewed = _refresh(body)
    assert tokens.verify_device_access_token(renewed["access_token"])["sub"] == USER
    after = _device_rows()
    assert after["device_authorizations"] == before["device_authorizations"]
    assert after["device_grants"][0]["revoked_at"] is None


# --- /api/v1: the same reply as the API key -------------------------------------------------


@pytest.fixture
def limiter_left_as_found():
    from limiter import limiter

    enabled = limiter.enabled
    yield
    limiter.enabled = enabled


def _v1_app(gate=None):
    """The four endpoints under /api/v1, as restx_api registers them."""
    from limiter import limiter

    bp = Blueprint("api_v1", __name__, url_prefix="/api/v1")
    rest = Api(bp, doc=False)
    for module, path in (
        ("restx_api.quotes", "/quotes"),
        ("restx_api.funds", "/funds"),
        ("restx_api.orderbook", "/orderbook"),
        ("restx_api.place_order", "/placeorder"),
    ):
        rest.add_namespace(importlib.import_module(module).api, path=path)
    if gate is not None:
        gate.install_api_v1_gate(bp)
    app = Flask(__name__)
    app.config["RATELIMIT_ENABLED"] = False
    limiter.init_app(app)
    app.register_blueprint(bp)
    return app


def _api_gate():
    return pytest.importorskip(
        "utils.device_auth.api_gate", reason="needs the /api/v1 gate of plan Task 17"
    )


def test_with_the_broker_logged_out_the_api_key_gets_the_services_answer(
    trader, clock, limiter_left_as_found
):
    """What a device must match: today's reply to the API key after the logout."""
    _first_request_after_the_boundary(clock)
    client = _v1_app().test_client()

    for path, body in ENDPOINTS:
        response = client.post(path, json={**body, "apikey": API_KEY})
        assert response.status_code == 403, path
        assert response.get_json() == LOGGED_OUT_REPLY, path


def test_a_device_gets_the_same_reply_as_the_api_key_byte_for_byte(
    trader, clock, limiter_left_as_found, web_session
):
    gate = _api_gate()
    body = signed_in_device(scopes=("read:market", "read:account", "write:orders"))
    _first_request_after_the_boundary(clock)
    client = _v1_app(gate).test_client()
    web_session.clear()

    for path, payload in ENDPOINTS:
        by_key = client.post(path, json={**payload, "apikey": API_KEY})
        by_device = client.post(
            path, json=payload, headers={"Authorization": f"Bearer {body['access_token']}"}
        )
        assert by_key.status_code == 403, path
        assert by_device.status_code == by_key.status_code, path
        assert by_device.data == by_key.data, path
        assert API_KEY not in by_device.get_data(as_text=True)

    assert web_session == []


def test_a_crypto_install_keeps_device_rest_calls_working(
    crypto_install, clock, limiter_left_as_found, web_session, monkeypatch
):
    gate = _api_gate()
    seen = []

    def funds(api_key=None, **kwargs):
        seen.append(api_key)
        return True, {"status": "success", "data": {}}, 200

    monkeypatch.setattr("restx_api.funds.get_funds", funds)
    body = signed_in_device()
    client = _v1_app(gate).test_client()
    headers = {"Authorization": f"Bearer {body['access_token']}"}

    clock(BEFORE)
    assert client.post("/api/v1/funds", json={}, headers=headers).status_code == 200
    _first_request_after_the_boundary(clock)
    web_session.clear()
    assert client.post("/api/v1/funds", json={}, headers=headers).status_code == 200

    assert seen == [API_KEY, API_KEY]
    assert _auth_row().is_revoked is False
    assert web_session == []
