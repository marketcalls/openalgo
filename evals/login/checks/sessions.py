"""Browser sessions: the daily rollover, the device cap, logout, fixation and a password change."""

from __future__ import annotations

import os
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

import pytz

from evals.login.browser import Browser
from evals.login.checks import Seen, check
from evals.login.world import NEW_PASSWORD, OWNER, PASSWORD, LoginWorld

IST = pytz.timezone("Asia/Kolkata")
JSON = {"Accept": "application/json"}


def signed_in(browser: Browser) -> bool:
    """Whether a route behind the full session check still admits the browser."""
    return browser.get("/auth/active-sessions", headers=JSON).status_code == 200


def broker_token_revoked() -> bool:
    from database.auth_db import db_session, get_auth_token_dbquery

    db_session.remove()
    row = get_auth_token_dbquery(OWNER)
    return row is None or bool(row.is_revoked)


def age_cookie(browser: Browser, hours: float) -> None:
    """Move this browser's sign-in and broker login ``hours`` into the past."""
    cookie = browser.cookie()
    moved = {}
    for key in ("login_time", "auth_at"):
        if cookie.get(key):
            moved[key] = (datetime.fromisoformat(cookie[key]) - timedelta(hours=hours)).isoformat()
    browser.edit_cookie(**moved)


def age_session_row(browser: Browser, hours: float) -> None:
    """Move this browser's row in the active sessions table ``hours`` into the past."""
    from database.auth_db import ActiveSession, db_session

    session_id = browser.cookie().get("session_id")
    row = ActiveSession.query.filter_by(session_id=session_id).one()
    row.login_time = row.login_time - timedelta(hours=hours)
    row.last_seen = row.last_seen - timedelta(hours=hours)
    db_session.commit()
    db_session.remove()


def age_device(browser: Browser, hours: float) -> None:
    age_cookie(browser, hours)
    age_session_row(browser, hours)


def rollover_minutes_from_now(minutes: int) -> str | None:
    """A rollover time ``minutes`` from now, IST, that falls on today's date; None when it cannot."""
    now = datetime.now(IST)
    at = now + timedelta(minutes=minutes)
    if at.date() != now.date():
        return None
    return at.strftime("%H:%M")


@check("rollover-ends-a-browser-session")
def rollover_ends_session(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    browser = world.signed_in_device("198.51.100.50")
    seen.expect(signed_in(browser), "the new session was not admitted")
    age_device(browser, float(case["given"]["hours_since_login"]))
    seen.expect(not signed_in(browser), "a session from before the rollover was still admitted")
    seen.expect(broker_token_revoked(), "the broker token from before the rollover was not revoked")
    pre_broker = world.browser("198.51.100.51")
    world.sign_in(pre_broker)
    age_cookie(pre_broker, float(case["given"]["hours_since_login"]))
    status = pre_broker.get("/auth/session-status").get_json() or {}
    seen.expect(
        status.get("authenticated") is False,
        "a sign-in without a broker login from before the rollover still counts as signed in",
    )


@check("rollover-stale-cookie-spares-a-fresher-device")
def stale_cookie_spares_fresh_device(
    world: LoginWorld, case: Mapping[str, Any], seen: Seen
) -> None:
    variants = case["given"]["rollover_minutes_from_now"]
    for label, minutes in variants.items():
        world.fresh()
        at = rollover_minutes_from_now(int(minutes))
        if at is None:
            seen.note(
                f"{label}: no rollover {minutes} minutes away falls on today's date now; not run"
            )
            continue
        os.environ["SESSION_EXPIRY_TIME"] = at
        stale = world.signed_in_device("198.51.100.52")
        age_device(stale, float(case["given"]["hours_since_stale_login"]))
        fresh = world.signed_in_device("198.51.100.53")
        seen.expect(signed_in(fresh), f"{label}: the fresh device was not admitted")
        stale_admitted = signed_in(stale)
        seen.expect(not stale_admitted, f"{label}: the stale cookie was still admitted")
        revoked = broker_token_revoked()
        status = fresh.get("/auth/session-status").get_json() or {}
        seen.note(
            f"{label} (rollover {at} IST): broker token revoked {revoked}, fresh device {status.get('broker_session_expired', False) and 'told to reconnect' or 'unaffected'}"
        )
        seen.expect(
            not revoked and not status.get("broker_session_expired"),
            f"{label}: a cookie from before the rollover revoked the broker token a device signed "
            f"in after the rollover holds (rollover {at} IST, now {datetime.now(IST):%H:%M} IST)",
        )


@check("sessions-capped-at-five")
def sessions_capped(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    from database.auth_db import get_active_sessions

    devices = [
        world.signed_in_device(f"198.51.100.{60 + index}")
        for index in range(int(case["given"]["devices"]))
    ]
    listed = get_active_sessions(OWNER)
    cap = int(case["expect"]["max_listed"])
    seen.measure("listed_sessions", len(listed), "sessions")
    seen.expect(len(listed) <= cap, f"{len(listed)} sessions listed, over the cap of {cap}")
    listed_ids = {row["session_id"] for row in listed}
    unlisted = [
        index
        for index, device in enumerate(devices)
        if device.cookie().get("session_id") not in listed_ids
    ]
    still_in = [index for index in unlisted if signed_in(devices[index])]
    seen.note(f"devices dropped from the list: {unlisted}; of those still signed in: {still_in}")
    seen.expect(
        not still_in,
        f"device {still_in} was dropped from Active Sessions by the cap yet its cookie still "
        "works: a signed-in device the trader cannot see or sign out from that page",
    )


def _logout(browser: Browser, **headers: str) -> int:
    return browser.post_checked("/auth/logout", headers=headers).status_code


@check("logout-ends-every-device")
def logout_ends_every_device(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    first = world.signed_in_device("198.51.100.70")
    second = world.signed_in_device("198.51.100.71")
    copied = first.copy(address="198.51.100.72")
    seen.expect(_logout(first) == 200, "the logout was refused")
    for label, browser in (
        ("the browser that logged out", first),
        ("another device", second),
        ("a copy of the cookie", copied),
    ):
        seen.expect(not signed_in(browser), f"after a logout {label} was still admitted")
    seen.expect(broker_token_revoked(), "the logout left the broker token live")


@check("logout-refuses-another-site")
def logout_refuses_another_site(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    browser = world.signed_in_device("198.51.100.73")
    for site in case["given"]["foreign_sites"]:
        posted = _logout(browser, **{"Sec-Fetch-Site": site})
        followed = browser.get("/auth/logout", headers={"Sec-Fetch-Site": site}).status_code
        seen.expect(
            posted == 403 and followed == 403,
            f"a logout from a {site} page answered POST {posted}, GET {followed}",
        )
    unchecked = browser.post("/auth/logout")
    ended = (unchecked.get_json(silent=True) or {}).get("status") == "success"
    seen.note(f"a logout POST without the CSRF token: {unchecked.status_code}")
    seen.expect(
        not ended, f"a logout POST without the CSRF token succeeded ({unchecked.status_code})"
    )
    seen.expect(signed_in(browser), "a refused logout signed the browser out")
    seen.expect(not broker_token_revoked(), "a refused logout revoked the broker token")


@check("sign-in-starts-a-fresh-session")
def sign_in_fresh_session(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    planted = dict(case["given"]["planted"])
    browser = world.browser("198.51.100.74")
    browser.csrf()
    browser.edit_cookie(**planted)
    world.sign_in(browser)
    world.broker_login(browser)
    cookie = browser.cookie()
    kept = sorted(key for key, value in planted.items() if cookie.get(key) == value)
    seen.expect(not kept, f"values planted before the sign-in survived it: {kept}")
    seen.expect(bool(cookie.get("logged_in")), "the sign-in with a planted cookie did not complete")


@check("password-change-ends-every-session")
def password_change_ends_sessions(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    changer = world.signed_in_device("198.51.100.75")
    other = world.signed_in_device("198.51.100.76")
    copied = changer.copy(address="198.51.100.77")
    answer = changer.post_checked(
        "/auth/change-password",
        data={
            "old_password": PASSWORD,
            "new_password": NEW_PASSWORD,
            "confirm_password": NEW_PASSWORD,
        },
    )
    seen.expect(answer.status_code == 200, f"the password change answered {answer.status_code}")
    for label, browser in (
        ("the browser that changed it", changer),
        ("another device", other),
        ("a copy of the cookie", copied),
    ):
        seen.expect(not signed_in(browser), f"after a password change {label} was still admitted")


@check("old-password-refused-after-change")
def old_password_refused(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    changer = world.signed_in_device("198.51.100.78")
    answer = changer.post_checked(
        "/auth/change-password",
        data={
            "old_password": PASSWORD,
            "new_password": NEW_PASSWORD,
            "confirm_password": NEW_PASSWORD,
        },
    )
    seen.expect(answer.status_code == 200, f"the password change answered {answer.status_code}")
    old = world.sign_in(world.browser("198.51.100.79"), password=PASSWORD).status_code
    new = world.sign_in(world.browser("198.51.100.80"), password=NEW_PASSWORD).status_code
    seen.note(f"right after the change: old password {old}, new password {new}")
    seen.expect(old == 401, f"the old password signed in right after the change ({old})")
    seen.expect(new == 200, f"the new password was refused right after the change ({new})")


@check("logout-clears-a-partial-login")
def logout_clears_partial_login(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    browser = world.browser("198.51.100.81")
    world.sign_in(browser)
    world.start_broker_login(browser)
    copied = browser.copy(address="198.51.100.82")
    seen.expect(_logout(browser) == 200, "the logout from a partial login was refused")
    for label, each in (("the browser", browser), ("a copy of its cookie", copied)):
        status = each.get("/auth/session-status").get_json() or {}
        seen.expect(
            status.get("authenticated") is False,
            f"after the logout {label} still counts as signed in",
        )
    where = browser.get("/auth/login").headers.get("Location", "")
    seen.expect(
        where.endswith("/login"), f"after the logout the login page sent the browser to {where!r}"
    )
    again = world.sign_in(browser)
    seen.expect(
        (again.get_json() or {}).get("status") == "success",
        "signing in again after the logout failed",
    )
