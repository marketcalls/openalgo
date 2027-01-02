"""A login from before the daily rollover cannot get the account's API key.

GET /auth/session-status returns the key to the page, and the POST routes
/auth/broker/resume and /auth/broker/login lead to a login that may read it.
app.py's rollover check skips all three, and the session is a signed cookie
that can be copied, so a copy from an earlier day must get nothing from them
once the trader has logged in again (GHSA-w68v-6xcm-mq57), to the same broker
or to one whose logins do not end each day.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest
import pytz
from flask import Flask
from test_apikey_session_identity import TRADER_KEY, keys  # noqa: F401

import database.auth_db as auth_db
import utils.broker_keys as broker_keys
import utils.session as session_utils
from blueprints.apikey import api_key_bp
from blueprints.auth import auth_bp
from blueprints.websocket_example import websocket_bp

IST = pytz.timezone("Asia/Kolkata")
ROLLOVER = IST.localize(datetime(2027, 1, 5, 3, 0))


@pytest.fixture
def trader(keys, monkeypatch):  # noqa: F811
    """The trader's account, logged in to an Indian broker after the rollover."""
    monkeypatch.setattr(session_utils, "is_session_expiry_disabled", lambda: False)
    monkeypatch.setattr(session_utils, "_todays_rollover_boundary", lambda now=None: ROLLOVER)
    monkeypatch.setattr("utils.session.datetime", _Clock)
    auth_db.upsert_auth("trader", "token-of-today", "zerodha")
    _Clock.now_ist = ROLLOVER + timedelta(hours=7)
    return "trader"


class _Clock(datetime):
    now_ist = ROLLOVER

    @classmethod
    def now(cls, tz=None):
        return cls.now_ist.astimezone(tz) if tz else cls.now_ist.replace(tzinfo=None)


def _browser(login_time: datetime | None, **changes):
    app = Flask(__name__)
    app.secret_key = "session-status-tests"

    @app.before_request
    def drop_ended_sessions():
        session_utils.end_session_if_signed_out()

    for blueprint in (auth_bp, api_key_bp, websocket_bp):
        app.register_blueprint(blueprint)
    client = app.test_client()
    with client.session_transaction() as cookie:
        cookie.update({"user": "trader", "logged_in": True, "broker": "zerodha"})
        if login_time is not None:
            cookie.update({"login_time": login_time.isoformat(), "auth_at": login_time.isoformat()})
        cookie.update(changes)
    return client


def _status(client) -> dict:
    response = client.get("/auth/session-status")
    assert response.status_code == 200
    return response.get_json()


def test_a_login_from_today_gets_the_key(trader):
    body = _status(_browser(ROLLOVER + timedelta(hours=6)))

    assert body["authenticated"] is True
    assert body["api_key"] == TRADER_KEY


@pytest.mark.parametrize(
    "login_time",
    [
        pytest.param(ROLLOVER - timedelta(minutes=1), id="a minute before the rollover"),
        pytest.param(ROLLOVER - timedelta(days=3), id="three days old"),
        pytest.param(None, id="without a login time"),
    ],
)
def test_a_login_from_before_the_rollover_is_signed_out(trader, login_time):
    body = _status(_browser(login_time))

    assert body["authenticated"] is False
    assert body["logged_in"] is False
    assert not {"api_key", "user", "broker", "active_sessions"} & set(body)


def test_asking_ends_nothing_for_the_other_devices(trader):
    """A tab left open overnight polls this route beside a device that logged in today."""
    _status(_browser(ROLLOVER - timedelta(hours=10)))

    assert auth_db.get_auth_token("trader") == "token-of-today"


@pytest.mark.parametrize("token_after", [None, "token-of-a-new-login"])
def test_ending_an_old_login_spares_one_stored_meanwhile(trader, monkeypatch, token_after):
    """A login can complete between the check that ends the old one and the write."""

    def clear_symbols():
        if token_after:
            auth_db.upsert_auth("trader", token_after, "deltaexchange")

    monkeypatch.setattr("database.master_contract_cache_hook.clear_cache_on_logout", clear_symbols)

    old = _browser(ROLLOVER - timedelta(hours=10))
    assert old.get("/apikey", headers={"Accept": "application/json"}).status_code == 401

    assert auth_db.get_auth_token("trader") == token_after


def test_ending_an_old_login_spares_one_that_is_just_registering(trader, monkeypatch):
    """A login stores its token first and lists its device next."""
    monkeypatch.setattr(auth_db, "_now_ist", lambda: _Clock.now(IST))
    monkeypatch.setattr(
        "database.master_contract_cache_hook.clear_cache_on_logout",
        lambda: auth_db.register_session("trader", "the-new-device", broker="zerodha"),
    )

    old = _browser(ROLLOVER - timedelta(hours=10))
    assert old.get("/apikey", headers={"Accept": "application/json"}).status_code == 401

    assert auth_db.get_auth_token("trader") == "token-of-today"


@pytest.fixture
def crypto_trader(keys, monkeypatch):  # noqa: F811
    """The trader logged in to a crypto broker ten days ago, and is still logged in."""
    monkeypatch.delenv("DISABLE_SESSION_EXPIRY", raising=False)
    monkeypatch.setattr(session_utils, "_todays_rollover_boundary", lambda now=None: ROLLOVER)
    monkeypatch.setattr("utils.session.datetime", _Clock)
    _Clock.now_ist = ROLLOVER + timedelta(hours=7)
    auth_db.upsert_auth("trader", "crypto-token", "deltaexchange")
    broker_keys.forget_logged_in_broker()
    yield "trader"
    broker_keys.forget_logged_in_broker()


KEY_ROUTES = ["/auth/session-status", "/api/websocket/apikey", "/apikey"]


def _hands_out_the_key(client, route) -> bool:
    answer = client.get(route, headers={"Accept": "application/json"})
    return TRADER_KEY in answer.get_data(as_text=True)


@pytest.mark.parametrize("route", KEY_ROUTES)
def test_a_crypto_login_runs_past_the_rollover(crypto_trader, route):
    browser = _browser(ROLLOVER - timedelta(days=10), broker="deltaexchange")

    assert _hands_out_the_key(browser, route)


@pytest.mark.parametrize("broker_before", ["zerodha", "coindcx", None])
@pytest.mark.parametrize("route", KEY_ROUTES)
def test_a_login_to_the_broker_before_has_ended(crypto_trader, route, broker_before):
    browser = _browser(ROLLOVER - timedelta(days=11), broker=broker_before)

    assert not _hands_out_the_key(browser, route)


def test_ending_it_leaves_the_crypto_login_alone(crypto_trader):
    """The page routes revoke the broker token when they end an expired login."""
    browser = _browser(ROLLOVER - timedelta(days=11))

    assert browser.get("/apikey", headers={"Accept": "application/json"}).status_code == 401

    assert auth_db.get_auth_token("trader") == "crypto-token"
    assert _hands_out_the_key(
        _browser(ROLLOVER - timedelta(days=10), broker="deltaexchange"), "/auth/session-status"
    )


@pytest.mark.parametrize("path", ["/auth/broker/resume", "/auth/session-status"])
def test_a_sign_in_without_a_broker_ends_at_the_rollover(crypto_trader, path):
    """It could otherwise join the crypto login, and then read the key."""
    browser = _browser(ROLLOVER - timedelta(days=11), logged_in=False, broker=None)

    answer = browser.open(path, method="POST" if path.endswith("resume") else "GET")

    assert answer.status_code == (401 if path.endswith("resume") else 200)
    assert not _status(browser)["authenticated"]


def test_the_daily_expiry_turned_off_keeps_every_login(crypto_trader, monkeypatch):
    monkeypatch.setenv("DISABLE_SESSION_EXPIRY", "true")

    assert _hands_out_the_key(_browser(ROLLOVER - timedelta(days=11)), "/apikey")


def test_a_sign_in_that_still_needs_its_broker_is_not_signed_out(trader):
    client = _browser(ROLLOVER + timedelta(hours=6), logged_in=False, broker=None)

    body = _status(client)

    assert body["authenticated"] is True
    assert body["logged_in"] is False
    assert "api_key" not in body


@pytest.fixture
def broker_accepts_the_token(monkeypatch):
    monkeypatch.setattr("blueprints.auth._token_check", lambda broker, token: ("accepted", None))


@pytest.mark.parametrize("broker_then", ["zerodha", "fyers"])
def test_an_old_login_cannot_join_the_broker_session_of_today(
    trader, broker_accepts_the_token, broker_then
):
    """The trader may have changed broker since, so the cookie names another one."""
    browser = _browser(ROLLOVER - timedelta(hours=10), broker=broker_then)

    response = browser.post("/auth/broker/resume")

    assert response.status_code == 401
    assert _status(browser)["authenticated"] is False
    assert auth_db.get_auth_token("trader") == "token-of-today"


@pytest.mark.parametrize(("hours", "started"), [(-10, False), (6, True)])
def test_only_a_login_from_today_can_start_a_broker_login(trader, monkeypatch, hours, started):
    """Some brokers answer without the cookie, so the login itself must not begin."""
    monkeypatch.setattr("utils.broker_keys.enabled_brokers", lambda: ["iiflcapital"])
    monkeypatch.setattr("utils.broker_keys.keys_for_login", lambda broker: broker)
    monkeypatch.setattr("utils.broker_switch.refusal_for_login", lambda broker, user: None)
    begin = Mock(return_value="/login-page")
    monkeypatch.setattr("utils.broker_login.start_broker_login", begin)

    response = _browser(ROLLOVER + timedelta(hours=hours)).post(
        "/auth/broker/login", json={"broker": "iiflcapital"}
    )

    assert response.status_code == (200 if started else 401)
    assert begin.called is started
    assert auth_db.get_auth_token("trader") == "token-of-today"


def test_a_login_from_today_may_go_back_to_its_broker_session(trader, monkeypatch):
    monkeypatch.setattr("blueprints.auth._browser_session_live", lambda: True)

    response = _browser(ROLLOVER + timedelta(hours=6)).post("/auth/broker/resume")

    assert response.get_json() == {"status": "success", "redirect": "/dashboard"}
