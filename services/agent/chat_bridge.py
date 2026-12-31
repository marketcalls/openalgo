"""A chat app message answered by the trader's bot: the part every app shares.

A message from a paired account goes to the chat its pairing points at, or to
a new chat under the pairing's bot, titled from the words. The words are the
trader's own, stored as if typed on the page. One sent while that chat's turn
runs waits in the chat's queue, where the page can steer it in, and runs as
the next turn, answered here. The bridge follows the turn to
its end, says it is working meanwhile, and hands the app what the trader
should read: the answer, any questions the bot asked, each call that waits
on their approval, offered with Approve and Deny buttons, and the images and
videos the bot's connectors made, sent after the answer from the copies kept
on this server (:mod:`services.agent.media_store`).
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

from flask import Flask

from database import agent_db
from database.agent_db import ChannelAccount
from services.agent import (
    bots,
    channel_approvals,
    data_shapes,
    data_text,
    inbox,
    live_turns,
    media_store,
    switches,
)
from services.agent.backtest import card as backtest_card
from services.agent.channel_approvals import Waiting
from services.agent.commands import asking as command_asking
from services.agent.engines import approvals as engine_approvals
from services.agent.frames import prose_after_step
from services.agent.tools import flow_gen, openscript_gen, skill_card, strategy_gen
from services.agent.tools.mcp import CONNECTOR_CARD, MCP_ACTION_TOOL
from services.agent.tools.orders import MUTATING_TOOLS
from services.agent.tools.routines import CODE_TOOL, DELETE_TOOL, RESUME_TOOL
from services.agent.unattended import (
    ChannelResume,
    ChannelResumeStarter,
    ChannelTurnStarter,
    FollowedTurn,
)
from utils.config import build_external_url
from utils.db_sessions import session_cleanup
from utils.logging import get_logger
from utils.runtime import spawn_background

logger = get_logger(__name__)

TITLE_CHARS = 80
WORKING_EVERY_SECONDS = 4.0
ARGS_CHARS = 1500
#: Most images, videos or audio clips one answer sends to a chat app.
MAX_MEDIA_SENT = 4

BUSY = "Your bot is still answering. Wait for its answer, or send /stop to stop it."
QUEUED = "Your bot is still answering. It reads this next. Send /stop to stop it and read this now."
QUESTION_NOT_OPEN = (
    "That report is still waiting for its chat in OpenAlgo to finish a reply, so its question "
    "is not open yet. Send your answer again in a minute."
)
NOT_CONNECTED = "OpenAlgo is still starting. Send it again in a moment."
NO_ANSWER = "The bot ended without an answer."
DRAWN = "This answer also has a chart or view, which shows in OpenAlgo's chat."
FAILED = "OpenAlgo could not answer this message. Try again in a moment."
PAUSED_HERE = "{bot} is paused here. Turn it back on in OpenAlgo, Agent settings, Chat apps."
OFF_HERE = "{app} is off for {bot}, so this request waits in OpenAlgo: {url}"
ASKED_ANOTHER = (
    "This request was sent to another account, paired here before yours. "
    "Answer it in OpenAlgo's Inbox: {url}"
)
ASKED_BEFORE_LINKING = (
    "This request was sent before WhatsApp was linked again. Answer it in OpenAlgo's Inbox: {url}"
)
APP_NAMES = {
    "telegram": "Telegram",
    "whatsapp": "WhatsApp",
    "slack": "Slack",
    "discord": "Discord",
}
ASKS = "Your bot asks to:\n{what}\n\nApprove it?"
LACKS = (
    "Your bot asks to:\n{what}\n\nIt lacks {missing}, so it cannot be approved. "
    "Deny it, or answer it in the chat in OpenAlgo."
)
TOO_LONG = (
    "Your bot asks to:\n{what}\n\nIt is too long to show here in full, so it cannot be "
    "approved here. Deny it, or answer it in the chat in OpenAlgo."
)
READ_CODE = (
    "Your bot asks to:\n{what}\n\nOpen OpenAlgo to read all of it and approve it there. "
    "You can deny it here."
)
LEVEL_LINE = "Approval level in this chat: {level}."
SAVES_CODE = "Save Python code for a routine"
DELETE_GOES = "It stops running, and its run history goes with it."
#: Calls that save what the trader reads whole before approving: approved in OpenAlgo only.
SAVE_TOOLS = frozenset({strategy_gen.SAVE_TOOL, openscript_gen.SAVE_TOOL, flow_gen.SAVE_TOOL})
KIND_WORDS = {"code": "Code", "ai": "AI", "check": "Check then AI"}
MORE_MEDIA = "More images or videos from this answer are in the chat in OpenAlgo."
MEDIA_NOT_SENT = (
    "Some images or videos from this answer could not be sent here. "
    "They are in the chat in OpenAlgo."
)
APPROVED = "Approved. Your bot goes on."
DENIED = "Denied. Your bot is told."
ENDED = "That request has ended, or was answered already."
SAVED = "Approved, and saved: your bot runs this exact command without asking from now on."
NOT_SAVED = "OpenAlgo could not save that command. Approve or deny it in the chat in OpenAlgo."


class Messenger(Protocol):
    """How the bridge talks back to the app the message came from."""

    def say(self, text: str) -> None:
        """Send ``text`` to the trader."""

    def working(self) -> None:
        """Show the trader the bot is working, for the next few seconds."""

    def ask(self, text: str, token: str, can_approve: bool, can_save: bool = False) -> None:
        """Send all of ``text``, in parts when it is long, then Deny, and Approve when
        ``can_approve``, and Always allow when ``can_save`` too, all carrying ``token``.

        SECURITY: Approve approves every call ``text`` names, so no part of it is cut.
        """

    def show(self, media: media_store.Stored) -> bool:
        """Send one kept image, video or audio clip with its description; whether it went."""


@dataclass(frozen=True)
class Turn:
    """Whose turn the bridge follows, and where.

    ``account`` is the chat app account its cards go to
    (:func:`channel_approvals.account_key`).
    """

    user_id: str
    conversation_id: int
    trading: bool
    account: tuple[str, str] | None = None


@dataclass(frozen=True)
class _Paused:
    """A pairing switched off: whose, and the bot it points at."""

    user_id: str
    bot_id: int | None


def paused_here(bot_name: str) -> str:
    """The one line a message to a pairing switched off gets."""
    return PAUSED_HERE.format(bot=bot_name)


def off_here(link: dict[str, Any], token: str) -> str:
    """The one line an Approve or Deny pressed in a pairing switched off gets: where its
    request waits, its chat when the request is still held, else the Inbox."""
    user_id = str(link["user_id"])
    waiting = channel_approvals.peek(token, user_id)
    path = "/agent/inbox" if waiting is None else f"/agent/c/{waiting.conversation_id}"
    return OFF_HERE.format(
        app=APP_NAMES.get(str(link.get("kind")), "This chat app"),
        bot=bots.name_of(link.get("bot_id"), user_id),
        url=build_external_url(path),
    )


@dataclass
class Reading:
    """What a turn's frames say, gathered as they come."""

    text: list[str] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)
    settings: list[str] = field(default_factory=list)
    cards: list[str] = field(default_factory=list)
    media: list[str] = field(default_factory=list)
    error: str | None = None
    told: bool = False
    drawn: bool = False
    step_since_text: bool = False

    def flush(self, messenger: Messenger) -> None:
        """Send the words so far, so what comes next reads after them."""
        said = "".join(self.text).strip()
        self.text.clear()
        if said:
            messenger.say(said)
        self.told = True

    def answer(self) -> str | None:
        """What is left to send at the turn's end: None when it was all sent already."""
        parts = [
            "".join(self.text).strip(),
            *self.cards,
            *self.questions,
            *dict.fromkeys(self.settings),
        ]
        if self.drawn:
            parts.append(DRAWN)
        if self.error:
            parts.append(self.error)
        said = "\n\n".join(part for part in parts if part)
        return said or (None if self.told or self.media else NO_ANSWER)


@dataclass
class _Connection:
    app: Flask | None = None
    start: ChannelTurnStarter | None = None
    resume: ChannelResumeStarter | None = None
    queue: ChannelQueue | None = None


#: Keeps a chat app's words for the chat's next turn: ``(user_id,
#: conversation_id, words, channel)``, where ``channel`` names the app, the
#: account and the chat to answer in, and whether it trades. Whether they wait.
ChannelQueue = Callable[[str, int, str, Mapping[str, Any]], bool]

_connection = _Connection()


def connect(
    app: Flask,
    start_turn: ChannelTurnStarter,
    resume: ChannelResumeStarter,
    queue: ChannelQueue | None = None,
) -> None:
    """Let chat apps start, resume and queue turns. Called once, when the app starts."""
    _connection.app = app
    _connection.start = start_turn
    _connection.resume = resume
    _connection.queue = queue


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


@dataclass(frozen=True)
class Shown:
    """What a waiting call says to the trader, and whether that is all of it.

    Attributes:
        code: It saves a routine's code, which is approved in OpenAlgo only.
    """

    text: str
    whole: bool = True
    code: bool = False


def _shown_args(args: Any) -> Shown:
    text = json.dumps(args, ensure_ascii=False, default=str)
    if len(text) <= ARGS_CHARS:
        return Shown(text)
    return Shown(f"{text[:ARGS_CHARS]}...", whole=False)


def _call_line(tool: str, args: dict[str, Any]) -> Shown:
    """A waiting call as the app shows it, from its card.

    SECURITY: whole only for a tool whose line here says everything its card
    in OpenAlgo does; any other call is approved there.
    """
    if tool == MCP_ACTION_TOOL:
        shown = _shown_args(args)
        return Shown(f"Send this to a connector: {shown.text}", shown.whole)
    if tool in MUTATING_TOOLS:
        return Shown(engine_approvals.order_summary(tool, args))
    if tool == RESUME_TOOL:
        line = _resume_line(args)
        return Shown(line, whole=len(line) <= ARGS_CHARS)
    if tool == DELETE_TOOL:
        line = _delete_line(args)
        return Shown(line, whole=len(line) <= ARGS_CHARS)
    if tool == CODE_TOOL:
        name = str(args.get("name") or "").strip()
        number = args.get("routine")
        about = f" #{number}" if number else f": {name}" if name else ""
        orders = str(args.get("orders") or "").strip()
        text = f"{SAVES_CODE}{about}." + (f"\n{orders}" if orders else "")
        return Shown(text, whole=False, code=True)
    if tool in SAVE_TOOLS:
        return Shown(engine_approvals.confirmation_summary(tool, args), whole=False, code=True)
    return Shown(f"Run {tool}.", whole=False)


def _resume_line(args: dict[str, Any]) -> str:
    """A resume as its card shows it; the server wrote all of it but the number."""
    name = str(args.get("name") or "").strip()
    lines = [f"Resume routine #{args.get('routine')}" + (f": {name}" if name else "")]
    kind = str(args.get("kind") or "")
    if kind:
        lines.append(f"Kind: {KIND_WORDS.get(kind, kind)}")
    when = str(args.get("when") or "").strip()
    if when:
        lines.append(f"Runs: {when}")
    task = str(args.get("task") or "").strip()
    if task:
        lines.append(f"Task: {task}")
    ai_runs = args.get("ai_runs_per_day")
    if isinstance(ai_runs, int) and not isinstance(ai_runs, bool) and ai_runs > 0:
        lines.append(f"AI runs: at most {ai_runs} a day")
    orders = str(args.get("orders") or "").strip()
    if orders:
        lines.append(orders)
    return "\n".join(lines)


def _delete_line(args: dict[str, Any]) -> str:
    """A delete as its card shows it; the server wrote all of it but the number."""
    name = str(args.get("name") or "").strip()
    kind = str(args.get("kind") or "")
    fields = (
        ("Bot", str(args.get("bot") or "").strip()),
        ("Kind", KIND_WORDS.get(kind, kind)),
        ("Runs", str(args.get("when") or "").strip()),
        ("Task", str(args.get("task") or "").strip()),
    )
    lines = [f"Delete routine #{args.get('routine')}" + (f": {name}" if name else "")]
    lines.extend(f"{label}: {value}" for label, value in fields if value)
    lines.append(DELETE_GOES)
    return "\n".join(lines)


@dataclass(frozen=True)
class Offer:
    """A call held for buttons, what it lacks, and whether all of it could be shown."""

    waiting: Waiting
    missing: list[str]
    whole: bool
    code: bool = False
    level: str = ""

    def text(self) -> str:
        if self.code:
            said = READ_CODE.format(what=self.waiting.text)
        elif self.missing:
            said = LACKS.format(what=self.waiting.text, missing=", ".join(self.missing))
        elif not self.whole:
            said = TOO_LONG.format(what=self.waiting.text)
        else:
            said = ASKS.format(what=self.waiting.text)
        return f"{said}\n{LEVEL_LINE.format(level=self.level)}" if self.level else said


def offer_of(frame: dict[str, Any], turn: Turn) -> Offer:
    """A ``confirm`` or ``engine_request`` frame as a call held for buttons.

    SECURITY: a call is approved here only when every argument it sends was
    shown, so an argument past :data:`ARGS_CHARS` is approved in OpenAlgo only,
    and so are a routine's code (``routine_code``) and every save of
    :data:`SAVE_TOOLS`, whatever their length, and any call this app has no
    line for, from an API turn and an engine alike.
    """
    run_id = str(frame.get("run_id") or "")
    if frame.get("type") == "engine_request":
        shown = _engine_line(frame)
        missing = [str(name) for name in frame.get("missing") or ()]
        args = _args_of(frame)
        approvable = not missing and shown.whole
        return Offer(
            Waiting(
                turn.user_id,
                turn.conversation_id,
                run_id,
                shown.text,
                approvable,
                turn.trading,
                request_id=str(frame.get("request_id") or ""),
                can_save=approvable
                and frame.get("kind") == "command"
                and args.get("may_save") is True,
            ),
            missing,
            shown.whole,
            code=shown.code,
            level=str(frame.get("level") or ""),
        )
    asked = [item for item in frame.get("requirements") or () if isinstance(item, dict)]
    missing = [str(name) for item in asked for name in item.get("missing") or ()]
    lines = [_call_line(str(item.get("tool_name") or ""), item.get("args") or {}) for item in asked]
    whole = all(line.whole for line in lines)
    calls = tuple(
        (str(item.get("tool_call_id") or item.get("id") or ""), str(item.get("tool_name") or ""))
        for item in asked
    )
    return Offer(
        Waiting(
            turn.user_id,
            turn.conversation_id,
            run_id,
            "\n".join(line.text for line in lines) or "Run a call.",
            bool(calls) and not missing and whole,
            turn.trading,
            session_id=str(frame.get("session_id") or ""),
            calls=calls,
        ),
        missing,
        whole,
        code=any(line.code for line in lines),
        level=str(frame.get("level") or ""),
    )


def _args_of(frame: dict[str, Any]) -> dict[str, Any]:
    args = frame.get("args")
    return args if isinstance(args, dict) else {}


def _engine_line(frame: dict[str, Any]) -> Shown:
    """What an ``engine_request`` frame asks, as the app shows it."""
    tool = str(frame.get("tool") or "")
    args = _args_of(frame)
    if frame.get("kind") == "confirmation":
        return _call_line(tool, args)
    if frame.get("kind") == "command":
        return _command_line(args)
    shown = Shown(str(frame.get("summary") or engine_approvals.order_summary(tool, {})))
    if frame.get("kind") == "connector":
        sent = _shown_args(args)
        shown = Shown(f"{shown.text}\n{sent.text}", sent.whole)
    if frame.get("paper"):
        shown = Shown(f"{shown.text} (paper)", shown.whole)
    return shown


def _command_line(args: dict[str, Any]) -> Shown:
    """A command card: the command whole, its folder and its bot; not whole past ARGS_CHARS."""
    command = str(args.get("command") or "")
    said = (
        f"Run this command on this computer for {args.get('bot') or 'your bot'}, "
        f"in {args.get('folder') or 'its work folder'}:\n{command}"
    )
    if len(command) <= ARGS_CHARS:
        return Shown(said)
    return Shown(said[: len(said) - len(command) + ARGS_CHARS], whole=False)


def offer(frame: dict[str, Any], turn: Turn, messenger: Messenger) -> None:
    """Hold a waiting call and send it to the trader with its buttons."""
    held = offer_of(frame, turn)
    token = channel_approvals.hold(replace(held.waiting, asked=turn.account))
    messenger.ask(held.text(), token, held.waiting.can_approve, held.waiting.can_save)


def read(frames: Iterable[dict[str, Any]], messenger: Messenger, turn: Turn) -> Reading:
    """Gather a turn's frames to its end, offering each call that waits on the trader at once."""
    reading = Reading()
    for frame in frames:
        kind = frame.get("type")
        if kind == "token":
            delta = str(frame.get("delta") or "")
            if delta and reading.step_since_text:
                delta = prose_after_step("".join(reading.text), delta)
                reading.step_since_text = False
            reading.text.append(delta)
        elif kind == "tool_start":
            reading.step_since_text = True
        elif kind == "question":
            reading.questions.append(question_lines(frame))
        elif kind in ("confirm", "engine_request") and frame.get("answered_by") is None:
            reading.flush(messenger)
            offer(frame, turn, messenger)
        elif kind == "media":
            reading.media.extend(ready_media(frame))
        elif kind == "viz" and frame.get("kind") == switches.SETTING_CARD:
            spec = frame.get("spec")
            line = switches.chat_app_line(spec) or skill_card.chat_app_line(spec)
            if line is not None:
                reading.settings.append(line)
        elif kind == "viz" and frame.get("kind") == data_shapes.VIEW_KIND:
            spec = frame.get("spec")
            if isinstance(spec, Mapping):
                reading.cards.append(data_text.as_text(spec, str(frame.get("title") or "")))
        elif kind == "viz" and frame.get("kind") == backtest_card.KIND:
            reading.cards.append(backtest_card.chat_line(frame.get("spec") or {}))
        elif kind == "ui" or (kind == "viz" and frame.get("kind") != CONNECTOR_CARD):
            reading.drawn = True
        elif kind == "error":
            reading.error = str(frame.get("message") or FAILED)
        elif kind == "done":
            break
    return reading


def ready_media(frame: dict[str, Any]) -> list[str]:
    """The ids of a ``media`` frame's items that were kept and can be sent."""
    items = frame.get("items")
    if not isinstance(items, (list, tuple)):
        return []
    return [
        str(item["id"])
        for item in items
        if isinstance(item, dict)
        and item.get("state") == media_store.READY
        and isinstance(item.get("id"), str)
    ]


def send_media(media_ids: list[str], messenger: Messenger, turn: Turn) -> None:
    """Send the kept media of a turn after its words, at most :data:`MAX_MEDIA_SENT`.

    Each item is read back from the turn's own chat, so an id from a frame
    reaches only a file that chat kept.
    """
    unique = list(dict.fromkeys(media_ids))
    failed = False
    for media_id in unique[:MAX_MEDIA_SENT]:
        kept = media_store.stored(turn.conversation_id, media_id)
        try:
            sent = kept is not None and messenger.show(kept)
        except Exception:
            logger.exception("Could not send a connector's media to a chat app")
            sent = False
        failed = failed or not sent
    if failed:
        messenger.say(MEDIA_NOT_SENT)
    if len(unique) > MAX_MEDIA_SENT:
        messenger.say(MORE_MEDIA)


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
            with session_cleanup():
                messenger.working()
        except Exception:
            logger.exception("Could not show the bot working")
        stop.wait(WORKING_EVERY_SECONDS)


def follow(followed: FollowedTurn, messenger: Messenger, turn: Turn) -> None:
    """Follow a started turn to its end, then send what the trader should read."""
    if followed.frames is None:
        messenger.say(BUSY if followed.start.busy else followed.start.reason or FAILED)
        return
    stop = threading.Event()
    spawn_background(lambda: _keep_working(messenger, stop), "AgentChatWorking")
    try:
        reading = read(frames_of(followed.frames), messenger, turn)
    except Exception:
        logger.exception("Could not follow a turn from a chat app")
        reading = Reading(error=FAILED)
    finally:
        stop.set()
        close = getattr(followed.frames, "close", None)
        if close is not None:
            close()
    said = reading.answer()
    if said is not None:
        messenger.say(said)
    if reading.media:
        send_media(reading.media, messenger, turn)


_pointing = threading.Lock()


def _turn_of(account: ChannelAccount, words: str) -> Turn | _Paused | None:
    """The paired account's turn; None when it is not paired, :class:`_Paused` when it is off.

    One message at a time reads the pairing and opens its chat, so messages
    sent at once all go to the one chat the first of them opened.
    """
    with _pointing:
        link = agent_db.channel_link(account.kind, account.external_id, account.chat_id)
        if link is None:
            return None
        if not channel_approvals.answers(link):
            return _Paused(str(link["user_id"]), link.get("bot_id"))
        return Turn(
            str(link["user_id"]),
            chat_for(link, words),
            bool(link.get("trading")),
            channel_approvals.account_key(account),
        )


_starting: set[int] = set()
_starting_guard = threading.Lock()


@contextmanager
def _starting_in(conversation_id: int) -> Iterator[bool]:
    """Whether this message may start the chat's turn: False while another is starting one.

    The claim lasts until the turn is registered as live, so a message sent
    while another is still starting is told the bot is busy instead of
    starting a second turn in the same chat.
    """
    with _starting_guard:
        mine = conversation_id not in _starting
        if mine:
            _starting.add(conversation_id)
    try:
        yield mine
    finally:
        if mine:
            with _starting_guard:
                _starting.discard(conversation_id)


@dataclass(frozen=True)
class _Answering:
    """A message that answers a routine report's question, in the chat the report is in."""

    turn: Turn
    item_id: int
    held: channel_approvals.HeldQuestion


class _NotOpenYet(Exception):
    """The report that asks is still waiting for its chat, so its question is not open yet."""


def _coming_question(request_id: str, user_id: str) -> agent_db.ComingQuestion | None:
    run_id = request_id.removeprefix(inbox.REPORT_REQUEST)
    return agent_db.coming_question(int(run_id), user_id) if run_id.isdigit() else None


def _answering(account: ChannelAccount) -> _Answering | None:
    """The report's question this message answers, claimed; None when it answers none.

    Only a message in the chat it was asked in, from a pairing that is on and
    talks to the report's bot, answers it; for any other the question stays held
    for the next message. The answer passes the Inbox's own
    checks, and may trade only when both the pairing and the question's turn
    allow it.

    Raises:
        _NotOpenYet: The report has not reached its chat yet; the question stays held.
    """
    link = agent_db.channel_link(account.kind, account.external_id, account.chat_id)
    if link is None or not channel_approvals.answers(link):
        return None
    user_id = str(link["user_id"])
    held = channel_approvals.take_question(
        account.kind, user_id, sender=channel_approvals.written_in(account)
    )
    if held is None:
        return None
    try:
        found = agent_db.inbox_item_of(user_id, request_id=held.request_id)
    except agent_db.InboxUnreadable:
        channel_approvals.give_back_question(account.kind, user_id, held)
        return None
    if found is None:
        coming = _coming_question(held.request_id, user_id)
        if coming is None:
            return None
        channel_approvals.give_back_question(account.kind, user_id, held)
        if coming.bot_id != link.get("bot_id"):
            return None
        raise _NotOpenYet
    if found.get("bot_id") != link.get("bot_id"):
        channel_approvals.give_back_question(account.kind, user_id, held)
        return None
    if found["kind"] != "question" or found.get("conversation_id") is None:
        return None
    try:
        item = inbox.check(user_id, int(found["id"]))
    except (agent_db.InboxUnreadable, inbox.Refused):
        return None
    if not inbox.claim_question(item):
        return None
    trading = bool(link.get("trading")) and (item.get("card") or {}).get("trading") is True
    turn = Turn(
        user_id, int(item["conversation_id"]), trading, channel_approvals.account_key(account)
    )
    return _Answering(turn, int(item["id"]), held)


def _not_answered(answering: _Answering | None, kind: str) -> None:
    if answering is not None:
        inbox.release(answering.item_id)
        channel_approvals.give_back_question(kind, answering.turn.user_id, answering.held)


def answer(account: ChannelAccount, words: str, messenger: Messenger) -> None:
    """Answer one message from ``account``; a message from an account not paired is ignored.

    A message that answers a routine report's question goes to the chat the
    report is in. Never raises: what went wrong is told to the trader.
    """
    start = _connection.start
    if start is None:
        messenger.say(NOT_CONNECTED)
        return
    answering = None
    try:
        try:
            answering = _answering(account)
        except _NotOpenYet:
            messenger.say(QUESTION_NOT_OPEN)
            return
        turn = answering.turn if answering is not None else _turn_of(account, words)
        if turn is None:
            return
        if isinstance(turn, _Paused):
            messenger.say(paused_here(bots.name_of(turn.bot_id, turn.user_id)))
            return
        with _starting_in(turn.conversation_id) as mine:
            followed = (
                start(turn.user_id, turn.conversation_id, words, turn.trading)
                if mine and not live_turns.busy(turn.conversation_id, turn.user_id)
                else None
            )
        if followed is None or followed.frames is None:
            _not_answered(answering, account.kind)
        if followed is None:
            queued = answering is None and _queued(account, turn, words)
            messenger.say(QUEUED if queued else BUSY)
            return
    except Exception:
        logger.exception("Could not start a turn from %s", account.kind)
        _not_answered(answering, account.kind)
        messenger.say(FAILED)
        return
    follow(followed, messenger, turn)


def channel_of(account: ChannelAccount, trading: bool) -> dict[str, Any]:
    """Where a queued message came from, kept with it so its answer goes back there."""
    channel: dict[str, Any] = {
        "kind": account.kind,
        "external_id": account.external_id,
        "chat_id": account.chat_id,
        "trading": trading,
    }
    if account.reply_to:
        channel["reply_to"] = account.reply_to
    return channel


def _queued(account: ChannelAccount, turn: Turn, words: str) -> bool:
    queue = _connection.queue
    if queue is None:
        return False
    return queue(turn.user_id, turn.conversation_id, words, channel_of(account, turn.trading))


def messenger_for(channel: Mapping[str, Any]) -> Messenger | None:
    """The messenger that answers in the chat ``channel`` names, or None for an unknown app."""
    kind = channel.get("kind")
    if kind == "telegram":
        from services.agent.telegram_chat import TelegramMessenger

        return TelegramMessenger(str(channel.get("chat_id") or ""))
    if kind == "whatsapp":
        from services.agent.whatsapp_chat import WhatsAppMessenger

        return WhatsAppMessenger(str(channel.get("external_id") or ""))
    if kind == "slack":
        from services.agent.slack_chat import SlackMessenger

        account = _account_of(channel)
        return SlackMessenger(account.chat_id, account=account)
    if kind == "discord":
        from services.agent.discord_chat import messenger_of

        return messenger_of(_account_of(channel))
    return None


def _account_of(channel: Mapping[str, Any]) -> ChannelAccount:
    """The account a queued message came from, as :func:`channel_of` kept it."""
    return ChannelAccount(
        kind=str(channel.get("kind") or ""),
        external_id=str(channel.get("external_id") or ""),
        chat_id=str(channel.get("chat_id") or ""),
        label="",
        reply_to=str(channel.get("reply_to") or ""),
    )


def _answers_in(channel: Mapping[str, Any], user_id: str) -> bool:
    """Whether the trader's pairing in the chat ``channel`` names answers now."""
    try:
        link = agent_db.channel_link(
            str(channel.get("kind") or ""),
            str(channel.get("external_id") or ""),
            str(channel.get("chat_id") or ""),
        )
    except Exception:
        logger.exception("Could not read the pairing a waiting message came from")
        return False
    return link is not None and link["user_id"] == user_id and channel_approvals.answers(link)


def deliver(
    channel: Mapping[str, Any], user_id: str, conversation_id: int, followed: FollowedTurn
) -> bool:
    """Follow a turn the chat's queue started from a chat app's words, and answer there.

    False when there is no app to answer in, or its pairing was switched off
    while the words waited, and nothing follows the turn there.
    """
    messenger = messenger_for(channel)
    if messenger is None or _connection.app is None or not _answers_in(channel, user_id):
        return False
    turn = Turn(
        user_id,
        conversation_id,
        bool(channel.get("trading")),
        channel_approvals.account_key(_account_of(channel)),
    )
    run_in_app(lambda: follow(followed, messenger, turn), f"AgentChat-{channel.get('kind')}")
    return True


def run_in_app(work: Any, name: str) -> None:
    """Run ``work`` off the caller's thread, inside the web app; nothing runs before it connects."""
    app = _connection.app

    def run() -> None:
        if app is None:
            return
        with app.app_context(), session_cleanup():
            work()

    spawn_background(run, name)


def take(account: ChannelAccount, words: str, messenger: Messenger) -> None:
    """Answer a message off the app's own thread, inside the web app."""
    if _connection.app is None:
        messenger.say(NOT_CONNECTED)
        return
    run_in_app(lambda: answer(account, words, messenger), f"AgentChat-{account.kind}")


def decide(
    link: dict[str, Any],
    token: str,
    approve: bool,
    messenger: Messenger,
    *,
    remember: bool = False,
) -> str:
    """Answer the call a pressed button names: what to show in place of its buttons.

    An engine request, or a command's card, is answered at once, and the turn
    already followed goes on; ``remember`` also saves the command. A paused API
    run is resumed, and followed to its answer. A refusal says why; one that may
    pass, such as a store that could not be read or a stream slot still taken,
    keeps the buttons for another press. A pairing switched off answers no call:
    it says where the request waits in OpenAlgo, with a link, and keeps the buttons.
    So does the pairing of an account other than the one the card was sent to, until
    the call has ended.
    """
    if not channel_approvals.answers(link):
        return off_here(link, token)
    held = channel_approvals.peek(token, str(link["user_id"]))
    presser = channel_approvals.account_key(_account_of(link))
    if held is not None and held.asked not in (None, presser):
        if inbox.has_ended(held.user_id, held.run_id, held.request_id):
            channel_approvals.take(token, held.user_id)
            return ENDED
        said = ASKED_BEFORE_LINKING if link["kind"] == "whatsapp" else ASKED_ANOTHER
        return said.format(url=build_external_url("/agent/inbox"))
    waiting = channel_approvals.take(token, str(link["user_id"]))
    if waiting is None or (approve and not waiting.can_approve):
        return ENDED
    if remember and not (approve and waiting.can_save):
        return ENDED
    if waiting.request_id and remember:
        try:
            command_asking.answer(
                waiting.run_id,
                waiting.request_id,
                user_id=waiting.user_id,
                allow=True,
                remember_it=True,
            )
        except command_asking.SaveRefused:
            return NOT_SAVED
        except inbox.Refused as refused:
            if refused.status >= 500:
                channel_approvals.give_back(token, waiting)
                return refused.message
            return ENDED
        return SAVED
    if waiting.request_id:
        try:
            inbox.answer_engine(waiting.user_id, waiting.run_id, waiting.request_id, allow=approve)
        except inbox.Refused as refused:
            if refused.status >= 500:
                channel_approvals.give_back(token, waiting)
            return refused.message
        return APPROVED if approve else DENIED
    return _resume(waiting, approve, messenger, token)


def _resume(waiting: Waiting, approve: bool, messenger: Messenger, token: str) -> str:
    resume, app = _connection.resume, _connection.app
    if resume is None or app is None:
        channel_approvals.give_back(token, waiting)
        return NOT_CONNECTED
    turn = Turn(waiting.user_id, waiting.conversation_id, waiting.trading, waiting.asked)
    with app.app_context():
        followed = resume(
            turn.user_id,
            turn.conversation_id,
            ChannelResume(waiting.run_id, waiting.session_id, waiting.calls, approve),
            turn.trading,
        )
    if followed.frames is None:
        if followed.start.busy:
            channel_approvals.give_back(token, waiting)
        return followed.start.reason or FAILED
    run_in_app(lambda: follow(followed, messenger, turn), "AgentChatResume")
    return APPROVED if approve else DENIED


def new_chat(link: dict[str, Any]) -> str:
    """Make the pairing's next message open a new chat with its bot; the bot's name."""
    agent_db.point_channel(str(link["user_id"]), str(link["kind"]), link.get("bot_id"), None)
    return bots.name_of(link.get("bot_id"), str(link["user_id"]))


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
