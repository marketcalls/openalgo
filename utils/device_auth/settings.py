"""Device sign-in's settings: what the admin sets on Admin, Device sign-in.

Four settings, stored in ``device_auth_settings`` (``database/device_auth_db.py``)
and never in ``.env`` (owner decision 2026-11-29; an old ``.env`` that still
names ``DEVICE_AUTH_*`` keys is ignored):

- ``enabled``, the master switch, off until the admin turns it on, on a fresh
  install and after an upgrade alike. Off stops new sign-ins and makes the API
  and the live feed refuse device tokens; nothing is revoked, so the devices
  already signed in work again when it is turned back on.
- ``write_enabled``, "Allow devices to trade", on. Off makes Trading not
  grantable, so only read-only devices sign in and no device can trade.
- ``trusted_proxies`` (``local``) and ``client_ip_header`` (``X-Real-IP``): who
  may name a device's real address, and in which header
  (``utils/device_auth/client_ip.py``).

**Read when used, no restart.** Every reader calls :func:`current`, which
keeps the row for :data:`CACHE_SECONDS`; a save invalidates this process's
copy after its commit. The WebSocket proxy is another process, so it reads the
row afresh whenever a device authenticates and on each sweep, and a save that
turns device sign-in off also tells it on the device bus, so it closes every
device's live feed at once.

**Fail closed.** No row (or no table) means the defaults, device sign-in off.
A database that cannot be read answers the defaults too, uncached, and logs it.

Design: docs/prd/device-auth.md, "Configuration".
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, fields
from datetime import datetime

from sqlalchemy.exc import SQLAlchemyError

from utils.logging import get_logger
from utils.thread_safe_cache import LockedTTLCache

logger = get_logger(__name__)

#: How long a process trusts the row it read. A save invalidates at once.
CACHE_SECONDS = 30

#: The four settings, in the order the admin page shows them.
FIELDS = ("enabled", "write_enabled", "trusted_proxies", "client_ip_header")

#: The longest value each text setting may hold (the columns' sizes).
MAX_PROXIES_LENGTH = 512
MAX_HEADER_LENGTH = 64

#: An HTTP header name (RFC 9110 token).
_HEADER_NAME = re.compile(r"^[!#$%&'*+.^_`|~0-9A-Za-z-]+$")

_LABELS = {
    "enabled": "Device sign-in",
    "write_enabled": "Allow devices to trade",
    "trusted_proxies": "Trusted proxies",
    "client_ip_header": "Client IP header",
}

_KEY = "settings"
_cache = LockedTTLCache(maxsize=1, ttl=CACHE_SECONDS)
#: Holds one entry for a minute after an unreadable database was logged.
_unreadable_logged = LockedTTLCache(maxsize=1, ttl=60)


@dataclass(frozen=True)
class DeviceSettings:
    """The stored settings, or the defaults when nothing is stored.

    Attributes:
        enabled: Device sign-in is on.
        write_enabled: A device may be given Trading.
        trusted_proxies: Who may name a device's address (``local``,
            ``docker_gateway``, ``none``, addresses and CIDR ranges).
        client_ip_header: The header a trusted proxy names it in.
        updated_at: When the admin last saved, naive UTC; None for the defaults.
        updated_by: Who saved.
    """

    enabled: bool = False
    write_enabled: bool = True
    trusted_proxies: str = "local"
    client_ip_header: str = "X-Real-IP"
    updated_at: datetime | None = None
    updated_by: str | None = None

    def values(self) -> dict:
        """The four settings, without who saved them and when."""
        return {name: getattr(self, name) for name in FIELDS}


DEFAULTS = DeviceSettings()


class SettingsError(ValueError):
    """A setting the admin page sent cannot be stored.

    Attributes:
        field: The setting it is about, or None for the whole request.
        message: A sentence for the admin.
    """

    def __init__(self, field: str | None, message: str):
        super().__init__(message)
        self.field = field
        self.message = message


def _missing_table(exc: SQLAlchemyError) -> bool:
    text = str(getattr(exc, "orig", exc)).lower()
    return "no such table" in text or ("does not exist" in text and "relation" in text)


def _from_row(row: Mapping | None) -> DeviceSettings:
    if not row:
        return DEFAULTS
    known = {f.name for f in fields(DeviceSettings)}
    values = {k: v for k, v in row.items() if k in known and v is not None}
    for name in ("enabled", "write_enabled"):
        if name in values:
            values[name] = bool(values[name])
    return DeviceSettings(**values)


def _load(*, raise_unreadable: bool = False) -> DeviceSettings | None:
    """The stored settings; None when the database cannot be read (never cached)."""
    from database import device_auth_db as db

    try:
        return _from_row(db.read_settings_row())
    except SQLAlchemyError as exc:
        if _missing_table(exc):
            # Not created yet: nothing was ever stored.
            return DEFAULTS
        if raise_unreadable:
            raise
        if _unreadable_logged.get(_KEY) is None:
            _unreadable_logged[_KEY] = True
            logger.exception(
                "Device sign-in: its settings could not be read, so it is treated as off"
            )
        return None


def read() -> DeviceSettings | None:
    """The settings read from the database now, replacing this process's copy.

    Returns:
        The stored settings (the defaults when nothing is stored), or None
        when the database cannot be read.
    """
    generation = _cache.generation
    loaded = _load()
    if loaded is not None:
        _cache.fill(_KEY, loaded, generation)
    return loaded


def current(*, fresh: bool = False) -> DeviceSettings:
    """The settings in force now.

    Args:
        fresh: Read the database rather than this process's copy (the
            WebSocket proxy does, when a device authenticates). The fresh row
            replaces the copy.

    Returns:
        The stored settings; the defaults (device sign-in off) when nothing is
        stored or the database cannot be read.
    """
    if fresh:
        loaded = read()
        return DEFAULTS if loaded is None else loaded
    value = _cache.get_or_load(_KEY, _load, should_cache=lambda v: v is not None)
    return DEFAULTS if value is None else value


def invalidate() -> None:
    """Drop this process's copy; the next read goes to the database. After a commit only."""
    _cache.invalidate()


# -- validation --------------------------------------------------------------------


def clean_trusted_proxies(raw) -> str:
    """The trusted-proxies setting as it is stored: entries trimmed, joined by commas.

    The parsing is the resolver's (``client_ip.parse_trusted_proxies``):
    ``local``, ``docker_gateway``, ``none`` (trusts nobody, whatever else is
    listed), IP addresses and CIDR ranges.

    Raises:
        SettingsError: Not text, empty, too long, or an entry that is none of those.
    """
    from utils.device_auth.client_ip import parse_trusted_proxies

    label = _LABELS["trusted_proxies"]
    if not isinstance(raw, str):
        raise SettingsError("trusted_proxies", f"{label} must be text.")
    parts = [p.strip() for p in raw.strip().strip("'\"").split(",") if p.strip()]
    if not parts:
        raise SettingsError(
            "trusted_proxies",
            f"{label} cannot be empty. Use local (the default), or none to trust nobody.",
        )
    cleaned = ",".join(parts)
    if len(cleaned) > MAX_PROXIES_LENGTH:
        raise SettingsError(
            "trusted_proxies", f"{label} can be at most {MAX_PROXIES_LENGTH} characters."
        )
    _parsed, bad = parse_trusted_proxies(cleaned)
    if bad:
        raise SettingsError(
            "trusted_proxies",
            f"{label}: {bad[0]!r} is not local, docker_gateway, none, an IP address or a "
            "CIDR range.",
        )
    return cleaned


def clean_client_ip_header(raw) -> str:
    """The header name as it is stored, trimmed.

    Raises:
        SettingsError: Not text, empty, too long, or not a header name.
    """
    label = _LABELS["client_ip_header"]
    if not isinstance(raw, str):
        raise SettingsError("client_ip_header", f"{label} must be text.")
    value = raw.strip().strip("'\"").strip()
    if not value:
        raise SettingsError(
            "client_ip_header", f"{label} cannot be empty. The default is X-Real-IP."
        )
    if len(value) > MAX_HEADER_LENGTH or not _HEADER_NAME.match(value):
        raise SettingsError(
            "client_ip_header",
            f"{label} must be one header name, such as X-Real-IP or X-Forwarded-For.",
        )
    return value


def validate(changes) -> dict:
    """The changes the admin page sent, checked and in the form they are stored.

    Args:
        changes: Any of :data:`FIELDS`; the switches as booleans, the other
            two as text.

    Raises:
        SettingsError: Not an object, an unknown name, or a value that cannot
            be stored.
    """
    if not isinstance(changes, Mapping):
        raise SettingsError(None, "The settings must be sent as a JSON object.")
    for name in changes:
        if name not in FIELDS:
            raise SettingsError(name, f"{name!r} is not a device sign-in setting.")
    clean: dict = {}
    for name in ("enabled", "write_enabled"):
        if name in changes:
            if not isinstance(changes[name], bool):
                raise SettingsError(name, f"{_LABELS[name]} must be true or false.")
            clean[name] = changes[name]
    if "trusted_proxies" in changes:
        clean["trusted_proxies"] = clean_trusted_proxies(changes["trusted_proxies"])
    if "client_ip_header" in changes:
        clean["client_ip_header"] = clean_client_ip_header(changes["client_ip_header"])
    return clean


# -- saving ------------------------------------------------------------------------


def _utcnow() -> datetime:
    """Naive UTC, as the other device tables store it. Patched by tests."""
    return datetime.utcnow()


def store(values: Mapping, *, by: str | None) -> DeviceSettings:
    """Write all four settings in one commit, then drop every cached copy here.

    Args:
        values: Every one of :data:`FIELDS`, already validated.
        by: Who saved, for the row and the audit log.

    Returns:
        What is stored now, read back.
    """
    from database import device_auth_db as db

    row = {name: values[name] for name in FIELDS}
    row["updated_at"] = _utcnow()
    row["updated_by"] = by
    db.write_settings_row(row)
    # After the commit, never before: a read that overlapped it is not cached.
    invalidate()
    stored = _load(raise_unreadable=True)
    return stored if stored is not None else DEFAULTS


def change(changes, *, by: str | None) -> tuple[DeviceSettings, DeviceSettings]:
    """Apply what the admin saved: check, prepare, store, audit, tell the live feed.

    Turning device sign-in on first prepares it in this process (its signing
    key, retention, the container check: ``startup.prepare``); a preparation
    that fails leaves it off and raises. Saving it on again retries a
    preparation that failed at startup. Each change is written to the device
    sign-in audit log (``settings.changed``, with a WARNING line for
    Diagnostics). Turning it off tells the WebSocket proxy to close every
    device's live feed; no device is signed out.

    Returns:
        (before, after). Equal when nothing changed; nothing is written then.

    Raises:
        SettingsError: A value that cannot be stored.
        utils.device_auth.startup.NotPrepared: Device sign-in could not be
            prepared, so it was not turned on.
        sqlalchemy.exc.SQLAlchemyError: The database could not be read or written.
    """
    from utils import device_auth

    clean = validate(changes)
    before = _load(raise_unreadable=True) or DEFAULTS
    wanted = {**before.values(), **clean}
    retry = wanted["enabled"] and device_auth.preparation_failed()
    if wanted == before.values() and not retry:
        return before, before
    if wanted["enabled"] and (not before.enabled or retry):
        from utils.device_auth.startup import prepare

        prepare()
    if wanted == before.values():
        return before, before
    after = store(wanted, by=by)
    _audit(before, after, by)
    if before.enabled and not after.enabled:
        from utils.device_auth.revocation_bus import publish_device_sign_in_off

        publish_device_sign_in_off()
    return before, after


def _audit(before: DeviceSettings, after: DeviceSettings, by: str | None) -> None:
    from utils.device_auth import audit

    changes = {
        name: [getattr(before, name), getattr(after, name)]
        for name in FIELDS
        if getattr(before, name) != getattr(after, name)
    }
    if changes:
        audit.warn("settings.changed", by=by, changes=changes)


def _reset_for_tests() -> None:
    _cache.invalidate()
    _unreadable_logged.invalidate()


__all__ = [
    "CACHE_SECONDS",
    "DEFAULTS",
    "FIELDS",
    "DeviceSettings",
    "SettingsError",
    "change",
    "clean_client_ip_header",
    "clean_trusted_proxies",
    "current",
    "invalidate",
    "read",
    "store",
    "validate",
]
