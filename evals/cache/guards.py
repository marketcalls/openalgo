"""The freshness guards over the whole inventory, not one cache at a time.

- Every auth, mode and permission cache has an invalidation path.
- Every cache of data OpenAlgo owns that something invalidates fills only through a generation
  (``get_or_load``, ``fill``, ``auth_db._fill``), so no fill can undo an
  invalidation; a plain ``cache[key] = value`` after a load can.
- Every auth, mode and permission cache that fills directly has a staged
  stale-fill probe, so a new one fails until it is proven.

A case narrows itself with ``only`` and ``except`` as the inventory cases do,
so a held site is judged by a case of its own and its class case keeps
holding for every other cache.
"""

from __future__ import annotations

import ast
import json
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

from evals.cache import inventory
from evals.cache.inventory_cases import current, selected
from evals.cache.runner import Verdict
from evals.cache.scan import REPO, FoundCache, parse_module
from evals.common.context import SuiteContext

CASES = Path(__file__).resolve().parent / "cases_freshness.json"
DIRECT_STORES: frozenset[str] = frozenset({"setdefault", "update", "__setitem__"})
#: What a cache holds when OpenAlgo's own database is its source and a writer changes it.
#: Market data, broker answers and derived values are pushed or recomputed, not loaded
#: against a writer, so the generation rule does not apply to them.
OWNED_HOLDS: frozenset[str] = frozenset(
    {"auth", "mode", "permission", "account", "settings", "symbols", "workflow"}
)


def _names(node: ast.AST | None, name: str) -> bool:
    if isinstance(node, ast.Name):
        return node.id == name
    if isinstance(node, ast.Attribute):
        return node.attr == name
    return False


def _functions(tree: ast.AST, prefix: str = "") -> Iterator[tuple[str, ast.AST]]:
    for node in ast.iter_child_nodes(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            qualname = f"{prefix}{node.name}"
            if not isinstance(node, ast.ClassDef):
                yield qualname, node
            yield from _functions(node, f"{qualname}.")


def direct_stores(tree: ast.AST, name: str, writers: frozenset[str]) -> list[int]:
    """Lines that store into ``name`` without a generation, outside the functions in ``writers``."""
    lines = set()
    for qualname, function in _functions(tree):
        if qualname in writers:
            continue
        for node in ast.walk(function):
            if isinstance(node, ast.Assign | ast.AugAssign):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if isinstance(target, ast.Subscript) and _names(target.value, name):
                        lines.add(node.lineno)
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in DIRECT_STORES
                and _names(node.func.value, name)
            ):
                lines.add(node.lineno)
    return sorted(lines)


def _writers(entry: inventory.Entry, found: FoundCache) -> frozenset[str]:
    own = []
    for item in entry.field("invalidated_by", []) or []:
        spec = item["by"] if isinstance(item, dict) else str(item)
        path, _, qualname = spec.partition(":")
        if path == found.path:
            own.append(qualname)
    return frozenset(own)


def unguarded_fills(pairs: list[inventory.Classified]) -> dict[str, list[int]]:
    """Each invalidated cache that some function fills without a generation, with the lines."""
    found: dict[str, list[int]] = {}
    for pair in pairs:
        entry = pair.entry
        if entry is None or entry.role != "cache" or not entry.field("invalidated_by"):
            continue
        if entry.field("holds") not in OWNED_HOLDS:
            continue
        module = parse_module(REPO / pair.found.path, REPO)
        if module is None:
            continue
        lines = direct_stores(module.tree, pair.found.name, _writers(entry, pair.found))
        if lines:
            found[pair.found.id] = lines
    return found


def _guarded(pairs: list[inventory.Classified]) -> list[inventory.Classified]:
    return [
        pair
        for pair in pairs
        if pair.entry is not None
        and pair.entry.role == "cache"
        and pair.entry.field("holds") in inventory.GUARDED_HOLDS
    ]


def guarded_invalidation(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """Every auth, mode and permission cache in the inventory names what invalidates it."""
    verdict = Verdict()
    paired = selected(current().paired, case)
    guarded = _guarded(paired)
    for cache_id in inventory.guarded_without_invalidation(paired):
        verdict.miss(f"{cache_id} holds auth, mode or permission data and nothing invalidates it")
    verdict.measure("guarded_caches", len(guarded), "caches")
    verdict.evidence = f"{len(guarded)} auth, mode and permission caches checked"
    return verdict


def fill_structure(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """No invalidated cache is filled by a plain store that an in-flight load could make stale."""
    verdict = Verdict()
    found = unguarded_fills(selected(current().paired, case))
    known = dict(case.get("accepted", {}))
    for cache_id, lines in sorted(found.items()):
        if cache_id in known:
            continue
        verdict.miss(f"{cache_id} is filled without a generation on lines {lines}")
    verdict.measure("unguarded_fills", len(set(found) - set(known)), "caches")
    verdict.evidence = "; ".join(f"{key}: {value}" for key, value in sorted(found.items()))
    verdict.payload = {"unguarded": found, "accepted": known}
    return verdict


def probe_coverage(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """Every auth, mode or permission cache filled by a plain store has a staged stale-fill probe."""
    verdict = Verdict()
    paired = selected(current().paired, case)
    cases = json.loads(CASES.read_text(encoding="utf-8"))
    probed = {str(item["cache"]) for item in cases if item.get("probe")}
    plain = unguarded_fills(_guarded(paired))
    accepted = set(case.get("accepted", {}))
    for cache_id in sorted(set(plain) - probed - accepted):
        verdict.miss(
            f"{cache_id} holds auth, mode or permission data, fills without a generation "
            "and has no stale-fill probe"
        )
    verdict.measure("probed_caches", len(probed), "caches")
    verdict.evidence = f"probed: {', '.join(sorted(probed))}"
    return verdict


def held_fill(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """A held site's plain fill and, for auth, mode or permission data, its missing probe."""
    fill = fill_structure(ctx, case)
    probe = probe_coverage(ctx, case)
    return Verdict(
        misses=[*fill.misses, *probe.misses],
        measurements=fill.measurements,
        evidence=fill.evidence,
        payload=fill.payload,
    )


def held_guards(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """A held site judged by every guard: its invalidation, its fill and its probe."""
    verdicts = [
        check(ctx, case) for check in (guarded_invalidation, fill_structure, probe_coverage)
    ]
    return Verdict(
        misses=[miss for verdict in verdicts for miss in verdict.misses],
        measurements=[m for verdict in verdicts for m in verdict.measurements],
        evidence="; ".join(verdict.evidence for verdict in verdicts if verdict.evidence),
    )
