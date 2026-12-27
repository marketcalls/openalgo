"""A release as GitHub's releases API describes it, read for the update check.

OpenAlgo's release tags are slugs (``openalgo-agent-routines-inbox-live-views``),
not versions. The version starts the release's name, such as ``v2.0.4.2``; a
number later in the name ("Python 3.12 support") is not the version, and a
release whose name does not start with one is treated as no update.

The release notes are Markdown written on GitHub. Only the first few points
are kept, as plain text with every link and address taken out: they reach a
page and chat apps, which would turn a bare address into a link, and the only
link sent is the release's own page.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

#: Every release's page lives under this. A link the API names elsewhere is not used.
RELEASES_PAGE = "https://github.com/marketcalls/openalgo/releases"
LATEST_RELEASE_PAGE = f"{RELEASES_PAGE}/latest"

#: How many points of the release notes are kept, and how long each may be.
HIGHLIGHTS = 4
HIGHLIGHT_CHARS = 220

_NAME_CHARS = 120
_BODY_CHARS = 20_000

#: Two to four numbers joined by dots at the start, optionally after a ``v``,
#: not followed by more numbers or glued to a word.
_VERSION = re.compile(r"\s*v?(\d+(?:\.\d+){1,3})(?!\w)(?!\.\d)", re.IGNORECASE)
_BULLET = re.compile(r"^[-*+]\s+(.+)$")
_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_TAG = re.compile(r"<[^>]*>")
_ADDRESS = re.compile(r"(?:[a-z][a-z0-9+.-]*://|www\.)\S*", re.IGNORECASE)
_SPACE_BEFORE_MARK = re.compile(r"\s+([,.;:!?)])")
_MARKUP = ("**", "__", "`", "*")
_RELEASE_TAG_PAGE = re.compile(re.escape(RELEASES_PAGE) + r"/tag/[\w.%-]+")

Version = tuple[int, ...]


@dataclass(frozen=True)
class Release:
    """The latest OpenAlgo release GitHub names.

    Attributes:
        version: The version from its name, such as ``(2, 0, 4, 3)``.
        name: Its name as published, such as ``v2.0.4.3``.
        published_at: When it was published, ISO 8601, or empty when unknown.
        url: Its page on GitHub.
        highlights: The first points of its release notes, as plain text.
    """

    version: Version
    name: str
    published_at: str
    url: str
    highlights: tuple[str, ...]

    @property
    def label(self) -> str:
        """The version as people write it, such as ``2.0.4.3``."""
        return format_version(self.version)


def parse_version(text: str) -> Version | None:
    """The version a release name or version string starts with, or None."""
    match = _VERSION.match(text[:_NAME_CHARS])
    if match is None:
        return None
    return tuple(int(part) for part in match.group(1).split("."))


def format_version(version: Version) -> str:
    """``(2, 0, 4, 3)`` as ``2.0.4.3``."""
    return ".".join(str(part) for part in version)


def is_newer(candidate: Version, current: Version) -> bool:
    """Whether ``candidate`` is a later version than ``current``; 2.0.4 equals 2.0.4.0."""
    width = max(len(candidate), len(current))
    return candidate + (0,) * (width - len(candidate)) > current + (0,) * (width - len(current))


def release_from_payload(payload: object) -> Release | None:
    """The release in an answer from ``/releases/latest``, or None when it names no version.

    Drafts and prereleases are never the latest release on GitHub; one that
    arrives anyway is not offered.
    """
    if not isinstance(payload, dict) or payload.get("draft") or payload.get("prerelease"):
        return None
    name = payload.get("name")
    if not isinstance(name, str):
        return None
    version = parse_version(name)
    if version is None:
        return None
    body = payload.get("body")
    return Release(
        version=version,
        name=_plain(name[:_NAME_CHARS]),
        published_at=_timestamp(payload.get("published_at")),
        url=_release_page(payload.get("html_url")),
        highlights=highlights(body) if isinstance(body, str) else (),
    )


def highlights(body: str) -> tuple[str, ...]:
    """The first top-level points of a release's notes, as plain text."""
    found: list[str] = []
    for line in body[:_BODY_CHARS].splitlines():
        match = _BULLET.match(line)
        if match is None:
            continue
        text = _plain(match.group(1))
        if text:
            found.append(_clip(text))
        if len(found) == HIGHLIGHTS:
            break
    return tuple(found)


def _plain(markdown: str) -> str:
    text = _ADDRESS.sub("", _TAG.sub("", _LINK.sub(r"\1", markdown)))
    for mark in _MARKUP:
        text = text.replace(mark, "")
    printable = "".join(char if char.isprintable() else " " for char in text)
    return _SPACE_BEFORE_MARK.sub(r"\1", " ".join(printable.split()))


def _clip(text: str) -> str:
    if len(text) <= HIGHLIGHT_CHARS:
        return text
    return text[: HIGHLIGHT_CHARS - 3].rstrip() + "..."


def _timestamp(value: object) -> str:
    if not isinstance(value, str):
        return ""
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return ""
    return value


def _release_page(value: object) -> str:
    if isinstance(value, str) and _RELEASE_TAG_PAGE.fullmatch(value):
        return value
    return LATEST_RELEASE_PAGE
