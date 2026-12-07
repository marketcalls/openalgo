"""A chat app message answered by the trader's bot: the part every app shares.

A message from a paired account goes to the chat its pairing points at, or to
a new chat under the pairing's bot, titled from the words. The words are the
trader's own, stored as if typed on the page. The bridge follows the turn to
its end, says it is working meanwhile, and hands the app what the trader
should read: the answer, any questions the bot asked, and a call that waits
on their approval.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from typing import Any, Protocol

from flask import Flask

from database import agent_db
from database.agent_db import ChannelAccount
from services.agent import bots, live_turns
from services.agent.unattended import ChannelTurnStarter
from utils.db_sessions import session_cleanup
from utils.logging import get_logger
from utils.runtime import spawn_background

logger = get_logger(__name__)

TITLE_CHARS = 80
WORKING_EVERY_SECONDS = 4.0

BUSY = "Your bot is still answering. Wait for its answer, or send /stop to stop it."
NOT_CONNECTED = "OpenAlgo is still starting. Send it again in a moment."
NO_ANSWER = "The bot ended without an answer."
FAILED = "OpenAlgo could not answer this message. Try again in a moment."
WAITS_ON_PAGE = "It waits on your approval of {what}. Approve or deny it in the chat in OpenAlgo."


class Messenger(Protocol):
    """How the bridge talks back to the app the message came from."""

    def say(self, text: str) -> None:
        """Send ``text`` to the trader."""

    def working(self) -> None:
        """Show the trader the bot is working, for the next few seconds."""


@dataclass
class Reading:
    """What a turn's frames say, gathered as they come."""

    text: list[str] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)
    error: str | None = None

    def answer(self) -> str:
        parts = ["".join(self.text).strip(), *self.questions]
        if self.error:
            parts.append(self.error)
        return "\n\n".join(part for part in parts if part) or NO_ANSWER


@dataclass
class _Connection:
    app: Flask | None = None
    start: ChannelTurnStarter | None = None


_connection = _Connection()


def connect(app: Flask, start_turn: ChannelTurnStarter) -> None:
    """Let chat apps start turns. Called once, when the app starts."""
    _connection.app = app
    _connection.start = start_turn


def frames_of(chunks: Iterable[str]) -> Iterator[dict[str, Any]]:
    """The frames of a turn's ``data:`` chunks; comment lines and anything unreadable are skipped."""
    for chunk in chunks:
        if not chunk.startswith("data: "):
            continue
        try:
            frame = json.loads(chunk[len("data: ") :])
        except ValueError:
            continue
        if isinstance(frame, dict):
            yield frame


def question_lines(frame: dict[str, Any]) -> str:
    """The questions the bot asked, with their options numbered, to answer in a reply."""
    lines: list[str] = []
    for asked in frame.get("questions") or ():
        lines.append(str(asked.get("question") or "").strip())
        for number, option in enumerate(asked.get("options") or (), start=1):
            lines.append(f"{number}. {option.get('label', '')}")
    return "\n".join(line for line in lines if line)


def waits_line(frame: dict[str, Any]) -> str:
    """What a call waiting on the trader's approval is, in one line."""
    if frame.get("type") == "engine_request":
        what = str(frame.get("summary") or frame.get("tool") or "a call")
    else:
        names = [str(item.get("tool_name") or "a call") for item in frame.get("requirements") or ()]
        what = ", ".join(names) or "a call"
    return WAITS_ON_PAGE.format(what=what.rstrip("."))


def read(frames: Iterable[dict[str, Any]], messenger: Messenger) -> Reading:
    """Gather a turn's frames to its end, telling the trader at once what waits on them."""
    reading = Reading()
    for frame in frames:
        kind = frame.get("type")
        if kind == "token":
            reading.text.append(str(frame.get("delta") or ""))
        elif kind == "question":
            reading.questions.append(question_lines(frame))
        elif kind in ("confirm", "engine_request"):
            messenger.say(waits_line(frame))
        elif kind == "error":
            reading.error = str(frame.get("message") or FAILED)
        elif kind == "done":
            break
    return reading


def chat_for(link: dict[str, Any], words: str) -> int:
    """The chat a paired account's message goes to: the one it points at, else a new one.

    Raises:
        RuntimeError: A new chat could not be opened.
    """
    user_id = str(link["user_id"])
    pointed = link.get("conversation_id")
    if pointed is not None:
        row = agent_db.get_conversation(int(pointed), user_id)
        if row is not None and row.bot_id == link.get("bot_id"):
            return int(pointed)
    created, failure = agent_db.create_conversation(
        user_id, title=" ".join(words.split())[:TITLE_CHARS], bot_id=link.get("bot_id")
    )
    if created is None:
        raise RuntimeError(failure or "Could not open a chat")
    agent_db.point_channel(user_id, str(link["kind"]), link.get("bot_id"), int(created["id"]))
    return int(created["id"])


def _keep_working(messenger: Messenger, stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            messenger.working()
        except Exception:
            logger.exception("Could not show the bot working")
        stop.wait(WORKING_EVERY_SECONDS)


def answer(account: ChannelAccount, words: str, messenger: Messenger) -> None:
    """Answer one message from ``account``; a message from an account not paired is ignored.

    Never raises: what went wrong is told to the trader.
    """
    start = _connection.start
    if start is None:
        messenger.say(NOT_CONNECTED)
        return
    try:
        link = agent_db.channel_link(account.kind, account.external_id, account.chat_id)
        if link is None:
            return
        user_id = str(link["user_id"])
        conversation_id = chat_for(link, words)
        if live_turns.busy(conversation_id, user_id):
            messenger.say(BUSY)
            return
        followed = start(user_id, conversation_id, words, bool(link.get("trading")))
    except Exception:
        logger.exception("Could not start a turn from %s", account.kind)
        messenger.say(FAILED)
        return
    if followed.frames is None:
        messenger.say(BUSY if followed.start.busy else followed.start.reason or FAILED)
        return
    stop = threading.Event()
    spawn_background(lambda: _keep_working(messenger, stop), "AgentChatWorking")
    try:
        reading = read(frames_of(followed.frames), messenger)
    except Exception:
        logger.exception("Could not follow a turn from %s", account.kind)
        reading = Reading(error=FAILED)
    finally:
        stop.set()
        close = getattr(followed.frames, "close", None)
        if close is not None:
            close()
    messenger.say(reading.answer())


def take(account: ChannelAccount, words: str, messenger: Messenger) -> None:
    """Answer a message off the app's own thread, inside the web app."""
    app = _connection.app

    def run() -> None:
        if app is None:
            messenger.say(NOT_CONNECTED)
            return
        with app.app_context(), session_cleanup():
            answer(account, words, messenger)

    spawn_background(run, f"AgentChat-{account.kind}")


def new_chat(link: dict[str, Any]) -> str:
    """Make the pairing's next message open a new chat with its bot; the bot's name."""
    agent_db.point_channel(str(link["user_id"]), str(link["kind"]), link.get("bot_id"), None)
    return _name_of(link.get("bot_id"), str(link["user_id"]))


def stop_turn(link: dict[str, Any]) -> bool:
    """Stop the turn running in the pairing's chat: whether one was running."""
    pointed = link.get("conversation_id")
    user_id = str(link["user_id"])
    if pointed is None or not live_turns.busy(int(pointed), user_id):
        return False
    live_turns.stop(int(pointed), user_id)
    return True


@dataclass(frozen=True)
class BotChoice:
    """A bot the trader can talk to from the app: its id (None for the built-in) and name."""

    bot_id: int | None
    name: str


def bot_choices(user_id: str) -> list[BotChoice]:
    """The bots the trader can switch to, the built-in one first; archived ones are left out."""
    own = [
        BotChoice(int(row["id"]), str(row["name"]))
        for row in agent_db.list_bots(user_id)
        if not row.get("archived")
    ]
    return [BotChoice(None, bots.builtin_name()), *own]


def switch_bot(link: dict[str, Any], bot_id: int | None) -> str | None:
    """Point the pairing at a new chat with ``bot_id``: its name, or None when it is not theirs."""
    user_id = str(link["user_id"])
    chosen = next((bot for bot in bot_choices(user_id) if bot.bot_id == bot_id), None)
    if chosen is None:
        return None
    agent_db.point_channel(user_id, str(link["kind"]), bot_id, None)
    return chosen.name


def _name_of(bot_id: int | None, user_id: str) -> str:
    try:
        found = bots.by_id(bot_id, user_id)
    except bots.BotUnreadable:
        found = None
    return found.name if found is not None else bots.builtin_name()
