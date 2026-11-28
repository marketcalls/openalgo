"""User codes, device codes, refresh tokens, and the keyed digest they are stored as.

Nothing here is stored in the clear. Device codes, user codes and refresh
tokens are kept only as ``HMAC-SHA256(k, value)`` hex, where
``k = HKDF-SHA256(ikm=API_KEY_PEPPER, salt=None, info="openalgo device-auth v1")``.
A plain SHA-256 would keep the values secret but would let anyone able to
write ``db/openalgo.db`` without the ``.env`` plant the digest of a token they
chose; under the pepper they cannot (I-7). Rotating the pepper therefore signs
every device out, which is the intended effect of a compromise response.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from utils.device_auth import MIN_PEPPER_LENGTH

#: RFC 8628 section 6.1: 20 consonants, no vowels (no words) and no 0/O or 1/I.
USER_CODE_ALPHABET = "BCDFGHJKLMNPQRSTVWXZ"
USER_CODE_LENGTH = 8
REFRESH_TOKEN_PREFIX = "oadr_"

_HKDF_INFO = b"openalgo device-auth v1"
_ALPHABET_SET = frozenset(USER_CODE_ALPHABET)

#: (pepper, derived key). One tuple, replaced whole, so a reader never pairs
#: one pepper with another's key. Derived once per process in practice; a
#: different pepper (tests, a rotation followed by a restart) derives again.
_derived: tuple[str, bytes] | None = None


def new_user_code() -> str:
    """A fresh user code shown as ``XXXX-XXXX`` (about 34.6 bits)."""
    raw = "".join(secrets.choice(USER_CODE_ALPHABET) for _ in range(USER_CODE_LENGTH))
    return format_user_code(raw)


def format_user_code(normalized: str) -> str:
    """``BDKFQRTW`` shown as ``BDKF-QRTW``."""
    return f"{normalized[:4]}-{normalized[4:]}"


def normalize_user_code(raw) -> str | None:
    """Uppercase, drop every character outside the alphabet, require 8 left.

    ``bdkf qrtw``, ``BDKF-QRTW`` and ``bdkfqrtw`` all give ``BDKFQRTW``.
    Characters outside the alphabet are dropped, never mapped, so a vowel or a
    digit can only make a code too short.

    Returns:
        The 8 alphabet characters, or None.
    """
    if not isinstance(raw, str) or len(raw) > 64:
        return None
    kept = "".join(c for c in raw.upper() if c in _ALPHABET_SET)
    return kept if len(kept) == USER_CODE_LENGTH else None


def new_device_code() -> str:
    """The secret the device polls with: 256 bits, 43 url-safe characters."""
    return secrets.token_urlsafe(32)


def new_refresh_token() -> str:
    """``oadr_`` plus 43 url-safe characters. The prefix lets scanners spot it."""
    return REFRESH_TOKEN_PREFIX + secrets.token_urlsafe(32)


def _key() -> bytes:
    global _derived
    pepper = os.getenv("API_KEY_PEPPER") or ""
    if len(pepper) < MIN_PEPPER_LENGTH:
        raise RuntimeError("API_KEY_PEPPER is shorter than 32 characters")
    current = _derived
    if current is not None and hmac.compare_digest(current[0], pepper):
        return current[1]
    key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_HKDF_INFO).derive(
        pepper.encode("utf-8")
    )
    _derived = (pepper, key)
    return key


def digest(value: str) -> str:
    """The keyed digest a code or token is stored and looked up by (64 hex).

    Raises:
        RuntimeError: ``API_KEY_PEPPER`` is missing or shorter than 32 characters.
    """
    return hmac.new(_key(), value.encode("utf-8"), hashlib.sha256).hexdigest()


__all__ = [
    "REFRESH_TOKEN_PREFIX",
    "USER_CODE_ALPHABET",
    "USER_CODE_LENGTH",
    "digest",
    "format_user_code",
    "new_device_code",
    "new_refresh_token",
    "new_user_code",
    "normalize_user_code",
]
