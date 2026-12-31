"""Messages sent while a chat's turn runs: the one admission path, the queue rows
it keeps, and an API model's turn taking them in through a real agno run.

Every agent table lives in a scratch SQLite file. The API model is a scripted
agno model (``test_agent_steering.Scripted``): no network, no key. The same
through a fake Claude Code is in ``test/test_agent_follow_ups_engines.py``.
"""

from __future__ import annotations

import base64
import json
import struct
import threading
import time
import zlib
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("agno")

from agent_engines_harness import agent_app, scratch_agent_db, signed_in  # noqa: E402
from agno.agent import Agent  # noqa: E402
from agno.db.in_memory import InMemoryDb  # noqa: E402
from agno.tools import tool  # noqa: E402
from test_agent_steering import Scripted, answers_the_last_message, calls  # noqa: E402

import blueprints.agent as agent_routes  # noqa: E402
from database import agent_db  # noqa: E402
from database.agent_db import ChannelAccount  # noqa: E402
from limiter import limiter  # noqa: E402
from services.agent import channels, chat_bridge, follow_ups, live_turns  # noqa: E402
from services.agent import settings as agent_settings  # noqa: E402
from services.agent import steering as agent_steering  # noqa: E402
from utils import stream_registry  # noqa: E402

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

USER = "follow-up-tests"
API = "/agent/api"
WAIT = 15


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    yield
    cleanup()


def conversation() -> int:
    row, failure = agent_db.create_conversation(USER, surface="chat", title="Following up")
    assert row is not None, failure
    return int(row["id"])


def wait_until(check: Callable[[], bool], seconds: float = WAIT) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.02)
    return check()


def png() -> str:
    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    raw = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00"))
        + chunk(b"IEND", b"")
    )
    return "data:image/png;base64," + base64.b64encode(raw).decode("ascii")


# ---------------------------------------------------------------------------
# The one decision
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("follow_up", "fields", "expected"),
    [
        ("steer", {}, follow_ups.Admission("steer")),
        ("queue", {}, follow_ups.Admission("queue", chose="queue")),
        ("restart", {}, follow_ups.Admission("queue", chose="restart")),
        ("steer", {"can_steer": False}, follow_ups.Admission("queue")),
        ("steer", {"waits_on_person": True}, follow_ups.Admission("queue", held="person")),
        ("steer", {"carries_files": True}, follow_ups.Admission("queue", held="files")),
        ("steer", {"carries_files": True, "steers_files": True}, follow_ups.Admission("steer")),
    ],
)
def test_admission_steers_only_what_the_running_turn_can_take(follow_up, fields, expected):
    base = {
        "can_steer": True,
        "steers_files": False,
        "carries_files": False,
        "waits_on_person": False,
    }
    assert follow_ups.admit(follow_up, **{**base, **fields}) == expected


def test_an_unknown_follow_up_is_refused_and_none_means_the_default():
    assert follow_ups.parse(None, "steer") == "steer"
    assert follow_ups.parse("queue", "steer") == "queue"
    assert follow_ups.parse("later", "steer") is None


def test_steering_is_the_default_until_the_trader_picks_queue(store):
    assert agent_settings.get_follow_up_default(fresh=True) == "steer"
    agent_settings.update({agent_settings.KEY_FOLLOW_UP_DEFAULT: "queue"})
    assert agent_settings.get_follow_up_default(fresh=True) == "queue"


# ---------------------------------------------------------------------------
# The rows
# ---------------------------------------------------------------------------


def queue(chat: int, content: str, options: dict | None = None, **fields: Any) -> dict:
    item, failure = agent_db.queue_message(chat, USER, content, options, **fields)
    assert item is not None, failure
    return item


def contents(chat: int) -> list[str]:
    return [item["content"] for item in agent_db.list_queued(chat)]


def test_messages_queued_close_together_with_the_same_switches_run_as_one_turn(store):
    chat = conversation()
    first = queue(chat, "Also show my positions")
    queue(chat, "And the holdings")
    queue(chat, "No web for this one", {"web_search": False})

    group = agent_db.take_queued_group(chat)

    assert [item["content"] for item in group] == ["Also show my positions", "And the holdings"]
    assert group[0]["id"] == first["id"]
    assert contents(chat) == ["No web for this one"]


def test_a_message_queued_long_after_the_one_before_runs_on_its_own(store):
    chat = conversation()
    first = queue(chat, "Morning")
    later = queue(chat, "Afternoon")
    gap = timedelta(seconds=agent_db.QUEUE_COALESCE_SECONDS + 1)
    first_at = datetime.fromisoformat(first["created_at"]).replace(tzinfo=None)
    agent_db.db_session.query(agent_db.AgQueuedMessage).filter_by(id=later["id"]).update(
        {"created_at": first_at + gap}
    )
    agent_db.db_session.commit()

    assert [item["content"] for item in agent_db.take_queued_group(chat)] == ["Morning"]
    assert [item["content"] for item in agent_db.take_queued_group(chat)] == ["Afternoon"]


def test_a_message_with_files_runs_on_its_own(store):
    chat = conversation()
    queue(chat, "What is on this chart?", {"attachments": [{"name": "a.png", "data": png()}]})
    queue(chat, "And NIFTY?")

    assert [item["content"] for item in agent_db.take_queued_group(chat)] == [
        "What is on this chart?"
    ]
    assert contents(chat) == ["And NIFTY?"]


def test_messages_the_trader_stopped_the_turn_for_go_first_together(store):
    chat = conversation()
    queue(chat, "Waiting already")
    queue(chat, "Start over with NIFTY", held="restart")
    queue(chat, "And BANKNIFTY", held="restart")

    group = agent_db.take_queued_group(chat)

    assert [item["content"] for item in group] == ["Start over with NIFTY", "And BANKNIFTY"]
    assert contents(chat) == ["Waiting already"]


def test_steered_messages_leave_the_queue_only_once_the_turn_takes_them_in(store):
    chat = conversation()
    first, second = queue(chat, "Also positions"), queue(chat, "And holdings")
    marked = agent_db.steer_queued(chat, [first["id"], second["id"]], "group-1")
    assert marked is not None

    assert [item["steering"] for item in agent_db.list_queued(chat)] == [True, True]
    assert agent_db.take_queued_group(chat) == []
    assert agent_db.delete_queued(chat, first["id"]) is False
    assert agent_db.steer_queued(chat, [first["id"]], "group-2") is None

    settled = agent_db.settle_steered(chat, agent_db.steer_text(["Also positions", "And holdings"]))

    assert sorted(settled) == sorted([first["id"], second["id"]])
    assert agent_db.list_queued(chat) == []


def test_a_turn_that_ends_before_taking_them_in_leaves_them_waiting_in_their_place(store):
    chat = conversation()
    first, second = queue(chat, "Steered"), queue(chat, "Waiting")
    agent_db.steer_queued(chat, [first["id"]], "group-1")

    assert agent_db.unsteer_queued(chat) == 1

    assert [(item["content"], item["steering"]) for item in agent_db.list_queued(chat)] == [
        ("Steered", False),
        ("Waiting", False),
    ]
    assert second["id"] > first["id"]


def test_an_app_restart_puts_every_steered_message_back_to_wait(store):
    chat, other = conversation(), conversation()
    agent_db.steer_queued(chat, [queue(chat, "Mid answer")["id"]], "group-1")
    agent_db.steer_queued(other, [queue(other, "Another chat")["id"]], "group-2")

    assert agent_db.unsteer_all_queued() == 2

    assert [item["steering"] for item in agent_db.list_queued(chat)] == [False]
    assert [item["steering"] for item in agent_db.list_queued(other)] == [False]


def test_a_message_steered_into_a_turn_that_runs_now_is_not_put_back(store):
    chat, ended = conversation(), conversation()
    agent_db.steer_queued(chat, [queue(chat, "Mid answer")["id"]], "group-1")
    agent_db.steer_queued(ended, [queue(ended, "Last run")["id"]], "group-2")
    live_turns.begin(chat, USER, keep_unwatched=True)
    try:
        assert agent_db.unsteer_all_queued() == 1
    finally:
        live_turns._reset_for_tests()

    assert [item["steering"] for item in agent_db.list_queued(chat)] == [True]
    assert [item["steering"] for item in agent_db.list_queued(ended)] == [False]


def test_the_chat_list_says_how_many_wait_in_each_chat(store):
    chat, other, empty = conversation(), conversation(), conversation()
    queue(chat, "One")
    queue(chat, "Two")
    queue(other, "Three")

    assert agent_db.queued_counts([chat, other, empty]) == {chat: 2, other: 1}


def test_a_turn_that_ends_beside_a_newer_one_leaves_the_queue_to_it(store, monkeypatch):
    chat = conversation()
    queue(chat, "Waiting")
    sent: list[int] = []
    monkeypatch.setattr(agent_routes, "_drain_queue", lambda chat_id, _user: sent.append(chat_id))
    live_turns._reset_for_tests()
    stopped = live_turns.LiveTurn(chat, USER, keep_unwatched=True)
    stopped.mark_answered()
    newer = live_turns.begin(chat, USER, keep_unwatched=True)

    agent_routes._send_next_queued(stopped)
    assert sent == []

    newer.mark_answered()
    agent_routes._send_next_queued(newer)
    assert sent == [chat]
    live_turns._reset_for_tests()


# ---------------------------------------------------------------------------
# An API model's turn
# ---------------------------------------------------------------------------


class Turn:
    """A default API model whose agent is a real agno agent on a scripted model."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.tool_started = threading.Event()
        self.release = threading.Event()
        self.models: list[Scripted] = []
        self.scripts: list[list[Any]] = []
        started, release = self.tool_started, self.release

        @tool
        def get_funds() -> str:
            """The trader's funds."""
            started.set()
            release.wait(WAIT)
            return "Available cash 50000"

        self.tools = [get_funds]
        monkeypatch.setattr(agent_routes.builder, "build_agent", self._build)

    def script(self, *replies: Any) -> None:
        self.scripts.append(list(replies))

    def _build(self, *_args: Any, **_kwargs: Any) -> Agent:
        model = Scripted(script=self.scripts.pop(0))
        self.models.append(model)
        return Agent(
            model=model,
            tools=self.tools,
            db=InMemoryDb(),
            add_history_to_context=True,
            telemetry=False,
        )


@pytest.fixture
def api_turn(monkeypatch: pytest.MonkeyPatch, store: None) -> Iterator[tuple[Any, Turn]]:
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(agent_routes, "_openalgo_api_key", lambda _username: "oa-test-key")
    stream_registry._reset_for_tests()
    live_turns._reset_for_tests()
    agent_steering._reset_for_tests()
    turn = Turn(monkeypatch)
    created, failure = agent_db.create_model(
        {"provider_kind": "openai", "model_name": "gpt-test", "display_name": "gpt-test"}
    )
    assert created is not None, failure
    assert agent_db.record_model_test(created["id"], True) == (True, None)
    assert agent_db.set_default_model(created["id"]) == (True, None)
    yield signed_in(agent_app(), USER), turn
    turn.release.set()
    live_turns._reset_for_tests()
    stream_registry._reset_for_tests()
    agent_steering._reset_for_tests()


def frames_of(text: str) -> list[dict[str, Any]]:
    return [
        json.loads(line[len("data: ") :]) for line in text.splitlines() if line.startswith("data: ")
    ]


def start(client: Any, chat: int, message: str) -> Any:
    response = client.post(
        f"{API}/chat/stream", json={"message": message, "conversation_id": chat}, buffered=False
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    return response


def stored(chat: int) -> list[tuple[str, str]]:
    return [(row["role"], row["content"]) for row in agent_db.list_messages(chat)]


def follow_up(client: Any, chat: int, message: str, choice: str, **fields: Any) -> dict:
    response = client.post(
        f"{API}/conversations/{chat}/queue",
        json={"message": message, "follow_up": choice, **fields},
    )
    assert response.status_code == 201, response.get_data(as_text=True)
    return response.get_json()


def ended(chat: int) -> bool:
    return not live_turns.busy(chat, USER)


def test_an_api_model_takes_two_messages_sent_during_a_tool_call_and_answers_them(api_turn):
    client, turn = api_turn
    turn.script(calls("get_funds"), answers_the_last_message)
    chat = conversation()
    response = start(client, chat, "What are my funds?")
    assert turn.tool_started.wait(WAIT)

    first = follow_up(client, chat, "Also show my positions", "steer")
    second = follow_up(client, chat, "And the holdings", "steer")

    assert (first["action"], second["action"]) == ("steer", "steer")
    assert [item["steering"] for item in second["queue"]] == [True, True]
    turn.release.set()
    frames = frames_of(response.get_data(as_text=True))
    response.close()

    steered = [frame["content"] for frame in frames if frame["type"] == "steered"]
    assert steered == ["Also show my positions", "And the holdings"]
    assert [frame["type"] for frame in frames].count("done") == 1
    reply = "Answering: Also show my positions\n\nAnd the holdings"
    assert wait_until(lambda: ended(chat))
    assert stored(chat) == [
        ("user", "What are my funds?"),
        ("assistant", ""),
        ("user", "Also show my positions"),
        ("user", "And the holdings"),
        ("assistant", reply),
    ]
    marked = [row["sent_mid_turn"] for row in agent_db.list_messages(chat)]
    assert marked == [False, False, True, True, False]
    assert agent_db.list_queued(chat) == []


def test_a_second_tab_sending_into_a_running_api_turn_steers_it(api_turn):
    client, turn = api_turn
    turn.script(calls("get_funds"), answers_the_last_message)
    chat = conversation()
    response = start(client, chat, "What are my funds?")
    assert turn.tool_started.wait(WAIT)

    busy = client.post(
        f"{API}/chat/stream", json={"message": "In INR please", "conversation_id": chat}
    )

    assert busy.status_code == 202
    assert busy.get_json()["follow_up"]["action"] == "steer"
    turn.release.set()
    frames = frames_of(response.get_data(as_text=True))
    response.close()
    assert [frame["content"] for frame in frames if frame["type"] == "steered"] == ["In INR please"]
    assert wait_until(lambda: ended(chat))
    assert stored(chat)[-1] == ("assistant", "Answering: In INR please")


def test_a_voice_send_into_a_running_turn_is_refused_never_steered_or_queued(api_turn):
    client, turn = api_turn
    turn.script(calls("get_funds"), answers_the_last_message)
    chat = conversation()
    response = start(client, chat, "What are my funds?")
    assert turn.tool_started.wait(WAIT)

    spoken = client.post(
        f"{API}/chat/stream",
        json={"message": "Buy two lots of NIFTY", "conversation_id": chat, "surface": "voice"},
    )

    assert spoken.status_code == 409, spoken.get_data(as_text=True)
    assert agent_db.list_queued(chat) == []
    turn.release.set()
    frames = frames_of(response.get_data(as_text=True))
    response.close()
    assert "steered" not in [frame["type"] for frame in frames]
    assert wait_until(lambda: ended(chat))
    assert [content for role, content in stored(chat) if role == "user"] == ["What are my funds?"]


def test_a_second_tab_queues_when_the_trader_set_queue_as_the_default(api_turn):
    client, turn = api_turn
    agent_settings.update({agent_settings.KEY_FOLLOW_UP_DEFAULT: "queue"})
    turn.script(calls("get_funds"), answers_the_last_message)
    turn.script(answers_the_last_message)
    chat = conversation()
    response = start(client, chat, "What are my funds?")
    assert turn.tool_started.wait(WAIT)

    busy = client.post(
        f"{API}/chat/stream", json={"message": "Then NIFTY", "conversation_id": chat}
    )

    assert busy.status_code == 202
    assert busy.get_json()["follow_up"]["action"] == "queue"
    turn.release.set()
    frames = frames_of(response.get_data(as_text=True))
    response.close()
    assert "steered" not in [frame["type"] for frame in frames]
    assert wait_until(lambda: stored(chat)[-1] == ("assistant", "Answering: Then NIFTY")), (
        stored(chat),
        agent_db.list_queued(chat),
    )


def test_a_picture_an_api_turn_cannot_take_waits_for_the_next_turn(api_turn):
    client, turn = api_turn
    turn.script(calls("get_funds"), answers_the_last_message)
    turn.script(answers_the_last_message)
    chat = conversation()
    response = start(client, chat, "What are my funds?")
    assert turn.tool_started.wait(WAIT)

    body = follow_up(
        client,
        chat,
        "What is on this chart?",
        "steer",
        attachments=[{"name": "chart.png", "data": png()}],
    )

    assert (body["action"], body["held"]) == ("queue", "files")
    assert [item["held"] for item in body["queue"]] == ["files"]
    turn.release.set()
    frames = frames_of(response.get_data(as_text=True))
    response.close()
    assert "steered" not in [frame["type"] for frame in frames]
    assert wait_until(
        lambda: stored(chat)[-1] == ("assistant", "Answering: What is on this chart?")
    ), (stored(chat), agent_db.list_queued(chat))


def test_stop_and_send_stops_the_turn_and_sends_the_message_next(api_turn):
    client, turn = api_turn
    turn.script(calls("get_funds"), answers_the_last_message)
    turn.script(answers_the_last_message)
    chat = conversation()
    response = start(client, chat, "What are my funds?")
    assert turn.tool_started.wait(WAIT)

    body = follow_up(client, chat, "Forget that, show NIFTY", "restart")

    assert (body["action"], body["held"]) == ("queue", "restart")
    turn.release.set()
    frames = frames_of(response.get_data(as_text=True))
    response.close()
    assert frames[-1] == {"type": "done", "reason": "cancelled"}
    assert wait_until(
        lambda: stored(chat)[-1] == ("assistant", "Answering: Forget that, show NIFTY")
    )
    assert [content for role, content in stored(chat) if role == "user"] == [
        "What are my funds?",
        "Forget that, show NIFTY",
    ]


def test_steer_all_takes_every_waiting_message_in_as_one(api_turn):
    client, turn = api_turn
    turn.script(calls("get_funds"), answers_the_last_message)
    chat = conversation()
    response = start(client, chat, "What are my funds?")
    assert turn.tool_started.wait(WAIT)
    first = follow_up(client, chat, "Positions too", "queue")
    follow_up(client, chat, "And holdings", "queue")

    steered = client.post(
        f"{API}/conversations/{chat}/queue/{first['data']['id']}/steer", json={"all": True}
    )

    assert steered.status_code == 200 and steered.get_json()["steered"] is True
    turn.release.set()
    frames = frames_of(response.get_data(as_text=True))
    response.close()
    assert [frame["content"] for frame in frames if frame["type"] == "steered"] == [
        "Positions too\n\nAnd holdings"
    ]
    assert wait_until(lambda: ended(chat))
    assert agent_db.list_queued(chat) == []


@pytest.mark.parametrize(
    "card",
    [
        'data: {"type": "question", "id": "q-1", "questions": []}\n\n',
        'data: {"type": "confirm", "run_id": "run-1", "requirements": []}\n\n',
    ],
)
def test_a_message_never_answers_the_card_the_turn_left_for_the_trader(api_turn, monkeypatch, card):
    client, _turn = api_turn
    chat = conversation()
    ended_turn = live_turns.LiveTurn(chat, USER, keep_unwatched=True)
    ended_turn.append(card)
    ended_turn.mark_answered()
    monkeypatch.setattr(live_turns, "following", lambda _chat, _user: ended_turn)

    body = follow_up(client, chat, "And my positions?", "steer")

    assert (body["action"], body["started"]) == ("queue", False)
    assert [item["content"] for item in body["queue"]] == ["And my positions?"]
    assert [role for role, _content in stored(chat)] == []


# ---------------------------------------------------------------------------
# Telegram and WhatsApp
# ---------------------------------------------------------------------------


class Said:
    """A chat app's side of the conversation: what the bot said there."""

    def __init__(self) -> None:
        self.lines: list[str] = []

    def say(self, text: str) -> None:
        self.lines.append(text)

    def working(self) -> None:
        return None

    def ask(self, text: str, token: str, can_approve: bool) -> None:
        self.lines.append(text)

    def show(self, media: Any) -> bool:
        return False


def telegram_on() -> dict[str, Any]:
    """The trader's Telegram pairing, switched on, as the channel its waiting words keep."""
    account = ChannelAccount("telegram", "42", "42", "@trader")
    assert channels.pair(account, channels.new_code(USER, "telegram").text).user_id == USER
    return {"kind": "telegram", "external_id": "42", "chat_id": "42", "trading": False}


def test_a_chat_app_message_sent_while_its_turn_runs_waits_and_is_answered_there(
    api_turn, monkeypatch
):
    client, turn = api_turn
    turn.script(calls("get_funds"), answers_the_last_message)
    turn.script(answers_the_last_message)
    app = agent_app()
    said = Said()
    monkeypatch.setattr(chat_bridge._connection, "app", app)
    monkeypatch.setattr(chat_bridge, "messenger_for", lambda _channel: said)
    chat = conversation()
    response = start(client, chat, "What are my funds?")
    assert turn.tool_started.wait(WAIT)
    channel = telegram_on()

    with app.app_context():
        assert agent_routes.queue_channel_message(USER, chat, "And my positions?", channel)

    assert [item["content"] for item in agent_db.list_queued(chat)] == ["And my positions?"]
    turn.release.set()
    response.get_data()
    response.close()
    assert wait_until(lambda: "Answering: And my positions?" in said.lines)
    assert wait_until(lambda: stored(chat)[-1] == ("assistant", "Answering: And my positions?"))


@pytest.mark.parametrize(
    "leave",
    [
        lambda: agent_db.set_channel_enabled(USER, "telegram", False),
        lambda: agent_db.unpair_channel(USER, "telegram"),
    ],
    ids=["switched-off", "unpaired"],
)
def test_a_chat_app_message_that_waited_is_not_answered_there_once_the_app_is_off(
    api_turn, monkeypatch, leave
):
    client, turn = api_turn
    turn.script(calls("get_funds"), answers_the_last_message)
    turn.script(answers_the_last_message)
    app = agent_app()
    said = Said()
    monkeypatch.setattr(chat_bridge._connection, "app", app)
    monkeypatch.setattr(chat_bridge, "messenger_for", lambda _channel: said)
    chat = conversation()
    response = start(client, chat, "What are my funds?")
    assert turn.tool_started.wait(WAIT)
    channel = telegram_on()
    with app.app_context():
        assert agent_routes.queue_channel_message(USER, chat, "And my positions?", channel)

    assert leave() is True
    turn.release.set()
    response.get_data()
    response.close()

    assert wait_until(lambda: stored(chat)[-1] == ("assistant", "Answering: And my positions?"))
    assert said.lines == []


def test_a_chat_app_message_that_waited_runs_as_a_chat_apps_turn(api_turn, monkeypatch):
    client, turn = api_turn
    turn.script(calls("get_funds"), answers_the_last_message)
    turn.script(answers_the_last_message)
    app = agent_app()
    said = Said()
    monkeypatch.setattr(chat_bridge._connection, "app", app)
    monkeypatch.setattr(chat_bridge, "messenger_for", lambda _channel: said)
    started: list[tuple[dict, frozenset[str]]] = []
    start_turn = agent_routes._start_chat_turn

    def noted(ticket: Any, username: str, api_key: str, body: dict, **kwargs: Any) -> Any:
        started.append((dict(body), kwargs.get("switches_off", frozenset())))
        return start_turn(ticket, username, api_key, body, **kwargs)

    monkeypatch.setattr(agent_routes, "_start_chat_turn", noted)
    chat = conversation()
    response = start(client, chat, "What are my funds?")
    assert turn.tool_started.wait(WAIT)
    channel = telegram_on()

    with app.app_context():
        assert agent_routes.queue_channel_message(USER, chat, "And my positions?", channel)
    turn.release.set()
    response.get_data()
    response.close()

    assert wait_until(lambda: "Answering: And my positions?" in said.lines)
    (body, switches_off), *_ = [
        entry for entry in started if entry[0]["message"] != "What are my funds?"
    ]
    assert body[agent_routes.CHAT_APP_FIELD] is True
    assert "channel" not in body
    assert switches_off == frozenset({agent_routes.Switch.CHAT_APP_TRADING.value})


def test_send_all_now_leaves_a_chat_app_s_message_to_a_turn_answered_in_the_app(
    api_turn, monkeypatch
):
    client, turn = api_turn
    turn.script(calls("get_funds"), answers_the_last_message)
    turn.script(answers_the_last_message)
    app = agent_app()
    said = Said()
    monkeypatch.setattr(chat_bridge._connection, "app", app)
    monkeypatch.setattr(chat_bridge, "messenger_for", lambda _channel: said)
    chat = conversation()
    response = start(client, chat, "What are my funds?")
    assert turn.tool_started.wait(WAIT)
    channel = telegram_on()
    with app.app_context():
        assert agent_routes.queue_channel_message(USER, chat, "And my positions?", channel)
    follow_up(client, chat, "In INR please", "queue")
    oldest = agent_db.list_queued(chat)[0]

    sent = client.post(f"{API}/conversations/{chat}/queue/{oldest['id']}/steer", json={"all": True})

    assert sent.status_code == 200, sent.get_data(as_text=True)
    assert sent.get_json()["steered"] is True
    assert [(item["content"], item["steering"]) for item in sent.get_json()["data"]] == [
        ("And my positions?", False),
        ("In INR please", True),
    ]
    turn.release.set()
    frames = frames_of(response.get_data(as_text=True))
    response.close()
    assert [frame["content"] for frame in frames if frame["type"] == "steered"] == ["In INR please"]
    assert wait_until(lambda: "Answering: And my positions?" in said.lines)


CHART_SBIN = {"symbol": "SBIN", "exchange": "NSE", "interval": "5m"}
CHART_INFY = {"symbol": "INFY", "exchange": "NSE", "interval": "5m"}


def panel_chat() -> int:
    row, failure = agent_db.create_conversation(USER, surface="chart", title="Beside the chart")
    assert row is not None, failure
    return int(row["id"])


def start_on_the_chart(client: Any, chat: int, message: str) -> Any:
    response = client.post(
        f"{API}/chat/stream",
        json={
            "message": message,
            "conversation_id": chat,
            "surface": "chart",
            "chart_context": CHART_SBIN,
        },
        buffered=False,
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    return response


def test_a_panel_message_steered_in_brings_the_chart_it_was_sent_beside(api_turn):
    client, turn = api_turn
    turn.script(calls("get_funds"), answers_the_last_message)
    chat = panel_chat()
    response = start_on_the_chart(client, chat, "What are my funds?")
    assert turn.tool_started.wait(WAIT)

    body = follow_up(
        client, chat, "And this one?", "steer", surface="chart", chart_context=CHART_INFY
    )

    assert body["action"] == "steer"
    turn.release.set()
    frames = frames_of(response.get_data(as_text=True))
    response.close()
    assert [frame["content"] for frame in frames if frame["type"] == "steered"] == ["And this one?"]
    role, told = turn.models[0].seen[1][-1]
    assert role == "user" and told.startswith("And this one?\n\nRIGHT NOW\n- ")
    assert "symbol: INFY" in told
    assert wait_until(lambda: ended(chat))
    assert [content for role, content in stored(chat) if role == "user"] == [
        "What are my funds?",
        "And this one?",
    ]


def test_panel_messages_that_waited_beside_different_charts_run_each_beside_its_own(api_turn):
    client, turn = api_turn
    turn.script(calls("get_funds"), answers_the_last_message)
    turn.script(answers_the_last_message)
    turn.script(answers_the_last_message)
    chat = panel_chat()
    response = start_on_the_chart(client, chat, "What are my funds?")
    assert turn.tool_started.wait(WAIT)

    follow_up(client, chat, "And this one?", "queue", surface="chart", chart_context=CHART_SBIN)
    follow_up(client, chat, "With its options", "queue", surface="chart", chart_context=CHART_INFY)

    turn.release.set()
    response.get_data()
    response.close()
    assert wait_until(lambda: len(turn.models) == 3 and ended(chat) and len(stored(chat)) == 6)
    told = [model.seen[0][-1][1] for model in turn.models[1:]]
    assert told[0].startswith("And this one?\n\nRIGHT NOW\n")
    assert "symbol: SBIN" in told[0] and "symbol: INFY" not in told[0]
    assert told[1].startswith("With its options\n\nRIGHT NOW\n")
    assert "symbol: INFY" in told[1] and "symbol: SBIN" not in told[1]


def test_panel_messages_beside_one_chart_run_together_with_its_newest_reading(store):
    chat = conversation()
    queue(chat, "And this one?", {"surface": "chart", "chart_context": {**CHART_SBIN, "ltp": 801}})
    queue(
        chat, "With its options", {"surface": "chart", "chart_context": {**CHART_SBIN, "ltp": 802}}
    )
    queue(chat, "And INFY?", {"surface": "chart", "chart_context": CHART_INFY})

    group = agent_db.take_queued_group(chat)

    assert [item["content"] for item in group] == ["And this one?", "With its options"]
    assert contents(chat) == ["And INFY?"]
