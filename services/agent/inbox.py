"""What needs the trader: the one source the chat, the Inbox and the chat apps read.

Each item is a row of ``ag_inbox``: an approval (an order, a connector call, or
a confirmation of a routine's code, a save or a routine's resume), a bot's
question, a sign-in a run waits on, a routine or check-back that could not run
(one item per failure streak), an engine a failed re-test switched off, or an
alert channel that stopped (WhatsApp logged OpenAlgo out). A
routine's results are never items: they report into the bot's chat
(:mod:`services.agent.reports`).

An item opens where the thing that waits is made: the end of a turn's stream
for an API run's approval and a question card, the engine registry for an
engine's request, the clock and the runner for a failure, the re-test for an
engine. It is settled once, with a compare-and-set, by whatever ends it: an
answer, a routine that trades on its own, an expiry, the turn's end, a restart,
a fix made elsewhere or a dismissal.

**The gate.** Every answer goes through this module, from the chat page, the
Inbox and the chat apps alike: the item must be the trader's (404), open (409
with how it ended), and an approval may not be approved while its call lacks an
argument (409). An API run's approval is then settled before its run resumes,
so a second answer is refused; an engine's request is answered through the
engine registry, whose lock is the one-shot gate for the parked call and whose
every end settles the row; a question is settled and its answer sent as the
trader's next message.

**A restart ends every open approval** with :data:`EXPIRED_AT_RESTART`: an
engine's parked call dies with its process, and every model kind behaves the
same. Questions, sign-ins, failures and engine items stay open.

An item a server-started turn opens is also published as a
:class:`~events.agent_events.NeedsYouEvent` for the channels the trader ticked
"Needs you" for. One from a turn the trader is in (the page, a chat app) is not
pinged: they are there.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from database import agent_db
from events.agent_events import NeedsYouEvent
from services.agent import bots, events
from services.agent.outbound import redacted
from utils.event_bus import bus
from utils.logging import get_logger

logger = get_logger(__name__)

PREVIEW_CHARS = 600
SUBJECT_CHARS = 200
ENGINE_ORIGIN = "engine"
CHANNEL_ORIGIN = "channel"
CHAT_ORIGIN = "chat"
ROUTINE_ORIGIN = "routine"
#: Who an engine's item is from: no bot, but the engines' safety test.
ENGINE_SENDER = "Engine safety test"

EXPIRED_AT_RESTART = "It expired when OpenAlgo restarted, so nothing was done. Ask the bot again."
WROTE_PAST = "You wrote in the chat instead, so it was not run."
ANSWERED_IN_CHAT = "Answered in the chat."
NOT_OPEN = "This was already answered, or it has ended."
LACKS = "It lacks {missing}, so it cannot be approved. Reject it, or ask the bot again."
UNREADABLE = "OpenAlgo could not read what waits on you, so nothing was done. Try again."
NOT_KEPT = (
    "OpenAlgo could not keep this request, so it cannot be approved. Reject it, or ask again."
)
MUST_ANSWER = "Approve or reject it: a call waiting on you is not dismissed."
NOT_ANSWERED_HERE = "This has nothing to answer here. Open its page to fix it, or dismiss it."
RECOVERED = "The routine ran again."
REMOVED = "The routine was deleted."
SIGNED_IN = "You signed in."
ENGINE_PASSED = "The engine passed its safety test."
DISMISSED = "Dismissed."
#: A report's question item is named by its run: this, then the run's id.
REPORT_REQUEST = "run-"

_MARKER = re.compile(r"^\[[^\]\n]{1,20}\]\s*")


class Refused(Exception):
    """An answer the gate refuses: ``message`` for the trader, ``status`` for the route."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


def _one_line(text: Any, limit: int) -> str:
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= limit else f"{flat[: limit - 3].rstrip()}..."


def subject_of(opening: str) -> str:
    """The opening a turn started with, without its ``[Routine]`` style marker."""
    return _one_line(_MARKER.sub("", str(opening or "").strip(), count=1), SUBJECT_CHARS)


def _bot_of(conversation_id: int, user_id: str) -> int | None:
    row = agent_db.get_conversation(conversation_id, user_id)
    bot_id = None if row is None else row.bot_id
    return None if bot_id is None else int(bot_id)


def _bot_name(bot_id: int | None, user_id: str) -> str:
    try:
        found = bots.by_id(bot_id, user_id)
    except bots.BotUnreadable:
        return ""
    return "" if found is None else found.name


def _pings(origin: str) -> bool:
    return origin not in ("", CHAT_ORIGIN)


def _open(
    user_id: str,
    conversation_id: int | None,
    item: agent_db.NewInboxItem,
    *,
    bot_id: int | None = None,
    skip: Iterable[str] = (),
    ping: bool = True,
) -> int | None:
    """Store an item, tell the page, and ping the phone when nobody is in the turn.

    An item a deleted routine's run leaves is stored already settled, and pings
    nobody: nothing that run asks for can be approved. One the trader's own
    turn opens in that run's chat afterwards is theirs, and opens as usual.
    """
    try:
        if conversation_id is not None:
            bot_id = _bot_of(conversation_id, user_id)
        if item.origin == ROUTINE_ORIGIN and agent_db.run_chat_routine_gone(conversation_id):
            agent_db.open_inbox_item(user_id, bot_id, conversation_id, item, settled=REMOVED)
            events.inbox_changed()
            return None
        item_id = agent_db.open_inbox_item(user_id, bot_id, conversation_id, item)
    except Exception:
        logger.exception("Could not open an inbox item")
        return None
    if item_id is None:
        return None
    events.inbox_changed()
    if ping and _pings(item.origin):
        _ping(user_id, bot_id, item, skip)
    return item_id


def _ping(
    user_id: str, bot_id: int | None, item: agent_db.NewInboxItem, skip: Iterable[str]
) -> None:
    sender = ENGINE_SENDER if item.origin == ENGINE_ORIGIN else _bot_name(bot_id, user_id)
    bus.publish(
        NeedsYouEvent(
            username=user_id,
            bot=sender,
            kind=item.kind,
            origin=item.origin,
            subject=redacted(item.subject),
            text=redacted(item.text),
            skip=tuple(skip),
        )
    )


def call_kind(tool: str) -> str:
    """What an approval's call does: ``order``, ``connector`` or ``confirmation``."""
    from services.agent.tools.mcp import MCP_ACTION_TOOL
    from services.agent.tools.orders import MUTATING_TOOLS

    if tool in MUTATING_TOOLS:
        return "order"
    return "connector" if tool == MCP_ACTION_TOOL else "confirmation"


def call_summary(tool: str, args: Mapping[str, Any]) -> str:
    """One sentence saying what approving a call does, as the chat apps and the engine card say it."""
    from services.agent.engines import approvals

    kind = call_kind(tool)
    if kind == "order":
        return approvals.order_summary(tool, args)
    if kind == "connector":
        return approvals.connector_summary(
            str(args.get("server") or ""), str(args.get("tool") or "")
        )
    try:
        return approvals.confirmation_summary(tool, args)
    except Exception:
        logger.exception("Could not say what confirming %s does", tool)
        return f"Run {tool}."


def lacks(item: Mapping[str, Any]) -> list[str]:
    """The arguments an approval's calls lack; empty for any other item."""
    if item.get("kind") != "approval":
        return []
    card = item.get("card") or {}
    if card.get("source") == "engine":
        return [str(name) for name in card.get("missing") or ()]
    return [
        str(name)
        for requirement in card.get("requirements") or ()
        if isinstance(requirement, Mapping)
        for name in requirement.get("missing") or ()
    ]


def approval_paused(
    user_id: str, conversation_id: int, origin: str, subject: str, confirm: Mapping[str, Any]
) -> int | None:
    """Open the item of an API run that paused on calls waiting for the trader."""
    requirements = []
    for raw in confirm.get("requirements") or ():
        if not isinstance(raw, Mapping):
            continue
        tool = str(raw.get("tool_name") or "")
        args = raw.get("args") if isinstance(raw.get("args"), Mapping) else {}
        requirements.append(
            {
                "id": str(raw.get("id") or ""),
                "tool_call_id": str(raw.get("tool_call_id") or ""),
                "tool_name": tool,
                "args": dict(args),
                "missing": [str(name) for name in raw.get("missing") or ()],
                "kind": call_kind(tool),
                "summary": call_summary(tool, args),
            }
        )
    if not requirements:
        return None
    return _open(
        user_id,
        conversation_id,
        agent_db.NewInboxItem(
            kind="approval",
            origin=origin or CHAT_ORIGIN,
            subject=_one_line(subject, SUBJECT_CHARS) or "A call waits on you",
            text=_one_line(" ".join(r["summary"] for r in requirements), PREVIEW_CHARS),
            card={
                "source": "api",
                "session_id": str(confirm.get("session_id") or ""),
                "requirements": requirements,
                "trading": confirm.get("trading") is True,
                "question_id": _asked_with(
                    user_id, conversation_id, str(confirm.get("run_id") or "")
                ),
            },
            run_id=str(confirm.get("run_id") or ""),
        ),
    )


def question_asked(
    user_id: str,
    conversation_id: int,
    origin: str,
    subject: str,
    frame: Mapping[str, Any],
    *,
    trading: bool = False,
    run_id: str = "",
) -> int | None:
    """Open the item of an ``ask_trader`` card run ``run_id`` showed, with the turn's trading
    switch."""
    questions = [q for q in frame.get("questions") or () if isinstance(q, Mapping)]
    if not questions:
        return None
    first = _one_line(questions[0].get("question"), PREVIEW_CHARS)
    more = f" (and {len(questions) - 1} more)" if len(questions) > 1 else ""
    return _open(
        user_id,
        conversation_id,
        agent_db.NewInboxItem(
            kind="question",
            origin=origin or CHAT_ORIGIN,
            subject=_one_line(subject, SUBJECT_CHARS) or "A question for you",
            text=f"{first}{more}",
            card={
                "questions": [dict(q) for q in questions],
                "trading": trading,
                "question_id": _asked_with(user_id, conversation_id, run_id),
            },
            request_id=str(frame.get("id") or "") or None,
        ),
    )


def sign_in_needed(
    user_id: str, conversation_id: int, origin: str, subject: str, link: str
) -> int | None:
    """Open the item of a server-started turn that found a connector waiting for a sign-in."""
    return _open(
        user_id,
        conversation_id,
        agent_db.NewInboxItem(
            kind="sign_in",
            origin=origin or CHAT_ORIGIN,
            subject=_one_line(subject, SUBJECT_CHARS) or "A sign-in waits on you",
            text="A connector this run uses needs you to sign in. Open its page to sign in.",
            link=link,
            card={"fix": link},
        ),
    )


def report_question(conversation_id: int, run: Mapping[str, Any], question: str) -> int | None:
    """Open the question a routine run's report asked with ``NEEDS INPUT:``, answered in its chat.

    ``run`` is the run as ``agent_db.held_reports`` reads it. Its routine's
    "Also send to" channels already carry the question, so they are not pinged.
    """
    routine = run.get("routine") or {}
    return _open(
        str(run["user_id"]),
        conversation_id,
        agent_db.NewInboxItem(
            kind="question",
            origin="routine",
            subject=_one_line(routine.get("name"), SUBJECT_CHARS) or "A routine asks you",
            text=_one_line(question, PREVIEW_CHARS),
            card={
                "questions": [{"question": question, "options": []}],
                "report": str(run.get("report_text") or "")[:2000],
                "run": run.get("id"),
            },
            request_id=f"{REPORT_REQUEST}{run.get('id')}",
            routine_id=routine.get("id"),
        ),
        skip=(routine.get("options") or {}).get("send_to") or (),
    )


def _newest_question(conversation_id: int) -> str:
    for row in reversed(agent_db.list_messages(conversation_id, limit=20)):
        if row.get("role") == "user":
            return subject_of(str(row.get("content") or ""))
    return ""


def kept_question_id(card: Mapping[str, Any]) -> int | None:
    """The id of the message whose turn opened an item, as its card kept it; None for none."""
    kept = card.get("question_id")
    return kept if isinstance(kept, int) and not isinstance(kept, bool) else None


def question_of_run(user_id: str, run_id: str) -> int | None:
    """The id of the message that started run ``run_id``, as its newest item kept it; None
    when no item of the run kept one."""
    try:
        item = agent_db.inbox_item_of(user_id, run_id=run_id)
    except agent_db.InboxUnreadable:
        return None
    return None if item is None else kept_question_id(item["card"])


def _asked_with(user_id: str, conversation_id: int, run_id: str) -> int | None:
    """The message an item's turn was asked with. A resumed run that pauses again was
    started by its first message, not by one sent since; a new turn by the chat's newest."""
    kept = question_of_run(user_id, run_id) if run_id else None
    return kept if kept is not None else _turn_question_id(conversation_id)


def _turn_question_id(conversation_id: int) -> int | None:
    """The id of the message that started the chat's newest turn: its newest question
    that did not join a turn already answering."""
    for row in reversed(agent_db.list_messages(conversation_id, limit=20)):
        if row.get("role") == "user" and not row.get("sent_mid_turn"):
            return int(row["id"])
    return None


def _origin_of_chat(conversation_id: int | str | None) -> str:
    """Where the newest message of a chat came from: a server-started turn's origin, or the chat."""
    if not isinstance(conversation_id, int):
        return CHAT_ORIGIN
    for row in reversed(agent_db.list_messages(conversation_id, limit=20)):
        if row.get("role") == "user":
            return str(row.get("origin") or CHAT_ORIGIN)
    return CHAT_ORIGIN


def engine_request_opened(request: Any) -> int | None:
    """Open the item of an engine's request as the bridge parks its call. Never raises.

    It is pinged by :func:`ping_request` once the turn shows it still waiting:
    a request a trading routine allows on its own pings nobody.
    """
    try:
        conversation_id = (
            request.conversation_id if isinstance(request.conversation_id, int) else None
        )
        origin = _origin_of_chat(conversation_id)
        subject = "A call waits on you"
        if conversation_id is not None:
            row = agent_db.get_conversation(conversation_id, request.user_id)
            subject = (row.title if row is not None else None) or subject
        return _open(
            request.user_id,
            conversation_id,
            agent_db.NewInboxItem(
                kind="approval",
                origin=origin,
                subject=_one_line(subject, SUBJECT_CHARS),
                text=_one_line(request.summary, PREVIEW_CHARS),
                card={
                    "source": "engine",
                    "kind": str(request.kind),
                    "tool": request.tool,
                    "server": request.server,
                    "args": dict(request.args),
                    "summary": request.summary,
                    "missing": list(request.missing),
                    "paper": bool(request.paper),
                },
                run_id=request.run_id,
                request_id=request.request_id,
                expires_at=datetime.fromtimestamp(request.expires_at, UTC).replace(tzinfo=None),
            ),
            ping=False,
        )
    except Exception:
        logger.exception("Could not open the inbox item of an engine request")
        return None


def ping_question(
    user_id: str, bot_id: int | None, subject: str, question: str, skip: Iterable[str]
) -> None:
    """Ping the phone about a routine report's question that did not reach a channel it chose."""
    _ping(
        user_id,
        bot_id,
        agent_db.NewInboxItem(
            kind="question",
            origin="routine",
            subject=_one_line(subject, SUBJECT_CHARS),
            text=_one_line(question, PREVIEW_CHARS),
        ),
        skip,
    )


def ping_request(user_id: str, request_id: str) -> None:
    """Ping the phone about an engine request a server-started turn waits on. Never raises."""
    try:
        item = agent_db.inbox_item_of(user_id, request_id=request_id)
    except agent_db.InboxUnreadable:
        return
    if item is None or item["state"] != agent_db.INBOX_OPEN or not _pings(item["origin"]):
        return
    _ping(
        user_id,
        item.get("bot_id"),
        agent_db.NewInboxItem(
            kind=item["kind"], origin=item["origin"], subject=item["subject"], text=item["text"]
        ),
        (),
    )


def engine_request_ended(decision: Any) -> None:
    """Settle the item of an engine request that ended, however it ended. Never raises."""
    from services.agent.engines.approvals import Source

    source = decision.source
    if source is Source.USER:
        by, outcome = "trader", _answered(decision.allow)
    elif source is Source.ROUTINE:
        by, outcome = "routine", "Allowed by the routine, which trades on its own."
    elif source is Source.TIMEOUT:
        by, outcome = "timeout", "It expired unanswered, so nothing was done."
    elif source is Source.ASKED:
        by, outcome = "turn_end", "Your bot asked you a question first, so nothing was done."
    else:
        by, outcome = "turn_end", "Its reply ended before you answered, so nothing was done."
    try:
        item = agent_db.inbox_item_of(
            decision.request.user_id, request_id=decision.request.request_id
        )
    except agent_db.InboxUnreadable:
        return
    if item is not None and agent_db.settle_inbox_item(item["id"], by, outcome):
        events.inbox_changed()


def _answered(allow: bool) -> str:
    return "Approved." if allow else "Rejected."


def routine_failed(
    user_id: str, bot_id: int | None, routine_id: int, name: str, reason: str, failures: int
) -> None:
    """Open the routine's failure item, or bring the open one up to date. Never raises."""
    times = "once" if failures <= 1 else f"{failures} times in a row"
    text = _one_line(f"It could not run ({times}). {reason}", PREVIEW_CHARS)
    item = agent_db.NewInboxItem(
        kind="failed",
        origin="routine",
        subject=_one_line(name, SUBJECT_CHARS),
        text=text,
        card={"fix": "routine"},
        routine_id=routine_id,
    )
    try:
        item_id, opened = agent_db.refresh_failure_item(user_id, bot_id, item)
    except Exception:
        logger.exception("Could not keep the failure of routine %s", routine_id)
        return
    if item_id is None:
        return
    events.inbox_changed()
    if opened:
        _ping(user_id, bot_id, item, ())


def routine_notice(user_id: str, bot_id: int | None, routine_id: int, name: str, text: str) -> None:
    """Open a one-off item about a routine the trader may want to change, such as its daily limit."""
    _open(
        user_id,
        None,
        agent_db.NewInboxItem(
            kind="failed",
            origin="routine",
            subject=_one_line(name, SUBJECT_CHARS),
            text=_one_line(text, PREVIEW_CHARS),
            card={"fix": "routine"},
            routine_id=routine_id,
        ),
        bot_id=bot_id,
    )


def routine_recovered(routine_id: int) -> None:
    """Settle a routine's failure items: a run went well."""
    if agent_db.settle_inbox_items("resolved", RECOVERED, kinds=("failed",), routine_id=routine_id):
        events.inbox_changed()


def routine_removed(routine_id: int) -> None:
    """Settle every open item of a routine that was deleted."""
    if agent_db.settle_inbox_items("resolved", REMOVED, routine_id=routine_id):
        events.inbox_changed()


def check_back_failed(user_id: str, conversation_id: int, subject: str, reason: str) -> None:
    """Open the item of a check-back that could not start."""
    _open(
        user_id,
        conversation_id,
        agent_db.NewInboxItem(
            kind="failed",
            origin="check_back",
            subject=_one_line(subject, SUBJECT_CHARS),
            text=_one_line(reason, PREVIEW_CHARS) or "It could not start.",
        ),
    )


def engine_notice(user_id: str, engine_kind: str, subject: str, text: str, link: str) -> None:
    """Open the item of an engine that needs the trader, with no chat or bot. Never raises."""
    try:
        agent_db.settle_inbox_items(
            "resolved", None, user_id=user_id, kinds=("engine",), request_id=f"engine:{engine_kind}"
        )
        _open(
            user_id,
            None,
            agent_db.NewInboxItem(
                kind="engine",
                origin=ENGINE_ORIGIN,
                subject=_one_line(subject, SUBJECT_CHARS),
                text=_one_line(text, PREVIEW_CHARS),
                link=link,
                card={"fix": link, "engine": engine_kind},
                request_id=f"engine:{engine_kind}",
            ),
        )
    except Exception:
        logger.exception("Could not open the inbox item of an engine")


def engine_passed(engine_kind: str) -> None:
    """Settle the item of an engine whose safety test passed."""
    if agent_db.settle_inbox_items(
        "resolved", ENGINE_PASSED, kinds=("engine",), request_id=f"engine:{engine_kind}"
    ):
        events.inbox_changed()


def channel_stopped(
    user_id: str,
    channel: str,
    subject: str,
    text: str,
    link: str,
    *,
    since: datetime | None = None,
) -> bool | None:
    """Open the item of an alert channel that stopped, unless one is open. Never raises.

    It pings no channel as a needs-you item: the caller sends its own alert,
    which reaches every channel that is on, whatever its groups. An item
    opened before ``since``, when the channel was last set up, is of an
    earlier stop and does not count.

    Returns:
        True when it opened, False when one was already open, None when it
        could not be read or stored.
    """
    try:
        item_id, opened = agent_db.open_inbox_item_once(
            user_id,
            agent_db.NewInboxItem(
                kind="channel",
                origin=CHANNEL_ORIGIN,
                subject=_one_line(subject, SUBJECT_CHARS),
                text=_one_line(text, PREVIEW_CHARS),
                link=link,
                card={"fix": link, "channel": channel},
                request_id=f"channel:{channel}",
            ),
            since=since,
        )
    except Exception:
        logger.exception("Could not open the inbox item of the %s channel", channel)
        return None
    if item_id is None:
        return None
    if opened:
        events.inbox_changed()
    return opened


def channel_back(channel: str, outcome: str, *, before: datetime | None = None) -> None:
    """Settle the item of an alert channel that works again; with ``before``, only one
    opened before then."""
    if agent_db.settle_inbox_items(
        "resolved",
        outcome,
        kinds=("channel",),
        request_id=f"channel:{channel}",
        created_before=before,
    ):
        events.inbox_changed()


def connector_signed_in(link: str) -> None:
    """Settle the sign-in items that point at a connector just signed in to. Never raises."""
    try:
        if agent_db.settle_inbox_items("resolved", SIGNED_IN, kinds=("sign_in",), link=link):
            events.inbox_changed()
    except Exception:
        logger.exception("Could not settle the sign-in items of %s", link)


@dataclass(frozen=True, slots=True)
class TurnLeft:
    """What a turn's end leaves waiting on the trader.

    Attributes:
        confirm: The ``confirm`` frame it paused on, with the turn's ``trading``.
        questions: Its ``question`` frames.
        link: The page of a connector a server-started turn waits to be signed in to.
        trading: The switch the turn was asked with, which an answer to its
            questions from the Inbox asks with too.
        run_id: The turn's run; a resumed run keeps the id of the run it resumes.
    """

    confirm: Mapping[str, Any] | None = None
    questions: Sequence[Mapping[str, Any]] = ()
    link: str | None = None
    trading: bool = False
    run_id: str = ""


def turn_ended(
    user_id: str, conversation_id: int, origin: str | None, subject: str, left: TurnLeft
) -> None:
    """Open the items a turn's end leaves: its paused calls, its questions, its sign-in. Never raises.

    An empty ``subject`` is the chat's newest question, or its title.
    """
    try:
        if not subject:
            subject = _newest_question(conversation_id)
        if not subject:
            row = agent_db.get_conversation(conversation_id, user_id)
            subject = (row.title if row is not None else None) or ""
        if left.confirm is not None:
            approval_paused(user_id, conversation_id, origin or "", subject, left.confirm)
        for frame in left.questions:
            question_asked(
                user_id,
                conversation_id,
                origin or "",
                subject,
                frame,
                trading=left.trading,
                run_id=left.run_id,
            )
        if left.link and origin:
            sign_in_needed(user_id, conversation_id, origin, subject, left.link)
    except Exception:
        logger.exception("Could not open the inbox items of a turn")


def end_at_restart() -> int:
    """Settle every approval open when OpenAlgo started: its call ended with the process."""
    ended = agent_db.end_open_approvals(EXPIRED_AT_RESTART)
    if ended:
        events.inbox_changed()
    return len(ended)


def _read(user_id: str, item_id: int) -> dict[str, Any]:
    try:
        item = agent_db.get_inbox_item(user_id, item_id)
    except agent_db.InboxUnreadable as exc:
        raise Refused(UNREADABLE, 503) from exc
    if item is None:
        raise Refused(agent_db.INBOX_NOT_FOUND, 404)
    return item


def _must_be_open(item: Mapping[str, Any]) -> None:
    if item.get("state") != agent_db.INBOX_OPEN:
        raise Refused(str(item.get("outcome") or NOT_OPEN), 409)


def has_ended(user_id: str, run_id: str, request_id: str | None = None) -> bool:
    """Whether a call was answered or ended; False when it was never kept or cannot be read."""
    try:
        item = agent_db.inbox_item_of(user_id, run_id=run_id, request_id=request_id)
    except agent_db.InboxUnreadable:
        return False
    return item is not None and item.get("state") != agent_db.INBOX_OPEN


def _must_not_lack(item: Mapping[str, Any]) -> None:
    missing = lacks(item)
    if missing:
        raise Refused(LACKS.format(missing=", ".join(missing)), 409)


def check(user_id: str, item_id: int, *, approve: bool | None = None) -> dict[str, Any]:
    """The trader's open item, ready to answer: approving one that lacks an argument is refused.

    Raises:
        Refused: Not theirs (404), not open (409), lacking an argument (409), unreadable (503).
    """
    item = _read(user_id, item_id)
    _must_be_open(item)
    if approve:
        _must_not_lack(item)
    return item


def _decided(decisions: Mapping[str, bool]) -> str:
    approved = sum(1 for value in decisions.values() if value)
    rejected = len(decisions) - approved
    if not rejected:
        return "Approved."
    if not approved:
        return "Rejected."
    return f"Answered: {approved} approved, {rejected} rejected."


def claim_api(
    user_id: str, run_id: str, conversation_id: int, decisions: Mapping[str, bool]
) -> int | None:
    """Settle the item of an API run about to resume, once; its id.

    A rejection of a run whose item could not be kept goes ahead (None): it does
    nothing. An approval of one is refused, as is any answer to a settled item.

    Raises:
        Refused: Another chat's (404), settled already (409), lacking an argument
            (409), not kept (409), unreadable (503).
    """
    try:
        item = agent_db.inbox_item_of(user_id, run_id=run_id)
    except agent_db.InboxUnreadable as exc:
        raise Refused(UNREADABLE, 503) from exc
    approving = any(decisions.values())
    if item is None:
        if approving:
            raise Refused(NOT_KEPT, 409)
        return None
    if item.get("conversation_id") != conversation_id:
        raise Refused(agent_db.INBOX_NOT_FOUND, 404)
    _must_be_open(item)
    if approving:
        card = item.get("card") or {}
        for requirement in card.get("requirements") or ():
            keys = (requirement.get("tool_call_id"), requirement.get("id"))
            if requirement.get("missing") and any(decisions.get(str(k)) for k in keys if k):
                raise Refused(
                    LACKS.format(missing=", ".join(map(str, requirement["missing"]))), 409
                )
    if not agent_db.settle_inbox_item(int(item["id"]), "trader", _decided(decisions)):
        raise Refused(NOT_OPEN, 409)
    events.inbox_changed()
    return int(item["id"])


def release(item_id: int | None) -> None:
    """Open again an item whose answer could not be carried out."""
    if item_id is None:
        return
    agent_db.reopen_inbox_item(item_id)
    events.inbox_changed()


def answer_engine(
    user_id: str, run_id: str, request_id: str, *, allow: bool, note: str | None = None
) -> Any:
    """Answer an engine's request through its registry, after the gate; the decision.

    Raises:
        Refused: Not theirs (404), settled or ended (409), lacking an argument (409),
            not kept and approved (409), unreadable (503).
    """
    from services.agent.engines import approvals

    try:
        item = agent_db.inbox_item_of(user_id, request_id=request_id)
    except agent_db.InboxUnreadable as exc:
        raise Refused(UNREADABLE, 503) from exc
    if item is not None:
        if item.get("run_id") != run_id:
            raise Refused(agent_db.INBOX_NOT_FOUND, 404)
        _must_be_open(item)
        if allow:
            _must_not_lack(item)
    elif allow:
        waiting = any(
            (request.run_id, request.request_id, request.user_id) == (run_id, request_id, user_id)
            for request in approvals.pending()
        )
        raise Refused(NOT_KEPT, 409) if waiting else Refused(agent_db.INBOX_NOT_FOUND, 404)
    try:
        decision = approvals.answer(run_id, request_id, user_id=user_id, allow=allow, note=note)
    except approvals.UnknownRequest as exc:
        if item is not None and agent_db.settle_inbox_item(
            int(item["id"]), "turn_end", "Its reply ended before you answered, so nothing was done."
        ):
            events.inbox_changed()
            raise Refused(NOT_OPEN, 409) from exc
        raise Refused(agent_db.INBOX_NOT_FOUND, 404) from exc
    except approvals.AlreadyAnswered as exc:
        raise Refused(approvals.ALREADY_ANSWERED, 409) from exc
    if item is not None and agent_db.settle_inbox_item(int(item["id"]), "trader", _answered(allow)):
        events.inbox_changed()
    return decision


def claim_question(item: Mapping[str, Any]) -> bool:
    """Settle a question the trader answered from the Inbox: True for the one that settled it."""
    settled = agent_db.settle_inbox_item(int(item["id"]), "trader", "Answered.")
    if settled:
        events.inbox_changed()
    return settled


def trader_wrote(user_id: str, conversation_id: int) -> None:
    """The trader wrote in a chat: its open questions are answered, and a paused call is passed by."""
    try:
        open_items = agent_db.open_items_in(conversation_id, user_id)
        changed = False
        for item in open_items:
            card = item.get("card") or {}
            if item["kind"] == "question":
                changed |= agent_db.settle_inbox_item(item["id"], "trader", ANSWERED_IN_CHAT)
            elif item["kind"] == "approval" and card.get("source") == "api":
                changed |= agent_db.settle_inbox_item(item["id"], "dismissed", WROTE_PAST)
        if changed:
            events.inbox_changed()
    except Exception:
        logger.exception("Could not settle what the trader answered in chat %s", conversation_id)


def dismiss(user_id: str, item_id: int) -> None:
    """Dismiss an item that asks nothing of a call: a question, a failure, an engine, a sign-in.

    Raises:
        Refused: Not theirs (404), settled (409), an approval (409), unreadable (503).
    """
    item = _read(user_id, item_id)
    _must_be_open(item)
    if item["kind"] == "approval":
        raise Refused(MUST_ANSWER, 409)
    if not agent_db.settle_inbox_item(item_id, "dismissed", DISMISSED):
        raise Refused(NOT_OPEN, 409)
    events.inbox_changed()
