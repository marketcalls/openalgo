"""Password sign-in: an unknown name costs what a known one does, hashes follow the parameters, resets are single use."""

from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any

from evals.login.checks import Seen, check
from evals.login.checks.totp import _clear_of_the_step_edge
from evals.login.clock import moved
from evals.login.measure import median_ratio
from evals.login.world import EMAIL, NEW_PASSWORD, OWNER, PASSWORD, LoginWorld


def _failed_login_ms(world: LoginWorld, username: str, address: str) -> tuple[float, int]:
    browser = world.browser(address)
    token = browser.csrf()
    started = time.perf_counter()
    answer = browser.post(
        "/auth/login",
        data={"username": username, "password": "Not-The-Pass-9!", "csrf_token": token},
    )
    return (time.perf_counter() - started) * 1000.0, answer.status_code


@check("unknown-user-costs-what-a-known-user-costs")
def unknown_user_costs_the_same(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    known: list[float] = []
    unknown: list[float] = []
    statuses: set[int] = set()
    for index in range(int(case["repeats"])):
        elapsed, status = _failed_login_ms(world, OWNER, f"198.51.100.{index + 1}")
        known.append(elapsed)
        statuses.add(status)
        elapsed, status = _failed_login_ms(
            world, f"no-such-trader-{index}", f"198.51.101.{index + 1}"
        )
        unknown.append(elapsed)
        statuses.add(status)
    ratio = median_ratio(unknown, known)
    seen.measure("known_user_wrong_password_ms", sorted(known)[len(known) // 2], "ms")
    seen.measure("unknown_user_ms", sorted(unknown)[len(unknown) // 2], "ms")
    seen.measure("unknown_over_known", ratio, "ratio")
    seen.expect(statuses == {401}, f"every attempt should answer 401, saw {sorted(statuses)}")
    floor = float(case["expect"]["min_ratio"])
    seen.expect(
        ratio >= floor,
        f"a sign-in for a name with no account takes {ratio:.2f} of the time a wrong password "
        f"for the owner takes (median of {len(known)}), under {floor}: the timing says which "
        "names exist",
    )


@check("password-rehashed-when-the-parameters-change")
def rehashed_on_parameter_change(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    from argon2 import PasswordHasher

    from database.user_db import PASSWORD_PEPPER, User, db_session

    weak = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1)
    user = User.query.filter_by(username=OWNER).one()
    user.password_hash = weak.hash(PASSWORD + PASSWORD_PEPPER)
    db_session.commit()
    db_session.remove()
    signed = world.sign_in(world.browser("192.0.2.10"))
    seen.expect(
        signed.status_code == 200, f"sign-in with the old hash answered {signed.status_code}"
    )
    stored = User.query.filter_by(username=OWNER).one().password_hash
    db_session.remove()
    wanted = str(case["expect"]["parameters"])
    seen.note(f"stored hash parameters: {stored.split('$')[3] if stored.count('$') >= 4 else '?'}")
    seen.expect(
        wanted in stored, f"after sign-in the hash still lacks {wanted}: it was not rehashed"
    )
    again = world.sign_in(world.browser("192.0.2.11"))
    seen.expect(
        again.status_code == 200,
        f"the password stopped working after the rehash ({again.status_code})",
    )


def _reset_steps(world: LoginWorld, browser: Any, *steps: Mapping[str, Any]) -> Any:
    answer = None
    for step in steps:
        answer = browser.post_checked("/auth/reset-password", json={"email": EMAIL, **step})
    return answer


def _totp_grant(world: LoginWorld, browser: Any) -> str:
    _reset_steps(world, browser, {"step": "email"}, {"step": "select_totp"})
    _clear_of_the_step_edge()
    answer = _reset_steps(world, browser, {"step": "totp", "totp_code": world.totp()})
    return str((answer.get_json() or {}).get("token", ""))


def _signs_in(world: LoginWorld, password: str, address: str) -> bool:
    return world.sign_in(world.browser(address), password=password).status_code == 200


@check("reset-grant-is-single-use")
def reset_grant_single_use(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    browser = world.browser("192.0.2.20")
    token = _totp_grant(world, browser)
    if not seen.expect(bool(token), "the authenticator step handed back no reset token"):
        return
    kept = browser.copy()
    used = _reset_steps(
        world, browser, {"step": "password", "token": token, "password": NEW_PASSWORD}
    )
    seen.expect(used.status_code == 200, f"the reset answered {used.status_code}")
    replay = _reset_steps(
        world, kept, {"step": "password", "token": token, "password": "Replayed-Pass-3#"}
    )
    seen.note(f"replay of the copied cookie and token: {replay.status_code}")
    seen.expect(
        replay.status_code == 400,
        f"a copy of the cookie set the password again ({replay.status_code})",
    )
    seen.expect(
        _signs_in(world, NEW_PASSWORD, "192.0.2.21"), "the password the reset set does not sign in"
    )
    seen.expect(
        not _signs_in(world, "Replayed-Pass-3#", "192.0.2.22"), "the replayed password signs in"
    )


@check("reset-grant-lapses")
def reset_grant_lapses(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    import database.user_db as user_db

    lapse = case["expect"]["lapses_after_minutes"]
    for method, minutes in lapse.items():
        if method != "totp":
            continue
        inside = world.browser("192.0.2.30")
        token = _totp_grant(world, inside)
        if not seen.expect(bool(token), "the authenticator step handed back no reset token"):
            return
        with moved(minutes - 1, user_db):
            answer = _reset_steps(
                world, inside, {"step": "password", "token": token, "password": NEW_PASSWORD}
            )
        seen.expect(
            answer.status_code == 200,
            f"a {method} reset {minutes - 1} minutes old was refused ({answer.status_code})",
        )
        outside = world.browser("192.0.2.31")
        token = _totp_grant(world, outside)
        if not seen.expect(bool(token), "the authenticator step handed back no reset token"):
            return
        with moved(minutes + 1, user_db):
            answer = _reset_steps(
                world, outside, {"step": "password", "token": token, "password": PASSWORD}
            )
        seen.expect(
            answer.status_code == 400,
            f"a {method} reset {minutes + 1} minutes old still set the password ({answer.status_code})",
        )
    _email_grant_lapses(world, int(lapse["email"]), seen)


def _email_link(world: LoginWorld, browser: Any) -> str:
    """The link the reset email would carry, for a reset asked for from ``browser``."""
    import blueprints.auth as auth
    from database.settings_db import set_smtp_settings

    set_smtp_settings(
        smtp_server="smtp.openalgo.test",
        smtp_port=587,
        smtp_username="evals",
        smtp_password="evals-smtp-pass",
        smtp_from_email=EMAIL,
    )
    sent: list[str] = []

    def capture(recipient_email: str, reset_link: str, user_name: str = "User") -> bool:
        sent.append(reset_link)
        return True

    original = auth.send_password_reset_email
    auth.send_password_reset_email = capture
    try:
        _reset_steps(world, browser, {"step": "email"}, {"step": "select_email"})
    finally:
        auth.send_password_reset_email = original
    return sent[0] if sent else ""


def _email_grant_lapses(world: LoginWorld, minutes: int, seen: Seen) -> None:
    import database.user_db as user_db

    for offset, opens in ((minutes - 1, True), (minutes + 1, False)):
        browser = world.browser(f"192.0.2.{40 + offset % 50}")
        link = _email_link(world, browser)
        if not seen.expect(bool(link), "no reset email was sent"):
            return
        path = link.split("://", 1)[1].split("/", 1)[1]
        with moved(offset, user_db):
            answer = browser.get(f"/{path}")
        where = answer.headers.get("Location", "")
        verdict = (
            "opened the form"
            if "verified=true" in where
            else "refused"
            if "expired_link" in where
            else "other"
        )
        seen.note(f"email link {offset} minutes old: {verdict}")
        if opens:
            seen.expect(
                "verified=true" in where,
                f"an email link {offset} minutes old did not open the reset form",
            )
        else:
            seen.expect(
                "expired_link" in where,
                f"an email link {offset} minutes old still opened the reset form",
            )


@check("reset-link-ignores-the-host-header")
def reset_link_host(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    from evals.login.world import HOST_SERVER

    forged = str(case["given"]["host"])
    for label, browser in (
        ("Host", world.browser("192.0.2.60", base_url=f"http://{forged}")),
        ("X-Forwarded-Host", world.browser("192.0.2.61", headers={"X-Forwarded-Host": forged})),
    ):
        link = _email_link(world, browser)
        seen.note(f"{label} {forged}: link starts {link[:30]!r}")
        seen.expect(
            link.startswith(f"{HOST_SERVER}/"),
            f"with {label}: {forged} the emailed link went to {link[:60]!r}, not {HOST_SERVER}",
        )
