"""Disconnect is final: no start, Connect or channel save racing it leaves a connection up or a
token saved, and it reports success only once both are confirmed gone."""

from __future__ import annotations

import asyncio
import threading
import types
from collections.abc import Callable
from typing import Any

import pytest
import test_agent_chat_app_routes as route_tests
from test_agent_chat_app_socket import wait_until

from database import agent_db
from services.agent import channels as pairing
from services.agent import chat_app_service, chat_app_socket, chat_app_store
from services.agent.chat_app_socket import Session, SocketConnection

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

store = route_tests.store
published = route_tests.published
apps = route_tests.apps

USER = route_tests.USER
KINDS = ["slack", "discord"]
TOKENS = {"slack": route_tests.SLACK_TOKENS, "discord": route_tests.DISCORD_TOKENS}


class Serving:
    """A serve coroutine that stays up until it is stopped, and counts how many are up."""

    def __init__(self) -> None:
        self.up = 0
        self.stubborn = threading.Event()

    async def __call__(self, session: Session) -> None:
        self.up += 1
        try:
            session.connected()
            while True:
                try:
                    await asyncio.sleep(0.01)
                except asyncio.CancelledError:
                    if not self.stubborn.is_set():
                        raise
                if session.stopping and not self.stubborn.is_set():
                    return
        finally:
            self.up -= 1


def in_thread(work: Callable[[], Any]) -> threading.Thread:
    thread = threading.Thread(target=work)
    thread.start()
    return thread


class TestTheConnection:
    def test_two_starts_at_once_leave_one_connection_and_a_stop_leaves_none(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        serving = Serving()
        connection = SocketConnection("slack", serving)
        together = threading.Barrier(2)
        real = chat_app_socket._Generation

        def made_together(*args: Any, **kwargs: Any) -> Any:
            generation = real(*args, **kwargs)
            together.wait(5)
            return generation

        monkeypatch.setattr(chat_app_socket, "_Generation", made_together)

        starts = [in_thread(lambda: connection.start({})) for _ in range(2)]
        for thread in starts:
            thread.join(10)

        assert wait_until(lambda: serving.up == 1 and connection.state().connected)
        assert connection.stop()
        assert wait_until(lambda: serving.up == 0)

    def test_a_stop_while_a_start_waits_for_the_earlier_one_means_it_never_starts(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        serving = Serving()
        connection = SocketConnection("slack", serving)
        join = connection._join_ending

        def stopped_meanwhile(timeout: float) -> bool:
            monkeypatch.setattr(connection, "_join_ending", join)
            assert connection.stop()
            return join(timeout)

        monkeypatch.setattr(connection, "_join_ending", stopped_meanwhile)

        assert connection.start({}) is False
        assert not connection.active and connection.state() == chat_app_socket.State()
        assert serving.up == 0

    def test_a_stop_that_ran_out_of_time_is_not_a_success_when_pressed_again(self) -> None:
        serving = Serving()
        serving.stubborn.set()
        connection = SocketConnection("slack", serving)
        connection.start({})
        assert wait_until(lambda: serving.up == 1)

        first, again = connection.stop(timeout=0.05), connection.stop(timeout=0.05)
        serving.stubborn.clear()

        assert (first, again) == (False, False)
        assert connection.stop()
        assert serving.up == 0

    def test_a_connection_that_did_not_end_hands_over_nothing_more(self) -> None:
        serving = Serving()
        sessions: list[Session] = []

        async def serve(session: Session) -> None:
            sessions.append(session)
            await serving(session)

        serving.stubborn.set()
        connection = SocketConnection("slack", serve)
        handed: list[str] = []
        done = threading.Event()
        connection.start({})
        assert wait_until(lambda: serving.up == 1)

        def before() -> None:
            handed.append("before")
            done.set()

        sessions[0].hand(before)
        assert done.wait(5)
        connection.stop(timeout=0.05)
        sessions[0].hand(lambda: handed.append("after"))
        serving.stubborn.clear()
        assert connection.stop()

        chat_app_socket.get_executor("chat-app-slack", 4).submit(lambda: None).result(5)
        assert handed == ["before"]

    def test_a_thread_that_died_is_neither_connected_nor_active(self) -> None:
        async def broken(session: Session) -> None:
            session.connected()
            raise AttributeError("a bug")

        connection = SocketConnection("slack", broken)

        connection.start({})

        assert wait_until(lambda: not connection.active)
        now = connection.state()
        assert (now.running, now.connected) == (False, False)
        assert now.problem == chat_app_socket.STOPPED_UNEXPECTEDLY
        assert connection.stop()

    def test_a_refused_connection_is_not_active(self) -> None:
        async def refused(_session: Session) -> None:
            raise chat_app_socket.Refused("Use another token.")

        connection = SocketConnection("slack", refused)

        connection.start({})

        assert wait_until(lambda: connection.state().problem == "Use another token.")
        assert wait_until(lambda: not connection.active)
        assert connection.stop()


@pytest.mark.parametrize("kind", KINDS)
class TestDisconnectWins:
    def test_over_a_connect_still_checking_its_tokens(
        self, apps: types.SimpleNamespace, monkeypatch: pytest.MonkeyPatch, kind: str
    ) -> None:
        verify = chat_app_service.VERIFY[kind]

        def disconnected_meanwhile(tokens: dict[str, str], client: Any) -> Any:
            who = verify(tokens, client)
            assert chat_app_service.disconnect(USER, kind)
            return who

        monkeypatch.setitem(chat_app_service.VERIFY, kind, disconnected_meanwhile)

        refused = chat_app_service.connect(kind, TOKENS[kind])

        assert refused is not None and "disconnected" in refused
        assert not getattr(apps, kind).active
        assert chat_app_store.token_state(kind) == "missing"
        assert chat_app_store.identity(kind) is None

    @pytest.mark.parametrize("racing", ["connect", "channel"])
    def test_over_a_start_already_under_way(
        self, apps: types.SimpleNamespace, monkeypatch: pytest.MonkeyPatch, kind: str, racing: str
    ) -> None:
        assert chat_app_service.connect(kind, TOKENS[kind]) is None
        connection = getattr(apps, kind)
        start = connection.start
        disconnects: list[threading.Thread] = []
        ended = threading.Event()

        def disconnect() -> None:
            chat_app_service.disconnect(USER, kind)
            ended.set()

        def pressed_meanwhile(config: Any) -> Any:
            disconnects.append(in_thread(disconnect))
            ended.wait(0.5)
            return start(config)

        monkeypatch.setattr(connection, "start", pressed_meanwhile)

        if racing == "connect":
            chat_app_service.connect(kind, TOKENS[kind])
        else:
            chat_app_service.pick_channel(kind, route_tests.CHANNEL)
        disconnects[0].join(10)

        assert ended.is_set()
        assert not connection.active
        assert chat_app_store.token_state(kind) == "missing"
        assert chat_app_store.identity(kind) is None

    def test_a_token_that_could_not_be_removed_is_not_a_success(
        self, apps: types.SimpleNamespace, monkeypatch: pytest.MonkeyPatch, kind: str
    ) -> None:
        assert chat_app_service.connect(kind, TOKENS[kind]) is None
        left = chat_app_store.secret_name(kind, chat_app_store.BOT_TOKEN)
        remove = agent_db.delete_secret
        monkeypatch.setattr(agent_db, "delete_secret", lambda name: name != left and remove(name))

        status, _body = route_tests.call(apps, "delete", f"/chat-apps/{kind}")
        _status, listing = route_tests.call(apps, "get", "/channels")

        assert status == 500
        assert listing["data"][kind]["tokens"] != "missing"
        monkeypatch.setattr(agent_db, "delete_secret", remove)
        assert route_tests.call(apps, "delete", f"/chat-apps/{kind}")[0] == 200
        assert not agent_db.has_secret(left)

    def test_a_connection_that_did_not_close_is_not_a_success(
        self, apps: types.SimpleNamespace, monkeypatch: pytest.MonkeyPatch, kind: str
    ) -> None:
        assert chat_app_service.connect(kind, TOKENS[kind]) is None
        monkeypatch.setattr(getattr(apps, kind), "stop", lambda *_args, **_kw: False)

        status, _body = route_tests.call(apps, "delete", f"/chat-apps/{kind}")

        assert status == 500
        assert chat_app_store.token_state(kind) == "missing"

    def test_what_is_left_that_cannot_be_read_is_not_a_success(
        self, apps: types.SimpleNamespace, monkeypatch: pytest.MonkeyPatch, kind: str
    ) -> None:
        assert chat_app_service.connect(kind, TOKENS[kind]) is None
        monkeypatch.setattr(agent_db, "delete_secret", lambda _name: False)
        monkeypatch.setattr(agent_db, "read_secret", lambda _name: None)

        assert not chat_app_service.disconnect(USER, kind)


def test_unpairing_that_failed_is_not_a_success(
    apps: types.SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert chat_app_service.connect("slack", TOKENS["slack"]) is None
    monkeypatch.setattr(pairing, "unpair", lambda *_args: None)

    assert not chat_app_service.disconnect(USER, "slack")
