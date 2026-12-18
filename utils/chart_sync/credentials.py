"""Every credential the server holds for an account, read strictly.

Chart sync searches what it stores and what it serves for these values: a save
removes each one from the setup, a device's state reply is searched for each
one before it is sent, and a custom indicator file holding one is never
served to a device. That only protects anything if the list is complete, so
this reader **fails closed**:

- It reads, on every call and with no cache (a regenerated key counts at once),
  the ciphertext columns itself through each module's model and engine, and
  decrypts them with that module's own Fernet. The existing readers
  (``get_api_key_for_tradingview``, ``decrypt_token``, the broker key, alert
  channel and Telegram readers) return None alike for "no row", for a
  database error and for a value that does not decrypt, so they are not used.
- Any database error, and any stored value that does not decrypt, raises
  :class:`CredentialsUnavailable`. Chart sync then pauses (503) instead of
  storing or serving something it could not check. "No row" is no pattern,
  and so is a table that does not exist yet for the optional sources (broker
  keys, the Telegram bot, alert channels), which then hold nothing.
- A value in a column that held plain text before it was encrypted (the
  Telegram bot token, the stored secret key of the broker session, the
  placeholder session a pre-login setup writes) is a pattern as stored when it
  is not Fernet ciphertext at all.
- Each value is split on ``:::`` (OpenAlgo's multi-part key convention) and
  every part of at least 8 characters is a pattern; shorter parts cannot be
  told from ordinary text.
- Nothing here logs, prints, reprs or raises a value.

It edits none of the database modules it reads. The design is
``docs/prd/chart-sync.md``, "Credentials the server holds".
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import OperationalError, SQLAlchemyError

from utils.logging import get_logger

logger = get_logger(__name__)

KINDS = ("api_key", "broker_key", "broker_token", "telegram", "alert_channel", "server_secret")

#: Shorter parts cannot be told from ordinary text and are not searched for.
MIN_LENGTH = 8

#: OpenAlgo stores several values in one field joined by this.
SEPARATOR = ":::"

UNAVAILABLE_MESSAGE = (
    "Chart sync is paused: a saved key or token could not be read. "
    "Generate the API key again or log in to the broker again."
)

_BROKER_ENV = (
    "BROKER_API_KEY",
    "BROKER_API_SECRET",
    "BROKER_API_KEY_MARKET",
    "BROKER_API_SECRET_MARKET",
)
_SERVER_ENV = ("APP_KEY", "API_KEY_PEPPER")
_BROKER_FIELDS = ("api_key", "api_secret", "api_key_market", "api_secret_market")


class CredentialsUnavailable(Exception):
    """A stored credential could not be read, so nothing can be checked for it.

    The message is a sentence for a trader and never holds a value.
    """

    def __init__(self, message: str = UNAVAILABLE_MESSAGE):
        super().__init__(message)
        self.message = message


@dataclass(frozen=True, repr=False)
class Credentials:
    """The credentials found, as ``(kind, value)`` pairs.

    Each value is at least 8 characters and appears once, under the kind it
    was found as first. ``repr`` and ``str`` show the kinds and counts only.
    """

    patterns: tuple[tuple[str, str], ...] = ()

    def values(self) -> tuple[str, ...]:
        """Every value, for the save's scrub and the reply's outgoing check."""
        return tuple(value for _kind, value in self.patterns)

    def __repr__(self) -> str:
        counts = dict.fromkeys(KINDS, 0)
        for kind, _value in self.patterns:
            counts[kind] = counts.get(kind, 0) + 1
        return "Credentials(" + ", ".join(f"{kind}={n}" for kind, n in counts.items()) + ")"

    __str__ = __repr__


class _Unreadable(Exception):
    """A stored value that does not decrypt (internal; never carries the value)."""


def _rows(engine, statement) -> list:
    """Run one SELECT on a connection of its own, closed before returning."""
    with engine.connect() as conn:
        return conn.execute(statement).all()


def _table_missing(exc: Exception) -> bool:
    return isinstance(exc, OperationalError) and "no such table" in str(exc.orig).lower()


def _optional_rows(engine, statement) -> list:
    """Rows of a table that may not exist yet: a missing table holds nothing."""
    try:
        return _rows(engine, statement)
    except OperationalError as exc:
        if _table_missing(exc):
            return []
        raise


def _fernet_shaped(value: str) -> bool:
    # Every Fernet token starts with its version byte 0x80 and a timestamp
    # whose high bytes are zero, which is "gAAAAA" in URL-safe base64.
    return value.startswith("gAAAAA")


def _decrypt(fernet, value: str | None) -> str:
    """The plain text of a ciphertext column. Raises _Unreadable."""
    if not value:
        return ""
    try:
        return fernet.decrypt(value.encode()).decode()
    except Exception:
        raise _Unreadable() from None


def _decrypt_or_plain(fernet, value: str | None) -> str:
    """For a column that held plain text before it was encrypted."""
    if not value:
        return ""
    if not _fernet_shaped(value):
        return value
    return _decrypt(fernet, value)


def _api_key(username: str, add: Callable[[str, str], None]) -> None:
    from database import auth_db

    statement = select(auth_db.ApiKeys.api_key_encrypted).where(auth_db.ApiKeys.user_id == username)
    for row in _rows(auth_db.engine, statement):
        add("api_key", _decrypt(auth_db.fernet, row[0]))


def _broker_token(username: str, add: Callable[[str, str], None]) -> None:
    from database import auth_db

    model = auth_db.Auth
    statement = select(
        model.auth,
        model.feed_token,
        model.secret_api_key,
        model.aux_param1,
        model.aux_param2,
        model.aux_param3,
        model.aux_param4,
    ).where(model.name == username)
    for row in _rows(auth_db.engine, statement):
        # A pre-login setup writes a placeholder session in plain text.
        add("broker_token", _decrypt_or_plain(auth_db.fernet, row.auth))
        add("broker_token", _decrypt(auth_db.fernet, row.feed_token))
        add("broker_token", _decrypt_or_plain(auth_db.fernet, row.secret_api_key))
        for value in (row.aux_param1, row.aux_param2, row.aux_param3, row.aux_param4):
            add("broker_token", value or "")


def _unbound(broker: str, field: str, plain: str) -> str:
    from database import broker_keys_db

    prefix = broker_keys_db._bound_prefix(broker, field)
    if plain.startswith(prefix):
        return plain[len(prefix) :]
    # Bound to another broker or field (copied from another row): the broker
    # reader refuses it, but its plaintext is still the trader's secret.
    binding = prefix.split("|", 1)[0] + "|"
    if plain.startswith(binding) and plain.count("|") >= 3:
        return plain.split("|", 3)[3]
    return plain


def _broker_keys(add: Callable[[str, str], None]) -> None:
    from database import auth_db, broker_keys_db

    model = broker_keys_db.BrokerKey
    columns = [getattr(model, field) for field in _BROKER_FIELDS]
    for row in _optional_rows(broker_keys_db.engine, select(model.broker, *columns)):
        for field, value in zip(_BROKER_FIELDS, row[1:], strict=True):
            if value:
                add("broker_key", _unbound(row[0], field, _decrypt(auth_db.fernet, value)))

    for var in _BROKER_ENV:
        add("broker_key", os.getenv(var) or "")
    # After a broker switch the environment holds the saved broker's keys; the
    # .env broker's own are still the trader's secrets.
    from utils.broker_keys import env_file_values

    file_values = env_file_values()
    for field in _BROKER_FIELDS:
        add("broker_key", file_values.get(field) or "")


def _telegram(add: Callable[[str, str], None]) -> None:
    from database import telegram_db

    statement = select(telegram_db.BotConfig.token)
    for row in _optional_rows(telegram_db.engine, statement):
        # Saved before encryption: used as stored.
        add("telegram", _decrypt_or_plain(telegram_db.fernet, row[0]))


def _alert_channels(add: Callable[[str, str], None]) -> None:
    from database import alert_channels_db, auth_db

    statement = select(alert_channels_db.AlertChannelRow.webhook_url)
    for row in _optional_rows(alert_channels_db.engine, statement):
        add("alert_channel", _decrypt(auth_db.fernet, row[0]))


def account_credentials(username: str) -> Credentials:
    """Every credential the server holds for ``username``, read now.

    Raises:
        CredentialsUnavailable: A database error, or a stored value that does
            not decrypt. Nothing can be checked until the trader enters it
            again (a new API key, a new broker login).
    """
    found: dict[str, str] = {}

    def add(kind: str, value: str) -> None:
        if not value:
            return
        for part in str(value).split(SEPARATOR):
            if len(part) >= MIN_LENGTH and part not in found:
                found[part] = kind

    try:
        _api_key(username, add)
        _broker_keys(add)
        _broker_token(username, add)
        _telegram(add)
        _alert_channels(add)
    except _Unreadable:
        logger.debug("Chart sync: a saved credential does not decrypt")
        raise CredentialsUnavailable() from None
    except SQLAlchemyError as exc:
        logger.debug(f"Chart sync: the saved credentials could not be read ({type(exc).__name__})")
        raise CredentialsUnavailable() from None
    for var in _SERVER_ENV:
        add("server_secret", os.getenv(var) or "")
    return Credentials(tuple((kind, value) for value, kind in found.items()))
