"""What Slack and Discord show is what the bot sent: an approval card shows every character of
the call it approves, and no message makes the platform fetch a link."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import test_agent_chat_app_routes as route_tests
import test_agent_discord_chat as discord_tests
import test_agent_slack_chat as slack_tests
from chat_app_fakes import Call, Platform

from services.agent import (
    card_text,
    chat_app_commands,
    chat_bridge,
    discord_chat,
    media_store,
    slack_chat,
)

store = route_tests.store
published = route_tests.published
slack_platform = slack_tests.platform
discord_platform = discord_tests.platform
bridge = slack_tests.bridge


FENCE = "```"
MARKS = "echo ||rm -rf ~|| *a* _b_ __c__ ~~d~~ \\| `e` <@1> :tada: # h > q"
LINK = "See https://attacker.example/?pnl=-42000"


def discord_cards(platform: Platform) -> list[dict[str, Any]]:
    return [call.body for call in platform.made("/messages")]


def inside(content: str) -> str:
    """What a Discord message holds in its one block, which nothing in it may close."""
    assert content.startswith(f"{FENCE}\n") and content.endswith(f"\n{FENCE}")
    held = content[len(FENCE) + 1 : -len(FENCE) - 1]
    assert FENCE not in held
    return held


def sent_body(call: Call) -> dict[str, Any]:
    """What a Discord message or edit says, also when it carries a file."""
    if isinstance(call.body, dict):
        return call.body
    payload = call.body.split(b'name="payload_json"', 1)[1].split(b"\r\n\r\n", 1)[1]
    found: dict[str, Any] = json.loads(payload.split(b"\r\n", 1)[0])
    return found


def slack_shown(platform: Platform) -> list[dict[str, Any]]:
    return [
        block
        for call in platform.made("chat.postMessage")
        for block in call.body["blocks"]
        if block["type"] == "section"
    ]


class TestDiscordCards:
    def test_marks_that_hide_text_are_shown_as_typed(self, discord_platform: Platform) -> None:
        discord_chat.DiscordMessenger(discord_tests.DM).ask(MARKS, "tok", True)

        (card,) = discord_cards(discord_platform)
        assert inside(card["content"]) == MARKS
        assert discord_tests.custom_ids(card) == ["agent:ok:tok", "agent:no:tok"]

    def test_a_call_cannot_close_the_block_it_is_shown_in(self, discord_platform: Platform) -> None:
        discord_chat.DiscordMessenger(discord_tests.DM).ask(
            f"echo a\n{FENCE}\n||rm -rf ~||\n{FENCE}``b", "tok", True
        )

        (card,) = discord_cards(discord_platform)
        tick = "[U+0060]"
        assert inside(card["content"]).startswith(
            f"echo a\n{tick * 3}\n||rm -rf ~||\n{tick * 5}b\n\n"
        )
        assert card_text.HIDDEN_SHOWN in card["content"]

    def test_a_long_call_is_shown_whole_each_part_in_its_own_block(
        self, discord_platform: Platform
    ) -> None:
        text = "Your bot asks to:\n" + "||x|| " * 900 + "\n\nApprove it?"

        discord_chat.DiscordMessenger(discord_tests.DM).ask(text, "tok", True)

        cards = discord_cards(discord_platform)
        assert len(cards) > 2
        assert all(len(card["content"]) <= discord_chat.MESSAGE_CHARS for card in cards)
        shown = [inside(card["content"]) for card in cards]
        assert "".join(shown).replace("\n", "") == text.replace("\n", "")
        assert [discord_tests.custom_ids(card) for card in cards[:-1]] == [[]] * (len(cards) - 1)
        assert discord_tests.custom_ids(cards[-1]) == ["agent:ok:tok", "agent:no:tok"]

    def test_a_press_that_may_be_tried_again_keeps_the_whole_card(
        self, discord_platform: Platform, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        discord_chat.DiscordMessenger(discord_tests.DM).ask("||x|| " * 250, "tok", True)
        (card,) = discord_cards(discord_platform)
        monkeypatch.setattr(
            chat_app_commands,
            "press",
            lambda *_args: chat_app_commands.Pressed("Try again. " * 20, keep=True),
        )
        shown = card

        for _press in range(3):
            discord_chat.on_interaction(
                discord_tests.press("agent:ok:tok", shown=shown), discord_tests.CONFIG
            )
            answer = discord_tests.answers(discord_platform)[-1].body
            assert answer["content"] == f"{card['content']}\n\n{('Try again. ' * 20).strip()}"
            assert answer["components"] == card["components"]
            shown = answer


HIDDEN = {
    "\u202e": "[U+202E]",
    "\u2066": "[U+2066]",
    "\u200b": "[U+200B]",
    "\u200d": "[U+200D]",
    "\ufeff": "[U+FEFF]",
    "\u00ad": "[U+00AD]",
    "\r": "[U+000D]",
    "\x1b": "[U+001B]",
    "\x00": "[U+0000]",
    "\u2028": "[U+2028]",
    "\u00a0": "[U+00A0]",
    "\u3164": "[U+3164]",
    "\ufe0f": "[U+FE0F]",
    "\u034f": "[U+034F]",
    "\U000e0041": "[U+E0041]",
}


class TestHiddenCharacters:
    @pytest.mark.parametrize(("char", "written"), HIDDEN.items())
    def test_each_is_written_out_on_a_card_which_says_so(
        self,
        slack_platform: Platform,
        char: str,
        written: str,
    ) -> None:
        slack_chat.SlackMessenger(slack_tests.DM).ask(f"rm {char}x", "tok", True)

        shown = "".join(block["text"]["text"] for block in slack_shown(slack_platform))
        assert shown == f"rm {written}x\n\n{card_text.HIDDEN_SHOWN}"

    def test_discord_writes_them_out_too(self, discord_platform: Platform) -> None:
        discord_chat.DiscordMessenger(discord_tests.DM).ask("rm \u202ex", "tok", True)

        (card,) = discord_cards(discord_platform)
        assert inside(card["content"]) == f"rm [U+202E]x\n\n{card_text.HIDDEN_SHOWN}"

    def test_words_in_any_language_are_left_as_they_are(self, slack_platform: Platform) -> None:
        words = "Buy 10 SBIN at \u20b9812\n\t\u0928\u093f\u092b\u094d\u091f\u0940 caf\u00e9 \u65e5\u672c"

        slack_chat.SlackMessenger(slack_tests.DM).ask(words, "tok", True)

        assert [block["text"]["text"] for block in slack_shown(slack_platform)] == [words]


class TestSlackCards:
    def test_marks_are_shown_as_typed_and_never_folded(self, slack_platform: Platform) -> None:
        slack_chat.SlackMessenger(slack_tests.DM).ask(f"  {MARKS}  ", "tok", True)

        (block,) = slack_shown(slack_platform)
        assert block["text"] == {"type": "plain_text", "text": f"  {MARKS}  ", "emoji": False}
        assert block["expand"] is True

    def test_an_entity_typed_in_a_call_is_never_shown_as_the_character_it_names(
        self, slack_platform: Platform
    ) -> None:
        typed = "echo '&lt;b&gt; &amp;lt; & &copy;' > a && ls"

        slack_chat.SlackMessenger(slack_tests.DM).ask(typed, "tok", True)

        (block,) = slack_shown(slack_platform)
        sent = block["text"]["text"]
        shown = slack_chat.unescaped(sent)
        amp = "[U+0026]"
        assert shown == sent
        assert shown == (
            f"echo '{amp}lt;b{amp}gt; {amp}amp;lt; & &copy;' > a && ls\n\n{card_text.HIDDEN_SHOWN}"
        )

    def test_a_long_call_loses_no_character_where_it_is_cut(self, slack_platform: Platform) -> None:
        text = "a  b   " * 1000

        slack_chat.SlackMessenger(slack_tests.DM).ask(text, "tok", True)

        shown = [block["text"]["text"] for block in slack_shown(slack_platform)]
        assert all(len(piece) <= slack_chat.SECTION_CHARS for piece in shown)
        assert "".join(shown) == text


class TestLinksAreNotFetched:
    def test_slack_opens_no_link_or_media_in_a_reply_a_card_or_a_private_answer(
        self, slack_platform: Platform
    ) -> None:
        sender = slack_chat.SlackMessenger(slack_tests.DM)

        sender.say(LINK)
        sender.ask(LINK, "tok", True)
        assert slack_chat._respond(slack_tests.HOOK, LINK)

        sent = [call.body for call in slack_platform.calls]
        assert len(sent) == 3
        assert all((body["unfurl_links"], body["unfurl_media"]) == (False, False) for body in sent)

    def test_discord_shows_no_embed_in_any_message_or_edit(
        self, discord_platform: Platform, tmp_path: Path
    ) -> None:
        sender = discord_chat.DiscordMessenger(discord_tests.DM)
        file = tmp_path / "chart.png"
        file.write_bytes(b"png")

        sender.say(LINK)
        sender.ask(LINK, "tok", True)
        assert sender.show(media_store.Stored(file, "image/png", "image", LINK))
        for interaction in (
            discord_tests.slash("help"),
            discord_tests.press("agent:ok:unknown"),
            discord_tests.press("agent:ok:tok", user=discord_tests.STRANGER),
        ):
            discord_chat.on_interaction(interaction, discord_tests.CONFIG)

        sent = [sent_body(call) for call in discord_platform.calls]
        assert len(sent) == 6
        assert all(body["flags"] & discord_chat.SUPPRESS_EMBEDS for body in sent)
        assert all(body["allowed_mentions"] == {"parse": []} for body in sent)
        assert discord_chat.SUPPRESS_EMBEDS == 4


def test_a_command_from_the_bridge_reaches_discord_exactly(discord_platform: Platform) -> None:
    turn = chat_bridge.Turn("bots-tests", 7, True)
    frame = {
        "type": "engine_request",
        "kind": "command",
        "run_id": "r",
        "request_id": "q",
        "args": {"command": "ls || echo *", "folder": "C:\\work", "bot": "Desk"},
        "missing": [],
    }

    chat_bridge.offer(frame, turn, discord_chat.DiscordMessenger(discord_tests.DM))

    (card,) = discord_cards(discord_platform)
    assert "in C:\\work:\nls || echo *\n" in inside(card["content"])
