"""Broker login: a state is used once and lapses, pending logins are capped, a logout voids one,
and a login for another account is refused."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from evals.login.browser import Browser
from evals.login.checks import Seen, check
from evals.login.clock import moved
from evals.login.world import LoginWorld


def _password_only(world: LoginWorld, address: str) -> Browser:
    browser = world.browser(address)
    world.sign_in(browser)
    return browser


def refused_as(answer: Any, code: str) -> bool:
    """A broker login refused with ``code``: JSON to OpenAlgo's own form, the login page's error otherwise."""
    body = answer.get_json(silent=True) or {}
    return body.get("code") == code or f"error={code}" in answer.headers.get("Location", "")


def _stored_token() -> bool:
    from database.auth_db import db_session, get_auth_token_dbquery
    from evals.login.world import OWNER

    db_session.remove()
    row = get_auth_token_dbquery(OWNER)
    return bool(row and not row.is_revoked and row.auth)


def _pending_rows() -> int:
    from database.broker_keys_db import BrokerLoginState, db_session

    db_session.remove()
    count = BrokerLoginState.query.count()
    db_session.remove()
    return int(count)


@check("broker-state-is-single-use")
def state_single_use(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    browser = _password_only(world, "198.51.100.100")
    _, state = world.start_broker_login(browser)
    kept = browser.copy(address="198.51.100.101")
    world.broker_return(browser, state)
    seen.expect(
        bool(browser.cookie().get("logged_in")), "the first answer did not complete the login"
    )
    world.broker_return(kept, state, code="evals-code-replayed")
    seen.expect(
        not kept.cookie().get("logged_in"),
        "a copy of the cookie completed the login again with the used state",
    )
    exchanged = [entry for entry in world.fakes.exchanged if entry.startswith("zerodha:")]
    seen.expect(exchanged == ["zerodha:evals-code"], f"codes sent to the broker: {exchanged}")


@check("broker-state-lapses-after-ten-minutes")
def state_lapses(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    import database.broker_keys_db as broker_keys_db

    minutes = int(case["expect"]["lapses_after_minutes"])
    late = _password_only(world, "198.51.100.102")
    _, state = world.start_broker_login(late)
    with moved(minutes + 1, broker_keys_db):
        world.broker_return(late, state)
    seen.expect(
        not late.cookie().get("logged_in"),
        f"a broker answer {minutes + 1} minutes after the start completed the login",
    )
    in_time = _password_only(world, "198.51.100.103")
    _, state = world.start_broker_login(in_time)
    with moved(minutes - 1, broker_keys_db):
        world.broker_return(in_time, state)
    seen.expect(
        bool(in_time.cookie().get("logged_in")),
        f"a broker answer {minutes - 1} minutes after the start was refused",
    )


@check("pending-broker-logins-are-capped")
def pending_capped(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    cap = int(case["expect"]["max_pending"])
    browser = _password_only(world, "198.51.100.104")
    states = []
    for index in range(cap + 1):
        _, state = world.start_broker_login(browser.copy(address=f"198.51.101.{index + 1}"))
        states.append(state)
    pending = _pending_rows()
    seen.measure("pending_logins", pending, "logins")
    seen.expect(
        pending <= cap, f"{pending} broker logins pending after {cap + 1} starts, over {cap}"
    )
    oldest = browser.copy(address="198.51.102.1")
    world.broker_return(oldest, states[0])
    seen.expect(
        not oldest.cookie().get("logged_in"), "the oldest login, past the cap, still completed"
    )
    newest = browser.copy(address="198.51.102.2")
    world.broker_return(newest, states[-1])
    seen.expect(bool(newest.cookie().get("logged_in")), "the newest login was refused")


@check("logout-voids-a-started-broker-login")
def logout_voids_login(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    browser = _password_only(world, "198.51.100.105")
    _, state = world.start_broker_login(browser)
    seen.expect(browser.post_checked("/auth/logout").status_code == 200, "the logout was refused")
    world.sign_in(browser)
    world.broker_return(browser, state)
    seen.expect(
        not browser.cookie().get("logged_in"),
        "a broker login started before a logout completed after it",
    )
    seen.expect(not _stored_token(), "a broker login started before a logout stored a token")


def _dhan_token_login(world: LoginWorld, browser: Browser) -> Any:
    started, _ = world.start_broker_login(browser, "dhan")
    seen_url = (started.get_json(silent=True) or {}).get("url")
    answer = browser.post_checked(
        "/dhan/callback", data={"access_token": "evals-dhan-access-token"}
    )
    return seen_url, answer


@check("dhan-login-for-another-account-refused")
def dhan_other_account(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    browser = _password_only(world, "198.51.100.106")
    world.fakes.dhan_account = str(case["given"]["reported_client_id"])
    _, answer = _dhan_token_login(world, browser)
    seen.note(
        f"another account: {answer.status_code} {(answer.get_json(silent=True) or {}).get('code')}"
    )
    seen.expect(
        refused_as(answer, "account_mismatch"),
        f"a Dhan token for another account answered {answer.status_code}",
    )
    seen.expect(not _stored_token(), "a Dhan token for another account was stored")
    world.fakes.reset()
    _, answer = _dhan_token_login(world, browser)
    seen.expect(
        _stored_token(),
        f"a Dhan token for the configured account was not stored ({answer.status_code})",
    )


def _xts_post(world: LoginWorld, state: str | None, address: str) -> tuple[Browser, Any]:
    """CompositEdge's site posting the session back: no cookie, the state on the return address."""
    poster = world.browser(address)
    session = json.dumps({"accessToken": "evals-xts-access-token"})
    path = "/compositedge/callback" + (f"?state={state}" if state else "")
    answer = poster.post(
        path, data=f"session={session}", content_type="application/x-www-form-urlencoded"
    )
    return poster, answer


@check("xts-login-for-another-account-refused")
def xts_other_account(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    browser = _password_only(world, "198.51.100.107")
    _, state = world.start_broker_login(browser, "compositedge")
    world.fakes.xts_feed_account = str(case["given"]["market_data_account"])
    poster, answer = _xts_post(world, state, "198.51.100.107")
    seen.note(f"another account: {answer.status_code} {answer.headers.get('Location', '')}")
    seen.expect(
        refused_as(answer, "account_mismatch"),
        f"a session for another account answered {answer.status_code}",
    )
    seen.expect(
        not _stored_token(), "a session for another account than the market data keys was stored"
    )
    seen.expect("user" not in poster.cookie(), "the refused post-back was given a sign-in")


@check("xts-post-without-cookie-needs-its-state")
def xts_post_without_cookie(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    browser = _password_only(world, "198.51.100.108")
    _, state = world.start_broker_login(browser, "compositedge")
    poster, answer = _xts_post(world, None, "198.51.100.108")
    seen.expect(
        not _stored_token(), f"a post-back with no state stored a session ({answer.status_code})"
    )
    seen.expect("user" not in poster.cookie(), "a post-back with no state was given a sign-in")
    poster, answer = _xts_post(world, state, "198.51.100.108")
    seen.expect(
        _stored_token(),
        f"the post-back with its state did not complete the login ({answer.status_code})",
    )
    seen.expect(
        bool(poster.cookie().get("logged_in")), "the post-back with its state was not signed in"
    )
    replay, answer = _xts_post(world, state, "198.51.100.109")
    seen.expect(
        not replay.cookie().get("logged_in"),
        f"a replayed post-back was signed in ({answer.status_code})",
    )
