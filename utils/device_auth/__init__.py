"""Device sign-in: a phone or TV app signs in with a short code, not the API key.

The OAuth 2.0 Device Authorization Grant (RFC 8628) for OpenAlgo's own apps.
The device shows a code, the trader approves it on the OpenAlgo web, and the
device receives a 15-minute access token and a rotating refresh token that the
REST API and the WebSocket proxy accept next to the API key.

Design: docs/prd/device-auth.md. This package holds the pure building blocks;
the service is services/device_auth_service.py and persistence is
database/device_auth_db.py.

The switches are the admin's, on Admin, Device sign-in, stored in the
database (``utils/device_auth/settings.py``) and read when called, so a change
takes effect without a restart, in the app and in the WebSocket proxy.
Nothing here reads ``.env`` except ``API_KEY_PEPPER``.
"""

from __future__ import annotations

import os

#: Shortest API_KEY_PEPPER the feature accepts, as Remote MCP requires.
MIN_PEPPER_LENGTH = 32

#: Set when this process could not prepare device sign-in (its tables or its
#: signing key), cleared when a later preparation succeeds.
_preparation_failed = False


def _settings(fresh: bool = False):
    from utils.device_auth import settings

    return settings.current(fresh=fresh)


def device_auth_enabled(*, fresh: bool = False) -> bool:
    """The admin's master switch: off until it is turned on (owner decision 2026-11-29).

    Args:
        fresh: Read the database rather than this process's copy.
    """
    return _settings(fresh).enabled


def device_write_enabled() -> bool:
    """The admin's "Allow devices to trade": on unless turned off; off makes Trading not grantable."""
    return _settings().write_enabled


def pepper_long_enough() -> bool:
    """Whether ``API_KEY_PEPPER`` has the 32 characters the keyed digests need."""
    return len(os.getenv("API_KEY_PEPPER") or "") >= MIN_PEPPER_LENGTH


def device_auth_ready(*, fresh: bool = False) -> tuple[bool, str | None]:
    """Whether device sign-in can run, and why not.

    Args:
        fresh: Read the switch from the database rather than this process's
            copy (the WebSocket proxy does, when a device authenticates).

    Returns:
        ``(True, None)`` when on, else ``(False, "turned_off")`` when the
        switch is off or ``(False, "server_not_ready")`` when
        ``API_KEY_PEPPER`` is shorter than 32 characters (the keyed digests
        need it) or this process could not prepare the feature
        (:func:`mark_not_prepared`).
    """
    if not device_auth_enabled(fresh=fresh):
        return False, "turned_off"
    if not pepper_long_enough():
        return False, "server_not_ready"
    if _preparation_failed:
        return False, "server_not_ready"
    return True, None


def mark_not_prepared() -> None:
    """This process could not prepare device sign-in: report it not ready.

    Set by ``utils/device_auth/startup.py`` when the tables or the signing
    key could not be made, so discovery and the API gate say so instead of
    pointing an app at a sign-in that cannot finish. Cleared by the next
    preparation that succeeds (the admin saving device sign-in on again, or
    a restart). The WebSocket proxy runs in its own process and never sets
    it; a token cannot exist there without the key this failed to make.
    """
    global _preparation_failed
    _preparation_failed = True


def mark_prepared() -> None:
    """A preparation succeeded: device sign-in is ready again when it is on."""
    global _preparation_failed
    _preparation_failed = False


def preparation_failed() -> bool:
    """Whether this process's last preparation of device sign-in failed."""
    return _preparation_failed


def _reset_preparation_for_tests() -> None:
    global _preparation_failed
    _preparation_failed = False


__all__ = [
    "MIN_PEPPER_LENGTH",
    "device_auth_enabled",
    "device_auth_ready",
    "device_write_enabled",
    "mark_not_prepared",
    "mark_prepared",
    "pepper_long_enough",
    "preparation_failed",
]
