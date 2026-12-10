"""What a connector's answer puts in the chat, and ``show_media``, the bot's own choice.

Two ways in, and no third
-------------------------

* **What the server marks as media is shown by itself**
  (:func:`services.agent.media_found.in_answer`): an ``image`` or ``audio``
  block with data, a ``resource`` with a media blob, and a ``resource_link`` or
  ``resource`` address whose declared type, or else its ending, is kept here.
  A server that sends one of these has said it is the output.
* **An address in the answer's text is shown only when the bot chooses it.**
  It is recorded for the chat (:mod:`services.agent.media_links`) and shown
  when the bot calls ``show_media`` with it, because the operator asked for
  what it holds. A schema's sample output, a search result's thumbnail and a
  documentation page's picture stay out of the chat.

Either way the item is kept by :func:`services.agent.media_store.keep`, with
every guard it has, on the hub, and reaches the chat as a
:class:`~services.agent.frames.Media` frame on the run's sink, never through
the model; Telegram and WhatsApp send what that frame carries. The model is
told what is on screen and what is not.

Security invariant: this module is the only one that builds a ``Media`` frame,
and every item in one came from a connector's answer: a block or link the
answer marked as media, or an address it named that the bot picked by its
exact text.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from services.agent import media_found, media_links, media_store, viz_sink
from services.agent.frames import Media
from services.agent.mcp.client import ToolResult
from services.agent.mcp.registry import Connector
from services.agent.tools.base import call_on_hub
from utils import real_threading
from utils.logging import get_logger

logger = get_logger(__name__)

__all__ = ["HUB_MARGIN_S", "SHOW_MEDIA_TOOL", "Chat", "answer_media", "chat_of", "show_chosen"]

SHOW_MEDIA_TOOL = "show_media"

#: Seconds past the media budget the agent's thread waits for the hub: one more
#: connect and read timeout, since a fetch checks its deadline between reads.
HUB_MARGIN_S = 30.0

NO_CHAT = "Not shown: this conversation has no chat to show media in. Give the operator the link."
NOT_OFFERED = (
    "Not shown: show_media shows only an image, video or audio address a connector answered "
    "with earlier in this conversation, copied exactly as the answer gave it. This address is "
    "not one, so nothing was fetched and nothing is on screen."
)
NOT_IN_TIME = (
    "Not shown: OpenAlgo could not fetch it in time, and nothing is on screen. Give the "
    "operator the link."
)
SHOWN = (
    "Shown in the chat: the {noun}, {size}. The operator sees it under your reply: refer to it "
    "in words, do not repeat its link and do not call show_media for it again."
)
TOO_LARGE = (
    "Not shown: the {noun} is larger than the {limit} MB this OpenAlgo shows, and the chat says "
    "so in its place. Give the operator the link."
)
REFUSED = {
    media_store.CHAT_FULL: (
        f"Not shown: this chat already holds {media_store.MAX_PER_CONVERSATION} media items, "
        "the most one chat keeps. Give the operator the link, or suggest a new chat."
    ),
    media_store.NOT_MEDIA: (
        "Not shown: what that address holds is not an image, video or audio clip OpenAlgo shows "
        "(PNG, JPEG, WebP or GIF images, MP4, WebM or QuickTime video, MP3, WAV or Ogg audio). "
        "Give the operator the link."
    ),
    media_store.UNREACHABLE: (
        "Not shown: the {noun} could not be fetched from its host, and nothing is on screen. "
        "Give the operator the link."
    ),
}


@dataclass(frozen=True, slots=True)
class Chat:
    """Where a run's media goes.

    Attributes:
        conversation_id: The chat's number.
        sink: The run's sink, which carries the ``media`` frame to the chat.
    """

    conversation_id: int
    sink: list[viz_sink.VizEntry]


def chat_of(context: Any, conversation_id: Any) -> Chat | None:
    """The chat a run shows media in, or None when it has no chat or no sink."""
    number = media_store.conversation_number(conversation_id)
    sink = viz_sink.sink_of(context)
    return Chat(number, sink) if number is not None and sink is not None else None


def _keep(
    chat: Chat, refs: Sequence[media_found.MediaRef], describe: Callable[[str], str], label: str
) -> media_store.Kept | None:
    """Keep ``refs`` on the hub and send what was kept to the chat; None when it failed."""
    try:
        kept: media_store.Kept = call_on_hub(
            media_store.keep,
            refs,
            conversation_id=chat.conversation_id,
            describe=describe,
            hub_wait=media_store.ANSWER_BUDGET_S + HUB_MARGIN_S,
        )
    except (real_threading.HubQueueFull, TimeoutError):
        logger.warning("Media for %s was not kept in time", label)
        return None
    except Exception:
        logger.exception("Could not keep media for %s", label)
        return None
    if kept.items:
        frame = Media(items=tuple(item.as_dict() for item in kept.items))
        viz_sink.emit_frame(chat.sink, tool=label, frame=frame)
    return kept


def answer_media(
    chat: Chat | None, connector: Connector, arguments: dict[str, Any], result: ToolResult
) -> str:
    """Show what one answer marks as media, and record the addresses its text names.

    Args:
        chat: Where the run shows media, or None.
        connector: The connector that answered.
        arguments: The arguments the call sent.
        result: The answer.

    Returns:
        What the model is told about them; empty when there are none or no chat.
    """
    if chat is None or not (result.media or result.links):
        return ""
    title = connector.spec.title

    def describe(kind: str) -> str:
        return media_found.alt_text(arguments, kind, title)

    offered = tuple(media_links.Offered(ref, describe(ref.kind)) for ref in result.links)
    media_links.record(chat.conversation_id, offered)
    kept: media_store.Kept | None = media_store.Kept()
    if result.media:
        kept = _keep(chat, result.media, describe, connector.key)
    if kept is None:
        kept = media_store.Kept(refusals=(media_store.UNREACHABLE,) * len(result.media))
    marked = {ref.url for ref in result.media}
    named = [ref for ref in result.links if ref.url not in marked]
    return media_store.note_for_model(kept, named)


def _size(size: int) -> str:
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    return f"{max(1, round(size / 1024))} KB"


def _noun(kind: str) -> str:
    return "audio clip" if kind == media_found.AUDIO else kind


def _said(kept: media_store.Kept, kind: str) -> str:
    """What ``show_media`` answers about the one item it was asked for."""
    noun = _noun(kind)
    if kept.items and kept.items[0].state == media_store.READY:
        return SHOWN.format(noun=noun, size=_size(kept.items[0].size))
    if kept.items:
        return TOO_LARGE.format(noun=noun, limit=kept.items[0].limit // (1024 * 1024))
    cause = kept.refusals[0] if kept.refusals else media_store.UNREACHABLE
    return REFUSED[cause].format(noun=noun)


def show_chosen(chat: Chat | None, url: Any, caption: Any) -> str:
    """``show_media``: show one address a connector answered with in this chat.

    Args:
        chat: Where the run shows media, or None.
        url: The address the bot chose, as it wrote it.
        caption: The bot's description of it, or empty for the recorded one.

    Returns:
        One line for the model: what the operator now sees, or why nothing was shown.
    """
    if chat is None:
        return NO_CHAT
    offered = media_links.find(chat.conversation_id, url.strip()) if isinstance(url, str) else None
    if offered is None:
        return NOT_OFFERED
    alt = (media_found.one_line(caption) if isinstance(caption, str) else "") or offered.alt

    def describe(_kind: str) -> str:
        return alt

    kept = _keep(chat, (offered.ref,), describe, SHOW_MEDIA_TOOL)
    return NOT_IN_TIME if kept is None else _said(kept, offered.ref.kind)
