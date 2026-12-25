"""A bot's journal: one IST day of its calls, answers and spend.

Every agent table lives in a scratch SQLite file. No model is called.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
import test_agent_bots as bot_tests

from database import agent_db, settings_db
from services.agent import journal, usage_ledger
from services.agent.safety import audit

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

store = bot_tests.store
routes = bot_tests.routes
USER = bot_tests.USER
OTHER = bot_tests.OTHER

ORDER = {
    "symbol": "NIFTY24DECFUT",
    "exchange": "NFO",
    "action": "BUY",
    "quantity": 50,
    "product": "NRML",
    "price_type": "MARKET",
    "price": 0.0,
}
DAY = date(2026, 12, 4)


class _LiveSetting:
    generation = 0

    def get(self, _key: str, _default: Any = None) -> bool:
        return False


@pytest.fixture(autouse=True)
def live_platform(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings_db, "_settings_cache", _LiveSetting())


def ist(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=journal.DAY_ZONE)


def moved(model: Any, column: Any, row_id: int, moment: datetime) -> None:
    agent_db.db_session.query(model).filter(model.id == row_id).update(
        {column: moment.astimezone(UTC).replace(tzinfo=None)}
    )
    agent_db.db_session.commit()


def result(chat: int | None, moment: datetime, **fields: Any) -> int:
    row_id = audit.record_result(
        fields.pop("tool", "place_order"),
        ok=fields.pop("ok", True),
        args=fields.pop("args", ORDER),
        conversation_id=chat,
        response={"status": "success", "orderid": "2512040001"},
        **fields,
    )
    assert row_id is not None
    moved(agent_db.AgAudit, agent_db.AgAudit.ts, row_id, moment)
    return row_id


def reply(chat: int, moment: datetime, content: str, tools: list | None = None) -> None:
    message, failure = agent_db.add_message(chat, "assistant", content, tools=tools)
    assert message is not None, failure
    moved(agent_db.AgMessage, agent_db.AgMessage.created_at, int(message["id"]), moment)


def spent(chat: int, moment: datetime, kind: str = usage_ledger.TURN, **fields: Any) -> None:
    frame = {"input_tokens": 1200, "output_tokens": 300, "billing": "metered", "cost_usd": 0.02}
    assert usage_ledger.book({**frame, **fields}, kind=kind, conversation_id=chat, source="you")
    row = agent_db.db_session.query(agent_db.AgUsage).order_by(agent_db.AgUsage.id.desc()).first()
    assert row is not None
    moved(agent_db.AgUsage, agent_db.AgUsage.ts, row.id, moment)


def paper_of(row_id: int | None) -> object:
    row = agent_db.db_session.get(agent_db.AgAudit, row_id)
    assert row is not None
    return row.paper


def day_of(bot_id: int | None, day: date = DAY, user: str = USER) -> journal.Day:
    found = journal.read(user, bot_id, day)
    assert found is not None
    return found


@pytest.mark.usefixtures("store")
class TestStamps:
    def test_a_call_keeps_the_trader_and_bot_of_its_chat(self) -> None:
        desk = bot_tests.new_bot()
        chat = bot_tests.conversation(bot_id=desk["id"])

        row_id = audit.record_result("place_order", ok=True, args=ORDER, conversation_id=chat)

        row = agent_db.db_session.get(agent_db.AgAudit, row_id)
        assert row is not None
        assert (row.user_id, row.bot_id) == (USER, desk["id"])

    def test_a_call_says_whether_it_ran_on_paper_and_a_decision_does_not(self) -> None:
        chat = bot_tests.conversation()

        live = audit.record_result("place_order", ok=True, args=ORDER, conversation_id=chat)
        with settings_db.paper_trading():
            paper = audit.record_result("place_order", ok=True, args=ORDER, conversation_id=chat)
            decided = audit.record_decision(
                "place_order", approved=True, args=ORDER, conversation_id=chat
            )

        assert (paper_of(live), paper_of(paper), paper_of(decided)) == (False, True, None)

    def test_a_mode_that_cannot_be_read_leaves_paper_unknown_and_keeps_the_row(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def unreadable() -> bool:
            raise RuntimeError("settings table is locked")

        monkeypatch.setattr(settings_db, "get_analyze_mode", unreadable)

        row_id = audit.record_result(
            "place_order", ok=True, args=ORDER, conversation_id=bot_tests.conversation()
        )

        row = agent_db.db_session.get(agent_db.AgAudit, row_id)
        assert row is not None and row.paper is None

    def test_spend_keeps_the_trader_and_bot_of_its_chat(self) -> None:
        desk = bot_tests.new_bot()

        spent(bot_tests.conversation(bot_id=desk["id"]), ist(DAY, 10))

        row = agent_db.db_session.query(agent_db.AgUsage).one()
        assert (row.user_id, row.bot_id) == (USER, desk["id"])


@pytest.mark.usefixtures("store")
class TestTheDay:
    def test_a_day_holds_its_calls_answers_and_spend_in_order(self) -> None:
        desk = bot_tests.new_bot()
        chat = bot_tests.conversation(bot_id=desk["id"])
        reply(
            chat, ist(DAY, 9, 20), "Bought 50 NIFTY futures.", [{"id": "1", "name": "place_order"}]
        )
        result(chat, ist(DAY, 9, 15))
        spent(chat, ist(DAY, 9, 20))

        found = day_of(desk["id"])

        (call,) = found.calls
        assert (call.tool, call.outcome, call.chat, call.chat_deleted) == (
            "place_order",
            journal.DONE,
            "t",
            False,
        )
        assert call.line == (
            "action=BUY quantity=50 symbol=NIFTY24DECFUT exchange=NFO price_type=MARKET "
            "product=NRML"
        )
        (answer,) = found.replies
        assert (answer.text, answer.tools) == ("Bought 50 NIFTY futures.", ["place_order"])
        (row,) = found.spend
        assert (row.kind, row.calls, row.input_tokens, row.cost_usd) == ("turn", 1, 1200, 0.02)

    def test_the_day_is_the_ist_calendar_day(self) -> None:
        chat = bot_tests.conversation()
        reply(chat, ist(DAY, 0, 5), "Just after midnight in India")
        reply(chat, ist(DAY, 23, 55), "Just before the next one")
        reply(chat, ist(DAY + timedelta(days=1), 0, 5), "The next day")

        found = day_of(None)

        assert [answer.text for answer in found.replies] == [
            "Just after midnight in India",
            "Just before the next one",
        ]

    def test_each_bot_and_trader_sees_only_their_own(self) -> None:
        desk = bot_tests.new_bot()
        other_desk = bot_tests.new_bot(name="Swing desk")
        theirs = bot_tests.new_bot(OTHER)
        for owner, bot_id in (
            (USER, desk["id"]),
            (USER, other_desk["id"]),
            (USER, None),
            (OTHER, theirs["id"]),
        ):
            chat = bot_tests.conversation(owner, bot_id)
            result(chat, ist(DAY, 10))
            reply(chat, ist(DAY, 10), f"{owner} {bot_id}")

        mine = day_of(desk["id"])
        built_in = day_of(None)

        assert [answer.text for answer in mine.replies] == [f"{USER} {desk['id']}"]
        assert [answer.text for answer in built_in.replies] == [f"{USER} None"]
        assert (len(mine.calls), len(built_in.calls)) == (1, 1)
        assert day_of(theirs["id"]).calls == []

    def test_a_deleted_chat_takes_its_answers_and_leaves_its_calls_and_spend(self) -> None:
        desk = bot_tests.new_bot()
        chat = bot_tests.conversation(bot_id=desk["id"])
        result(chat, ist(DAY, 11))
        reply(chat, ist(DAY, 11), "Placed it.")
        spent(chat, ist(DAY, 11))

        assert agent_db.delete_conversation(chat, USER) == (True, None)

        found = day_of(desk["id"])
        (call,) = found.calls
        assert (call.chat, call.chat_deleted) == (None, True)
        assert journal.to_dict(found)["calls"][0]["conversation_id"] is None
        assert found.replies == []
        assert [row.calls for row in found.spend] == [1]

    def test_a_deleted_bot_s_day_moves_to_the_built_in_bot_with_its_chats(self) -> None:
        desk = bot_tests.new_bot()
        chat = bot_tests.conversation(bot_id=desk["id"])
        result(chat, ist(DAY, 11))
        spent(chat, ist(DAY, 11))

        assert agent_db.delete_bot(desk["id"], USER) == (True, None)

        built_in = day_of(None)
        assert (len(built_in.calls), [row.calls for row in built_in.spend]) == (1, [1])
        assert (day_of(desk["id"]).calls, day_of(desk["id"]).spend) == ([], [])

    def test_each_ending_of_a_call_reads_as_what_happened(self) -> None:
        chat = bot_tests.conversation()
        result(chat, ist(DAY, 9))
        result(chat, ist(DAY, 9, 1), ok=False)
        result(chat, ist(DAY, 9, 2), ok=False, risk_verdict="block:max_order_value")
        for minute, approved in ((3, True), (4, False)):
            decided = audit.record_decision(
                "place_order", approved=approved, args=ORDER, conversation_id=chat
            )
            assert decided is not None
            moved(agent_db.AgAudit, agent_db.AgAudit.ts, decided, ist(DAY, 9, minute))

        assert [call.outcome for call in day_of(None).calls] == [
            journal.DONE,
            journal.FAILED,
            journal.BLOCKED,
            journal.APPROVED,
            journal.DECLINED,
        ]

    def test_an_answer_is_one_masked_line_cut_to_its_length(self) -> None:
        chat = bot_tests.conversation()
        key = "sk-" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6"
        reply(chat, ist(DAY, 12), f"Your key is {key}\n\n" + "word " * 100)

        (answer,) = day_of(None).replies

        assert key not in answer.text and "\n" not in answer.text
        assert len(answer.text) == journal.REPLY_CHARS + len(agent_db.ELLIPSIS)

    def test_spend_is_split_by_kind(self) -> None:
        chat = bot_tests.conversation()
        spent(chat, ist(DAY, 9))
        spent(chat, ist(DAY, 10))
        spent(chat, ist(DAY, 11), kind=usage_ledger.COMPACTION, cost_usd=None)

        rows = {row.kind: row for row in day_of(None).spend}

        assert (rows["turn"].calls, rows["turn"].output_tokens) == (2, 600)
        assert (rows["compaction"].calls, rows["compaction"].unpriced) == (1, 1)

    def test_a_long_day_says_there_is_more(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(journal, "ROWS", 2)
        chat = bot_tests.conversation()
        for minute in range(3):
            result(chat, ist(DAY, 13, minute))

        found = day_of(None)

        assert (len(found.calls), found.more_calls) == (2, True)

    def test_today_has_no_next_day(self) -> None:
        today = journal.today()

        assert day_of(None, today).next is None
        assert day_of(None, today - timedelta(days=1)).next == today


class TestTheDayAsked:
    @pytest.mark.parametrize("text", ["2026-13-01", "yesterday", "04-12-2026"])
    def test_a_day_that_is_not_a_date_is_refused(self, text: str) -> None:
        assert journal.parse_day(text) is None

    def test_a_day_after_today_is_refused_and_no_day_is_today(self) -> None:
        assert journal.parse_day((journal.today() + timedelta(days=1)).isoformat()) is None
        assert journal.parse_day(None) == journal.today()


class TestTheRoute:
    def test_a_bot_s_day_is_served(self, routes: Any) -> None:
        desk = bot_tests.new_bot()
        chat = bot_tests.conversation(bot_id=desk["id"])
        result(chat, ist(DAY, 10))

        status, body = bot_tests.call(routes, "get", f"/bots/{desk['id']}/journal?day=2026-12-04")

        assert status == 200
        data = body["data"]
        assert (data["day"], data["previous"], data["next"]) == (
            "2026-12-04",
            "2026-12-03",
            "2026-12-05",
        )
        assert data["calls"][0]["outcome"] == "done"
        assert data["calls"][0]["at"].endswith("+00:00")

    def test_the_built_in_bot_has_a_journal(self, routes: Any) -> None:
        result(bot_tests.conversation(), ist(DAY, 10))

        status, body = bot_tests.call(routes, "get", "/bots/builtin/journal?day=2026-12-04")

        assert status == 200
        assert len(body["data"]["calls"]) == 1

    def test_a_bad_day_is_refused(self, routes: Any) -> None:
        status, _body = bot_tests.call(routes, "get", "/bots/builtin/journal?day=tomorrow")

        assert status == 400

    def test_another_trader_s_bot_is_not_found(self, routes: Any) -> None:
        theirs = bot_tests.new_bot(OTHER)

        status, _body = bot_tests.call(routes, "get", f"/bots/{theirs['id']}/journal")

        assert status == 404
