"""Device sign-in: a code is redeemed once, a reused refresh token ends the device, a sign-out reaches the live feed."""

from __future__ import annotations

import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any

from evals.login.browser import Browser
from evals.login.checks import Seen, check
from evals.login.checks.sessions import age_device, signed_in
from evals.login.world import LoginWorld

LAN = "http://192.168.1.20:5000"
DEVICE_ADDRESS = "192.168.1.23"
BROWSER_ADDRESS = "192.168.1.40"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"
CLIENT = "openalgo-mobile"


@contextmanager
def service_clock_ahead(seconds: float) -> Iterator[None]:
    """The device sign-in service reads a clock ``seconds`` ahead for the block."""
    from services import device_auth_service as svc

    original = svc._utcnow  # noqa: SLF001  # the service's own clock seam
    svc._utcnow = lambda: original() + timedelta(seconds=seconds)  # noqa: SLF001  # as above
    try:
        yield
    finally:
        svc._utcnow = original  # noqa: SLF001  # as above


def device(world: LoginWorld) -> Browser:
    return Browser(world.app, address=DEVICE_ADDRESS, base_url=LAN)


def trader(world: LoginWorld) -> Browser:
    browser = Browser(world.app, address=BROWSER_ADDRESS, base_url=LAN)
    world.sign_in(browser)
    return browser


def poll(phone: Browser, device_code: str) -> Any:
    return phone.post(
        "/oauth/device/token",
        data={"grant_type": DEVICE_GRANT, "device_code": device_code, "client_id": CLIENT},
    )


def refresh(phone: Browser, refresh_token: str) -> Any:
    return phone.post(
        "/oauth/device/token",
        data={"grant_type": "refresh_token", "refresh_token": refresh_token, "client_id": CLIENT},
    )


def grant(world: LoginWorld, browser: Browser, phone: Browser) -> tuple[str, dict[str, Any]]:
    """A device signed in: the device code it redeemed and the tokens it was given."""
    started = phone.post(
        "/oauth/device/code", data={"client_id": CLIENT, "device_name": "Evals phone"}
    )
    body = started.get_json() or {}
    if started.status_code != 200:
        raise RuntimeError(f"the device could not start a sign-in: {started.status_code} {body}")
    approved = browser.post_checked(
        "/devices/api/request/approve",
        json={"user_code": body["user_code"], "scopes": ["read:market", "read:account"]},
    )
    if approved.status_code != 200:
        raise RuntimeError(
            f"the approval was refused: {approved.status_code} {approved.get_json(silent=True)}"
        )
    tokens = poll(phone, body["device_code"])
    if tokens.status_code != 200:
        raise RuntimeError(
            f"the device was not signed in: {tokens.status_code} {tokens.get_json(silent=True)}"
        )
    issued = tokens.get_json()
    world.keep_secret(issued["access_token"])
    world.keep_secret(issued["refresh_token"])
    return str(body["device_code"]), issued


def _error(answer: Any) -> str:
    return str((answer.get_json(silent=True) or {}).get("error", ""))


@check("device-code-is-single-use")
def device_code_single_use(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    phone = device(world)
    device_code, _ = grant(world, trader(world), phone)
    with service_clock_ahead(30):
        again = poll(phone, device_code)
    seen.note(f"the device code redeemed again: {again.status_code} {_error(again)}")
    seen.expect(again.status_code == 400, f"a redeemed device code answered {again.status_code}")
    seen.expect(
        _error(again) not in ("", "authorization_pending", "slow_down"),
        f"a redeemed device code answered {_error(again)!r}",
    )
    seen.expect(
        "access_token" not in (again.get_json(silent=True) or {}),
        "a redeemed device code issued tokens again",
    )


@check("device-refresh-reuse-ends-the-device")
def refresh_reuse(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    phone = device(world)
    _, issued = grant(world, trader(world), phone)
    first = issued["refresh_token"]
    with service_clock_ahead(10):
        rotated = refresh(phone, first)
    if not seen.expect(
        rotated.status_code == 200,
        f"the first refresh answered {rotated.status_code} {_error(rotated)}",
    ):
        return
    second = world.keep_secret(rotated.get_json()["refresh_token"])
    world.keep_secret(rotated.get_json()["access_token"])
    with service_clock_ahead(float(case["given"]["reuse_after_seconds"])):
        reused = refresh(phone, first)
        after = refresh(phone, second)
    seen.note(
        f"the used token again: {reused.status_code} {_error(reused)}; the newest after that: {after.status_code} {_error(after)}"
    )
    seen.expect(reused.status_code == 400, f"a used refresh token answered {reused.status_code}")
    seen.expect(
        after.status_code == 400,
        f"after a used refresh token came back the newest one still worked ({after.status_code})",
    )


@check("device-grant-survives-the-daily-logout")
def grant_survives_rollover(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    phone = device(world)
    _, issued = grant(world, trader(world), phone)
    broker_browser = world.signed_in_device("198.51.100.150")
    age_device(broker_browser, float(case["given"]["hours_since_login"]))
    seen.expect(
        not signed_in(broker_browser), "the browser from before the rollover was still admitted"
    )
    with service_clock_ahead(10):
        renewed = refresh(phone, issued["refresh_token"])
    seen.expect(
        renewed.status_code == 200,
        f"after the daily logout the device's refresh answered {renewed.status_code} {_error(renewed)}",
    )
    if renewed.status_code == 200:
        world.keep_secret(renewed.get_json()["refresh_token"])
        world.keep_secret(renewed.get_json()["access_token"])


def _device_id(browser: Browser) -> str:
    listed = (
        browser.get("/devices/api/list", headers={"Accept": "application/json"}).get_json() or {}
    )
    for row in listed.get("active", listed.get("devices", [])):
        return str(row.get("id") or row.get("device_id"))
    raise LookupError(f"no device listed: {sorted(listed)}")


def _connect_publisher(ready_file: Path) -> None:
    """A listening WebSocket port does not imply a subscribed ZeroMQ publisher."""
    from evals.login.proxy import WARMUP_GRANT
    from utils.device_auth.revocation_bus import publish_device_revoked

    # Retry only the harmless setup probe. The timed sign-out is sent once.
    deadline = time.monotonic() + 15
    while not ready_file.exists():
        if time.monotonic() >= deadline:
            raise TimeoutError("the feed proxy did not receive the revocation bus probe")
        publish_device_revoked(WARMUP_GRANT, "evals-nobody")
        time.sleep(0.1)


def _still_open(socket: Any, seconds: float) -> bool:
    """Whether the socket stays open, whatever it says, for ``seconds``."""
    from websockets.exceptions import ConnectionClosed

    until = time.monotonic() + seconds
    while time.monotonic() < until:
        try:
            socket.recv(timeout=max(0.05, until - time.monotonic()))
        except TimeoutError:
            return True
        except ConnectionClosed:
            return False
    return True


@check("device-sign-out-closes-its-feed-socket")
def sign_out_reaches_proxy(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    from websockets.exceptions import ConnectionClosed

    from evals.login.proxy import describe, refused

    proxy = world.feed_proxy()
    _connect_publisher(proxy.publisher_ready)
    browser = trader(world)
    phone = device(world)
    _, issued = grant(world, browser, phone)
    socket, reply = proxy.sign_in({"access_token": issued["access_token"]})
    seen.note(f"the device's feed sign-in: {describe(reply)}")
    if not seen.expect(
        not refused(reply), f"the proxy refused the device's token ({describe(reply)})"
    ):
        socket.close()
        return
    if not seen.expect(
        _still_open(socket, 1.5), "the device's feed socket closed before the sign-out"
    ):
        return
    device_id = _device_id(browser)
    headers = {"X-CSRFToken": browser.csrf()}
    started = time.monotonic()
    signed_out = browser.post(f"/devices/api/{device_id}/sign-out", headers=headers, json={})
    seen.expect(signed_out.status_code == 200, f"the sign-out answered {signed_out.status_code}")
    limit = float(case["expect"]["closed_within_s"])
    closed = False
    while time.monotonic() - started < limit + 5:
        try:
            socket.recv(timeout=0.5)
        except TimeoutError:
            continue
        except ConnectionClosed:
            closed = True
            break
    took = time.monotonic() - started
    socket.close()
    seen.measure("socket_closed_after_s", took, "s")
    outcome = f"closed after {took:.1f} s" if closed else "stayed open"
    seen.expect(
        closed and took <= limit, f"the signed-out device's feed socket {outcome}, limit {limit} s"
    )
    again = proxy.answer({"access_token": issued["access_token"]})
    seen.expect(
        refused(again),
        f"the signed-out device's token signed in to the feed again ({describe(again)})",
    )
