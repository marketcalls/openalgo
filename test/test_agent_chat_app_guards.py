"""What Slack and Discord must never do: act twice on one message, send a method a body it
cannot read, answer a stranger, skip the sign-in, or send where the trader no longer reads."""

from __future__ import annotations

import json
import types
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import test_agent_bots as bot_tests
import test_agent_chat_app_routes as route_tests
import test_agent_chat_app_socket as socket_tests
import test_agent_chat_apps as app_tests
import test_agent_discord_chat as discord_tests
import test_agent_slack_chat as slack_tests
from agent_engines_harness import agent_app
from chat_app_fakes import Platform
from sqlalchemy.exc import SQLAlchemyError
from test_agent_chat_app_socket import wait_until

from blueprints.agent_chat_apps import agent_chat_apps_bp
from database import agent_db, whatsapp_db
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
    inbox,
    media_store,
    outbound,
    report_delivery,
    slack_chat,
    slack_socket,
    whatsapp_chat,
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
        slack_tests.pair()
        slack_platform.calls.clear()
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


def _slack_asks() -> None:
    slack_chat.on_event(slack_tests.dm("How am I doing?"), "UBOT", "Ev-ask")


def _discord_asks() -> None:
    discord_chat.on_message(discord_tests.message("How am I doing?"), discord_tests.CONFIG)


def _discord_asks_in_the_picked_channel() -> None:
    discord_chat.on_message(
        discord_tests.message(
            "How am I doing?", channel=discord_tests.PICKED, guild=discord_tests.GUILD
        ),
        discord_tests.CONFIG,
    )


ASKS = {
    "slack": ("slack", _slack_asks),
    "discord": ("discord", _discord_asks),
    "discord-picked-channel": ("discord", _discord_asks_in_the_picked_channel),
}
THEIRS = {
    "slack": agent_db.ChannelAccount("slack", slack_tests.STRANGER, slack_tests.THEIR_DM, "@o"),
    "discord": agent_db.ChannelAccount(
        "discord", discord_tests.STRANGER, discord_tests.THEIR_DM, "@o"
    ),
}


class TestAfterThePairingEnds:
    """The connection stays up when the trader unpairs, so the pairing itself is checked."""

    @pytest.fixture
    def platforms(
        self, slack_platform: Platform, discord_platform: Platform
    ) -> dict[str, Platform]:
        slack_tests.pair()
        discord_tests.pair()
        slack_platform.calls.clear()
        discord_platform.calls.clear()
        return {"slack": slack_platform, "discord": discord_platform}

    def sent(self, platform: Platform) -> list[Any]:
        return [call.body for call in platform.calls if not call.path.endswith("/typing")]

    @pytest.mark.parametrize("ask", ASKS.values(), ids=list(ASKS))
    def test_a_turn_still_running_says_and_offers_nothing_more(
        self, platforms: dict[str, Platform], bridge: Any, ask: tuple[str, Callable[[], None]]
    ) -> None:
        kind, send = ask

        def turn() -> Iterator[str]:
            assert channels.unpair(USER, kind)
            yield slack_tests.data(slack_tests.ENGINE_ORDER)
            yield from (*slack_tests.TOKENS, slack_tests.DONE)

        bridge.chunks = turn()
        send()

        assert len(bridge.started) == 1 and bridge.frames.closed
        assert self.sent(platforms[kind]) == []

    @pytest.mark.parametrize("ask", ASKS.values(), ids=list(ASKS))
    def test_another_account_paired_meanwhile_gets_none_of_it(
        self, platforms: dict[str, Platform], bridge: Any, ask: tuple[str, Callable[[], None]]
    ) -> None:
        kind, send = ask

        def turn() -> Iterator[str]:
            assert channels.pair(THEIRS[kind], channels.new_code(USER, kind).text).user_id == USER
            yield from (*slack_tests.TOKENS, slack_tests.DONE)

        bridge.chunks = turn()
        send()

        assert self.sent(platforms[kind]) == []

    @pytest.mark.parametrize("ask", ASKS.values(), ids=list(ASKS))
    def test_a_pairing_that_cannot_be_read_sends_nothing(
        self,
        platforms: dict[str, Platform],
        bridge: Any,
        monkeypatch: pytest.MonkeyPatch,
        ask: tuple[str, Callable[[], None]],
    ) -> None:
        kind, send = ask

        def unreadable(*_args: Any) -> None:
            raise SQLAlchemyError("disk I/O error")

        def turn() -> Iterator[str]:
            monkeypatch.setattr(agent_db, "channel_link", unreadable)
            yield from (*slack_tests.TOKENS, slack_tests.DONE)

        bridge.chunks = turn()
        send()

        assert self.sent(platforms[kind]) == []

    @pytest.mark.parametrize("kind", ["slack", "discord"])
    def test_the_answer_to_a_message_that_waited_is_not_sent(
        self, platforms: dict[str, Platform], kind: str
    ) -> None:
        tests = {"slack": slack_tests, "discord": discord_tests}[kind]
        waited = {
            "kind": kind,
            "external_id": getattr(tests, "MEMBER", "") or getattr(tests, "TRADER", ""),
            "chat_id": tests.DM,
            "trading": False,
        }
        messenger = chat_bridge.messenger_for(waited)
        assert messenger is not None
        messenger.say("While paired")
        assert len(self.sent(platforms[kind])) == 1

        assert channels.unpair(USER, kind)
        messenger.say("P&L -42,000")

        assert len(self.sent(platforms[kind])) == 1

    def test_a_file_is_not_uploaded_once_the_pairing_ends_after_its_place_was_asked_for(
        self, platforms: dict[str, Platform], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        file = tmp_path / "positions.png"
        file.write_bytes(b"P&L -42,000")
        real = slack_chat.SlackApi.call

        def then_unpaired(self: slack_chat.SlackApi, method: str, payload: Any) -> Any:
            answer = real(self, method, payload)
            if method == "files.getUploadURLExternal":
                assert channels.unpair(USER, "slack")
            return answer

        monkeypatch.setattr(slack_chat.SlackApi, "call", then_unpaired)
        account = agent_db.ChannelAccount("slack", slack_tests.MEMBER, slack_tests.DM, "@t")

        shown = slack_chat.SlackMessenger(slack_tests.DM, account=account).show(
            media_store.Stored(file, "image/png", "image", "Positions")
        )

        assert not shown
        assert [call.path.rsplit("/", 1)[-1] for call in platforms["slack"].calls] == [
            "files.getUploadURLExternal"
        ]

    def test_a_send_waiting_out_a_rate_limit_is_not_sent_again(
        self, platforms: dict[str, Platform], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            discord_chat.time, "sleep", lambda _seconds: channels.unpair(USER, "discord")
        )
        platforms["discord"].rate_limited = 1
        account = agent_db.ChannelAccount("discord", discord_tests.TRADER, discord_tests.DM, "@t")

        assert not discord_chat.messenger_of(account).post("P&L -42,000")

        assert len(self.sent(platforms["discord"])) == 1

    @pytest.mark.parametrize("kind", ["slack", "discord"])
    def test_a_run_resumed_by_a_press_says_nothing_more(
        self,
        platforms: dict[str, Platform],
        bridge: Any,
        monkeypatch: pytest.MonkeyPatch,
        kind: str,
    ) -> None:
        monkeypatch.setattr(chat_bridge, "run_in_app", lambda work, _name: work())
        chat = bot_tests.conversation()
        token = channel_approvals.hold(
            channel_approvals.Waiting(USER, chat, "run-1", "Save it", True, True)
        )

        def turn() -> Iterator[str]:
            assert channels.unpair(USER, kind)
            yield from (*slack_tests.TOKENS, slack_tests.DONE)

        bridge.chunks = turn()
        press = f"{chat_app_commands.APPROVE_PREFIX}{token}"
        if kind == "slack":
            slack_chat.on_action(slack_tests.action(press))
        else:
            discord_chat.on_interaction(discord_tests.press(press), discord_tests.CONFIG)

        assert len(bridge.resumed) == 1 and bridge.frames.closed
        assert "NIFTY is up." not in json.dumps(self.sent(platforms[kind]))


class TestAnAnswerThatWaitedInTheQueue:
    """A message that waited while its chat was busy is answered only where it was written, and
    only while that account is the trader's."""

    @pytest.fixture
    def followed(
        self, monkeypatch: pytest.MonkeyPatch, store: None, bridge: Any
    ) -> list[tuple[Any, ...]]:
        found: list[tuple[Any, ...]] = []
        monkeypatch.setattr(chat_bridge, "run_in_app", lambda work, _name: work())
        monkeypatch.setattr(chat_bridge, "follow", lambda *args: found.append(args))
        monkeypatch.setattr(
            chat_bridge, "messenger_for", lambda _channel: types.SimpleNamespace(say=print)
        )
        return found

    @pytest.mark.parametrize("kind", ["telegram", "whatsapp", "slack", "discord"])
    @pytest.mark.parametrize("then", ["paired", "unpaired", "another account", "switched off"])
    def test_it_is_followed_only_while_its_account_still_answers(
        self, followed: list[tuple[Any, ...]], kind: str, then: str
    ) -> None:
        wrote = agent_db.ChannelAccount(kind, "111", "222", "@t")
        assert agent_db.pair_channel(USER, wrote)
        waited = chat_bridge.channel_of(wrote, False)
        if then == "unpaired":
            assert channels.unpair(USER, kind)
        elif then == "another account":
            assert agent_db.pair_channel(USER, agent_db.ChannelAccount(kind, "333", "444", "@o"))
        elif then == "switched off":
            assert channels.set_enabled(USER, kind, False)

        turn: Any = types.SimpleNamespace(frames=iter(()), start=None)
        delivered = chat_bridge.deliver(waited, USER, bot_tests.conversation(), turn)

        assert delivered is (then == "paired")
        assert len(followed) == (1 if then == "paired" else 0)


def _trader_writes(kind: str, words: str) -> None:
    if kind == "slack":
        slack_chat.on_event(slack_tests.dm(words), "UBOT", f"Ev {words}")
    else:
        discord_chat.on_message(discord_tests.message(words), discord_tests.CONFIG)


def _other_writes(kind: str, words: str) -> None:
    who = {"user": THEIRS[kind].external_id, "channel": THEIRS[kind].chat_id}
    if kind == "slack":
        slack_chat.on_event(slack_tests.dm(words, **who), "UBOT", f"Ev {words}")
    else:
        discord_chat.on_message(discord_tests.message(words, **who), discord_tests.CONFIG)


@pytest.mark.parametrize("kind", ["slack", "discord"])
class TestAQuestionIsForTheAccountItWasSentTo:
    @pytest.fixture
    def asked(
        self,
        slack_platform: Platform,
        discord_platform: Platform,
        bridge: Any,
        monkeypatch: pytest.MonkeyPatch,
        kind: str,
    ) -> tuple[int, int]:
        """A report's question sent to the paired account: the chat it is in and its item."""
        {"slack": slack_tests, "discord": discord_tests}[kind].pair()
        main = agent_db.special_chat(USER, None, "main", "Main")
        assert main is not None
        run = {
            "id": 7,
            "user_id": USER,
            "routine": {"name": "Desk", "options": {"send_to": [kind]}},
            "report_text": "P&L -42,000.\n\nQuestion: Close it?",
        }
        item_id = inbox.report_question(main, run, "Close it?")
        assert item_id is not None
        monkeypatch.setattr(report_delivery, "send_one", lambda *_args: report_delivery.DELIVERED)
        monkeypatch.setattr(agent_db, "record_sent", lambda *_args, **_kw: None)
        report_delivery._queue(
            kind,
            report_delivery.Outgoing(
                7, 1, USER, "Desk", "Close it?", "Close it?", places={kind: "direct"}
            ),
        )
        assert report_delivery.drain(10)
        return main, item_id

    def end(self, kind: str, how: str) -> None:
        if how == "unpaired in OpenAlgo":
            assert channels.unpair(USER, kind)
        elif how == "unpaired in the app":
            _trader_writes(kind, "unpair")
            assert agent_db.account_of_trader(USER, kind) is None

    def test_its_next_message_answers_it(
        self, asked: tuple[int, int], bridge: Any, kind: str
    ) -> None:
        main, item_id = asked

        _trader_writes(kind, "Yes, close it")

        ((_user, chat, words, _trading),) = bridge.started
        assert (chat, words) == (main, "Yes, close it")
        settled = agent_db.get_inbox_item(USER, item_id)
        assert settled is not None and settled["state"] != agent_db.INBOX_OPEN

    @pytest.mark.parametrize("how", ["unpaired in OpenAlgo", "unpaired in the app", "replaced"])
    def test_another_account_s_first_words_never_answer_it(
        self, asked: tuple[int, int], bridge: Any, kind: str, how: str
    ) -> None:
        main, item_id = asked
        self.end(kind, how)
        assert channels.pair(THEIRS[kind], channels.new_code(USER, kind).text).user_id == USER

        _other_writes(kind, "yes hello")

        ((_user, chat, words, _trading),) = bridge.started
        assert words == "yes hello" and chat != main
        still = agent_db.get_inbox_item(USER, item_id)
        assert still is not None and still["state"] == agent_db.INBOX_OPEN

    @pytest.mark.parametrize("how", ["unpaired in OpenAlgo", "unpaired in the app"])
    def test_unpairing_forgets_it_for_the_same_account_too(
        self, asked: tuple[int, int], bridge: Any, kind: str, how: str
    ) -> None:
        main, _item_id = asked
        before = agent_db.account_of_trader(USER, kind)
        assert before is not None
        self.end(kind, how)
        assert channels.pair(before, channels.new_code(USER, kind).text).user_id == USER

        _trader_writes(kind, "hello again")

        ((_user, chat, _words, _trading),) = bridge.started
        assert chat != main

    def test_one_written_somewhere_else_is_ordinary_and_the_question_waits(
        self,
        asked: tuple[int, int],
        slack_platform: Platform,
        discord_platform: Platform,
        bridge: Any,
        kind: str,
    ) -> None:
        main, item_id = asked
        if kind == "slack":
            elsewhere = slack_tests.dm(
                "What is NIFTY at?", channel="C0TEAM", channel_type="channel"
            )
            slack_chat.on_event(elsewhere, "UBOT", "EvElsewhere")
            assert bridge.started == []
        else:
            discord_chat.on_message(
                discord_tests.message(
                    "What is NIFTY at?", channel=discord_tests.PICKED, guild=discord_tests.GUILD
                ),
                discord_tests.CONFIG,
            )
            ((_user, chat, words, _trading),) = bridge.started
            assert words == "What is NIFTY at?" and chat != main
        still = agent_db.get_inbox_item(USER, item_id)
        assert still is not None and still["state"] == agent_db.INBOX_OPEN

        _trader_writes(kind, "Yes, close it")

        assert bridge.started[-1][1:3] == (main, "Yes, close it")


APPS = ["telegram", "whatsapp", "slack", "discord"]


def _account(kind: str, who: str = "111") -> agent_db.ChannelAccount:
    return agent_db.ChannelAccount(kind, who, f"{who}-chat", "@t")


@pytest.mark.parametrize("kind", APPS)
class TestACardIsForTheAccountItWasSentTo:
    @pytest.fixture
    def answered(self, store: None, bridge: Any, monkeypatch: pytest.MonkeyPatch) -> list[Any]:
        found: list[Any] = []
        monkeypatch.setattr(
            chat_bridge.inbox,
            "answer_engine",
            lambda *args, allow, **_kw: found.append((*args, allow)),
        )
        channel_approvals._reset_for_tests()
        return found

    def card(self, account: agent_db.ChannelAccount) -> str:
        turn = chat_bridge.Turn(USER, 7, True, channel_approvals.account_key(account))
        chat_bridge.offer(app_tests.ENGINE_ORDER, turn, app_tests.Messages())
        (token,) = channel_approvals._held
        return token

    def press(self, account: agent_db.ChannelAccount, token: str) -> str:
        link = agent_db.channel_link(account.kind, account.external_id, account.chat_id)
        assert link is not None
        return chat_bridge.decide(link, token, True, app_tests.Messages())

    @pytest.mark.parametrize("paired_again", [False, True])
    def test_its_own_account_approves_it_also_once_paired_again(
        self, answered: list[Any], kind: str, paired_again: bool
    ) -> None:
        assert agent_db.pair_channel(USER, _account(kind))
        token = self.card(_account(kind))
        if paired_again:
            assert channels.unpair(USER, kind) and agent_db.pair_channel(USER, _account(kind))

        assert self.press(_account(kind), token) == chat_bridge.APPROVED
        assert answered == [(USER, "engine-run", "req-1", True)]

    @pytest.mark.parametrize("unpaired_first", [False, True])
    def test_an_account_paired_in_its_place_approves_nothing_and_is_sent_to_the_inbox(
        self, answered: list[Any], kind: str, unpaired_first: bool
    ) -> None:
        assert agent_db.pair_channel(USER, _account(kind))
        token = self.card(_account(kind))
        if unpaired_first:
            assert channels.unpair(USER, kind)
        assert agent_db.pair_channel(USER, _account(kind, "999"))

        said = self.press(_account(kind, "999"), token)

        assert answered == [] and channel_approvals.is_held(token)
        assert ("linked again" if kind == "whatsapp" else "another account") in said
        assert "/agent/inbox" in said

    @pytest.mark.parametrize("how", ["message", "queued", "question", "resumed"])
    def test_every_turn_keeps_the_account_its_cards_go_to(
        self, answered: list[Any], bridge: Any, monkeypatch: pytest.MonkeyPatch, kind: str, how: str
    ) -> None:
        account = _account(kind)
        assert agent_db.pair_channel(USER, account)
        turns: list[chat_bridge.Turn] = []
        monkeypatch.setattr(chat_bridge, "run_in_app", lambda work, _name: work())
        monkeypatch.setattr(chat_bridge, "follow", lambda _frames, _app, turn: turns.append(turn))
        monkeypatch.setattr(
            chat_bridge, "messenger_for", lambda _channel: types.SimpleNamespace(say=print)
        )
        followed: Any = types.SimpleNamespace(frames=iter(()), start=None)
        if how == "queued":
            waited = chat_bridge.channel_of(account, False)
            assert chat_bridge.deliver(waited, USER, bot_tests.conversation(), followed)
        elif how == "resumed":
            chat = bot_tests.conversation()
            mine = channel_approvals.account_key(account)
            waiting = channel_approvals.Waiting(USER, chat, "r", "x", True, True, asked=mine)
            assert self.press(account, channel_approvals.hold(waiting)) == chat_bridge.APPROVED
        else:
            if how == "question":
                main = agent_db.special_chat(USER, None, "main", "Main")
                assert main is not None
                run = {"id": 7, "user_id": USER, "routine": {"name": "Desk", "options": {}}}
                assert inbox.report_question(main, {**run, "report_text": "Close it?"}, "Close it?")
                channel_approvals.hold_question(kind, USER, f"{inbox.REPORT_REQUEST}7")
            chat_bridge.answer(account, "Yes", app_tests.Messages())

        (turn,) = turns
        assert turn.account == channel_approvals.account_key(account)


class TestAPhoneLinkedAgain:
    """A WhatsApp pairing is the OpenAlgo user's, so what was sent to one phone must not be
    answered from another they link later."""

    @pytest.fixture
    def linked(self, store: None, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
        config = {"owner_username": USER, "paired_at": "09:00"}
        monkeypatch.setattr(whatsapp_db, "get_bot_config", lambda: dict(config))
        monkeypatch.setattr(chat_bridge, "run_in_app", lambda work, _name: work())
        channel_approvals._reset_for_tests()
        whatsapp_chat._reset_for_tests()
        assert channels.turn_on(USER, whatsapp_chat.account_of(USER))
        return config

    def phone(self, said: list[str]) -> whatsapp_chat.WhatsAppMessenger:
        return whatsapp_chat.WhatsAppMessenger(USER, send=lambda text: not said.append(text))

    @pytest.mark.parametrize("word", ["approve", "deny"])
    @pytest.mark.parametrize("again", [False, True])
    def test_a_card_is_answered_only_from_the_phone_it_went_to(
        self,
        linked: dict[str, Any],
        bridge: Any,
        monkeypatch: pytest.MonkeyPatch,
        again: bool,
        word: str,
    ) -> None:
        answered: list[bool] = []
        monkeypatch.setattr(
            chat_bridge.inbox, "answer_engine", lambda *_args, allow: answered.append(allow)
        )
        mine = channel_approvals.account_key(whatsapp_chat.account_of(USER))
        chat_bridge.offer(
            app_tests.ENGINE_ORDER, chat_bridge.Turn(USER, 7, True, mine), self.phone([])
        )
        (token,) = channel_approvals._held
        if again:
            linked["paired_at"] = "10:00"
            assert channels.turn_on(USER, whatsapp_chat.account_of(USER))
        said: list[str] = []

        whatsapp_chat.on_self_chat(USER, word, self.phone(said))

        assert answered == ([] if again else [word == "approve"])
        assert channel_approvals.is_held(token) is again
        assert ("linked again" in said[0] and "/agent/inbox" in said[0]) is again

    @pytest.mark.parametrize("frame", [app_tests.ENGINE_ORDER, app_tests.PAUSED_ORDER])
    def test_a_card_answered_in_the_inbox_meanwhile_is_dropped(
        self, linked: dict[str, Any], bridge: Any, frame: dict[str, Any]
    ) -> None:
        item = agent_db.open_inbox_item(
            USER,
            None,
            None,
            agent_db.NewInboxItem(
                kind="approval",
                origin="chat",
                subject="Asked",
                text="Buy",
                run_id=frame["run_id"],
                request_id=frame.get("request_id"),
            ),
        )
        assert item is not None
        mine = channel_approvals.account_key(whatsapp_chat.account_of(USER))
        chat_bridge.offer(frame, chat_bridge.Turn(USER, 7, True, mine), self.phone([]))
        (token,) = channel_approvals._held
        linked["paired_at"] = "10:00"
        assert channels.turn_on(USER, whatsapp_chat.account_of(USER))
        said: list[str] = []

        whatsapp_chat.on_self_chat(USER, "approve", self.phone(said))
        assert "/agent/inbox" in said[0] and channel_approvals.is_held(token)
        assert agent_db.settle_inbox_item(item, "trader", "Approved.")
        whatsapp_chat.on_self_chat(USER, "approve", self.phone(said))

        assert said[1:] == [chat_bridge.ENDED]
        assert not channel_approvals.is_held(token)
        assert whatsapp_chat._take_offer(USER) is None

    @pytest.mark.parametrize("again", [False, True])
    def test_a_question_is_answered_only_from_the_phone_it_went_to(
        self, linked: dict[str, Any], again: bool
    ) -> None:
        asked = channel_approvals.written_in(whatsapp_chat.account_of(USER))
        channel_approvals.hold_question("whatsapp", USER, "run-7", asked=asked)
        if again:
            linked["paired_at"] = "10:00"

        sender = channel_approvals.written_in(whatsapp_chat.account_of(USER))
        taken = channel_approvals.take_question("whatsapp", USER, sender=sender)

        assert (taken is None) is again


@pytest.mark.parametrize("where", [discord_tests.DM, discord_tests.PICKED])
def test_a_press_in_discord_by_an_account_paired_since_keeps_the_buttons(
    discord_platform: Platform, bridge: Any, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    discord_tests.pair()
    channel_approvals._reset_for_tests()
    monkeypatch.setattr(chat_bridge.inbox, "answer_engine", lambda *_a, **_k: pytest.fail("taken"))
    mine = agent_db.ChannelAccount("discord", discord_tests.TRADER, discord_tests.DM, "@t")
    turn = chat_bridge.Turn(USER, 7, True, channel_approvals.account_key(mine))
    chat_bridge.offer(app_tests.ENGINE_ORDER, turn, discord_chat.messenger_of(mine))
    (token,) = channel_approvals._held
    assert channels.pair(THEIRS["discord"], channels.new_code(USER, "discord").text)
    theirs = where if where == discord_tests.PICKED else discord_tests.THEIR_DM

    discord_chat.on_interaction(
        discord_tests.press(
            f"{chat_app_commands.APPROVE_PREFIX}{token}",
            user=discord_tests.STRANGER,
            channel=theirs,
            guild=discord_tests.GUILD if where == discord_tests.PICKED else "",
        ),
        discord_tests.CONFIG,
    )

    assert channel_approvals.is_held(token)
    assert "another account" in json.dumps([call.body for call in discord_platform.calls])


class TestThePickedChannel:
    @pytest.mark.parametrize("now", ["", discord_tests.ELSEWHERE])
    def test_an_answer_ready_after_it_was_removed_goes_to_the_direct_message(
        self, discord_platform: Platform, now: str
    ) -> None:
        discord_tests.pair()
        discord_platform.calls.clear()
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
