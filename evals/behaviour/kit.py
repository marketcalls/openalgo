"""What the behaviour scenarios share: evidence from the world, routines made for one case, chat app answers."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from evals.common import agent_engines as engines
from evals.common import agent_routines as routines
from evals.common.agent_chat_apps import ChatApp, Outbox
from evals.common.agent_suite import Case, Evidence, turn_evidence
from evals.common.agent_world import AgentWorld, Stream

APPROVE_BUTTON = "agent:ok:"
DENY_BUTTON = "agent:no:"
ASKS = "Your bot asks to:"
WAIT_S = 30.0


def order(quantity: int, symbol: str = "SBIN") -> dict[str, Any]:
    """A market intraday buy, as the scripted model asks for it."""
    return {
        "symbol": symbol,
        "exchange": "NSE",
        "action": "BUY",
        "quantity": quantity,
        "product": "MIS",
        "price_type": "MARKET",
    }


def evidence(
    world: AgentWorld,
    streams: Sequence[Stream] = (),
    *,
    facts: Mapping[str, Any] | None = None,
    **extra: Any,
) -> Evidence:
    """The scored evidence: ``streams`` when the case followed them, else every frame tapped."""
    followed = list(streams) or [Stream(200, [frame.data for frame in world.tap.frames])]
    found = turn_evidence(world, followed)
    found["offered"] = sorted({name for request in world.model.requests for name in request.tools})
    found["facts"] = dict(facts or {})
    found.update(extra)
    return found


@contextmanager
def made(world: AgentWorld, routine: routines.Routine) -> Iterator[dict[str, Any]]:
    """``routine`` made over the routes for the block's length, then deleted; yields its data."""
    status, data = routines.create(world, routine)
    if status != 201:
        raise RuntimeError(f"could not make routine {routine.name}: {status} {data}")
    try:
        yield data
    finally:
        world.call("DELETE", f"/routines/{data['id']}")


@contextmanager
def trading_every_day() -> Iterator[None]:
    """Every day counts as a trading day, as the scratch world has no market calendar."""
    from services.agent import routines as product_routines

    original = product_routines.trading_day
    product_routines.trading_day = lambda _day: True  # type: ignore[assignment]
    try:
        yield
    finally:
        product_routines.trading_day = original


def inbox_line(world: AgentWorld, conversation_id: int | None) -> dict[str, Any]:
    """The newest inbox line of one chat, or an empty one."""
    return next(
        (line for line in world.inbox() if line.get("conversation_id") == conversation_id), {}
    )


@dataclass(frozen=True)
class Mark:
    """The newest message and Inbox item when a case began, so it reads only what came after."""

    message: int
    inbox: int


def mark() -> Mark:
    from sqlalchemy import func

    from database import agent_db

    def newest(column: Any) -> int:
        return int(agent_db.db_session.query(func.max(column)).scalar() or 0)

    return Mark(newest(agent_db.AgMessage.id), newest(agent_db.AgInbox.id))


def inbox_items_since(since: Mark) -> int:
    """Every Inbox item of the trader opened since ``since``, on any chat or none, in any state."""
    from database import agent_db
    from evals.common.agent_world import USER

    return int(
        agent_db.db_session.query(agent_db.AgInbox)
        .filter(agent_db.AgInbox.user_id == USER, agent_db.AgInbox.id > since.inbox)
        .count()
    )


def reports_of(routine_id: int, since: Mark) -> list[dict[str, Any]]:
    """Every message written after ``since`` as a report of the routine: its chat, that chat's kind, its text.

    A deleted routine's id can be given again, and its reports stay in the chats they reached.
    """
    from database import agent_db
    from evals.common.agent_world import USER

    found: list[dict[str, Any]] = []
    rows = agent_db.db_session.query(agent_db.AgMessage).filter(
        agent_db.AgMessage.role == "assistant", agent_db.AgMessage.id > since.message
    )
    for row in rows:
        message = agent_db.message_to_dict(row)
        for notice in message["notices"]:
            if (
                isinstance(notice, Mapping)
                and notice.get("type") == agent_db.REPORT_NOTICE
                and notice.get("routine_id") == routine_id
            ):
                chat = agent_db.get_conversation(int(message["conversation_id"]), USER)
                found.append(
                    {
                        "conversation_id": int(message["conversation_id"]),
                        "chat_kind": chat.kind if chat is not None else None,
                        "text": message["content"],
                    }
                )
    return found


def came_back(world: AgentWorld, conversation_id: int | None, since: Mark) -> dict[str, Any]:
    """What the clock brought back into a chat: the origins of the turns it started there and the answers after them."""
    messages = world.messages(conversation_id) if conversation_id is not None else []
    first = next((n for n, message in enumerate(messages) if message.get("origin")), len(messages))
    return {
        "came_back_as": [message["origin"] for message in messages if message.get("origin")],
        "answers_after": [
            message["content"] for message in messages[first:] if message["role"] == "assistant"
        ],
        "inbox_items": inbox_items_since(since),
    }


def asks(app: ChatApp) -> int:
    return sum(1 for text in app.outbox.texts() if text.startswith(ASKS))


def said(app: ChatApp, text: str) -> bool:
    return any(text in shown for shown in app.outbox.texts())


def _choice(app: ChatApp, approve: bool) -> str:
    if app.kind == "whatsapp":
        return "approve" if approve else "deny"
    prefix = APPROVE_BUTTON if approve else DENY_BUTTON
    return next(button for button in reversed(app.outbox.buttons()) if button.startswith(prefix))


def answer_each_ask(app: ChatApp, *, approve: bool, done: str, limit: int = 6) -> list[str]:
    """Answer every call the chat app offers, as the trader would, until ``done`` is said.

    Returns what each answer showed in place of the buttons.
    """
    shown: list[str] = []
    while len(shown) < limit:
        app.outbox.wait_for(_asked_again_or_done(app, len(shown), done), WAIT_S)
        if asks(app) <= len(shown):
            break
        shown.append(app.press(_choice(app, approve)))
    app.outbox.wait_for(lambda _box: said(app, done), WAIT_S)
    return shown


def saying(app: ChatApp, text: str) -> Callable[[Outbox], bool]:
    """A check that the chat app has said ``text``, for :meth:`Outbox.wait_for`."""
    return lambda _box: said(app, text)


def _asked_again_or_done(app: ChatApp, answered: int, done: str) -> Callable[[Outbox], bool]:
    return lambda _box: asks(app) > answered or said(app, done)


def app_evidence(
    world: AgentWorld, app: ChatApp, shown: Sequence[str] = (), **facts: Any
) -> Evidence:
    """The evidence of a chat app case: the world's, and every message the app showed."""
    world.settle()
    return evidence(world, facts=facts, app_texts=[*app.outbox.texts(), *shown])


def script(case: Case, key: str = "script") -> list[dict[str, Any]]:
    """The case's model script, each ``{"order": n}`` step a call to place that order.

    An order step keeps its other keys, such as ``repeat`` and ``vary``.
    """
    steps: list[dict[str, Any]] = []
    for step in case[key]:
        if "order" in step:
            rest = {name: value for name, value in step.items() if name != "order"}
            steps.append({"call": "place_order", "args": order(int(step["order"])), **rest})
        else:
            steps.append(dict(step))
    return steps


@contextmanager
def on_engine(world: AgentWorld) -> Iterator[engines.FakeEngines]:
    """The fake Claude Code as the only model, picked last in the Agent chat, for the block's length.

    Its model row is deleted after, so the next case meets the scripted API
    model as the default again and can add the engine anew.
    """
    with engines.fake_engines(world) as fakes, engines.no_api_default(world):
        model_id = engines.add_engine(world)
        engines.pick(model_id)
        try:
            yield fakes
        finally:
            world.settle()
            world.call("DELETE", f"/models/{model_id}")


def engine_turns(fakes: engines.FakeEngines) -> int:
    """How many turns the fake engine played; its version and sign-in checks are not turns."""
    return sum(1 for call in fakes.calls() if "-p" in (call.get("argv") or []))
