"""The images, videos and audio a connector's answer carries, and the addresses it names.

A connector that makes media (fal's image and video models, for one) answers a
``tools/call`` with the media itself, as a base64 block, with a link the MCP
structure marks as media, or with an address somewhere in its text. This module
reads both kinds of answer and nowhere else. It does no I/O:
:mod:`services.agent.media_store` fetches and keeps what is shown.

What the server marks as media (:func:`in_answer`) is shown by itself: an
``image`` or ``audio`` block with data, a ``resource`` with a media blob, and a
``resource_link`` or ``resource`` address whose declared type, or else its
ending, is one kept here. An address in the answer's text, in a resource's text
or in ``structuredContent`` (:func:`links_in_answer`) is never shown by itself:
a model's schema, a search result or a history listing names sample and
thumbnail addresses beside the real output, and nothing in the text says which
is which. Those addresses are only recorded, for the bot to choose from
(:mod:`services.agent.media_links`).

Security invariants
-------------------

* **Only the connector's answer is read.** The model's own reply is never
  scanned, so an address the model writes is never fetched or shown. The chat
  renders markdown images as nothing for the same reason (``Message.tsx``).
* **An address the call itself sent is not taken back.** A server may echo its
  arguments (the prompt, an input image) in its answer, and those are the
  model's words. An address found in the answer whose scheme, host and path
  appear in the call's arguments is dropped, whatever its query, from what is
  shown and from what is recorded.
* **https only, and only the listed types.** No SVG, which can carry script.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any
from urllib.parse import urlsplit

__all__ = [
    "AUDIO",
    "IMAGE",
    "MAX_LINKS_PER_ANSWER",
    "MAX_PER_ANSWER",
    "MEDIA_TYPES",
    "VIDEO",
    "MediaRef",
    "alt_text",
    "in_answer",
    "kind_of",
    "links_in_answer",
    "media_type",
    "one_line",
]

IMAGE = "image"
VIDEO = "video"
AUDIO = "audio"

#: Every media type this platform keeps, and its kind.
MEDIA_TYPES: Mapping[str, str] = MappingProxyType(
    {
        "image/png": IMAGE,
        "image/jpeg": IMAGE,
        "image/webp": IMAGE,
        "image/gif": IMAGE,
        "video/mp4": VIDEO,
        "video/webm": VIDEO,
        "video/quicktime": VIDEO,
        "audio/mpeg": AUDIO,
        "audio/wav": AUDIO,
        "audio/ogg": AUDIO,
    }
)

#: Other spellings servers send for the same types.
_ALIASES: Mapping[str, str] = MappingProxyType(
    {
        "image/jpg": "image/jpeg",
        "image/pjpeg": "image/jpeg",
        "audio/mp3": "audio/mpeg",
        "audio/x-wav": "audio/wav",
        "audio/wave": "audio/wav",
        "audio/vnd.wave": "audio/wav",
    }
)

#: The path endings an address is taken for when no type is declared for it.
_EXTENSIONS: Mapping[str, str] = MappingProxyType(
    {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".gif": "image/gif",
        ".mp4": "video/mp4",
        ".webm": "video/webm",
        ".mov": "video/quicktime",
    }
)

#: Most items one answer may show. A history listing can name dozens of past
#: generations, and every one would be a download.
MAX_PER_ANSWER = 8

#: Most addresses one answer's text may add to the chat's record. Recording one
#: fetches nothing, but a listing can name hundreds.
MAX_LINKS_PER_ANSWER = 32

#: Strings looked through inside ``structuredContent``, and how deep.
_MAX_STRINGS = 5000
_MAX_DEPTH = 8

#: Characters of a prompt kept as an item's description.
MAX_ALT_CHARS = 200

_URL = re.compile(r"https://[^\s\"'<>\\^`{|}\[\]()]+")
_TRAILING = ".,;:!?*_~"


@dataclass(frozen=True, slots=True)
class MediaRef:
    """One item found in an answer, not yet fetched or kept.

    Attributes:
        kind: ``image``, ``video`` or ``audio``.
        media_type: The type the answer declared, or its address's ending
            implies. What arrives must be of the same kind.
        url: The https address, exactly as the answer wrote it, or empty.
        data: The decoded bytes of a base64 block, or empty.
    """

    kind: str
    media_type: str
    url: str = ""
    data: bytes = field(default=b"", repr=False)


def media_type(value: Any) -> str | None:
    """A declared media type as one of :data:`MEDIA_TYPES`, or None.

    Args:
        value: A ``mimeType`` or ``Content-Type`` value, parameters allowed.
    """
    if not isinstance(value, str):
        return None
    bare = value.split(";", 1)[0].strip().lower()
    bare = _ALIASES.get(bare, bare)
    return bare if bare in MEDIA_TYPES else None


def kind_of(value: Any) -> str | None:
    """The kind of a declared media type, or None when it is not kept."""
    known = media_type(value)
    return MEDIA_TYPES[known] if known is not None else None


def _address(url: str) -> tuple[str, str, str] | None:
    """``(scheme, host, path)`` of an https address with no login, or None."""
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return None
    if parts.scheme != "https" or not host or parts.username or parts.password:
        return None
    return parts.scheme, host.lower(), parts.path


def _by_ending(url: str) -> str | None:
    address = _address(url)
    if address is None:
        return None
    path = address[2].lower()
    return next((kind for end, kind in _EXTENSIONS.items() if path.endswith(end)), None)


def _urls_in(text: str) -> Iterator[str]:
    for match in _URL.finditer(text.replace("\\/", "/")):
        url = match.group(0).rstrip(_TRAILING)
        if _address(url) is not None:
            yield url


def _strings(value: Any, depth: int = 0) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif depth < _MAX_DEPTH and isinstance(value, Mapping):
        for item in value.values():
            yield from _strings(item, depth + 1)
    elif depth < _MAX_DEPTH and isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item, depth + 1)


def _decoded(data: Any) -> bytes | None:
    if not isinstance(data, str) or not data:
        return None
    try:
        return base64.b64decode("".join(data.split()), validate=True)
    except (binascii.Error, ValueError):
        return None


def _block_data(declared: Any, data: Any) -> MediaRef | None:
    known = media_type(declared)
    decoded = _decoded(data)
    if known is None or not decoded:
        return None
    return MediaRef(MEDIA_TYPES[known], known, data=decoded)


def _linked(uri: Any, declared: Any) -> MediaRef | None:
    """A resource or resource link to fetch: its declared type, else its ending."""
    if not isinstance(uri, str) or _address(uri) is None:
        return None
    by_type = media_type(declared)
    by_end = _by_ending(uri)
    if by_type is not None and by_end is not None and MEDIA_TYPES[by_type] != MEDIA_TYPES[by_end]:
        return None
    chosen = by_type or by_end
    return MediaRef(MEDIA_TYPES[chosen], chosen, url=uri) if chosen is not None else None


def _in_text(text: str) -> Iterator[MediaRef]:
    for url in _urls_in(text):
        found = _by_ending(url)
        if found is not None:
            yield MediaRef(MEDIA_TYPES[found], found, url=url)


def _resource(item: Mapping[str, Any]) -> MediaRef | None:
    resource = item.get("resource")
    if not isinstance(resource, Mapping):
        return None
    declared = resource.get("mimeType")
    if resource.get("blob") is not None:
        return _block_data(declared, resource.get("blob"))
    return _linked(resource.get("uri"), declared)


def _marked(item: Mapping[str, Any]) -> MediaRef | None:
    """The media one content item is, by its MCP type, or None."""
    kind = item.get("type")
    if kind in (IMAGE, AUDIO):
        found = _block_data(item.get("mimeType"), item.get("data"))
        return found if found is not None and found.kind == kind else None
    if kind == "resource":
        return _resource(item)
    if kind == "resource_link":
        return _linked(item.get("uri"), item.get("mimeType"))
    return None


def _items(content: Any) -> Iterator[Mapping[str, Any]]:
    if isinstance(content, list):
        yield from (item for item in content if isinstance(item, Mapping))


def _texts(content: Any, structured: Any) -> Iterator[str]:
    """Every text an answer carries: its text items, its resources' text, its structured strings."""
    for item in _items(content):
        kind = item.get("type")
        if kind == "text" and isinstance(item.get("text"), str):
            yield item["text"]
        elif kind == "resource" and isinstance(item.get("resource"), Mapping):
            text = item["resource"].get("text")
            if isinstance(text, str):
                yield text
    for count, text in enumerate(_strings(structured)):
        if count >= _MAX_STRINGS:
            return
        yield text


def _sent_addresses(arguments: Any) -> set[tuple[str, str, str]]:
    """The ``(scheme, host, path)`` of every https address the call's arguments name."""
    try:
        said = json.dumps(arguments, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        said = str(arguments)
    found: set[tuple[str, str, str]] = set()
    for text in (said, *_strings(arguments)):
        for url in _urls_in(text):
            address = _address(url)
            if address is not None:
                found.add(address)
    return found


def _first(found: Iterable[MediaRef], arguments: Any, most: int) -> tuple[MediaRef, ...]:
    """Each address and each block once, none the call sent, at most ``most``."""
    sent = _sent_addresses(arguments)
    seen: set[str | bytes] = set()
    kept: list[MediaRef] = []
    for ref in found:
        if ref.url and _address(ref.url) in sent:
            continue
        key: str | bytes = ref.url or ref.data
        if key in seen:
            continue
        seen.add(key)
        kept.append(ref)
        if len(kept) >= most:
            break
    return tuple(kept)


def in_answer(content: Any, arguments: Any) -> tuple[MediaRef, ...]:
    """The media a ``tools/call`` answer marks as media, in the order it gives them.

    Args:
        content: The answer's ``content`` list.
        arguments: The arguments the call sent. An address they name is
            never taken back from the answer.

    Returns:
        At most :data:`MAX_PER_ANSWER` items, each address and each block once.
    """
    marked = (_marked(item) for item in _items(content))
    return _first((ref for ref in marked if ref is not None), arguments, MAX_PER_ANSWER)


def links_in_answer(content: Any, structured: Any, arguments: Any) -> tuple[MediaRef, ...]:
    """The media addresses an answer names in its text, never shown by themselves.

    Args:
        content: The answer's ``content`` list: its text items and its
            resources' text are read.
        structured: Its ``structuredContent``, or None: every string in it is read.
        arguments: The arguments the call sent. An address they name is
            never taken back from the answer.

    Returns:
        At most :data:`MAX_LINKS_PER_ANSWER` addresses whose path ends in a
        kept type, each once, in the order the answer names them.
    """
    named = (ref for text in _texts(content, structured) for ref in _in_text(text))
    return _first(named, arguments, MAX_LINKS_PER_ANSWER)


def _prompt(value: Any, depth: int = 0) -> str:
    """The first non-empty ``prompt`` string inside the arguments."""
    if depth > 4:
        return ""
    if isinstance(value, Mapping):
        prompt = value.get("prompt")
        if isinstance(prompt, str) and prompt.strip():
            return prompt
        items: Any = value.values()
    elif isinstance(value, (list, tuple)):
        items = value
    else:
        return ""
    for item in items:
        found = _prompt(item, depth + 1)
        if found:
            return found
    return ""


def one_line(text: str) -> str:
    """``text`` on one line, cut to at most :data:`MAX_ALT_CHARS` characters."""
    flat = " ".join(text.split())
    return flat if len(flat) <= MAX_ALT_CHARS else f"{flat[: MAX_ALT_CHARS - 3]}..."


def alt_text(arguments: Any, kind: str, source: str) -> str:
    """What an item shows as its description: the call's prompt, else what and whose it is.

    Args:
        arguments: The arguments the call sent.
        kind: The item's kind.
        source: The connector's title, for example ``fal``.

    Returns:
        At most :data:`MAX_ALT_CHARS` characters on one line.
    """
    prompt = one_line(_prompt(arguments))
    return prompt or f"{kind.capitalize()} from {source or 'a connector'}"
