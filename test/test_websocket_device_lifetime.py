"""Device sign-in on the WebSocket proxy: a socket lives as long as its token and its device.

Design: docs/prd/device-auth.md, "Session lifetime against token expiry" and
"Revocation reaches the socket". Before ``exp`` the app re-authenticates on the
open socket; a sweep every 15 s closes a device socket more than 30 s past its
``exp`` with 4401; a sign-out closes every socket of that device with 4403, at
once through ``DEVICE_REVOKE`` on the bus, or from the sweep's one query when
that message was dropped. API-key sockets are not affected by any of it.
"""

import asyncio
import json
from unittest.mock import Mock

import pytest
from sqlalchemy import event

from database import device_auth_db as db
from services import device_auth_service as svc
from test.test_device_auth_tokens import oauth_store  # noqa: F401
from test.test_websocket_device_auth import (  # noqa: F401
    API_KEY,
    LAN_DEVICE,
    LAPSED,
    SIGNED_OUT,
    USER,
    Broker,
    connect,
    device_token,
    env,
    make_proxy,
    run,
    send,
)
from utils.device_auth import tokens
from websocket_proxy import device_auth as ws_device
from websocket_proxy import server as proxy_server
from websocket_proxy.server import WebSocketProxy

OTHER_DEVICE = "This connection is signed in for another device. Open a new connection."


@pytest.fixture
def feed(monkeypatch):
    """The broker side, as in test_websocket_device_auth."""
    return Broker(monkeypatch)


def _claims(token):
    return tokens.verify_device_access_token(token)


async def _sign_in(proxy, client_id, token):
    if client_id not in proxy.clients:
        connect(proxy, client_id)
    await send(proxy, client_id, action="authenticate", access_token=token)
    reply = proxy.clients[client_id].sent[-1]
    assert reply["status"] == "success", reply


async def _sign_in_api_key(proxy, client_id):
    connect(proxy, client_id)
    await send(proxy, client_id, action="authenticate", api_key=API_KEY)
    assert proxy.clients[client_id].sent[-1]["status"] == "success"


def _refresh(body, scope=None):
    return svc.refresh(
        refresh_token=body["refresh_token"], client_id="openalgo-mobile", scope=scope, ip=LAN_DEVICE
    )


def _subscribe_locally(proxy, client_id, symbol="SBIN", exchange="NSE", mode=1):
    row = json.dumps({"symbol": symbol, "exchange": exchange, "mode": mode, "depth_level": 5})
    proxy.subscriptions[client_id].add(row)
    proxy.subscription_index[(symbol, exchange, mode)].add(client_id)
    return row


async def _settle():
    for _ in range(3):
        await asyncio.sleep(0)


# --- re-authenticating on the open socket --------------------------------------------


def test_reauthenticating_with_the_same_device_renews_the_socket(feed, monkeypatch):
    token, body = device_token()
    proxy = make_proxy()

    async def scenario():
        await _sign_in(proxy, 1, token)
        adapter = proxy.broker_adapters[USER]
        row = _subscribe_locally(proxy, 1)
        proxy.order_subscribers[USER].add(1)
        first = proxy.device_sockets[1]

        later = _claims(token)["iat"] + 600
        monkeypatch.setattr(tokens, "_now", lambda: later)
        renewed = _refresh(body)
        await send(proxy, 1, action="authenticate", access_token=renewed["access_token"])
        return adapter, row, first, renewed

    adapter, row, first, renewed = run(scenario())
    exp = _claims(renewed["access_token"])["exp"]

    ws = proxy.clients[1]
    assert ws.sent[-1] == {
        "type": "auth",
        "status": "success",
        "message": "Sign-in renewed",
        "reauthenticated": True,
        "auth_method": "device",
        "user_id": USER,
        "scopes": ["read:market", "read:account"],
        "expires_at": exp,
    }
    assert exp > first.exp
    assert proxy.device_sockets[1].exp == exp
    assert proxy.device_sockets[1].grant_id == first.grant_id
    # The adapter and the subscriptions are untouched; the broker is not asked again.
    assert proxy.broker_adapters[USER] is adapter
    assert len(feed.created) == 1
    assert feed.lookups == [USER]
    assert proxy.subscriptions[1] == {row}
    assert proxy.subscription_index[("SBIN", "NSE", 1)] == {1}
    assert 1 in proxy.order_subscribers[USER]
    adapter.unsubscribe.assert_not_called()


def test_a_narrower_token_drops_what_it_no_longer_allows(feed):
    token, body = device_token()
    proxy = make_proxy()

    async def scenario():
        await _sign_in(proxy, 1, token)
        adapter = proxy.broker_adapters[USER]
        adapter.unsubscribe.return_value = {"status": "success"}
        _subscribe_locally(proxy, 1)
        proxy.order_subscribers[USER].add(1)
        narrower = _refresh(body, scope="read:account")
        proxy.clients[1].sent.clear()
        await send(proxy, 1, action="authenticate", access_token=narrower["access_token"])
        return adapter

    adapter = run(scenario())

    ws = proxy.clients[1]
    reply = ws.sent[-1]
    assert reply["reauthenticated"] is True
    assert reply["scopes"] == ["read:account"]
    assert reply["dropped"] == ["read:market"]
    # The market subscriptions are released and reported to the socket.
    adapter.unsubscribe.assert_called_once_with("SBIN", "NSE", 1)
    assert ws.sent[0]["type"] == "unsubscribe"
    assert proxy.subscriptions[1] == set()
    assert ("SBIN", "NSE", 1) not in proxy.subscription_index
    assert 1 in proxy.order_subscribers[USER]
    assert proxy.device_sockets[1].scopes == frozenset({"read:account"})


def test_a_subscription_the_broker_will_not_release_still_stops_reaching_the_socket(feed):
    token, body = device_token()
    proxy = make_proxy()

    async def scenario():
        await _sign_in(proxy, 1, token)
        adapter = proxy.broker_adapters[USER]
        adapter.unsubscribe.return_value = {"status": "error", "message": "busy"}
        _subscribe_locally(proxy, 1)
        narrower = _refresh(body, scope="read:account")
        await send(proxy, 1, action="authenticate", access_token=narrower["access_token"])

    run(scenario())

    assert proxy.subscriptions[1] == set()
    assert ("SBIN", "NSE", 1) not in proxy.subscription_index
    assert proxy.clients[1].sent[-1]["dropped"] == ["read:market"]


def test_dropping_order_updates(feed):
    token, body = device_token()
    proxy = make_proxy()

    async def scenario():
        await _sign_in(proxy, 1, token)
        proxy.order_subscribers[USER].add(1)
        narrower = _refresh(body, scope="read:market")
        await send(proxy, 1, action="authenticate", access_token=narrower["access_token"])

    run(scenario())

    assert proxy.clients[1].sent[-1]["dropped"] == ["read:account"]
    assert 1 not in proxy.order_subscribers.get(USER, set())


def test_a_token_of_another_device_is_refused_on_that_socket(feed):
    token, _ = device_token()
    other, _ = device_token()
    proxy = make_proxy()

    async def scenario():
        await _sign_in(proxy, 1, token)
        before = proxy.device_sockets[1]
        proxy.clients[1].sent.clear()
        await send(proxy, 1, action="authenticate", access_token=other)
        return before

    before = run(scenario())

    assert proxy.clients[1].sent == [
        {"status": "error", "code": "AUTHENTICATION_ERROR", "message": OTHER_DEVICE}
    ]
    assert proxy.device_sockets[1] is before
    assert proxy.clients[1].closed is None


def test_a_lapsed_renewal_is_refused_and_the_socket_keeps_its_state(feed, monkeypatch):
    token, _ = device_token()
    proxy = make_proxy()

    async def scenario():
        await _sign_in(proxy, 1, token)
        before = proxy.device_sockets[1]
        monkeypatch.setattr(tokens, "_now", lambda: before.exp + 31)
        await send(proxy, 1, action="authenticate", access_token=token)
        return before

    before = run(scenario())

    assert proxy.clients[1].sent[-1]["message"] == LAPSED
    assert proxy.device_sockets[1] is before
    assert proxy.clients[1].closed is None


def test_a_renewal_after_the_device_was_signed_out_closes_the_socket(feed):
    token, body = device_token()
    proxy = make_proxy()

    async def scenario():
        await _sign_in(proxy, 1, token)
        assert svc.sign_out(body["device_id"], reason="signed_out")
        await send(proxy, 1, action="authenticate", access_token=token)

    run(scenario())

    assert proxy.clients[1].sent[-1]["message"] == SIGNED_OUT
    assert proxy.clients[1].closed == (4403, "device signed out")


# --- expiry: the sweep -----------------------------------------------------------------


def test_the_sweep_closes_a_device_socket_past_its_expiry_and_leaves_api_key_sockets(
    feed, monkeypatch
):
    token, _ = device_token()
    proxy = make_proxy()

    async def scenario():
        await _sign_in(proxy, 1, token)
        await _sign_in_api_key(proxy, 2)
        exp = proxy.device_sockets[1].exp

        monkeypatch.setattr(ws_device, "_now", lambda: exp + 29)
        proxy._sweep_device_sockets()
        await _settle()
        assert proxy.clients[1].closed is None

        monkeypatch.setattr(ws_device, "_now", lambda: exp + 31)
        proxy._sweep_device_sockets()
        await _settle()

    run(scenario())

    assert proxy.clients[1].closed == (4401, "sign-in expired")
    assert proxy.clients[2].closed is None
    assert proxy.auth_kind[2] == "api_key"


def test_a_device_socket_past_its_expiry_is_refused_before_the_sweep(feed, monkeypatch):
    token, _ = device_token()
    proxy = make_proxy()

    async def scenario():
        await _sign_in(proxy, 1, token)
        exp = proxy.device_sockets[1].exp
        monkeypatch.setattr(ws_device, "_now", lambda: exp + 31)
        await send(proxy, 1, action="subscribe", symbols=[{"symbol": "SBIN", "exchange": "NSE"}])

    run(scenario())

    assert proxy.clients[1].sent[-1]["message"] == LAPSED
    assert proxy.subscriptions[1] == set()


def test_the_sweep_runs_every_15_seconds_and_survives_a_fault(monkeypatch):
    assert ws_device.SWEEP_SECONDS == 15
    assert ws_device.EXPIRY_GRACE == 30
    proxy = make_proxy()
    calls = []

    def sweep():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("database unavailable")
        if len(calls) == 3:
            proxy.running = False

    monkeypatch.setattr(proxy, "_sweep_device_sockets", sweep)
    monkeypatch.setattr(ws_device, "SWEEP_SECONDS", 0)

    asyncio.run(asyncio.wait_for(proxy._device_sweep(), timeout=10))

    assert len(calls) == 3


def test_start_runs_the_sweep_and_stops_it(monkeypatch):
    proxy = make_proxy()
    proxy.host, proxy.port = "127.0.0.1", 0
    started = []

    async def idle():
        while True:
            await asyncio.sleep(3600)

    async def sweep():
        started.append(asyncio.current_task())
        proxy.running = False
        await idle()

    async def serve(*args, **kwargs):
        server = Mock()
        return server

    async def stop():
        return None

    monkeypatch.setattr(proxy, "zmq_listener", idle)
    monkeypatch.setattr(proxy, "_stats_file_writer", idle)
    monkeypatch.setattr(proxy, "_device_sweep", sweep)
    monkeypatch.setattr(proxy, "stop", stop)
    monkeypatch.setattr(proxy_server.websockets, "serve", serve)

    async def scenario():
        await asyncio.wait_for(proxy.start(), timeout=10)
        await asyncio.sleep(0)
        return started[0].done()

    stopped = asyncio.run(scenario())

    assert len(started) == 1
    assert stopped


# --- revocation: at once over the bus ----------------------------------------------------


def _revoke_message(grant_id, user=USER):
    return json.dumps({"action": "device_revoked", "grant_id": grant_id, "user_id": user})


def test_device_revoke_closes_every_socket_of_that_device_and_no_other(feed):
    token_a, body_a = device_token()
    token_b, _ = device_token()
    proxy = make_proxy()

    async def scenario():
        await _sign_in(proxy, 1, token_a)
        await _sign_in(proxy, 2, token_a)
        await _sign_in(proxy, 3, token_b)
        await _sign_in_api_key(proxy, 4)
        proxy._handle_device_revoke(_revoke_message(body_a["device_id"]))
        await _settle()
        # Nothing more passes the dispatch check while the close completes.
        await send(proxy, 1, action="subscribe", symbols=[{"symbol": "SBIN", "exchange": "NSE"}])

    run(scenario())

    assert proxy.clients[1].closed == (4403, "device signed out")
    assert proxy.clients[2].closed == (4403, "device signed out")
    assert proxy.clients[3].closed is None
    assert proxy.clients[4].closed is None
    assert proxy.clients[1].sent[-1]["status"] == "error"
    assert proxy.subscriptions[1] == set()


@pytest.mark.parametrize("payload", ["not json", json.dumps({"action": "device_revoked"}), "[]"])
def test_a_malformed_device_revoke_closes_nothing(feed, payload):
    token, _ = device_token()
    proxy = make_proxy()

    async def scenario():
        await _sign_in(proxy, 1, token)
        proxy._handle_device_revoke(payload)
        await _settle()

    run(scenario())

    assert proxy.clients[1].closed is None


def test_device_revoke_drops_this_processs_cached_grant(feed):
    token, body = device_token()
    grant_id = body["device_id"]
    proxy = make_proxy()

    async def scenario():
        await _sign_in(proxy, 1, token)
        # The sign-out committed in another process: this one's cache still says live.
        session = db.db_session
        session.query(db.DeviceGrant).filter_by(public_id=grant_id).update(
            {"revoked_at": svc._utcnow(), "revoke_reason": "signed_out"}
        )
        session.commit()
        session.remove()
        await _sign_in(proxy, 2, token)

        proxy._handle_device_revoke(_revoke_message(grant_id))
        await _settle()
        connect(proxy, 3)
        await send(proxy, 3, action="authenticate", access_token=token)

    run(scenario())

    assert proxy.clients[1].closed == (4403, "device signed out")
    assert proxy.clients[2].closed == (4403, "device signed out")
    assert proxy.clients[3].sent[-1]["message"] == SIGNED_OUT
    assert 3 not in proxy.user_mapping


def test_a_device_revoke_topic_never_reaches_the_market_data_parser(monkeypatch):
    proxy = make_proxy()
    revoked, parsed = [], []
    messages = [
        [b"DEVICE_REVOKE", _revoke_message("gid-1").encode()],
        [b"NSE_SBIN_LTP", json.dumps({"ltp": 1.0}).encode()],
    ]

    class FakeSub:
        async def recv_multipart(self):
            if messages:
                return messages.pop(0)
            proxy.running = False
            await asyncio.Event().wait()  # a quiet bus has no answer

    proxy.socket = FakeSub()
    proxy.last_message_time = {}
    monkeypatch.setattr(proxy, "_cleanup_stale_throttle_entries", lambda: None)
    monkeypatch.setattr(proxy, "_log_stale_adapters", lambda: None)
    monkeypatch.setattr(proxy, "_handle_device_revoke", revoked.append)
    service = Mock()
    service.process_market_data.side_effect = lambda data: parsed.append(data["symbol"])
    monkeypatch.setattr(proxy_server, "get_market_data_service", lambda: service)

    asyncio.run(proxy.zmq_listener())

    assert revoked == [_revoke_message("gid-1")]
    # Only the market-data message reached the parser.
    assert parsed == ["SBIN"]


# --- the admin turns device sign-in off -------------------------------------------------

TURNED_OFF = "Device sign-in is turned off on this server."


def _store_switch_elsewhere(enabled):
    """The admin saved in the web process: the row changes, this process's copy does not."""
    from utils.device_auth import settings

    settings.current()  # this process holds a copy, as a running proxy does
    row = {**settings.current().values(), "enabled": enabled}
    db.write_settings_row(row)


def test_turned_off_on_the_bus_closes_every_device_socket_and_no_api_key_socket(feed):
    token_a, body_a = device_token()
    token_b, _ = device_token()
    proxy = make_proxy()

    async def scenario():
        await _sign_in(proxy, 1, token_a)
        await _sign_in(proxy, 2, token_b)
        await _sign_in_api_key(proxy, 3)
        proxy._handle_device_revoke(json.dumps({"action": "device_sign_in_off"}))
        await _settle()

    run(scenario())

    assert proxy.clients[1].closed == (4403, "device sign-in turned off")
    assert proxy.clients[2].closed == (4403, "device sign-in turned off")
    assert proxy.clients[3].closed is None
    assert proxy.device_sockets == {}
    # Nobody was signed out: the device works again once it is turned back on.
    assert svc.live_grant(body_a["device_id"]) is not None


def test_the_sweep_closes_every_device_socket_while_it_is_turned_off(feed):
    token, _ = device_token()
    proxy = make_proxy()

    async def scenario():
        await _sign_in(proxy, 1, token)
        await _sign_in_api_key(proxy, 2)
        proxy._sweep_device_sockets()
        await _settle()
        assert proxy.clients[1].closed is None
        # The bus message was dropped: the sweep reads the switch itself.
        _store_switch_elsewhere(False)
        proxy._sweep_device_sockets()
        await _settle()

    run(scenario())

    assert proxy.clients[1].closed == (4403, "device sign-in turned off")
    assert proxy.clients[2].closed is None


def test_an_unreadable_switch_closes_nothing(feed, monkeypatch):
    token, _ = device_token()
    proxy = make_proxy()
    from utils.device_auth import settings

    async def scenario():
        await _sign_in(proxy, 1, token)
        monkeypatch.setattr(settings, "read", lambda: None)
        proxy._sweep_device_sockets()
        await _settle()

    run(scenario())

    assert proxy.clients[1].closed is None


def test_a_device_authenticating_reads_the_switch_afresh(feed):
    token, _ = device_token()
    proxy = make_proxy()

    async def scenario():
        _store_switch_elsewhere(False)
        connect(proxy, 1)
        await send(proxy, 1, action="authenticate", access_token=token)
        _store_switch_elsewhere(True)
        connect(proxy, 2)
        await send(proxy, 2, action="authenticate", access_token=token)

    run(scenario())

    assert proxy.clients[1].sent[-1]["message"] == TURNED_OFF
    assert 1 not in proxy.user_mapping
    assert proxy.clients[2].sent[-1]["status"] == "success"
    assert 2 in proxy.device_sockets


# --- revocation: the sweep when the message was dropped -----------------------------------


def test_the_sweep_closes_a_signed_out_device_whose_message_was_dropped(feed):
    token_a, body_a = device_token()
    token_b, _ = device_token()
    proxy = make_proxy()

    async def scenario():
        await _sign_in(proxy, 1, token_a)
        await _sign_in(proxy, 2, token_b)
        await _sign_in_api_key(proxy, 3)
        # The service published nothing (the env fixture stubs the bus).
        assert svc.sign_out(body_a["device_id"], reason="signed_out")
        proxy._sweep_device_sockets()
        await _settle()

    run(scenario())

    assert proxy.clients[1].closed == (4403, "device signed out")
    assert proxy.clients[2].closed is None
    assert proxy.clients[3].closed is None


def test_the_sweep_reads_the_switch_and_the_revocation_state_in_one_query_each(feed):
    devices = [device_token() for _ in range(3)]
    proxy = make_proxy()
    statements = []

    def record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    async def scenario():
        client_id = 0
        for token, _ in devices:
            for _ in range(2):
                client_id += 1
                await _sign_in(proxy, client_id, token)
        # The sign-ins' last uses are the writer thread's; count the sweep alone.
        assert ws_device._flush_uses_for_tests()
        event.listen(db.engine, "before_cursor_execute", record)
        try:
            proxy._sweep_device_sockets()
        finally:
            event.remove(db.engine, "before_cursor_execute", record)
        await _settle()

    run(scenario())

    assert len(proxy.device_sockets) == 6
    grants = [s for s in statements if "device_grants" in s]
    switch = [s for s in statements if "device_auth_settings" in s]
    assert len(grants) == 1
    assert len(switch) == 1
    assert len(statements) == 2


def test_no_device_sockets_no_query(monkeypatch):
    proxy = make_proxy()
    monkeypatch.setattr(ws_device, "revoked_among", Mock(side_effect=AssertionError("queried")))
    monkeypatch.setattr(
        ws_device, "sign_in_turned_off", Mock(side_effect=AssertionError("queried"))
    )

    proxy._sweep_device_sockets()


def test_revoked_among_counts_a_missing_grant_as_signed_out():
    token, body = device_token()
    assert ws_device.revoked_among({body["device_id"], "gone"}) == {"gone"}
    assert ws_device.revoked_among(set()) == set()


def test_a_failed_revocation_read_closes_nothing_and_expiry_still_applies(feed, monkeypatch):
    token, _ = device_token()
    proxy = make_proxy()

    async def scenario():
        await _sign_in(proxy, 1, token)
        await _sign_in(proxy, 2, token)
        monkeypatch.setattr(
            ws_device, "revoked_among", Mock(side_effect=RuntimeError("database locked"))
        )
        proxy._sweep_device_sockets()
        await _settle()
        assert proxy.clients[1].closed is None
        monkeypatch.setattr(ws_device, "_now", lambda: proxy.device_sockets[1].exp + 31)
        proxy._sweep_device_sockets()
        await _settle()

    run(scenario())

    assert proxy.clients[1].closed == (4401, "sign-in expired")
    assert proxy.clients[2].closed == (4401, "sign-in expired")


# --- a broker failure keeps the device state, so every rule still applies -----------------


@pytest.mark.parametrize("ending", ["expiry", "revoke"])
def test_a_socket_whose_broker_step_failed_is_still_closed(monkeypatch, ending):
    Broker(monkeypatch, init={"status": "error", "message": "Broker session could not start"})
    token, body = device_token(scopes=("read:market",))
    proxy = make_proxy()

    async def scenario():
        connect(proxy, 1)
        await send(proxy, 1, action="authenticate", access_token=token)
        assert proxy.clients[1].sent[-1]["code"] == "BROKER_INIT_ERROR"
        if ending == "expiry":
            monkeypatch.setattr(ws_device, "_now", lambda: proxy.device_sockets[1].exp + 31)
            proxy._sweep_device_sockets()
        else:
            proxy._handle_device_revoke(_revoke_message(body["device_id"]))
        await _settle()

    run(scenario())

    expected = (4401, "sign-in expired") if ending == "expiry" else (4403, "device signed out")
    assert proxy.clients[1].closed == expected


def test_cleanup_after_a_device_close_leaves_nothing(feed):
    token, body = device_token()
    proxy = make_proxy()

    async def scenario():
        await _sign_in(proxy, 1, token)
        proxy._handle_device_revoke(_revoke_message(body["device_id"]))
        await _settle()
        await proxy.cleanup_client(1)

    run(scenario())

    assert 1 not in proxy.user_mapping
    assert 1 not in proxy.auth_kind
    assert 1 not in proxy.device_sockets


def test_the_proxy_class_wires_the_sweep_and_the_topic():
    import inspect

    start = inspect.getsource(WebSocketProxy.start)
    assert "self._device_sweep()" in start
    listener = inspect.getsource(WebSocketProxy.zmq_listener)
    assert listener.index("DEVICE_REVOKE_TOPIC") < listener.index("market_data = json.loads")
