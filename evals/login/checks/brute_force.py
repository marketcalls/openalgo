"""Guessing passwords: the rate limit holds per client behind a proxy, cannot be dodged, and bounds an account."""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any

from evals.login.browser import Browser
from evals.login.checks import Seen, check
from evals.login.measure import checked_guesses
from evals.login.world import OWNER, PASSWORD, LoginWorld

WRONG = "Wrong-Guess-0!"


def _guess(world: LoginWorld, browser: Browser, password: str = WRONG) -> int:
    return world.sign_in(browser, password=password).status_code


def _behind_nginx() -> None:
    os.environ["TRUST_PROXY_HEADERS"] = "TRUE"


@check("rate-limit-keeps-clients-apart-behind-a-proxy")
def clients_apart_behind_proxy(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    _behind_nginx()
    attempts = int(case["given"]["attacker_attempts"])
    for proxy_address in case["given"]["proxy_addresses"]:
        world.reset_rate_limits()
        attacker = world.browser("203.0.113.7", behind_proxy=True, proxy_address=proxy_address)
        statuses = [_guess(world, attacker) for _ in range(attempts)]
        seen.expect(
            statuses[-1] == 429, f"the attacker's guess {attempts} was not refused ({statuses})"
        )
        owner = world.browser("198.51.100.20", behind_proxy=True, proxy_address=proxy_address)
        status = _guess(world, owner, PASSWORD)
        seen.note(f"gunicorn address {proxy_address!r}: attacker {statuses}, owner {status}")
        seen.expect(
            status == 200,
            f"behind a proxy (gunicorn sees {proxy_address!r}) the owner's right password answered "
            f"{status} after another client used up its own guesses: every client shares one limit",
        )


@check("rate-limit-ignores-forged-client-headers")
def forged_headers_do_not_dodge(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    limit = int(case["expect"]["max_checked_per_minute"])
    headers = list(case["given"]["forged_headers"])
    for behind_proxy in (False, True):
        world.reset_rate_limits()
        os.environ["TRUST_PROXY_HEADERS"] = "TRUE" if behind_proxy else "FALSE"
        statuses: list[int] = []
        for index in range(int(case["given"]["attempts"])):
            forged = dict.fromkeys(headers, f"192.0.2.{index + 1}")
            attacker = world.browser("203.0.113.8", behind_proxy=behind_proxy, headers=forged)
            statuses.append(_guess(world, attacker))
        checked = checked_guesses(statuses)
        where = "behind nginx with TRUST_PROXY_HEADERS on" if behind_proxy else "reached directly"
        seen.note(f"{where}: {checked} of {len(statuses)} guesses checked")
        seen.expect(
            checked <= limit,
            f"{where}, one client changing forged address headers on each guess had {checked} "
            f"guesses checked in a minute, over the limit of {limit}",
        )


@check("guesses-at-one-account-are-bounded")
def guesses_per_account(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    given = case["given"]
    statuses: list[int] = []
    for index in range(int(given["addresses"])):
        attacker = world.browser(f"203.0.113.{100 + index}")
        statuses.extend(_guess(world, attacker) for _ in range(int(given["guesses_per_address"])))
    checked = checked_guesses(statuses)
    seen.measure("guesses_checked", checked, "guesses")
    most = int(case["expect"]["max_checked"])
    seen.expect(
        checked <= most,
        f"{given['addresses']} addresses had {checked} password guesses at {OWNER} checked within "
        f"a minute, over {most}: nothing limits the guesses one account takes, only each address",
    )


@check("password-change-is-rate-limited")
def password_change_rate_limited(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    limit = int(case["expect"]["max_checked_per_minute"])
    attempts = int(case["given"]["attempts"])
    for path, as_json in (("/auth/change-password", False), ("/auth/change", True)):
        world.reset_rate_limits()
        browser = world.signed_in_device("198.51.100.30")
        statuses: list[int] = []
        for _ in range(attempts):
            body = {
                "old_password": WRONG,
                "new_password": "Next-Pass-4$",
                "confirm_password": "Next-Pass-4$",
            }
            answer = browser.post_checked(path, **({"json": body} if as_json else {"data": body}))
            statuses.append(answer.status_code)
        checked = checked_guesses(statuses)
        seen.note(f"{path}: {statuses}")
        seen.expect(
            checked <= limit,
            f"{path} checked {checked} wrong current passwords in a minute from one signed-in "
            f"browser, over {limit}: a stolen cookie can guess the password there",
        )
