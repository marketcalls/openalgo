"""The single-use code that lets the sign-in tool upload a ChatGPT sign-in.

A remote or Docker install cannot take Sign in with ChatGPT's 127.0.0.1
callback: it reaches the computer running the browser, not the server
(https://developers.openai.com/siwc/token-sharing-open-source/self-hosted-vms,
read 4 Dec 2026). So the trader runs ``scripts/chatgpt_sign_in.py`` on their
own computer, signs in there, and the tool uploads the credential record to
``POST /agent/api/chatgpt/import`` with a code made here behind the admin
login.

Security invariants:

* A code carries 100 random bits, lives ten minutes and admits one upload: a
  matching code is spent when it is presented, whether or not the record then
  verifies. A wrong code spends nothing, so a stranger cannot void the
  trader's code by guessing.
* Only the code's SHA-256 digest is kept, in memory, and a new code replaces
  the previous one.
* Neither the code nor the record reaches a log or a response.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass
from typing import Any

from utils.real_threading import Lock

IMPORT_CODE_LIFETIME_SECONDS = 600
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_GROUPS = 4
CODE_GROUP_LENGTH = 5
_CODE_LENGTH = CODE_GROUPS * CODE_GROUP_LENGTH
_MAX_PRESENTED_CHARS = 64


@dataclass(frozen=True, slots=True)
class _Issued:
    digest: bytes
    expires_at: float


_lock = Lock()
_issued: _Issued | None = None


def _digest(normalised: str) -> bytes:
    return hashlib.sha256(normalised.encode("ascii")).digest()


def _normalised(code: Any) -> str | None:
    if not isinstance(code, str) or len(code) > _MAX_PRESENTED_CHARS:
        return None
    text = "".join(code.split()).replace("-", "").upper()
    if len(text) != _CODE_LENGTH or any(char not in CODE_ALPHABET for char in text):
        return None
    return text


def new_import_code() -> tuple[str, float]:
    """Make the import code, replacing any earlier one.

    Returns:
        ``(code, expires_at)``: the code as ``XXXXX-XXXXX-XXXXX-XXXXX`` and the
        Unix time it stops being accepted. Show the code to the trader once;
        never log or store it.
    """
    global _issued
    symbols = "".join(secrets.choice(CODE_ALPHABET) for _ in range(_CODE_LENGTH))
    code = "-".join(
        symbols[start : start + CODE_GROUP_LENGTH]
        for start in range(0, _CODE_LENGTH, CODE_GROUP_LENGTH)
    )
    issued = _Issued(_digest(symbols), time.time() + IMPORT_CODE_LIFETIME_SECONDS)
    with _lock:
        _issued = issued
    return code, issued.expires_at


def claim_import_code(code: Any) -> bool:
    """Spend the import code if ``code`` is it, and say whether it was still valid.

    Args:
        code: What the upload presented. Case, spaces and dashes are ignored.

    Returns:
        True when it matched the current code and had not expired. A match
        spends the code either way.
    """
    global _issued
    normalised = _normalised(code)
    if normalised is None:
        return False
    presented = _digest(normalised)
    with _lock:
        issued = _issued
        if issued is None or not hmac.compare_digest(issued.digest, presented):
            return False
        _issued = None
    return issued.expires_at > time.time()


def _reset_for_tests() -> None:
    global _issued
    with _lock:
        _issued = None
