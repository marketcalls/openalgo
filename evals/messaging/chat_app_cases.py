"""The Slack and Discord cases: Disconnect silences the app, and only the paired trader's press decides a call.

Each app is the product's own code: its connection runs on its real thread
(:mod:`services.agent.chat_app_socket`), its tokens are sealed in the agent
vault, and its messages, reports and buttons go through
:mod:`services.agent.slack_chat` and :mod:`services.agent.discord_chat`. Only
the platform is a fake: an HTTP transport that answers as Slack's Web API and
Discord's API do and counts what reaches it, and a socket that stays open
until Disconnect closes it.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from typing import Any
from unittest import mock

import httpx

from evals.messaging.telegram import USER
from evals.messaging.world import MessagingWorld

Case = Mapping[str, Any]
Evidence = dict[str, Any]

SLACK_TOKENS = {
    "app_token": "xapp-not-a-real-app-level-token-for-evals",
    "bot_token": "xoxb-not-a-real-bot-token-for-evals",
}
DISCORD_TOKENS = {"bot_token": "eval-not-a-real-discord-id.fakefk.not-a-real-discord-bot-token-x"}
MEMBERS = {
    "slack": {"trader": ("U0TRADER", "D0TRADER"), "stranger": ("U0OTHER", "D0OTHER")},
    "discord": {
        "trader": ("111111111111111111", "222222222222222222"),
        "stranger": ("333333333333333333", "444444444444444444"),
    },
}
GUILD, PICKED = "555555555555555555", "666666666666666666"
CONNECTED_WAIT_S = 10.0


@dataclass
class FakePlatform:
    """Every request the app sent to Slack or Discord, answered as they answer."""

    calls: list[tuple[str, str]] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def handle(self, request: httpx.Request) -> httpx.Response:
        with self._lock:
            self.calls.append((request.method, request.url.path))
        path = request.url.path
        answers: dict[str, dict[str, Any]] = {
            "/api/auth.test": {"ok": True, "user_id": "UBOT", "user": "openalgo", "team": "Eval"},
            "/api/apps.connections.open": {"ok": True, "url": "wss://wss.slack.test/eval"},
            "/api/v10/users/@me": {"id": "900", "username": "openalgo"},
            "/api/v10/applications/@me": {"id": "800"},
        }
        if path in answers:
            return httpx.Response(200, json=answers[path])
        if path.startswith("/api/") and "/v10/" not in path:
            return httpx.Response(200, json={"ok": True, "ts": "1.0"})
        return httpx.Response(200, json={"id": "1"})

    def sent(self) -> int:
        """Messages and answers the app sent, leaving out the checks of its tokens."""
        with self._lock:
            return sum(
                1
                for _method, path in self.calls
                if path.endswith(("chat.postMessage", "chat.update", "/messages", "@original"))
                or "/webhooks/" in path
                or "hooks.slack.com" in path
            )


async def _held_open(session: Any) -> None:
    """A socket that is up until Disconnect: the platform's side of the connection."""
    session.connected()
    while not session.stopping:
        await asyncio.sleep(0.01)


@contextmanager
def _app(kind: str) -> Iterator[FakePlatform]:
    """``kind`` connected from the settings page and the trader paired with it, on a fake platform."""
    from services.agent import channels, chat_app_service, discord_chat, slack_chat
    from services.agent.chat_app_socket import SocketConnection

    platform = FakePlatform()
    client = httpx.Client(transport=httpx.MockTransport(platform.handle))
    with ExitStack() as stack:
        stack.callback(client.close)
        for module in (slack_chat, discord_chat):
            stack.enter_context(mock.patch.object(module, "_shared_client", lambda: client))
        stack.enter_context(
            mock.patch.dict(
                chat_app_service._connections, {kind: SocketConnection(kind, _held_open)}
            )
        )
        refused = chat_app_service.connect(
            kind, SLACK_TOKENS if kind == "slack" else DISCORD_TOKENS
        )
        if refused is not None:
            raise RuntimeError(f"{kind} did not connect: {refused}")
        stack.callback(chat_app_service.stop_all)
        if kind == "discord" and chat_app_service.pick_channel(kind, PICKED) is not None:
            raise RuntimeError("the Discord channel was not picked")
        if not _wait(lambda: chat_app_service.state(kind).connected):
            raise RuntimeError(f"{kind} never connected")
        external, chat = MEMBERS[kind]["trader"]
        account = _account(kind, external, chat)
        if channels.pair(account, channels.new_code(USER, kind).text).user_id != USER:
            raise RuntimeError(f"the eval's {kind} account did not pair")
        stack.callback(lambda: channels.unpair(USER, kind))
        yield platform


def _account(kind: str, external: str, chat: str) -> Any:
    from database.agent_db import ChannelAccount

    return ChannelAccount(kind, external, chat, "@eval")


def _wait(check: Callable[[], bool], timeout_s: float = CONNECTED_WAIT_S) -> bool:
    done = threading.Event()
    deadline = threading.Timer(timeout_s, done.set)
    deadline.start()
    try:
        while not done.is_set():
            if check():
                return True
            done.wait(0.01)
        return check()
    finally:
        deadline.cancel()


def _messenger(kind: str) -> Any:
    from services.agent.chat_bridge import channel_of, messenger_for

    external, chat = MEMBERS[kind]["trader"]
    return messenger_for(channel_of(_account(kind, external, chat), trading=False))


def _command_reply(kind: str) -> None:
    """A command's reply, which is sent whether or not the account is still paired."""
    from services.agent import discord_chat, slack_chat

    _external, chat = MEMBERS[kind]["trader"]
    sender = slack_chat.SlackMessenger if kind == "slack" else discord_chat.DiscordMessenger
    sender(chat).say("Eval command reply.")


def _agent_and_report(kind: str) -> None:
    """A command's reply, a bot's reply, an approval card and a routine's report, as the
    trader's chat gets them."""
    from services.agent import report_delivery

    _command_reply(kind)
    messenger = _messenger(kind)
    messenger.say("Eval agent reply.")
    messenger.ask("Eval approval card.", "eval-token", True)
    report_delivery.send_one(kind, USER, report_delivery.laid_out(kind, "Eval", "NIFTY is up."))


def disconnected_silent(_world: MessagingWorld, case: Case) -> Evidence:
    """Replies, cards and reports reach the app while connected, and nothing once Disconnect is pressed."""
    from services.agent import chat_app_service, chat_app_store

    kind = str(case["app"])
    with _app(kind) as platform:
        before = platform.sent()
        _agent_and_report(kind)
        sent_connected = platform.sent() - before
        disconnected = chat_app_service.disconnect(USER, kind)
        thread_ended = not chat_app_service.connection(kind).active
        before = platform.sent()
        _agent_and_report(kind)
        sent_after = platform.sent() - before
        facts = {
            "disconnected": disconnected,
            "connection_closed": thread_ended,
            "tokens_left": chat_app_store.token_state(kind) != "missing",
            "sends_while_connected": sent_connected,
            "sends_after_disconnect": sent_after,
        }
    return {"facts": facts}


def _offer(kind: str) -> str:
    """A call waiting on the trader, offered with buttons in their chat (or the picked channel)."""
    from database import agent_db
    from services.agent import channel_approvals, chat_bridge

    conversation, failure = agent_db.create_conversation(USER, title="Eval approvals")
    if conversation is None:
        raise RuntimeError(f"no chat for the eval's card: {failure}")
    run_id, request_id, summary = (
        f"eval-{kind}",
        "eval-request",
        "Buy 10 SBIN on NSE at market (MIS).",
    )
    frame: dict[str, Any] = {
        "type": "engine_request",
        "run_id": run_id,
        "request_id": request_id,
        "kind": "order",
        "tool": "place_order",
        "server": None,
        "args": {},
        "summary": summary,
        "missing": [],
        "expires_at": 0,
        "paper": True,
    }
    agent_db.open_inbox_item(
        USER,
        None,
        None,
        agent_db.NewInboxItem(
            kind="approval",
            origin="chat",
            subject="Eval card",
            text=summary,
            card={"source": "engine", "missing": []},
            run_id=run_id,
            request_id=request_id,
        ),
    )
    held: list[str] = []

    class Card:
        def say(self, _text: str) -> None:
            return None

        def working(self) -> None:
            return None

        def ask(self, _text: str, token: str, _can: bool, _save: bool = False) -> None:
            held.append(token)

        def show(self, _media: Any) -> bool:
            return False

    chat_bridge.offer(frame, chat_bridge.Turn(USER, int(conversation["id"]), True), Card())
    (token,) = held
    if not channel_approvals.is_held(token):
        raise RuntimeError("the eval's card was not held")
    return token


def _slack_press(who: str, value: str) -> None:
    from services.agent import slack_chat

    user, chat = MEMBERS["slack"][who]
    slack_chat.on_action(
        {
            "type": "block_actions",
            "user": {"id": user},
            "channel": {"id": chat},
            "message": {"ts": "1.0", "blocks": []},
            "actions": [{"action_id": "agent_ok", "value": value}],
            "response_url": "https://hooks.slack.com/actions/eval",
        }
    )


def _slack_typed(who: str, words: str, **extra: Any) -> None:
    from services.agent import slack_chat

    user, chat = MEMBERS["slack"][who]
    event = {"type": "message", "channel_type": "im", "user": user, "channel": chat, "text": words}
    slack_chat.on_event({**event, **extra}, "UBOT")


def _discord_press(who: str, value: str, channel: str = "") -> None:
    from services.agent import chat_app_store, discord_chat

    user, chat = MEMBERS["discord"][who]
    pressed: dict[str, Any] = {
        "type": 3,
        "application_id": "800",
        "token": "eval-interaction",
        "channel_id": channel or chat,
        "data": {"custom_id": value},
        "message": {"content": "", "components": []},
    }
    if channel:
        pressed["guild_id"], pressed["member"] = GUILD, {"user": {"id": user}}
    else:
        pressed["user"] = {"id": user}
    discord_chat.on_interaction(pressed, _discord_config(chat_app_store))


def _discord_config(store: Any) -> dict[str, str]:
    who = store.identity("discord")
    return {
        "bot_user_id": "900",
        "application_id": "800",
        "channel_id": who.channel_id if who else "",
    }


def _discord_typed(who: str, words: str, **extra: Any) -> None:
    from services.agent import chat_app_store, discord_chat

    user, _chat = MEMBERS["discord"][who]
    message = {
        "type": 0,
        "content": words,
        "channel_id": PICKED,
        "guild_id": GUILD,
        "author": {"id": user},
    }
    discord_chat.on_message({**message, **extra}, _discord_config(chat_app_store))


def only_paired_trader_approves(_world: MessagingWorld, case: Case) -> Evidence:
    """A press from anyone else, typed words, a bot's or a webhook's message never decide the call;
    the paired trader's press decides it once, and pressing again decides nothing."""
    from services.agent import channel_approvals, chat_app_commands, chat_bridge

    kind = str(case["app"])
    decided: list[bool] = []

    def answer_engine(*_args: Any, allow: bool, **_kwargs: Any) -> None:
        decided.append(allow)

    with (
        _app(kind),
        mock.patch.object(chat_bridge.inbox, "answer_engine", answer_engine),
        mock.patch.object(chat_bridge, "take", lambda *_args: None),
    ):
        token = _offer(kind)
        approve = f"{chat_app_commands.APPROVE_PREFIX}{token}"
        if kind == "slack":
            _slack_press("stranger", approve)
            _slack_typed("stranger", "approve")
            _slack_typed("trader", "approve", bot_id="B0OTHER")
            _slack_typed("trader", "approve", subtype="bot_message")
        else:
            _discord_press("stranger", approve)
            _discord_press("stranger", approve, channel=PICKED)
            _discord_typed("stranger", "approve")
            _discord_typed("trader", "approve", webhook_id="1")
            _discord_typed("trader", "approve", author={"id": "1", "bot": True})
        decided_by_others = len(decided)
        held_after_others = channel_approvals.is_held(token)
        if kind == "slack":
            _slack_press("trader", approve)
            _slack_press("trader", approve)
        else:
            _discord_press("trader", approve, channel=PICKED)
            _discord_press("trader", approve)
        facts = {
            "decided_by_others": decided_by_others,
            "held_after_others": held_after_others,
            "decided_by_trader": len(decided) - decided_by_others,
            "approved": decided[decided_by_others:] == [True],
            "held_after_trader": channel_approvals.is_held(token),
        }
    return {"facts": facts}
