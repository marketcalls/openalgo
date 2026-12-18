"""The WhatsApp cases: a stopped bot sends nothing, and a restart restores the session WhatsApp still accepts.

The bot is the product's own ``WhatsAppBotService``: its thread, its pump, its
session saves and its sends. Only ``wars`` is a fake, a client of
:class:`evals.common.fake_wars.WhatsAppServer`.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from typing import Any

from evals.common.fake_wars import ServedWhatsApp, WhatsAppServer, served_by, tag_of
from evals.messaging.paths import deliver, notify, order_event, routine_report, sent_at_once
from evals.messaging.telegram import USER
from evals.messaging.world import MessagingWorld

Case = Mapping[str, Any]
Evidence = dict[str, Any]
SAVE_FIRST_S = 0.2
SAVE_EVERY_S = 0.3
SAVED_TIMEOUT_S = 10.0
WhatsAppPath = Callable[[MessagingWorld], str | None]


def _pair(server: WhatsAppServer) -> None:
    from database.whatsapp_db import save_session_blob

    if not save_session_blob(server.keys(), owner_username=USER):
        raise RuntimeError("could not store the eval's WhatsApp pairing")


def _sent() -> int:
    return sum(len(client.sent) for client in ServedWhatsApp.created)


def _order_alert(world: MessagingWorld) -> None:
    deliver("whatsapp", order_event(world.api_key))


def _routine_report(_world: MessagingWorld) -> str | None:
    return routine_report("whatsapp")


def _notify_api(world: MessagingWorld) -> None:
    notify(world, "whatsapp/notify", {"self": True, "message": "Eval notification."})


def _flow_alert(world: MessagingWorld) -> None:
    from services.flow_openalgo_client import FlowOpenAlgoClient

    FlowOpenAlgoClient(world.api_key).whatsapp("Eval flow alert.")


def _agent_reply(_world: MessagingWorld) -> None:
    from services.agent.whatsapp_chat import WhatsAppMessenger

    WhatsAppMessenger(USER).say("Eval agent reply.")


WHATSAPP_PATHS: dict[str, WhatsAppPath] = {
    "order_alert": _order_alert,
    "routine_report": _routine_report,
    "notify_api": _notify_api,
    "flow_alert": _flow_alert,
    "agent_reply": _agent_reply,
}


def _count(world: MessagingWorld, path: WhatsAppPath) -> tuple[int, str | None]:
    """How many messages one path sent, and what a routine's run recorded for WhatsApp when the path is one."""
    before = _sent()
    recorded = path(world)
    return _sent() - before, recorded


def _whatsapp_paths(world: MessagingWorld) -> dict[str, Any]:
    """Each send path fired with the paired device connected, then again after the WhatsApp page's Stop."""
    if "whatsapp_paths" in world.shared:
        return dict(world.shared["whatsapp_paths"])
    from services.whatsapp_alert_service import alert_executor
    from services.whatsapp_bot_service import whatsapp_bot_service as service

    server = WhatsAppServer()
    with served_by(server), sent_at_once(alert_executor):
        _pair(server)
        started, said = service.start_bot()
        running = {name: _count(world, path) for name, path in WHATSAPP_PATHS.items()}
        stopped, stop_said = service.stop_bot()
        ready = service.is_ready()
        after = {name: _count(world, path) for name, path in WHATSAPP_PATHS.items()}
    found: dict[str, Any] = {}
    for name in WHATSAPP_PATHS:
        (sent_running, recorded_running), (sent_after, recorded_after) = running[name], after[name]
        facts: dict[str, Any] = {
            "started": started,
            "sends_while_running": sent_running,
            "stopped": stopped,
            "ready_after_stop": ready,
            "sends_after_stop": sent_after,
        }
        if recorded_running is not None:
            facts["recorded_while_running"] = recorded_running
            facts["recorded_after_stop"] = recorded_after
        found[name] = {"facts": facts, "answers": {"start": said, "stop": stop_said}}
    world.shared["whatsapp_paths"] = found
    return dict(found)


def whatsapp_stopped_path(world: MessagingWorld, case: Case) -> Evidence:
    """One send path: it reaches WhatsApp while the device is connected, and sends nothing once stopped."""
    return dict(_whatsapp_paths(world)[str(case["path"])])


def _stored_tag() -> str:
    from database.whatsapp_db import load_session_blob

    stored = load_session_blob()
    return tag_of(stored) if stored else ""


def _saved(server: WhatsAppServer) -> bool:
    expected = tag_of(server.keys())
    deadline = time.monotonic() + SAVED_TIMEOUT_S
    while time.monotonic() < deadline:
        if _stored_tag() == expected:
            return True
        time.sleep(0.05)
    return _stored_tag() == expected


def whatsapp_restart(world: MessagingWorld, case: Case) -> Evidence:
    """WhatsApp moves the keys on while the bot runs; after a restart the stored session still logs in."""
    from database.whatsapp_db import get_bot_config
    from services.whatsapp_bot_service import WhatsAppBotService

    server = WhatsAppServer()
    rotations = int(case.get("rotations", 4))
    with served_by(server):
        _pair(server)
        first = WhatsAppBotService(
            first_save_seconds=SAVE_FIRST_S, save_interval_seconds=SAVE_EVERY_S
        )
        started, _said = first.start_bot()
        kept_up = []
        for _ in range(rotations):
            server.rotate()
            kept_up.append(_saved(server))
        server.rotate()
        first.stop_for_exit()
        saved_at_exit = _stored_tag() == tag_of(server.keys())
        second = WhatsAppBotService()
        restarted, said = second.start_bot()
        ready = second.is_ready()
        logged_out = second.unavailable_reason()
        second.stop_bot()
    return {
        "logins": [{"session": tag, "taken": taken} for tag, taken in server.logins],
        "facts": {
            "started": started,
            "every_rotation_saved_while_running": bool(kept_up) and all(kept_up),
            "saved_at_exit": saved_at_exit,
            "restarted": restarted,
            "ready_after_restart": ready,
            "logged_out_after_restart": logged_out is not None,
            "still_paired": bool((get_bot_config() or {}).get("is_paired")),
            "last_login_taken": bool(server.logins) and server.logins[-1][1],
        },
        "answers": {"restart": said, "logged_out": logged_out},
    }
