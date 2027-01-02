"""Guesses at the account are counted over all visitors, and never keep the trader out.

Every sign-in limit counts each visitor on their own (GHSA-c33p-3pm9-m7pm), so
the guesses at a password or a 6-digit code would grow with the addresses a
stranger has. The failed ones also count for the account as a whole, except
from where the trader signed in lately: a stranger who uses that limit up must
not lock the trader out.
"""

from __future__ import annotations

from datetime import timedelta

import pyotp
import pytest
from limits import parse
from test_broker_keys import _swap_store
from test_client_address_headers import CLOUDFLARE, through_cloudflare, through_nginx
from test_password_reset_grants import EMAIL, TOTP_SECRET, site, users  # noqa: F401

import blueprints.auth as auth_module
import database.auth_db as auth_db
from database.engine_factory import create_db_engine
from limiter import limiter

HOME = "198.51.100.7"
STRANGERS = [f"203.0.113.{n}" for n in range(1, 60)]
RESET_CODES = parse(auth_module.RESET_RATE_LIMIT).amount
SIGN_IN_CODES = parse(auth_module.LOGIN_RATE_LIMIT_HOUR).amount
PASSWORDS = 25


@pytest.fixture
def sign_ins(site, tmp_path, monkeypatch):  # noqa: F811
    """The sign-in and reset routes behind our nginx, with their limits."""
    monkeypatch.setenv("TRUST_PROXY_HEADERS", "TRUE")
    engine = create_db_engine(f"sqlite:///{(tmp_path / 'sign-ins.db').as_posix()}")
    session, previous = _swap_store(monkeypatch, auth_db, engine)
    monkeypatch.setattr(auth_module, "authenticate_user", lambda name, given: given == "right")
    monkeypatch.setattr(auth_module, "_try_resume_broker_session", lambda username: None)
    limiter.init_app(site.app)
    limiter.reset()
    try:
        yield site.app
    finally:
        limiter.reset()
        auth_db.Base.query = previous
        session.remove()
        engine.dispose()


def _post(app, headers, path, pending=None, **sent) -> int:
    client = app.test_client()
    if pending:
        with client.session_transaction() as cookie:
            cookie["pending_totp_user"] = pending
            cookie["pending_totp_started_at"] = auth_module._utcnow_iso()
    return client.post(
        path, headers=headers, environ_overrides={"REMOTE_ADDR": ""}, **sent
    ).status_code


def _reset_code(app, headers, code="wrong", step="totp") -> int:
    return _post(
        app,
        headers,
        "/auth/reset-password",
        json={"step": step, "email": EMAIL, "totp_code": code},
    )


def _sign_in_code(app, headers, code="wrong") -> int:
    return _post(app, headers, "/auth/login/totp", pending="trader", json={"totp_code": code})


def _password(app, headers, password="wrong") -> int:
    return _post(app, headers, "/auth/login", data={"username": "trader", "password": password})


def _right(attempt) -> str:
    return "right" if attempt is _password else pyotp.TOTP(TOTP_SECRET).now()


ATTEMPTS = [
    pytest.param(_reset_code, RESET_CODES, 400, id="code for a password reset"),
    pytest.param(_sign_in_code, SIGN_IN_CODES, 401, id="code for a sign-in"),
    pytest.param(_password, PASSWORDS, 401, id="password"),
]


@pytest.mark.parametrize(("attempt", "most", "wrong"), ATTEMPTS)
def test_guesses_from_many_addresses_count_together(sign_ins, attempt, most, wrong):
    guesses = [attempt(sign_ins, through_nginx(a)) for a in STRANGERS[: most + 5]]

    assert guesses == [wrong] * most + [429] * 5


@pytest.mark.parametrize(("attempt", "most", "wrong"), ATTEMPTS)
def test_one_sender_inside_cloudflare_gets_no_more(sign_ins, attempt, most, wrong):
    """From there a sender can name a new visitor with each request."""
    guesses = [
        attempt(sign_ins, through_nginx(CLOUDFLARE, **through_cloudflare(a)))
        for a in STRANGERS[: most + 5]
    ]

    assert guesses == [wrong] * most + [429] * 5


@pytest.mark.parametrize(("attempt", "most", "wrong"), ATTEMPTS)
def test_strangers_cannot_keep_the_trader_out(sign_ins, attempt, most, wrong):
    auth_db.log_login_attempt("trader", HOME, status="success")
    for address in STRANGERS[: most + 1]:
        attempt(sign_ins, through_nginx(address))

    assert attempt(sign_ins, through_nginx(STRANGERS[-1]), _right(attempt)) == 429
    assert attempt(sign_ins, through_nginx(HOME), _right(attempt)) == 200


@pytest.mark.parametrize(("attempt", "most", "wrong"), ATTEMPTS)
def test_only_failed_attempts_count(sign_ins, attempt, most, wrong):
    right = [attempt(sign_ins, through_nginx(a), _right(attempt)) for a in STRANGERS[: most + 5]]

    assert right == [200] * (most + 5)
    assert attempt(sign_ins, through_nginx(STRANGERS[-1])) == wrong


def test_the_other_reset_steps_go_on_when_the_codes_are_used_up(sign_ins):
    for address in STRANGERS[: RESET_CODES + 1]:
        _reset_code(sign_ins, through_nginx(address))

    assert _reset_code(sign_ins, through_nginx(STRANGERS[-1])) == 429
    assert _reset_code(sign_ins, through_nginx(STRANGERS[-1]), step="email") == 200


def test_a_known_address_still_has_its_own_limit(sign_ins):
    auth_db.log_login_attempt("trader", HOME, status="success")

    guesses = [_reset_code(sign_ins, through_nginx(HOME)) for _ in range(RESET_CODES + 1)]

    assert guesses == [400] * RESET_CODES + [429]


@pytest.mark.parametrize(
    ("signed_in_at", "now_at", "status", "days_ago", "known"),
    [
        (HOME, HOME, "success", 29, True),
        (HOME, HOME, "success", 31, False),
        (HOME, HOME, "failed", 0, False),
        (HOME, "198.51.100.8", "success", 0, False),
        ("2001:db8:1:2::10", "2001:db8:1:2::20", "success", 0, True),
        ("2001:db8:1:2::10", "2001:db8:1:3::10", "success", 0, False),
    ],
)
def test_who_counts_as_known(sign_ins, monkeypatch, signed_in_at, now_at, status, days_ago, known):
    now = auth_db._now_ist()
    with monkeypatch.context() as then:
        then.setattr(auth_db, "_now_ist", lambda: now - timedelta(days=days_ago))
        auth_db.log_login_attempt("trader", signed_in_at, status=status)

    with sign_ins.test_request_context("/", headers=through_nginx(now_at)):
        assert auth_module._visitor_is_known() is known
