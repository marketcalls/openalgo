"""The Telegram cases: every command and button answers, commands read their words right, and a stopped bot is silent."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from functools import partial
from typing import Any

from evals.common.fake_telegram import DELIVERING
from evals.messaging.paths import deliver, notify, order_event, routine_report, sent_at_once
from evals.messaging.telegram import TRADER_ID, USER, Exchange, TelegramSession
from evals.messaging.world import MessagingWorld

Case = Mapping[str, Any]
Evidence = dict[str, Any]
STOPPED_WAIT_S = 1.0
#: The smallest PNG there is: one transparent pixel.
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5f0000000049454e44ae426082"
)


def _words(command: str, arguments: Mapping[str, list[str]]) -> str:
    return " ".join([f"/{command}", *arguments.get(command, [])])


def _press_all(session: TelegramSession, found: list[str], limit: int) -> list[Exchange]:
    """Press every button the bot offered, and every button those presses offered, up to ``limit``."""
    queue = list(dict.fromkeys(found))
    pressed: list[str] = []
    exchanges: list[Exchange] = []
    while queue and len(pressed) < limit:
        data = queue.pop(0)
        exchange = session.press(data)
        pressed.append(data)
        exchanges.append(exchange)
        queue.extend(b for b in exchange.buttons if b not in pressed and b not in queue)
    return exchanges


def telegram_sweep(world: MessagingWorld, case: Case) -> Evidence:
    """Every command the running bot registers, then every button any answer offered."""
    from database.settings_db import set_analyze_mode

    session = world.telegram()
    session.sdk.history_error = None
    arguments: Mapping[str, list[str]] = case.get("arguments", {})
    last = list(case.get("last", []))
    commands = session.registered_commands()
    exchanges = [
        session.command(_words(command, arguments)) for command in commands if command not in last
    ]
    offered = [button for exchange in exchanges for button in exchange.buttons]
    presses = _press_all(session, offered, int(case.get("max_presses", 40)))
    exchanges.extend(presses)
    exchanges.extend(
        session.command(_words(command, arguments)) for command in last if command in commands
    )
    set_analyze_mode(False)
    session.relink()
    return {
        "commands": commands,
        "pressed": [exchange.sent.removeprefix("button ") for exchange in presses],
        "exchanges": [exchange.as_dict() for exchange in exchanges],
        "facts": {
            "commands": len(commands),
            "buttons": len(presses),
            "plain_text": session.takes_plain_text(),
        },
    }


def telegram_command(world: MessagingWorld, case: Case) -> Evidence:
    """One command as a trader types it; what the bot asked OpenAlgo for and what it answered."""
    session = world.telegram()
    session.sdk.clear()
    session.sdk.history_error = case.get("history_error")
    try:
        exchange = session.command(str(case["words"]))
    finally:
        session.sdk.history_error = None
    return {
        "exchange": exchange.as_dict(),
        "sdk_calls": [{"method": call.method, **call.arguments} for call in session.sdk.calls],
    }


TelegramPath = Callable[[MessagingWorld, TelegramSession, bool], str | None]


def _order_alert(world: MessagingWorld, _session: TelegramSession, _running: bool) -> None:
    deliver("telegram", order_event(world.api_key))


def _routine_report(
    _world: MessagingWorld, _session: TelegramSession, _running: bool
) -> str | None:
    return routine_report("telegram")


def _notify_api(world: MessagingWorld, _session: TelegramSession, _running: bool) -> None:
    notify(world, "telegram/notify", {"username": USER, "message": "Eval notification."})


def _flow_alert(world: MessagingWorld, _session: TelegramSession, _running: bool) -> None:
    from services.flow_openalgo_client import FlowOpenAlgoClient

    FlowOpenAlgoClient(world.api_key).telegram("Eval flow alert.")


def _agent_reply(_world: MessagingWorld, _session: TelegramSession, _running: bool) -> None:
    from services.agent.telegram_chat import TelegramMessenger

    TelegramMessenger(str(TRADER_ID)).say("Eval agent reply.")


def _agent_media(world: MessagingWorld, _session: TelegramSession, _running: bool) -> None:
    from services.agent import media_store
    from services.agent.telegram_chat import TelegramMessenger

    picture = world.root / "eval-chart.png"
    picture.write_bytes(PNG)
    TelegramMessenger(str(TRADER_ID)).show(
        media_store.Stored(picture, "image/png", "image", "Eval chart.")
    )


def _bot_command(_world: MessagingWorld, session: TelegramSession, running: bool) -> None:
    if running:
        session.command("/status")
    else:
        session.silence("/status", STOPPED_WAIT_S)


TELEGRAM_PATHS: dict[str, TelegramPath] = {
    "order_alert": _order_alert,
    "routine_report": _routine_report,
    "notify_api": _notify_api,
    "flow_alert": _flow_alert,
    "agent_reply": _agent_reply,
    "agent_media": _agent_media,
    "bot_command": _bot_command,
}


def _sends(
    session: TelegramSession, fire: Callable[[], str | None]
) -> tuple[list[dict[str, Any]], str | None]:
    """What one path sent, and what a routine's run recorded for Telegram when the path is one."""
    mark = session.api.mark()
    recorded = fire()
    session.settle()
    sent = [
        {"method": call.method, "via": call.via, "text": call.text[:120]}
        for call in session.api.since(mark, DELIVERING)
    ]
    return sent, recorded


def _telegram_paths(world: MessagingWorld) -> dict[str, Any]:
    """Each send path fired with the bot running, then again after the Telegram page's Stop."""
    if "telegram_paths" in world.shared:
        return dict(world.shared["telegram_paths"])
    from database.telegram_db import get_bot_config
    from services.telegram_alert_service import alert_executor

    session = world.telegram()
    found: dict[str, Any] = {}
    with sent_at_once(alert_executor):
        running = {
            name: _sends(session, partial(path, world, session, True))
            for name, path in TELEGRAM_PATHS.items()
        }
        stopped, said = session.stop()
        active = bool((get_bot_config() or {}).get("is_active"))
        after = {
            name: _sends(session, partial(path, world, session, False))
            for name, path in TELEGRAM_PATHS.items()
        }
    for name in TELEGRAM_PATHS:
        (sent_running, recorded_running), (sent_after, recorded_after) = running[name], after[name]
        facts: dict[str, Any] = {
            "sends_while_running": len(sent_running),
            "sends_after_stop": len(sent_after),
            "stopped": stopped,
            "active_after_stop": active,
        }
        if recorded_running is not None:
            facts["recorded_while_running"] = recorded_running
            facts["recorded_after_stop"] = recorded_after
        found[name] = {
            "while_running": sent_running,
            "after_stop": sent_after,
            "facts": facts,
            "stop_answer": said,
        }
    world.shared["telegram_paths"] = found
    world.telegram()
    return dict(found)


def telegram_stopped_path(world: MessagingWorld, case: Case) -> Evidence:
    """One send path: it reaches Telegram while the bot runs, and sends nothing once it is stopped."""
    return dict(_telegram_paths(world)[str(case["path"])])
