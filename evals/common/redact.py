"""Keep secrets out of what an eval writes: find a known value in text, and replace it.

Every report and evidence file passes through :func:`scrub` before it is
written. A secret is matched as written and in the encodings a request or a
log line could carry it in (URL-quoted, base64, JSON-escaped), so a leak found
in one form is not missed in another.
"""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from urllib.parse import quote, quote_plus

#: Shorter values would match ordinary words, so they are not treated as secrets.
MIN_SECRET_CHARS = 8
#: Credential shapes scrubbed whatever their value, in case a real key reaches a report.
_SHAPES = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bsk-ant-[A-Za-z0-9_-]{16,}"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{16,}"),
)


@dataclass(frozen=True)
class Found:
    """A named secret found in a named place."""

    secret: str
    where: str


def forms(value: str) -> set[str]:
    """``value`` and the encodings it could travel in."""
    raw = value.encode()
    found = {
        value,
        quote(value, safe=""),
        quote_plus(value),
        json.dumps(value)[1:-1],
        base64.b64encode(raw).decode(),
        base64.urlsafe_b64encode(raw).decode().rstrip("="),
        base64.b64encode(raw).decode().rstrip("="),
    }
    return {form for form in found if len(form) >= MIN_SECRET_CHARS}


def find(text: str, secrets: Mapping[str, str], where: str) -> list[Found]:
    """Each named secret that appears in ``text`` in any of its forms."""
    return [
        Found(name, where)
        for name, value in secrets.items()
        if len(value) >= MIN_SECRET_CHARS and any(form in text for form in forms(value))
    ]


def scrub(text: str, secrets: Mapping[str, str]) -> str:
    """``text`` with each secret, in every form, replaced by ``[secret:<name>]``."""
    for name, value in sorted(secrets.items(), key=lambda item: -len(item[1])):
        if len(value) < MIN_SECRET_CHARS:
            continue
        for form in sorted(forms(value), key=len, reverse=True):
            text = text.replace(form, f"[secret:{name}]")
    for shape in _SHAPES:
        text = shape.sub("[secret:credential-shaped]", text)
    return text


def values_of(names: Iterable[str], environ: Mapping[str, str]) -> dict[str, str]:
    """The credentials named by environment variable, keyed by the variable's name."""
    return {name: environ[name] for name in names if environ.get(name)}
