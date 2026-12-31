"""The device sign-in audit log, ``log/device_auth.jsonl``.

Written only by the Flask process. Never written here or to any OpenAlgo log:
access tokens, refresh tokens, device codes, user codes, passwords, the API key,
request bodies. :data:`FORBIDDEN_KEYS` are dropped whatever a caller passes.
Approvals, reuse detections, sign-outs, key replacements and locked
confirmations go through :func:`warn`, which also writes one WARNING line marked
for Diagnostics (``utils.logging.DIAGNOSTICS``), so they reach log/errors.jsonl
and show on Admin, Diagnostics.
"""

from __future__ import annotations

import os
from pathlib import Path

from utils.jsonl_audit import BoundedJsonlLog
from utils.logging import DIAGNOSTICS, get_logger

logger = get_logger(__name__)

FORBIDDEN_KEYS = frozenset(
    {
        "access_token",
        "refresh_token",
        "device_code",
        "user_code",
        "typed_code",
        "password",
        "totp_code",
        "apikey",
        "api_key",
        "token",
        "body",
        "request_body",
    }
)


def _default_log() -> BoundedJsonlLog:
    return BoundedJsonlLog(Path(os.getenv("LOG_DIR", "log")) / "device_auth.jsonl")


#: Built at import, so no request ever races to create it. Tests replace it.
_log: BoundedJsonlLog = _default_log()


def _get_log() -> BoundedJsonlLog:
    return _log


def _resolve_ip(ip: str | None) -> str | None:
    if ip is not None:
        return ip
    try:
        from flask import has_request_context

        if has_request_context():
            from utils.device_auth.client_ip import client_address

            return client_address()
    except Exception:
        logger.exception("Could not resolve the client address for the audit entry")
    return None


def _clean(fields: dict) -> dict:
    return {k: v for k, v in fields.items() if k not in FORBIDDEN_KEYS}


def audit(event: str, *, ip: str | None = None, **fields) -> None:
    """Append one entry. ``ip`` defaults to the current request's resolved client."""
    try:
        entry = {"event": event, "ip": _resolve_ip(ip)}
        entry.update(_clean(fields))
        _get_log().append(entry)
    except Exception:
        logger.exception(f"Could not write the device sign-in audit entry {event}")


def warn(event: str, *, ip: str | None = None, **fields) -> None:
    """:func:`audit` plus one WARNING log line, so the event shows on Diagnostics."""
    resolved = _resolve_ip(ip)
    audit(event, ip=resolved, **fields)
    try:
        detail = " ".join(f"{k}={v}" for k, v in _clean(fields).items())
        logger.warning(
            f"[device sign-in] {event} ip={resolved} {detail}".rstrip(),
            extra={DIAGNOSTICS: True},
        )
    except Exception:
        logger.exception(f"Could not log the device sign-in event {event}")


__all__ = ["FORBIDDEN_KEYS", "audit", "warn"]
