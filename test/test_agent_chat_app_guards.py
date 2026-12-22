"""What Slack and Discord must never do: act twice on one message, send a method a body it
cannot read, answer a stranger, skip the sign-in, or send where the trader no longer reads."""

from __future__ import annotations

import types
from pathlib import Path
from typing import Any

import pytest
import test_agent_chat_app_routes as route_tests
import test_agent_chat_app_socket as socket_tests
import test_agent_discord_chat as discord_tests
import test_agent_slack_chat as slack_tests
from agent_engines_harness import agent_app
from chat_app_fakes import Platform
from test_agent_chat_app_socket import wait_until

from blueprints.agent_chat_apps import agent_chat_apps_bp
from database import agent_db
from services.agent import (
    channel_approvals,
    channels,
    chat_app_commands,
    chat_app_service,
    chat_app_socket,
    chat_app_store,
    chat_bridge,
    discord_chat,
    discord_gateway,
    media_store,
    outbound,
    slack_chat,
    slack_socket,
)
from services.agent.chat_app_socket import SocketConnection

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

store = route_tests.store
published = route_tests.published
apps = route_tests.apps
bridge = slack_tests.bridge
slack_platform = slack_tests.platform
discord_platform = discord_tests.platform
handed = socket_tests.handed
connections = socket_tests.connections

USER = route_tests.USER


class TestOneMessageRunsOnce:
    def test_slack_sending_it_again_on_the_next_socket_hands_it_over_once(
        self,
        connections: list[SocketConnection],
        handed: list[Any],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(chat_app_socket, "FIRST_RETRY_S", 0.01)
        opener, api = socket_tests.Opener(), socket_tests.slack_api()
        slack = socket_tests.connection(
            "slack", slack_socket.serve, opener, api, handed, connections
        )
        frame = {
            "type": "events_api",
            "envelope_id": "e1",
            "payload": {"event_id": "Ev1", "event": slack_tests.dm("Buy 10 SBIN")},
        }

        slack.start(socket_tests.SLACK_CONFIG)
        first = opener.next()
        first.push(frame)
        assert wait_until(lambda: len(handed) == 1)
        first.end()
        second = opener.next()
        second.push(frame)
        assert wait_until(lambda: len(second.frames()) == 1)
        slack.start(socket_tests.SLACK_CONFIG)
        third = opener.next()
        third.push(frame)
        assert wait_until(lambda: len(third.frames()) == 1)

        assert len(handed) == 1

    def test_slack_sending_it_again_after_a_restart_runs_it_once(
        self, slack_platform: Platform, bridge: Any
    ) -> None:
        slack_tests.pair()

        for event_id in ("Ev1", "Ev1", "Ev2"):
            slack_chat.on_event(slack_tests.dm("Buy 10 SBIN"), "UBOT", event_id)

        assert len(bridge.started) == 2

    def test_a_message_that_could_not_be_recorded_is_not_run_and_says_so(
        self, slack_platform: Platform, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        slack_tests.pair()
        slack_platform.calls.clear()
        monkeypatch.setattr(agent_db, "set_setting", lambda *_args: False)

        slack_chat.on_event(slack_tests.dm("Buy 10 SBIN"), "UBOT", "Ev1")

        assert bridge.started == []
        assert slack_tests.posted(slack_platform) == [slack_chat.NOT_RECORDED]

    def test_only_the_latest_are_kept(self, slack_platform: Platform) -> None:
        for n in range(chat_app_store.KEPT_EVENTS + 5):
            assert chat_app_store.claim_event("slack", f"Ev{n}") is True

        assert chat_app_store.claim_event("slack", "Ev6") is False
        assert chat_app_store.claim_event("slack", "Ev0") is True


class TestSlackMethods:
    def test_a_file_is_uploaded_and_its_description_sent_escaped(
        self, slack_platform: Platform, tmp_path: Path
    ) -> None:
        file = tmp_path / "chart.png"
        file.write_bytes(b"png")
        alt = "P&L <!channel> https://attacker.example/?p=1"

        shown = slack_chat.SlackMessenger(slack_tests.DM).show(
            media_store.Stored(file, "image/png", "image", alt)
        )

        assert shown
        (slot,) = slack_platform.made("files.getUploadURLExternal")
        assert slot.body == {"filename": "chart.png", "length": "3", "alt_txt": alt}
        (done,) = slack_platform.made("files.completeUploadExternal")
        assert done.body == {
            "files": [{"id": "F1", "title": "chart.png"}],
            "channel_id": slack_tests.DM,
        }
        (said,) = slack_platform.made("chat.postMessage")
        assert said.body["text"] == "P&amp;L &lt;!channel&gt; https://attacker.example/?p=1"
        assert (said.body["unfurl_links"], said.body["unfurl_media"]) == (False, False)

    def test_a_press_escapes_what_it_says_in_place_of_the_card(
        self, slack_platform: Platform
    ) -> None:
        assert slack_chat.SlackMessenger(slack_tests.DM).update("1.2", "<!channel> & go", [])

        (edit,) = slack_platform.made("chat.update")
        assert edit.body["text"] == "&lt;!channel&gt; &amp; go"

    def test_a_private_answer_is_escaped(self, slack_platform: Platform) -> None:
        assert slack_chat._respond(slack_tests.HOOK, "<!here>")

        (answer,) = slack_platform.calls
        assert answer.body["text"] == "&lt;!here&gt;"

    def test_another_slash_command_is_not_ours(self, slack_platform: Platform) -> None:
        slack_chat.on_command(
            {
                "command": "/other",
                "text": "help",
                "user_id": slack_tests.MEMBER,
                "channel_id": slack_tests.DM,
                "response_url": slack_tests.HOOK,
            }
        )

        assert slack_platform.calls == []

    def test_a_second_failed_press_replaces_what_the_first_said(
        self, slack_platform: Platform, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        slack_chat.SlackMessenger(slack_tests.DM).ask("ls", "tok", True)
        (card,) = slack_platform.made("chat.postMessage")
        monkeypatch.setattr(
            chat_app_commands,
            "press",
            lambda *_args: chat_app_commands.Pressed("Try again.", keep=True),
        )
        blocks = card.body["blocks"]

        for _press in range(3):
            slack_chat.on_action(slack_tests.action("agent:ok:tok", blocks=blocks))
            blocks = slack_platform.made("chat.update")[-1].body["blocks"]

        assert len(blocks) == len(card.body["blocks"]) + 1


class TestStrangers:
    def test_their_words_start_no_work(
        self,
        slack_platform: Platform,
        discord_platform: Platform,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        taken: list[Any] = []
        monkeypatch.setattr(chat_bridge, "take", lambda *args: taken.append(args))

        slack_chat.on_event(slack_tests.dm("hello"), "UBOT", "Ev1")
        discord_chat.on_message(discord_tests.message("hello"), discord_tests.CONFIG)
        discord_chat.on_message(
            discord_tests.message("hello", channel=discord_tests.PICKED, guild=discord_tests.GUILD),
            discord_tests.CONFIG,
        )

        assert taken == []
        assert slack_platform.calls == [] and discord_platform.calls == []

    def test_a_slash_pair_in_a_server_channel_never_pairs(self, discord_platform: Platform) -> None:
        for channel in (discord_tests.PICKED, discord_tests.ELSEWHERE):
            code = channels.new_code(USER, "discord").text

            discord_chat.on_interaction(
                discord_tests.slash("pair", channel=channel, guild=discord_tests.GUILD, code=code),
                discord_tests.CONFIG,
            )

        assert agent_db.channels_of(USER) == []
        said = [answer.body["content"] for answer in discord_tests.answers(discord_platform)]
        assert said == [chat_app_commands.BURNED, chat_app_commands.PRIVATE_ONLY]


@pytest.mark.parametrize("method", ["put", "patch", "delete"])
def test_every_route_needs_the_sign_in(
    apps: types.SimpleNamespace, monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    reached: list[str] = []
    for name in ("connect", "pick_channel", "disconnect"):
        monkeypatch.setattr(chat_app_service, name, lambda *_args, name=name: reached.append(name))
    app = agent_app()
    app.register_blueprint(agent_chat_apps_bp)

    response = getattr(app.test_client(), method)(
        "/agent/api/chat-apps/discord",
        json={"tokens": route_tests.DISCORD_TOKENS, "channel_id": None},
    )

    assert response.status_code in (302, 401)
    assert reached == []


class TestPresses:
    def held(self, can_save: bool) -> str:
        waiting = channel_approvals.Waiting(
            USER, 7, "r", "ls", True, True, request_id="q", can_save=can_save
        )
        return channel_approvals.hold(waiting)

    def test_always_allow_on_a_call_that_cannot_be_saved_approves_nothing(
        self, slack_platform: Platform, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        slack_tests.pair()
        answered: list[Any] = []
        monkeypatch.setattr(
            chat_bridge.inbox, "answer_engine", lambda *args, **_kw: answered.append(args)
        )
        monkeypatch.setattr(
            chat_bridge.command_asking, "answer", lambda *args, **_kw: answered.append(args)
        )
        account = agent_db.ChannelAccount("slack", slack_tests.MEMBER, slack_tests.DM, "@t")

        said = chat_app_commands.press(
            account,
            f"{chat_app_commands.ALWAYS_PREFIX}{self.held(False)}",
            slack_chat.SlackMessenger(slack_tests.DM),
        )

        assert said.text == chat_bridge.ENDED
        assert answered == []

    def test_a_press_while_the_app_is_off_keeps_the_call_and_answers_nothing(
        self, slack_platform: Platform, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        slack_tests.pair()
        monkeypatch.setattr(channel_approvals, "answers", lambda _link: False)
        answered: list[Any] = []
        monkeypatch.setattr(
            chat_bridge.inbox, "answer_engine", lambda *args, **_kw: answered.append(args)
        )
        token = self.held(True)
        account = agent_db.ChannelAccount("slack", slack_tests.MEMBER, slack_tests.DM, "@t")

        said = chat_app_commands.press(
            account,
            f"{chat_app_commands.APPROVE_PREFIX}{token}",
            slack_chat.SlackMessenger(slack_tests.DM),
        )

        assert answered == [] and said.keep
        assert channel_approvals.is_held(token)

    @pytest.mark.parametrize(
        "interaction",
        [discord_tests.slash("help"), discord_tests.press("agent:ok:tok", user="1")],
    )
    def test_after_disconnect_an_interaction_gets_no_answer(
        self,
        discord_platform: Platform,
        monkeypatch: pytest.MonkeyPatch,
        interaction: dict[str, Any],
    ) -> None:
        monkeypatch.setattr(discord_chat, "_connection_active", lambda: False)

        discord_chat.on_interaction(interaction, discord_tests.CONFIG)

        assert discord_platform.calls == []

    def test_after_disconnect_slack_gets_no_private_answer(
        self, slack_platform: Platform, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(slack_chat, "_connection_active", lambda: False)

        assert not slack_chat._respond(slack_tests.HOOK, "hello")
        assert slack_platform.calls == []


class TestThePickedChannel:
    @pytest.mark.parametrize("now", ["", discord_tests.ELSEWHERE])
    def test_an_answer_ready_after_it_was_removed_goes_to_the_direct_message(
        self, discord_platform: Platform, now: str
    ) -> None:
        queued = {
            "kind": "discord",
            "external_id": discord_tests.TRADER,
            "chat_id": discord_tests.DM,
            "trading": False,
            "reply_to": discord_tests.PICKED,
        }
        messenger = chat_bridge.messenger_for(queued)
        assert messenger is not None
        assert chat_app_store.set_channel("discord", now) is not None

        messenger.say("P&L -42,000")

        assert discord_tests.contents(discord_platform, discord_tests.PICKED) == []
        assert discord_tests.contents(discord_platform, discord_tests.DM) == ["P&L -42,000"]


NEVER_SAVED = {
    "slack": "xapp-never-saved-not-a-real-token",
    "discord": "never-saved-not-a-real-id.fakefk.never-saved-not-a-real-token",
}


@pytest.mark.parametrize("token", NEVER_SAVED.values(), ids=list(NEVER_SAVED))
def test_a_token_not_saved_here_is_masked_in_outgoing_text(token: str) -> None:
    assert token not in outbound.redacted(f"refused {token}")


class TestTheConnection:
    def test_the_wait_grows_and_starts_over_after_a_steady_connection(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        waits: list[float] = []
        steady = {"on": False}

        async def waited(generation: Any, seconds: float) -> None:
            waits.append(seconds)
            steady["on"] = len(waits) == 9
            if len(waits) == 11:
                generation.stop.set()

        async def dropped(session: Any) -> None:
            if steady["on"]:
                session.up_since = -1e9
            raise ConnectionError

        monkeypatch.setattr(chat_app_socket, "_wait", waited)
        connection = SocketConnection("slack", dropped)
        connection.start({})

        assert wait_until(lambda: len(waits) == 11)
        assert connection.stop()
        assert waits == [2.0, 4.0, 8.0, 16.0, 32.0, 64.0, 120.0, 120.0, 120.0, 2.0, 4.0]

    def test_a_missed_heartbeat_connects_again(
        self,
        connections: list[SocketConnection],
        handed: list[Any],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(chat_app_socket, "FIRST_RETRY_S", 0.01)
        opener, api = socket_tests.Opener(), socket_tests.discord_api()
        gateway = socket_tests.connection(
            "discord", discord_gateway.serve, opener, api, handed, connections
        )

        gateway.start(socket_tests.DISCORD_CONFIG)
        first = opener.next()
        first.push({"op": 10, "d": {"heartbeat_interval": 20}})
        second = opener.next()

        assert first.closed.is_set() and not second.closed.is_set()
        assert [frame["op"] for frame in first.frames()].count(1) == 1


class TestTheReloader:
    @pytest.mark.parametrize(
        ("debug", "child", "script", "parent"),
        [
            ("True", None, True, True),
            ("True", "true", True, False),
            ("False", None, True, False),
            ("True", None, False, False),
        ],
    )
    def test_only_the_watching_process_opens_no_connection(
        self,
        monkeypatch: pytest.MonkeyPatch,
        debug: str,
        child: str | None,
        script: bool,
        parent: bool,
    ) -> None:
        from utils.reloader import is_reloader_parent

        monkeypatch.setenv("FLASK_DEBUG", debug)
        if child is None:
            monkeypatch.delenv("WERKZEUG_RUN_MAIN", raising=False)
        else:
            monkeypatch.setenv("WERKZEUG_RUN_MAIN", child)

        assert is_reloader_parent(script) is parent
