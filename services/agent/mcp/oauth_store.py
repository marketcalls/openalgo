"""Where a connector's OAuth sign-in is kept: sealed rows in ``ag_secret``.

Rows, all under the connector's own ``mcp:<key>:`` prefix, so deleting the
connector deletes them:

* ``mcp:<key>:oauth``: the record without its secrets (address, state,
  issuer, client id, endpoints, expiry), as JSON.
* ``mcp:<key>:oauth:access`` and ``mcp:<key>:oauth:refresh``: the tokens.
* ``mcp:<key>:oauth:client_secret``: a secret the server issued when it
  registered OpenAlgo, or the secret of the trader's own OAuth client.
* ``mcp:<key>:oauth:spent``: the SHA-256 of a refresh token already sent.

Security invariants
-------------------

* Every row is sealed by ``database.agent_vault``, as a header value is, and
  each token is its own row so the mask on tool results and logs holds it.
* A record is read only for the address it was made for, so a token never
  goes to a connector's new address.
* Nothing here logs or raises with a value in it.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from database import agent_db
from database.agent_vault import SecretUnreadable, VaultUnavailable
from utils.logging import get_logger

logger = get_logger(__name__)

__all__ = [
    "CLIENT_CREDENTIALS",
    "ENDED_REASONS",
    "NEEDS_SIGN_IN",
    "SIGNED_IN",
    "Record",
    "StoreUnavailable",
    "Tokens",
    "clear_spent",
    "delete",
    "is_spent",
    "load",
    "mark_spent",
    "put",
    "row_prefix",
]

SIGNED_IN = "signed-in"
NEEDS_SIGN_IN = "needs-sign-in"
_STATES = frozenset({SIGNED_IN, NEEDS_SIGN_IN})
_TOKEN_AUTH = frozenset({"client_secret_basic", "client_secret_post"})
#: The record holds access OpenAlgo got with the trader's client ID and secret
#: (RFC 6749 section 4.4), renewed with them, not with a refresh token.
CLIENT_CREDENTIALS = "client_credentials"

#: Why a sign-in stopped working: the server refused to renew it, it could not
#: be renewed (no refresh token, or one already spent), or the server refused
#: a token it had just issued.
ENDED_REASONS = frozenset({"renewal_refused", "no_renewal", "token_refused"})
_MAX_TEXT = 4096


class StoreUnavailable(Exception):
    """The sign-in could not be read or saved now. Nothing was changed."""


@dataclass(frozen=True)
class Tokens:
    """A sign-in's tokens. ``expires_at`` is epoch seconds, or None when the server gave no lifetime."""

    access: str = field(repr=False)
    refresh: str | None = field(default=None, repr=False)
    expires_at: float | None = None
    scope: str | None = None


@dataclass(frozen=True)
class Record:
    """One connector's sign-in.

    Attributes:
        url: The connector address it belongs to.
        state: :data:`SIGNED_IN` or :data:`NEEDS_SIGN_IN`.
        client_secret: A secret the server issued at registration, or the
            secret of the trader's own client.
        token_auth: ``client_secret_basic`` or ``client_secret_post``; None
            for a public client.
        own_client: The client is one the trader created at the service, so
            a new sign-in uses it again instead of registering.
        metadata_document: The client ID is the address of OpenAlgo's
            published client ID metadata document, so a new sign-in uses it
            again instead of registering.
        grant: :data:`CLIENT_CREDENTIALS` for access OpenAlgo got with the
            trader's client ID and secret; None for a browser sign-in.
        ended_at: Epoch seconds when a sign-in OpenAlgo held stopped working;
            None otherwise. Not a secret.
        ended_reason: Why, as a short code (:data:`ENDED_REASONS`).
    """

    url: str
    state: str
    issuer: str | None = None
    client_id: str | None = None
    client_secret: str | None = field(default=None, repr=False)
    token_auth: str | None = None
    redirect_uri: str | None = None
    token_endpoint: str | None = None
    revocation_endpoint: str | None = None
    tokens: Tokens | None = None
    own_client: bool = False
    metadata_document: bool = False
    grant: str | None = None
    ended_at: float | None = None
    ended_reason: str | None = None


def row_prefix(key: str) -> str:
    """The name every sign-in row of connector ``key`` starts with."""
    return f"{agent_db.SECRET_MCP_PREFIX}{key}:oauth"


def _meta_name(key: str) -> str:
    return row_prefix(key)


def _access_name(key: str) -> str:
    return f"{row_prefix(key)}:access"


def _refresh_name(key: str) -> str:
    return f"{row_prefix(key)}:refresh"


def _client_secret_name(key: str) -> str:
    return f"{row_prefix(key)}:client_secret"


def _spent_name(key: str) -> str:
    return f"{row_prefix(key)}:spent"


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and 0 < len(value) <= _MAX_TEXT else None


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _open(name: str, stored: str | None) -> str | None:
    if not stored:
        return None
    try:
        return agent_db.open_secret(name, stored)
    except SecretUnreadable as exc:
        if exc.reason == "unavailable":
            raise StoreUnavailable("the key store did not answer") from None
        logger.warning("MCP sign-in row %s does not open on this install (%s)", name, exc.reason)
        return None
    except VaultUnavailable:
        raise StoreUnavailable("the key store did not answer") from None


def _rows(names: list[str]) -> dict[str, str]:
    session = agent_db.db_session
    try:
        rows = (
            session.query(agent_db.AgSecret.name, agent_db.AgSecret.ciphertext)
            .filter(agent_db.AgSecret.name.in_(names))
            .all()
        )
    except SQLAlchemyError as exc:
        session.rollback()
        logger.error("Could not read an MCP sign-in: %s", type(exc).__name__)
        raise StoreUnavailable("the sign-in could not be read") from None
    return {row.name: row.ciphertext for row in rows}


def load(key: str, url: str) -> Record | None:
    """The sign-in kept for connector ``key`` at ``url``, or None.

    Raises:
        StoreUnavailable: The rows could not be read or opened now.
    """
    names = [_meta_name(key), _access_name(key), _refresh_name(key), _client_secret_name(key)]
    stored = _rows(names)
    meta_text = _open(names[0], stored.get(names[0]))
    if not meta_text:
        return None
    try:
        meta = json.loads(meta_text)
    except ValueError:
        return None
    if not isinstance(meta, dict) or meta.get("url") != url or meta.get("state") not in _STATES:
        return None
    access = _open(names[1], stored.get(names[1]))
    tokens = None
    if access:
        tokens = Tokens(
            access=access,
            refresh=_open(names[2], stored.get(names[2])),
            expires_at=_number(meta.get("expires_at")),
            scope=_text(meta.get("scope")),
        )
    token_auth = meta.get("token_auth")
    return Record(
        url=url,
        state=str(meta["state"]),
        issuer=_text(meta.get("issuer")),
        client_id=_text(meta.get("client_id")),
        client_secret=_open(names[3], stored.get(names[3])),
        token_auth=token_auth if token_auth in _TOKEN_AUTH else None,
        redirect_uri=_text(meta.get("redirect_uri")),
        token_endpoint=_text(meta.get("token_endpoint")),
        revocation_endpoint=_text(meta.get("revocation_endpoint")),
        tokens=tokens,
        own_client=meta.get("own_client") is True,
        metadata_document=meta.get("metadata_document") is True,
        grant=CLIENT_CREDENTIALS if meta.get("grant") == CLIENT_CREDENTIALS else None,
        ended_at=_number(meta.get("ended_at")),
        ended_reason=reason if (reason := meta.get("ended_reason")) in ENDED_REASONS else None,
    )


def _stage(session: Any, name: str, value: str | None) -> None:
    row = session.query(agent_db.AgSecret).filter_by(name=name).first()
    if value is None:
        if row is not None:
            session.delete(row)
        return
    try:
        ciphertext = agent_db.seal_secret(name, value)
    except VaultUnavailable:
        session.rollback()
        raise StoreUnavailable("the key store did not answer") from None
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


def _commit(what: str, key: str) -> None:
    session = agent_db.db_session
    try:
        session.commit()
    except SQLAlchemyError as exc:
        session.rollback()
        logger.error("Could not %s the MCP sign-in of %s: %s", what, key, type(exc).__name__)
        raise StoreUnavailable("the sign-in could not be saved") from None
    agent_db.hold_secrets_for_masking()


def put(key: str, record: Record, *, fresh: bool = False) -> None:
    """Save ``record`` as connector ``key``'s sign-in, replacing what was there.

    Args:
        key: The connector key.
        record: The sign-in.
        fresh: A new sign-in: forget the refresh token marked as spent.

    Raises:
        StoreUnavailable: Nothing was saved.
    """
    tokens = record.tokens
    meta: dict[str, Any] = {
        "url": record.url,
        "state": record.state,
        "issuer": record.issuer,
        "client_id": record.client_id,
        "token_auth": record.token_auth,
        "redirect_uri": record.redirect_uri,
        "token_endpoint": record.token_endpoint,
        "revocation_endpoint": record.revocation_endpoint,
        "expires_at": tokens.expires_at if tokens else None,
        "scope": tokens.scope if tokens else None,
        "own_client": True if record.own_client else None,
        "metadata_document": True if record.metadata_document else None,
        "grant": record.grant if record.grant == CLIENT_CREDENTIALS else None,
        "ended_at": record.ended_at,
        "ended_reason": record.ended_reason,
    }
    session = agent_db.db_session
    try:
        _stage(
            session, _meta_name(key), json.dumps({k: v for k, v in meta.items() if v is not None})
        )
        _stage(session, _access_name(key), tokens.access if tokens else None)
        _stage(session, _refresh_name(key), tokens.refresh if tokens else None)
        _stage(session, _client_secret_name(key), record.client_secret)
        if fresh:
            _stage(session, _spent_name(key), None)
    except SQLAlchemyError as exc:
        session.rollback()
        logger.error("Could not save the MCP sign-in of %s: %s", key, type(exc).__name__)
        raise StoreUnavailable("the sign-in could not be saved") from None
    _commit("save", key)


def delete(key: str) -> None:
    """Forget every sign-in row of connector ``key``.

    Raises:
        StoreUnavailable: Nothing was deleted.
    """
    session = agent_db.db_session
    try:
        session.query(agent_db.AgSecret).filter(
            agent_db.AgSecret.name.startswith(row_prefix(key), autoescape=True)
        ).delete(synchronize_session=False)
    except SQLAlchemyError as exc:
        session.rollback()
        logger.error("Could not forget the MCP sign-in of %s: %s", key, type(exc).__name__)
        raise StoreUnavailable("the sign-in could not be forgotten") from None
    _commit("forget", key)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def is_spent(key: str, token: str) -> bool:
    """Whether ``token`` is the refresh token already sent for connector ``key``.

    Raises:
        StoreUnavailable: The mark could not be read.
    """
    name = _spent_name(key)
    return _open(name, _rows([name]).get(name)) == _digest(token)


def mark_spent(key: str, token: str) -> None:
    """Remember that ``token`` was sent, before its answer arrives.

    Raises:
        StoreUnavailable: Nothing was saved.
    """
    session = agent_db.db_session
    try:
        _stage(session, _spent_name(key), _digest(token))
    except SQLAlchemyError as exc:
        session.rollback()
        logger.error("Could not mark a refresh of %s: %s", key, type(exc).__name__)
        raise StoreUnavailable("the sign-in could not be saved") from None
    _commit("mark a refresh of", key)


def clear_spent(key: str, token: str) -> None:
    """Forget the mark, if it is ``token``'s: the server answered and did not spend it.

    Raises:
        StoreUnavailable: Nothing was changed.
    """
    if not is_spent(key, token):
        return
    session = agent_db.db_session
    try:
        _stage(session, _spent_name(key), None)
    except SQLAlchemyError as exc:
        session.rollback()
        logger.error("Could not clear a refresh mark of %s: %s", key, type(exc).__name__)
        raise StoreUnavailable("the sign-in could not be saved") from None
    _commit("clear a refresh mark of", key)
