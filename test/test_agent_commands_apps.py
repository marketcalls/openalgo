"""A command card in Telegram and WhatsApp: shown whole, Approve once, Always allow, Deny.

The card is a command's ``engine_request`` frame, whichever model kind asked;
the answer it gives is checked at the call the chat app makes, so no turn runs.
"""

from __future__ import annotations

from typing import Any

import pytest
import test_agent_chat_apps as chat_tests
import test_agent_whatsapp_chat as whatsapp_tests
from test_agent_check_backs import wait_until

from services.agent import chat_bridge, telegram_chat, whatsapp_chat
from services.telegram_alert_service import telegram_alert_service

USER = chat_tests.USER
store = chat_tests.store
published = chat_tests.published
bridge = chat_tests.bridge
offers = whatsapp_tests.offers

COMMAND = "git status --short"
CARD: dict[str, Any] = {
    "type": "engine_request",
    "run_id": "engine-run",
    "request_id": "req-cmd",
    "kind": "command",
    "tool": "run_command",
    "server": None,
    "args": {
        "command": COMMAND,
        "folder": "/srv/work",
        "bot": "Ops desk",
        "bot_ref": "builtin",
        "engine": "claude_code",
        "level": "ask",
        "may_save": True,
        "save_refusal": None,
    },
    "summary": "Run this command on this computer, in /srv/work.",
    "missing": [],
    "expires_at": 0,
    "paper": False,
}


class Asked(chat_tests.Messages):
    def __init__(self) -> None:
        super().__init__()
        self.saves: list[bool] = []

    def ask(self, text: str, token: str, can_approve: bool, can_save: bool = False) -> None:
        super().ask(text, token, can_approve, can_save)
        self.saves.append(can_save)


def offered(card: dict[str, Any]) -> tuple[str, str, bool, bool]:
    app = Asked()
    chat_bridge.offer(card, chat_bridge.Turn(USER, 7, False), app)
    ((text, token, can_approve),) = app.asked
    return text, token, can_approve, app.saves[0]


def with_args(**values: Any) -> dict[str, Any]:
    return {**CARD, "args": {**CARD["args"], **values}}


@pytest.fixture
def answered(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    seen: list[tuple[Any, ...]] = []

    def save(run_id: str, request_id: str, *, user_id: str, allow: bool, remember_it: bool) -> None:
        seen.append(("save", run_id, request_id, user_id, allow, remember_it))

    def plain(user_id: str, run_id: str, request_id: str, *, allow: bool) -> None:
        seen.append(("answer", run_id, request_id, user_id, allow))

    monkeypatch.setattr(chat_bridge.command_asking, "answer", save)
    monkeypatch.setattr(chat_bridge.inbox, "answer_engine", plain)
    return seen


@pytest.mark.usefixtures("bridge")
class TestTheCard:
    def test_the_command_is_shown_whole_with_its_folder_and_bot_and_may_be_saved(self) -> None:
        text, _token, can_approve, can_save = offered(CARD)

        assert COMMAND in text and "/srv/work" in text and "Ops desk" in text
        assert (can_approve, can_save) == (True, True)

    def test_a_command_holding_a_key_is_approved_once_only(self) -> None:
        _text, _token, can_approve, can_save = offered(with_args(may_save=False))

        assert (can_approve, can_save) == (True, False)

    def test_a_command_too_long_to_show_is_answered_in_openalgo_only(self) -> None:
        long = "echo " + "x" * (chat_bridge.ARGS_CHARS + 10)

        text, _token, can_approve, can_save = offered(with_args(command=long))

        assert long not in text
        assert (can_approve, can_save) == (False, False)

    def test_always_allow_saves_once_and_a_second_press_has_ended(
        self, answered: list[tuple[Any, ...]]
    ) -> None:
        chat_tests.paired()
        _text, token, _can, _save = offered(CARD)

        first = chat_bridge.decide(chat_tests.link(), token, True, Asked(), remember=True)
        again = chat_bridge.decide(chat_tests.link(), token, True, Asked(), remember=True)

        assert (first, again) == (chat_bridge.SAVED, chat_bridge.ENDED)
        assert answered == [("save", "engine-run", "req-cmd", USER, True, True)]

    def test_always_allow_on_a_card_that_cannot_be_saved_answers_nothing(
        self, answered: list[tuple[Any, ...]]
    ) -> None:
        chat_tests.paired()
        _text, token, _can, _save = offered(with_args(may_save=False))

        said = chat_bridge.decide(chat_tests.link(), token, True, Asked(), remember=True)

        assert said == chat_bridge.ENDED and answered == []

    def test_approve_once_and_deny_answer_without_saving(
        self, answered: list[tuple[Any, ...]]
    ) -> None:
        chat_tests.paired()
        _text, once, _can, _save = offered(CARD)
        _text, denied, _can, _save = offered(CARD)

        chat_bridge.decide(chat_tests.link(), once, True, Asked())
        chat_bridge.decide(chat_tests.link(), denied, False, Asked())

        assert answered == [
            ("answer", "engine-run", "req-cmd", USER, True),
            ("answer", "engine-run", "req-cmd", USER, False),
        ]


class TestTelegram:
    def test_a_savable_command_gets_three_buttons(self, monkeypatch: pytest.MonkeyPatch) -> None:
        posted: list[tuple[str, dict[str, Any]]] = []
        monkeypatch.setattr(telegram_chat, "_bot_token", lambda: "123:abc")
        monkeypatch.setattr(telegram_alert_service, "is_bot_active", lambda: True)
        sender = telegram_chat.TelegramMessenger("42", chat_tests.telegram_api(posted))

        sender.ask("Run git status?", "tok", True, True)
        sender.ask("Run it?", "tik", True, False)

        rows = [payload["reply_markup"]["inline_keyboard"] for _url, payload in posted]
        assert rows == [
            [
                [
                    {"text": "Approve once", "callback_data": "agent:ok:tok"},
                    {"text": "Always allow", "callback_data": "agent:always:tok"},
                    {"text": "Deny", "callback_data": "agent:no:tok"},
                ]
            ],
            [
                [
                    {"text": "Approve", "callback_data": "agent:ok:tik"},
                    {"text": "Deny", "callback_data": "agent:no:tik"},
                ]
            ],
        ]

    def test_always_allow_answers_with_remember(
        self, published: list[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        chat_tests.paired()
        decided: list[tuple[str, bool, bool]] = []

        def decide(
            _link: dict[str, Any],
            token: str,
            approve: bool,
            _sender: Any,
            *,
            remember: bool = False,
        ) -> str:
            decided.append((token, approve, remember))
            return chat_bridge.SAVED

        monkeypatch.setattr(chat_bridge, "decide", decide)

        shown = telegram_chat.button_reply("5550001", "5550001", "agent:always:tok", "Run it?")

        assert shown == f"Run it?\n\n{chat_bridge.SAVED}"
        assert decided == [("tok", True, True)]


@pytest.mark.usefixtures("bridge", "offers")
class TestWhatsApp:
    @pytest.fixture(autouse=True)
    def linked(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(whatsapp_chat, "_pairing", lambda: (USER, whatsapp_tests.PAIRED_AT))

    def test_always_saves_the_command(self, answered: list[tuple[Any, ...]]) -> None:
        whatsapp_tests.turned_on()
        sent: list[str] = []
        chat_bridge.offer(CARD, chat_bridge.Turn(USER, 7, False), whatsapp_tests.messenger(sent))

        whatsapp_chat.on_self_chat(USER, "Always", whatsapp_tests.messenger(sent))

        wait_until(lambda: chat_bridge.SAVED in sent)
        assert sent[0].endswith(whatsapp_chat.REPLY_ANY) and COMMAND in sent[0]
        assert answered == [("save", "engine-run", "req-cmd", USER, True, True)]

    def test_always_on_a_command_that_cannot_be_saved_keeps_the_card(
        self, answered: list[tuple[Any, ...]]
    ) -> None:
        whatsapp_tests.turned_on()
        sent: list[str] = []
        card = with_args(may_save=False)
        chat_bridge.offer(card, chat_bridge.Turn(USER, 7, False), whatsapp_tests.messenger(sent))

        whatsapp_chat.on_self_chat(USER, "always", whatsapp_tests.messenger(sent))
        whatsapp_chat.on_self_chat(USER, "approve", whatsapp_tests.messenger(sent))

        wait_until(lambda: chat_bridge.APPROVED in sent)
        assert sent[0].endswith(whatsapp_chat.REPLY_EITHER)
        assert sent[1] == whatsapp_chat.CANNOT_SAVE
        assert answered == [("answer", "engine-run", "req-cmd", USER, True)]
