"""Device sign-in: a password check within 10 minutes before an approval.

Design: docs/prd/device-auth.md, "Without an authenticator code, what protects
the approval" rule 1, and "Further rules" (five wrong confirmations in 15
minutes lock approvals for 15 minutes for the account). The login form stamps
the session, and so does the approval page's own confirmation; neither ever
touches ``totp_verified_at``, which Remote MCP's freshness rule reads.
"""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from flask import Flask, session

import blueprints.auth as auth_bp_module
import database.auth_db as auth_db
from services import device_auth_service as svc
from test.test_device_auth_db import bind_device_db
from utils import jsonl_audit
from utils.device_auth import audit, client_ip, freshness


class Clock:
    def __init__(self):
        self.now = datetime(2026, 11, 28, 10, 0, 0, tzinfo=UTC)

    def __call__(self):
        return self.now

    def advance(self, **kw):
        self.now += timedelta(**kw)


class Warnings:
    """Stands in for the audit module's logger, keeping each WARNING line."""

    def __init__(self):
        self.lines = []

    def warning(self, message, *args, **kwargs):
        self.lines.append(message)

    def exception(self, message, *args, **kwargs):
        raise AssertionError(message)


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr(freshness, "_now", c)
    return c


@pytest.fixture
def audit_path(monkeypatch, tmp_path):
    path = tmp_path / "device_auth.jsonl"
    monkeypatch.setattr(audit, "_log", jsonl_audit.BoundedJsonlLog(path))
    return path


@pytest.fixture
def warnings(monkeypatch):
    w = Warnings()
    monkeypatch.setattr(audit, "logger", w)
    return w


@pytest.fixture(autouse=True)
def env(monkeypatch, clock, audit_path, warnings):
    freshness._reset_for_tests()
    monkeypatch.setattr(auth_db, "get_sessions_revoked_at", lambda username: None)
    monkeypatch.setattr(auth_db, "get_pre_broker_revoked_at", lambda username: None)
    monkeypatch.setattr(auth_db, "log_login_attempt", lambda *a, **k: None)
    yield
    freshness._reset_for_tests()


@pytest.fixture
def request_context():
    app = Flask(__name__)
    app.secret_key = "test-secret"
    with app.test_request_context("/devices/api/confirm-password", method="POST"):
        yield


PASSWORDS = {"trader": "correct-horse", "other": "battery-staple"}


@pytest.fixture
def passwords(monkeypatch):
    checked = []

    def authenticate(username, password):
        checked.append(username)
        return PASSWORDS.get(username) == password

    monkeypatch.setattr(freshness, "_authenticate", authenticate)
    return checked


def _user(name="trader", *, totp_for=(), code="123456"):
    return SimpleNamespace(
        username=name,
        is_totp_required_for=lambda purpose: purpose in totp_for,
        verify_totp=lambda token: token == code,
    )


def _events(path, name=None):
    if not path.exists():
        return []
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    return [r for r in rows if name is None or r["event"] == name]


# --- the login form stamps the session -----------------------------------------------


def _login_deps(monkeypatch, *, totp_required=False):
    monkeypatch.setattr(auth_bp_module, "find_user_by_username", lambda *a, **k: object())
    monkeypatch.setattr(auth_bp_module, "authenticate_user", lambda u, p: True)
    monkeypatch.setattr(
        auth_bp_module,
        "find_user_by_exact_username",
        lambda u: SimpleNamespace(
            is_totp_required_for=lambda purpose: totp_required and purpose == "login",
            verify_totp=lambda token: token == "123456",
        ),
    )
    monkeypatch.setattr(auth_bp_module, "_try_resume_broker_session", lambda u: None)
    monkeypatch.setattr(auth_bp_module, "get_real_ip", lambda: "127.0.0.1")


def test_a_password_login_stamps_the_session(monkeypatch):
    _login_deps(monkeypatch)
    app = Flask(__name__)
    app.secret_key = "test-secret"
    with app.test_request_context(
        "/auth/login", method="POST", data={"username": "trader", "password": "x"}
    ):
        auth_bp_module.login()
        assert session["user"] == "trader"
        assert (
            session["password_verified_at"]
            == datetime(2026, 11, 28, 10, 0, 0, tzinfo=UTC).isoformat()
        )
        assert freshness.password_is_fresh()


def test_the_password_step_of_a_two_factor_login_does_not_stamp(monkeypatch):
    _login_deps(monkeypatch, totp_required=True)
    app = Flask(__name__)
    app.secret_key = "test-secret"
    with app.test_request_context(
        "/auth/login", method="POST", data={"username": "trader", "password": "x"}
    ):
        auth_bp_module.login()
        assert "user" not in session
        assert "password_verified_at" not in session
        assert not freshness.password_is_fresh()


def test_a_login_completed_with_the_authenticator_stamps_the_session(monkeypatch, clock):
    _login_deps(monkeypatch, totp_required=True)
    app = Flask(__name__)
    app.secret_key = "test-secret"
    with app.test_request_context("/auth/login/totp", method="POST", json={"totp_code": "123456"}):
        session["pending_totp_user"] = "trader"
        session["pending_totp_started_at"] = datetime.utcnow().isoformat()
        clock.advance(minutes=2)
        response = auth_bp_module.login_totp()
        assert response[1] == 200
        assert session["user"] == "trader"
        assert session["password_verified_at"] == clock.now.isoformat()
        assert freshness.password_is_fresh()


def test_a_wrong_authenticator_code_at_login_does_not_stamp(monkeypatch):
    _login_deps(monkeypatch, totp_required=True)
    app = Flask(__name__)
    app.secret_key = "test-secret"
    with app.test_request_context("/auth/login/totp", method="POST", json={"totp_code": "000000"}):
        session["pending_totp_user"] = "trader"
        session["pending_totp_started_at"] = datetime.utcnow().isoformat()
        auth_bp_module.login_totp()
        assert "password_verified_at" not in session


# --- freshness ---------------------------------------------------------------------------


def test_a_stamp_is_fresh_for_ten_minutes(request_context, clock):
    freshness.stamp_password_verified()
    assert freshness.password_is_fresh()
    clock.advance(seconds=freshness.FRESH_SECONDS)
    assert freshness.password_is_fresh()
    clock.advance(seconds=1)
    assert not freshness.password_is_fresh()


def test_a_session_from_before_the_upgrade_is_not_fresh(request_context):
    assert "password_verified_at" not in session
    assert not freshness.password_is_fresh()


@pytest.mark.parametrize("raw", ["", "yesterday", "2026-13-40T00:00:00", 12, None])
def test_an_unreadable_stamp_is_not_fresh(request_context, raw):
    session["password_verified_at"] = raw
    assert not freshness.password_is_fresh()


def test_a_stamp_from_the_future_is_not_fresh(request_context, clock):
    session["password_verified_at"] = (clock.now + timedelta(hours=1)).isoformat()
    assert not freshness.password_is_fresh()


# --- the page's own confirmation -----------------------------------------------------------


def test_the_right_password_stamps_the_session(request_context, passwords, audit_path):
    assert freshness.confirm_password(_user(), "correct-horse", None) == (True, None)
    assert freshness.password_is_fresh()
    ok = _events(audit_path, "reauth.ok")
    assert len(ok) == 1
    assert ok[0]["user"] == "trader"
    assert "password" not in json.dumps(ok[0])


def test_the_authenticator_code_is_asked_only_when_two_factor_is_on_for_login(
    request_context, passwords
):
    # On for Remote MCP only: the login form asks no code, so neither does this.
    assert freshness.confirm_password(_user(totp_for=("mcp",)), "correct-horse", None) == (
        True,
        None,
    )
    session.clear()

    user = _user(totp_for=("login",))
    assert freshness.confirm_password(user, "correct-horse", None) == (False, "totp_required")
    assert not freshness.password_is_fresh()
    # Asking for the code is not a wrong guess, and the password was not even checked.
    assert passwords == ["trader"]
    assert not freshness.approvals_locked("trader")

    assert freshness.confirm_password(user, "correct-horse", "123456") == (True, None)
    assert freshness.password_is_fresh()


def test_a_wrong_authenticator_code_is_a_failure(request_context, passwords, audit_path):
    user = _user(totp_for=("login",))
    assert freshness.confirm_password(user, "correct-horse", "000000") == (False, "wrong")
    assert not freshness.password_is_fresh()
    failed = _events(audit_path, "reauth.failed")
    assert [e["failures_in_window"] for e in failed] == [1]


def test_a_wrong_password_is_a_failure(request_context, passwords, audit_path, warnings):
    assert freshness.confirm_password(_user(), "nope", None) == (False, "wrong")
    assert not freshness.password_is_fresh()
    failed = _events(audit_path, "reauth.failed")
    assert len(failed) == 1
    assert failed[0]["user"] == "trader"
    assert failed[0]["failures_in_window"] == 1
    assert "nope" not in json.dumps(failed)
    assert any("reauth.failed" in line for line in warnings.lines)


@pytest.mark.parametrize("password", ["", None, 12, ["correct-horse"]])
def test_a_missing_or_malformed_password_is_a_failure(request_context, passwords, password):
    assert freshness.confirm_password(_user(), password, None) == (False, "wrong")
    assert not freshness.password_is_fresh()


def test_the_fifth_failure_locks_approvals_for_fifteen_minutes(
    request_context, passwords, clock, audit_path, warnings
):
    for _ in range(4):
        assert freshness.confirm_password(_user(), "nope", None) == (False, "wrong")
        clock.advance(minutes=1)
    assert not freshness.approvals_locked("trader")

    assert freshness.confirm_password(_user(), "nope", None) == (False, "locked")
    assert freshness.approvals_locked("trader")
    failed = _events(audit_path, "reauth.failed")
    assert [e["failures_in_window"] for e in failed] == [1, 2, 3, 4, 5]
    assert failed[-1]["locked"] is True
    assert any(
        "reauth.failed" in line and "failures_in_window=5" in line for line in warnings.lines
    )

    # Locked even with the right password, and nothing is stamped.
    clock.advance(minutes=14, seconds=59)
    assert freshness.confirm_password(_user(), "correct-horse", None) == (False, "locked")
    assert not freshness.password_is_fresh()
    assert freshness.approvals_locked("trader")

    clock.advance(seconds=1)
    assert not freshness.approvals_locked("trader")
    assert freshness.confirm_password(_user(), "correct-horse", None) == (True, None)
    assert freshness.password_is_fresh()


def test_failures_older_than_fifteen_minutes_do_not_count(request_context, passwords, clock):
    for _ in range(4):
        freshness.confirm_password(_user(), "nope", None)
    clock.advance(minutes=15, seconds=1)
    assert freshness.confirm_password(_user(), "nope", None) == (False, "wrong")
    assert not freshness.approvals_locked("trader")


def test_a_success_starts_the_count_again(request_context, passwords):
    for _ in range(4):
        freshness.confirm_password(_user(), "nope", None)
    assert freshness.confirm_password(_user(), "correct-horse", None) == (True, None)
    assert freshness.confirm_password(_user(), "nope", None) == (False, "wrong")
    assert not freshness.approvals_locked("trader")


def test_the_lock_is_per_account(request_context, passwords):
    for _ in range(5):
        freshness.confirm_password(_user(), "nope", None)
    assert freshness.approvals_locked("trader")
    assert not freshness.approvals_locked("other")
    assert freshness.confirm_password(_user("other"), "battery-staple", None) == (True, None)


def test_new_device_requests_do_not_reset_the_lock(
    request_context, passwords, monkeypatch, tmp_path
):
    for key in ("DEVICE_AUTH_ENABLED", "DEVICE_AUTH_WRITE_ENABLED", "DEVICE_AUTH_TRUSTED_PROXIES"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(client_ip, "_docker_gateway", lambda: None)
    engine, db_session = bind_device_db(monkeypatch, tmp_path)
    try:
        for _ in range(5):
            freshness.confirm_password(_user(), "nope", None)
        assert freshness.approvals_locked("trader")
        for n in range(3):
            svc.start_authorization(
                client_id="openalgo-mobile",
                scope=None,
                device_name=f"Pixel {n}",
                ip="192.168.1.23",
                host="192.168.1.20:5000",
                user_agent="test",
            )
        assert freshness.approvals_locked("trader")
        assert freshness.confirm_password(_user(), "correct-horse", None) == (False, "locked")
    finally:
        db_session.remove()
        engine.dispose()


def test_nothing_here_changes_totp_verified_at(request_context, passwords):
    session["totp_verified_at"] = "2026-11-28T09:00:00"
    freshness.stamp_password_verified()
    freshness.confirm_password(_user(), "correct-horse", None)
    freshness.confirm_password(_user(totp_for=("login",)), "correct-horse", "123456")
    freshness.confirm_password(_user(totp_for=("login",)), "nope", "000000")
    assert session["totp_verified_at"] == "2026-11-28T09:00:00"


def test_the_budget_is_bounded_and_built_on_the_locked_cache():
    from utils.thread_safe_cache import LockedTTLCache

    assert isinstance(freshness._budget, LockedTTLCache)
    assert freshness._budget.maxsize <= 1024
    assert freshness._budget.ttl >= freshness.LOCK_SECONDS + freshness.FAILURE_WINDOW_SECONDS
