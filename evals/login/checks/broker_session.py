"""The broker session after the daily rollover: API callers are told it expired, the trader can reconnect."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta
from typing import Any

from evals.login.browser import Browser
from evals.login.checks import Seen, check
from evals.login.checks.api_keys import ping
from evals.login.checks.sessions import age_device, signed_in
from evals.login.world import OWNER, LoginWorld


def age_broker_logins(hours: float) -> None:
    """Move the owner's recorded logins ``hours`` into the past: the broker issued the token then."""
    from database.auth_db import LoginAttempt, db_session

    for row in LoginAttempt.query.filter_by(username=OWNER).all():
        row.timestamp = row.timestamp - timedelta(hours=hours)
    db_session.commit()
    db_session.remove()


def _api_answer(browser: Browser, key: str) -> tuple[int, str, dict[str, Any]]:
    status, body = ping(browser, key)
    return status, str(body.get("message") or (body.get("data") or {}).get("message") or ""), body


@check("session-rollover")
def api_after_rollover(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    code = str(case["expect"]["code"])
    browser = world.signed_in_device("198.51.100.120")
    caller = world.browser("198.51.100.121")
    status, message, _ = _api_answer(caller, world.api_key)
    seen.expect(status == 200, f"the API key did not work before the rollover ({status} {message})")
    hours = float(case["given"]["hours_since_login"])
    age_device(browser, hours)
    age_broker_logins(hours)
    for moment in ("before any browser opens a page", "after a browser opened a page"):
        if moment.startswith("after"):
            signed_in(browser)
        status, message, body = _api_answer(caller, world.api_key)
        seen.note(f"{moment}: {status} {message!r}")
        seen.expect(status != 500, f"{moment}, an API call after the rollover answered 500")
        seen.expect(
            code in str(body),
            f"{moment}, an API call after the rollover answered {status} {message!r}, not {code}: "
            + (
                "the previous trading day's broker token is still used"
                if status == 200
                else "the caller is told the key is wrong"
            ),
        )


@check("rollover-offers-broker-relogin")
def rollover_offers_relogin(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    from database.auth_db import upsert_auth

    browser = world.signed_in_device("198.51.100.122")
    upsert_auth(OWNER, "", "zerodha", revoke=True)
    status = browser.get("/auth/session-status").get_json() or {}
    seen.expect(
        status.get("broker_session_expired") is True,
        f"after the broker token ended the session status was {status}",
    )
    seen.expect(
        status.get("authenticated") is True,
        "the trader was signed out of OpenAlgo when only the broker session ended",
    )
    for relogin in (False, True):
        answer = browser.post_checked(
            "/auth/broker/login", json={"broker": "zerodha", "relogin": relogin}
        )
        url = str((answer.get_json(silent=True) or {}).get("url", ""))
        seen.expect(
            url.startswith("https://kite.zerodha.com/"),
            f"Select Broker (relogin {relogin}) sent the trader to {url[:40]!r}, not the broker's login",
        )
    world.broker_login(browser)
    seen.expect(signed_in(browser), "the reconnect did not bring the trader back to the dashboard")
