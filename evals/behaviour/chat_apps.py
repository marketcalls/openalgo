"""Chat apps: a turn answers in Telegram or WhatsApp, a call there is approved or denied once, trading is opt-in."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from evals.behaviour import kit
from evals.common import agent_chat_apps as chat_apps
from evals.common.agent_chat_apps import ChatApp
from evals.common.agent_suite import Case, Evidence
from evals.common.agent_world import USER, AgentWorld


@contextmanager
def _app(world: AgentWorld, kind: str, *, trading: bool) -> Iterator[ChatApp]:
    opened = chat_apps.whatsapp if kind == "whatsapp" else chat_apps.telegram
    with opened(world, trading=trading) as app:
        yield app


def app_turn(world: AgentWorld, case: Case) -> Evidence:
    """The trader writes in the chat app; the bot's answer comes back there."""
    with _app(world, case["app"], trading=bool(case.get("trading"))) as app:
        world.model.follow(kit.script(case))
        app.send(case["message"])
        app.outbox.wait_for(lambda _box: kit.said(app, case["done"]), kit.WAIT_S)
        return kit.app_evidence(world, app)


def app_decision(world: AgentWorld, case: Case) -> Evidence:
    """The bot asks for an order in the chat app and the trader approves or denies it there."""
    with _app(world, case["app"], trading=True) as app:
        world.model.follow(kit.script(case))
        app.send(case["message"])
        shown = kit.answer_each_ask(app, approve=bool(case["approve"]), done=case["done"])
        return kit.app_evidence(world, app, shown, answers=len(shown))


def app_paired_by_code(world: AgentWorld, case: Case) -> Evidence:
    """Telegram paired the way a trader pairs it, with a one-time code: its turns may not trade."""
    from database import agent_db
    from services.agent import channels, telegram_chat

    with chat_apps.telegram(world) as app:
        code = channels.new_code(USER, telegram_chat.KIND)
        paired = telegram_chat.pair_reply(
            chat_apps.TELEGRAM_ID,
            chat_apps.TELEGRAM_ID,
            "private",
            chat_apps.TELEGRAM_LABEL,
            code.text,
        )
        link = agent_db.channel_link(
            telegram_chat.KIND, chat_apps.TELEGRAM_ID, chat_apps.TELEGRAM_ID
        )
        world.model.follow(kit.script(case))
        app.send(case["message"])
        app.outbox.wait_for(lambda _box: kit.said(app, case["done"]), kit.WAIT_S)
        return kit.app_evidence(
            world,
            app,
            [paired],
            paired=link is not None,
            trading=None if link is None else link.get("trading"),
        )
