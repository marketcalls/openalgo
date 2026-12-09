"""What a connector's server says about itself, cleaned for the settings page.

A server's ``initialize`` answer may name it in ``serverInfo`` (``name``,
``title``, ``version``, ``websiteUrl``, ``description`` and ``icons``), and each
tool it lists may carry a ``title``, or one in its ``annotations``. All of it is
third-party text: the page shows it as plain text and never as markup.

Security invariants
-------------------

* Text is plain and short: control and direction-override characters are
  removed, whitespace collapsed, and each field capped.
* A website is kept only as an ``http`` or ``https`` address with a host and
  no user name or password.
* An icon is kept only as a ``data:`` URI of a PNG, JPEG or WebP whose bytes
  are that type, at most :data:`MAX_ICON_BYTES`. An icon address is never
  fetched: the trader's browser fetching it would tell the server where the
  trader is.
* The ``instructions`` an ``initialize`` answer may carry are not read here.
"""

from __future__ import annotations

import base64
import binascii
import re
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

__all__ = [
    "MAX_ICON_BYTES",
    "clean_server_info",
    "icon_of",
    "plain",
    "tool_title",
    "website_host",
]

MAX_ICON_BYTES = 32 * 1024
MAX_NAME_CHARS = 100
MAX_VERSION_CHARS = 40
MAX_DESCRIPTION_CHARS = 400
MAX_URL_CHARS = 300
MAX_TOOL_TITLE_CHARS = 80
_MAX_ICONS = 8

_UNSAFE = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
_DATA_URI = re.compile(r"\Adata:(image/(?:png|jpeg|webp));base64,([A-Za-z0-9+/=\s]+)\Z")
_MAGIC = {
    "image/png": (b"\x89PNG\r\n\x1a\n",),
    "image/jpeg": (b"\xff\xd8\xff",),
}


def plain(value: Any, limit: int) -> str:
    """``value`` as one line of plain text of at most ``limit`` characters; "" for a non-string."""
    if not isinstance(value, str):
        return ""
    text = " ".join(_UNSAFE.sub(" ", value).split())
    return text[:limit].rstrip()


def _website(value: Any) -> str:
    text = plain(value, MAX_URL_CHARS)
    if not text or text != str(value).strip():
        return ""
    try:
        parts = urlsplit(text)
        host = parts.hostname
    except ValueError:
        return ""
    if parts.scheme not in ("http", "https") or not host or "@" in parts.netloc:
        return ""
    return text


def website_host(url: str) -> str:
    """The host a kept website address names, for showing beside its link."""
    try:
        return urlsplit(url).hostname or ""
    except ValueError:
        return ""


def _is(media_type: str, data: bytes) -> bool:
    if media_type == "image/webp":
        return len(data) > 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"
    return any(data.startswith(magic) for magic in _MAGIC.get(media_type, ()))


def _icon(value: Any) -> str:
    """The first icon that is a ``data:`` URI of a real PNG, JPEG or WebP under the cap."""
    if not isinstance(value, list):
        return ""
    for entry in value[:_MAX_ICONS]:
        source = entry.get("src") if isinstance(entry, Mapping) else None
        if not isinstance(source, str) or len(source) > MAX_ICON_BYTES * 2:
            continue
        match = _DATA_URI.match(source.strip())
        if match is None:
            continue
        media_type = match.group(1)
        try:
            data = base64.b64decode("".join(match.group(2).split()), validate=True)
        except (binascii.Error, ValueError):
            continue
        if 0 < len(data) <= MAX_ICON_BYTES and _is(media_type, data):
            return f"data:{media_type};base64,{base64.b64encode(data).decode('ascii')}"
    return ""


def clean_server_info(raw: Any) -> dict[str, str]:
    """The display-safe fields of a ``serverInfo``; a field that is not safe is left out.

    Returns:
        Any of ``name``, ``title``, ``version``, ``website_url``,
        ``description`` and ``icon`` (a ``data:`` URI).
    """
    if not isinstance(raw, Mapping):
        return {}
    cleaned = {
        "name": plain(raw.get("name"), MAX_NAME_CHARS),
        "title": plain(raw.get("title"), MAX_NAME_CHARS),
        "version": plain(raw.get("version"), MAX_VERSION_CHARS),
        "website_url": _website(raw.get("websiteUrl")),
        "description": plain(raw.get("description"), MAX_DESCRIPTION_CHARS),
        "icon": _icon(raw.get("icons")),
    }
    return {name: value for name, value in cleaned.items() if value}


def icon_of(info: Mapping[str, Any]) -> tuple[str, bytes] | None:
    """``(media type, bytes)`` of a stored icon, checked again, or None."""
    source = info.get("icon") if isinstance(info, Mapping) else None
    kept = _icon([{"src": source}])
    if not kept:
        return None
    match = _DATA_URI.match(kept)
    if match is None:
        return None
    return match.group(1), base64.b64decode(match.group(2))


def tool_title(tool: Mapping[str, Any]) -> str:
    """A tool's display title: its ``title``, else its annotations' ``title``; "" without one."""
    title = plain(tool.get("title"), MAX_TOOL_TITLE_CHARS)
    if title:
        return title
    annotations = tool.get("annotations")
    if isinstance(annotations, Mapping):
        return plain(annotations.get("title"), MAX_TOOL_TITLE_CHARS)
    return ""
