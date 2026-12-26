"""The Slack and Discord connections: Socket Mode envelopes, the Gateway's heartbeat and
interactions, refusals that stop for good, reconnecting and Disconnect, on fake websockets.

Each connection runs on its real thread with its own loop, as in the app; the
platform's websocket and HTTP API are fakes, so nothing reaches the network.
"""

from __future__ import annotations

import asyncio
import json
import logging
import queue
import threading
import time
import types
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest
from chat_app_fakes import DISCORD_TOKEN, SLACK_APP_TOKEN, SLACK_BOT_TOKEN

from services.agent import chat_app_socket, discord_chat, discord_gateway, slack_chat, slack_socket
from services.agent.chat_app_socket import SocketConnection

WAIT_S = 5.0


def wait_until(check: Callable[[], bool], seconds: float = WAIT_S) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.01)
    return check()


class Closed(ConnectionError):
    """A closed websocket, with the close code the platform sent."""

    def __init__(self, code: int | None = None) -> None:
        super().__init__("closed")
        self.rcvd = types.SimpleNamespace(code=code) if code is not None else None


class FakeSocket:
    """A websocket whose frames the test pushes, from any thread."""

    def __init__(self) -> None:
        self.incoming: queue.Queue[str | Closed] = queue.Queue()
        self.sent: list[dict[str, Any]] = []
        self.closed = threading.Event()
        self._lock = threading.Lock()

    def push(self, frame: dict[str, Any]) -> None:
        self.incoming.put(json.dumps(frame))

    def end(self, code: int | None = None) -> None:
        self.incoming.put(Closed(code))

    async def send(self, message: str) -> None:
        with self._lock:
            self.sent.append(json.loads(message))

    def frames(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self.sent)

    async def recv(self) -> str:
        while True:
            if self.closed.is_set():
                raise Closed()
            try:
                frame = self.incoming.get_nowait()
            except queue.Empty:
                await asyncio.sleep(0.005)
                continue
            if isinstance(frame, Closed):
                raise frame
            return frame

    async def close(self) -> None:
        self.closed.set()


class Opener:
    """Hands out a new fake socket for each connection made, and remembers the addresses."""

    def __init__(self) -> None:
        self.sockets: queue.Queue[FakeSocket] = queue.Queue()
        self.made: list[FakeSocket] = []
        self.urls: list[str] = []

    async def __call__(self, url: str) -> FakeSocket:
        socket = FakeSocket()
        self.urls.append(url)
        self.made.append(socket)
        self.sockets.put(socket)
        return socket

    def next(self) -> FakeSocket:
        return self.sockets.get(timeout=WAIT_S)


class Api:
    """The platform's HTTP API, answered by a test's handler and recorded."""

    def __init__(self, handle: Callable[[httpx.Request], httpx.Response]) -> None:
        self.requests: list[httpx.Request] = []
        self._handle = handle

    def client(self) -> httpx.AsyncClient:
        def handle(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            return self._handle(request)

        return httpx.AsyncClient(transport=httpx.MockTransport(handle))


def slack_api(error: str | None = None) -> Api:
    def handle(request: httpx.Request) -> httpx.Response:
        if error:
            return httpx.Response(200, json={"ok": False, "error": error})
        return httpx.Response(200, json={"ok": True, "url": "wss://wss.slack.test/link?ticket=1"})

    return Api(handle)


def discord_api() -> Api:
    return Api(
        lambda request: httpx.Response(204 if "callback" in request.url.path else 200, json={})
    )


@pytest.fixture
def handed() -> list[tuple[Any, tuple[Any, ...]]]:
    return []


@pytest.fixture
def connections() -> Iterator[list[SocketConnection]]:
    made: list[SocketConnection] = []
    discord_gateway._registered.clear()
    yield made
    for connection in made:
        assert connection.stop()
    discord_gateway._registered.clear()


def connection(
    kind: str,
    serve: Any,
    opener: Opener,
    api: Api,
    handed: list[tuple[Any, tuple[Any, ...]]],
    made: list[SocketConnection],
) -> SocketConnection:
    found = SocketConnection(kind, serve, connect=opener, http=api.client)
    found.hand = lambda work, *args: handed.append((work, args))  # type: ignore[method-assign]
    made.append(found)
    return found


SLACK_CONFIG = {"app_token": SLACK_APP_TOKEN, "bot_token": SLACK_BOT_TOKEN, "bot_user_id": "UBOT"}
DISCORD_CONFIG = {
    "bot_token": DISCORD_TOKEN,
    "bot_user_id": "900",
    "application_id": "800",
    "channel_id": "",
}


class TestSlackSocketMode:
    def test_each_envelope_is_acknowledged_and_its_event_handed_over_once(
        self, connections: list[SocketConnection], handed: list[Any]
    ) -> None:
        opener, api = Opener(), slack_api()
        slack = connection("slack", slack_socket.serve, opener, api, handed, connections)

        slack.start(SLACK_CONFIG)
        socket = opener.next()
        socket.push({"type": "hello"})
        event = {"type": "message", "channel_type": "im", "user": "U1", "text": "hi"}
        envelope = {"event_id": "Ev1", "event": event}
        socket.push({"type": "events_api", "envelope_id": "e1", "payload": envelope})
        socket.push({"type": "events_api", "envelope_id": "e2", "payload": envelope})
        socket.push(
            {"type": "interactive", "envelope_id": "e3", "payload": {"type": "block_actions"}}
        )
        socket.push(
            {"type": "slash_commands", "envelope_id": "e4", "payload": {"command": "/openalgo"}}
        )

        assert wait_until(lambda: len(socket.frames()) == 4)
        assert socket.frames() == [{"envelope_id": f"e{n}"} for n in range(1, 5)]
        assert wait_until(lambda: len(handed) == 3)
        assert [work for work, _args in handed] == [
            slack_chat.on_event,
            slack_chat.on_action,
            slack_chat.on_command,
        ]
        assert handed[0][1] == (event, "UBOT", "Ev1")
        assert slack.state().connected and slack.active
        (asked,) = api.requests
        assert asked.headers["authorization"] == f"Bearer {SLACK_APP_TOKEN}"
        assert opener.urls == ["wss://wss.slack.test/link?ticket=1"]

    def test_a_disconnect_envelope_opens_a_new_socket(
        self,
        connections: list[SocketConnection],
        handed: list[Any],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(chat_app_socket, "FIRST_RETRY_S", 0.01)
        opener, api = Opener(), slack_api()
        slack = connection("slack", slack_socket.serve, opener, api, handed, connections)

        slack.start(SLACK_CONFIG)
        first = opener.next()
        first.push({"type": "disconnect", "reason": "refresh_requested"})
        second = opener.next()

        assert first.closed.is_set()
        assert not second.closed.is_set()
        assert len(api.requests) == 2

    def test_a_refused_app_token_stops_for_good_and_says_why(
        self, connections: list[SocketConnection], handed: list[Any]
    ) -> None:
        opener, api = Opener(), slack_api("invalid_auth")
        slack = connection("slack", slack_socket.serve, opener, api, handed, connections)

        slack.start(SLACK_CONFIG)

        assert wait_until(lambda: not slack.state().running)
        assert slack.state().problem == slack_chat.APP_TOKEN_REFUSED
        assert opener.urls == []

    def test_a_dropped_connection_tries_again_and_says_so(
        self,
        connections: list[SocketConnection],
        handed: list[Any],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(chat_app_socket, "FIRST_RETRY_S", 0.2)
        opener, api = Opener(), slack_api()
        slack = connection("slack", slack_socket.serve, opener, api, handed, connections)

        slack.start(SLACK_CONFIG)
        opener.next().end()

        assert wait_until(lambda: slack.state().problem == chat_app_socket.LOST)
        assert slack.state().running and slack.active
        opener.next().push({"type": "hello"})
        assert wait_until(lambda: slack.state().connected)
        assert slack.state().problem == ""


class TestDiscordGateway:
    def start(
        self,
        connections: list[SocketConnection],
        handed: list[Any],
        config: dict[str, str] | None = None,
    ) -> tuple[SocketConnection, FakeSocket, Api]:
        opener, api = Opener(), discord_api()
        gateway = connection("discord", discord_gateway.serve, opener, api, handed, connections)
        gateway.start(config or DISCORD_CONFIG)
        socket = opener.next()
        socket.push({"op": 10, "d": {"heartbeat_interval": 60_000}})
        assert wait_until(lambda: len(socket.frames()) >= 1)
        return gateway, socket, api

    def test_it_identifies_with_direct_messages_only_when_no_channel_is_picked(
        self, connections: list[SocketConnection], handed: list[Any]
    ) -> None:
        _gateway, socket, _api = self.start(connections, handed)

        (identify,) = socket.frames()
        assert identify["op"] == 2
        assert identify["d"]["token"] == DISCORD_TOKEN
        assert identify["d"]["intents"] == discord_gateway.INTENT_DIRECT_MESSAGES

    def test_a_picked_channel_asks_for_server_messages_and_their_content(self) -> None:
        wanted = discord_gateway.intents({**DISCORD_CONFIG, "channel_id": "666666666666666666"})

        assert wanted == (
            discord_gateway.INTENT_DIRECT_MESSAGES
            | discord_gateway.INTENT_GUILD_MESSAGES
            | discord_gateway.INTENT_MESSAGE_CONTENT
        )

    def test_ready_registers_the_slash_commands_once(
        self, connections: list[SocketConnection], handed: list[Any]
    ) -> None:
        gateway, socket, api = self.start(connections, handed)

        socket.push({"op": 0, "t": "READY", "s": 1, "d": {"session_id": "s"}})
        socket.push({"op": 0, "t": "READY", "s": 2, "d": {"session_id": "s"}})

        assert wait_until(lambda: gateway.state().connected)
        assert wait_until(lambda: len(api.requests) == 1)
        time.sleep(0.1)
        (registered,) = api.requests
        assert (registered.method, registered.url.path) == (
            "PUT",
            "/api/v10/applications/800/commands",
        )
        assert registered.headers["authorization"] == f"Bot {DISCORD_TOKEN}"
        names = [command["name"] for command in json.loads(registered.content)]
        assert names == ["new", "stop", "bots", "bot", "usage", "pair", "unpair", "help"]

    def test_a_heartbeat_asked_for_is_sent_with_the_last_sequence(
        self, connections: list[SocketConnection], handed: list[Any]
    ) -> None:
        _gateway, socket, _api = self.start(connections, handed)

        socket.push({"op": 0, "t": "TYPING_START", "s": 7, "d": {}})
        socket.push({"op": 1, "d": None})

        assert wait_until(lambda: {"op": 1, "d": 7} in socket.frames())

    def test_a_message_is_handed_over_and_an_interaction_is_deferred_first(
        self, connections: list[SocketConnection], handed: list[Any]
    ) -> None:
        _gateway, socket, api = self.start(connections, handed)
        message = {"id": "1", "type": 0, "content": "hi", "channel_id": "2", "author": {"id": "3"}}
        command = {"id": "10", "token": "t1", "type": 2, "data": {"name": "new"}}
        pressed = {"id": "11", "token": "t2", "type": 3, "data": {"custom_id": "agent:no:x"}}

        socket.push({"op": 0, "t": "MESSAGE_CREATE", "s": 1, "d": message})
        socket.push({"op": 0, "t": "INTERACTION_CREATE", "s": 2, "d": command})
        socket.push({"op": 0, "t": "INTERACTION_CREATE", "s": 3, "d": pressed})

        assert wait_until(lambda: len(handed) == 3)
        assert [work for work, _args in handed] == [
            discord_chat.on_message,
            discord_chat.on_interaction,
            discord_chat.on_interaction,
        ]
        callbacks = [(request.url.path, json.loads(request.content)) for request in api.requests]
        assert callbacks == [
            ("/api/v10/interactions/10/t1/callback", {"type": 5, "data": {"flags": 64}}),
            ("/api/v10/interactions/11/t2/callback", {"type": 6}),
        ]
        assert all("authorization" not in request.headers for request in api.requests)

    def test_a_refused_token_stops_for_good_and_says_why(
        self, connections: list[SocketConnection], handed: list[Any]
    ) -> None:
        gateway, socket, _api = self.start(connections, handed)

        socket.end(discord_gateway.TOKEN_CLOSE)

        assert wait_until(lambda: not gateway.state().running)
        assert gateway.state().problem == discord_chat.TOKEN_REFUSED

    def test_intents_not_turned_on_stop_for_good_and_say_which(
        self, connections: list[SocketConnection], handed: list[Any]
    ) -> None:
        gateway, socket, _api = self.start(connections, handed)

        socket.end(4014)

        assert wait_until(lambda: not gateway.state().running)
        assert gateway.state().problem == discord_gateway.INTENTS_REFUSED

    def test_reconnect_closes_the_socket_and_identifies_on_a_new_one(
        self,
        connections: list[SocketConnection],
        handed: list[Any],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(chat_app_socket, "FIRST_RETRY_S", 0.01)
        opener, api = Opener(), discord_api()
        gateway = connection("discord", discord_gateway.serve, opener, api, handed, connections)
        gateway.start(DISCORD_CONFIG)
        first = opener.next()
        first.push({"op": 10, "d": {"heartbeat_interval": 60_000}})

        first.push({"op": 7, "d": None})

        second = opener.next()
        assert first.closed.is_set() and not second.closed.is_set()


class TestDisconnect:
    def test_stop_closes_the_socket_and_ends_the_thread(
        self, connections: list[SocketConnection], handed: list[Any]
    ) -> None:
        opener, api = Opener(), slack_api()
        slack = connection("slack", slack_socket.serve, opener, api, handed, connections)
        slack.start(SLACK_CONFIG)
        socket = opener.next()
        socket.push({"type": "hello"})
        assert wait_until(lambda: slack.state().connected)

        assert slack.stop() is True

        assert socket.closed.is_set()
        assert not slack.active
        assert slack.state() == chat_app_socket.State()
        assert not any(thread.name == "OpenAlgoChatApp-slack" for thread in threading.enumerate())

    def test_a_stopped_start_never_marks_a_later_one(
        self, connections: list[SocketConnection], handed: list[Any]
    ) -> None:
        opener, api = Opener(), slack_api()
        slack = connection("slack", slack_socket.serve, opener, api, handed, connections)
        slack.start(SLACK_CONFIG)
        first = opener.next()

        slack.start(SLACK_CONFIG)
        second = opener.next()
        first.push({"type": "hello"})

        assert first.closed.is_set()
        assert not slack.state().connected
        second.push({"type": "hello"})
        assert wait_until(lambda: slack.state().connected)

    def test_no_token_is_logged(
        self,
        connections: list[SocketConnection],
        handed: list[Any],
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(chat_app_socket, "FIRST_RETRY_S", 0.01)
        caplog.set_level(logging.DEBUG)
        opener, api = Opener(), discord_api()
        gateway = connection("discord", discord_gateway.serve, opener, api, handed, connections)
        gateway.start(DISCORD_CONFIG)
        socket = opener.next()
        socket.push({"op": 10, "d": {"heartbeat_interval": 60_000}})
        socket.push({"op": 0, "t": "READY", "s": 1, "d": {}})
        socket.end(4000)
        opener.next()
        gateway.stop()

        assert caplog.records
        assert all(DISCORD_TOKEN not in record.getMessage() for record in caplog.records)
