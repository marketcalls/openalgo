"""The pages of connectors' views, kept so a chat shows them again after a reload.

A connector tool that ships its own view (``services/agent/mcp/apps.py``) has
its page read once per call and kept here, under
``db/attachments/agent_apps/<conversation id>/<digest>.json``, with the
connector it came from and the hosts it declared. The same page from the same
connector is kept once per chat, however many calls show it. The chat reads it
from ``/agent/api/apps/<conversation id>/<digest>`` (``blueprints/agent_apps.py``).

Security invariants
-------------------

* **A page is never served as a page.** It is kept and sent back as JSON, and
  the chat writes it into a sandboxed frame whose origin is opaque, so it never
  runs on OpenAlgo's own origin.
* **A page is reached only through its chat.** Paths are built from the chat's
  number and a digest checked against :data:`_DIGEST`, never from a name a
  request sends.
* **The connector is the page's.** The record names the connector whose tool
  listed the page, so a view's calls (``blueprints/agent_apps.py``) reach that
  connector and no other.
* **Bounded.** At most :data:`MAX_PER_CONVERSATION` pages in one chat, each at
  most :data:`~services.agent.mcp.apps.MAX_HTML_BYTES`.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from services.agent.mcp.apps import MAX_DOMAINS, MAX_HTML_BYTES, ViewPage
from utils.logging import get_logger

logger = get_logger(__name__)

__all__ = [
    "APPS_ROOT",
    "MAX_PER_CONVERSATION",
    "KeptPage",
    "forget_conversation",
    "keep",
    "stored",
]

PROJECT_ROOT = Path(__file__).resolve().parents[2]

APPS_ROOT = PROJECT_ROOT / "db" / "attachments" / "agent_apps"

MAX_PER_CONVERSATION = 50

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
    """

    server: str
    uri: str
    html: str
    connect_domains: tuple[str, ...]
    resource_domains: tuple[str, ...]
    border: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "server": self.server,
            "uri": self.uri,
            "html": self.html,
            "connect_domains": list(self.connect_domains),
            "resource_domains": list(self.resource_domains),
            "border": self.border,
        }


def _folder(conversation_id: int) -> Path | None:
    if isinstance(conversation_id, bool) or not isinstance(conversation_id, int):
        return None
    return APPS_ROOT / str(conversation_id) if conversation_id > 0 else None


def _record(server: str, page: ViewPage) -> bytes:
    return json.dumps(
        KeptPage(
            server=server,
            uri=page.uri,
            html=page.html,
            connect_domains=page.connect_domains[:MAX_DOMAINS],
            resource_domains=page.resource_domains[:MAX_DOMAINS],
            border=page.border,
        ).as_dict(),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def keep(conversation_id: int, server: str, page: ViewPage) -> str | None:
    """Keep one view's page for a chat.

    Args:
        conversation_id: The chat's number.
        server: The key of the connector whose tool listed the page.
        page: The page, as :func:`services.agent.mcp.apps.read_view` read it.

    Returns:
        The page's digest, or None when the chat is full or the disk refused.
    """
    folder = _folder(conversation_id)
    if folder is None or not _KEY.fullmatch(server or ""):
        return None
    if len(page.html.encode("utf-8")) > MAX_HTML_BYTES:
        return None
    body = _record(server, page)
    digest = hashlib.sha256(body).hexdigest()
    target = folder / f"{digest}.json"
    try:
        if target.exists():
            return digest
        folder.mkdir(parents=True, exist_ok=True)
        if sum(1 for _ in folder.glob("*.json")) >= MAX_PER_CONVERSATION:
            logger.warning(
                "Chat %s keeps %d view pages already", conversation_id, MAX_PER_CONVERSATION
            )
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
        logger.exception("Could not keep a view page for chat %s", conversation_id)
        return None
    return digest


def _strings(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(item for item in value[:MAX_DOMAINS] if isinstance(item, str))


def stored(conversation_id: int, digest: Any) -> KeptPage | None:
    """The page kept under ``digest`` for this chat, or None.

    Args:
        conversation_id: The chat, already checked to be the caller's.
        digest: The digest from the request, checked here before any path is built.
    """
    folder = _folder(conversation_id)
    if folder is None or not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
        return None
    try:
        raw = (folder / f"{digest}.json").read_bytes()
    except FileNotFoundError:
        return None
    except OSError:
        logger.warning("A view page of chat %s could not be read", conversation_id)
        return None
    try:
        record = json.loads(raw.decode("utf-8"))
    except ValueError:
        logger.warning("A view page of chat %s is unreadable", conversation_id)
        return None
    if not isinstance(record, dict):
        return None
    server, uri, html = record.get("server"), record.get("uri"), record.get("html")
    if not isinstance(server, str) or not isinstance(uri, str) or not isinstance(html, str):
        return None
    return KeptPage(
        server=server,
        uri=uri,
        html=html,
        connect_domains=_strings(record.get("connect_domains")),
        resource_domains=_strings(record.get("resource_domains")),
        border=record.get("border") is not False,
    )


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
