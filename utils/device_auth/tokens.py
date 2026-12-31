"""Device access tokens, and which signing keys the verifiers trust.

Device access tokens are RS256 JWTs signed with Remote MCP's active key pair
(``utils.oauth_keys``), the one that already exists on an install that runs
Remote MCP and is created on first use otherwise. ``utils/oauth_tokens.py`` and
``utils/oauth_keys.py`` are not changed: a device token says ``typ: at+jwt``,
``iss: urn:openalgo:device-auth`` and ``aud: urn:openalgo:api``, an MCP token
says ``typ: JWT`` and ``aud: <MCP_PUBLIC_URL>/mcp``, and each verifier requires
its own, so neither is accepted where the other is.

**Key trust (I-7).** The device verifier (the /api/v1 gate and the WebSocket
proxy) does not trust a row of ``oauth_signing_keys`` because it is in the
database. A row is trusted only when its ``private_path`` resolves inside the
keys directory and the public half of the PEM there equals the row's
``public_jwk``; the key the verifier then uses is the one derived from the
file. A database-only writer cannot plant a key, because it cannot write the
file. MCP's own verifier keeps reading ``public_jwks()`` exactly as before.

The trusted set is cached per process for 60 s and reloaded at most every 10 s
when a token names an unknown ``kid``; the public key derived from each file is
cached per ``(kid, path, mtime)``. The signature is checked first, before any
claim, and before the caller reads anything else from the database.
"""

from __future__ import annotations

import json
import secrets
import time
from datetime import datetime, timedelta
from pathlib import Path

from joserfc import jws, jwt
from joserfc.errors import BadSignatureError, JoseError
from joserfc.jwk import KeySet, RSAKey
from sqlalchemy import or_
from sqlalchemy.orm import Session

from database import oauth_db
from utils import oauth_keys, real_threading
from utils.logging import get_logger

logger = get_logger(__name__)

DEVICE_ISSUER = "urn:openalgo:device-auth"
DEVICE_AUDIENCE = "urn:openalgo:api"
DEVICE_TOKEN_TYPE = "at+jwt"
ACCESS_TTL = 900
LEEWAY = 30

#: How long a demoted key stays trusted: Remote MCP's JWKS overlap window.
KEY_OVERLAP_SECONDS = 3600
#: How long the trusted set is kept before it is read again.
KEY_CACHE_SECONDS = 60
#: The shortest gap between two reloads caused by an unknown ``kid``.
UNKNOWN_KID_RELOAD_SECONDS = 10
#: A longer string is not a token this server issued.
MAX_TOKEN_LENGTH = 4096

_REQUIRED_STR_CLAIMS = ("sub", "did", "client_id", "scope", "jti")

# Patched by tests.
_monotonic = time.monotonic
_now = time.time


class DeviceTokenError(Exception):
    """A device access token was refused.

    Attributes:
        kind: ``malformed`` (not a token), ``bad_signature`` (not signed by a
            trusted key, including an unknown key or a forbidden algorithm),
            ``expired`` (genuine but past ``exp`` plus the leeway), or
            ``wrong_token`` (genuinely signed but not a device access token,
            such as a Remote MCP token, or missing a claim).
    """

    def __init__(self, kind: str):
        super().__init__(kind)
        self.kind = kind


# -- trusted keys ------------------------------------------------------------------

_cache_lock = real_threading.Lock()
#: (monotonic time loaded, {kid: public RSAKey}). Replaced whole.
_trusted: tuple[float, dict[str, RSAKey]] | None = None
_last_unknown_reload = float("-inf")
#: (kid, resolved path, mtime_ns) -> public JWK dict derived from the PEM.
_derived: dict[tuple[str, str, int], dict] = {}


def _reset_key_cache_for_tests() -> None:
    """Forget the trusted set, the derived keys and the reload throttle."""
    global _trusted, _last_unknown_reload
    with _cache_lock:
        _trusted = None
        _last_unknown_reload = float("-inf")
        _derived.clear()


def _keys_dir() -> Path:
    return Path(oauth_keys.KEYS_DIR).resolve()


def _public_jwk_from_pem(path: Path) -> dict:
    """The public JWK of the private PEM at ``path``. Reads and closes the file."""
    key = RSAKey.import_key(path.read_bytes())
    return key.as_dict(private=False)


def _row_in_window(row, cutoff: datetime) -> bool:
    if row.is_active:
        return True
    rotated = row.rotated_at or row.created_at
    return bool(rotated and rotated >= cutoff)


def _trusted_key_for_row(row, keys_dir: Path, derived: dict) -> RSAKey | None:
    """The row's key derived from its file, or None when the row is not trusted."""
    if (row.algorithm or "") != "RS256" or not row.kid:
        return None
    try:
        path = Path(row.private_path).resolve()
    except (OSError, RuntimeError, TypeError, ValueError):
        return None
    if not path.is_relative_to(keys_dir) or not path.is_file():
        return None
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        return None
    cache_key = (row.kid, str(path), mtime)
    public = _derived.get(cache_key)
    if public is None:
        try:
            public = _public_jwk_from_pem(path)
        except Exception:
            logger.warning(f"[device sign-in] signing key file for kid={row.kid} is unreadable")
            return None
    derived[cache_key] = public
    try:
        stated = json.loads(row.public_jwk)
    except (TypeError, ValueError):
        return None
    if not isinstance(stated, dict):
        return None
    if stated.get("kty") != "RSA" or stated.get("kid", row.kid) != row.kid:
        return None
    if stated.get("n") != public.get("n") or stated.get("e") != public.get("e"):
        logger.warning(
            f"[device sign-in] signing key kid={row.kid} does not match its key file; not trusted"
        )
        return None
    return RSAKey.import_key({"kty": "RSA", "n": public["n"], "e": public["e"]}, {"kid": row.kid})


def _load_trusted() -> dict[str, RSAKey]:
    """Read every relevant signing key row and keep the ones the key files back."""
    keys_dir = _keys_dir()
    cutoff = datetime.utcnow() - timedelta(seconds=KEY_OVERLAP_SECONDS)
    # A short-lived session of its own, closed before returning: the loader
    # holds no connection afterwards (the WebSocket proxy has no request
    # teardown) and never touches the state of Remote MCP's scoped session.
    bind = oauth_db.db_session.session_factory.kw.get("bind") or oauth_db.engine
    with Session(bind=bind) as session:
        rows = session.query(oauth_db.OAuthSigningKey).all()
        session.expunge_all()
    derived: dict[tuple[str, str, int], dict] = {}
    trusted: dict[str, RSAKey] = {}
    for row in rows:
        if not _row_in_window(row, cutoff):
            continue
        key = _trusted_key_for_row(row, keys_dir, derived)
        if key is not None:
            trusted[row.kid] = key
    with _cache_lock:
        _derived.clear()
        _derived.update(derived)
    return trusted


def _store(trusted: dict[str, RSAKey]) -> None:
    global _trusted
    with _cache_lock:
        _trusted = (_monotonic(), trusted)


def _current(force: bool = False) -> dict[str, RSAKey]:
    with _cache_lock:
        cached = _trusted
    if not force and cached is not None and _monotonic() - cached[0] < KEY_CACHE_SECONDS:
        return cached[1]
    trusted = _load_trusted()
    _store(trusted)
    return trusted


def _for_unknown_kid(kid: str) -> dict[str, RSAKey]:
    """Reload once for an unknown kid, at most every 10 s."""
    global _last_unknown_reload
    with _cache_lock:
        now = _monotonic()
        if now - _last_unknown_reload < UNKNOWN_KID_RELOAD_SECONDS:
            cached = _trusted
            return cached[1] if cached else {}
        _last_unknown_reload = now
    return _current(force=True)


def trusted_public_keys(force: bool = False) -> KeySet:
    """The public keys the device verifier accepts, as a KeySet."""
    return KeySet(list(_current(force).values()))


# -- issue -------------------------------------------------------------------------


def issue_device_access_token(
    *,
    username: str,
    client_id: str,
    grant_public_id: str,
    scope: str,
    not_after: int | None = None,
) -> tuple[str, int, str]:
    """Mint a device access token.

    Args:
        username: The OpenAlgo username (``sub``).
        client_id: ``openalgo-mobile`` or ``openalgo-tv``.
        grant_public_id: The device's grant id (``did``).
        scope: Space-delimited granted scopes.
        not_after: Epoch seconds the token must not outlive (the grant's
            absolute expiry), or None.

    Returns:
        ``(token, expires_in, jti)``.

    Raises:
        ValueError: ``not_after`` has already passed.
    """
    now = int(_now())
    exp = now + ACCESS_TTL
    if not_after is not None:
        if not_after <= now:
            raise ValueError("the grant has already ended")
        exp = min(exp, int(not_after))
    key_row = oauth_keys.ensure_signing_key()
    if key_row.kid not in _current():
        # A key created or rotated just now: read the trusted set again.
        if key_row.kid not in _current(force=True):
            logger.error(
                f"[device sign-in] the active signing key kid={key_row.kid} is not inside the "
                "keys directory or does not match its file; device tokens would not verify"
            )
    signing_key = RSAKey.import_key(
        oauth_keys.load_private_pem(key_row), parameters={"kid": key_row.kid}
    )
    jti = secrets.token_urlsafe(16)
    header = {"alg": "RS256", "kid": key_row.kid, "typ": DEVICE_TOKEN_TYPE}
    payload = {
        "iss": DEVICE_ISSUER,
        "aud": DEVICE_AUDIENCE,
        "sub": username,
        "client_id": client_id,
        "did": grant_public_id,
        "scope": scope,
        "iat": now,
        "exp": exp,
        "jti": jti,
    }
    return jwt.encode(header, payload, signing_key), exp - now, jti


# -- verify ------------------------------------------------------------------------


def verify_device_access_token(token: str) -> dict:
    """Verify a device access token and return its claims.

    Order: parse, find a trusted key by ``kid``, check the RS256 signature,
    then the header type, issuer, audience and required claims, then expiry
    (30 s leeway).

    Raises:
        DeviceTokenError: With the ``kind`` of refusal.
    """
    if not isinstance(token, str) or not token or len(token) > MAX_TOKEN_LENGTH:
        raise DeviceTokenError("malformed")
    try:
        header = jws.extract_compact(token.encode("ascii")).protected
    except (JoseError, ValueError, UnicodeError, TypeError):
        raise DeviceTokenError("malformed") from None
    if not isinstance(header, dict):
        raise DeviceTokenError("malformed")
    kid = header.get("kid")
    if header.get("alg") != "RS256" or not isinstance(kid, str) or not kid:
        raise DeviceTokenError("bad_signature")

    trusted = _current()
    if kid not in trusted:
        trusted = _for_unknown_kid(kid)
    key = trusted.get(kid)
    if key is None:
        raise DeviceTokenError("bad_signature")
    try:
        decoded = jwt.decode(token, key, algorithms=["RS256"])
    except BadSignatureError:
        raise DeviceTokenError("bad_signature") from None
    except (JoseError, ValueError, TypeError):
        raise DeviceTokenError("malformed") from None

    claims = dict(decoded.claims)
    if decoded.header.get("typ") != DEVICE_TOKEN_TYPE:
        raise DeviceTokenError("wrong_token")
    if claims.get("iss") != DEVICE_ISSUER or claims.get("aud") != DEVICE_AUDIENCE:
        raise DeviceTokenError("wrong_token")
    for name in _REQUIRED_STR_CLAIMS:
        value = claims.get(name)
        if not isinstance(value, str) or (name != "scope" and not value):
            raise DeviceTokenError("wrong_token")
    exp, iat = claims.get("exp"), claims.get("iat")
    if not isinstance(exp, int) or not isinstance(iat, int):
        raise DeviceTokenError("wrong_token")
    now = _now()
    if iat > now + LEEWAY:
        raise DeviceTokenError("wrong_token")
    if exp + LEEWAY < now:
        raise DeviceTokenError("expired")
    return claims


# -- emergency key replacement --------------------------------------------------------


def replace_signing_key_now() -> str:
    """Generate a new key pair and end every previous key with no overlap (M-9).

    Every outstanding access token, device and Remote MCP alike, stops
    verifying at once: the demoted rows are dated past the overlap window, so
    neither MCP's ``public_jwks()`` nor the device verifier lists them. Refresh
    tokens are not affected by the key change itself. Only the trader's
    explicit "Also replace the signing key" on Sign out all calls this.

    Returns:
        The new key's ``kid``.
    """
    row, _ = oauth_keys.generate_keypair()
    past = datetime.utcnow() - timedelta(seconds=KEY_OVERLAP_SECONDS + 60)
    session = oauth_db.db_session
    model = oauth_db.OAuthSigningKey
    session.query(model).filter(
        model.id != row.id,
        or_(model.rotated_at.is_(None), model.rotated_at > past),
    ).update({"is_active": False, "rotated_at": past}, synchronize_session=False)
    session.commit()
    _reset_key_cache_for_tests()
    logger.warning(f"[device sign-in] signing key replaced now; new kid={row.kid}")
    return row.kid


__all__ = [
    "ACCESS_TTL",
    "DEVICE_AUDIENCE",
    "DEVICE_ISSUER",
    "DEVICE_TOKEN_TYPE",
    "DeviceTokenError",
    "issue_device_access_token",
    "replace_signing_key_now",
    "trusted_public_keys",
    "verify_device_access_token",
]
