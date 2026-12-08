"""The MCP connector rows (``ag_mcp_server``) and their header secrets.

Three kinds of row, named by ``source``:

* ``builtin``: a server of a maintainer module (NSE), on from the first run.
  The trader may switch it off and test it, nothing else.
* ``module``: a server of a reviewed vendor module, off until the trader
  switches it on. The trader may also save the module's one header value.
* ``custom``: a server the trader added. Saved off; it may be switched on only
  while its last test passed against the current address and headers.

Title, address and tools of a builtin or module row always come from its
module; the row keeps only what the trader chose.

Security invariants
-------------------

* A header value is write-only. It is stored Fernet-encrypted in ``ag_secret``
  as ``mcp:<key>:header:<Header-Name>`` and read back only by
  :func:`header_values`, for the request that sends it. Nothing here returns,
  logs or raises with a value in it.
* Any change to a custom row's address or headers, or to a module row's key,
  moves ``config_rev`` and so retires the test that passed before it. A test
  result is recorded only against the revision it started on.
* Deleting a row deletes every secret under its key, its OAuth sign-in
  included. Changing a custom row's address, or saving a header for it that
  signs in, forgets its sign-in.
"""

from __future__ import annotations

import ipaddress
import os
import posixpath
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit

from sqlalchemy import delete, insert, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm.attributes import flag_modified

from database import agent_db
from database.agent_vault import VaultUnavailable
from services.agent.mcp import modules as mcp_modules
from services.agent.mcp import tool_names as tool_rules
from services.agent.mcp.registry import (
    SOURCE_BUILTIN,
    SOURCE_CUSTOM,
    SOURCE_MODULE,
    is_credential_header,
    is_loopback_host,
)
from utils.logging import get_logger

logger = get_logger(__name__)

__all__ = [
    "KEY_PATTERN",
    "MAX_CUSTOM",
    "RESERVED_KEYS",
    "SOURCE_BUILTIN",
    "SOURCE_CUSTOM",
    "SOURCE_MODULE",
    "ConnectorChanged",
    "ConnectorRow",
    "SeedReport",
    "StoreError",
    "check_url",
    "create_custom",
    "delete_custom",
    "get_row",
    "header_states",
    "header_values",
    "is_loopback_host",
    "iso",
    "plan_seed",
    "read_rows",
    "record_test",
    "secret_name",
    "seed_connector_rows",
    "set_enabled",
    "set_module_header",
    "set_trusted_tools",
    "update_custom",
]

MAX_CUSTOM = 20
MAX_HEADERS = 10
MAX_HEADER_VALUE_CHARS = 4096
MAX_TITLE_CHARS = 80
MAX_DESCRIPTION_CHARS = 500
MAX_USE_FOR_CHARS = 300
MAX_URL_CHARS = 2048
MAX_TESTED_TOOLS = mcp_modules.MAX_TOOLS_PER_SERVER
MAX_TESTED_DESCRIPTION_CHARS = 1000
MAX_TEST_MESSAGE_CHARS = 500

KEY_PATTERN = re.compile(r"\A[a-z][a-z0-9_]{1,31}\Z")

#: Keys no custom connector may take: OpenAlgo's own MCP server and NSE's two.
#: Every loaded module server key is refused too, by :func:`_taken_keys`.
RESERVED_KEYS = frozenset({"openalgo", "nse_bhavcopy", "nse_cm_market"})

_SLUG = re.compile(r"\A[a-z][a-z0-9]{1,23}\Z")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_SECRET_QUERY_NAME = re.compile(
    r"(?i)\A(?:api[_-]?key|apikey|key|token|access[_-]?token|auth|secret|password)\Z"
)
_HEADER_SECRET = "header"


def _names_a_secret(query: str) -> bool:
    """Whether a query string carries a key-like parameter, by its decoded name."""
    return any(
        _SECRET_QUERY_NAME.match(name.strip())
        for name, _value in parse_qsl(query, keep_blank_values=True)
    )


class StoreError(Exception):
    """A refused change. ``str(exc)`` is a sentence for the trader.

    Attributes:
        status: The HTTP status a route answers with.
    """

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


class ConnectorChanged(StoreError):
    """The row is gone, or was edited after the caller read it."""


@dataclass(frozen=True)
class ConnectorRow:
    """One ``ag_mcp_server`` row as plain data, detached from the session."""

    key: str
    source: str
    module_slug: str | None
    title: str
    url: str
    description: str
    use_for: str
    enabled: bool
    header_names: tuple[str, ...]
    trusted_tools: tuple[str, ...]
    config_rev: int
    tested_rev: int | None
    last_test_ok: bool | None
    last_tested_at: datetime | None
    last_test_message: str | None
    last_test_tools: tuple[Mapping[str, Any], ...] = field(default=(), compare=False)

    @property
    def test_current(self) -> bool:
        """The last test passed against the address and headers saved now."""
        return self.last_test_ok is True and self.tested_rev == self.config_rev

    @property
    def tested_tool_names(self) -> tuple[str, ...]:
        """The tool names the last passing test listed."""
        return tuple(str(tool.get("name")) for tool in self.last_test_tools if tool.get("name"))


@dataclass(frozen=True)
class SeedReport:
    """What :func:`seed_connector_rows` changed.

    Attributes:
        added: Keys of rows added.
        removed: Keys of rows deleted with their secrets, because their module
            or server is gone.
    """

    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


def _strings(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(str(item) for item in value if isinstance(item, str) and item)


def _tools(value: Any) -> tuple[Mapping[str, Any], ...]:
    if not isinstance(value, list):
        return ()
    return tuple(dict(item) for item in value if isinstance(item, Mapping) and item.get("name"))


def _snapshot(model: agent_db.AgMcpServer) -> ConnectorRow:
    return ConnectorRow(
        key=model.key,
        source=model.source,
        module_slug=model.module_slug,
        title=model.title or "",
        url=model.url or "",
        description=model.description or "",
        use_for=model.use_for or "",
        enabled=bool(model.enabled),
        header_names=_strings(model.header_names),
        trusted_tools=_strings(model.trusted_tools),
        config_rev=int(model.config_rev or 0),
        tested_rev=model.tested_rev,
        last_test_ok=model.last_test_ok,
        last_tested_at=model.last_tested_at,
        last_test_message=model.last_test_message,
        last_test_tools=_tools(model.last_test_tools),
    )


def read_rows() -> list[ConnectorRow]:
    """Every connector row, oldest first.

    Raises:
        Exception: The table could not be read. The caller decides what an
            unreadable store means; nothing is swallowed here.
    """
    session = agent_db.db_session
    try:
        models = session.query(agent_db.AgMcpServer).order_by(agent_db.AgMcpServer.id).all()
        return [_snapshot(model) for model in models]
    except Exception:
        session.rollback()
        raise


def get_row(key: str) -> ConnectorRow | None:
    """One row by key, or None."""
    model = _model(key)
    return None if model is None else _snapshot(model)


def _model(key: str) -> agent_db.AgMcpServer | None:
    return agent_db.db_session.query(agent_db.AgMcpServer).filter_by(key=str(key)).first()


def secret_name(key: str, header: str) -> str:
    """The ``ag_secret`` name of one header value of one connector."""
    return f"{agent_db.SECRET_MCP_PREFIX}{key}:{_HEADER_SECRET}:{header}"


def _secret_prefix(key: str) -> str:
    return f"{agent_db.SECRET_MCP_PREFIX}{key}:"


def header_values(key: str, names: Sequence[str], *, revision: int | None = None) -> dict[str, str]:
    """The decrypted values to send, for the headers that have one.

    Only the MCP client calls this, once per operation. The values are never
    cached here.

    Args:
        key: The connector key.
        names: The header names the connector sends.
        revision: The ``config_rev`` the caller's address belongs to. When
            given, the values are returned only while the row is still at it.

    Returns:
        Header name to value. A header with no stored value is left out.

    Raises:
        ConnectorChanged: ``revision`` was given and the row is gone or has
            moved on.
    """
    values: dict[str, str] = {}
    for name in names:
        value = agent_db.get_secret(secret_name(key, name))
        if value:
            values[name] = value
    if revision is not None and _current_revision(key) != int(revision):
        raise ConnectorChanged("The connector was changed.", 409)
    return values


def _current_revision(key: str) -> int | None:
    """The row's ``config_rev`` as stored now, read past the session's identity map.

    Read after the values: an edit writes both in one commit, so a value read
    before it is caught by the revision read after it.
    """
    session = agent_db.db_session
    try:
        stored = (
            session.query(agent_db.AgMcpServer.config_rev)
            .filter(agent_db.AgMcpServer.key == str(key))
            .scalar()
        )
    except Exception:
        session.rollback()
        raise
    return None if stored is None else int(stored)


def header_states(key: str, names: Sequence[str]) -> list[dict[str, Any]]:
    """Each header's name, whether a value is saved, and its display-safe fingerprint.

    Args:
        key: The connector key.
        names: The header names to describe, in display order.

    Returns:
        ``[{name, set, fingerprint}]``. Never a value.
    """
    if not names:
        return []
    wanted = {secret_name(key, name): name for name in names}
    session = agent_db.db_session
    try:
        rows = (
            session.query(agent_db.AgSecret.name, agent_db.AgSecret.fingerprint)
            .filter(agent_db.AgSecret.name.in_(list(wanted)))
            .all()
        )
    except Exception:
        session.rollback()
        logger.exception("Could not read the MCP header fingerprints for %s", key)
        rows = []
    found = {wanted[row.name]: row.fingerprint for row in rows if row.name in wanted}
    return [
        {
            "name": name,
            "set": name in found,
            "fingerprint": (found.get(name) or None) if name in found else None,
        }
        for name in names
    ]


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def check_url(raw: Any) -> str:
    """A custom connector's address, checked before it is saved.

    https anywhere, or http to this computer only. No user name, password,
    key-like query parameter or fragment. The cloud metadata hosts are refused
    by the route, through the same guard as a model's base URL.

    Raises:
        StoreError: The address is refused.
    """
    url = raw.strip() if isinstance(raw, str) else ""
    if not url:
        raise StoreError("Enter the connector's address.")
    if len(url) > MAX_URL_CHARS:
        raise StoreError(f"The address may be at most {MAX_URL_CHARS} characters.")
    if any(ch.isspace() for ch in url) or _CONTROL.search(url):
        raise StoreError("The address must not contain spaces or control characters.")
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        raise StoreError("The address could not be read. Check it and try again.") from None
    scheme = parts.scheme.lower()
    if scheme not in ("https", "http"):
        raise StoreError("The address must start with https://.")
    if "@" in parts.netloc:
        raise StoreError("The address must not carry a user name or password.")
    if not host:
        raise StoreError("The address must name a host.")
    if scheme == "http" and not is_loopback_host(host):
        raise StoreError(
            "Use an https address. Plain http is allowed only for a server on this computer."
        )
    if parts.query and _names_a_secret(parts.query):
        raise StoreError("Put a key in a header, not in the address.")
    if parts.fragment or url.endswith("#"):
        raise StoreError("The address must not end with a # part.")
    if _is_this_apps_mcp(parts):
        raise StoreError(
            "That address is OpenAlgo's own MCP server. The agent already has OpenAlgo's "
            "tools, with your approval for orders; add a different server."
        )
    return url


_DEFAULT_PORTS = {"http": 80, "https": 443}


def _port(scheme: str, port: int | None) -> int | None:
    return port if port is not None else _DEFAULT_PORTS.get(scheme.lower())


def _on_this_computer(host: str) -> bool:
    if is_loopback_host(host):
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_unspecified
    except ValueError:
        return False


def _is_this_apps_mcp(parts: Any) -> bool:
    """Whether an address reaches this app's own ``/mcp`` endpoint.

    Security invariant: that endpoint offers OpenAlgo's order tools, so a
    connector pointed at it would let the agent trade outside the order
    tools' approval and RiskGuard. It is matched on this computer at the app's
    own port or a reverse proxy's default port, and at the addresses
    ``HOST_SERVER`` and ``MCP_LOOPBACK_URL`` name.
    """
    path = posixpath.normpath("/" + unquote(parts.path or "").lstrip("/")).lower()
    if path != "/mcp" and not path.startswith("/mcp/"):
        return False
    try:
        address = _host_and_port(parts)
    except ValueError:
        return False
    if _on_this_computer(address[0]):
        app_port = os.getenv("FLASK_PORT", "5000").strip()
        return address[1] in {80, 443} or str(address[1]) == app_port
    return address in _served_addresses()


def _host_and_port(parts: Any) -> tuple[str, int | None]:
    return (parts.hostname or "").lower().rstrip("."), _port(parts.scheme, parts.port)


def _served_addresses() -> set[tuple[str, int | None]]:
    served: set[tuple[str, int | None]] = set()
    for name in ("HOST_SERVER", "MCP_LOOPBACK_URL"):
        try:
            address = _host_and_port(urlsplit((os.getenv(name) or "").strip()))
        except ValueError:
            continue
        if address[0]:
            served.add(address)
    return served


def _line(raw: Any, label: str, limit: int, *, required: bool = False) -> str:
    text = raw if isinstance(raw, str) else ""
    text = " ".join(_CONTROL.sub(" ", text).split())
    if required and not text:
        raise StoreError(f"Enter a {label}.")
    if len(text) > limit:
        raise StoreError(f"The {label} may be at most {limit} characters.")
    return text


def _check_header_name(name: Any) -> str:
    if not isinstance(name, str) or not mcp_modules.is_plain_header_name(name):
        raise StoreError(
            "A header name may hold only letters, digits and '-', and must start with a letter."
        )
    if mcp_modules.is_reserved_header(name):
        raise StoreError(f"OpenAlgo sets the {name} header itself. Use a different header.")
    return name


def _check_header_value(name: str, value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise StoreError(f"Enter a value for the {name} header.")
    value = value.strip()
    if len(value) > MAX_HEADER_VALUE_CHARS:
        raise StoreError(
            f"The value of the {name} header may be at most {MAX_HEADER_VALUE_CHARS} characters."
        )
    if any(not 32 <= ord(ch) < 127 for ch in value):
        raise StoreError(
            f"The value of the {name} header may hold only printable characters, with no "
            "line breaks."
        )
    return value


def _check_headers(raw: Any, *, saved: Sequence[str] = ()) -> dict[str, str | None]:
    """Validate a header map. A value of None means "keep the saved one".

    Raises:
        StoreError: A name or value is refused.
    """
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise StoreError("Headers must be a map of header name to value.")
    if len(raw) > MAX_HEADERS:
        raise StoreError(f"A connector may send at most {MAX_HEADERS} headers.")
    saved_lower = {name.lower() for name in saved}
    seen: set[str] = set()
    checked: dict[str, str | None] = {}
    for name, value in raw.items():
        name = _check_header_name(name)
        if name.lower() in seen:
            raise StoreError(f"The {name} header is listed twice.")
        seen.add(name.lower())
        if value is True:
            if name.lower() not in saved_lower:
                raise StoreError(f"The {name} header has no saved value to keep. Enter one.")
            checked[name] = None
        else:
            checked[name] = _check_header_value(name, value)
    return checked


def _taken_keys() -> frozenset[str]:
    return RESERVED_KEYS | mcp_modules.module_server_keys()


def _check_key(raw: Any) -> str:
    key = raw.strip() if isinstance(raw, str) else ""
    if not KEY_PATTERN.match(key):
        raise StoreError(
            "The name the agent uses must be 2 to 32 lower-case letters, digits or "
            "underscores, starting with a letter."
        )
    if key in _taken_keys():
        raise StoreError(f"{key} is reserved for a connector that ships with OpenAlgo.", 409)
    return key


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------


def _changed() -> None:
    """Drop the registry's cached connectors. Called after every commit."""
    from services.agent.mcp import registry

    registry.invalidate()


def _put_secret(session: Any, name: str, value: str) -> None:
    """Stage one secret, leaving the row alone when the plaintext is unchanged."""
    row = session.query(agent_db.AgSecret).filter_by(name=name).first()
    if row is not None and agent_db.same_secret(name, row.ciphertext, value):
        return
    try:
        ciphertext = agent_db.seal_secret(name, value)
    except VaultUnavailable:
        session.rollback()
        raise StoreError(agent_db.VAULT_DOWN, 503) from None
    if row is None:
        session.add(
            agent_db.AgSecret(
                name=name, ciphertext=ciphertext, fingerprint=agent_db.fingerprint(value)
            )
        )
    else:
        row.ciphertext = ciphertext
        row.fingerprint = agent_db.fingerprint(value)
        row.last_used_at = None


def _drop_secrets(session: Any, names: Sequence[str]) -> None:
    if names:
        session.query(agent_db.AgSecret).filter(agent_db.AgSecret.name.in_(list(names))).delete(
            synchronize_session=False
        )


def _drop_all_secrets(session: Any, key: str) -> None:
    session.query(agent_db.AgSecret).filter(
        agent_db.AgSecret.name.startswith(_secret_prefix(key), autoescape=True)
    ).delete(synchronize_session=False)


def _forget_sign_in(key: str) -> None:
    """Stage the deletion of connector ``key``'s OAuth sign-in, cancelling one in flight first."""
    from services.agent.mcp import oauth, oauth_store

    oauth.forget(key)
    session = agent_db.db_session
    held = session.query(agent_db.AgSecret.name).filter(
        agent_db.AgSecret.name.startswith(oauth_store.row_prefix(key), autoescape=True)
    )
    _drop_secrets(session, [name for (name,) in held.all()])


def _commit(action: str, key: str) -> None:
    session = agent_db.db_session
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise StoreError(f"A connector called {key} already exists.", 409) from None
    except SQLAlchemyError as exc:
        session.rollback()
        logger.error("Could not %s MCP connector %s: %s", action, key, type(exc).__name__)
        raise StoreError("OpenAlgo could not save the connector. Try again.", 500) from None
    agent_db.hold_secrets_for_masking()


def _require(key: str) -> agent_db.AgMcpServer:
    model = _model(key)
    if model is None:
        raise StoreError("That connector is not there any more.", 404)
    return model


def _require_custom(key: str, verb: str) -> agent_db.AgMcpServer:
    model = _require(key)
    if model.source != SOURCE_CUSTOM:
        raise StoreError(
            f"This connector is part of OpenAlgo, so it cannot be {verb}. You can switch it off.",
            409,
        )
    return model


def _clear_test(model: agent_db.AgMcpServer) -> None:
    """Retire the row's test and switch it off, written whatever this session last read.

    ``config_rev`` moves in SQL and ``enabled`` is always written, so a switch
    or a test another request committed since this row was read cannot
    survive the edit.
    """
    model.config_rev = agent_db.AgMcpServer.config_rev + 1
    model.tested_rev = None
    model.last_test_ok = None
    model.last_tested_at = None
    model.last_test_message = None
    for name in ("tested_rev", "last_test_ok"):
        flag_modified(model, name)


def _switch_off(model: agent_db.AgMcpServer) -> None:
    model.enabled = False
    flag_modified(model, "enabled")


def _compare_and_set(
    key: str, rev: int, values: Mapping[str, Any], *, action: str, tested: bool = False
) -> bool:
    """Write ``values`` to a row only while its ``config_rev`` is still ``rev``.

    Security invariant: the check is part of the one UPDATE, so an edit, a
    new key or a test committed between the caller's read and this write
    makes it write nothing. With ``tested`` the row must also hold a passing
    test of its current revision.

    Returns:
        True when the row was written.

    Raises:
        StoreError: The database refused the write (500).
    """
    table = agent_db.AgMcpServer
    session = agent_db.db_session
    query = session.query(table).filter(table.key == key, table.config_rev == int(rev))
    if tested:
        query = query.filter(table.last_test_ok.is_(True), table.tested_rev == table.config_rev)
    # SQLAlchemy 2.0 types Query.update(values) as an invariant Dict that dict[str, Any] fails.
    changes: dict[Any, Any] = {**values, "updated_at": agent_db.utcnow()}
    try:
        updated = query.update(changes, synchronize_session=False)
    except SQLAlchemyError as exc:
        session.rollback()
        logger.error("Could not %s MCP connector %s: %s", action, key, type(exc).__name__)
        raise StoreError("OpenAlgo could not save the connector. Try again.", 500) from None
    _commit(action, key)
    if updated:
        _changed()
    return bool(updated)


def create_custom(
    *,
    key: Any,
    title: Any,
    url: Any,
    description: Any = "",
    use_for: Any = "",
    headers: Any = None,
) -> ConnectorRow:
    """Add a custom connector, switched off and untested.

    Raises:
        StoreError: Any field is refused, the key is taken, or the limit of
            :data:`MAX_CUSTOM` connectors is reached.
    """
    key = _check_key(key)
    checked_url = check_url(url)
    clean_title = _line(title, "title", MAX_TITLE_CHARS, required=True)
    clean_description = _line(description, "description", MAX_DESCRIPTION_CHARS)
    clean_use_for = _line(use_for, "note on when to use it", MAX_USE_FOR_CHARS)
    checked_headers = _check_headers(headers)
    if any(value is None for value in checked_headers.values()):
        raise StoreError("A new connector has no saved header value to keep. Enter each one.")

    session = agent_db.db_session
    if _model(key) is not None:
        raise StoreError(f"A connector called {key} already exists.", 409)
    custom = (
        session.query(agent_db.AgMcpServer)
        .filter(agent_db.AgMcpServer.source == SOURCE_CUSTOM)
        .count()
    )
    if custom >= MAX_CUSTOM:
        raise StoreError(f"OpenAlgo keeps at most {MAX_CUSTOM} connectors you add.", 409)

    now = agent_db.utcnow()
    session.add(
        agent_db.AgMcpServer(
            key=key,
            source=SOURCE_CUSTOM,
            title=clean_title,
            url=checked_url,
            description=clean_description,
            use_for=clean_use_for,
            enabled=False,
            header_names=list(checked_headers),
            trusted_tools=[],
            config_rev=0,
            created_at=now,
            updated_at=now,
        )
    )
    try:
        for name, value in checked_headers.items():
            _put_secret(session, secret_name(key, name), value or "")
    except StoreError:
        session.rollback()
        raise
    _commit("add", key)
    _changed()
    return _snapshot(_require(key))


def update_custom(
    key: str,
    *,
    title: Any,
    url: Any,
    description: Any = "",
    use_for: Any = "",
    headers: Any = None,
) -> ConnectorRow:
    """Edit a custom connector. It is switched off and has to pass a test again.

    Args:
        key: The connector key, which never changes.
        title: The new title.
        url: The new address.
        description: The new description.
        use_for: The new note on when the agent should use it.
        headers: Header name to a new value, or ``True`` to keep the saved
            one. A saved header left out is deleted with its value.

    Raises:
        StoreError: The row is missing (404), not custom (409), or a field is
            refused.
    """
    model = _require_custom(str(key), "edited")
    checked_url = check_url(url)
    clean_title = _line(title, "title", MAX_TITLE_CHARS, required=True)
    clean_description = _line(description, "description", MAX_DESCRIPTION_CHARS)
    clean_use_for = _line(use_for, "note on when to use it", MAX_USE_FOR_CHARS)
    saved = _strings(model.header_names)
    checked_headers = _check_headers(headers, saved=saved)
    if checked_url != (model.url or "") or any(
        is_credential_header(name) for name in checked_headers
    ):
        _forget_sign_in(model.key)

    session = agent_db.db_session
    kept_lower = {name.lower() for name in checked_headers}
    _drop_secrets(
        session,
        [secret_name(model.key, name) for name in saved if name.lower() not in kept_lower],
    )
    saved_by_lower = {name.lower(): name for name in saved}
    names: list[str] = []
    try:
        for name, value in checked_headers.items():
            if value is None:
                names.append(saved_by_lower[name.lower()])
                continue
            previous = saved_by_lower.get(name.lower())
            if previous is not None and previous != name:
                _drop_secrets(session, [secret_name(model.key, previous)])
            _put_secret(session, secret_name(model.key, name), value)
            names.append(name)
    except StoreError:
        session.rollback()
        raise

    if checked_url != (model.url or ""):
        model.trusted_tools = []
        model.last_test_tools = []
        flag_modified(model, "trusted_tools")
        flag_modified(model, "last_test_tools")
    model.title = clean_title
    model.url = checked_url
    model.description = clean_description
    model.use_for = clean_use_for
    model.header_names = names
    _switch_off(model)
    _clear_test(model)
    _commit("edit", model.key)
    _changed()
    return _snapshot(_require(model.key))


def delete_custom(key: str) -> None:
    """Delete a custom connector and every secret saved under its key.

    Raises:
        StoreError: The row is missing (404) or not custom (409).
    """
    model = _require_custom(str(key), "deleted")
    session = agent_db.db_session
    connector_key = model.key
    from services.agent.mcp import oauth

    oauth.forget(connector_key)
    session.delete(model)
    _drop_all_secrets(session, connector_key)
    _commit("delete", connector_key)
    _changed()
    from services.agent.mcp import client as mcp_client

    mcp_client.forget_client(connector_key)


def set_enabled(key: str, enabled: bool) -> ConnectorRow:
    """Switch a connector on or off.

    A builtin row switches freely. A module or custom row switches on only
    while its last test passed against what is saved now.

    Raises:
        StoreError: The row is missing (404), or switching on is refused (409).
    """
    model = _require(str(key))
    connector_key = model.key
    if not enabled:
        if model.enabled:
            _switch_off(model)
            _commit("switch", connector_key)
            _changed()
        return _snapshot(_require(connector_key))
    name = model.title or connector_key
    builtin = model.source == SOURCE_BUILTIN
    if not builtin and not _snapshot(model).test_current:
        raise StoreError(f"Test {name} and see it pass before switching it on.", 409)
    if not model.enabled and not _compare_and_set(
        connector_key,
        int(model.config_rev or 0),
        {"enabled": True},
        action="switch",
        tested=not builtin,
    ):
        raise StoreError(
            f"{name} was changed while it was being switched on. Test it again, then switch it on.",
            409,
        )
    return _snapshot(_require(connector_key))


def set_trusted_tools(key: str, tools: Any) -> ConnectorRow:
    """Replace the tools of a custom connector that run without approval.

    Raises:
        StoreError: The row is missing (404), not custom (409), or a tool is
            not one its last test listed.
    """
    model = _require(str(key))
    if model.source != SOURCE_CUSTOM:
        raise StoreError(
            "Which of this connector's tools run without asking comes from its reviewed "
            "manifest, so it cannot be changed here.",
            409,
        )
    if not isinstance(tools, list) or not all(isinstance(tool, str) for tool in tools):
        raise StoreError("Trusted tools must be a list of tool names.")
    trading = sorted({tool for tool in tools if tool_rules.is_trading_action(tool)})
    if trading:
        raise StoreError(
            f"{trading[0][:64]} looks like an order or money action. Orders go only through "
            "OpenAlgo's own order tools, so a connector's tool of that kind is never offered.",
            409,
        )
    known = set(_snapshot(model).tested_tool_names)
    unknown = sorted({tool for tool in tools if tool not in known})
    if unknown:
        raise StoreError(
            f"{unknown[0][:64]} is not a tool the last test listed. Test the connector again."
        )
    connector_key = model.key
    if not _compare_and_set(
        connector_key,
        int(model.config_rev or 0),
        {"trusted_tools": sorted(set(tools))},
        action="trust",
    ):
        raise StoreError(
            "This connector was changed meanwhile. Test it again, then tick its tools.", 409
        )
    return _snapshot(_require(connector_key))


def set_module_header(key: str, value: str | None) -> ConnectorRow:
    """Save or remove the trader's key for a module connector.

    Either way the passing test is retired. Removing the key also switches the
    connector off.

    Args:
        key: The module connector key.
        value: The value to send, or None to remove it.

    Raises:
        StoreError: The row is missing (404), not a module that takes a key
            (409), or the value is refused.
    """
    model = _require(str(key))
    found = mcp_modules.module_server(model.key) if model.source == SOURCE_MODULE else None
    server = found[1] if found else None
    if server is None or server.auth.kind != mcp_modules.AUTH_HEADER:
        raise StoreError("This connector does not take a key.", 409)
    header = server.auth.header_name
    session = agent_db.db_session
    if value is None:
        _drop_all_secrets(session, model.key)
        _switch_off(model)
    else:
        _put_secret(session, secret_name(model.key, header), _check_header_value(header, value))
    model.header_names = [header]
    _clear_test(model)
    _commit("save the key of", model.key)
    _changed()
    return _snapshot(_require(model.key))


def record_test(
    key: str,
    *,
    rev: int,
    ok: bool,
    message: str,
    tools: Sequence[Mapping[str, Any]] = (),
) -> ConnectorRow | None:
    """Record a connection test, if nothing was saved since it started.

    Args:
        key: The connector key.
        rev: ``config_rev`` as read before the test started.
        ok: Whether the server initialised and listed its tools.
        message: The sentence for the trader, already free of any header value.
        tools: ``[{name, description, read_only_hint}]`` from a passing test.

    Returns:
        The row as recorded, or None when the row is gone or changed since
        the test began, in which case nothing is written.
    """
    values: dict[str, Any] = {
        "tested_rev": int(rev),
        "last_test_ok": bool(ok),
        "last_tested_at": agent_db.utcnow(),
        "last_test_message": str(message or "")[:MAX_TEST_MESSAGE_CHARS] or None,
    }
    if ok:
        values["last_test_tools"] = [
            {
                "name": str(tool.get("name"))[:128],
                "description": str(tool.get("description") or "")[:MAX_TESTED_DESCRIPTION_CHARS],
                "read_only_hint": tool.get("read_only_hint")
                if isinstance(tool.get("read_only_hint"), bool)
                else None,
            }
            for tool in list(tools)[:MAX_TESTED_TOOLS]
            if tool.get("name")
        ]
    try:
        written = _compare_and_set(str(key), int(rev), values, action="record the test of")
    except StoreError:
        return None
    return get_row(str(key)) if written else None


# ---------------------------------------------------------------------------
# Seeding
# ---------------------------------------------------------------------------


def _wanted_rows(modules: Sequence[mcp_modules.ConnectorModule]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for module in modules:
        builtin = module.slug in mcp_modules.DEFAULT_ON_SLUGS
        for server in module.servers:
            rows.append(
                {
                    "key": server.key,
                    "source": SOURCE_BUILTIN if builtin else SOURCE_MODULE,
                    "module_slug": module.slug,
                    "enabled": bool(builtin and module.default_enabled),
                    "header_names": (
                        [server.auth.header_name]
                        if server.auth.kind == mcp_modules.AUTH_HEADER
                        else []
                    ),
                }
            )
    return rows


def _gone(
    row: Any,
    modules: Sequence[mcp_modules.ConnectorModule],
    folder_exists: Callable[[str], bool],
) -> bool:
    """Whether a builtin or module row's module, or its server, has been removed.

    A module that is still on disk but failed validation keeps its row, so a
    broken release does not cost the trader a saved key.
    """
    if row.source not in (SOURCE_BUILTIN, SOURCE_MODULE):
        return False
    slug = row.module_slug or ""
    if not _SLUG.match(slug):
        return False
    module = next((item for item in modules if item.slug == slug), None)
    if module is not None:
        return module.server(row.key) is None
    return not folder_exists(slug)


def plan_seed(
    existing: Sequence[Any],
    modules: Sequence[mcp_modules.ConnectorModule],
    *,
    modules_dir: Path | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """The rows to add and the keys to remove, without changing anything.

    Args:
        existing: Rows with ``key``, ``source`` and ``module_slug``.
        modules: The loaded modules.
        modules_dir: Where module folders live. Defaults to the shipped one.

    Returns:
        ``(rows to add, keys to remove)``.
    """
    base = mcp_modules.MODULES_DIR if modules_dir is None else Path(modules_dir)
    present = {row.key for row in existing}
    to_add = [row for row in _wanted_rows(modules) if row["key"] not in present]
    folders = _module_folders(base)
    if folders is None:
        return to_add, []
    to_remove = [row.key for row in existing if _gone(row, modules, folders.__contains__)]
    return to_add, to_remove


def _module_folders(base: Path) -> frozenset[str] | None:
    """The folder names under ``base``; empty when it does not exist, None when unreadable.

    A row is removed only on proof that its module's folder is gone, so a
    folder that cannot be listed removes nothing.
    """
    try:
        with os.scandir(base) as entries:
            return frozenset(entry.name for entry in entries if entry.is_dir())
    except FileNotFoundError:
        return frozenset()
    except OSError:
        logger.warning("The connector modules folder could not be listed; no row is removed")
        return None


def seed_connector_rows(
    engine: Any,
    modules: Sequence[mcp_modules.ConnectorModule] | None = None,
    *,
    modules_dir: Path | None = None,
) -> SeedReport:
    """Add a row for every module server that has none; remove rows of removed modules.

    Runs from ``agent_db.init_db`` at startup and from
    ``upgrade/migrate_agent_mcp_connectors.py``, so whichever runs first adds
    the rows and the other finds nothing to do. A row is only ever added, never
    reset: a trader who switched NSE off keeps it off.

    Args:
        engine: An engine on the database holding ``ag_mcp_server``.
        modules: The modules to seed from. Defaults to the loaded modules.
        modules_dir: Where module folders live, for telling a removed module
            from one that failed validation.

    Returns:
        A :class:`SeedReport`.
    """
    if modules is None:
        modules = mcp_modules.loaded_modules()
    table = agent_db.AgMcpServer.__table__
    secrets = agent_db.AgSecret.__table__
    with engine.connect() as connection:
        existing = connection.execute(
            select(table.c.key, table.c.source, table.c.module_slug)
        ).all()
    to_add, to_remove = plan_seed(existing, modules, modules_dir=modules_dir)

    added: list[str] = []
    for row in to_add:
        now = agent_db.utcnow()
        try:
            with engine.begin() as connection:
                connection.execute(
                    insert(table).values(
                        **row,
                        trusted_tools=[],
                        config_rev=0,
                        created_at=now,
                        updated_at=now,
                    )
                )
            added.append(row["key"])
        except IntegrityError:
            logger.debug("MCP connector row %s was added by another process", row["key"])

    removed: list[str] = []
    for key in to_remove:
        with engine.begin() as connection:
            connection.execute(delete(table).where(table.c.key == key))
            connection.execute(
                delete(secrets).where(
                    secrets.c.name.startswith(_secret_prefix(key), autoescape=True)
                )
            )
        removed.append(key)

    if added:
        logger.info("Added MCP connector rows: %s", ", ".join(added))
    if removed:
        logger.info("Removed MCP connector rows of removed modules: %s", ", ".join(removed))
    if added or removed:
        try:
            _changed()
        except Exception:
            logger.exception("Could not refresh the MCP connector registry after seeding")
    return SeedReport(added=tuple(added), removed=tuple(removed))


def iso(value: datetime | None) -> str | None:
    """A stored naive-UTC timestamp as an explicit UTC ISO string."""
    return None if value is None else value.replace(tzinfo=UTC).isoformat()
