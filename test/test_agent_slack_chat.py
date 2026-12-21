"""Slack as a chat app: pairing in a direct message, the commands, approval buttons, Stop,
queued messages and the messenger's limits, against a fake Slack Web API."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
import test_agent_bots as bot_tests
import test_agent_chat_apps as chat_app_tests
from chat_app_fakes import SLACK_APP_TOKEN, SLACK_BOT_TOKEN, Platform, kept_in, own_vault, slack

from database import agent_db
from services.agent import (
    bots,
    channel_approvals,
    channels,
    chat_app_commands,
    chat_app_store,
    chat_bridge,
    live_turns,
    report_delivery,
    slack_chat,
    usage_report,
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
MEMBER, DM = "U0TRADER", "D0TRADER"
STRANGER, THEIR_DM = "U0OTHER", "D0OTHER"
HOOK = "https://hooks.slack.com/actions/T1/1/abc"


@pytest.fixture
def platform(
    monkeypatch: pytest.MonkeyPatch, published: list[str], tmp_path: Any
) -> Iterator[Platform]:
    own_vault(monkeypatch, tmp_path / "vault")
    fake = Platform()
    client = slack(fake)
    monkeypatch.setattr(slack_chat, "_shared_client", lambda: client)
    monkeypatch.setattr(slack_chat, "_connection_active", lambda: True)
    monkeypatch.setattr(
        chat_bridge, "take", lambda found, words, sender: chat_bridge.answer(found, words, sender)
    )
    saved = chat_app_store.save(
        "slack",
        {"app_token": SLACK_APP_TOKEN, "bot_token": SLACK_BOT_TOKEN},
        chat_app_store.Identity("UBOT", "openalgo", "Desk"),
    )
    assert saved is None
    yield fake
    client.close()


def dm(text: str, user: str = MEMBER, channel: str = DM, **extra: Any) -> dict[str, Any]:
    return {
        "type": "message",
        "channel_type": "im",
        "user": user,
        "channel": channel,
        "text": text,
        **extra,
    }


def pair() -> None:
    slack_chat.on_event(dm(f"pair {channels.new_code(USER, 'slack').text}"), "UBOT")
    assert agent_db.channel_link("slack", MEMBER, DM) is not None


def posted(platform: Platform) -> list[str]:
    return platform.texts("chat.postMessage", "text")


def buttons(call_body: dict[str, Any]) -> list[tuple[str, str]]:
    return [
        (element["action_id"], element["value"])
        for block in call_body.get("blocks") or []
        if block["type"] == "actions"
        for element in block["elements"]
    ]


def action(value: str, user: str = MEMBER, channel: str = DM, blocks: Any = None) -> dict[str, Any]:
    return {
        "type": "block_actions",
        "user": {"id": user},
        "channel": {"id": channel},
        "message": {"ts": "1700000000.000200", "blocks": blocks or []},
        "actions": [{"action_id": "agent_ok", "value": value}],
        "response_url": HOOK,
    }


class TestPairing:
    def test_a_code_sent_in_the_direct_message_pairs_the_member(self, platform: Platform) -> None:
        code = channels.new_code(USER, "slack")

        slack_chat.on_event(dm(f"pair {code.text}"), "UBOT")

        link = agent_db.channel_link("slack", MEMBER, DM)
        assert link is not None and link["user_id"] == USER
        assert link["label"] == "@trader"
        assert posted(platform) == [chat_app_commands.PAIRED.format(user=USER)]

    def test_a_channel_message_never_pairs_or_answers(self, platform: Platform) -> None:
        code = channels.new_code(USER, "slack")

        slack_chat.on_event({**dm(f"pair {code.text}"), "channel_type": "channel"}, "UBOT")

        assert agent_db.channels_of(USER) == []
        assert platform.calls == []

    @pytest.mark.parametrize(
        "extra",
        [{"bot_id": "B1"}, {"subtype": "message_changed"}, {"app_id": "A1"}, {"user": "UBOT"}],
    )
    def test_a_bot_an_edit_or_the_app_itself_is_ignored(
        self, platform: Platform, extra: dict[str, Any]
    ) -> None:
        code = channels.new_code(USER, "slack")

        slack_chat.on_event({**dm(f"pair {code.text}"), **extra}, "UBOT")

        assert agent_db.channels_of(USER) == []
        assert platform.calls == []

    def test_a_wrong_code_says_so_and_pairs_nobody(self, platform: Platform) -> None:
        slack_chat.on_event(dm("pair ABCD-EFGH-JKMN"), "UBOT")

        assert posted(platform) == [channels.WRONG]
        assert agent_db.channels_of(USER) == []

    def test_a_slash_pair_says_to_pair_in_the_direct_message(self, platform: Platform) -> None:
        code = channels.new_code(USER, "slack")

        slack_chat.on_command(
            {
                "command": "/openalgo",
                "text": f"pair {code.text}",
                "user_id": MEMBER,
                "channel_id": "C0PUBLIC",
                "response_url": HOOK,
            }
        )

        (sent,) = platform.made("/actions/T1/1/abc")
        assert sent.body["text"] == slack_chat.SLASH_PAIR
        assert sent.body["response_type"] == "ephemeral"
        assert agent_db.channels_of(USER) == []

    def test_a_reply_address_off_slack_is_never_called(self, platform: Platform) -> None:
        slack_chat.on_command(
            {
                "command": "/openalgo",
                "text": "help",
                "user_id": MEMBER,
                "channel_id": DM,
                "response_url": "https://attacker.example/hook",
            }
        )

        assert platform.calls == []

    def test_words_from_a_member_not_paired_are_ignored(
        self, platform: Platform, bridge: Any
    ) -> None:
        pair()
        platform.calls.clear()

        slack_chat.on_event(dm("How is NIFTY?", user=STRANGER, channel=THEIR_DM), "UBOT")

        assert bridge.started == []
        assert platform.calls == []


class TestCommands:
    def test_each_command_answers_the_paired_member(
        self, platform: Platform, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pair()
        monkeypatch.setattr(usage_report, "report_for", lambda user: f"Usage of {user}")
        platform.calls.clear()

        for typed in ("new", "/stop", "usage", "help"):
            slack_chat.on_event(dm(typed), "UBOT")

        assert posted(platform) == [
            chat_app_commands.NEW_CHAT.format(bot=bots.builtin_name()),
            chat_app_commands.NOTHING_RUNS,
            f"Usage of {USER}",
            chat_app_commands.HELP,
        ]
        assert bridge.started == []

    def test_stop_stops_the_turn_running_in_the_pairings_chat(
        self, platform: Platform, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pair()
        running = bot_tests.conversation()
        agent_db.point_channel(USER, "slack", None, running)
        stopped: list[int] = []
        monkeypatch.setattr(live_turns, "busy", lambda chat, _user: chat == running)
        monkeypatch.setattr(live_turns, "stop", lambda chat, _user: stopped.append(chat))
        platform.calls.clear()

        slack_chat.on_event(dm("stop"), "UBOT")

        assert posted(platform) == [chat_app_commands.STOPPED]
        assert stopped == [running]

    def test_bots_offers_a_button_per_bot_and_a_press_switches(
        self, platform: Platform, bridge: Any
    ) -> None:
        desk = bot_tests.new_bot(name="Options desk")
        pair()
        platform.calls.clear()

        slack_chat.on_event(dm("bots"), "UBOT")

        (offer,) = platform.made("chat.postMessage")
        assert [value for _id, value in buttons(offer.body)] == [
            "agent:bot:builtin",
            f"agent:bot:{desk['id']}",
        ]
        slack_chat.on_action(action(f"agent:bot:{desk['id']}", blocks=offer.body["blocks"]))
        (update,) = platform.made("chat.update")
        assert update.body["text"] == chat_app_commands.SWITCHED.format(bot="Options desk")
        assert buttons(update.body) == []
        link = agent_db.channel_link("slack", MEMBER, DM)
        assert link is not None and link["bot_id"] == desk["id"]

    def test_bot_and_a_number_picks_from_the_list(self, platform: Platform, bridge: Any) -> None:
        pair()
        platform.calls.clear()

        slack_chat.on_event(dm("bot 1"), "UBOT")
        slack_chat.on_event(dm("bot 9"), "UBOT")

        assert posted(platform) == [
            chat_app_commands.SWITCHED.format(bot=bots.builtin_name()),
            chat_app_commands.NO_SUCH_BOT.format(number=9),
        ]

    def test_a_sentence_starting_with_a_command_word_goes_to_the_bot(
        self, platform: Platform, bridge: Any
    ) -> None:
        pair()

        slack_chat.on_event(dm("stop loss for NIFTY?"), "UBOT")

        assert [words for _user, _chat, words, _trading in bridge.started] == [
            "stop loss for NIFTY?"
        ]

    def test_unpair_ends_the_pairing(self, platform: Platform, bridge: Any) -> None:
        pair()
        platform.calls.clear()

        slack_chat.on_event(dm("unpair"), "UBOT")
        slack_chat.on_event(dm("new"), "UBOT")

        assert posted(platform) == [chat_app_commands.UNPAIRED, chat_app_commands.NOT_PAIRED]
        assert agent_db.channels_of(USER) == []

    def test_a_slash_command_answers_the_member_alone(
        self, platform: Platform, bridge: Any
    ) -> None:
        pair()
        platform.calls.clear()

        slack_chat.on_command(
            {
                "command": "/openalgo",
                "text": "new",
                "user_id": MEMBER,
                "channel_id": DM,
                "response_url": HOOK,
            }
        )

        (sent,) = platform.made("/actions/T1/1/abc")
        assert sent.body["text"] == chat_app_commands.NEW_CHAT.format(bot=bots.builtin_name())
        assert sent.body["response_type"] == "ephemeral"


class TestTheBridge:
    def test_a_message_is_answered_in_the_direct_message(
        self, platform: Platform, bridge: Any
    ) -> None:
        pair()
        platform.calls.clear()

        slack_chat.on_event(dm("How is NIFTY &amp; BANKNIFTY?"), "UBOT")

        ((user, _chat, words, trading),) = bridge.started
        assert (user, words, trading) == (USER, "How is NIFTY & BANKNIFTY?", False)
        assert posted(platform) == ["NIFTY is up."]
        assert {call.body["channel"] for call in platform.made("chat.postMessage")} == {DM}

    def test_a_message_sent_while_the_chat_answers_waits_for_its_turn(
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

        slack_chat.on_event(dm("And my positions?"), "UBOT")

        assert posted(platform) == [chat_bridge.QUEUED]
        assert queued == [{"kind": "slack", "external_id": MEMBER, "chat_id": DM, "trading": False}]
        assert isinstance(chat_bridge.messenger_for(queued[0]), slack_chat.SlackMessenger)


class TestTheAnswerSwitch:
    def test_a_pairing_switched_off_starts_no_turn_and_says_so(
        self, platform: Platform, bridge: Any
    ) -> None:
        pair()
        assert channels.set_enabled(USER, "slack", False)
        platform.calls.clear()

        slack_chat.on_event(dm("How is NIFTY?"), "UBOT")

        assert bridge.started == []
        assert posted(platform) == [chat_bridge.paused_here(bots.builtin_name())]

    def test_a_check_back_or_watch_offers_slack_once_paired(self, platform: Platform) -> None:
        chat = bot_tests.conversation()
        assert report_delivery.apps_paired(USER, chat, of_bot=True, bot_id=None) == []

        pair()

        assert report_delivery.apps_paired(USER, chat, of_bot=True, bot_id=None) == ["slack"]


class TestApprovals:
    def offer(self, platform: Platform, bridge: Any, frame: dict[str, Any]) -> dict[str, Any]:
        pair()
        kept(frame)
        bridge.chunks = [data(frame), *TOKENS, DONE]
        platform.calls.clear()
        slack_chat.on_event(dm("Buy the dip"), "UBOT")
        (card,) = [
            call.body for call in platform.made("chat.postMessage") if call.body.get("blocks")
        ]
        return card

    def test_an_order_is_offered_with_approve_and_deny(
        self, platform: Platform, bridge: Any
    ) -> None:
        card = self.offer(platform, bridge, ENGINE_ORDER)

        ids = [action_id for action_id, _value in buttons(card)]
        assert ids == ["agent_ok", "agent_no"]
        sections = [block["text"]["text"] for block in card["blocks"] if block["type"] == "section"]
        assert "Buy 10 SBIN on NSE at market (MIS)." in "\n".join(sections)

    def test_a_call_approved_in_openalgo_only_offers_deny_alone(
        self, platform: Platform, bridge: Any
    ) -> None:
        card = self.offer(platform, bridge, ENGINE_CODE)

        assert [action_id for action_id, _value in buttons(card)] == ["agent_no"]

    def test_the_paired_member_approves_once(
        self, platform: Platform, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        answered: list[bool] = []
        monkeypatch.setattr(
            chat_bridge.inbox, "answer_engine", lambda *_a, allow, **_k: answered.append(allow)
        )
        card = self.offer(platform, bridge, ENGINE_ORDER)
        (approve,) = [value for action_id, value in buttons(card) if action_id == "agent_ok"]

        slack_chat.on_action(action(approve, blocks=card["blocks"]))
        slack_chat.on_action(action(approve, blocks=card["blocks"]))

        first, second = platform.made("chat.update")
        assert first.body["text"] == chat_bridge.APPROVED
        assert buttons(first.body) == []
        assert second.body["text"] == chat_bridge.ENDED
        assert answered == [True]

    def test_another_members_press_changes_nothing(
        self, platform: Platform, bridge: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        answered: list[bool] = []
        monkeypatch.setattr(
            chat_bridge.inbox, "answer_engine", lambda *_a, allow, **_k: answered.append(allow)
        )
        card = self.offer(platform, bridge, ENGINE_ORDER)
        (approve,) = [value for action_id, value in buttons(card) if action_id == "agent_ok"]

        slack_chat.on_action(action(approve, user=STRANGER, blocks=card["blocks"]))

        assert platform.made("chat.update") == []
        (told,) = platform.made("/actions/T1/1/abc")
        assert told.body["text"] == chat_app_commands.NOT_YOURS
        assert answered == []
        assert channel_approvals.is_held(approve.removeprefix(chat_app_commands.APPROVE_PREFIX))

    def test_typed_words_never_approve(self, platform: Platform, bridge: Any) -> None:
        card = self.offer(platform, bridge, ENGINE_ORDER)
        (approve,) = [value for action_id, value in buttons(card) if action_id == "agent_ok"]

        slack_chat.on_event(dm("approve"), "UBOT")

        assert [words for *_rest, words, _t in bridge.started][-1] == "approve"
        assert channel_approvals.is_held(approve.removeprefix(chat_app_commands.APPROVE_PREFIX))


class TestTheMessenger:
    def test_long_answers_are_cut_within_slacks_limit(self, platform: Platform) -> None:
        text = "\n".join(f"line {n} " + "x" * 990 for n in range(80))

        slack_chat.SlackMessenger(DM).say(text)

        sent = posted(platform)
        assert len(sent) == 3
        assert all(len(piece) <= slack_chat.MESSAGE_CHARS for piece in sent)
        assert all(piece.startswith("line ") for piece in sent)

    def test_a_long_card_keeps_every_part_and_its_buttons_go_last(self, platform: Platform) -> None:
        text = "\n".join(f"leg {n} " + "y" * 2900 for n in range(60))

        slack_chat.SlackMessenger(DM).ask(text, "tok", True)

        cards = [call.body for call in platform.made("chat.postMessage")]
        assert len(cards) == 2
        assert all(len(card["blocks"]) <= slack_chat.BLOCKS_PER_MESSAGE for card in cards)
        assert buttons(cards[0]) == []
        assert [value for _id, value in buttons(cards[1])] == ["agent:ok:tok", "agent:no:tok"]
        shown = [
            block["text"]["text"]
            for card in cards
            for block in card["blocks"]
            if block["type"] == "section"
        ]
        assert all(len(piece) <= slack_chat.SECTION_CHARS for piece in shown)
        assert "\n".join(shown) == text

    def test_a_part_that_did_not_arrive_leaves_deny_alone(self, platform: Platform) -> None:
        platform.refuse.add("chat.postMessage")
        sender = slack_chat.SlackMessenger(DM)
        sender.ask("\n".join("z" * 2900 for _ in range(60)), "tok", True)

        last = platform.made("chat.postMessage")[-1].body
        assert [value for _id, value in buttons(last)] == ["agent:no:tok"]
        assert last["blocks"][0]["text"]["text"] == slack_chat.PART_LOST

    def test_control_characters_are_escaped(self, platform: Platform) -> None:
        slack_chat.SlackMessenger(DM).say("Ping <!channel> & <@U0OTHER> or <#C0PUBLIC>")

        assert posted(platform) == [
            "Ping &lt;!channel&gt; &amp; &lt;@U0OTHER&gt; or &lt;#C0PUBLIC&gt;"
        ]

    def test_a_table_of_figures_is_an_aligned_block(self, platform: Platform) -> None:
        slack_chat.SlackMessenger(DM).say(
            "| Symbol | LTP |\n|---|---|\n| NIFTY | 24,100 |\n| SBIN | 812.5 |"
        )

        assert posted(platform) == [
            "```Symbol    LTP\n------ ------\nNIFTY  24,100\nSBIN    812.5```"
        ]

    def test_after_disconnect_nothing_is_sent(
        self, platform: Platform, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(slack_chat, "_connection_active", lambda: False)
        sender = slack_chat.SlackMessenger(DM)

        sender.say("hello")
        sender.ask("Buy?", "tok", True)

        assert platform.calls == []

    def test_the_bot_token_goes_only_in_the_header(self, platform: Platform) -> None:
        slack_chat.SlackMessenger(DM).say("hello")

        (call,) = platform.made("chat.postMessage")
        assert call.headers["authorization"] == f"Bearer {SLACK_BOT_TOKEN}"
        assert SLACK_BOT_TOKEN not in call.url and SLACK_BOT_TOKEN not in str(call.body)
