"""Device sign-in: a phone or TV app signs in with a short code, not the API key.

The OAuth 2.0 Device Authorization Grant (RFC 8628) for OpenAlgo's own apps.
The device shows a code, the trader approves it on the OpenAlgo web, and the
device receives a 15-minute access token and a rotating refresh token that the
REST API and the WebSocket proxy accept next to the API key.

Design: docs/prd/device-auth.md. This package holds the pure building blocks;
the service is services/device_auth_service.py and persistence is
database/device_auth_db.py.

The switches are read when called, so tests can flip them; the app and the
WebSocket proxy read them from the environment they loaded from ``.env`` at
startup, so a change needs a restart.
"""

from __future__ import annotations

import os

#: Shortest API_KEY_PEPPER the feature accepts, as Remote MCP requires.
MIN_PEPPER_LENGTH = 32

_OFF_VALUES = frozenset({"false", "0", "f", "no", "off"})

#: Set once, at startup, when the tables or the signing key could not be made.
_startup_failed = False


def _switch(name: str) -> bool:
    """A switch that is on unless it is explicitly set to a false value."""
    raw = os.getenv(name)
    if raw is None:
        return True
    return raw.strip().strip("'\"").lower() not in _OFF_VALUES


def device_auth_enabled() -> bool:
    """``DEVICE_AUTH_ENABLED``: on when absent (owner decision)."""
    return _switch("DEVICE_AUTH_ENABLED")


def device_write_enabled() -> bool:
    """``DEVICE_AUTH_WRITE_ENABLED``: on when absent; off makes Trading not grantable."""
    return _switch("DEVICE_AUTH_WRITE_ENABLED")


def device_auth_ready() -> tuple[bool, str | None]:
    """Whether device sign-in can run, and why not.

    Returns:
        ``(True, None)`` when on, else ``(False, "turned_off")`` when the
        switch is off or ``(False, "server_not_ready")`` when
        ``API_KEY_PEPPER`` is shorter than 32 characters (the keyed digests
        need it) or startup could not prepare the feature
        (:func:`mark_startup_failed`).
    """
    if not device_auth_enabled():
        return False, "turned_off"
    if len(os.getenv("API_KEY_PEPPER") or "") < MIN_PEPPER_LENGTH:
        return False, "server_not_ready"
    if _startup_failed:
        return False, "server_not_ready"
    return True, None


def mark_startup_failed() -> None:
    """Startup could not prepare device sign-in: report it not ready until a restart.

    Called by ``utils/device_auth/startup.py`` when the tables or the signing
    key could not be made, so discovery and the API gate say so instead of
    pointing an app at endpoints that were never registered. The WebSocket
    proxy runs in its own process and never sets it; a token cannot exist
    there without the key this failed to make.
    """
    global _startup_failed
    _startup_failed = True


def _reset_startup_for_tests() -> None:
    global _startup_failed
    _startup_failed = False


__all__ = [
    "MIN_PEPPER_LENGTH",
    "device_auth_enabled",
    "device_auth_ready",
    "device_write_enabled",
    "mark_startup_failed",
]
