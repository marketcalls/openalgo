"""Device sign-in on the WebSocket proxy: device tokens next to the API key, failing closed.

Design: docs/prd/device-auth.md, "WebSocket proxy" (Authenticating, Scope per
action) and I-6. A socket that signs in with ``access_token`` is recorded as a
device socket, together and before any broker step; an action is checked once,
at dispatch, on the derived action; a socket whose kind is unknown is refused
everything; an open socket cannot switch method. The API-key path is today's.

The proxy is built with ``WebSocketProxy.__new__`` and driven with
``asyncio.run``; no port is bound. Tokens are real: issued by the device
sign-in service against scratch databases.
"""

import asyncio
import itertools
import json
import sqlite3
import threading
import time
from collections import defaultdict
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from database import device_auth_db as device_db
from services import device_auth_service as svc
from test.test_device_auth_db import bind_device_db
from test.test_device_auth_grants import signed_in_device
from test.test_device_auth_tokens import oauth_store  # noqa: F401
from utils import jsonl_audit, oauth_keys, oauth_tokens
from utils.device_auth import audit, client_ip, tokens
from websocket_proxy import device_auth as ws_device
from websocket_proxy import server as proxy_server
from websocket_proxy.server import WebSocketProxy

USER = "trader"
BROKER = "zerodha"
API_KEY = "a" * 64
LAN_DEVICE = "192.168.1.23"

LAPSED = "Your device's sign-in has lapsed. Refresh it and connect again."
SIGNED_OUT = "This device was signed out. Sign in again from the app."
TURNED_OFF = "Device sign-in is turned off on this server."
NOT_VALID = "This device's sign-in is not valid. Sign in again from the app."
OTHER_WAY = "This connection is already signed in another way. Open a new connection."


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path, oauth_store):  # noqa: F811
    for key in ("DEVICE_AUTH_ENABLED", "DEVICE_AUTH_WRITE_ENABLED", "DEVICE_AUTH_TRUSTED_PROXIES"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(client_ip, "_docker_gateway", lambda: None)
    monkeypatch.setattr(svc, "_has_api_key", lambda username: True)
    monkeypatch.setattr(svc, "publish_device_revoked", lambda gid, user: True)
    monkeypatch.setattr(audit, "_log", jsonl_audit.BoundedJsonlLog(tmp_path / "audit.jsonl"))
    svc._reset_caches_for_tests()
    engine, session = bind_device_db(monkeypatch, tmp_path)
    oauth_keys.ensure_signing_key()
    yield
    # A last use handed to the writer lands in this test's database, not the next one's.
    ws_device._flush_uses_for_tests()
    svc._reset_caches_for_tests()
    session.remove()
    engine.dispose()


class FakeSocket:
    """What the proxy reads from a websockets ServerConnection."""

    def __init__(self, peer=LAN_DEVICE, headers=None):
        self.remote_address = (peer, 50000)
        self.request = SimpleNamespace(path="/", headers=headers or {})
        self.sent = []
        self.closed = None

    async def send(self, text):
        self.sent.append(json.loads(text))

    async def close(self, code=1000, reason=""):
        self.closed = (code, reason)


class Broker:
    """The broker side: the user's broker session and the adapter factory."""

    def __init__(self, monkeypatch, *, name=BROKER, init=None, connect=None):
        self.name = name
        self.created = []
        self.init = init or {"status": "success"}
        self.connect = connect or {"status": "success"}
        self.lookups = []
        monkeypatch.setattr(proxy_server, "create_broker_adapter", self._create)
        monkeypatch.setattr(proxy_server, "get_broker_name_for_user", self._for_user)
        monkeypatch.setattr(proxy_server, "verify_api_key", self._verify)
        monkeypatch.setattr(proxy_server, "get_broker_name", lambda key: self.name)

    def _create(self, broker_name):
        adapter = Mock()
        adapter.connected = True
        adapter.initialize.return_value = self.init
        adapter.connect.return_value = self.connect
        adapter.is_auth_error.return_value = False
        self.created.append((broker_name, adapter))
        return adapter

    def _for_user(self, username):
        self.lookups.append(username)
        return self.name

    @staticmethod
    def _verify(key):
        return USER if key == API_KEY else None


@pytest.fixture
def broker(monkeypatch):
    return Broker(monkeypatch)


def make_proxy():
    proxy = WebSocketProxy.__new__(WebSocketProxy)
    proxy.clients = {}
    proxy.subscriptions = {}
    proxy.broker_adapters = {}
    proxy.user_mapping = {}
    proxy._invalidated_clients = set()
    proxy.user_broker_mapping = {}
    proxy.subscription_index = defaultdict(set)
    proxy.order_subscribers = defaultdict(set)
    proxy.last_tick_time = {}
    proxy.auth_kind = {}
    proxy.device_sockets = {}
    proxy._device_auth_failures = {}
    proxy.running = True
    return proxy


def connect(proxy, client_id=1, **kw):
    ws = FakeSocket(**kw)
    proxy.clients[client_id] = ws
    proxy.subscriptions[client_id] = set()
    return ws


async def send(proxy, client_id, **message):
    await proxy.process_client_message(client_id, json.dumps(message))
    # Let a close scheduled by the handler run.
    await asyncio.sleep(0)
    await asyncio.sleep(0)


def run(coro):
    return asyncio.run(coro)


def no_state(proxy, client_id):
    return (
        client_id not in proxy.user_mapping
        and client_id not in proxy.auth_kind
        and client_id not in proxy.device_sockets
    )


def device_token(scopes=("read:market", "read:account")):
    body = signed_in_device(scopes)
    return body["access_token"], body


# --- the API-key path is today's ----------------------------------------------------


def test_an_api_key_message_behaves_as_before(broker, monkeypatch):
    monkeypatch.setattr(
        ws_device, "verify_for_socket", Mock(side_effect=AssertionError("device verifier called"))
    )
    proxy = make_proxy()
    ws = connect(proxy)

    run(send(proxy, 1, action="authenticate", api_key=API_KEY))

    assert ws.sent == [
        {
            "type": "auth",
            "status": "success",
            "message": "Authentication successful",
            "broker": BROKER,
            "user_id": USER,
            "supported_features": {"ltp": True, "quote": True, "depth": True},
        }
    ]
    assert proxy.user_mapping[1] == USER
    assert proxy.auth_kind[1] == "api_key"
    assert 1 not in proxy.device_sockets
    assert len(broker.created) == 1
    assert proxy.broker_adapters[USER] is broker.created[0][1]


def test_a_wrong_api_key_answers_as_before_and_records_nothing(broker):
    proxy = make_proxy()
    ws = connect(proxy)

    run(send(proxy, 1, action="authenticate", apikey="wrong"))

    assert ws.sent == [
        {"status": "error", "code": "AUTHENTICATION_ERROR", "message": "Invalid API key"}
    ]
    assert no_state(proxy, 1)


def test_a_message_with_both_uses_the_api_key(broker, monkeypatch):
    token, _ = device_token()
    verifier = Mock(side_effect=AssertionError("device verifier called"))
    monkeypatch.setattr(ws_device, "verify_for_socket", verifier)
    proxy = make_proxy()
    ws = connect(proxy)

    run(send(proxy, 1, action="auth", api_key=API_KEY, access_token=token))

    assert ws.sent[-1]["status"] == "success"
    assert "auth_method" not in ws.sent[-1]
    assert proxy.auth_kind[1] == "api_key"
    verifier.assert_not_called()


# --- the device path ------------------------------------------------------------------


@pytest.mark.parametrize("action", ["authenticate", "auth"])
def test_an_access_token_authenticates_the_socket(broker, action):
    token, body = device_token()
    claims = tokens.verify_device_access_token(token)
    proxy = make_proxy()
    ws = connect(proxy)

    run(send(proxy, 1, action=action, access_token=token))

    assert ws.sent == [
        {
            "type": "auth",
            "status": "success",
            "message": "Authentication successful",
            "broker": BROKER,
            "user_id": USER,
            "auth_method": "device",
            "scopes": ["read:market", "read:account"],
            "expires_at": claims["exp"],
            "supported_features": {"ltp": True, "quote": True, "depth": True},
        }
    ]
    assert proxy.user_mapping[1] == USER
    assert proxy.auth_kind[1] == "device"
    device = proxy.device_sockets[1]
    assert device.grant_id == body["device_id"]
    assert device.username == USER
    assert device.scopes == frozenset({"read:market", "read:account"})
    assert device.exp == claims["exp"]
    # The broker comes from the user's own broker session, the adapter attaches once.
    assert broker.lookups == [USER]
    assert [name for name, _ in broker.created] == [BROKER]
    assert proxy.user_broker_mapping[USER] == BROKER


def test_the_socket_records_its_last_use(broker, monkeypatch):
    seen = []

    def touch(gid, *, ip, via):
        seen.append((gid, ip, via, threading.current_thread().name))

    monkeypatch.setattr(svc, "touch", touch)
    token, body = device_token()
    proxy = make_proxy()
    connect(proxy)

    run(send(proxy, 1, action="authenticate", access_token=token))

    # Written by the proxy's writer thread, never on the loop.
    assert ws_device._flush_uses_for_tests()
    assert seen == [(body["device_id"], LAN_DEVICE, "ws", "device-last-use")]


def test_scopes_are_the_tokens_and_the_grants(broker):
    token, _ = device_token(scopes=("read:market",))
    proxy = make_proxy()
    ws = connect(proxy)

    run(send(proxy, 1, action="authenticate", access_token=token))

    assert ws.sent[-1]["scopes"] == ["read:market"]
    assert proxy.device_sockets[1].scopes == frozenset({"read:market"})


def _bad_token():
    return "not-a-token"


def _expired_token(monkeypatch):
    token, _ = device_token()
    exp = tokens.verify_device_access_token(token)["exp"]
    monkeypatch.setattr(tokens, "_now", lambda: exp + 31)
    return token


def _signed_out_token():
    token, body = device_token()
    assert svc.sign_out(body["device_id"], reason="signed_out")
    return token


@pytest.mark.parametrize(
    ("make", "sentence"),
    [
        (
            lambda mp: _bad_token(),
            NOT_VALID,
        ),
        (_expired_token, LAPSED),
        (lambda mp: _signed_out_token(), SIGNED_OUT),
    ],
    ids=["bad", "expired", "signed_out"],
)
def test_a_refused_token_answers_the_sentence_and_records_nothing(
    broker, monkeypatch, make, sentence
):
    token = make(monkeypatch)
    proxy = make_proxy()
    ws = connect(proxy)

    run(send(proxy, 1, action="authenticate", access_token=token))

    assert ws.sent == [{"status": "error", "code": "AUTHENTICATION_ERROR", "message": sentence}]
    assert no_state(proxy, 1)
    assert broker.created == []
    assert broker.lookups == []
    assert ws.closed is None


def test_a_remote_mcp_token_is_refused_on_the_socket(broker):
    mcp_token, _, _ = oauth_tokens.issue_access_token(
        user_id=1, client_id="claude", scope="read:market"
    )
    proxy = make_proxy()
    ws = connect(proxy)

    run(send(proxy, 1, action="authenticate", access_token=mcp_token))

    assert ws.sent[-1]["code"] == "AUTHENTICATION_ERROR"
    assert no_state(proxy, 1)
    # It still verifies where /mcp checks it.
    assert oauth_tokens.verify_access_token(mcp_token)["client_id"] == "claude"


def test_a_grant_of_another_user_is_refused(broker, monkeypatch):
    token, body = device_token()
    snapshot = svc.live_grant(body["device_id"])
    monkeypatch.setattr(
        svc,
        "live_grant",
        lambda gid: svc.GrantSnapshot(
            public_id=snapshot.public_id,
            username="someone-else",
            client_id=snapshot.client_id,
            scopes=snapshot.scopes,
            absolute_expires_at=None,
            expires_at=snapshot.expires_at,
        ),
    )
    proxy = make_proxy()
    ws = connect(proxy)

    run(send(proxy, 1, action="authenticate", access_token=token))

    assert ws.sent == [{"status": "error", "code": "AUTHENTICATION_ERROR", "message": SIGNED_OUT}]
    assert no_state(proxy, 1)


def test_the_third_failure_closes_the_socket(broker):
    proxy = make_proxy()
    ws = connect(proxy)

    run(send(proxy, 1, action="authenticate", access_token="junk-1"))
    run(send(proxy, 1, action="authenticate", access_token="junk-2"))
    assert ws.closed is None
    run(send(proxy, 1, action="authenticate", access_token="junk-3"))

    assert len(ws.sent) == 3
    assert ws.closed is not None
    assert ws.closed[0] == 4401
    assert no_state(proxy, 1)


def test_the_switch_off_refuses_tokens(broker, monkeypatch):
    token, _ = device_token()
    monkeypatch.setenv("DEVICE_AUTH_ENABLED", "false")
    proxy = make_proxy()
    ws = connect(proxy)

    run(send(proxy, 1, action="authenticate", access_token=token))

    assert ws.sent == [{"status": "error", "code": "AUTHENTICATION_ERROR", "message": TURNED_OFF}]
    assert no_state(proxy, 1)


def test_a_short_pepper_refuses_tokens(broker, monkeypatch):
    token, _ = device_token()
    monkeypatch.setenv("API_KEY_PEPPER", "short")
    proxy = make_proxy()
    ws = connect(proxy)

    run(send(proxy, 1, action="authenticate", access_token=token))

    assert ws.sent == [
        {
            "status": "error",
            "code": "AUTHENTICATION_ERROR",
            "message": "Device sign-in is not ready on this server. Use your API key for now.",
        }
    ]
    assert no_state(proxy, 1)


# --- the last use is written off the loop ------------------------------------------------


def _last_use(grant_id):
    session = device_db.db_session
    session.expire_all()
    grant = session.query(device_db.DeviceGrant).filter_by(public_id=grant_id).one()
    values = (grant.last_used_at, grant.last_used_ip, grant.last_used_via)
    session.remove()
    return values


def test_a_locked_database_never_blocks_the_loop(broker, monkeypatch):
    """A device signs in while openalgo.db's write lock is held.

    A broker login closes every socket with 1012 and downloads the master
    contract, one commit of about 100k rows that holds the write lock for
    seconds, while the devices reconnect. The loop must keep serving every
    socket; the last use lands once the lock is free.
    """
    import database

    # The old code waited out this budget on the loop (15 s in production).
    monkeypatch.setattr(database, "LOCK_RETRY_BUDGET_S", 5.0)
    token, body = device_token()
    proxy = make_proxy()
    ws = connect(proxy)
    holder = sqlite3.connect(device_db.engine.url.database, isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    try:

        async def scenario():
            ticks = []

            async def ticker():
                while True:
                    ticks.append(time.monotonic())
                    await asyncio.sleep(0.01)

            task = asyncio.create_task(ticker())
            await asyncio.sleep(0.05)
            started = time.monotonic()
            await send(proxy, 1, action="authenticate", access_token=token)
            took = time.monotonic() - started
            # The writer waits for the lock meanwhile; the loop keeps ticking.
            await asyncio.sleep(0.3)
            task.cancel()
            return took, max(b - a for a, b in itertools.pairwise(ticks))

        took, longest_gap = run(scenario())

        assert ws.sent[-1]["status"] == "success"
        assert took < 1.0
        assert longest_gap < 0.5
        assert _last_use(body["device_id"])[2] is None
    finally:
        holder.execute("ROLLBACK")
        holder.close()

    assert ws_device._flush_uses_for_tests(timeout=10)
    last_used_at, last_used_ip, via = _last_use(body["device_id"])
    assert last_used_at is not None
    assert (last_used_ip, via) == (LAN_DEVICE, "ws")


def test_a_device_waiting_for_the_writer_queues_one_write(monkeypatch):
    """However often a device signs in while the writer waits, one write is queued for it."""
    busy = threading.Event()
    release = threading.Event()
    calls = []

    def slow_touch(grant_id, *, ip, via):
        calls.append((grant_id, ip, via))
        busy.set()
        release.wait(5)

    monkeypatch.setattr(svc, "touch", slow_touch)

    def device(grant_id, address):
        return ws_device.DeviceSocket(
            grant_id=grant_id, username=USER, scopes=frozenset(), exp=0, address=address
        )

    ws_device.record_use(device("grant-a", "192.168.1.1"))
    assert busy.wait(5)
    for i in range(2, 50):
        ws_device.record_use(device("grant-a", f"192.168.1.{i}"))
    ws_device.record_use(device("grant-b", "192.168.1.200"))
    assert dict(ws_device._pending_uses) == {
        "grant-a": "192.168.1.49",
        "grant-b": "192.168.1.200",
    }
    release.set()

    assert ws_device._flush_uses_for_tests()
    assert calls == [
        ("grant-a", "192.168.1.1", "ws"),
        ("grant-a", "192.168.1.49", "ws"),
        ("grant-b", "192.168.1.200", "ws"),
    ]


# --- the broker step comes after the device state -------------------------------------


def test_a_broker_failure_answers_as_the_api_key_path_and_keeps_device_state(monkeypatch):
    failing = {"status": "error", "message": "Broker session could not start"}
    Broker(monkeypatch, init=failing)
    token, body = device_token(scopes=("read:market",))

    key_proxy = make_proxy()
    key_ws = connect(key_proxy)
    run(send(key_proxy, 1, action="authenticate", api_key=API_KEY))

    proxy = make_proxy()
    ws = connect(proxy)
    run(send(proxy, 1, action="authenticate", access_token=token))

    assert ws.sent == key_ws.sent
    assert ws.sent == [
        {
            "status": "error",
            "code": "BROKER_INIT_ERROR",
            "message": "Broker session could not start",
        }
    ]
    assert proxy.user_mapping[1] == USER
    assert proxy.auth_kind[1] == "device"
    assert proxy.device_sockets[1].grant_id == body["device_id"]
    assert USER not in proxy.broker_adapters

    # Still a device socket for every check.
    run(send(proxy, 1, action="subscribe_orders"))
    assert ws.sent[-1] == {
        "status": "error",
        "code": "NOT_PERMITTED",
        "message": "This device was not given account access.",
    }
    assert 1 not in proxy.order_subscribers.get(USER, set())


def test_a_logged_out_broker_answers_as_the_api_key_path_and_keeps_device_state(monkeypatch):
    broker = Broker(monkeypatch)
    monkeypatch.setattr(proxy_server, "get_broker_name", lambda key: None)
    monkeypatch.setattr(proxy_server, "get_broker_name_for_user", lambda username: None)
    token, _ = device_token()

    key_proxy = make_proxy()
    key_ws = connect(key_proxy)
    run(send(key_proxy, 1, action="authenticate", api_key=API_KEY))
    proxy = make_proxy()
    ws = connect(proxy)
    run(send(proxy, 1, action="authenticate", access_token=token))

    expected = [
        {
            "status": "error",
            "code": "BROKER_ERROR",
            "message": "No broker configuration found for user",
        }
    ]
    assert key_ws.sent == expected
    assert ws.sent == expected
    assert proxy.auth_kind[1] == "device"
    assert 1 in proxy.device_sockets
    assert broker.created == []
    assert ws.closed is None


@pytest.mark.parametrize("where", ["broker_lookup", "attach"])
def test_an_exception_that_is_not_a_broker_answer_leaves_nothing(broker, monkeypatch, where):
    def boom(*args, **kwargs):
        raise RuntimeError("database unavailable")

    if where == "broker_lookup":
        monkeypatch.setattr(proxy_server, "get_broker_name_for_user", boom)
    else:
        monkeypatch.setattr(WebSocketProxy, "_attach_adapter", boom)
    token, _ = device_token()
    proxy = make_proxy()
    ws = connect(proxy)

    run(send(proxy, 1, action="authenticate", access_token=token))

    assert no_state(proxy, 1)
    reply = ws.sent[-1]
    assert reply["status"] == "error"
    assert "database unavailable" not in reply["message"]
    assert "RuntimeError" not in reply["message"]


def test_a_verifier_fault_answers_a_sentence_and_records_nothing(broker, monkeypatch):
    token, _ = device_token()
    monkeypatch.setattr(svc, "live_grant", Mock(side_effect=RuntimeError("no such table")))
    proxy = make_proxy()
    ws = connect(proxy)

    run(send(proxy, 1, action="authenticate", access_token=token))

    assert no_state(proxy, 1)
    assert "no such table" not in ws.sent[-1]["message"]


# --- every action checked at dispatch --------------------------------------------------


def test_the_action_table_is_the_designs():
    assert ws_device.ACTION_SCOPES == {
        "authenticate": None,
        "auth": None,
        "ping": None,
        "get_broker_info": None,
        "get_supported_brokers": None,
        "subscribe": "read:market",
        "unsubscribe": "read:market",
        "unsubscribe_all": "read:market",
        "subscribe_orders": "read:account",
        "unsubscribe_orders": "read:account",
    }


def test_every_dispatched_action_is_in_the_table():
    import inspect
    import re

    source = inspect.getsource(WebSocketProxy.process_client_message)
    named = set(re.findall(r'action == "([a-z_]+)"', source))
    for group in re.findall(r"action in \[([^\]]+)\]", source):
        named |= set(re.findall(r'"([a-z_]+)"', group))
    assert named
    assert named <= set(ws_device.ACTION_SCOPES)


def _device_socket(broker, scopes):
    token, body = device_token(scopes=scopes)
    proxy = make_proxy()
    ws = connect(proxy)
    run(send(proxy, 1, action="authenticate", access_token=token))
    assert ws.sent[-1]["status"] == "success"
    ws.sent.clear()
    return proxy, ws, body


def test_a_device_without_market_data_cannot_subscribe(broker):
    proxy, ws, _ = _device_socket(broker, ("read:account",))
    adapter = proxy.broker_adapters[USER]

    run(
        send(
            proxy,
            1,
            action="subscribe",
            symbols=[{"symbol": "SBIN", "exchange": "NSE"}],
            request_id="r1",
        )
    )

    assert ws.sent == [
        {
            "status": "error",
            "code": "NOT_PERMITTED",
            "message": "This device was not given market data access.",
            "request_id": "r1",
        }
    ]
    adapter.subscribe.assert_not_called()
    assert proxy.subscriptions[1] == set()


def test_the_type_alias_cannot_step_around_the_check(broker):
    proxy, ws, _ = _device_socket(broker, ("read:market",))

    run(send(proxy, 1, type="subscribe_orders"))

    assert ws.sent[-1]["code"] == "NOT_PERMITTED"
    assert 1 not in proxy.order_subscribers.get(USER, set())


def test_a_device_with_account_access_gets_order_updates(broker):
    proxy, ws, _ = _device_socket(broker, ("read:account",))

    run(send(proxy, 1, action="subscribe_orders"))

    assert ws.sent[-1]["status"] == "success"
    assert 1 in proxy.order_subscribers[USER]


def test_an_action_outside_the_table_is_refused_for_device_sockets(broker):
    proxy, ws, _ = _device_socket(broker, ("read:market", "read:account"))

    run(send(proxy, 1, action="place_order"))

    assert ws.sent[-1]["code"] == "NOT_PERMITTED"


def test_an_api_key_socket_is_never_scope_checked(broker):
    proxy = make_proxy()
    ws = connect(proxy)
    run(send(proxy, 1, action="authenticate", api_key=API_KEY))

    run(send(proxy, 1, action="subscribe_orders"))

    assert ws.sent[-1]["status"] == "success"


@pytest.mark.parametrize("action", sorted(ws_device.ACTION_SCOPES) + ["place_order"])
def test_a_socket_of_unknown_kind_is_refused_every_action(broker, monkeypatch, action):
    proxy = make_proxy()
    ws = connect(proxy)
    proxy.user_mapping[1] = USER  # no auth_kind
    handlers = [
        "authenticate_client",
        "subscribe_client",
        "unsubscribe_client",
        "subscribe_orders_client",
        "unsubscribe_orders_client",
        "get_broker_info",
        "get_supported_brokers",
        "handle_ping",
    ]
    for name in handlers:
        monkeypatch.setattr(proxy, name, Mock(side_effect=AssertionError(f"{name} reached")))

    run(send(proxy, 1, action=action, api_key=API_KEY))

    assert ws.sent[-1]["status"] == "error"
    assert ws.sent[-1]["code"] == "AUTHENTICATION_ERROR"


def test_unauthenticated_sockets_answer_as_today(broker):
    proxy = make_proxy()
    ws = connect(proxy)

    run(send(proxy, 1, action="subscribe", symbols=[{"symbol": "SBIN", "exchange": "NSE"}]))

    assert ws.sent[-1] == {
        "status": "error",
        "code": "NOT_AUTHENTICATED",
        "message": "You must authenticate first",
    }


# --- no switching -----------------------------------------------------------------------


def test_a_device_socket_cannot_switch_to_the_api_key(broker, monkeypatch):
    proxy, ws, body = _device_socket(broker, ("read:market",))
    before = proxy.device_sockets[1]
    verify = Mock(side_effect=AssertionError("api key verified"))
    monkeypatch.setattr(proxy_server, "verify_api_key", verify)

    run(send(proxy, 1, action="authenticate", api_key=API_KEY))

    assert ws.sent == [{"status": "error", "code": "AUTHENTICATION_ERROR", "message": OTHER_WAY}]
    assert proxy.auth_kind[1] == "device"
    assert proxy.device_sockets[1] is before
    assert proxy.user_mapping[1] == USER
    verify.assert_not_called()


def test_an_api_key_socket_cannot_switch_to_a_token(broker, monkeypatch):
    token, _ = device_token()
    proxy = make_proxy()
    ws = connect(proxy)
    run(send(proxy, 1, action="authenticate", api_key=API_KEY))
    ws.sent.clear()
    verifier = Mock(side_effect=AssertionError("device verifier called"))
    monkeypatch.setattr(ws_device, "verify_for_socket", verifier)

    run(send(proxy, 1, action="authenticate", access_token=token))

    assert ws.sent == [{"status": "error", "code": "AUTHENTICATION_ERROR", "message": OTHER_WAY}]
    assert proxy.auth_kind[1] == "api_key"
    assert 1 not in proxy.device_sockets
    assert proxy.user_mapping[1] == USER
    verifier.assert_not_called()


# --- cleanup ----------------------------------------------------------------------------


def test_cleanup_removes_every_entry(broker):
    proxy, _, _ = _device_socket(broker, ("read:market",))
    proxy._device_auth_failures[1] = 1

    run(proxy.cleanup_client(1))

    assert no_state(proxy, 1)
    assert 1 not in proxy._device_auth_failures


def test_cleanup_of_a_proxy_built_without_device_state_still_works():
    proxy = WebSocketProxy.__new__(WebSocketProxy)
    proxy.clients = {7: FakeSocket()}
    proxy.user_mapping = {7: USER}
    proxy.broker_adapters = {}
    proxy._invalidated_clients = set()
    proxy.order_subscribers = {}
    proxy.subscriptions = {}
    proxy.subscription_index = {}

    run(proxy.cleanup_client(7))

    assert proxy.user_mapping == {}


# --- logs (M-12) -------------------------------------------------------------------------


@pytest.fixture
def info_lines(monkeypatch):
    lines = []

    def record(msg, *args, **kwargs):
        lines.append(msg % args if args else msg)

    monkeypatch.setattr(proxy_server.logger, "info", record)
    monkeypatch.setattr(ws_device.logger, "info", record)
    return lines


def test_log_lines_carry_the_grant_and_the_address_from_the_handshake(broker, info_lines):
    token, body = device_token()
    proxy = make_proxy()
    # Through a reverse proxy on the same machine: the header names the device.
    connect(proxy, peer="127.0.0.1", headers={"X-Real-IP": "192.168.1.77"})

    run(send(proxy, 1, action="authenticate", access_token=token))

    signed_in = [line for line in info_lines if body["device_id"] in line]
    assert signed_in
    assert any("192.168.1.77" in line for line in signed_in)
    assert not any(token in line for line in info_lines)


def test_a_refusal_is_logged_with_the_address(broker, info_lines):
    proxy = make_proxy()
    connect(proxy, peer="192.168.1.88")

    run(send(proxy, 1, action="authenticate", access_token="junk"))

    assert any("192.168.1.88" in line and "refused" in line for line in info_lines)


def test_an_untrusted_peer_cannot_name_another_address(broker, info_lines):
    token, body = device_token()
    proxy = make_proxy()
    connect(proxy, peer="49.36.12.7", headers={"X-Real-IP": "192.168.1.77"})

    run(send(proxy, 1, action="authenticate", access_token=token))

    line = next(line for line in info_lines if body["device_id"] in line)
    assert "49.36.12.7" in line
    assert "192.168.1.77" not in line
    assert proxy.device_sockets[1].address == "49.36.12.7"


def test_the_proxy_writes_no_audit_file(broker, monkeypatch, tmp_path):
    def refuse(entry):
        raise AssertionError("the proxy wrote the audit file")

    token, _ = device_token()  # signing in on the web audits; the proxy must not
    monkeypatch.setattr(audit._log, "append", refuse)
    proxy = make_proxy()
    ws = connect(proxy)

    run(send(proxy, 1, action="authenticate", access_token=token))
    run(send(proxy, 1, action="subscribe_orders"))
    run(send(proxy, 1, action="authenticate", access_token="junk"))

    assert ws.sent[0]["status"] == "success"
