"""Keeping a connector's media on this server, and handing it back to its owner.

Two things are kept here: the media a connector's answer marks as media
(:func:`services.agent.media_found.in_answer`), and an address a connector
answered with that the bot chose to show with ``show_media``
(:mod:`services.agent.tools.mcp_media`). Each goes under
``db/attachments/agent_media/<conversation id>/``, and the chat loads it from
``/agent/api/media/<conversation id>/<id>`` on this server
(``blueprints/agent_media.py``). The browser never asks the media's own host
for anything, so the page's Content-Security-Policy stays ``'self'`` for
images and media, and no cookie or credential ever goes to that host.

Security invariants
-------------------

* **A fetch reaches the public internet only.** Every host is resolved here,
  on every redirect hop, and a connection is made only when every address it
  resolves to is public; the address checked is the address dialled
  (:class:`services.agent.page_reader.GuardedBackend`). https only, on 443,
  with no login in the address.
* **Nothing is sent but the request line.** No cookie jar, no ``Authorization``,
  none of the connector's headers.
* **What is kept is what it says it is.** The answer's ``Content-Type`` must be
  one of :data:`~services.agent.media_found.MEDIA_TYPES` and of the kind the
  answer named, and the first bytes must match it. SVG is never kept.
* **Bounded.** A size cap per kind (``AGENT_MEDIA_MAX_IMAGE_MB`` and
  ``AGENT_MEDIA_MAX_VIDEO_MB`` in ``.env``, each with a hard ceiling), a
  deadline per item and for the whole answer, and at most
  :data:`MAX_PER_CONVERSATION` items in one chat.
* **A file is reached only through its chat.** Paths are built from the chat's
  number and a random id checked against :data:`_ID`, never from a name a
  request sends.

The fetch is blocking network I/O. The connector toolkit calls :func:`keep`
through ``tools.base.call_on_hub``, from the agent's own thread, never from a
request thread.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpcore

from services.agent import attachments, media_links, page_reader
from services.agent.media_found import MEDIA_TYPES, VIDEO, MediaRef, media_type
from utils.logging import get_logger

logger = get_logger(__name__)

__all__ = [
    "CHAT_FULL",
    "HTTPS_PUBLIC",
    "MAX_PER_CONVERSATION",
    "MEDIA_ROOT",
    "NOT_MEDIA",
    "READY",
    "ROUTE",
    "TOO_LARGE",
    "UNREACHABLE",
    "Kept",
    "MediaItem",
    "MediaReach",
    "MediaRefused",
    "MediaTooLarge",
    "Stored",
    "conversation_folder",
    "conversation_number",
    "counted",
    "download",
    "forget_conversation",
    "keep",
    "limit_for",
    "note_for_model",
    "sniffed_type",
    "stored",
]

PROJECT_ROOT = Path(__file__).resolve().parents[2]

#: Where every chat's media lives, one folder per chat.
MEDIA_ROOT = PROJECT_ROOT / "db" / "attachments" / "agent_media"

#: The path the chat loads an item from: ``<ROUTE>/<conversation id>/<id>``.
ROUTE = "/agent/api/media"

READY = "ready"
TOO_LARGE = "too_large"

#: Why an item was refused: it did not arrive, what arrived is not media of
#: its kind, or its chat holds :data:`MAX_PER_CONVERSATION` items already.
UNREACHABLE = "unreachable"
NOT_MEDIA = "not_media"
CHAT_FULL = "chat_full"

IMAGE_MB = 20
VIDEO_MB = 100
IMAGE_CEILING_MB = 50
VIDEO_CEILING_MB = 500
ENV_IMAGE_MB = "AGENT_MEDIA_MAX_IMAGE_MB"
ENV_VIDEO_MB = "AGENT_MEDIA_MAX_VIDEO_MB"

#: Seconds one item may take to arrive, and one answer's items together.
ITEM_DEADLINE_S = 45.0
ANSWER_BUDGET_S = 90.0

MAX_PER_CONVERSATION = 200
MAX_REDIRECTS = 3
HEAD_BYTES = 32
USER_AGENT = "OpenAlgo media fetch"

_TIMEOUTS = {"connect": 6.0, "read": 15.0, "write": 6.0, "pool": 6.0}
_REDIRECTS = frozenset({301, 302, 303, 307, 308})
_ID = re.compile(r"[A-Za-z0-9_-]{22}")
_MP4_FAMILY = frozenset({"video/mp4", "video/quicktime"})

_ENDINGS = MappingProxyType(
    {
        "image/png": ".png",
        "image/jpeg": ".jpg",
        "image/webp": ".webp",
        "image/gif": ".gif",
        "video/mp4": ".mp4",
        "video/webm": ".webm",
        "video/quicktime": ".mov",
        "audio/mpeg": ".mp3",
        "audio/wav": ".wav",
        "audio/ogg": ".ogg",
    }
)


class MediaRefused(Exception):
    """An item that is not kept. The message is for the log, never a URL's query.

    Attributes:
        cause: :data:`UNREACHABLE` or :data:`NOT_MEDIA`.
    """

    def __init__(self, message: str, cause: str = UNREACHABLE) -> None:
        super().__init__(message)
        self.cause = cause


class MediaTooLarge(Exception):
    """An item larger than its kind's cap.

    Attributes:
        limit: The cap in bytes.
    """

    def __init__(self, limit: int) -> None:
        super().__init__(f"larger than {limit} bytes")
        self.limit = limit


@dataclass(frozen=True, slots=True)
class MediaReach:
    """Where a fetch may connect. Only a test widens it.

    Attributes:
        address: Which resolved addresses may be dialled.
        ports: Which ports an address may name.
        schemes: Which schemes an address may use.
    """

    address: page_reader.AddressRule = page_reader.is_public
    ports: frozenset[int] = frozenset({443})
    schemes: frozenset[str] = frozenset({"https"})


HTTPS_PUBLIC = MediaReach()


@dataclass(frozen=True, slots=True)
class MediaItem:
    """One item as the chat shows it, on the wire and in ``ag_message.tools``.

    Attributes:
        id: The random id it is served under.
        kind: ``image``, ``video`` or ``audio``.
        mime: Its media type.
        alt: Its description: the call's prompt, or what and whose it is.
        state: :data:`READY`, or :data:`TOO_LARGE` when nothing was kept.
        url: Where the chat loads it, on this server; empty when too large.
        size: Bytes kept.
        limit: The cap it went over, when too large.
    """

    id: str
    kind: str
    mime: str
    alt: str
    state: str = READY
    url: str = ""
    size: int = 0
    limit: int = 0

    def as_dict(self) -> dict[str, Any]:
        """The item as JSON, the shape ``ToolCall.media`` reads."""
        out: dict[str, Any] = {
            "id": self.id,
            "kind": self.kind,
            "mime": self.mime,
            "alt": self.alt,
            "state": self.state,
            "url": self.url,
            "bytes": self.size,
        }
        if self.state == TOO_LARGE:
            out["limit_bytes"] = self.limit
        return out


@dataclass(frozen=True, slots=True)
class Kept:
    """What became of one answer's media.

    Attributes:
        items: Each item shown, ready or too large, in the answer's order.
        refusals: Why each of the others was not kept: :data:`UNREACHABLE`,
            :data:`NOT_MEDIA` or :data:`CHAT_FULL`.
    """

    items: tuple[MediaItem, ...] = ()
    refusals: tuple[str, ...] = ()

    @property
    def refused(self) -> int:
        """How many items were not kept."""
        return len(self.refusals)


@dataclass(frozen=True, slots=True)
class Stored:
    """One kept file, found by its chat and id.

    Attributes:
        path: The file.
        mime: Its media type.
        kind: Its kind.
        alt: Its description.
    """

    path: Path
    mime: str
    kind: str
    alt: str


@dataclass(frozen=True, slots=True)
class _Fetched:
    mime: str
    size: int


def conversation_number(value: Any) -> int | None:
    """A chat's number from a tool context's ``conversation_id``, or None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str) and value.isdigit():
        number = int(value)
        return number if number > 0 else None
    return None


def conversation_folder(conversation_id: int) -> Path:
    """The folder one chat's media is kept in."""
    if isinstance(conversation_id, bool) or not isinstance(conversation_id, int):
        raise TypeError("a chat's number is an int")
    if conversation_id <= 0:
        raise ValueError("a chat's number is positive")
    return MEDIA_ROOT / str(conversation_id)


def _env_mb(name: str, default: int, ceiling: int) -> int:
    raw = os.getenv(name, "").strip().strip("'\"")
    if not raw:
        return default
    if not raw.isdigit() or not 1 <= int(raw) <= ceiling:
        logger.warning(
            "%s must be a whole number of MB from 1 to %d; %d MB is used", name, ceiling, default
        )
        return default
    return int(raw)


def limit_for(kind: str) -> int:
    """The most bytes one item of ``kind`` may have, read from ``.env`` when called."""
    if kind == VIDEO:
        return _env_mb(ENV_VIDEO_MB, VIDEO_MB, VIDEO_CEILING_MB) * 1024 * 1024
    return _env_mb(ENV_IMAGE_MB, IMAGE_MB, IMAGE_CEILING_MB) * 1024 * 1024


def sniffed_type(head: bytes) -> str | None:
    """The media type a file's first bytes show, or None when they show none kept here."""
    image = attachments.image_type(head)
    if image is not None:
        return image
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return "video/quicktime" if head[8:12] == b"qt  " else "video/mp4"
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return "video/webm"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "audio/wav"
    if head.startswith(b"OggS"):
        return "audio/ogg"
    if head.startswith(b"ID3") or (len(head) >= 2 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0):
        return "audio/mpeg"
    return None


def _bytes_match(sniffed: str | None, declared: str) -> bool:
    if sniffed is None:
        return False
    return sniffed == declared or {sniffed, declared} <= _MP4_FAMILY


def _host(url: str) -> str:
    try:
        return urlsplit(url).hostname or "?"
    except ValueError:
        return "?"


def _header(headers: Iterable[tuple[bytes, bytes]], name: bytes) -> str:
    for key, value in headers:
        if key.lower() == name:
            return value.decode("latin-1").strip()
    return ""


def _check_hop(url: str, reach: MediaReach) -> None:
    try:
        parts = urlsplit(url)
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        raise MediaRefused("an address that is not valid") from None
    if parts.scheme not in reach.schemes or not parts.hostname:
        raise MediaRefused(f"a {parts.scheme or 'schemeless'} address, not https")
    if parts.username or parts.password:
        raise MediaRefused("an address that carries a login")
    if port not in reach.ports:
        raise MediaRefused(f"port {port}")


def _length(headers: Iterable[tuple[bytes, bytes]]) -> int | None:
    raw = _header(headers, b"content-length")
    return int(raw) if raw.isdigit() else None


def _write(chunks: Iterable[bytes], into: Path, limit: int, deadline: float) -> bytes:
    """Write the body to ``into``; its first :data:`HEAD_BYTES` bytes."""
    size = 0
    head = b""
    with into.open("wb") as handle:
        for chunk in chunks:
            if time.monotonic() > deadline:
                raise MediaRefused("it took too long to arrive")
            size += len(chunk)
            if size > limit:
                raise MediaTooLarge(limit)
            if len(head) < HEAD_BYTES:
                head += chunk[: HEAD_BYTES - len(head)]
            handle.write(chunk)
    return head


def _receive(
    response: httpcore.Response, expected: str, limit: int, into: Path, deadline: float
) -> _Fetched:
    if response.status != 200:
        raise MediaRefused(f"the host answered {response.status}")
    declared = media_type(_header(response.headers, b"content-type"))
    if declared is None or MEDIA_TYPES[declared] != MEDIA_TYPES[expected]:
        raise MediaRefused(f"the host sent a type other than {MEDIA_TYPES[expected]}", NOT_MEDIA)
    if _header(response.headers, b"content-encoding").lower() not in ("", "identity"):
        raise MediaRefused("the host sent it compressed")
    length = _length(response.headers)
    if length is not None and length > limit:
        raise MediaTooLarge(limit)
    head = _write(response.iter_stream(), into, limit, deadline)
    if not _bytes_match(sniffed_type(head), declared):
        raise MediaRefused(f"its bytes are not {declared}", NOT_MEDIA)
    return _Fetched(declared, into.stat().st_size)


def download(
    url: str,
    expected: str,
    into: Path,
    *,
    reach: MediaReach = HTTPS_PUBLIC,
    deadline_s: float = ITEM_DEADLINE_S,
) -> tuple[str, int]:
    """Fetch one item into ``into``, following at most :data:`MAX_REDIRECTS` checked hops.

    Args:
        url: An https address a connector's answer named.
        expected: The type the answer declared or the address implies.
        into: The file to write; the caller removes it on any failure.
        reach: Where the fetch may connect.
        deadline_s: Seconds the whole fetch may take.

    Returns:
        ``(media type, bytes)`` of what arrived.

    Raises:
        MediaRefused: It was not fetched, with the reason for the log.
        MediaTooLarge: It is larger than its kind's cap.
    """
    deadline = time.monotonic() + deadline_s
    limit = limit_for(MEDIA_TYPES[expected])
    current = url
    with httpcore.ConnectionPool(
        network_backend=page_reader.GuardedBackend(reach.address), max_connections=2, retries=0
    ) as pool:
        for _hop in range(MAX_REDIRECTS + 1):
            _check_hop(current, reach)
            headers = [
                (b"User-Agent", USER_AGENT.encode()),
                (b"Accept", f"{MEDIA_TYPES[expected]}/*".encode()),
            ]
            try:
                with pool.stream(
                    "GET", current, headers=headers, extensions={"timeout": _TIMEOUTS}
                ) as response:
                    location = _header(response.headers, b"location")
                    if response.status in _REDIRECTS and location:
                        current = urljoin(current, location)
                        continue
                    fetched = _receive(response, expected, limit, into, deadline)
                    return fetched.mime, fetched.size
            except page_reader.PageUnreadable as exc:
                raise MediaRefused(exc.message) from None
            except httpcore.TimeoutException:
                raise MediaRefused("the host took too long to answer") from None
            except (httpcore.NetworkError, httpcore.ProtocolError, httpcore.UnsupportedProtocol):
                raise MediaRefused("the host could not be reached") from None
    raise MediaRefused("it redirected too many times")


def _write_bytes(ref: MediaRef, into: Path) -> tuple[str, int]:
    limit = limit_for(ref.kind)
    if len(ref.data) > limit:
        raise MediaTooLarge(limit)
    if not _bytes_match(sniffed_type(ref.data[:HEAD_BYTES]), ref.media_type):
        raise MediaRefused(f"its bytes are not {ref.media_type}", NOT_MEDIA)
    into.write_bytes(ref.data)
    return ref.media_type, len(ref.data)


def _source(ref: MediaRef) -> str:
    digest = hashlib.sha256(ref.url.encode() if ref.url else ref.data).hexdigest()
    return f"{'url' if ref.url else 'data'}:{digest}"


def _write_meta(folder: Path, media_id: str, meta: dict[str, Any]) -> None:
    part = folder / f"{media_id}.json.part"
    part.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    os.replace(part, folder / f"{media_id}.json")


def _read_meta(folder: Path, media_id: str) -> dict[str, Any] | None:
    try:
        meta = json.loads((folder / f"{media_id}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(meta, dict) or meta.get("mime") not in _ENDINGS:
        return None
    if not (folder / f"{media_id}{_ENDINGS[meta['mime']]}").is_file():
        return None
    return {**meta, "id": media_id}


def _known(folder: Path) -> dict[str, dict[str, Any]]:
    """Every item kept in this chat, by where it came from."""
    found: dict[str, dict[str, Any]] = {}
    try:
        names = sorted(path.stem for path in folder.glob("*.json"))
    except OSError:
        return found
    for media_id in names[: MAX_PER_CONVERSATION + 1]:
        meta = _read_meta(folder, media_id) if _ID.fullmatch(media_id) else None
        if meta is not None and isinstance(meta.get("source"), str):
            found[meta["source"]] = meta
    return found


def _ready(conversation_id: int, meta: dict[str, Any]) -> MediaItem:
    mime = str(meta["mime"])
    return MediaItem(
        id=str(meta["id"]),
        kind=MEDIA_TYPES[mime],
        mime=mime,
        alt=str(meta.get("alt") or ""),
        url=f"{ROUTE}/{conversation_id}/{meta['id']}",
        size=int(meta.get("bytes") or 0),
    )


def _keep_one(
    ref: MediaRef, folder: Path, alt: str, deadline_s: float, reach: MediaReach
) -> dict[str, Any]:
    media_id = secrets.token_urlsafe(16)
    part = folder / f"{media_id}.part"
    try:
        if ref.data:
            mime, size = _write_bytes(ref, part)
        else:
            mime, size = download(ref.url, ref.media_type, part, reach=reach, deadline_s=deadline_s)
        os.replace(part, folder / f"{media_id}{_ENDINGS[mime]}")
    finally:
        part.unlink(missing_ok=True)
    meta = {"mime": mime, "bytes": size, "alt": alt, "source": _source(ref)}
    _write_meta(folder, media_id, meta)
    return {**meta, "id": media_id}


def keep(
    refs: Sequence[MediaRef],
    *,
    conversation_id: int,
    describe: Callable[[str], str],
    reach: MediaReach = HTTPS_PUBLIC,
    budget_s: float = ANSWER_BUDGET_S,
) -> Kept:
    """Fetch or write each item into its chat's folder; an item kept before is reused.

    Args:
        refs: What one answer marks as media (:func:`media_found.in_answer`),
            or the one address of a connector's answer the bot chose to show.
        conversation_id: The chat the answer belongs to.
        describe: An item's description from its kind.
        reach: Where a fetch may connect.
        budget_s: Seconds every fetch of this answer may take together.

    Returns:
        The items to show, and how many were refused.
    """
    folder = conversation_folder(conversation_id)
    folder.mkdir(parents=True, exist_ok=True)
    known = _known(folder)
    deadline = time.monotonic() + budget_s
    items: list[MediaItem] = []
    refusals: list[str] = []
    for ref in refs:
        source = _source(ref)
        if source in known:
            items.append(_ready(conversation_id, known[source]))
            continue
        left = deadline - time.monotonic()
        if len(known) >= MAX_PER_CONVERSATION:
            refusals.append(CHAT_FULL)
            continue
        if ref.url and left <= 0:
            refusals.append(UNREACHABLE)
            continue
        try:
            meta = _keep_one(ref, folder, describe(ref.kind), min(left, ITEM_DEADLINE_S), reach)
        except MediaTooLarge as exc:
            items.append(_too_large(ref, describe(ref.kind), exc.limit))
            continue
        except (MediaRefused, OSError) as exc:
            logger.warning(
                "A %s from %s was not kept for chat %s: %s",
                ref.kind,
                _host(ref.url) if ref.url else "a connector's answer",
                conversation_id,
                exc,
            )
            refusals.append(exc.cause if isinstance(exc, MediaRefused) else UNREACHABLE)
            continue
        known[source] = meta
        items.append(_ready(conversation_id, meta))
    return Kept(tuple(items), tuple(refusals))


def _too_large(ref: MediaRef, alt: str, limit: int) -> MediaItem:
    return MediaItem(
        id=secrets.token_urlsafe(16),
        kind=ref.kind,
        mime=ref.media_type,
        alt=alt,
        state=TOO_LARGE,
        limit=limit,
    )


def stored(conversation_id: int, media_id: str) -> Stored | None:
    """The file kept under ``media_id`` in this chat, or None.

    Args:
        conversation_id: The chat, already checked to be the caller's.
        media_id: The id from the request, checked here before any path is built.
    """
    if not isinstance(media_id, str) or not _ID.fullmatch(media_id):
        return None
    try:
        folder = conversation_folder(conversation_id)
    except (TypeError, ValueError):
        return None
    meta = _read_meta(folder, media_id)
    if meta is None:
        return None
    mime = str(meta["mime"])
    return Stored(
        path=folder / f"{media_id}{_ENDINGS[mime]}",
        mime=mime,
        kind=MEDIA_TYPES[mime],
        alt=str(meta.get("alt") or ""),
    )


def forget_conversation(conversation_id: int) -> bool:
    """Remove a deleted chat's media folder and the addresses its connectors named.

    Returns:
        False when the folder could not be removed.
    """
    try:
        folder = conversation_folder(conversation_id)
    except (TypeError, ValueError):
        return False
    media_links.forget(conversation_id)
    if not folder.exists():
        return True
    try:
        shutil.rmtree(folder)
    except OSError:
        logger.exception("Could not remove the media of deleted chat %s", conversation_id)
        return False
    return True


def counted(kinds: Iterable[str]) -> str:
    """Items counted by kind, for example ``2 images and 1 video``."""
    counts: dict[str, int] = {}
    for kind in kinds:
        counts[kind] = counts.get(kind, 0) + 1
    return " and ".join(f"{n} {kind}{'' if n == 1 else 's'}" for kind, n in counts.items())


def note_for_model(kept: Kept, named: Sequence[MediaRef] = ()) -> str:
    """What the model is told about the media of one answer; empty when there was none.

    Args:
        kept: What became of the media the answer marked as media.
        named: The media addresses its text names, none of them shown, which
            ``show_media`` can show.
    """
    shown = [item for item in kept.items if item.state == READY]
    large = [item for item in kept.items if item.state == TOO_LARGE]
    notes: list[str] = []
    if shown:
        notes.append(
            f"The operator sees {counted(item.kind for item in shown)} from this answer in the "
            "chat, under your reply. Refer to them in words: do not repeat their links and do "
            "not call show_media for them."
        )
    if large:
        notes.append(
            f"{counted(item.kind for item in large)} {'was' if len(large) == 1 else 'were'} too "
            "large to show in the chat; give the operator the link from content."
        )
    if kept.refused:
        notes.append(
            f"{kept.refused} item(s) could not be shown in the chat; give the operator the "
            "link from content if they need it."
        )
    if named:
        notes.append(
            f"{'' if kept.items else 'Nothing from this answer is in the chat. '}Its text names "
            f"{counted(ref.kind for ref in named)} by address, not shown. If one is the output "
            "the operator asked for, call show_media with that address. Never show an example, "
            "a sample or a thumbnail, and say something is on screen only after show_media "
            "says so."
        )
    return " ".join(notes)
