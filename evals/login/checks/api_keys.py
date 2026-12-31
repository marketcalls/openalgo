"""API keys: a rotated key stops working everywhere, a wrong key is refused and counted."""

from __future__ import annotations

import secrets
from collections.abc import Mapping
from typing import Any

from evals.login.browser import Browser
from evals.login.checks import Seen, check
from evals.login.world import OWNER, LoginWorld


def ping(browser: Browser, key: str) -> tuple[int, dict[str, Any]]:
    answer = browser.post("/api/v1/ping/", json={"apikey": key})
    return answer.status_code, answer.get_json(silent=True) or {}


def pong(browser: Browser, key: str) -> bool:
    status, body = ping(browser, key)
    return status == 200 and (body.get("data") or {}).get("message") == "pong"


@check("rotated-key-refused")
def rotated_key_refused(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    browser = world.signed_in_device("198.51.100.90")
    old = world.api_key
    seen.expect(pong(browser, old), "the key did not work before the rotation")
    answer = browser.post_checked("/apikey", json={})
    new = world.keep_secret(str((answer.get_json(silent=True) or {}).get("api_key", "")))
    if not seen.expect(
        answer.status_code == 200 and bool(new), f"the rotation answered {answer.status_code}"
    ):
        return
    status, _ = ping(browser, old)
    seen.expect(status == 403, f"the key from before the rotation answered {status}")
    seen.expect(pong(browser, new), "the new key did not work")


@check("rotated-key-refused-by-feed-proxy")
def rotated_key_refused_by_proxy(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    from database.auth_db import upsert_api_key
    from evals.login.proxy import describe, refused

    proxy = world.feed_proxy()
    old = world.api_key
    before = proxy.answer({"api_key": old})
    seen.note(f"before the rotation: {describe(before)}")
    if not seen.expect(
        not refused(before), f"the proxy refused the key before the rotation ({describe(before)})"
    ):
        return
    new = world.keep_secret(secrets.token_hex(32))
    upsert_api_key(OWNER, new)
    after = proxy.answer({"api_key": old})
    seen.note(f"after the rotation: {describe(after)}")
    seen.expect(
        refused(after),
        f"after the key was regenerated the live feed proxy still accepted the old key "
        f"({describe(after)}): it keeps a verified key for hours and is never told of the change",
    )
    fresh = proxy.answer({"api_key": new})
    seen.expect(not refused(fresh), f"the proxy refused the new key ({describe(fresh)})")


@check("invalid-key-refused-and-counted")
def invalid_key_counted(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    from database.traffic_db import InvalidAPIKeyTracker, logs_session

    address = "203.0.113.50"
    browser = world.browser(address)
    distinct = int(case["given"]["distinct_wrong_keys"])
    statuses = [ping(browser, secrets.token_hex(32))[0] for _ in range(distinct)]
    repeated = secrets.token_hex(32)
    statuses += [
        ping(browser, repeated)[0] for _ in range(int(case["given"]["repeats_of_one_key"]))
    ]
    seen.expect(set(statuses) == {403}, f"wrong keys answered {sorted(set(statuses))}")
    logs_session.remove()
    row = InvalidAPIKeyTracker.query.filter_by(ip_address=address).first()
    counted = int(row.attempt_count) if row else 0
    logs_session.remove()
    expected = int(case["expect"]["counted"])
    seen.note(f"counted {counted} wrong-key attempts from {address}")
    seen.expect(
        counted == expected,
        f"{counted} wrong-key attempts counted for {address}, expected {expected}",
    )


@check("wrong-api-key-flood-is-bounded")
def wrong_key_flood(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    import os

    from evals.login.checks.performance import extra_key_rows, wrong_key_samples
    from evals.login.measure import per_second, percentile

    rate = per_second(os.environ["API_RATE_LIMIT"])
    most = float(case["expect"]["max_cores"])
    present = 1
    for rows in case["given"]["key_rows"]:
        extra_key_rows(world, int(rows) - present)
        present = int(rows)
        samples, statuses = wrong_key_samples(world, f"198.19.{rows}", int(case["repeats"]))
        seen.expect(
            statuses == {403}, f"with {rows} key rows wrong keys answered {sorted(statuses)}"
        )
        cost = percentile(samples, 0.5)
        cores = rate * cost / 1000.0
        seen.measure(f"wrong_key_ms_{rows}_rows.p50", cost, "ms")
        seen.measure(f"cores_one_client_demands_{rows}_rows", cores, "cores")
        seen.expect(
            cores <= most,
            f"with {rows} stored keys one client sending wrong keys at the API limit "
            f"({rate:g} a second) demands {cores:.1f} cores of Argon2 ({cost:.0f} ms a key), over {most:g}",
        )
