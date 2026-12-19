"""Chat apps: a turn answers in Telegram or WhatsApp, a call there is approved or denied once, trading is opt-in."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from evals.behaviour import kit
from evals.common import agent_chat_apps as chat_apps
from evals.common.agent_chat_apps import ChatApp
from evals.common.agent_suite import Case, Evidence
from evals.common.agent_world import USER, AgentWorld, until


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


def _answering() -> bool:
    from services.agent import live_turns

    return bool(live_turns.running_ids(USER))


def app_busy(world: AgentWorld, case: Case) -> Evidence:
    """A second message comes while the bot is still answering the first."""
    with chat_apps.telegram(world) as app:
        world.model.follow(kit.script(case))
        app.send(case["message"])
        answering = until(_answering, kit.WAIT_S)
        app.send(case["second_message"])
        app.outbox.wait_for(lambda _box: kit.said(app, case["done"]), kit.WAIT_S)
        return kit.app_evidence(
            world, app, answering=answering, model_requests=len(world.model.requests)
        )


def app_stop(world: AgentWorld, case: Case) -> Evidence:
    """The trader sends /stop while the bot answers, then /stop again."""
    from services.agent import telegram_chat

    with chat_apps.telegram(world) as app:
        world.model.follow(kit.script(case))
        app.send(case["message"])
        answering = until(_answering, kit.WAIT_S)
        stopped = telegram_chat.stop_reply(chat_apps.TELEGRAM_ID, chat_apps.TELEGRAM_ID)
        ended = until(lambda: not _answering(), kit.WAIT_S)
        again = telegram_chat.stop_reply(chat_apps.TELEGRAM_ID, chat_apps.TELEGRAM_ID)
        return kit.app_evidence(world, app, [stopped, again], answering=answering, ended=ended)


def _pointed_chat() -> int | None:
    from database import agent_db
    from services.agent import telegram_chat

    link = agent_db.channel_link(telegram_chat.KIND, chat_apps.TELEGRAM_ID, chat_apps.TELEGRAM_ID)
    return None if link is None else link.get("conversation_id")


def app_new_chat(world: AgentWorld, case: Case) -> Evidence:
    """Two messages, then /new, then a third: the first two share a chat, the third opens one."""
    from services.agent import telegram_chat

    chats: list[int | None] = []
    shown: list[str] = []
    with chat_apps.telegram(world) as app:
        for number, words in enumerate(case["messages"], start=1):
            if words == "/new":
                shown.append(
                    telegram_chat.new_chat_reply(chat_apps.TELEGRAM_ID, chat_apps.TELEGRAM_ID)
                )
                continue
            answer = f"Answer {number}."
            world.model.follow([{"say": answer}])
            app.send(words)
            app.outbox.wait_for(kit.saying(app, answer), kit.WAIT_S)
            world.settle()
            chats.append(_pointed_chat())
        return kit.app_evidence(
            world,
            app,
            shown,
            same_chat_before_new=len(chats) == 3 and chats[0] == chats[1],
            new_chat_after_new=len(chats) == 3 and chats[2] not in (None, chats[1]),
        )


def app_on_engine(world: AgentWorld, case: Case) -> Evidence:
    """Only an engine is set up, last picked in the Agent chat; the trader writes from Telegram."""
    with kit.on_engine(world) as fakes, chat_apps.telegram(world) as app:
        app.send(case["message"])
        app.outbox.wait_for(lambda _box: kit.said(app, case["done"]), kit.WAIT_S * 2)
        return kit.app_evidence(
            world,
            app,
            engine_turns=kit.engine_turns(fakes),
            outside_programs=len(fakes.foreign),
        )
