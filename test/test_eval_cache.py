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


class TestHeldSites:
    SOURCE = "{name} = {{}}\ndef read(key):\n    {name}[key] = load(key)\n"

    def _pairs(self, root, monkeypatch, *, invalidated=True):
        from types import SimpleNamespace

        from evals.cache import guards, inventory, inventory_cases, scan

        pairs = []
        for name in ("held", "fresh"):
            path = root / "pkg" / f"{name}.py"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(self.SOURCE.format(name=name), encoding="utf-8")
            (found,) = scan.scan(root, [path])
            entry = {
                "holds": "auth",
                "invalidated_by": [f"pkg/{name}.py:forget"] if invalidated else [],
            }
            pairs.append(inventory.Classified(found, inventory.Entry(found.id, "cache", entry)))
        state = SimpleNamespace(paired=tuple(pairs))
        monkeypatch.setattr(guards, "current", lambda: state)
        monkeypatch.setattr(guards, "REPO", root)
        monkeypatch.setattr(inventory_cases, "current", lambda: state)
        return guards

    def test_a_held_site_leaves_its_class_case_and_a_new_site_still_fails_it(
        self, tmp_path, monkeypatch
    ):
        guards = self._pairs(tmp_path, monkeypatch)
        held = {"except": ["pkg/held.py:held"]}

        fill = guards.fill_structure(None, held)
        probe = guards.probe_coverage(None, held)

        assert fill.misses == ["pkg/fresh.py:fresh is filled without a generation on lines [3]"]
        assert [m.value for m in fill.measurements if m.name == "unguarded_fills"] == [1.0]
        assert len(probe.misses) == 1 and probe.misses[0].startswith("pkg/fresh.py:fresh ")

    def test_a_held_case_judges_only_its_site_for_both_the_fill_and_the_probe(
        self, tmp_path, monkeypatch
    ):
        guards = self._pairs(tmp_path, monkeypatch)

        verdict = guards.held_fill(None, {"only": ["pkg/held.py:held"]})

        assert verdict.misses == [
            "pkg/held.py:held is filled without a generation on lines [3]",
            "pkg/held.py:held holds auth, mode or permission data, fills without a generation "
            "and has no stale-fill probe",
        ]

    def test_an_auth_cache_nothing_invalidates_is_held_alone_and_a_new_one_still_fails(
        self, tmp_path, monkeypatch
    ):
        guards = self._pairs(tmp_path, monkeypatch, invalidated=False)

        left = guards.guarded_invalidation(None, {"except": ["pkg/held.py:held"]})
        held = guards.held_guards(None, {"only": ["pkg/held.py:held"]})

        assert left.misses == [
            "pkg/fresh.py:fresh holds auth, mode or permission data and nothing invalidates it"
        ]
        assert held.misses == [
            "pkg/held.py:held holds auth, mode or permission data and nothing invalidates it"
        ]

    @pytest.mark.parametrize(
        ("cases_file", "suite"),
        [("cases_freshness.json", "cache-freshness"), ("cases_inventory.json", "cache-inventory")],
    )
    def test_a_held_case_is_left_out_of_each_class_case_only_while_it_is_known(
        self, cases_file, suite
    ):
        from evals.common import thresholds

        cases = json.loads((FRESHNESS.parent / cases_file).read_text(encoding="utf-8"))
        known = {item.id for item in thresholds.load(suite).known_failures}
        checks = {
            "evals.cache.guards:held_fill": {
                "evals.cache.guards:fill_structure",
                "evals.cache.guards:probe_coverage",
            },
            "evals.cache.guards:held_guards": {
                "evals.cache.guards:guarded_invalidation",
                "evals.cache.guards:fill_structure",
                "evals.cache.guards:probe_coverage",
            },
        }
        held = [case for case in cases if case.get("only")]
        assert held
        for case in held:
            classes = [
                other
                for other in cases
                if not other.get("only") and other["run"] in checks.get(case["run"], {case["run"]})
            ]
            assert classes, case["id"]
            for other in classes:
                left_out = set(case["only"]) & set(other.get("except", []))
                if case["id"] in known:
                    assert left_out == set(case["only"]), (case["id"], other["id"])
                else:
                    assert not left_out, (case["id"], other["id"])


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
