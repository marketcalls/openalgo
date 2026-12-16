"""The pages of connectors' views, kept so a chat shows them again after a reload.

A connector tool that ships its own view (``services/agent/mcp/apps.py``) has
its page read once per call and kept here, under
``db/attachments/agent_apps/<conversation id>/<digest>.json``, with the
connector it came from, a fingerprint of that connector's address and the hosts
it declared. The same page from the same connector is kept once per chat,
however many calls show it. The chat reads it from
``/agent/api/apps/<conversation id>/<digest>`` (``blueprints/agent_apps.py``).

The input and result each call gives its view are kept beside the pages, under
``calls/<digest>.json``, so a stored turn holds only their digest.

Security invariants
-------------------

* **A page is never served as a page.** It is kept and sent back as JSON, and
  the chat writes it into a sandboxed frame whose origin is opaque, so it never
  runs on OpenAlgo's own origin.
* **A page is reached only through its chat.** Paths are built from the chat's
  number and a digest checked against :data:`_DIGEST`, never from a name a
  request sends.
* **The connector is the page's.** The record names the connector whose tool
  listed the page and the address it had then (:func:`origin_of`), so a view's
  calls (``blueprints/agent_apps.py``) reach that connector at that address and
  nothing else.
* **Bounded.** At most :data:`MAX_PER_CONVERSATION` pages in one chat, each at
  most :data:`~services.agent.mcp.apps.MAX_HTML_BYTES`, and at most
  :data:`MAX_CALLS_PER_CONVERSATION` calls' data, each at most
  :data:`~services.agent.mcp.apps.MAX_VIEW_DATA_BYTES`.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from services.agent.mcp.apps import MAX_DOMAINS, MAX_HTML_BYTES, MAX_VIEW_DATA_BYTES, ViewPage
from utils.logging import get_logger

logger = get_logger(__name__)

__all__ = [
    "APPS_ROOT",
    "MAX_CALLS_PER_CONVERSATION",
    "MAX_PER_CONVERSATION",
    "KeptPage",
    "forget_conversation",
    "keep",
    "keep_call",
    "origin_of",
    "stored",
    "stored_call",
]

PROJECT_ROOT = Path(__file__).resolve().parents[2]

APPS_ROOT = PROJECT_ROOT / "db" / "attachments" / "agent_apps"

MAX_PER_CONVERSATION = 50
MAX_CALLS_PER_CONVERSATION = 400

_CALLS = "calls"

_DIGEST = re.compile(r"[0-9a-f]{64}")
_KEY = re.compile(r"[a-z][a-z0-9_]{1,31}")


@dataclass(frozen=True)
class KeptPage:
    """One kept page, as the chat reads it.

    Attributes:
        server: The key of the connector whose tool listed it.
        uri: Its ``ui://`` address.
        html: The page.
        connect_domains: Hosts it declared it talks to, as the server sent them.
        resource_domains: Hosts it declared it loads from, as the server sent them.
        border: Whether it wants a border.
        origin: :func:`origin_of` the connector's address when the page was read.
    """

    server: str
    uri: str
    html: str
    connect_domains: tuple[str, ...]
    resource_domains: tuple[str, ...]
    border: bool
    origin: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "server": self.server,
            "uri": self.uri,
            "html": self.html,
            "connect_domains": list(self.connect_domains),
            "resource_domains": list(self.resource_domains),
            "border": self.border,
        }


def origin_of(url: str) -> str:
    """A fingerprint of a connector's address, kept with each page it sent."""
    return hashlib.sha256(url.strip().encode("utf-8")).hexdigest()


def _folder(conversation_id: int) -> Path | None:
    if isinstance(conversation_id, bool) or not isinstance(conversation_id, int):
        return None
    return APPS_ROOT / str(conversation_id) if conversation_id > 0 else None


def _encoded(record: Mapping[str, Any]) -> bytes:
    return json.dumps(
        record, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str
    ).encode("utf-8")


def _record(server: str, page: ViewPage, origin: str) -> bytes:
    return _encoded(
        {
            **KeptPage(
                server=server,
                uri=page.uri,
                html=page.html,
                connect_domains=page.connect_domains[:MAX_DOMAINS],
                resource_domains=page.resource_domains[:MAX_DOMAINS],
                border=page.border,
                origin=origin,
            ).as_dict(),
            "origin": origin,
        }
    )


def _write(folder: Path, body: bytes, most: int, what: str, conversation_id: int) -> str | None:
    """Write ``body`` under its digest in ``folder``, unless it holds ``most`` already."""
    digest = hashlib.sha256(body).hexdigest()
    target = folder / f"{digest}.json"
    try:
        if target.exists():
            return digest
        folder.mkdir(parents=True, exist_ok=True)
        if sum(1 for _ in folder.glob("*.json")) >= most:
            logger.warning("Chat %s keeps %d view %s already", conversation_id, most, what)
            return None
        handle, temporary = tempfile.mkstemp(dir=folder, suffix=".part")
        try:
            with os.fdopen(handle, "wb") as out:
                out.write(body)
            os.replace(temporary, target)
        except OSError:
            Path(temporary).unlink(missing_ok=True)
            raise
    except OSError:
        logger.exception("Could not keep view %s for chat %s", what, conversation_id)
        return None
    return digest


def keep(conversation_id: int, server: str, page: ViewPage, origin: str) -> str | None:
    """Keep one view's page for a chat.

    Args:
        conversation_id: The chat's number.
        server: The key of the connector whose tool listed the page.
        page: The page, as :func:`services.agent.mcp.apps.read_view` read it.
        origin: :func:`origin_of` the connector's address now.

    Returns:
        The page's digest, or None when the chat is full or the disk refused.
    """
    folder = _folder(conversation_id)
    if folder is None or not _KEY.fullmatch(server or "") or not _DIGEST.fullmatch(origin):
        return None
    if len(page.html.encode("utf-8")) > MAX_HTML_BYTES:
        return None
    body = _record(server, page, origin)
    return _write(folder, body, MAX_PER_CONVERSATION, "pages", conversation_id)


def keep_call(conversation_id: int, data: Mapping[str, Any]) -> str | None:
    """Keep the input and result one call gives its view.

    Args:
        conversation_id: The chat's number.
        data: ``{"input": ..., "result": ...}``, as
            :func:`services.agent.mcp.apps.view_data` cut them to fit.

    Returns:
        Their digest, or None when they are too large, the chat is full or the
        disk refused.
    """
    folder = _folder(conversation_id)
    if folder is None:
        return None
    body = _encoded({"input": data.get("input", {}), "result": data.get("result", {})})
    if len(body) > MAX_VIEW_DATA_BYTES + 1024:
        return None
    return _write(folder / _CALLS, body, MAX_CALLS_PER_CONVERSATION, "calls", conversation_id)


def _strings(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(item for item in value[:MAX_DOMAINS] if isinstance(item, str))


def _read(folder: Path | None, digest: Any, what: str) -> dict[str, Any] | None:
    """The record kept under ``digest`` in ``folder``, checked before any path is built."""
    if folder is None or not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
        return None
    try:
        raw = (folder / f"{digest}.json").read_bytes()
    except FileNotFoundError:
        return None
    except OSError:
        logger.warning("A view %s in %s could not be read", what, folder.name)
        return None
    try:
        record = json.loads(raw.decode("utf-8"))
    except ValueError:
        logger.warning("A view %s in %s is unreadable", what, folder.name)
        return None
    return record if isinstance(record, dict) else None


def stored(conversation_id: int, digest: Any) -> KeptPage | None:
    """The page kept under ``digest`` for this chat, or None.

    Args:
        conversation_id: The chat, already checked to be the caller's.
        digest: The digest from the request, checked here before any path is built.
    """
    record = _read(_folder(conversation_id), digest, "page")
    if record is None:
        return None
    server, uri, html = record.get("server"), record.get("uri"), record.get("html")
    origin = record.get("origin")
    if not all(isinstance(value, str) for value in (server, uri, html, origin)):
        return None
    return KeptPage(
        server=str(server),
        uri=str(uri),
        html=str(html),
        connect_domains=_strings(record.get("connect_domains")),
        resource_domains=_strings(record.get("resource_domains")),
        border=record.get("border") is not False,
        origin=str(origin),
    )


def stored_call(conversation_id: int, digest: Any) -> dict[str, Any] | None:
    """The input and result kept under ``digest`` for this chat, or None.

    Args:
        conversation_id: The chat, already checked to be the caller's.
        digest: The digest from the request, checked here before any path is built.
    """
    folder = _folder(conversation_id)
    record = _read(folder / _CALLS if folder is not None else None, digest, "call")
    if record is None:
        return None
    given, result = record.get("input"), record.get("result")
    return {
        "input": given if isinstance(given, dict) else {},
        "result": result if isinstance(result, dict) else {"content": []},
    }


def forget_conversation(conversation_id: int) -> bool:
    """Remove a deleted chat's view pages.

    Returns:
        False when the folder could not be removed.
    """
    folder = _folder(conversation_id)
    if folder is None:
        return False
    if not folder.exists():
        return True
    try:
        shutil.rmtree(folder)
    except OSError:
        logger.exception("Could not remove the view pages of deleted chat %s", conversation_id)
        return False
    return True
