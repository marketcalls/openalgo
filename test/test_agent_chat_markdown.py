"""Agent replies on a phone: markdown and tables as WhatsApp and Telegram show them."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Any

import httpx
import pytest
import test_agent_bot_reports as report_tests
import test_agent_bots as bot_tests
import test_agent_inbox as inbox_tests

from services.agent import chat_markdown, inbox, telegram_chat, whatsapp_chat
from services.alerts.formatting import BOT_REPORT, build_message
from services.telegram_alert_service import render_report
from services.whatsapp_alert_service import WhatsAppAlertService

USER = bot_tests.USER
PAIRED_AT = datetime(2026, 12, 8, 9, 0)
AT = datetime(2026, 12, 9, 15, 45, 0)
store = report_tests.store
reports = report_tests.reports

QUOTES = """The market has closed for the day, so these are today's final figures.

| Symbol | LTP | Change vs prev close | Open | High | Low | Volume |
|---|---|---|---|---|---|---|
| RELIANCE (NSE) | 1,324.90 | -2.20 (-0.17%) | 1,322.10 | 1,326.40 | 1,298.10 | 2,25,20,783 |
| INFY (NSE) | 1,252.80 | +23.90 (+1.94%) | 1,238.00 | 1,258.60 | 1,226.30 | 1,06,00,421 |

RELIANCE closed with only an ask of 1,324.90 (22,911 qty) and no bid. INFY closed with only a bid of 1,252.80 (585 qty) and no ask."""

QUOTES_ON_WHATSAPP = """The market has closed for the day, so these are today's final figures.

*RELIANCE (NSE)*
LTP: 1,324.90
Change vs prev close:
-2.20 (-0.17%)
Open: 1,322.10
High: 1,326.40
Low: 1,298.10
Volume: 2,25,20,783

*INFY (NSE)*
LTP: 1,252.80
Change vs prev close:
+23.90 (+1.94%)
Open: 1,238.00
High: 1,258.60
Low: 1,226.30
Volume: 1,06,00,421

RELIANCE closed with only an ask of 1,324.90 (22,911 qty) and no bid. INFY closed with only a bid of 1,252.80 (585 qty) and no ask."""

QUOTES_ON_TELEGRAM = QUOTES_ON_WHATSAPP.replace("*RELIANCE (NSE)*", "RELIANCE (NSE)").replace(
    "*INFY (NSE)*", "INFY (NSE)"
)

FUNDS = """Your live account funds:

| Item | Amount (₹) |
|---|---|
| Available cash | 524.29 |
| Collateral | 9.76 |
| Unrealised M2M | 0.00 |
| Realised M2M | -0.01 |
| Utilised debits | 0.01 |

The balance is small, and there is no open P&L."""

FUNDS_ON_WHATSAPP = """Your live account funds:

```Item            Amount (₹)
--------------- ----------
Available cash      524.29
Collateral            9.76
Unrealised M2M        0.00
Realised M2M         -0.01
Utilised debits       0.01```

The balance is small, and there is no open P&L."""

FUNDS_ON_TELEGRAM = """Your live account funds:

Amount (₹)
Available cash: 524.29
Collateral: 9.76
Unrealised M2M: 0.00
Realised M2M: -0.01
Utilised debits: 0.01

The balance is small, and there is no open P&L."""

QUOTE_USED = """**Quote used (NSE, from OpenAlgo):**

| Field | Value (INR) |
|---|---|
| LTP | 1,327.10 |
| Open | 1,329.90 |
| High | 1,341.50 |
| Low | 1,321.00 |
| Previous close | 1,327.10 |"""

POSITIONS = """Your open positions:

| Symbol | Qty | Avg price | LTP | P&L |
|---|---:|---:|---:|---:|
| RELIANCE | 10 | 1,320.00 | 1,327.10 | +71.00 |
| TCS | -5 | 3,410.50 | 3,398.00 | +62.50 |
| NIFTY25DEC24500CE | 75 | 112.40 | 98.15 | -1,068.75 |

Net P&L: -935.25"""

POSITIONS_ON_WHATSAPP = """Your open positions:

*RELIANCE*
Qty: 10
Avg price: 1,320.00
LTP: 1,327.10
P&L: +71.00

*TCS*
Qty: -5
Avg price: 3,410.50
LTP: 3,398.00
P&L: +62.50

*NIFTY25DEC24500CE*
Qty: 75
Avg price: 112.40
LTP: 98.15
P&L: -1,068.75

Net P&L: -935.25"""


@pytest.fixture(autouse=True)
def linked(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(whatsapp_chat, "_pairing", lambda: (USER, PAIRED_AT))
    whatsapp_chat._reset_for_tests()
    yield
    whatsapp_chat._reset_for_tests()


def on_whatsapp(text: str) -> list[str]:
    """What the trader's WhatsApp receives when their bot answers ``text``."""
    sent: list[str] = []

    def send(piece: str) -> bool:
        sent.append(piece)
        return True

    whatsapp_chat.WhatsAppMessenger(USER, send=send).say(text)
    return sent


@pytest.fixture
def telegram(monkeypatch: pytest.MonkeyPatch) -> Callable[[str], list[dict[str, Any]]]:
    """What a Telegram chat receives when its bot answers: each sendMessage call's body."""
    monkeypatch.setattr(telegram_chat, "_bot_token", lambda: "123:abc")

    def say(text: str) -> list[dict[str, Any]]:
        posted: list[dict[str, Any]] = []

        def answer(request: httpx.Request) -> httpx.Response:
            posted.append(json.loads(request.content))
            return httpx.Response(200, json={"ok": True})

        client = httpx.Client(transport=httpx.MockTransport(answer))
        telegram_chat.TelegramMessenger("42", client).say(text)
        return posted

    return say


def whatsapp_text(text: str) -> str:
    return "\n\n".join(chat_markdown.messages(text, 100_000, chat_markdown.WHATSAPP))


def plain_text(text: str) -> str:
    return "\n\n".join(chat_markdown.messages(text, 100_000, chat_markdown.PLAIN))


def shown_width(line: str) -> int:
    """How wide a WhatsApp line is on screen, its formatting marks hidden."""
    return len(line.replace("```", "").replace("*", ""))


class TestTheTradersReplies:
    def test_the_funds_reply_is_an_aligned_table_on_whatsapp(self) -> None:
        assert on_whatsapp(FUNDS) == [FUNDS_ON_WHATSAPP]

    def test_the_quotes_reply_is_one_block_per_symbol_on_whatsapp(self) -> None:
        assert on_whatsapp(QUOTES) == [QUOTES_ON_WHATSAPP]

    def test_both_replies_are_laid_out_as_lines_on_telegram(
        self, telegram: Callable[[str], list[dict[str, Any]]]
    ) -> None:
        assert telegram(FUNDS) == [{"chat_id": "42", "text": FUNDS_ON_TELEGRAM}]
        assert telegram(QUOTES) == [{"chat_id": "42", "text": QUOTES_ON_TELEGRAM}]

    def test_the_quote_used_table_is_aligned_under_a_bold_caption(self) -> None:
        assert on_whatsapp(QUOTE_USED) == [
            "*Quote used (NSE, from OpenAlgo):*\n"
            "\n"
            "```Field          Value (INR)\n"
            "-------------- -----------\n"
            "LTP               1,327.10\n"
            "Open              1,329.90\n"
            "High              1,341.50\n"
            "Low               1,321.00\n"
            "Previous close    1,327.10```"
        ]

    def test_a_five_column_positions_table_is_one_block_per_row(self) -> None:
        assert on_whatsapp(POSITIONS) == [POSITIONS_ON_WHATSAPP]

    @pytest.mark.parametrize(
        ("reply", "layout"),
        [
            (FUNDS, chat_markdown.WHATSAPP),
            (QUOTES, chat_markdown.WHATSAPP),
            (QUOTE_USED, chat_markdown.WHATSAPP),
            (POSITIONS, chat_markdown.WHATSAPP),
            (FUNDS, chat_markdown.PLAIN),
            (QUOTES, chat_markdown.PLAIN),
            (POSITIONS, chat_markdown.PLAIN),
        ],
    )
    def test_every_table_line_fits_a_360px_phone(
        self, reply: str, layout: chat_markdown.Markup
    ) -> None:
        tables = "\n".join(line for line in reply.split("\n") if line.startswith("|"))

        (shown,) = chat_markdown.messages(tables, 100_000, layout)

        assert max(shown_width(line) for line in shown.split("\n")) <= 32


class TestAlignedTables:
    def test_a_table_exactly_32_characters_wide_is_aligned(self) -> None:
        table = "| Item | Amount |\n|---|---|\n| Available margin now | 1,23,456.78 |"

        assert whatsapp_text(table) == (
            "```Item                      Amount\n"
            "-------------------- -----------\n"
            "Available margin now 1,23,456.78```"
        )

    def test_one_character_more_is_laid_out_as_lines(self) -> None:
        table = "| Item | Amount |\n|---|---|\n| Available margin now | 12,34,567.89 |"

        assert whatsapp_text(table) == "*Amount*\nAvailable margin now:\n*12,34,567.89*"

    def test_negative_numbers_percentages_and_rupees_are_right_aligned(self) -> None:
        table = (
            "| Symbol | Chg % | P&L |\n"
            "|---|---|---|\n"
            "| TCS | -0.17% | -1,068.75 |\n"
            "| INFY | +1.94% | ₹62.50 |"
        )

        assert whatsapp_text(table) == (
            "```Symbol  Chg %       P&L\n"
            "------ ------ ---------\n"
            "TCS    -0.17% -1,068.75\n"
            "INFY   +1.94%    ₹62.50```"
        )

    def test_wide_and_combining_characters_pad_by_what_they_show(self) -> None:
        table = "| Name | Qty |\n|---|---|\n| 株式 | 10 |\n| Café | 5 |"

        assert whatsapp_text(table) == ("```Name Qty\n---- ---\n株式  10\nCafé   5```")

    def test_a_cell_wider_than_a_phone_is_never_cut(self) -> None:
        note = "Exit the whole position if NIFTY closes below 24,000"
        table = f"| Rule | Action |\n|---|---|\n| Stop | {note} |"

        assert whatsapp_text(table) == f"*Rule: Action*\nStop:\n*{note}*"

    def test_a_table_too_long_for_one_message_is_laid_out_as_lines(self) -> None:
        rows = "\n".join(f"| Day {n} | 1,000.00 |" for n in range(1, 301))
        sent = on_whatsapp(f"| Day | Close |\n|---|---|\n{rows}")

        assert len(sent) > 1
        assert all(len(message) <= whatsapp_chat.MESSAGE_CHARS for message in sent)
        assert "```" not in "".join(sent)
        shown = "\n".join(sent).split("\n")
        assert shown[0] == "*Day: Close*"
        assert shown[1:] == [f"Day {n}: *1,000.00*" for n in range(1, 301)]


class TestCells:
    def test_empty_cells_and_inline_formatting_in_a_wide_table(
        self, telegram: Callable[[str], list[dict[str, Any]]]
    ) -> None:
        table = (
            "| Symbol | Qty | Stop loss | Note |\n"
            "|---|---|---|---|\n"
            "| **RELIANCE** | 10 | | [chart](https://example.com/r) |\n"
            "| `NIFTY_25DEC_FUT` | 75 | 24,100 | Trail *after* target<br>Exit by 15:15 |\n"
            "| | | | |\n"
            "| TCS | | | |"
        )

        assert on_whatsapp(table) == [
            "*RELIANCE*\n"
            "Qty: 10\n"
            "Note:\n"
            "chart (https://example.com/r)\n"
            "\n"
            "*NIFTY_25DEC_FUT*\n"
            "Qty: 75\n"
            "Stop loss: 24,100\n"
            "Note:\n"
            "Trail _after_ target; Exit by 15:15\n"
            "\n"
            "*TCS*"
        ]
        assert telegram(table)[0]["text"] == (
            "RELIANCE\n"
            "Qty: 10\n"
            "Note:\n"
            "chart (https://example.com/r)\n"
            "\n"
            "NIFTY_25DEC_FUT\n"
            "Qty: 75\n"
            "Stop loss: 24,100\n"
            "Note:\n"
            "Trail after target; Exit by 15:15\n"
            "\n"
            "TCS"
        )

    def test_empty_cells_and_inline_formatting_in_a_two_column_table(
        self, telegram: Callable[[str], list[dict[str, Any]]]
    ) -> None:
        table = (
            "| Field | Value |\n"
            "|---|---|\n"
            "| Order ID | `250101000123` |\n"
            "| Status | **Rejected** |\n"
            "| Reason | |\n"
            "| Exchange | NSE \\| BSE |"
        )

        assert on_whatsapp(table) == [
            "```Field    Value\n"
            "-------- ------------\n"
            "Order ID 250101000123\n"
            "Status   Rejected\n"
            "Reason\n"
            "Exchange NSE | BSE```"
        ]
        assert telegram(table)[0]["text"] == (
            "Order ID: 250101000123\nStatus: Rejected\nReason: -\nExchange: NSE | BSE"
        )

    @pytest.mark.parametrize(
        ("header", "heading"),
        [
            ("| Field | Value |", []),
            ("| Item | Amount (₹) |", ["Amount (₹)"]),
            ("| Symbol | LTP |", ["Symbol: LTP"]),
            ("| Risk limit (₹) | Value |", ["Risk limit (₹)"]),
        ],
    )
    def test_a_header_is_kept_only_when_it_says_something(
        self, header: str, heading: list[str]
    ) -> None:
        table = f"{header}\n|---|---|\n| RELIANCE | 1,324.90 |"

        assert plain_text(table).split("\n") == [*heading, "RELIANCE: 1,324.90"]

    def test_a_value_holding_an_asterisk_is_not_put_in_bold(self) -> None:
        table = "| Item | Value |\n|---|---|\n| Margin blocked for open orders | 1,000* |"

        assert whatsapp_text(table) == "Margin blocked for open orders:\n1,000*"


class TestMarkdownAroundTables:
    @pytest.mark.parametrize(
        ("markdown", "whatsapp", "plain"),
        [
            ("**Buy** now", "*Buy* now", "Buy now"),
            ("__Buy__ now", "*Buy* now", "Buy now"),
            ("## Today's plan", "*Today's plan*", "Today's plan"),
            ("# **Summary**", "*Summary*", "Summary"),
            ("An *idea* only", "An _idea_ only", "An idea only"),
            ("An _idea_ only", "An _idea_ only", "An idea only"),
            ("~~1,320~~ 1,327", "~1,320~ 1,327", "1,320 1,327"),
            ("***Stop*** hit", "*_Stop_* hit", "Stop hit"),
            ("**Net P&L: _-935.25_**", "*Net P&L: _-935.25_*", "Net P&L: -935.25"),
            ("Run `ltp NIFTY` now", "Run `ltp NIFTY` now", "Run ltp NIFTY now"),
            (
                "See [the docs](https://docs.openalgo.in).",
                "See the docs (https://docs.openalgo.in).",
                "See the docs (https://docs.openalgo.in).",
            ),
            ("See <https://openalgo.in>.", "See https://openalgo.in.", "See https://openalgo.in."),
        ],
    )
    def test_markdown_becomes_whatsapp_formatting_or_plain_words(
        self,
        markdown: str,
        whatsapp: str,
        plain: str,
        telegram: Callable[[str], list[dict[str, Any]]],
    ) -> None:
        assert on_whatsapp(markdown) == [whatsapp]
        assert telegram(markdown) == [{"chat_id": "42", "text": plain}]

    @pytest.mark.parametrize(
        "words",
        [
            "2*3*4 = 24, and price * qty",
            "snake_case_name and NIFTY_25DEC_FUT",
            "https://example.com/a_b_/c?x=*y*",
            "- first\n* second\n1. third\n> quoted",
            "#hashtag, and Buy | Sell ratio is 1.2",
            "The market has closed for the day, so these are today's final figures.",
        ],
    )
    def test_words_that_only_look_like_markdown_are_left_alone(self, words: str) -> None:
        assert whatsapp_text(words) == words
        assert plain_text(words) == words

    def test_a_code_block_keeps_its_lines_and_drops_its_language(self) -> None:
        reply = 'Run this:\n\n```python\nfrom openalgo import api\nclient = api(api_key="k")\n```'

        assert whatsapp_text(reply) == (
            'Run this:\n\n```from openalgo import api\nclient = api(api_key="k")```'
        )
        assert (
            plain_text(reply) == 'Run this:\n\nfrom openalgo import api\nclient = api(api_key="k")'
        )

    def test_a_table_in_a_code_block_or_with_no_rows_is_left_as_written(self) -> None:
        fenced = "```\n| a | b |\n|---|---|\n| 1 | 2 |\n```"
        no_rows = "| Symbol | LTP |\n|---|---|\n\nNothing matched."

        assert whatsapp_text(fenced) == "```| a | b |\n|---|---|\n| 1 | 2 |```"
        assert plain_text(fenced) == "| a | b |\n|---|---|\n| 1 | 2 |"
        assert whatsapp_text(no_rows) == no_rows
        assert plain_text(no_rows) == no_rows


class TestCutting:
    def test_a_long_table_is_cut_between_rows(self) -> None:
        strikes = [24000 + 50 * n for n in range(60)]
        rows = "\n".join(
            f"| {s} | {s % 997}.25 | 1,{s % 1000:03d},000 | {s % 991}.50 | 2,{s % 1000:03d},000 |"
            f" 0.{s % 90 + 10} |"
            for s in strikes
        )
        reply = (
            "Option chain near the money:\n\n"
            "| Strike | CE LTP | CE OI | PE LTP | PE OI | PCR |\n"
            f"|---|---|---|---|---|---|\n{rows}\n\nThat is all 60 strikes."
        )

        sent = on_whatsapp(reply)

        assert len(sent) > 1
        assert all(len(message) <= whatsapp_chat.MESSAGE_CHARS for message in sent)
        blocks = [block for message in sent for block in message.split("\n\n")]
        assert blocks[0] == "Option chain near the money:"
        assert blocks[-1] == "That is all 60 strikes."
        assert blocks[1:-1] == [
            f"*{s}*\nCE LTP: {s % 997}.25\nCE OI: 1,{s % 1000:03d},000\n"
            f"PE LTP: {s % 991}.50\nPE OI: 2,{s % 1000:03d},000\nPCR: 0.{s % 90 + 10}"
            for s in strikes
        ]

    def test_a_label_too_long_to_share_a_line_stays_with_its_value(self) -> None:
        rows = "\n".join(f"| Margin blocked for open order {n} | {n},000.00 |" for n in range(40))
        table = f"| Item | Value |\n|---|---|\n{rows}"

        sent = chat_markdown.messages(table, 200, chat_markdown.PLAIN)

        assert len(sent) > 1
        assert all(len(message) <= 200 for message in sent)
        lines = [message.split("\n") for message in sent]
        assert all(len(shown) % 2 == 0 for shown in lines)
        assert [pair for shown in lines for pair in zip(shown[::2], shown[1::2], strict=True)] == [
            (f"Margin blocked for open order {n}:", f"{n},000.00") for n in range(40)
        ]

    def test_an_aligned_table_too_long_with_its_fences_goes_as_rows(self) -> None:
        rows = "\n".join(f"| Cash {n} | {n}.25 |" for n in range(20))
        table = f"| Item | Amount |\n|---|---|\n{rows}"
        (whole,) = chat_markdown.messages(table, 10_000, chat_markdown.WHATSAPP)
        limit = len(whole) - 3

        sent = chat_markdown.messages(table, limit, chat_markdown.WHATSAPP)

        assert whole.startswith("```") and whole.endswith("```")
        assert all(len(message) <= limit for message in sent)
        assert not any("```" in message for message in sent)

    def test_a_code_block_is_never_cut(self) -> None:
        code = "\n".join(f"print({n})" for n in range(12))
        reply = f"{'Read the script below before you run it. ' * 3}\n\n```\n{code}\n```"

        sent = chat_markdown.messages(reply, 160, chat_markdown.WHATSAPP)

        assert sent == [
            "Read the script below before you run it. " * 2 + "Read the script below before"
            " you run it.",
            f"```{code}```",
        ]

    def test_an_answer_with_no_markdown_is_cut_as_before(self) -> None:
        text = "\n".join(f"line {n} " + "x" * 90 for n in range(100))

        assert chat_markdown.messages(text, 4000, chat_markdown.WHATSAPP) == chat_markdown.pieces(
            text, 4000
        )


class TestApprovalOffers:
    def test_a_whatsapp_offer_is_sent_as_written(self) -> None:
        sent: list[str] = []

        def send(piece: str) -> bool:
            sent.append(piece)
            return True

        offer = "Your bot asks to:\nBuy **10** SBIN\n| a | b |\n|---|---|\n| 1 | 2 |"
        whatsapp_chat.WhatsAppMessenger(USER, send=send).ask(offer, "tok", True)

        assert sent == [f"{offer}\n\n{whatsapp_chat.REPLY_EITHER}"]

    def test_a_telegram_offer_is_sent_as_written(self, monkeypatch: pytest.MonkeyPatch) -> None:
        posted: list[dict[str, Any]] = []
        monkeypatch.setattr(telegram_chat, "_bot_token", lambda: "123:abc")

        def answer(request: httpx.Request) -> httpx.Response:
            posted.append(json.loads(request.content))
            return httpx.Response(200, json={"ok": True})

        offer = "Your bot asks to:\nBuy **10** SBIN"
        client = httpx.Client(transport=httpx.MockTransport(answer))
        telegram_chat.TelegramMessenger("42", client).ask(offer, "tok", True)

        assert [body["text"] for body in posted] == [offer]

    def test_telegram_text_is_sent_plain_with_nothing_to_escape(
        self, telegram: Callable[[str], list[dict[str, Any]]]
    ) -> None:
        assert telegram("<b>5 < 6</b> & [a]") == [{"chat_id": "42", "text": "<b>5 < 6</b> & [a]"}]


class TestBotReports:
    def test_a_report_carries_the_answer_laid_out_as_plain_lines(self, reports: list[Any]) -> None:
        inbox.turn_ended(
            USER,
            inbox_tests.conversation(),
            "routine",
            "[Routine] Funds",
            paused=False,
            answer=FUNDS,
        )

        (sent,) = reports
        assert sent.text == FUNDS_ON_TELEGRAM
        (row,) = inbox_tests.lines()
        assert "\n" not in row["text"]

    def test_a_long_report_is_cut_between_rows_and_says_where_the_rest_is(
        self, reports: list[Any]
    ) -> None:
        inbox.turn_ended(
            USER,
            inbox_tests.conversation(),
            "watch",
            "[Watch] Chain",
            paused=True,
            answer=QUOTES * 3,
        )

        (sent,) = reports
        *answer, cut, waits = sent.text.split("\n\n")
        assert (cut, waits) == (inbox.REPORT_CUT, inbox.WAITS)
        assert len("\n\n".join(answer)) <= inbox.PREVIEW_CHARS
        assert answer[:3] == QUOTES_ON_TELEGRAM.split("\n\n")[:3]

    def test_the_alert_shows_a_laid_out_answer_under_its_label(self) -> None:
        report = {
            "bot": "Funds desk",
            "kind": "result",
            "origin": "routine",
            "subject": "Funds",
            "text": FUNDS_ON_TELEGRAM,
        }

        message = build_message(BOT_REPORT, report, {}, now=AT)

        assert WhatsAppAlertService.render(message) == (
            "*Bot Report*\nBot: Funds desk\nFrom: Routine\nAsked: Funds\nAnswer:\n"
            f"{FUNDS_ON_TELEGRAM}\nTime: 15:45:00"
        )
        assert "\nAnswer:\nYour live account funds:\n\nAmount (₹)\nAvailable cash: 524.29\n" in (
            render_report(message)
        )
