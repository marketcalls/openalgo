"""The configured address and the one the browser uses disagree: sign-in works or says so."""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any

from evals.login.browser import Browser
from evals.login.checks import Seen, check
from evals.login.world import OWNER, PASSWORD, LoginWorld


def _sign_in_and_start(browser: Browser) -> tuple[int, str]:
    """The login page's two steps and Select Broker's Connect: the first refusal, or 200."""
    token = browser.get("/auth/csrf-token").get_json()["csrf_token"]
    answer = browser.post(
        "/auth/login", data={"username": OWNER, "password": PASSWORD, "csrf_token": token}
    )
    if answer.status_code != 200:
        return answer.status_code, answer.get_data(as_text=True) + answer.headers.get(
            "Location", ""
        )
    answer = browser.post_checked("/auth/broker/login", json={"broker": "zerodha"})
    return answer.status_code, answer.get_data(as_text=True)


@check("host-mismatch")
def host_mismatch(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    from evals.login.world import HOST_SERVER, build_app

    for variant in case["given"]["variants"]:
        world.fresh()
        os.environ["HOST_SERVER"] = variant["host_server"]
        try:
            app = build_app(f"openalgo-login-evals-{variant['label']}", machine_routes=False)
        finally:
            os.environ["HOST_SERVER"] = HOST_SERVER
        browser = Browser(
            app,
            address="198.51.100.140",
            base_url=variant["reached_at"],
            headers=dict(variant.get("headers", {})),
        )
        status, text = _sign_in_and_start(browser)
        named = [word for word in variant["names_any_of"] if word in text]
        seen.note(f"{variant['label']}: {status}, names {named or 'nothing'}")
        seen.expect(
            status == 200 or bool(named),
            f"{variant['label']}: HOST_SERVER {variant['host_server']} reached at {variant['reached_at']} "
            f"answered {status} {text[:90]!r}, which names neither the address nor the mismatch",
        )
