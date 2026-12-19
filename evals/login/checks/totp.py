"""The second factor: a code works once, only near its time, the secret is sealed, and the step cannot be skipped."""

from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any

from evals.login.browser import Browser
from evals.login.checks import Seen, check
from evals.login.world import EMAIL, LoginWorld

STEP_S = 30


def _clear_of_the_step_edge(margin_s: int = 5) -> None:
    """Wait for the next 30-second step when this one has less than ``margin_s`` left."""
    left = STEP_S - int(time.time()) % STEP_S
    if left < margin_s:
        time.sleep(left + 0.2)


def _password_step(world: LoginWorld, browser: Browser) -> str:
    return str((world.sign_in(browser).get_json() or {}).get("status", ""))


def _code_step(browser: Browser, code: str) -> int:
    return browser.post_checked("/auth/login/totp", json={"totp_code": code}).status_code


@check("totp-code-works-once")
def code_works_once(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    world.require_totp_for_login()
    _clear_of_the_step_edge(margin_s=8)
    code = world.totp()
    first = world.browser("198.51.100.40")
    seen.expect(
        _password_step(world, first) == "totp_required",
        "the password step did not ask for the code",
    )
    seen.expect(_code_step(first, code) == 200, "the code was refused the first time")
    second = world.browser("198.51.100.41")
    _password_step(world, second)
    again = _code_step(second, code)
    seen.note(f"the same code at a second sign-in: {again}")
    seen.expect(
        again == 401,
        f"the code already used to sign in signed a second browser in ({again}): "
        "a code seen over a shoulder or in a log works until its 30 seconds end",
    )
    reset = world.browser("198.51.100.42")
    answer = reset.post_checked(
        "/auth/reset-password", json={"step": "totp", "email": EMAIL, "totp_code": code}
    )
    seen.note(f"the same code at a password reset: {answer.status_code}")
    seen.expect(
        answer.status_code == 400, f"the used code approved a password reset ({answer.status_code})"
    )


@check("totp-window-is-bounded")
def window_bounded(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    world.require_totp_for_login()
    _clear_of_the_step_edge()
    browser = world.browser("198.51.100.43")
    _password_step(world, browser)
    for offset in case["expect"]["refused_offsets_s"]:
        status = _code_step(browser, world.totp(int(offset)))
        seen.expect(status == 401, f"a code from {offset:+d} s was accepted ({status})")
    for offset in case["expect"]["accepted_offsets_s"]:
        status = _code_step(browser, world.totp(int(offset)))
        seen.expect(status == 200, f"the code for {offset:+d} s was refused ({status})")


@check("totp-secret-is-sealed-at-rest")
def secret_sealed(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    from sqlalchemy import text

    from database.auth_db import decrypt_token
    from database.user_db import engine

    with engine.connect() as connection:
        stored = str(connection.execute(text("SELECT totp_secret FROM users")).scalar_one())
    seen.expect(
        world.totp_secret not in stored, "the users table holds the TOTP secret in plain text"
    )
    seen.expect(
        decrypt_token(stored) == world.totp_secret,
        "the stored value does not open to the secret with the install's key",
    )
    seen.note(f"stored {len(stored)} characters for a {len(world.totp_secret)}-character secret")


@check("totp-step-cannot-be-skipped")
def step_not_skipped(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    world.require_totp_for_login()
    browser = world.browser("198.51.100.44")
    seen.expect(
        _password_step(world, browser) == "totp_required",
        "the password step did not ask for the code",
    )
    status = browser.get("/auth/session-status").get_json() or {}
    seen.expect(
        status.get("authenticated") is False, "the session counts as signed in before the code"
    )
    for method, path, body in case["given"]["refused_before_the_code"]:
        sent = {"json": body} if body is not None else {}
        answer = (
            browser.post_checked(path, **sent)
            if method == "POST"
            else browser.get(path, headers={"Accept": "application/json"})
        )
        reached = answer.status_code == 200 and "login" not in answer.headers.get("Location", "")
        seen.expect(not reached, f"{method} {path} answered {answer.status_code} before the code")
    again = _password_step(world, browser)
    seen.expect(
        again == "totp_required", f"signing in again with the password alone answered {again!r}"
    )
    browser.edit_cookie(pending_totp_started_at="2000-01-01T00:00:00")
    stale = _code_step(browser, world.totp())
    seen.expect(
        stale == 401, f"a code sent after the 5-minute password step lapsed was accepted ({stale})"
    )
    stranger = world.browser("198.51.100.45")
    seen.expect(_code_step(stranger, world.totp()) == 401, "a code with no password step signed in")
