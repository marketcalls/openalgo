"""The API Key page changes the signed-in account's key and order mode, and no other.

POST /apikey (regenerate the key) and POST /apikey/mode (auto or semi_auto)
take the account from the session. A body naming another account is refused
and changes nothing; a body naming the session's own account, as pages from
older releases send, is accepted. Both POSTs need the CSRF token.
"""

from __future__ import annotations

import ast
import asyncio
import contextlib
import hashlib
import json
import threading
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
import pytz
from flask import Flask
from flask_wtf.csrf import CSRFProtect
from itsdangerous import URLSafeTimedSerializer
from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.pool import NullPool

import database.auth_db as auth_db
import utils.session as session_utils
from blueprints.apikey import api_key_bp
from services import websocket_client
from websocket_proxy.connection_manager import SharedZmqPublisher
from websocket_proxy.server import WebSocketProxy

REPO_ROOT = Path(__file__).resolve().parent.parent
SECRET_KEY = "apikey-session-identity-tests"
TRADER_KEY = "1" * 64
OTHER_KEY = "2" * 64
MODES = '"auto" or "semi_auto"'


def _clear_auth_caches():
    for cache in (
        auth_db.auth_cache,
        auth_db.feed_token_cache,
        auth_db.broker_cache,
        auth_db.verified_api_key_cache,
        auth_db.invalid_api_key_cache,
        auth_db.order_mode_cache,
    ):
        cache.clear()


@pytest.fixture
def keys(monkeypatch, tmp_path):
    """Two accounts with keys in a scratch database: the signed-in trader and another.

    The other account is in semi_auto, so a change to it is visible.
    """
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'auth.db').as_posix()}",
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
    auth_db.upsert_api_key("trader", TRADER_KEY)
    auth_db.upsert_api_key("other", OTHER_KEY)
    assert auth_db.update_order_mode("other", "semi_auto")
    try:
        yield engine
    finally:
        session.remove()
        engine.dispose()
        auth_db.Base.query = original_query
        _clear_auth_caches()


def _rows(engine) -> dict[str, tuple[str, str, str]]:
    """Every stored key row by account: hash, ciphertext and order mode."""
    table = auth_db.ApiKeys.__table__
    with engine.connect() as conn:
        return {
            row.user_id: (row.api_key_hash, row.api_key_encrypted, row.order_mode)
            for row in conn.execute(table.select())
        }


def _app(*, csrf: bool = False) -> Flask:
    app = Flask(__name__)
    app.secret_key = SECRET_KEY
    app.config["WTF_CSRF_ENABLED"] = csrf
    if csrf:
        CSRFProtect(app)
    app.register_blueprint(api_key_bp)
    return app


@pytest.fixture
def bus(monkeypatch):
    """The messages sent to the live feed process, each with the key stored at that moment."""
    sent: list[tuple[str, dict, str | None]] = []
    publisher = Mock(spec=SharedZmqPublisher)
    publisher.publish.side_effect = lambda topic, data: sent.append(
        (topic, data, auth_db.get_api_key_for_tradingview("trader"))
    )
    monkeypatch.setattr(SharedZmqPublisher, "instance", classmethod(lambda cls: publisher))
    return sent


@pytest.fixture
def sign_in(monkeypatch):
    """A browser signed in with a broker login, as check_session_validity reads it."""
    monkeypatch.setattr(session_utils, "is_session_expiry_disabled", lambda: True)
    monkeypatch.setattr(auth_db, "get_sessions_revoked_at", lambda username: None)
    monkeypatch.setattr(auth_db, "get_pre_broker_revoked_at", lambda username: None)

    def signed_in(*, csrf: bool = False, user: str | None = "trader"):
        client = _app(csrf=csrf).test_client()
        stamp = datetime.now(pytz.timezone("Asia/Kolkata")).isoformat()
        with client.session_transaction() as cookie:
            cookie.update({"logged_in": True, "login_time": stamp, "auth_at": stamp})
            if user is not None:
                cookie["user"] = user
        return client

    return signed_in


def _error(response, status: int) -> str:
    assert response.status_code == status, response.get_data(as_text=True)
    body = response.get_json()
    assert body is not None, response.get_data(as_text=True)
    return body["error"]


@pytest.mark.parametrize("named", ["other", "nobody-by-this-name"])
def test_regenerating_for_another_account_is_refused_and_changes_no_key(keys, sign_in, named):
    before = _rows(keys)

    response = sign_in().post("/apikey", json={"user_id": named})

    assert "names an account other than the one signed in" in _error(response, 403)
    assert _rows(keys) == before
    assert auth_db.get_api_key_for_tradingview("other") == OTHER_KEY
    assert auth_db.get_api_key_for_tradingview("trader") == TRADER_KEY


@pytest.mark.parametrize("named", ["other", "nobody-by-this-name"])
def test_switching_another_accounts_order_mode_is_refused(keys, sign_in, named):
    before = _rows(keys)

    response = sign_in().post("/apikey/mode", json={"user_id": named, "mode": "auto"})

    assert "names an account other than the one signed in" in _error(response, 403)
    assert _rows(keys) == before
    assert before["other"][2] == "semi_auto"


@pytest.mark.parametrize("named", [None, 7, ["trader"], {"name": "trader"}, "Trader", ""])
def test_a_user_id_that_is_not_the_signed_in_account_is_refused(keys, sign_in, named):
    before = _rows(keys)
    client = sign_in()

    regenerate = client.post("/apikey", json={"user_id": named})
    mode = client.post("/apikey/mode", json={"user_id": named, "mode": "semi_auto"})

    assert "names an account other than the one signed in" in _error(regenerate, 403)
    assert "names an account other than the one signed in" in _error(mode, 403)
    assert _rows(keys) == before


def test_a_request_with_no_signed_in_account_changes_nothing(keys, sign_in):
    before = _rows(keys)
    client = sign_in(user=None)

    regenerate = client.post("/apikey", json={})
    mode = client.post("/apikey/mode", json={"mode": "auto"})

    assert "Sign in again" in _error(regenerate, 401)
    assert "Sign in again" in _error(mode, 401)
    assert _rows(keys) == before


NOT_AN_OBJECT = [
    pytest.param({"json": []}, id="list"),
    pytest.param({"json": "auto"}, id="string"),
    pytest.param({"json": 5}, id="number"),
    pytest.param({"data": "null", "content_type": "application/json"}, id="null"),
    pytest.param({"data": "{not json", "content_type": "application/json"}, id="malformed"),
    pytest.param({"data": "mode=auto", "content_type": "text/plain"}, id="not json"),
    pytest.param({"data": "mode=auto"}, id="form"),
]


@pytest.mark.parametrize("path", ["/apikey", "/apikey/mode"])
@pytest.mark.parametrize("request_body", NOT_AN_OBJECT)
def test_a_body_that_is_not_a_json_object_is_refused(keys, sign_in, path, request_body):
    before = _rows(keys)

    response = sign_in().post(path, **request_body)

    assert _error(response, 400) == "The request could not be read. Reload the page and try again."
    assert _rows(keys) == before


@pytest.mark.parametrize(
    "mode",
    [
        pytest.param(None, id="missing"),
        pytest.param(1, id="number"),
        pytest.param(True, id="boolean"),
        pytest.param(["semi_auto"], id="list"),
        pytest.param({"mode": "semi_auto"}, id="object"),
        pytest.param("", id="empty"),
        pytest.param("SEMI_AUTO", id="upper case"),
        pytest.param("semi-auto", id="hyphen"),
        pytest.param("semi_auto ", id="trailing space"),
        pytest.param("manual", id="unknown"),
    ],
)
def test_an_order_mode_that_is_not_auto_or_semi_auto_is_refused(keys, sign_in, mode):
    before = _rows(keys)
    body = {} if mode is None else {"mode": mode}

    response = sign_in().post("/apikey/mode", json=body)

    assert MODES in _error(response, 400)
    assert _rows(keys) == before


def test_regenerating_changes_the_signed_in_accounts_key_only(keys, sign_in):
    before = _rows(keys)

    response = sign_in().post("/apikey", json={})

    assert response.status_code == 200, response.get_json()
    new_key = response.get_json()["api_key"]
    assert len(new_key) == 64
    assert new_key != TRADER_KEY
    assert auth_db.get_api_key_for_tradingview("trader") == new_key
    assert auth_db.verify_api_key(new_key) == "trader"
    after = _rows(keys)
    assert after["other"] == before["other"]
    assert after["trader"] != before["trader"]
    assert set(after) == {"trader", "other"}


def test_switching_order_mode_changes_the_signed_in_account_only(keys, sign_in):
    response = sign_in().post("/apikey/mode", json={"mode": "semi_auto"})

    assert response.status_code == 200, response.get_json()
    assert response.get_json()["mode"] == "semi_auto"
    rows = _rows(keys)
    assert rows["trader"][2] == "semi_auto"
    assert rows["other"][2] == "semi_auto"

    back = sign_in().post("/apikey/mode", json={"mode": "auto"})

    assert back.status_code == 200, back.get_json()
    rows = _rows(keys)
    assert rows["trader"][2] == "auto"
    assert rows["other"][2] == "semi_auto"


def test_a_body_naming_the_signed_in_account_is_accepted(keys, sign_in):
    """A page from an older release sends user_id with the signed-in account's name."""
    client = sign_in()

    regenerate = client.post("/apikey", json={"user_id": "trader"})
    mode = client.post("/apikey/mode", json={"user_id": "trader", "mode": "semi_auto"})

    assert regenerate.status_code == 200, regenerate.get_json()
    assert mode.status_code == 200, mode.get_json()
    rows = _rows(keys)
    assert auth_db.get_api_key_for_tradingview("trader") == regenerate.get_json()["api_key"]
    assert rows["trader"][2] == "semi_auto"
    assert auth_db.get_api_key_for_tradingview("other") == OTHER_KEY


def _csrf_token(client) -> str:
    raw = "c" * 40
    with client.session_transaction() as cookie:
        cookie["csrf_token"] = raw
    return URLSafeTimedSerializer(SECRET_KEY, salt="wtf-csrf-token").dumps(raw)


@pytest.mark.parametrize(
    ("path", "body"), [("/apikey", {}), ("/apikey/mode", {"mode": "semi_auto"})]
)
def test_a_change_without_the_csrf_token_is_refused(keys, sign_in, path, body):
    before = _rows(keys)
    client = sign_in(csrf=True)

    missing = client.post(path, json=body)
    forged = client.post(path, json=body, headers={"X-CSRFToken": "not-a-token"})

    assert missing.status_code == 400
    assert forged.status_code == 400
    assert _rows(keys) == before

    allowed = client.post(path, json=body, headers={"X-CSRFToken": _csrf_token(client)})

    assert allowed.status_code == 200, allowed.get_json()
    assert _rows(keys)["trader"] != before["trader"]


def _literal_tuple(path: Path, name: str) -> tuple[str, ...]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == name for target in node.targets
        ):
            return ast.literal_eval(node.value)
    raise AssertionError(f"{name} is not assigned in {path}")


def test_the_api_key_views_are_not_csrf_exempt():
    """app.py exempts views by its own calls and by two name lists; none names this page.

    Read as source: importing app.py builds the whole application.
    """
    app_py = REPO_ROOT / "app.py"
    exempt_calls = [
        ast.unparse(node)
        for node in ast.walk(ast.parse(app_py.read_text(encoding="utf-8")))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "exempt"
    ]
    assert exempt_calls, "app.py has no csrf.exempt calls to check"
    assert [call for call in exempt_calls if "api_key_bp" in call] == []

    listed = _literal_tuple(REPO_ROOT / "blueprints" / "agent.py", "CSRF_EXEMPT_VIEWS")
    listed += _literal_tuple(REPO_ROOT / "blueprints" / "device_oauth.py", "MACHINE_VIEWS")
    assert listed
    assert [name for name in listed if name.startswith("api_key_bp.")] == []


def test_regenerating_ends_the_old_key_in_the_live_feed_process(keys, sign_in, bus):
    """The feed runs in its own process, with its own cache of keys it accepted."""
    response = sign_in().post("/apikey", json={})

    new_key = response.get_json()["api_key"]
    [(topic, message, stored_when_sent)] = bus
    assert topic == "CACHE_INVALIDATE_ALL_trader"
    assert stored_when_sent == new_key

    async def feed_receives_it():
        proxy = WebSocketProxy.__new__(WebSocketProxy)
        proxy.clients = {1: AsyncMock(), 2: AsyncMock()}
        proxy.user_mapping = {1: "trader", 2: "other"}
        proxy._invalidated_clients = set()
        proxy.broker_adapters = {}
        remembered = hashlib.sha256(TRADER_KEY.encode()).hexdigest()
        auth_db.verified_api_key_cache[remembered] = "trader"
        assert auth_db.verify_api_key(TRADER_KEY) == "trader"

        proxy._handle_cache_invalidation(topic, json.dumps(message))
        await asyncio.sleep(0)
        return proxy.clients

    sockets = asyncio.run(feed_receives_it())
    assert auth_db.verify_api_key(TRADER_KEY) is None
    assert auth_db.verify_api_key(new_key) == "trader"
    sockets[1].close.assert_awaited_once()
    assert sockets[1].close.await_args.kwargs["code"] == 1012
    sockets[2].close.assert_not_awaited()


def test_regenerating_moves_openalgos_own_connection_before_the_feed_closes_it(
    keys, sign_in, monkeypatch
):
    """It carries the prices of stops and resting Sandbox orders, which a new one would not."""
    own = websocket_client.WebSocketClient(TRADER_KEY)
    monkeypatch.setattr(websocket_client, "_client_instances", {TRADER_KEY: own})
    key_when_told = []
    publisher = Mock(spec=SharedZmqPublisher)
    publisher.publish.side_effect = lambda topic, data: key_when_told.append(own.api_key)
    monkeypatch.setattr(SharedZmqPublisher, "instance", classmethod(lambda cls: publisher))

    new_key = sign_in().post("/apikey", json={}).get_json()["api_key"]

    assert key_when_told == [new_key]
    assert websocket_client._client_instances == {new_key: own}


def test_two_key_changes_at_once_leave_openalgos_own_connection_on_the_stored_key(
    keys, bus, monkeypatch
):
    own = websocket_client.WebSocketClient(TRADER_KEY)
    monkeypatch.setattr(websocket_client, "_client_instances", {TRADER_KEY: own})
    decrypt, both_read = auth_db.decrypt_token, threading.Barrier(2)

    def read_together(stored):
        with contextlib.suppress(threading.BrokenBarrierError):
            both_read.wait(0.3)
        return decrypt(stored)

    monkeypatch.setattr(auth_db, "decrypt_token", read_together)
    changes = [
        threading.Thread(target=auth_db.upsert_api_key, args=("trader", key * 64)) for key in "ab"
    ]
    for change in changes:
        change.start()
    for change in changes:
        change.join()

    assert auth_db.verify_api_key(own.api_key) == "trader"
    assert websocket_client._client_instances == {own.api_key: own}


def test_a_refused_regeneration_leaves_the_live_feed_alone(keys, sign_in, bus):
    sign_in().post("/apikey", json={"user_id": "other"})

    assert bus == []


def test_the_key_is_replaced_when_the_live_feed_cannot_be_told(keys, sign_in, monkeypatch):
    monkeypatch.setattr(
        SharedZmqPublisher, "instance", classmethod(Mock(side_effect=OSError("no bus")))
    )

    response = sign_in().post("/apikey", json={})

    assert response.status_code == 200
    assert auth_db.verify_api_key(TRADER_KEY) is None
