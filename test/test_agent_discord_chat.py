"""Discord as a chat app: pairing in a direct message, the one picked channel, the commands,
approval buttons, Stop, queued messages and the 2,000 character limit, against a fake
Discord API."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
import test_agent_bots as bot_tests
import test_agent_chat_apps as chat_app_tests
from chat_app_fakes import DISCORD_TOKEN, Call, Platform, discord, kept_in, own_vault

from database import agent_db
from services.agent import (
    bots,
    channel_approvals,
    channels,
    chat_app_commands,
    chat_app_store,
    chat_bridge,
    discord_chat,
    live_turns,
)

DONE = chat_app_tests.DONE
ENGINE_CODE = chat_app_tests.ENGINE_CODE
ENGINE_ORDER = chat_app_tests.ENGINE_ORDER
TOKENS = chat_app_tests.TOKENS
data = chat_app_tests.data
kept = chat_app_tests.kept
store = chat_app_tests.store
published = chat_app_tests.published
bridge = chat_app_tests.bridge

USER = "bots-tests"
TRADER, DM = "111111111111111111", "222222222222222222"
STRANGER, THEIR_DM = "333333333333333333", "444444444444444444"
GUILD, PICKED, ELSEWHERE = "555555555555555555", "666666666666666666", "777777777777777777"
BOT = "900"
CONFIG = {"bot_user_id": BOT, "application_id": "800", "channel_id": PICKED}


@pytest.fixture
def platform(
    monkeypatch: pytest.MonkeyPatch, published: list[str], tmp_path: Any
) -> Iterator[Platform]:
    own_vault(monkeypatch, tmp_path / "vault")
    fake = Platform()
    client = discord(fake)
    monkeypatch.setattr(discord_chat, "_shared_client", lambda: client)
    monkeypatch.setattr(discord_chat, "_connection_active", lambda: True)
    monkeypatch.setattr(
        chat_bridge, "take", lambda found, words, sender: chat_bridge.answer(found, words, sender)
    )
    saved = chat_app_store.save(
        "discord",
        {"bot_token": DISCORD_TOKEN},
        chat_app_store.Identity(BOT, "openalgo", application_id="800", channel_id=PICKED),
    )
    assert saved is None
    yield fake
    client.close()


def message(
    content: str, user: str = TRADER, channel: str = DM, guild: str = "", **extra: Any
) -> dict[str, Any]:
    sent: dict[str, Any] = {
        "type": 0,
        "content": content,
        "channel_id": channel,
        "author": {"id": user, "username": "trader" if user == TRADER else "other"},
        **extra,
    }
    if guild:
        sent["guild_id"] = guild
    return sent


def pair() -> None:
    discord_chat.on_message(message(f"pair {channels.new_code(USER, 'discord').text}"), CONFIG)
    assert agent_db.channel_link("discord", TRADER, DM) is not None


def contents(platform: Platform, channel: str = "") -> list[str]:
    return [
        str(call.body["content"])
        for call in platform.made("/messages")
        if call.method == "POST"
        and "/channels/" in call.path
        and (not channel or f"/{channel}/" in call.path)
    ]


def custom_ids(body: dict[str, Any]) -> list[str]:
    return [
        button["custom_id"] for row in body.get("components") or [] for button in row["components"]
    ]


def press(
    custom_id: str, user: str = TRADER, channel: str = DM, guild: str = "", shown: Any = None
) -> dict[str, Any]:
    pressed: dict[str, Any] = {
        "type": 3,
        "id": "1",
        "application_id": "800",
        "token": "interaction-token",
        "channel_id": channel,
        "data": {"custom_id": custom_id, "component_type": 2},
        "message": shown or {"content": "", "components": []},
    }
    who = {"id": user, "username": "trader"}
    if guild:
        pressed["guild_id"] = guild
        pressed["member"] = {"user": who}
    else:
        pressed["user"] = who
    return pressed


def slash(
    name: str, user: str = TRADER, channel: str = DM, guild: str = "", **options: Any
) -> dict[str, Any]:
    command: dict[str, Any] = {
        "type": 2,
        "id": "1",
        "application_id": "800",
        "token": "interaction-token",
        "channel_id": channel,
        "data": {"name": name, "options": [{"name": k, "value": v} for k, v in options.items()]},
    }
    who = {"id": user, "username": "trader"}
    if guild:
        command["guild_id"] = guild
        command["member"] = {"user": who}
    else:
        command["user"] = who
    return command


def answers(platform: Platform) -> list[Call]:
    return [call for call in platform.calls if "/webhooks/" in call.path]


class TestPairing:
    def test_a_code_sent_in_a_direct_message_pairs_the_user(self, platform: Platform) -> None:
        code = channels.new_code(USER, "discord")

        discord_chat.on_message(message(f"pair {code.text}"), CONFIG)

        link = agent_db.channel_link("discord", TRADER, DM)
        assert link is not None and link["user_id"] == USER and link["label"] == "@trader"
        assert contents(platform) == [chat_app_commands.PAIRED.format(user=USER)]

    def test_a_code_sent_in_a_server_channel_never_pairs_and_stops_working(
        self, platform: Platform
    ) -> None:
        code = channels.new_code(USER, "discord")

        discord_chat.on_message(message(f"pair {code.text}", channel=PICKED, guild=GUILD), CONFIG)

        assert agent_db.channels_of(USER) == []
        assert contents(platform) == [chat_app_commands.BURNED]
        discord_chat.on_message(message(f"pair {code.text}"), CONFIG)
        assert agent_db.channels_of(USER) == []
        assert contents(platform)[-1] == channels.WRONG

    def test_pair_without_a_code_in_a_server_channel_says_where_to_pair(
        self, platform: Platform
    ) -> None:
        discord_chat.on_message(message("pair", channel=PICKED, guild=GUILD), CONFIG)

        assert contents(platform) == [chat_app_commands.PRIVATE_ONLY]

    def test_slash_pair_in_a_direct_message_pairs(self, platform: Platform) -> None:
        code = channels.new_code(USER, "discord")

        discord_chat.on_interaction(slash("pair", code=code.text), CONFIG)

        (answer,) = answers(platform)
        assert (answer.method, answer.path) == (
            "PATCH",
            "/api/v10/webhooks/800/interaction-token/messages/@original",
        )
        assert answer.body["content"] == chat_app_commands.PAIRED.format(user=USER)
        assert answer.body["allowed_mentions"] == {"parse": []}
        assert DISCORD_TOKEN not in str(answer.headers)

    @pytest.mark.parametrize(
        "extra",
        [
            {"author": {"id": TRADER, "bot": True}},
            {"webhook_id": "1"},
            {"type": 7},
            {"author": {"id": BOT}},
        ],
    )
    def test_a_bot_a_webhook_or_a_system_message_is_ignored(
        self, platform: Platform, extra: dict[str, Any]
    ) -> None:
        code = channels.new_code(USER, "discord")

        discord_chat.on_message({**message(f"pair {code.text}"), **extra}, CONFIG)

        assert agent_db.channels_of(USER) == []
        assert platform.calls == []

    def test_a_channel_not_picked_is_ignored(self, platform: Platform, bridge: Any) -> None:
        pair()
        platform.calls.clear()

        discord_chat.on_message(message("How is NIFTY?", channel=ELSEWHERE, guild=GUILD), CONFIG)
        discord_chat.on_message(message("help", channel=ELSEWHERE, guild=GUILD), CONFIG)

        assert bridge.started == []
        assert platform.calls == []

    def test_anyone_else_in_the_picked_channel_gets_silence(
        self, platform: Platform, bridge: Any
    ) -> None:
        pair()
        platform.calls.clear()

        discord_chat.on_message(
            message("How is NIFTY?", user=STRANGER, channel=PICKED, guild=GUILD), CONFIG
        )
        discord_chat.on_message(message("new", user=STRANGER, channel=PICKED, guild=GUILD), CONFIG)

        assert bridge.started == []
        assert platform.calls == []

    def test_a_slash_command_from_someone_not_paired_says_so(self, platform: Platform) -> None:
        discord_chat.on_interaction(slash("new", user=STRANGER, channel=THEIR_DM), CONFIG)
        discord_chat.on_interaction(
            slash("new", user=STRANGER, channel=ELSEWHERE, guild=GUILD), CONFIG
        )

        assert [call.body["content"] for call in answers(platform)] == [
            chat_app_commands.NOT_PAIRED,
            chat_app_commands.NOT_PAIRED,
        ]


class TestCommands:
    def test_each_command_answers_the_paired_user(
        self, platform: Platform, bridge: Any, monkeypatch: Any
    ) -> None:
        from services.agent import usage_report

        pair()
        monkeypatch.setattr(usage_report, "report_for", lambda user: f"Usage of {user}")
        platform.calls.clear()

        for typed in ("new", "/stop", "usage", "help"):
            discord_chat.on_message(message(typed), CONFIG)

        assert contents(platform) == [
            chat_app_commands.NEW_CHAT.format(bot=bots.builtin_name()),
            chat_app_commands.NOTHING_RUNS,
            f"Usage of {USER}",
            chat_app_commands.HELP,
        ]
        assert bridge.started == []

    def test_slash_commands_answer_privately_in_place(
        self, platform: Platform, bridge: Any
    ) -> None:
        pair()
        platform.calls.clear()

        discord_chat.on_interaction(slash("bot", number=1), CONFIG)
        discord_chat.on_interaction(slash("help"), CONFIG)

        assert [call.body["content"] for call in answers(platform)] == [
            chat_app_commands.SWITCHED.format(bot=bots.builtin_name()),
            chat_app_commands.HELP,
        ]

    def test_stop_stops_the_turn_running_in_the_pairings_chat(
        self, platform: Platform, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pair()
        running = bot_tests.conversation()
        agent_db.point_channel(USER, "discord", None, running)
        stopped: list[int] = []
        monkeypatch.setattr(live_turns, "busy", lambda chat, _user: chat == running)
        monkeypatch.setattr(live_turns, "stop", lambda chat, _user: stopped.append(chat))
        platform.calls.clear()

        discord_chat.on_interaction(slash("stop"), CONFIG)

        assert [call.body["content"] for call in answers(platform)] == [chat_app_commands.STOPPED]
        assert stopped == [running]

    def test_bots_offers_buttons_and_a_press_switches(
        self, platform: Platform, bridge: Any
    ) -> None:
        desk = bot_tests.new_bot(name="Options desk")
        pair()
        platform.calls.clear()

        discord_chat.on_message(message("bots"), CONFIG)

        (offer,) = [call.body for call in platform.made("/messages")]
        assert custom_ids(offer) == ["agent:bot:builtin", f"agent:bot:{desk['id']}"]
        discord_chat.on_interaction(press(f"agent:bot:{desk['id']}", shown=offer), CONFIG)
        (edited,) = answers(platform)
        assert edited.body == {
            "content": chat_app_commands.SWITCHED.format(bot="Options desk"),
            "components": [],
            "allowed_mentions": {"parse": []},
            "flags": discord_chat.SUPPRESS_EMBEDS,
        }
        link = agent_db.channel_link("discord", TRADER, DM)
        assert link is not None and link["bot_id"] == desk["id"]


class TestThePickedChannel:
    def test_words_there_go_to_the_direct_messages_pairing_and_are_answered_there(
        self, platform: Platform, bridge: Any
    ) -> None:
        pair()
        platform.calls.clear()

        discord_chat.on_message(
            message(f"<@{BOT}> How is NIFTY?", channel=PICKED, guild=GUILD), CONFIG
        )

        ((user, _chat, words, _trading),) = bridge.started
        assert (user, words) == (USER, "How is NIFTY?")
        assert contents(platform, PICKED) == ["NIFTY is up."]
        assert contents(platform, DM) == []

    def test_a_message_queued_there_is_answered_there(
        self, platform: Platform, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pair()
        monkeypatch.setattr(live_turns, "busy", lambda *_args: True)
        queued: list[dict[str, Any]] = []
        monkeypatch.setattr(
            chat_bridge._connection,
            "queue",
            kept_in(queued),
        )
        platform.calls.clear()

        discord_chat.on_message(message("And my positions?", channel=PICKED, guild=GUILD), CONFIG)

        assert contents(platform, PICKED) == [chat_bridge.QUEUED]
        assert queued == [
            {
                "kind": "discord",
                "external_id": TRADER,
                "chat_id": DM,
                "trading": False,
                "reply_to": PICKED,
            }
        ]
        found = chat_bridge.messenger_for(queued[0])
        assert isinstance(found, discord_chat.DiscordMessenger) and found.channel == PICKED

    def test_a_message_queued_in_the_direct_message_is_answered_there(
        self, platform: Platform, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pair()
        monkeypatch.setattr(live_turns, "busy", lambda *_args: True)
        queued: list[dict[str, Any]] = []
        monkeypatch.setattr(
            chat_bridge._connection,
            "queue",
            kept_in(queued),
        )

        discord_chat.on_message(message("And my positions?"), CONFIG)

        assert queued == [
            {"kind": "discord", "external_id": TRADER, "chat_id": DM, "trading": False}
        ]
        found = chat_bridge.messenger_for(queued[0])
        assert isinstance(found, discord_chat.DiscordMessenger) and found.channel == DM

    def test_with_no_channel_picked_a_server_channel_is_ignored(
        self, platform: Platform, bridge: Any
    ) -> None:
        pair()
        platform.calls.clear()

        discord_chat.on_message(
            message("How is NIFTY?", channel=PICKED, guild=GUILD), {**CONFIG, "channel_id": ""}
        )

        assert bridge.started == []
        assert platform.calls == []


class TestApprovals:
    def offer(
        self, platform: Platform, bridge: Any, frame: dict[str, Any], **where: Any
    ) -> dict[str, Any]:
        pair()
        kept(frame)
        bridge.chunks = [data(frame), *TOKENS, DONE]
        platform.calls.clear()
        discord_chat.on_message(message("Buy the dip", **where), CONFIG)
        (card,) = [call.body for call in platform.made("/messages") if call.body.get("components")]
        return card

    def test_an_order_is_offered_with_approve_and_deny(
        self, platform: Platform, bridge: Any
    ) -> None:
        card = self.offer(platform, bridge, ENGINE_ORDER)

        assert [custom_id.rsplit(":", 1)[0] for custom_id in custom_ids(card)] == [
            "agent:ok",
            "agent:no",
        ]
        assert "Buy 10 SBIN on NSE at market (MIS)." in card["content"]
        assert card["allowed_mentions"] == {"parse": []}

    def test_a_call_approved_in_openalgo_only_offers_deny_alone(
        self, platform: Platform, bridge: Any
    ) -> None:
        card = self.offer(platform, bridge, ENGINE_CODE)

        assert [custom_id.rsplit(":", 1)[0] for custom_id in custom_ids(card)] == ["agent:no"]

    def test_the_paired_user_approves_once(
        self, platform: Platform, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        answered: list[bool] = []
        monkeypatch.setattr(
            chat_bridge.inbox, "answer_engine", lambda *_a, allow, **_k: answered.append(allow)
        )
        card = self.offer(platform, bridge, ENGINE_ORDER)
        approve = custom_ids(card)[0]

        discord_chat.on_interaction(press(approve, shown=card), CONFIG)
        discord_chat.on_interaction(press(approve, shown=card), CONFIG)

        first, second = answers(platform)
        assert first.body["content"].endswith(chat_bridge.APPROVED)
        assert first.body["components"] == []
        assert second.body["content"].endswith(chat_bridge.ENDED)
        assert answered == [True]

    def test_a_press_in_the_picked_channel_counts_for_the_paired_user(
        self, platform: Platform, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        answered: list[bool] = []
        monkeypatch.setattr(
            chat_bridge.inbox, "answer_engine", lambda *_a, allow, **_k: answered.append(allow)
        )
        card = self.offer(platform, bridge, ENGINE_ORDER, channel=PICKED, guild=GUILD)

        discord_chat.on_interaction(
            press(custom_ids(card)[0], channel=PICKED, guild=GUILD, shown=card), CONFIG
        )

        assert answered == [True]

    @pytest.mark.parametrize(
        ("user", "channel", "guild"),
        [(STRANGER, PICKED, GUILD), (STRANGER, THEIR_DM, ""), (TRADER, ELSEWHERE, GUILD)],
    )
    def test_a_press_from_anyone_else_or_elsewhere_changes_nothing(
        self,
        platform: Platform,
        bridge: Any,
        monkeypatch: pytest.MonkeyPatch,
        user: str,
        channel: str,
        guild: str,
    ) -> None:
        answered: list[bool] = []
        monkeypatch.setattr(
            chat_bridge.inbox, "answer_engine", lambda *_a, allow, **_k: answered.append(allow)
        )
        card = self.offer(platform, bridge, ENGINE_ORDER, channel=PICKED, guild=GUILD)
        approve = custom_ids(card)[0]

        discord_chat.on_interaction(
            press(approve, user=user, channel=channel, guild=guild, shown=card), CONFIG
        )

        (told,) = answers(platform)
        assert (told.method, told.body["content"], told.body["flags"]) == (
            "POST",
            chat_app_commands.NOT_YOURS,
            discord_chat.EPHEMERAL | discord_chat.SUPPRESS_EMBEDS,
        )
        assert answered == []
        assert channel_approvals.is_held(approve.removeprefix(chat_app_commands.APPROVE_PREFIX))

    def test_a_forged_button_changes_nothing(self, platform: Platform, bridge: Any) -> None:
        pair()
        platform.calls.clear()

        discord_chat.on_interaction(press("agent:ok:not-a-token"), CONFIG)

        (edited,) = answers(platform)
        assert edited.body["content"] == chat_bridge.ENDED


class TestTheMessenger:
    def test_long_answers_are_cut_at_line_breaks_within_2000(self, platform: Platform) -> None:
        text = "\n".join(f"line {n} " + "x" * 90 for n in range(100))

        discord_chat.DiscordMessenger(DM).say(text)

        sent = contents(platform)
        assert len(sent) > 1
        assert all(len(piece) <= discord_chat.MESSAGE_CHARS for piece in sent)
        assert all(piece.startswith("line ") for piece in sent)
        assert "\n".join(sent) == text

    def test_a_long_card_keeps_every_part_and_its_buttons_go_last(self, platform: Platform) -> None:
        text = "\n".join(f"leg {n} " + "y" * 90 for n in range(50))

        discord_chat.DiscordMessenger(DM).ask(text, "tok", True)

        cards = [call.body for call in platform.made("/messages")]
        assert [custom_ids(card) for card in cards] == [
            [],
            [],
            [],
            ["agent:ok:tok", "agent:no:tok"],
        ]
        shown = "".join(card["content"].removeprefix("```\n")[:-4] for card in cards)
        assert shown == text

    def test_a_part_that_did_not_arrive_leaves_deny_alone(self, platform: Platform) -> None:
        platform.refuse.add(f"/channels/{DM}/messages")

        discord_chat.DiscordMessenger(DM).ask("\n".join("z" * 90 for _ in range(50)), "tok", True)

        last = platform.made("/messages")[-1].body
        assert (last["content"], custom_ids(last)) == (discord_chat.PART_LOST, ["agent:no:tok"])

    def test_a_table_of_figures_is_a_code_block(self, platform: Platform) -> None:
        discord_chat.DiscordMessenger(DM).say(
            "| Symbol | LTP |\n|---|---|\n| NIFTY | 24,100 |\n| SBIN | 812.5 |"
        )

        assert contents(platform) == [
            "```\nSymbol    LTP\n------ ------\nNIFTY  24,100\nSBIN    812.5\n```"
        ]

    def test_mentions_never_ping(self, platform: Platform) -> None:
        discord_chat.DiscordMessenger(DM).say("@everyone look")

        (call,) = platform.made("/messages")
        assert call.body["allowed_mentions"] == {"parse": []}

    def test_after_disconnect_nothing_is_sent(
        self, platform: Platform, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(discord_chat, "_connection_active", lambda: False)
        sender = discord_chat.DiscordMessenger(DM)

        sender.say("hello")
        sender.working()
        sender.ask("Buy?", "tok", True)

        assert platform.calls == []

    def test_a_rate_limited_send_waits_as_told_and_goes_once_more(
        self, platform: Platform, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        waited: list[float] = []
        monkeypatch.setattr(discord_chat.time, "sleep", waited.append)
        platform.rate_limited = 1

        assert discord_chat.DiscordMessenger(DM).post("hello")

        assert waited == [0.25]
        assert [call.body["content"] for call in platform.made("/messages")] == ["hello"] * 2

    def test_a_disconnect_while_waiting_out_a_rate_limit_sends_nothing_more(
        self, platform: Platform, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        connected = {"now": True}

        def disconnect_meanwhile(_seconds: float) -> None:
            connected["now"] = False

        monkeypatch.setattr(discord_chat, "_connection_active", lambda: connected["now"])
        monkeypatch.setattr(discord_chat.time, "sleep", disconnect_meanwhile)
        platform.rate_limited = 1

        assert not discord_chat.DiscordMessenger(DM).post("hello")

        assert len(platform.made("/messages")) == 1

    def test_the_bot_token_goes_only_in_the_header(self, platform: Platform) -> None:
        discord_chat.DiscordMessenger(DM).say("hello")

        (call,) = platform.made("/messages")
        assert call.headers["authorization"] == f"Bot {DISCORD_TOKEN}"
        assert DISCORD_TOKEN not in call.url and DISCORD_TOKEN not in str(call.body)
