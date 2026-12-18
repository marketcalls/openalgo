"""The ``cache-inventory`` cases: every cache classified, and the classification true to the code.

Each case is one check of :mod:`evals.cache.inventory` over the whole scan.
A case may narrow itself to some caches (``only``) or leave some out
(``except``), by scan id, so a known bug is one case of its own and the
check keeps holding for every other cache. Writer checks narrow the same way
by writer (``only_writers``, ``except_writers``).
"""

from __future__ import annotations

import functools
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from evals.cache import inventory, scan
from evals.cache.runner import Verdict
from evals.common.context import SuiteContext


@dataclass(frozen=True)
class Inventory:
    """One scan of the tree paired with the committed inventory."""

    found: tuple[scan.FoundCache, ...]
    entries: tuple[inventory.Entry, ...]
    paired: tuple[inventory.Classified, ...]
    tree: inventory.SourceTree
    seconds: float


@functools.cache
def current() -> Inventory:
    """The scan and the inventory, read once per process and shared by every case."""
    started = time.monotonic()
    modules = scan.parse_all()
    found = tuple(scan.scan_modules(modules))
    entries = tuple(inventory.load())
    return Inventory(
        found=found,
        entries=entries,
        paired=tuple(inventory.classify(found, entries)),
        tree=inventory.SourceTree().seed(modules),
        seconds=round(time.monotonic() - started, 2),
    )


def selected(
    paired: Sequence[inventory.Classified], case: Mapping[str, Any]
) -> list[inventory.Classified]:
    """The caches a case covers: its ``only`` ids, else every cache but its ``except`` ids."""
    only = set(case.get("only", []))
    left_out = set(case.get("except", []))
    return [
        pair
        for pair in paired
        if (not only or pair.found.id in only) and pair.found.id not in left_out
    ]


def _writers_narrowed(pair: inventory.Classified, case: Mapping[str, Any]) -> inventory.Classified:
    """The pair with its writers narrowed to the case's ``only_writers`` or ``except_writers``."""
    entry = pair.entry
    if entry is None or not (case.get("only_writers") or case.get("except_writers")):
        return pair
    only = set(case.get("only_writers", []))
    left_out = set(case.get("except_writers", []))
    writers = [
        item
        for item in entry.field("writers", []) or []
        if (not only or _writer_spec(item, pair) in only)
        and _writer_spec(item, pair) not in left_out
    ]
    narrowed = inventory.Entry(entry.id, entry.role, {**entry.raw, "writers": writers})
    return inventory.Classified(pair.found, narrowed)


def _writer_spec(item: Any, pair: inventory.Classified) -> str:
    raw = item["by"] if isinstance(item, dict) else str(item)
    return raw.replace(inventory.PATH_PLACEHOLDER, pair.found.path)


def _verdict(problems: Sequence[str], checked: int, noun: str) -> Verdict:
    verdict = Verdict(
        misses=list(problems)[:40],
        evidence=f"{checked} {noun} checked, {len(problems)} problem(s)",
        payload={"checked": checked, "problems": list(problems)},
    )
    if len(problems) > 40:
        verdict.miss(f"... and {len(problems) - 40} more in the evidence file")
    verdict.measure("problems", len(problems), "count")
    return verdict


def _over_caches(
    case: Mapping[str, Any], check: Callable[[inventory.Classified], list[str]], noun: str
) -> Verdict:
    pairs = [pair for pair in selected(current().paired, case) if pair.is_cache]
    problems = [problem for pair in pairs for problem in check(pair)]
    return _verdict(problems, len(pairs), noun)


def complete(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """Every cache the scan finds is classified, every entry matches one and is well formed."""
    state = current()
    problems = [
        *(
            f"{found_id}: not in evals/cache/inventory.json"
            for found_id in inventory.unclassified(state.paired)
        ),
        *(
            f"{entry_id}: matches no cache the scan finds"
            for entry_id in inventory.stale_entries(state.found, state.entries)
        ),
        *(f"{entry_id}: listed twice" for entry_id in inventory.duplicate_entries(state.entries)),
        *(problem for entry in state.entries for problem in inventory.shape_problems(entry)),
        *inventory.documented_claims_present(state.entries, state.tree),
    ]
    verdict = _verdict(problems, len(state.found), "caches")
    verdict.measure("caches_found", len(state.found), "count")
    verdict.measure("entries", len(state.entries), "count")
    verdict.measure("scan_seconds", state.seconds, "s")
    return verdict


def facts(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """Each stated bound, TTL and lock kind agrees with what the source fixes."""
    tree = current().tree
    return _over_caches(case, lambda pair: inventory.fact_problems(pair, tree), "caches")


def locks(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """Each named lock covers every use of its cache."""
    tree = current().tree
    return _over_caches(case, lambda pair: inventory.lock_problems(pair, tree), "caches")


def invalidators(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """Each named invalidator exists and drops entries of its cache."""
    tree = current().tree
    return _over_caches(case, lambda pair: inventory.invalidator_problems(pair, tree), "caches")


def writers(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """Each function that changes what a cache holds reaches an invalidation of it.

    Account caches are the account case's; this one covers every other cache.
    """
    tree = current().tree

    def check(pair: inventory.Classified) -> list[str]:
        if pair.entry is None or pair.entry.field("holds") == "account":
            return []
        return inventory.writer_problems(_writers_narrowed(pair, case), tree)

    return _over_caches(case, check, "caches")


def cross_process(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """A cache another process copies names what reaches that copy, and every writer sends it."""
    tree = current().tree
    return _over_caches(
        case,
        lambda pair: inventory.cross_process_problems(_writers_narrowed(pair, case), tree),
        "caches",
    )


def account_orders(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """Funds, positions and holdings caches are invalidated by the order paths that change them."""
    state = current()
    pairs = [
        pair
        for pair in selected(state.paired, case)
        if pair.is_cache and pair.entry is not None and pair.entry.field("holds") == "account"
    ]
    problems = [
        f"{found_id}: holds account data, and no order path invalidates it"
        for found_id in inventory.account_without_order_invalidation(pairs)
    ]
    problems.extend(
        problem for pair in pairs for problem in inventory.writer_problems(pair, state.tree)
    )
    verdict = _verdict(problems, len(pairs), "account caches")
    verdict.measure("account_caches", len(pairs), "count")
    return verdict


def documented_ttls(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """Every TTL a comment, a docstring or a document states is the TTL the code sets."""
    return _over_caches(case, inventory.documented_ttl_drift, "caches")


def counts(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """How many caches have no size bound and how many no lock, for the ratchets.

    The case itself passes: the thresholds hold each count at or below its
    baseline until it reaches zero.
    """
    paired = current().paired
    unbounded = inventory.unbounded(paired)
    unlocked = inventory.unlocked(paired)
    verdict = Verdict(
        evidence=f"{len(unbounded)} unbounded, {len(unlocked)} unlocked",
        payload={
            "unbounded": unbounded,
            "unlocked": unlocked,
            "bounded_by_key_space": inventory.bounded_by_key_space(paired),
        },
    )
    verdict.measure("unbounded_caches", len(unbounded), "count")
    verdict.measure("unlocked_caches", len(unlocked), "count")
    verdict.measure(
        "key_space_bounded_caches", len(inventory.bounded_by_key_space(paired)), "count"
    )
    verdict.measure("classified_caches", sum(1 for pair in paired if pair.is_cache), "count")
    return verdict
