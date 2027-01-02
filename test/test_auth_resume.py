"""Regression tests for OpenAlgo login broker-session resume."""

import atexit
import importlib
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytz
from flask import Flask, session

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TEST_DB = Path(__file__).resolve().parents[1] / "tmp" / "test_auth_resume.db"
TEST_DB.parent.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("DATABASE_URL", f"sqlite:///{TEST_DB.as_posix()}")
atexit.register(lambda: TEST_DB.unlink(missing_ok=True))

import blueprints.auth as auth_bp_module  # noqa: E402
import database.auth_db as auth_db  # noqa: E402
import utils.auth_utils as auth_utils  # noqa: E402
import utils.broker_keys as broker_keys  # noqa: E402

_REAL_TOKEN_STILL_CURRENT = broker_keys.token_still_current
_REAL_STORED_SESSION_UNCHANGED = auth_bp_module._stored_session_unchanged
_REAL_IMPORT_MODULE = importlib.import_module


@pytest.fixture(autouse=True)
def _keys_in_place(monkeypatch):
    """Resume puts the stored broker's keys in place before validating its token.

    These tests are about the validation, so the keys are taken as available.
    Without this a missing key would refuse the resume first, and every test
    expecting a refusal would pass without reaching the check it is about.
    """
    monkeypatch.setattr(auth_utils, "begin_broker_login", lambda *args, **kwargs: None)
    # The session these tests read is a stand-in, so it is taken as still stored
    # and issued today; the tests on a real store put both back.
    monkeypatch.setattr(auth_bp_module, "_stored_session_unchanged", lambda *args: True)
    monkeypatch.setattr(broker_keys, "token_still_current", lambda *args: True)


@pytest.fixture()
def app_context():
    app = Flask(__name__)
    app.secret_key = "test-secret"
    with app.test_request_context("/auth/login", method="POST"):
        yield


def _auth_record(broker="dhan"):
    return SimpleNamespace(
        auth="encrypted-token",
        feed_token=None,
        broker=broker,
        user_id="client-id",
        is_revoked=False,
    )


def test_resume_rejects_broker_test_auth_failure(monkeypatch, app_context):
    """Dhan-style test_auth_token failure must force broker login."""
    session["user"] = "rajandran"

    fake_funds = SimpleNamespace(
        test_auth_token=lambda token: (False, "Client ID or token is invalid or expired"),
        get_margin_data=lambda token: pytest.fail("get_margin_data should not run"),
    )

    monkeypatch.setattr(auth_db, "get_auth_token_dbquery", lambda username: _auth_record())
    monkeypatch.setattr(auth_db, "decrypt_token", lambda token: "plain-token")
    monkeypatch.setattr(importlib, "import_module", lambda module_path: fake_funds)
    monkeypatch.setattr(
        auth_utils,
        "handle_auth_success",
        lambda **kwargs: pytest.fail("expired broker token must not resume session"),
    )

    assert auth_bp_module._try_resume_broker_session("rajandran") is None
    assert session.get("logged_in") is not True


def test_resume_rejects_structured_funds_error(monkeypatch, app_context):
    """Brokers without test_auth_token still cannot resume on error payloads."""
    session["user"] = "rajandran"

    fake_funds = SimpleNamespace(
        get_margin_data=lambda token: {"status": "error", "message": "token expired"}
    )

    monkeypatch.setattr(auth_db, "get_auth_token_dbquery", lambda username: _auth_record("zerodha"))
    monkeypatch.setattr(auth_db, "decrypt_token", lambda token: "plain-token")
    monkeypatch.setattr(importlib, "import_module", lambda module_path: fake_funds)
    monkeypatch.setattr(
        auth_utils,
        "handle_auth_success",
        lambda **kwargs: pytest.fail("error funds response must not resume session"),
    )

    assert auth_bp_module._try_resume_broker_session("rajandran") is None
    assert session.get("logged_in") is not True


def test_resume_accepts_valid_broker_validation(monkeypatch, app_context):
    """A genuinely valid broker token can still skip broker login."""
    session["user"] = "rajandran"

    fake_funds = SimpleNamespace(
        test_auth_token=lambda token: (True, None),
        get_margin_data=lambda token: {"availablecash": "100.00"},
    )

    def fake_auth_success(**kwargs):
        from flask import g

        session["logged_in"] = True
        session["broker"] = kwargs["broker"]
        # What the real one records once the session is stored.
        g.broker_login_completed = True

    monkeypatch.setattr(auth_db, "get_auth_token_dbquery", lambda username: _auth_record())
    monkeypatch.setattr(auth_db, "decrypt_token", lambda token: "plain-token")
    monkeypatch.setattr(importlib, "import_module", lambda module_path: fake_funds)
    monkeypatch.setattr(auth_utils, "handle_auth_success", fake_auth_success)

    response, status_code = auth_bp_module._try_resume_broker_session("rajandran")

    assert status_code == 200
    assert response.get_json()["message"] == "Broker session resumed"
    assert session["logged_in"] is True
    assert session["broker"] == "dhan"


def test_login_clears_expired_existing_session_before_password_flow(monkeypatch):
    """A stale browser session on /auth/login must not redirect to dashboard."""
    app = Flask(__name__)
    app.secret_key = "test-secret"

    user = SimpleNamespace(is_totp_required_for=lambda purpose: False)
    revoked = {"called": False}

    monkeypatch.setattr(auth_bp_module, "find_user_by_username", auth_bp_module.User)
    monkeypatch.setattr(auth_bp_module, "is_session_valid", lambda: False)
    monkeypatch.setattr(auth_bp_module, "revoke_user_tokens", lambda: revoked.update(called=True))
    monkeypatch.setattr(auth_bp_module, "authenticate_user", lambda username, password: True)
    monkeypatch.setattr(auth_bp_module, "find_user_by_exact_username", lambda username: user)
    monkeypatch.setattr(auth_bp_module, "_try_resume_broker_session", lambda username: None)
    monkeypatch.setattr(auth_db, "log_login_attempt", lambda *args, **kwargs: None)

    with app.test_request_context(
        "/auth/login",
        method="POST",
        data={"username": "rajandran", "password": "password"},
    ):
        session["user"] = "rajandran"
        session["logged_in"] = True
        session["broker"] = "dhan"

        response, status_code = auth_bp_module.login()

        assert revoked["called"] is True
        assert status_code == 200
        payload = response.get_json()
        assert payload["status"] == "success"
        assert "redirect" not in payload
        assert session["user"] == "rajandran"
        assert session.get("logged_in") is not True


def test_login_get_clears_expired_existing_session(monkeypatch):
    """Direct /auth/login requests should also clear stale full sessions."""
    app = Flask(__name__)
    app.secret_key = "test-secret"

    revoked = {"called": False}

    monkeypatch.setattr(auth_bp_module, "find_user_by_username", auth_bp_module.User)
    monkeypatch.setattr(auth_bp_module, "is_session_valid", lambda: False)
    monkeypatch.setattr(auth_bp_module, "revoke_user_tokens", lambda: revoked.update(called=True))

    with app.test_request_context("/auth/login", method="GET"):
        session["user"] = "rajandran"
        session["logged_in"] = True
        session["broker"] = "dhan"

        response = auth_bp_module.login()

        assert revoked["called"] is True
        assert response.status_code == 302
        assert response.location == "/login"
        assert "user" not in session


# --------------------------------------------------------------------------
# A broker session that has ended is revoked, so Select Broker offers a login
# (issue #2564). These run on a real auth store.
# --------------------------------------------------------------------------

USER = "trader"
IST = pytz.timezone("Asia/Kolkata")


@pytest.fixture
def store(tmp_path, monkeypatch, rollover_half_a_day_away):
    """The auth tables on a file of their own, with the real resume checks."""
    from sqlalchemy.orm import scoped_session, sessionmaker

    from database.engine_factory import create_db_engine

    engine = create_db_engine(f"sqlite:///{(tmp_path / 'auth.db').as_posix()}")
    db = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(auth_db, "engine", engine)
    monkeypatch.setattr(auth_db, "db_session", db)
    previous_query = auth_db.Base.__dict__["query"]
    auth_db.Base.query = db.query_property()
    auth_db.Base.metadata.create_all(engine)
    auth_db.auth_cache.clear()
    broker_keys.forget_logged_in_broker()
    monkeypatch.setattr(broker_keys, "token_still_current", _REAL_TOKEN_STILL_CURRENT)
    monkeypatch.setattr(auth_bp_module, "_stored_session_unchanged", _REAL_STORED_SESSION_UNCHANGED)
    monkeypatch.delenv("DISABLE_SESSION_EXPIRY", raising=False)
    teardowns = []
    monkeypatch.setattr(
        auth_db, "_tear_down_feed", lambda name, broker, revoke: teardowns.append((broker, revoke))
    )
    try:
        yield SimpleNamespace(db=db, teardowns=teardowns)
    finally:
        auth_db.auth_cache.clear()
        broker_keys.forget_logged_in_broker()
        auth_db.Base.query = previous_query
        db.remove()
        engine.dispose()


def _stored(token="tok-1", broker="zerodha", issued=None):
    """A stored broker session, and the broker login that issued it."""
    auth_db.db_session.add(
        auth_db.Auth(name=USER, auth=auth_db.encrypt_token(token), broker=broker, is_revoked=False)
    )
    issued = issued or datetime.now(IST)
    auth_db.db_session.add(
        auth_db.LoginAttempt(
            username=USER,
            status="success",
            login_type="oauth",
            broker=broker,
            timestamp=issued.replace(tzinfo=None),
        )
    )
    auth_db.db_session.commit()


def _row():
    auth_db.db_session.expire_all()
    return auth_db.Auth.query.filter_by(name=USER).one()


def _funds_over_http(monkeypatch, answer):
    """A funds plugin that asks the broker through the shared client, as the real ones do.

    ``answer`` is what the broker's side does with the request: a response, or
    an exception to raise. The plugin turns every failure into an empty result,
    as most plugins do, so only the broker's own answer tells them apart.
    """
    import httpx

    from utils import httpx_client

    calls = []

    def transport(self, request):
        calls.append(str(request.url))
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", transport)

    def get_margin_data(token):
        try:
            response = httpx_client.get_httpx_client().get(
                "https://broker.example/funds", headers={"Authorization": token}, timeout=5
            )
        except httpx.HTTPError:
            return {}
        return response.json() if response.status_code == 200 else {}

    plugin = SimpleNamespace(get_margin_data=get_margin_data)
    monkeypatch.setattr(
        importlib,
        "import_module",
        lambda name, *a: plugin if name.startswith("broker.") else _REAL_IMPORT_MODULE(name, *a),
    )
    monkeypatch.setattr(
        auth_utils,
        "handle_auth_success",
        lambda **kwargs: pytest.fail("an ended or unchecked session must not be resumed"),
    )
    return calls


def _resume():
    from flask import g

    app = Flask(__name__)
    app.secret_key = "test-secret"
    with app.test_request_context("/auth/broker/resume", method="POST"):
        session["user"] = USER
        result = auth_bp_module._try_resume_broker_session(USER)
        return result, g.get("broker_resume_outcome")


def test_resume_revokes_a_token_issued_before_the_rollover_despite_todays_devices(
    store, monkeypatch
):
    """A device session and a resume recorded today do not make yesterday's
    token live: the broker issued it before the rollover. It is revoked
    without asking the broker, and the stored row keeps its broker so the
    feed teardown finds that broker's pool."""
    from utils.session import last_rollover_boundary

    _stored(issued=last_rollover_boundary() - timedelta(hours=6))
    now = datetime.now(IST).replace(tzinfo=None)
    auth_db.db_session.add(
        auth_db.ActiveSession(
            username=USER, session_id="device-1", broker="zerodha", login_time=now, last_seen=now
        )
    )
    auth_db.db_session.add(
        auth_db.LoginAttempt(
            username=USER, status="success", login_type="resume", broker="zerodha", timestamp=now
        )
    )
    auth_db.db_session.commit()
    calls = _funds_over_http(monkeypatch, AssertionError("the broker must not be asked"))

    result, outcome = _resume()

    assert result is None
    assert outcome == "ended"
    assert calls == []
    assert _row().is_revoked is True
    assert store.teardowns == [("zerodha", True)]
    assert auth_db.get_active_sessions(USER) == []
    failed = auth_db.LoginAttempt.query.filter_by(status="failed").one()
    assert (failed.login_type, failed.broker, failed.failure_reason) == (
        "resume",
        "zerodha",
        "token_expired",
    )


def test_resume_revokes_a_token_the_broker_refused(store, monkeypatch):
    import httpx

    _stored()
    calls = _funds_over_http(monkeypatch, httpx.Response(401, json={"message": "Unauthorized"}))

    result, outcome = _resume()

    assert result is None
    assert outcome == "ended"
    assert calls == ["https://broker.example/funds"]
    assert _row().is_revoked is True
    failed = auth_db.LoginAttempt.query.filter_by(status="failed").one()
    assert failed.failure_reason == "broker_refused"


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param("timeout", id="timeout"),
        pytest.param(429, id="rate-limited"),
        pytest.param(503, id="outage"),
    ],
)
def test_resume_keeps_the_token_when_the_broker_did_not_refuse_it(store, monkeypatch, answer):
    """A check that failed for another reason says nothing about the token:
    revoking it would sign every device out of a live session."""
    import httpx

    if answer == "timeout":
        answer = httpx.ReadTimeout("timed out")
    else:
        answer = httpx.Response(answer, json={"message": "token expired? try later"})
    _stored()
    _funds_over_http(monkeypatch, answer)

    result, outcome = _resume()

    assert result is None
    assert outcome == "unknown"
    assert _row().is_revoked is False
    assert auth_db.get_auth_token(USER) == "tok-1"
    assert store.teardowns == []


def test_resume_does_not_revoke_a_login_stored_at_the_write(store, monkeypatch):
    """The broker refused the old token, and a new login stored its own token
    between the check and the revoke: the revoke must not land on the new one."""
    import httpx

    _stored()
    _funds_over_http(monkeypatch, httpx.Response(401, json={"message": "Unauthorized"}))
    real_upsert = auth_bp_module.upsert_auth

    def new_login_first(*args, **kwargs):
        real_upsert(USER, "tok-new", "zerodha")
        return real_upsert(*args, **kwargs)

    monkeypatch.setattr(auth_bp_module, "upsert_auth", new_login_first)

    result, _outcome = _resume()

    assert result is None
    assert _row().is_revoked is False
    assert auth_db.get_auth_token(USER) == "tok-new"
    assert auth_db.LoginAttempt.query.filter_by(status="failed").count() == 0
