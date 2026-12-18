"""What a sign-in, an API key check and a session check cost, as the trader and a key scanner see it."""

from __future__ import annotations

import secrets
import time
from collections.abc import Callable, Mapping
from typing import Any

from evals.login.checks import Seen, check
from evals.login.checks.api_keys import ping
from evals.login.measure import percentile
from evals.login.world import LoginWorld


def timed(action: Callable[[int], int], repeats: int) -> tuple[list[float], set[int]]:
    samples: list[float] = []
    statuses: set[int] = set()
    for index in range(repeats):
        started = time.perf_counter()
        statuses.add(action(index))
        samples.append((time.perf_counter() - started) * 1000.0)
    return samples, statuses


def _record(seen: Seen, name: str, samples: list[float]) -> None:
    seen.measure(f"{name}.p50", percentile(samples, 0.5), "ms")
    seen.measure(f"{name}.p95", percentile(samples, 0.95), "ms")


@check("password-sign-in-cost")
def sign_in_cost(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    samples, statuses = timed(
        lambda index: world.sign_in(world.browser(f"198.18.0.{index + 1}")).status_code,
        int(case["repeats"]),
    )
    seen.expect(statuses == {200}, f"sign-ins answered {sorted(statuses)}")
    _record(seen, "sign_in_ms", samples)


def extra_key_rows(world: LoginWorld, count: int) -> None:
    from database.auth_db import upsert_api_key

    for index in range(count):
        upsert_api_key(f"evals-other-account-{index}", world.keep_secret(secrets.token_hex(32)))


def wrong_key_samples(
    world: LoginWorld, network: str, repeats: int
) -> tuple[list[float], set[int]]:
    """Wrong keys, each new and each from its own address in ``network`` (such as 198.18.1), timed."""

    def attempt(index: int) -> int:
        return ping(world.browser(f"{network}.{index + 1}"), secrets.token_hex(32))[0]

    return timed(attempt, repeats)


@check("wrong-api-key-cost")
def wrong_key_cost(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    repeats = int(case["repeats"])
    present = 1
    for rows in case["given"]["key_rows"]:
        extra_key_rows(world, int(rows) - present)
        present = int(rows)
        samples, statuses = wrong_key_samples(world, f"198.18.{rows}", repeats)
        seen.expect(
            statuses == {403}, f"with {rows} key rows wrong keys answered {sorted(statuses)}"
        )
        _record(seen, f"wrong_key_ms_{rows}_rows", samples)


@check("api-key-hit-cost")
def key_hit_cost(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    world.signed_in_device("198.18.1.1")
    caller = world.browser("198.18.1.2")
    ping(caller, world.api_key)
    samples, statuses = timed(lambda _index: ping(caller, world.api_key)[0], int(case["repeats"]))
    seen.expect(statuses == {200}, f"pings with the right key answered {sorted(statuses)}")
    _record(seen, "ping_ms", samples)


@check("session-check-cost")
def session_check_cost(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    browser = world.signed_in_device("198.18.2.1")
    samples, statuses = timed(
        lambda _index: browser.get("/auth/session-status").status_code, int(case["repeats"])
    )
    seen.expect(statuses == {200}, f"session checks answered {sorted(statuses)}")
    _record(seen, "session_status_ms", samples)
