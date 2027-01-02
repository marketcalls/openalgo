"""Guesses at the account are counted over all visitors, and never keep the trader out.

Every sign-in limit counts each visitor on their own (GHSA-c33p-3pm9-m7pm), so
the guesses at a password or a 6-digit code would grow with the addresses a
stranger has. The failed ones also count for the account as a whole. A
browser that signed in before has a count of its own, and an address that
signed in lately has none: a stranger who uses the limit up must not lock the
trader out.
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
import database.user_db as user_db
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


def _post(app, headers, path, pending=None, browser=None, method="POST", **sent) -> int:
    client = browser or app.test_client()
    if pending:
        with client.session_transaction() as cookie:
            cookie["pending_totp_user"] = pending
            cookie["pending_totp_started_at"] = auth_module._utcnow_iso()
    return client.open(
        path, method=method, headers=headers, environ_overrides={"REMOTE_ADDR": ""}, **sent
    ).status_code


def _reset_code(app, headers, code="wrong", step="totp", **how) -> int:
    return _post(
        app,
        headers,
        "/auth/reset-password",
        json={"step": step, "email": EMAIL, "totp_code": code},
        **how,
    )


def _sign_in_code(app, headers, code="wrong", **how) -> int:
    return _post(
        app, headers, "/auth/login/totp", pending="trader", json={"totp_code": code}, **how
    )


def _password(app, headers, password="wrong", **how) -> int:
    return _post(
        app, headers, "/auth/login", data={"username": "trader", "password": password}, **how
    )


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


@pytest.fixture
def known_browser(sign_ins):
    """The trader's browser, signed in once at home and signed out since."""
    browser = sign_ins.test_client()
    assert _password(sign_ins, through_nginx(HOME), "right", browser=browser) == 200
    auth_db.clear_login_attempts()
    assert auth_db.get_login_attempts() == []
    browser.delete_cookie("session")
    limiter.reset()
    return browser


@pytest.mark.parametrize(("attempt", "most", "wrong"), ATTEMPTS)
def test_strangers_cannot_keep_a_known_browser_out(sign_ins, known_browser, attempt, most, wrong):
    """On a new address, and with the login history cleared."""
    for address in STRANGERS[: most + 1]:
        attempt(sign_ins, through_nginx(address))
    away = through_nginx("192.0.2.77")

    assert attempt(sign_ins, away, _right(attempt)) == 429
    assert attempt(sign_ins, away, _right(attempt), browser=known_browser) == 200


@pytest.mark.parametrize(("attempt", "most", "wrong"), ATTEMPTS)
def test_a_copied_mark_gives_one_more_count_at_most(sign_ins, known_browser, attempt, most, wrong):
    guesses = [
        attempt(sign_ins, through_nginx(a), browser=known_browser) for a in STRANGERS[: most + 5]
    ]

    assert guesses == [wrong] * most + [429] * 5


@pytest.mark.parametrize("change", ["a new password", "2FA for sign-in"])
def test_the_marks_end_with_what_they_were_given_for(sign_ins, users, known_browser, change):  # noqa: F811
    """Someone who knew the old password may have collected several."""
    account = user_db.User.query.one()
    if change == "a new password":
        account.set_password("Another-Passw0rd!z")
    else:
        account.totp_enabled = account.totp_required_for_login = True
    users.session.commit()
    for address in STRANGERS[: RESET_CODES + 1]:
        _reset_code(sign_ins, through_nginx(address))

    assert _reset_code(sign_ins, through_nginx(STRANGERS[-1]), browser=known_browser) == 429


def test_a_made_up_mark_is_no_known_browser(sign_ins):
    for address in STRANGERS[: RESET_CODES + 1]:
        _reset_code(sign_ins, through_nginx(address))
    browser = sign_ins.test_client()
    browser.set_cookie("session_known", "ImFiY2QxMjM0Ig.aTdGZw.made-up")

    assert _reset_code(sign_ins, through_nginx(STRANGERS[-1]), browser=browser) == 429


def test_the_mark_signs_nobody_in(sign_ins, known_browser):
    assert known_browser.get_cookie("session_known").http_only
    status = known_browser.get("/auth/session-status").get_json()

    assert status["authenticated"] is False


@pytest.mark.parametrize("method", ["GET", "HEAD"])
def test_a_reset_code_is_checked_by_post_only(sign_ins, method):
    """Flask sends HEAD to every route that takes GET, and the limit counts POST."""
    headers = through_nginx(HOME)

    assert _reset_code(sign_ins, headers, "wrong", method=method) == 302
    assert _reset_code(sign_ins, headers, _right(_reset_code), method=method) == 302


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
