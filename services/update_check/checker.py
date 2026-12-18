"""Look for a newer OpenAlgo release on GitHub in the background, and keep the answer.

One check runs as the server starts and then every twelve hours, on a
background thread (a green thread under eventlet) that no request waits on: a
request only reads the answer kept here. A check that fails (offline, rate
limited, an answer that cannot be read) keeps the last answer, shows nothing
new and tries again in an hour. It only reads: nothing is downloaded or
installed.

The request names nothing about the install: a fixed User-Agent and the
headers GitHub's API asks for, no version and no address of the server.
Setting ``OPENALGO_UPDATE_CHECK = 'False'`` in ``.env`` turns it off, and then
no request is made at all.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from typing import Any

import httpx

from services.update_check import notices
from services.update_check.release import Release, is_newer, parse_version, release_from_payload
from services.update_check.steps import INSTALL_LABELS, UPGRADE_GUIDE, steps_for
from utils.httpx_client import get_httpx_client
from utils.install_kind import install_kind
from utils.logging import get_logger
from utils.runtime import spawn_background
from utils.shutdown import register_shutdown_hook
from utils.version import get_version

logger = get_logger(__name__)

RELEASES_API = "https://api.github.com/repos/marketcalls/openalgo/releases/latest"
SWITCH = "OPENALGO_UPDATE_CHECK"

CHECK_EVERY_SECONDS = 12 * 60 * 60
RETRY_AFTER_ERROR_SECONDS = 60 * 60
REQUEST_TIMEOUT_SECONDS = 10.0
#: Telegram and WhatsApp connect on their own threads as the server starts; an
#: alert raised before they are up would be dropped, so it waits this long.
ANNOUNCE_AFTER_START_SECONDS = 120.0

#: Nothing about this install: no version, no host, no identifier.
REQUEST_HEADERS = {
    "Accept": "application/vnd.github+json",
    "User-Agent": "OpenAlgo-update-check",
    "X-GitHub-Api-Version": "2022-11-28",
}

_OFF = frozenset({"false", "0", "no", "off"})


class _Latest:
    """The newest release a check has read. Only the checker thread replaces it."""

    release: Release | None = None


_latest = _Latest()
_stop = threading.Event()
_start_lock = threading.Lock()
_started = threading.Event()

#: Waits up to the given seconds; True when the check is being stopped.
Wait = Callable[[float], bool]


def enabled() -> bool:
    """Whether the update check is on. Anything but an explicit off keeps it on."""
    return os.getenv(SWITCH, "").strip().strip("'\"").lower() not in _OFF


def available_update() -> Release | None:
    """The newer release the last good check found, or None."""
    release = _latest.release
    current = parse_version(get_version())
    if release is None or current is None or not is_newer(release.version, current):
        return None
    return release


def status() -> dict[str, Any]:
    """What the dashboard shows: whether the check is on, and the newer release if any."""
    is_on = enabled()
    update = available_update() if is_on else None
    return {
        "enabled": is_on,
        "current_version": get_version(),
        "update": None if update is None else _describe(update),
    }


def _describe(release: Release) -> dict[str, Any]:
    kind = install_kind()
    return {
        "version": release.label,
        "name": release.name,
        "published_at": release.published_at,
        "url": release.url,
        "highlights": list(release.highlights),
        "install": {"kind": kind, "label": INSTALL_LABELS[kind]},
        "steps": [{"text": step.text, "commands": list(step.commands)} for step in steps_for(kind)],
        "guide_url": UPGRADE_GUIDE,
    }


def fetch_latest() -> Release | None:
    """Ask GitHub for the latest release. None when it cannot be read; the reason is logged."""
    try:
        response = get_httpx_client().get(
            RELEASES_API, headers=REQUEST_HEADERS, timeout=REQUEST_TIMEOUT_SECONDS
        )
    except httpx.HTTPError as error:
        logger.debug("The update check could not reach GitHub: %s", error)
        return None
    if response.status_code != 200:
        logger.debug("The update check got status %s from GitHub", response.status_code)
        return None
    try:
        payload = response.json()
    except ValueError:
        logger.debug("The update check could not read GitHub's answer")
        return None
    release = release_from_payload(payload)
    if release is None:
        logger.debug("The latest release on GitHub names no version")
    return release


def check(wait: Wait, started: float) -> float:
    """Run one check and tell the trader about a newer release.

    Args:
        wait: Waits until the alert may go, returning True when stopped.
        started: ``time.monotonic()`` when the checker started.

    Returns:
        Seconds until the next check.
    """
    release = fetch_latest()
    if release is None:
        return RETRY_AFTER_ERROR_SECONDS
    _latest.release = release
    update = available_update()
    if update is None:
        return CHECK_EVERY_SECONDS
    current = get_version()
    notices.log_once(update, current)
    settle = started + ANNOUNCE_AFTER_START_SECONDS - time.monotonic()
    if not wait(max(0.0, settle)):
        notices.announce(update, current)
    return CHECK_EVERY_SECONDS


def run(wait: Wait = _stop.wait) -> None:
    """Check now, then again when each check says, until stopped."""
    started = time.monotonic()
    delay = 0.0
    while not wait(delay):
        try:
            delay = check(wait, started)
        except Exception:
            logger.exception("The update check failed; it tries again in an hour")
            delay = RETRY_AFTER_ERROR_SECONDS


def start() -> bool:
    """Start the background check for the life of the process.

    Returns:
        False when it is switched off or already running.
    """
    if not enabled():
        logger.info("Update check is off (%s in .env): OpenAlgo does not look for releases", SWITCH)
        return False
    with _start_lock:
        if _started.is_set():
            return False
        _started.set()
    register_shutdown_hook(_stop.set, name="update-check", budget_s=1.0)
    logger.info(
        "Update check is on: OpenAlgo looks for a newer release on GitHub now and every 12 "
        "hours. Set %s = 'False' in .env to turn it off",
        SWITCH,
    )
    spawn_background(run, "UpdateCheck")
    return True


def _reset_for_tests() -> None:
    _latest.release = None
    _stop.clear()
    _started.clear()
