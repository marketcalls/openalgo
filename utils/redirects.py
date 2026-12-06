"""Redirect helpers restricted to URLs that belong to this application.

Error handlers that bounce the user back to ``request.referrer`` turn an
application error into an open redirect: an attacker who controls the
referrer can send the user anywhere after a failure. These helpers keep the
navigation local.
"""

from urllib.parse import urlparse

from flask import request

ALLOWED_SCHEMES = ("http", "https")


def is_local_url(target: str | None) -> bool:
    """Return True when ``target`` points back at this application.

    Accepted: relative paths (``/admin``, ``admin``) and absolute URLs whose
    host matches the current request host.

    Rejected: empty values, external URLs, scheme-relative URLs
    (``//evil.example``), backslash variants that browsers normalise to
    ``//``, non-HTTP schemes such as ``javascript:``, and anything that does
    not parse into a usable target.
    """
    if not target or not isinstance(target, str):
        return False

    stripped = target.strip()
    if not stripped:
        return False

    # Reject control characters and embedded whitespace/newlines.
    if any(ch.isspace() or ord(ch) < 0x20 for ch in stripped):
        return False

    # Browsers normalise backslashes to forward slashes, so "/\\evil.example",
    # "\\\\evil.example" and "\\//evil.example" all become network-path
    # references ("//evil.example"). Normalise the same way before deciding.
    normalised = stripped.replace("\\", "/")
    if normalised.startswith("//"):
        return False

    try:
        parsed = urlparse(normalised)
    except ValueError:
        # Malformed authorities such as "http://[::1" raise from urllib.
        return False

    if parsed.scheme and parsed.scheme.lower() not in ALLOWED_SCHEMES:
        return False

    if not parsed.netloc and not parsed.scheme:
        return True  # relative path -> same origin

    return parsed.netloc.lower() == (request.host or "").lower()


def safe_redirect_target(target: str | None, fallback: str) -> str:
    """Return ``target`` when it is local, otherwise ``fallback``."""
    if target and is_local_url(target):
        return target
    return fallback
