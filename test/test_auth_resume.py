"""Regression tests for OpenAlgo login broker-session resume."""

import atexit
import importlib
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from flask import Flask, session

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TEST_DB = Path(__file__).resolve().parents[1] / "tmp" / "test_auth_resume.db"
TEST_DB.parent.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("DATABASE_URL", f"sqlite:///{TEST_DB.as_posix()}")
os.environ.setdefault("API_KEY_PEPPER", "a" * 64)
atexit.register(lambda: TEST_DB.unlink(missing_ok=True))

import blueprints.auth as auth_bp_module  # noqa: E402
import database.auth_db as auth_db  # noqa: E402
import utils.auth_utils as auth_utils  # noqa: E402

_REAL_STORED_SESSION_UNCHANGED = auth_bp_module._stored_session_unchanged


@pytest.fixture(autouse=True)
def _keys_in_place(monkeypatch):
    """Resume puts the stored broker's keys in place before validating its token.

    These tests are about the validation, so the keys are taken as available.
    Without this a missing key would refuse the resume first, and every test
    expecting a refusal would pass without reaching the check it is about.
    """
    monkeypatch.setattr(auth_utils, "begin_broker_login", lambda *args, **kwargs: None)
    # The session these tests read is a stand-in, so it is taken as still stored.
    monkeypatch.setattr(auth_bp_module, "_stored_session_unchanged", lambda *args: True)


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
    monkeypatch.setattr(auth_db, "upsert_auth", lambda *args, **kwargs: None)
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
    monkeypatch.setattr(auth_db, "upsert_auth", lambda *args, **kwargs: None)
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
    monkeypatch.setattr(auth_db, "upsert_auth", lambda *args, **kwargs: None)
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

    monkeypatch.setattr(auth_bp_module, "find_user_by_username", lambda: object())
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

    monkeypatch.setattr(auth_bp_module, "find_user_by_username", lambda: object())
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


def test_resume_revokes_unchanged_expired_session_on_funds_failure(monkeypatch, app_context):
    """Confirmed funds auth rejections revoke an unchanged stored session with a fence."""
    session["user"] = "rajandran"
    revoked_calls = []

    fake_funds = SimpleNamespace(
        get_margin_data=lambda token: {"status": "error", "message": "token expired"}
    )

    monkeypatch.setattr(auth_db, "get_auth_token_dbquery", lambda username: _auth_record("fyers"))
    monkeypatch.setattr(auth_db, "decrypt_token", lambda token: "expired-fyers-token")
    monkeypatch.setattr(importlib, "import_module", lambda module_path: fake_funds)
    monkeypatch.setattr(
        auth_db,
        "upsert_auth",
        lambda name, token, broker, **kwargs: revoked_calls.append((name, token, broker, kwargs)),
    )

    assert auth_bp_module._try_resume_broker_session("rajandran") is None
    assert len(revoked_calls) == 1
    assert revoked_calls[0][:3] == ("rajandran", "", "fyers")
    assert revoked_calls[0][3]["revoke"] is True
    fence = revoked_calls[0][3]["fence"]
    assert callable(fence)
    assert fence() is None


def test_resume_does_not_revoke_on_ambiguous_empty_funds_or_rate_limit(monkeypatch, app_context):
    """Ambiguous empty dicts or transient rate-limit payloads must fail resume without revoking."""
    session["user"] = "rajandran"
    revoked_calls = []

    monkeypatch.setattr(auth_db, "get_auth_token_dbquery", lambda username: _auth_record("fyers"))
    monkeypatch.setattr(auth_db, "decrypt_token", lambda token: "token-during-blip")
    monkeypatch.setattr(
        auth_db,
        "upsert_auth",
        lambda *args, **kwargs: revoked_calls.append((args, kwargs)),
    )

    for payload in ({}, {"status": "error", "message": "Rate limit exceeded"}):
        fake_funds = SimpleNamespace(get_margin_data=lambda token, body=payload: body)
        monkeypatch.setattr(importlib, "import_module", lambda module_path, mod=fake_funds: mod)
        assert auth_bp_module._try_resume_broker_session("rajandran") is None

    assert revoked_calls == []


def test_resume_fyers_adapter_distinguishes_auth_rejection_from_429_and_timeout(
    monkeypatch, app_context
):
    """Real Fyers adapter revokes on 401/-16 but preserves session across 429 backoff and timeouts."""
    import broker.fyers.api.funds as fyers_funds

    session["user"] = "rajandran"
    monkeypatch.setenv("BROKER_API_KEY", "FYERS_APP-100")
    monkeypatch.setattr(auth_db, "get_auth_token_dbquery", lambda username: _auth_record("fyers"))
    monkeypatch.setattr(auth_db, "decrypt_token", lambda token: "fyers-token")

    revoked_calls = []
    monkeypatch.setattr(
        auth_db,
        "upsert_auth",
        lambda name, token, broker, **kwargs: revoked_calls.append((name, token, broker, kwargs)),
    )

    class _FakeHttpClient:
        def __init__(self, handler):
            self._handler = handler

        def get(self, url, headers=None, timeout=None):
            return self._handler(url)

    def _clear_fyers_state():
        with fyers_funds._lock:
            fyers_funds._cache.clear()
            fyers_funds._rate_limit.clear()

    # 1. HTTP 429 enters backoff, then immediate uncached backoff: neither may revoke
    _clear_fyers_state()

    def _rate_limited(url):
        req = httpx.Request("GET", url)
        return httpx.Response(429, json={"code": 429, "message": "Too many requests"}, request=req)

    monkeypatch.setattr(fyers_funds, "get_httpx_client", lambda: _FakeHttpClient(_rate_limited))
    assert auth_bp_module._try_resume_broker_session("rajandran") is None
    assert auth_bp_module._try_resume_broker_session("rajandran") is None
    assert revoked_calls == []

    # 2. Transport timeout must not revoke
    _clear_fyers_state()

    def _timeout(url):
        raise httpx.ReadTimeout("timed out", request=httpx.Request("GET", url))

    monkeypatch.setattr(fyers_funds, "get_httpx_client", lambda: _FakeHttpClient(_timeout))
    assert auth_bp_module._try_resume_broker_session("rajandran") is None
    assert revoked_calls == []

    # 3. HTTP 401 must revoke
    _clear_fyers_state()

    def _unauthorized(url):
        req = httpx.Request("GET", url)
        return httpx.Response(
            401,
            json={"s": "error", "code": -16, "message": "Could not authenticate the user"},
            request=req,
        )

    monkeypatch.setattr(fyers_funds, "get_httpx_client", lambda: _FakeHttpClient(_unauthorized))
    assert auth_bp_module._try_resume_broker_session("rajandran") is None
    assert len(revoked_calls) == 1

    # 4. HTTP 200 with code=-16 API rejection must revoke
    _clear_fyers_state()
    revoked_calls.clear()

    def _api_rejected(url):
        req = httpx.Request("GET", url)
        return httpx.Response(
            200,
            json={"s": "error", "code": -16, "message": "Could not authenticate the user"},
            request=req,
        )

    monkeypatch.setattr(fyers_funds, "get_httpx_client", lambda: _FakeHttpClient(_api_rejected))
    assert auth_bp_module._try_resume_broker_session("rajandran") is None
    assert len(revoked_calls) == 1
    assert callable(revoked_calls[0][3]["fence"])
    assert revoked_calls[0][3]["fence"]() is None


@pytest.mark.parametrize("broker_name", ["dhan", "dhan_sandbox"])
def test_resume_dhan_adapters_distinguish_auth_rejection_from_transient_errors(
    monkeypatch, app_context, broker_name
):
    """Dhan & Dhan Sandbox revoke on Invalid_Authentication but preserve on timeout/non-auth error."""
    funds_mod = importlib.import_module(f"broker.{broker_name}.api.funds")

    session["user"] = "rajandran"
    monkeypatch.setenv("BROKER_API_KEY", "110011:::dhan-secret")
    monkeypatch.setattr(
        auth_db, "get_auth_token_dbquery", lambda username: _auth_record(broker_name)
    )
    monkeypatch.setattr(auth_db, "decrypt_token", lambda token: "dhan-token")

    revoked_calls = []
    monkeypatch.setattr(
        auth_db,
        "upsert_auth",
        lambda name, token, broker, **kwargs: revoked_calls.append((name, token, broker, kwargs)),
    )

    class _FakeHttpClient:
        def __init__(self, handler):
            self._handler = handler

        def get(self, url, headers=None, timeout=None):
            return self._handler(url)

    def _timeout(url):
        raise httpx.ReadTimeout("timed out", request=httpx.Request("GET", url))

    monkeypatch.setattr(funds_mod, "get_httpx_client", lambda: _FakeHttpClient(_timeout))
    assert auth_bp_module._try_resume_broker_session("rajandran") is None
    assert revoked_calls == []

    def _non_auth_error(url):
        return SimpleNamespace(
            status_code=503,
            text=json.dumps({"status": "error", "errors": "Rate limit exceeded"}),
        )

    monkeypatch.setattr(funds_mod, "get_httpx_client", lambda: _FakeHttpClient(_non_auth_error))
    assert auth_bp_module._try_resume_broker_session("rajandran") is None
    assert revoked_calls == []

    def _invalid_auth(url):
        return SimpleNamespace(
            status_code=401,
            text=json.dumps(
                {
                    "errorType": "Invalid_Authentication",
                    "errorCode": "DH-901",
                    "errorMessage": "Client ID or user generated access token is invalid or expired.",
                }
            ),
        )

    monkeypatch.setattr(funds_mod, "get_httpx_client", lambda: _FakeHttpClient(_invalid_auth))
    assert auth_bp_module._try_resume_broker_session("rajandran") is None
    assert len(revoked_calls) == 1
    assert revoked_calls[0][:3] == ("rajandran", "", broker_name)
    assert revoked_calls[0][3]["revoke"] is True


def test_resume_fenced_revocation_preserves_session_changed_concurrently(monkeypatch, app_context):
    """When another login writes a new token before revocation commits, the fence refuses revocation."""
    test_user = "resume_fence_user"
    auth_db.init_db()
    auth_db.Auth.query.filter_by(name=test_user).delete()
    auth_db.db_session.commit()
    auth_db.auth_cache.clear()
    auth_db.feed_token_cache.clear()
    auth_db.broker_cache.clear()

    try:
        # Mock side effects of real upsert_auth that require SocketIO/ZMQ in full app runtime
        monkeypatch.setattr(
            "database.cache_invalidation.publish_all_cache_invalidation", lambda *a, **k: True
        )
        monkeypatch.setattr(
            "websocket_proxy.broker_factory.cleanup_pools_for_user", lambda *a, **k: 0
        )

        # Store fresh login token, then restore the real unchanged check so the fence sees the change
        auth_db.upsert_auth(test_user, "new-fresh-token", "dhan", user_id="client-id")
        monkeypatch.setattr(
            auth_bp_module, "_stored_session_unchanged", _REAL_STORED_SESSION_UNCHANGED
        )

        captured_fence = []
        orig_upsert = auth_db.upsert_auth

        def _spy_upsert(name, token, broker, **kwargs):
            captured_fence.append(kwargs.get("fence"))
            return orig_upsert(name, token, broker, **kwargs)

        monkeypatch.setattr(auth_db, "upsert_auth", _spy_upsert)
        auth_bp_module._revoke_expired_broker_session(test_user, "dhan", "stale-expired-token")

        assert len(captured_fence) == 1
        assert callable(captured_fence[0])
        assert captured_fence[0]() is not None

        current = auth_db.get_auth_token_dbquery(test_user)
        assert current is not None
        assert current.is_revoked is False
        assert auth_db.decrypt_token(current.auth) == "new-fresh-token"
    finally:
        auth_db.Auth.query.filter_by(name=test_user).delete()
        auth_db.db_session.commit()
        auth_db.auth_cache.clear()
        auth_db.feed_token_cache.clear()
        auth_db.broker_cache.clear()


def test_is_confirmed_auth_error_rejects_bare_403_and_matches_token_and_shoonya_messages():
    """Classifier rejects bare 403 entitlement errors while catching 'has expired' and Shoonya texts."""
    assert auth_utils.is_confirmed_auth_error(None, status_code=403) is False
    assert auth_utils.is_confirmed_auth_error("Insufficient permissions", status_code=403) is False
    assert (
        auth_utils.is_confirmed_auth_error("<html>403 Forbidden</html>", status_code=403) is False
    )
    assert auth_utils.is_confirmed_auth_error(None, status_code=401) is True
    assert (
        auth_utils.is_confirmed_auth_error(
            "Insufficient permissions", status_code=403, error_type="TokenException"
        )
        is True
    )
    assert auth_utils.is_confirmed_auth_error("Your access token has expired") is True
    assert auth_utils.is_confirmed_auth_error("Invalid Session") is True
    assert auth_utils.is_confirmed_auth_error("Session Expired : Invalid Session Key") is True
    assert auth_utils.is_confirmed_auth_error("Not logged in") is True
    assert auth_utils.is_confirmed_auth_error("Invalid Input : UID") is True


def test_resume_revokes_when_adapter_marks_rejection_even_with_truthy_zero_dict(
    monkeypatch, app_context
):
    """Confirmed rejection must revoke and abort resume even when adapter returns a zero-filled dict."""
    session["user"] = "rajandran"
    revoked_calls = []

    def _get_margin(token):
        auth_utils.mark_broker_auth_rejected("Dhan invalid authentication")
        return {"availablecash": "0.00", "collateral": "0.00"}

    fake_funds = SimpleNamespace(get_margin_data=_get_margin)

    monkeypatch.setattr(auth_db, "get_auth_token_dbquery", lambda username: _auth_record("dhan"))
    monkeypatch.setattr(auth_db, "decrypt_token", lambda token: "expired-dhan-token")
    monkeypatch.setattr(importlib, "import_module", lambda module_path: fake_funds)
    monkeypatch.setattr(
        auth_db,
        "upsert_auth",
        lambda name, token, broker, **kwargs: revoked_calls.append((name, token, broker, kwargs)),
    )
    monkeypatch.setattr(
        auth_utils,
        "handle_auth_success",
        lambda **kwargs: pytest.fail("confirmed auth rejection must never resume"),
    )

    assert auth_bp_module._try_resume_broker_session("rajandran") is None
    assert len(revoked_calls) == 1
    assert revoked_calls[0][3]["revoke"] is True


@pytest.mark.parametrize("broker_name", ["dhan", "dhan_sandbox"])
def test_resume_dhan_adapters_handle_403_entitlement_and_non_dict_401_json(
    monkeypatch, app_context, broker_name
):
    """Dhan adapters preserve sessions on bare 403 entitlement errors and revoke on non-dict 401 JSON."""
    funds_mod = importlib.import_module(f"broker.{broker_name}.api.funds")

    session["user"] = "rajandran"
    monkeypatch.setenv("BROKER_API_KEY", "110011:::dhan-secret")
    monkeypatch.setattr(
        auth_db, "get_auth_token_dbquery", lambda username: _auth_record(broker_name)
    )
    monkeypatch.setattr(auth_db, "decrypt_token", lambda token: "dhan-token")

    revoked_calls = []
    monkeypatch.setattr(
        auth_db,
        "upsert_auth",
        lambda name, token, broker, **kwargs: revoked_calls.append((name, token, broker, kwargs)),
    )

    class _FakeHttpClient:
        def __init__(self, handler):
            self._handler = handler

        def get(self, url, headers=None, timeout=None):
            return self._handler(url)

    # 403 entitlement failure must NOT revoke
    monkeypatch.setattr(
        funds_mod,
        "get_httpx_client",
        lambda: _FakeHttpClient(
            lambda url: SimpleNamespace(
                status_code=403,
                text=json.dumps({"status": "error", "errors": "Segment access forbidden"}),
            )
        ),
    )
    assert auth_bp_module._try_resume_broker_session("rajandran") is None
    assert revoked_calls == []

    # 401 with JSON scalar/list must NOT raise AttributeError and MUST revoke
    for body in ("[]", '"unauthorized"'):
        revoked_calls.clear()
        monkeypatch.setattr(
            funds_mod,
            "get_httpx_client",
            lambda b=body: _FakeHttpClient(
                lambda url, txt=b: SimpleNamespace(status_code=401, text=txt)
            ),
        )
        assert auth_bp_module._try_resume_broker_session("rajandran") is None
        assert len(revoked_calls) == 1
        assert revoked_calls[0][3]["revoke"] is True


def test_resume_upstox_and_zerodha_do_not_revoke_on_bare_403(monkeypatch, app_context):
    """Upstox and Zerodha HTTP 403 permission errors do not revoke; TokenException 403 revokes."""
    import broker.upstox.api.funds as upstox_funds
    import broker.zerodha.api.funds as zerodha_funds

    session["user"] = "rajandran"
    monkeypatch.setenv("BROKER_API_KEY", "UPSTOX_KEY")
    monkeypatch.setattr(auth_db, "decrypt_token", lambda token: "token")

    revoked_calls = []
    monkeypatch.setattr(
        auth_db,
        "upsert_auth",
        lambda name, token, broker, **kwargs: revoked_calls.append((name, token, broker, kwargs)),
    )

    class _FakeHttpClient:
        def __init__(self, response):
            self._response = response

        def get(self, url, headers=None, timeout=None):
            return self._response

    # Upstox bare 403
    monkeypatch.setattr(auth_db, "get_auth_token_dbquery", lambda username: _auth_record("upstox"))
    monkeypatch.setattr(upstox_funds, "apply_rate_limit", lambda *a, **k: None)
    req = httpx.Request("GET", "https://api.upstox.com/v3/user/get-funds-and-margin")
    resp_403 = httpx.Response(403, text="<html>403 Forbidden</html>", request=req)
    monkeypatch.setattr(upstox_funds, "get_httpx_client", lambda: _FakeHttpClient(resp_403))
    assert auth_bp_module._try_resume_broker_session("rajandran") is None
    assert revoked_calls == []

    # Zerodha 403 permission error vs TokenException
    monkeypatch.setattr(auth_db, "get_auth_token_dbquery", lambda username: _auth_record("zerodha"))
    z_req = httpx.Request("GET", "https://api.kite.trade/user/margins")
    z_perm = httpx.Response(
        403,
        json={"status": "error", "error_type": "PermissionException", "message": "Forbidden"},
        request=z_req,
    )
    monkeypatch.setattr(zerodha_funds, "get_httpx_client", lambda: _FakeHttpClient(z_perm))
    assert auth_bp_module._try_resume_broker_session("rajandran") is None
    assert revoked_calls == []

    z_tok = httpx.Response(
        403,
        json={"status": "error", "error_type": "TokenException", "message": "Invalid token"},
        request=z_req,
    )
    monkeypatch.setattr(zerodha_funds, "get_httpx_client", lambda: _FakeHttpClient(z_tok))
    assert auth_bp_module._try_resume_broker_session("rajandran") is None
    assert len(revoked_calls) == 1


@pytest.mark.parametrize(
    "broker_name", ["hdfcsky", "hdfcsecurities", "motilal", "flattrade", "shoonya"]
)
def test_resume_non_json_401_revokes_across_adapters(monkeypatch, app_context, broker_name):
    """Non-JSON HTTP 401 responses mark auth rejection before JSON decode fails."""
    funds_mod = importlib.import_module(f"broker.{broker_name}.api.funds")

    session["user"] = "rajandran"
    monkeypatch.setenv("BROKER_API_KEY", "USER123:::APIKEY123")
    monkeypatch.setattr(
        auth_db, "get_auth_token_dbquery", lambda username: _auth_record(broker_name)
    )
    monkeypatch.setattr(auth_db, "decrypt_token", lambda token: "expired-token")

    revoked_calls = []
    monkeypatch.setattr(
        auth_db,
        "upsert_auth",
        lambda name, token, broker, **kwargs: revoked_calls.append((name, token, broker, kwargs)),
    )
    if broker_name == "flattrade":
        monkeypatch.setattr(funds_mod.DATA_LIMITER, "acquire", lambda: None)

    class _FakeHttpClient:
        def get(self, *args, **kwargs):
            return httpx.Response(401, text="<html>401 Unauthorized</html>")

        def post(self, *args, **kwargs):
            return httpx.Response(401, text="<html>401 Unauthorized</html>")

    monkeypatch.setattr(funds_mod, "get_httpx_client", lambda: _FakeHttpClient())
    assert auth_bp_module._try_resume_broker_session("rajandran") is None
    assert len(revoked_calls) == 1
    assert revoked_calls[0][3]["revoke"] is True


def test_resume_flattrade_non_json_positionbook_refuses_without_revoking(monkeypatch, app_context):
    """Non-JSON PositionBook failure must abort resume without revoking or resuming."""
    import broker.flattrade.api.funds as flattrade_funds

    session["user"] = "rajandran"
    monkeypatch.setenv("BROKER_API_KEY", "USER123:::APIKEY123")
    monkeypatch.setattr(
        auth_db, "get_auth_token_dbquery", lambda username: _auth_record("flattrade")
    )
    monkeypatch.setattr(auth_db, "decrypt_token", lambda token: "flattrade-token")
    monkeypatch.setattr(flattrade_funds.DATA_LIMITER, "acquire", lambda: None)

    revoked_calls = []
    monkeypatch.setattr(
        auth_db,
        "upsert_auth",
        lambda name, token, broker, **kwargs: revoked_calls.append((name, token, broker, kwargs)),
    )
    monkeypatch.setattr(
        auth_utils,
        "handle_auth_success",
        lambda **kwargs: pytest.fail("malformed PositionBook response must not resume session"),
    )

    class _FakeHttpClient:
        def post(self, url, *args, **kwargs):
            if "Limits" in url:
                return httpx.Response(200, json={"stat": "Ok", "cash": "100.00"})
            return httpx.Response(502, text="<html>502 Bad Gateway</html>")

    monkeypatch.setattr(flattrade_funds, "get_httpx_client", lambda: _FakeHttpClient())
    assert auth_bp_module._try_resume_broker_session("rajandran") is None
    assert revoked_calls == []


@pytest.mark.parametrize("broker_name", ["dhan", "dhan_sandbox"])
def test_resume_dhan_adapters_reject_non_dict_200_responses_without_revoking(
    monkeypatch, app_context, broker_name
):
    """Dhan adapters must treat non-dict 200 JSON payloads as inconclusive failures."""
    funds_mod = importlib.import_module(f"broker.{broker_name}.api.funds")

    session["user"] = "rajandran"
    monkeypatch.setenv("BROKER_API_KEY", "110011:::dhan-secret")
    monkeypatch.setattr(
        auth_db, "get_auth_token_dbquery", lambda username: _auth_record(broker_name)
    )
    monkeypatch.setattr(auth_db, "decrypt_token", lambda token: "dhan-token")

    revoked_calls = []
    monkeypatch.setattr(
        auth_db,
        "upsert_auth",
        lambda name, token, broker, **kwargs: revoked_calls.append((name, token, broker, kwargs)),
    )
    monkeypatch.setattr(
        auth_utils,
        "handle_auth_success",
        lambda **kwargs: pytest.fail("non-dict 200 response must not resume session"),
    )

    class _FakeHttpClient:
        def __init__(self, text):
            self._text = text

        def get(self, url, headers=None, timeout=None):
            return SimpleNamespace(status_code=200, text=self._text)

    for raw_body in ("[]", "true", '"ok"'):
        monkeypatch.setattr(funds_mod, "get_httpx_client", lambda b=raw_body: _FakeHttpClient(b))
        assert auth_bp_module._try_resume_broker_session("rajandran") is None
        assert revoked_calls == []


@pytest.mark.parametrize("broker_name", ["dhan", "dhan_sandbox"])
def test_dhan_adapters_get_margin_data_returns_empty_on_malformed_or_non_dict_payload(
    monkeypatch, broker_name
):
    """Dhan get_margin_data returns {} on parse/non-dict errors and marks only confirmed 401s."""
    funds_mod = importlib.import_module(f"broker.{broker_name}.api.funds")
    monkeypatch.setenv("BROKER_API_KEY", "110011:::dhan-secret")

    class _FakeHttpClient:
        def __init__(self, status_code, text):
            self._status_code = status_code
            self._text = text

        def get(self, url, headers=None, timeout=None):
            return SimpleNamespace(status_code=self._status_code, text=self._text)

    for status_code, raw_body, expect_rejected in (
        (200, "<html>unexpected</html>", False),
        (200, "[]", False),
        (401, "<html>401 Unauthorized</html>", True),
    ):
        auth_utils.begin_broker_auth_check()
        try:
            monkeypatch.setattr(
                funds_mod,
                "get_httpx_client",
                lambda sc=status_code, b=raw_body: _FakeHttpClient(sc, b),
            )
            assert funds_mod.get_margin_data("dhan-token") == {}
            reason = auth_utils.consume_broker_auth_rejection(end=True)
            assert bool(reason) is expect_rejected
        finally:
            auth_utils.consume_broker_auth_rejection(end=True)
