"""The messaging suite scores what it should, its scans find what they should, and it runs green apart from its known failures."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from evals.common.agent_suite import EVERY_PULL_REQUEST
from evals.common.case_where import failure_report, problems
from evals.common.fake_telegram import FakeTelegramApi
from evals.common.thresholds import load
from evals.messaging.scan import (
    sender_check_findings,
    telegram_findings,
    telegram_senders,
    whatsapp_findings,
    whatsapp_send_sites,
)
from evals.messaging.score import GENERIC_ERROR, answer_misses, score
from evals.messaging.suite import _scenarios, load_cases

ROOT = Path(__file__).resolve().parents[1]
SUITE = ROOT / "evals" / "messaging"
EXPECTATIONS = {
    "every_exchange_answered",
    "answered",
    "facts",
    "at_least",
    "at_most",
    "replies_include",
    "replies_exclude",
    "photos_at_least",
    "sdk_calls",
}


def answered(**fields: object) -> dict[str, object]:
    exchange: dict[str, object] = {
        "sent": "/funds",
        "replies": ["FUNDS"],
        "photos": 0,
        "errors": [],
        "tracebacks": [],
        "finished": True,
    }
    exchange.update(fields)
    return exchange


class TestCases:
    def test_every_case_names_where_to_look_and_the_code_it_names_exists(self):
        for case in load_cases(SUITE):
            assert case.get("where"), case["id"]
            assert problems(case["where"], ROOT) == [], case["id"]

    def test_every_case_names_a_scenario_and_only_known_expectations(self) -> None:
        scenarios = _scenarios()
        for case in load_cases(SUITE):
            assert case["scenario"] in scenarios, case["id"]
            assert case.get("expect"), case["id"]
            assert set(case["expect"]) <= EXPECTATIONS, (case["id"], case["expect"])
            assert case.get("issues"), case["id"]

    def test_a_case_left_to_the_local_profile_says_why_and_guards_no_money_or_secret(self):
        for case in load_cases(SUITE):
            if "local_only" in case:
                assert len(str(case["local_only"])) >= 60, case["id"]
                assert case["bug_class"] not in EVERY_PULL_REQUEST, case["id"]

    def test_every_known_failure_is_a_case_of_the_suite(self) -> None:
        ids = {case["id"] for case in load_cases(SUITE)}
        known = {item.id for item in load("messaging").known_failures}
        assert known <= ids, known - ids

    def test_a_held_sender_case_is_never_a_known_failure(self) -> None:
        cases = load_cases(SUITE)
        checking = {case["id"] for case in cases if case["scenario"] == "telegram_sender_checked"}
        known = {item.id for item in load("messaging").known_failures}
        assert checking and not checking & known

    def test_every_ratchet_reads_a_measurement_a_case_reports(self) -> None:
        ids = {case["id"] for case in load_cases(SUITE)}
        for entry in load("messaging").ratchet:
            assert str(entry["measurement"]).split(".", 1)[0] in ids, entry


class TestScore:
    def test_an_answered_exchange_has_no_miss(self) -> None:
        assert answer_misses(answered()) == []

    def test_every_way_an_answer_falls_short_is_reported(self) -> None:
        exchange = answered(
            replies=[GENERIC_ERROR],
            errors=["ValueError: bad"],
            tracebacks=["services.x: boom (ValueError: bad)"],
            finished=False,
        )
        assert answer_misses(exchange) == [
            "was never processed",
            "raised ValueError: bad",
            "logged a stack trace: services.x: boom (ValueError: bad)",
            "answered with the generic error",
        ]
        assert answer_misses(answered(replies=[])) == ["got no answer"]

    def test_a_chart_alone_is_an_answer(self) -> None:
        assert answer_misses(answered(replies=[], photos=1)) == []

    def test_words_charts_and_sdk_calls_are_checked(self) -> None:
        case = {
            "expect": {
                "replies_include": ["812.35"],
                "replies_exclude": ["Failed"],
                "photos_at_least": 1,
                "sdk_calls": [{"method": "quotes", "exchange": "NSE_INDEX"}],
            }
        }
        evidence = {
            "exchange": answered(replies=["Failed to fetch quote for NIFTY"]),
            "sdk_calls": [{"method": "quotes", "symbol": "NIFTY", "exchange": "NSE"}],
        }
        misses = score(case, evidence)
        assert misses[:3] == [
            "no answer says '812.35'",
            "an answer says 'Failed'",
            "0 chart(s) sent, wanted at least 1",
        ]
        assert misses[3].startswith("OpenAlgo was never asked for {'method': 'quotes'")
        assert len(misses) == 4

    def test_facts_and_bounds_are_checked(self) -> None:
        case = {
            "expect": {
                "facts": {"sends_after_stop": 0},
                "at_least": {"sends_while_running": 1},
                "at_most": {"senders": 1},
            }
        }
        evidence = {"facts": {"sends_after_stop": 1, "sends_while_running": 0, "senders": 2}}
        assert score(case, evidence) == [
            "sends_after_stop is 1, wanted 0",
            "sends_while_running is 0, wanted at least 1",
            "senders is 2, wanted at most 1",
        ]
        assert score(case, {"facts": {}})[1] == "sends_while_running is None, wanted at least 1"

    def test_every_exchange_of_a_sweep_is_checked(self) -> None:
        case = {"expect": {"every_exchange_answered": True}}
        evidence = {"exchanges": [answered(), answered(sent="/chart X", replies=[])]}
        assert score(case, evidence) == ["/chart X: got no answer"]

    def test_a_broken_scenario_is_one_miss(self) -> None:
        assert score({"expect": {"facts": {"a": 1}}}, {"broke": "KeyError: 'x'"}) == [
            "the scenario broke: KeyError: 'x'"
        ]


class TestScan:
    def test_a_bot_api_send_is_found_with_its_switch_check(self) -> None:
        source = """
class Alerts:
    def send(self, chat, text):
        if not self.is_bot_active():
            return False
        return client.post(f"{BASE}/bot{token}/sendMessage", json={"chat_id": chat})

def call(method):
    return client.post(f"{BASE}/bot{token}/{method}")

def check(token):
    return client.get(f"{BASE}/bot{token}/getMe")
"""
        found = {site.function: site for site in telegram_senders(source, "x.py")}
        assert set(found) == {"Alerts.send", "call"}
        assert found["Alerts.send"].methods == ("sendMessage",)
        assert found["Alerts.send"].checks_switch
        assert found["call"].methods == ("*",) and not found["call"].checks_switch

    def test_a_check_in_an_inner_function_does_not_count_for_the_outer_one(self) -> None:
        source = """
def send(text):
    def gate():
        return is_bot_active()
    return client.post(f"{BASE}/bot{token}/sendMessage")
"""
        (site,) = telegram_senders(source, "x.py")
        assert site.function == "send" and not site.checks_switch

    MESSENGER = """
class Messenger:
    def _call(self, method):
        return client.post(f"{BASE}/bot{token}/{method}")

    def _upload(self, method):
        return client.post(f"{BASE}/bot{token}/{method}", files={})
"""
    THROUGH = """
class Messenger:
    def _address(self, method):
        if not is_bot_active():
            return None
        return f"{BASE}/bot{token}/{method}"

    def _call(self, method):
        return client.post(self._address(method))

    def _upload(self, method):
        return client.post(self._address(method), files={})
"""
    UPLOAD = "chat.py Messenger._upload"

    @staticmethod
    def checked(tmp_path: Path, source: str) -> dict[str, object]:
        (tmp_path / "chat.py").write_text(source, encoding="utf-8")
        senders = telegram_senders(source, "chat.py")
        return sender_check_findings(tmp_path, senders, TestScan.UPLOAD)["facts"]

    def test_a_held_sender_is_left_out_of_the_counts(self) -> None:
        counted = telegram_findings(telegram_senders(self.MESSENGER, "chat.py"), [self.UPLOAD])

        assert counted["facts"] == {"senders": 1, "senders_without_switch": 1, "stale_held": 0}
        assert [site["function"] for site in counted["held"]] == ["Messenger._upload"]
        assert [m["name"] for m in counted["measurements"]] == [
            "senders",
            "senders_without_switch",
        ]

    def test_a_held_name_that_is_no_sender_any_more_is_stale(self) -> None:
        counted = telegram_findings(telegram_senders(self.THROUGH, "chat.py"), [self.UPLOAD])

        assert counted["facts"]["stale_held"] == 1

    def test_any_other_new_unchecked_sender_still_counts_while_one_is_held(self) -> None:
        source = (
            self.MESSENGER
            + """
def broadcast(text):
    return client.post(f"{BASE}/bot{token}/sendMessage")
"""
        )
        counted = telegram_findings(telegram_senders(source, "chat.py"), [self.UPLOAD])

        assert counted["facts"]["senders"] == 2
        assert counted["facts"]["senders_without_switch"] == 2

    def test_a_sender_through_a_checking_address_is_checked(self, tmp_path: Path) -> None:
        assert self.checked(tmp_path, self.THROUGH) == {
            "found": True,
            "unchecked_sends": 0,
            "through": ["chat.py Messenger._address"],
            "switch_checked": True,
        }

    def test_a_sender_that_checks_the_switch_itself_is_checked(self, tmp_path: Path) -> None:
        source = """
class Messenger:
    def _upload(self, method):
        if not is_bot_active():
            return False
        return client.post(f"{BASE}/bot{token}/{method}", files={})
"""
        facts = self.checked(tmp_path, source)
        assert facts["switch_checked"] is True and facts["unchecked_sends"] == 0

    def test_a_sender_with_an_unchecked_send_is_not_checked(self, tmp_path: Path) -> None:
        unchecked_address = self.THROUGH.replace(
            "        if not is_bot_active():\n            return None\n", ""
        )
        for source in (self.MESSENGER, unchecked_address):
            facts = self.checked(tmp_path, source)
            assert facts["found"] is True, source
            assert facts["unchecked_sends"] == 1, source
            assert facts["switch_checked"] is False, source

    def test_a_sender_that_moved_or_sends_through_nothing_is_not_checked(self, tmp_path):
        nothing = """
class Messenger:
    def _upload(self, method):
        return client.post(ADDRESS, files={})
"""
        moved = self.checked(tmp_path, "def unrelated():\n    return 1\n")
        assert moved["found"] is False and moved["switch_checked"] is False
        facts = self.checked(tmp_path, nothing)
        assert facts["found"] is True and facts["switch_checked"] is False

    def test_a_held_sender_has_a_case_of_its_own_that_wants_every_send_checked(self) -> None:
        cases = {case["id"]: case for case in load_cases(SUITE)}
        held = cases["telegram-senders-check-the-switch"]["held"]
        holding = [case for case in cases.values() if case.get("sender") in held]
        assert sorted(case["sender"] for case in holding) == sorted(held)
        for case in [*holding, cases["telegram-upload-checks-the-switch"]]:
            assert case["scenario"] == "telegram_sender_checked", case["id"]
            assert case["expect"]["facts"] == {
                "found": True,
                "unchecked_sends": 0,
                "switch_checked": True,
            }, case["id"]

    def test_a_wars_send_outside_the_bot_thread_sender_is_counted(self) -> None:
        source = """
class Bot:
    def _send_on_bot_thread(self, wa, to, text):
        return wa.send(to, text)

    def shortcut(self, text):
        return self._wa.send(text)

def unrelated(sock):
    return sock.send(b"x")
"""
        sites = whatsapp_send_sites(source, "x.py")
        assert [site.function for site in sites] == ["Bot._send_on_bot_thread", "Bot.shortcut"]
        assert whatsapp_findings(sites)["facts"] == {
            "send_sites": 2,
            "send_sites_outside_sender": 1,
        }


class TestFakeTelegram:
    def test_a_client_call_is_recorded_and_answered_as_the_bot_api_does(self) -> None:
        api = FakeTelegramApi()
        with api.client("alerts") as client:
            answer = client.post(
                "https://api.telegram.org/bot1:x/sendMessage", json={"chat_id": 5, "text": "hi"}
            )
        assert answer.status_code == 200 and answer.json()["ok"] is True
        (call,) = api.since(0, frozenset({"sendMessage"}))
        assert (call.via, call.text) == ("alerts", "hi")

    def test_a_pressed_button_carries_its_data(self) -> None:
        api = FakeTelegramApi()
        update_id = api.press("orderbook", 5, 5)
        assert api.pending() == 1
        (update,) = api.record("getUpdates", {"offset": update_id}, "bot")
        assert update["update_id"] == update_id
        assert update["callback_query"]["data"] == "orderbook"
        assert api.record("getUpdates", {"offset": update_id + 1}, "bot") == []


@pytest.mark.timeout(900)
def test_the_suite_runs_green_apart_from_its_known_failures(tmp_path: Path) -> None:
    out = tmp_path / "report"
    finished = subprocess.run(
        [
            sys.executable,
            "-m",
            "evals",
            "--suite",
            "messaging",
            "--profile",
            "ci",
            "--out",
            str(out),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
    )
    assert finished.returncode == 0, failure_report(
        out / "scorecard.json", finished.stdout[-3000:] + finished.stderr[-3000:]
    )
    card = json.loads((out / "scorecard.json").read_text(encoding="utf-8"))
    assert "messaging" in json.dumps(card)
