"""A login from before the daily rollover cannot get the account's API key.

GET /auth/session-status returns the key to the page, and POST
/auth/broker/resume turns a sign-in into a login that may read it. app.py's
rollover check skips both, and the session is a signed cookie that can be
copied, so a copy from an earlier day must get nothing from either once the
trader has logged in again (GHSA-w68v-6xcm-mq57).
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
import pytz
from flask import Flask
from test_apikey_session_identity import TRADER_KEY, keys  # noqa: F401

import database.auth_db as auth_db
import utils.session as session_utils
from blueprints.auth import auth_bp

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

    app.register_blueprint(auth_bp)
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


def test_a_broker_without_a_daily_rollover_keeps_its_login(trader, monkeypatch):
    monkeypatch.setattr(session_utils, "is_session_expiry_disabled", lambda: True)

    body = _status(_browser(ROLLOVER - timedelta(days=3)))

    assert body["api_key"] == TRADER_KEY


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
    today = (ROLLOVER + timedelta(hours=6)).replace(tzinfo=None)
    auth_db.register_session("trader", "this-morning", broker="zerodha")
    auth_db.ActiveSession.query.update({"login_time": today})
    auth_db.db_session.commit()
    browser = _browser(ROLLOVER - timedelta(hours=10), broker=broker_then, session_id="yesterday")

    response = browser.post("/auth/broker/resume")

    assert response.status_code == 401
    assert _status(browser)["authenticated"] is False
    assert auth_db.get_auth_token("trader") == "token-of-today"


def test_a_login_from_today_may_go_back_to_its_broker_session(trader, monkeypatch):
    monkeypatch.setattr("blueprints.auth._browser_session_live", lambda: True)

    response = _browser(ROLLOVER + timedelta(hours=6)).post("/auth/broker/resume")

    assert response.get_json() == {"status": "success", "redirect": "/dashboard"}
