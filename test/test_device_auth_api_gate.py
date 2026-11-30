"""The /api/v1 gate: device tokens next to the API key.

Design: docs/prd/device-auth.md, "REST API: Bearer next to the API key"
(which path a request takes, the device path, identity for the existing
services, M-2). Every request that carries an API key anywhere takes today's
path, Bearer header or not; only a request with no API key and a Bearer header
reaches the device path, which verifies the token, checks the scope and the
grant, and substitutes the account's own API key server-side.
"""

import hashlib
import json
import sys
import time
from importlib.metadata import version

import pytest
from flask import Flask, request
from sqlalchemy.orm import scoped_session, sessionmaker

import database.auth_db as auth_db
from database import apilog_db, traffic_db
from database.engine_factory import create_db_engine
from services import device_auth_service as svc
from test.test_device_auth_db import store_device_settings
from test.test_device_auth_guard import (  # noqa: F401
    TrapSession,
    TrapSessionInterface,
    bearer,
    device_env,
    device_token,
    expired_token,
    forbid_web_session,
    forged_token,
    oauth_store,
)
from utils.device_auth import api_gate, api_scope_map, client_ip, guard, tokens

ACCOUNT_KEY = "a" * 24 + "-the-accounts-own-api-key-" + "b" * 14
NEW_KEY = "c" * 24 + "-a-regenerated-api-key-value-" + "d" * 11
OTHER_KEY = "not-a-real-key-of-this-account-0000000000000000"
LAN_DEVICE = "192.168.1.23"
WRITTEN_AGAINST_WERKZEUG = "3.1.9"

ORDER = {
    "strategy": "phone",
    "symbol": "SBIN",
    "exchange": "NSE",
    "action": "BUY",
    "quantity": "1",
    "pricetype": "MARKET",
    "product": "MIS",
}


@pytest.fixture(autouse=True)
def _env(device_env):  # noqa: F811
    return device_env


@pytest.fixture(autouse=True)
def account(monkeypatch, tmp_path):
    """The account ``trader`` with an API key, in a scratch auth database, and no broker login."""
    engine = create_db_engine(f"sqlite:///{(tmp_path / 'auth.db').as_posix()}")
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(auth_db, "db_session", session)
    # The raw descriptor: reading Base.query through it fails on the unmapped base.
    original_query = auth_db.Base.__dict__["query"]
    auth_db.Base.query = session.query_property()
    auth_db.Base.metadata.create_all(engine)
    caches = (
        auth_db.auth_cache,
        auth_db.feed_token_cache,
        auth_db.broker_cache,
        auth_db.verified_api_key_cache,
        auth_db.invalid_api_key_cache,
        auth_db.order_mode_cache,
    )
    for cache in caches:
        cache.clear()
    auth_db.upsert_api_key("trader", ACCOUNT_KEY)
    yield session
    for cache in caches:
        cache.clear()
    session.remove()
    auth_db.Base.query = original_query
    engine.dispose()


@pytest.fixture(autouse=True)
def banned(monkeypatch):
    """Every address counted toward the IP ban, instead of the logs database."""
    counted = []
    monkeypatch.setattr(
        traffic_db.InvalidAPIKeyTracker,
        "track_invalid_api_key",
        staticmethod(lambda ip, key_hash=None: counted.append(ip) or True),
    )
    return counted


@pytest.fixture
def order_logs(monkeypatch, tmp_path):
    """order_logs on a scratch file, written inline instead of on the executor."""
    engine = create_db_engine(f"sqlite:///{(tmp_path / 'logs.db').as_posix()}")
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    apilog_db.Base.metadata.create_all(engine)
    monkeypatch.setattr(apilog_db, "db_session", session)
    monkeypatch.setattr(apilog_db.executor, "submit", lambda fn, *a, **k: fn(*a, **k))

    def rows():
        found = [r.request_data + r.response_data for r in session.query(apilog_db.OrderLog)]
        session.remove()
        return found

    yield rows
    session.remove()
    engine.dispose()


@pytest.fixture
def app():
    from limiter import limiter
    from restx_api import api_v1_bp

    enabled = limiter.enabled
    flask_app = Flask(__name__)
    flask_app.config["TESTING"] = True
    flask_app.config["SECRET_KEY"] = "test"
    flask_app.config["RATELIMIT_ENABLED"] = False
    limiter.init_app(flask_app)
    flask_app.register_blueprint(api_v1_bp)
    api_gate.install_api_v1_gate(api_v1_bp, flask_app)
    yield flask_app
    limiter.enabled = enabled


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def never_verified(monkeypatch):
    def refuse(token):
        raise AssertionError("the device verifier ran for a request that carries an API key")

    monkeypatch.setattr(guard, "verify_device_access_token", refuse)
    monkeypatch.setattr(tokens, "verify_device_access_token", refuse)


def _send(client, method, path, *, ip=LAN_DEVICE, **kw):
    kw.setdefault("environ_base", {"REMOTE_ADDR": ip})
    return getattr(client, method)(path, **kw)


def _with(kw, headers):
    merged = dict(kw)
    merged["headers"] = {**kw.get("headers", {}), **headers}
    return merged


def _events(path, name):
    if not path.exists():
        return []
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    return [row for row in rows if row["event"] == name]


# --- compatibility: an API key means today's path -------------------------------------

COMPATIBILITY = [
    ("post", "/api/v1/placeorder", {"json": {"apikey": OTHER_KEY, **ORDER}}),
    (
        "post",
        "/api/v1/quotes",
        {"json": {"apikey": OTHER_KEY, "symbol": "SBIN", "exchange": "NSE"}},
    ),
    ("post", "/api/v1/funds", {"json": {"apikey": OTHER_KEY}}),
    ("get", "/api/v1/ticker/NSE:SBIN", {"query_string": {"apikey": OTHER_KEY}}),
    ("get", "/api/v1/instruments", {"query_string": {"apikey": OTHER_KEY, "exchange": "NSE"}}),
    ("get", "/api/v1/telegram/config", {"headers": {"X-API-KEY": OTHER_KEY}}),
]


@pytest.mark.parametrize("method,path,kw", COMPATIBILITY, ids=[c[1] for c in COMPATIBILITY])
def test_an_api_key_request_is_answered_as_today_with_or_without_a_bearer_header(
    client, never_verified, method, path, kw
):
    without = _send(client, method, path, **kw)
    with_junk = _send(client, method, path, **_with(kw, {"Authorization": "Bearer junk"}))
    assert with_junk.status_code == without.status_code
    assert with_junk.get_data() == without.get_data()
    assert "WWW-Authenticate" not in with_junk.headers


def test_a_genuine_device_token_next_to_an_api_key_is_ignored(client, never_verified):
    resp = _send(
        client,
        "post",
        "/api/v1/funds",
        json={"apikey": OTHER_KEY},
        headers={"Authorization": "Bearer anything"},
    )
    assert resp.get_json() == {"status": "error", "message": "Invalid openalgo apikey"}


def test_a_request_without_bearer_takes_the_quiet_path(client, never_verified):
    resp = _send(client, "post", "/api/v1/funds", json={})
    assert resp.status_code == 400
    assert "WWW-Authenticate" not in resp.headers


def test_options_skips_the_gate(client, never_verified):
    resp = _send(client, "options", "/api/v1/funds", headers={"Authorization": "Bearer junk"})
    assert "WWW-Authenticate" not in resp.headers


def test_request_carries_api_key_reads_body_query_and_header(app):
    def carries(**kw):
        with app.test_request_context("/api/v1/funds", **kw):
            return api_gate.request_carries_api_key()

    assert carries(method="POST", json={"apikey": "k"})
    assert carries(method="POST", data=json.dumps({"apikey": "k"}))
    assert carries(method="GET", query_string={"apikey": "k"})
    assert carries(method="GET", headers={"X-API-KEY": "k"})
    assert not carries(method="POST", json={"symbol": "SBIN"})
    assert not carries(method="POST", json=[{"apikey": "k"}])
    assert not carries(method="POST", data="not json")
    assert not carries(method="GET")


def test_checking_for_a_key_leaves_the_json_cache_alone(app):
    with app.test_request_context("/api/v1/funds", method="POST", data=b'{"apikey": "k"}'):
        assert api_gate.request_carries_api_key()
        # No Content-Type: today request.json refuses such a body, and still does.
        assert request.get_json(silent=True) is None


# --- substitution ----------------------------------------------------------------------


@pytest.fixture
def placed(monkeypatch):
    calls = []

    def fake_place_order(order_data, api_key):
        environ_values = [v for v in request.environ.values() if isinstance(v, str)]
        calls.append(
            {
                "order_data": dict(order_data),
                "api_key": api_key,
                "environ_has_key": any(ACCOUNT_KEY in v or NEW_KEY in v for v in environ_values),
                "query_string": request.environ.get("QUERY_STRING"),
                "identity": guard.current_username(),
            }
        )
        return True, {"status": "success", "orderid": "1"}, 200

    import restx_api.place_order as place_order_endpoint

    monkeypatch.setattr(place_order_endpoint, "place_order", fake_place_order)
    return calls


def test_a_device_order_reaches_the_service_with_the_accounts_key(client, placed):
    token, _ = device_token(("read:market", "write:orders"))
    resp = _send(client, "post", "/api/v1/placeorder", json=ORDER, headers=bearer(token))
    assert resp.status_code == 200
    assert resp.get_json() == {"status": "success", "orderid": "1"}
    [call] = placed
    assert call["api_key"] == ACCOUNT_KEY
    assert call["order_data"]["apikey"] == ACCOUNT_KEY
    assert call["order_data"]["symbol"] == "SBIN"
    assert call["environ_has_key"] is False
    assert call["query_string"] == ""
    assert call["identity"] == "trader"
    assert ACCOUNT_KEY not in resp.get_data(as_text=True)


def test_a_body_with_no_content_type_is_substituted_too(client, placed):
    token, _ = device_token(("read:market", "write:orders"))
    resp = _send(
        client, "post", "/api/v1/placeorder", data=json.dumps(ORDER), headers=bearer(token)
    )
    assert resp.status_code == 200
    assert placed[0]["api_key"] == ACCOUNT_KEY


def test_a_device_get_reaches_its_service_with_the_key_in_args(client, monkeypatch):
    import restx_api.ticker as ticker_endpoint

    seen = []

    def fake_get_auth_token_broker(api_key, *a, **k):
        seen.append(
            (
                api_key,
                request.args.get("apikey"),
                request.args.get("interval"),
                request.query_string,
            )
        )
        return None, None

    monkeypatch.setattr(ticker_endpoint, "get_auth_token_broker", fake_get_auth_token_broker)
    token, _ = device_token()
    resp = _send(
        client,
        "get",
        "/api/v1/ticker/NSE:SBIN",
        query_string={"interval": "D", "from": "2026-11-01", "to": "2026-11-27"},
        headers=bearer(token),
    )
    assert resp.status_code == 403
    assert resp.get_json() == {"status": "error", "message": "Invalid openalgo apikey"}
    [(api_key, in_args, interval, raw_query)] = seen
    assert api_key == ACCOUNT_KEY
    assert in_args == ACCOUNT_KEY
    assert interval == "D"
    assert ACCOUNT_KEY.encode() not in raw_query


def test_after_a_new_api_key_the_next_request_uses_it(client, placed):
    token, _ = device_token(("read:market", "write:orders"))
    _send(client, "post", "/api/v1/placeorder", json=ORDER, headers=bearer(token))
    auth_db.upsert_api_key("trader", NEW_KEY)
    _send(client, "post", "/api/v1/placeorder", json=ORDER, headers=bearer(token))
    assert [call["api_key"] for call in placed] == [ACCOUNT_KEY, NEW_KEY]


# --- refusals --------------------------------------------------------------------------

NOT_FOR_DEVICES = "Signed-in devices cannot use this part of the API. Use your API key for it."


def _refused(resp, status, error, scope=None):
    assert resp.status_code == status, resp.get_data(as_text=True)
    challenge = f'Bearer realm="openalgo", error="{error}"'
    if scope:
        challenge += f', scope="{scope}"'
    assert resp.headers["WWW-Authenticate"] == challenge
    if resp.request.method != "HEAD":
        body = resp.get_json()
        assert body["status"] == "error"
        assert body["error"] == error
        assert body["message"]
        return body
    return None


def test_an_unmapped_endpoint_is_refused(client, monkeypatch):
    monkeypatch.delitem(api_scope_map.API_SCOPES, ("/api/v1/quotes", "POST"))
    token, _ = device_token()
    resp = _send(
        client,
        "post",
        "/api/v1/quotes",
        json={"symbol": "SBIN", "exchange": "NSE"},
        headers=bearer(token),
    )
    assert _refused(resp, 403, "insufficient_scope")["message"] == NOT_FOR_DEVICES


@pytest.mark.parametrize("path", ["/api/v1/ticker/SBIN", "/api/v1/instruments"])
def test_head_is_refused(client, path):
    token, _ = device_token()
    _refused(_send(client, "head", path, headers=bearer(token)), 403, "insufficient_scope")


def test_a_missing_scope_is_403_naming_it(client):
    token, _ = device_token(("read:market",))
    resp = _send(client, "post", "/api/v1/funds", json={}, headers=bearer(token))
    body = _refused(resp, 403, "insufficient_scope", "read:account")
    assert "Account" in body["message"]


def test_analyzer_toggle_is_not_for_devices(client):
    token, _ = device_token(("read:market", "read:account", "write:orders"))
    resp = _send(
        client, "post", "/api/v1/analyzer/toggle", json={"mode": True}, headers=bearer(token)
    )
    assert _refused(resp, 403, "insufficient_scope")["message"] == NOT_FOR_DEVICES


def test_a_signed_out_device_is_401(client):
    token, device_id = device_token()
    svc.sign_out(device_id, reason="signed_out")
    resp = _send(client, "post", "/api/v1/funds", json={}, headers=bearer(token))
    body = _refused(resp, 401, "invalid_token")
    assert body["message"] == "This device was signed out. Sign in again from the app."


def test_an_account_without_an_api_key_is_403(client, monkeypatch):
    token, _ = device_token()
    monkeypatch.setattr(api_gate, "_account_api_key", lambda username: None)
    resp = _send(client, "post", "/api/v1/funds", json={}, headers=bearer(token))
    body = _refused(resp, 403, "insufficient_scope")
    assert body["message"] == (
        "Create your API key on the API Key page; signed-in devices use it on the server."
    )


def test_a_json_list_body_is_invalid_request(client):
    token, _ = device_token()
    resp = _send(client, "post", "/api/v1/funds", json=[{"x": 1}], headers=bearer(token))
    _refused(resp, 400, "invalid_request")


def test_an_unparseable_body_is_invalid_request(client):
    token, _ = device_token()
    resp = _send(
        client,
        "post",
        "/api/v1/funds",
        data="{not json",
        content_type="application/json",
        headers=bearer(token),
    )
    _refused(resp, 400, "invalid_request")


def test_the_switch_off_is_401(client, monkeypatch):
    token, _ = device_token()
    store_device_settings(enabled=False)
    resp = _send(client, "post", "/api/v1/funds", json={}, headers=bearer(token))
    body = _refused(resp, 401, "invalid_token")
    assert body["message"] == "Device sign-in is turned off on this server."


def test_writes_off_refuses_an_order(client, monkeypatch, placed):
    token, _ = device_token(("read:market", "write:orders"))
    store_device_settings(write_enabled=False)
    resp = _send(client, "post", "/api/v1/placeorder", json=ORDER, headers=bearer(token))
    _refused(resp, 403, "insufficient_scope", "write:orders")
    assert placed == []


def test_refusals_of_a_genuine_token_are_audited(client, device_env):  # noqa: F811
    token, device_id = device_token(("read:market",))
    _send(client, "post", "/api/v1/funds", json={}, headers=bearer(token))
    _send(client, "post", "/api/v1/analyzer/toggle", json={}, headers=bearer(token))
    entries = _events(device_env, "api.refused")
    assert [(e["device_id"], e["endpoint"], e["reason"]) for e in entries] == [
        (device_id, "/api/v1/funds", "scope"),
        (device_id, "/api/v1/analyzer/toggle", "not_for_devices"),
    ]


# --- tokens only in the header ---------------------------------------------------------


def test_a_token_in_the_query_or_body_takes_todays_path(client, never_verified):
    token = "header.payload.signature"
    today_body = _send(client, "post", "/api/v1/funds", json={})
    in_body = _send(client, "post", "/api/v1/funds", json={"access_token": token})
    in_query = _send(client, "post", "/api/v1/funds", json={}, query_string={"access_token": token})
    for resp in (in_body, in_query):
        assert resp.status_code == today_body.status_code == 400
        assert "WWW-Authenticate" not in resp.headers


def test_a_valid_token_in_the_query_or_body_is_not_accepted(client):
    token, _ = device_token()
    in_body = _send(client, "post", "/api/v1/funds", json={"access_token": token})
    in_query = _send(client, "post", "/api/v1/funds", json={}, query_string={"access_token": token})
    for resp in (in_body, in_query):
        assert resp.status_code == 400
        assert "Invalid openalgo apikey" not in resp.get_data(as_text=True)


# --- the IP ban ------------------------------------------------------------------------


def test_a_junk_token_counts_against_the_resolved_address(client, banned):
    _send(
        client,
        "post",
        "/api/v1/funds",
        json={},
        ip="127.0.0.1",
        headers={"Authorization": "Bearer junk.junk.junk", "X-Real-IP": "49.36.12.7"},
    )
    _send(client, "post", "/api/v1/funds", json={}, headers=bearer(forged_token()))
    assert banned == ["49.36.12.7", LAN_DEVICE]


def test_an_expired_genuine_token_is_not_counted(client, banned, monkeypatch):
    _token, device_id = device_token()
    stale = expired_token(monkeypatch, device_id)
    resp = _send(client, "post", "/api/v1/funds", json={}, headers=bearer(stale))
    _refused(resp, 401, "invalid_token")
    assert banned == []


def test_a_remote_mcp_token_is_refused_on_the_api_and_not_counted(client, banned):
    from utils import oauth_tokens

    mcp_token, _, _ = oauth_tokens.issue_access_token(
        user_id=1, client_id="claude", scope="read:market read:account write:orders"
    )
    resp = _send(client, "post", "/api/v1/funds", json={}, headers=bearer(mcp_token))
    _refused(resp, 401, "invalid_token")
    assert banned == []
    # It still verifies where /mcp checks it.
    assert oauth_tokens.verify_access_token(mcp_token)["client_id"] == "claude"


def test_an_untrusted_docker_gateway_is_never_counted(client, banned, monkeypatch):
    monkeypatch.setattr(client_ip, "_docker_gateway", lambda: "172.17.0.1")
    resp = _send(
        client,
        "post",
        "/api/v1/funds",
        json={},
        ip="172.17.0.1",
        headers={"Authorization": "Bearer junk.junk.junk", "X-Real-IP": "49.36.12.7"},
    )
    assert resp.status_code == 401
    assert banned == []


# --- audit and last use ----------------------------------------------------------------


def test_an_order_writes_one_api_write_line_and_no_body(client, placed, device_env):  # noqa: F811
    token, device_id = device_token(("read:market", "write:orders"))
    resp = _send(client, "post", "/api/v1/placeorder", json=ORDER, headers=bearer(token))
    assert resp.status_code == 200
    [entry] = _events(device_env, "api.write")
    assert set(entry) == {
        "ts",
        "event",
        "ip",
        "device_id",
        "jti",
        "endpoint",
        "status",
        "params_hash",
        "duration_ms",
    }
    assert entry["device_id"] == device_id
    assert entry["endpoint"] == "/api/v1/placeorder"
    assert entry["status"] == 200
    assert entry["ip"] == LAN_DEVICE
    canonical = json.dumps(ORDER, sort_keys=True, separators=(",", ":"))
    assert entry["params_hash"] == hashlib.sha256(canonical.encode()).hexdigest()[:16]
    raw = device_env.read_text(encoding="utf-8")
    assert "SBIN" not in raw and ACCOUNT_KEY not in raw and token not in raw


def test_a_read_writes_no_api_write_line_and_records_last_use(
    client,
    monkeypatch,
    device_env,  # noqa: F811
):
    import restx_api.funds as funds_endpoint

    monkeypatch.setattr(
        funds_endpoint, "get_funds", lambda api_key: (True, {"status": "success", "data": {}}, 200)
    )
    touched = []
    monkeypatch.setattr(
        svc, "touch", lambda public_id, *, ip, via: touched.append((public_id, ip, via))
    )
    token, device_id = device_token()
    resp = _send(client, "post", "/api/v1/funds", json={}, headers=bearer(token))
    assert resp.status_code == 200, resp.get_json()
    assert _events(device_env, "api.write") == []
    assert touched == [(device_id, LAN_DEVICE, "api")]


# --- the Werkzeug contract the substitution relies on ----------------------------------


def test_werkzeug_contract_for_bodies_and_args(app):
    """Written against Werkzeug 3.1.9: ``_cached_json`` and the ``args`` cached property.

    If this fails after a Werkzeug upgrade, the gate's substitution no longer
    reaches the endpoints and must be rewritten for the new version.
    """
    installed = version("werkzeug")
    with app.test_request_context("/api/v1/funds", method="POST", data=b'{"symbol": "SBIN"}'):
        assert request.mimetype == ""
        api_gate.substitute_api_key("the-key")
        expected = {"symbol": "SBIN", "apikey": "the-key"}
        assert request.json == expected, f"Werkzeug {installed} (written against 3.1.9)"
        assert request.get_json() == expected
        assert request.get_json(silent=True) == expected
        assert request.get_json(force=True) == expected
    with app.test_request_context("/api/v1/ticker/SBIN?interval=D", method="GET"):
        before = dict(request.environ)
        api_gate.substitute_api_key("the-key")
        assert request.args["apikey"] == "the-key", f"Werkzeug {installed}"
        assert request.args["interval"] == "D"
        assert request.environ == before
        assert request.environ["QUERY_STRING"] == "interval=D"
    assert WRITTEN_AGAINST_WERKZEUG.split(".")[0] == installed.split(".")[0]


# --- the key never leaves --------------------------------------------------------------

#: A body each mapped endpoint accepts, as far as its own validation goes.
VALID_BODIES = {
    "placeorder": ORDER,
    "placesmartorder": {**ORDER, "position_size": "1"},
    "modifyorder": {
        **ORDER,
        "orderid": "1",
        "price": "0",
        "disclosed_quantity": "0",
        "trigger_price": "0",
    },
    "cancelorder": {"strategy": "phone", "orderid": "1"},
    "closeposition": {"strategy": "phone"},
    "cancelallorder": {"strategy": "phone"},
    "basketorder": {
        "strategy": "phone",
        "orders": [{k: v for k, v in ORDER.items() if k != "strategy"}],
    },
    "splitorder": {**ORDER, "quantity": "10", "splitsize": "5"},
    "optionsorder": {
        "strategy": "phone",
        "underlying": "NIFTY",
        "exchange": "NSE_INDEX",
        "expiry_date": "30DEC26",
        "offset": "ATM",
        "option_type": "CE",
        "action": "BUY",
        "quantity": "75",
        "pricetype": "MARKET",
        "product": "MIS",
    },
    "optionsmultiorder": {
        "strategy": "phone",
        "underlying": "NIFTY",
        "exchange": "NSE_INDEX",
        "expiry_date": "30DEC26",
        "legs": [{"offset": "ATM", "option_type": "CE", "action": "BUY", "quantity": 75}],
    },
    "placegttorder": {
        **ORDER,
        "trigger_type": "single",
        "pricetype": "LIMIT",
        "product": "CNC",
        "price": 100,
        "triggerprice_sl": 99,
    },
    "modifygttorder": {
        **ORDER,
        "trigger_id": "1",
        "trigger_type": "single",
        "pricetype": "LIMIT",
        "product": "CNC",
        "price": 100,
        "triggerprice_sl": 99,
    },
    "cancelgttorder": {"strategy": "phone", "trigger_id": "1"},
    "strategy/start": {"strategy_id": "1", "mode": "sandbox"},
    "strategy/stop": {"strategy_id": "1"},
    "strategy/close_all": {"strategy_id": "1"},
    "strategy/close_leg": {"strategy_id": "1", "leg_id": "1"},
    "funds": {},
    "orderbook": {},
    "tradebook": {},
    "positionbook": {},
    "holdings": {},
    "orderstatus": {"strategy": "phone", "orderid": "1"},
    "openposition": {"strategy": "phone", "symbol": "SBIN", "exchange": "NSE", "product": "MIS"},
    "margin": {
        "positions": [
            {
                "symbol": "SBIN",
                "exchange": "NSE",
                "action": "BUY",
                "quantity": "1",
                "product": "MIS",
                "pricetype": "MARKET",
            }
        ]
    },
    "analyzer": {},
    "gttorderbook": {},
    "pnl/symbols": {},
    "portfolio/holdings": {},
    "strategy/list": {},
    "strategy/status": {"strategy_id": "1"},
    "strategy/runs": {"strategy_id": "1"},
    "strategy/orders": {"strategy_id": "1"},
    "strategy/events": {"strategy_id": "1"},
    "quotes": {"symbol": "SBIN", "exchange": "NSE"},
    "multiquotes": {"symbols": [{"symbol": "SBIN", "exchange": "NSE"}]},
    "depth": {"symbol": "SBIN", "exchange": "NSE"},
    "history": {
        "symbol": "SBIN",
        "exchange": "NSE",
        "interval": "D",
        "start_date": "2026-11-01",
        "end_date": "2026-11-27",
    },
    "intervals": {},
    "symbol": {"symbol": "SBIN", "exchange": "NSE"},
    "search": {"query": "SBIN"},
    "expiry": {"symbol": "NIFTY", "exchange": "NFO", "instrumenttype": "options"},
    "optionsymbol": {
        "underlying": "NIFTY",
        "exchange": "NSE_INDEX",
        "expiry_date": "30DEC26",
        "offset": "ATM",
        "option_type": "CE",
    },
    "optionchain": {"underlying": "NIFTY", "exchange": "NSE_INDEX", "expiry_date": "30DEC26"},
    "optiongreeks": {"symbol": "NIFTY30DEC2626000CE", "exchange": "NFO"},
    "multioptiongreeks": {"symbols": [{"symbol": "NIFTY30DEC2626000CE", "exchange": "NFO"}]},
    "syntheticfuture": {"underlying": "NIFTY", "exchange": "NSE_INDEX", "expiry_date": "30DEC26"},
    "market/holidays": {},
    "market/timings": {"date": "2026-11-27"},
    "charges": {
        "symbol": "SBIN",
        "exchange": "NSE",
        "action": "BUY",
        "product": "MIS",
        "quantity": "1",
        "price": "800",
    },
    "portfolio/backtest": {
        "holdings": [{"symbol": "SBIN", "exchange": "NSE", "weight": 100}],
        "start_date": "2026-01-01",
        "end_date": "2026-11-27",
    },
    "portfolio/tearsheet": {
        "holdings": [{"symbol": "SBIN", "exchange": "NSE", "weight": 100}],
        "start_date": "2026-01-01",
        "end_date": "2026-11-27",
    },
    "sip/backtest": {
        "symbol": "SBIN",
        "exchange": "NSE",
        "amount": 1000,
        "start_date": "2026-01-01",
        "end_date": "2026-11-27",
    },
    "sectorrotation": {},
    "ping": {},
}

VALID_QUERIES = {
    "ticker/<string:symbol>": {"interval": "D", "from": "2026-11-01", "to": "2026-11-27"},
    "instruments": {"exchange": "NSE"},
    "portfolio/benchmarks": {},
    "sip/frequencies": {},
    "sectorrotation/options": {},
}

MALFORMED_BODY = {"quantity": "many", "symbol": ["not", "a", "string"], "not_a_field": True}
MALFORMED_QUERY = {"interval": "fortnight", "exchange": "MOON", "from": "yesterday"}


def _no_broker_session(monkeypatch):
    """get_auth_token_broker answers "no session" wherever it was imported; live mode."""
    original = auth_db.get_auth_token_broker

    def no_session(api_key, include_feed_token=False, *a, **k):
        return (None, None, None) if include_feed_token else (None, None)

    from database import settings_db

    analyze = settings_db.get_analyze_mode
    for module in list(sys.modules.values()):
        for name, value in list(getattr(module, "__dict__", {}).items()):
            if value is original:
                monkeypatch.setattr(module, name, no_session)
            elif value is analyze:
                monkeypatch.setattr(module, name, lambda: False)


def _drive_every_mapped_endpoint(client, token, bodies, queries):
    seen = []
    for (rule, method), _scope in sorted(api_scope_map.API_SCOPES.items()):
        name = rule.removeprefix("/api/v1/")
        url = rule.replace("<string:symbol>", "NSE:SBIN")
        if method == "GET":
            resp = _send(client, "get", url, query_string=queries[name], headers=bearer(token))
        else:
            resp = _send(client, "post", url, json=bodies[name], headers=bearer(token))
        assert "WWW-Authenticate" not in resp.headers, (rule, resp.get_data(as_text=True))
        seen.append((rule, resp.status_code, resp.get_data(as_text=True)))
    return seen


@pytest.mark.timeout(300)
def test_the_key_never_reaches_a_response_or_an_order_log(client, monkeypatch, order_logs):
    _no_broker_session(monkeypatch)
    token, _ = device_token(("read:market", "read:account", "write:orders"))
    passes = [
        _drive_every_mapped_endpoint(client, token, VALID_BODIES, VALID_QUERIES),
        _drive_every_mapped_endpoint(
            client,
            token,
            dict.fromkeys(VALID_BODIES, MALFORMED_BODY),
            dict.fromkeys(VALID_QUERIES, MALFORMED_QUERY),
        ),
    ]
    assert set(VALID_BODIES) | set(VALID_QUERIES) == {
        rule.removeprefix("/api/v1/") for rule, _method in api_scope_map.API_SCOPES
    }
    assert len(passes[0]) == len(api_scope_map.API_SCOPES) == 60
    for results in passes:
        for rule, _status, body in results:
            assert ACCOUNT_KEY not in body, rule
            assert ACCOUNT_KEY[:24] not in body, rule
    for row in order_logs():
        assert ACCOUNT_KEY not in row
        assert ACCOUNT_KEY[:24] not in row


# --- no web session --------------------------------------------------------------------


def test_device_requests_never_touch_the_web_session(app, monkeypatch, placed):
    import restx_api.funds as funds_endpoint

    monkeypatch.setattr(
        funds_endpoint, "get_funds", lambda api_key: (True, {"status": "success", "data": {}}, 200)
    )
    token, device_id = device_token(("read:market", "read:account", "write:orders"))
    touched = forbid_web_session(monkeypatch, app)
    client = app.test_client()
    assert _send(client, "post", "/api/v1/funds", json={}, headers=bearer(token)).status_code == 200
    assert (
        _send(client, "post", "/api/v1/placeorder", json=ORDER, headers=bearer(token)).status_code
        == 200
    )
    _send(client, "post", "/api/v1/analyzer/toggle", json={}, headers=bearer(token))
    _send(client, "post", "/api/v1/funds", json={}, headers=bearer("junk"))
    svc.sign_out(device_id, reason="signed_out")
    _send(client, "post", "/api/v1/funds", json={}, headers=bearer(token))
    assert touched == []


def test_the_gate_is_installed_once_per_app(app):
    from restx_api import api_v1_bp

    api_gate.install_api_v1_gate(api_v1_bp, app)
    assert app.before_request_funcs["api_v1"].count(api_gate._gate) == 1


def test_the_gate_installs_on_a_blueprint_before_registration():
    from flask import Blueprint

    bp = Blueprint("fresh_api", __name__, url_prefix="/api/v1")

    @bp.route("/ping", methods=["POST"])
    def ping():
        return {"ok": True}

    api_gate.install_api_v1_gate(bp)
    app = Flask(__name__)
    app.register_blueprint(bp)
    assert api_gate._gate in app.before_request_funcs["fresh_api"]


def test_a_device_token_is_checked_before_the_endpoint_runs(client, monkeypatch):
    import restx_api.funds as funds_endpoint

    calls = []
    monkeypatch.setattr(funds_endpoint, "get_funds", lambda api_key: calls.append(api_key))
    started = time.monotonic()
    resp = _send(client, "post", "/api/v1/funds", json={}, headers=bearer("junk"))
    assert resp.status_code == 401
    assert calls == []
    assert time.monotonic() - started < 5
