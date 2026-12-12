"""The cache-freshness suite's own pieces check what they claim, and the cache area runs end to end."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FRESHNESS = ROOT / "evals" / "cache" / "cases_freshness.json"


def _cases() -> list[dict]:
    return json.loads(FRESHNESS.read_text(encoding="utf-8"))


class TestDirectStores:
    SOURCE = (
        "cache = {}\n"
        "def read(key):\n"
        "    value = load(key)\n"
        "    cache[key] = value\n"
        "    return value\n"
        "def guarded(key):\n"
        "    return cache.get_or_load(key, lambda: load(key))\n"
        "def other(key):\n"
        "    cache.setdefault(key, 1)\n"
        "def write(key, value):\n"
        "    save(key, value)\n"
        "    cache[key] = value\n"
    )

    def test_a_plain_store_and_a_setdefault_are_found_and_get_or_load_is_not(self):
        from evals.cache.guards import direct_stores

        assert direct_stores(ast.parse(self.SOURCE), "cache", frozenset()) == [4, 9, 12]

    def test_a_store_inside_a_named_writer_is_left_out(self):
        from evals.cache.guards import direct_stores

        assert direct_stores(ast.parse(self.SOURCE), "cache", frozenset({"write"})) == [4, 9]

    def test_a_method_store_on_self_is_found(self):
        from evals.cache.guards import direct_stores

        source = "class A:\n    def read(self, k):\n        self._memo[k] = 1\n"
        assert direct_stores(ast.parse(source), "_memo", frozenset()) == [3]


class TestRolloverClock:
    def test_the_frozen_wall_clock_answers_in_ist_and_is_put_back(self):
        import datetime as dt

        import pytz

        from evals.cache.rollover import frozen_wall_clock

        real = dt.datetime
        with frozen_wall_clock(real(2026, 12, 9, 2, 58)):
            now = dt.datetime.now(pytz.timezone("Asia/Kolkata"))
            assert (now.hour, now.minute) == (2, 58)
            assert dt.datetime.now(pytz.UTC).hour == 21
        assert dt.datetime is real

    def test_a_cache_on_the_fake_clock_expires_by_its_ttl(self):
        from evals.cache.rollover import FakeClock
        from utils.thread_safe_cache import LockedTTLCache

        clock = FakeClock()
        cache = LockedTTLCache(maxsize=4, ttl=300, timer=clock)
        cache["k"] = "v"
        clock.now = 299
        assert cache.get("k") == "v"
        clock.now = 300
        assert cache.get("k") is None


class TestCaseTables:
    def test_every_probe_case_names_a_probe_and_its_cache(self):
        from evals.cache.stale_fill import PROBES

        probes = [case for case in _cases() if case["run"].endswith(":probe")]
        assert sorted(case["probe"] for case in probes) == sorted(PROBES)
        for case in probes:
            assert case["cache"] == PROBES[case["probe"]].cache, case["id"]

    def test_every_event_has_a_case_and_the_silent_list_names_events(self):
        from evals.cache.events import EVENTS

        cases = _cases()
        events = {case["event"] for case in cases if case["run"].endswith(":event")}
        assert events == set(EVENTS)
        (listing,) = [case for case in cases if case["run"].endswith(":publishes")]
        assert set(listing["silent"]) <= set(EVENTS)

    def test_every_case_says_why_and_names_a_check_that_exists(self):
        import importlib

        for case in _cases():
            assert case["why"].strip(), case["id"]
            module, _, function = case["run"].partition(":")
            assert callable(getattr(importlib.import_module(module), function)), case["id"]


@pytest.mark.timeout(900)
def test_the_cache_area_runs_green_apart_from_its_known_failures(tmp_path):
    finished = subprocess.run(
        [
            sys.executable,
            "-m",
            "evals",
            "--area",
            "cache",
            "--profile",
            "ci",
            "--out",
            str(tmp_path),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
    )
    card = json.loads((tmp_path / "scorecard.json").read_text(encoding="utf-8"))
    verdicts = {suite["suite"]: suite["verdict"] for suite in card["suites"]}
    assert finished.returncode == 0, (verdicts, finished.stdout[-3000:])
    assert set(verdicts) == {
        "cache-freshness",
        "cache-inventory",
        "cache-correctness",
        "cache-performance",
    }
