"""The committed cache inventory, and the checks that keep it true to the code.

``evals/cache/inventory.json`` classifies every cache :mod:`evals.cache.scan`
finds. An entry's ``id`` is a scan id, or a glob over scan ids for one shape
repeated across broker plugins; an exact id wins over a glob. A ``cache``
entry states its owner, what it holds, its TTL, its bound, its lock, what
invalidates it and whether another process holds a copy. Any other role
(``registry``, ``state``, ``throttle``, ``table``, ``locks``, ``local``) needs
only the reason it is not a cache.

Every check here is a pure function of the scan, the inventory and the source.
"""

from __future__ import annotations

import ast
import fnmatch
import json
import math
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from evals.cache.scan import REPO, FoundCache, _Module, parse_module

INVENTORY = Path(__file__).resolve().parent / "inventory.json"
ROLES: frozenset[str] = frozenset({"cache", "registry", "state", "throttle", "table", "locks", "local"})
HOLDS: frozenset[str] = frozenset(
    {
        "auth",
        "mode",
        "permission",
        "account",
        "market-data",
        "symbols",
        "settings",
        "derived",
        "external",
        "workflow",
        "messaging",
        "analytics",
    }
)
GUARDED_HOLDS: frozenset[str] = frozenset({"auth", "mode", "permission"})
CACHE_FIELDS: tuple[str, ...] = (
    "owner",
    "holds",
    "ttl_s",
    "maxsize",
    "lock",
    "invalidated_by",
    "crosses_processes",
)
INVALIDATING_METHODS: frozenset[str] = frozenset(
    {
        "clear",
        "invalidate",
        "invalidate_where",
        "pop",
        "popitem",
        "cache_clear",
        "clear_cache",
        "_invalidate",
    }
)
SAME_MODULE = ":module"
INTRINSIC = "intrinsic"
DURATION = re.compile(
    r"(\d+(?:\.\d+)?)[\s-]*(seconds?|secs?|s|minutes?|mins?|m|hours?|hrs?|hr|h|days?|d)\b",
    re.IGNORECASE,
)
UNIT_SECONDS: dict[str, float] = {"s": 1, "m": 60, "h": 3600, "d": 86400}


@dataclass(frozen=True)
class Entry:
    """One inventory entry as committed."""

    id: str
    role: str
    raw: Mapping[str, Any]

    @property
    def is_glob(self) -> bool:
        return any(char in self.id for char in "*?[")

    def field(self, name: str, default: Any = None) -> Any:
        return self.raw.get(name, default)


@dataclass(frozen=True)
class Classified:
    """A found cache with the inventory entry that classifies it, or None."""

    found: FoundCache
    entry: Entry | None


def load(path: Path = INVENTORY) -> list[Entry]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [Entry(str(item["id"]), str(item.get("role", "")), item) for item in raw["caches"]]


def classify(found: Sequence[FoundCache], entries: Sequence[Entry]) -> list[Classified]:
    """Each found cache with its entry: the exact id first, then the first matching glob."""
    exact = {entry.id: entry for entry in entries if not entry.is_glob}
    globs = [entry for entry in entries if entry.is_glob]
    paired = []
    for item in found:
        entry = exact.get(item.id) or next(
            (glob for glob in globs if fnmatch.fnmatchcase(item.id, glob.id)), None
        )
        paired.append(Classified(item, entry))
    return paired


def unclassified(paired: Sequence[Classified]) -> list[str]:
    """Scan ids with no inventory entry: a new cache fails until someone classifies it."""
    return [pair.found.id for pair in paired if pair.entry is None]


def stale_entries(found: Sequence[FoundCache], entries: Sequence[Entry]) -> list[str]:
    """Inventory entries that match nothing the scan finds: a cache was removed or renamed."""
    ids = [item.id for item in found]
    stale = []
    for entry in entries:
        if entry.is_glob:
            if not any(fnmatch.fnmatchcase(found_id, entry.id) for found_id in ids):
                stale.append(entry.id)
        elif entry.id not in ids:
            stale.append(entry.id)
    return stale


def shape_problems(entry: Entry) -> list[str]:
    """What an entry is missing for its role."""
    problems = []
    if entry.role not in ROLES:
        return [f"{entry.id}: role {entry.role!r} is not one of {sorted(ROLES)}"]
    if entry.role != "cache":
        if not str(entry.field("why", "")).strip():
            problems.append(f"{entry.id}: a {entry.role} entry says why it is not a cache")
        return problems
    for name in CACHE_FIELDS:
        if name not in entry.raw:
            problems.append(f"{entry.id}: a cache entry states {name}")
    if entry.field("holds") not in HOLDS:
        problems.append(f"{entry.id}: holds {entry.field('holds')!r} is not one of {sorted(HOLDS)}")
    if not isinstance(entry.field("invalidated_by", []), list):
        problems.append(f"{entry.id}: invalidated_by is a list")
    return problems


def _same_number(stated: Any, measured: float | None) -> bool:
    if measured is None or isinstance(stated, str):
        return True
    if stated is None:
        return math.isinf(measured)
    return isinstance(stated, int | float) and float(stated) == measured


def fact_problems(pair: Classified) -> list[str]:
    """Where an entry's bound or TTL disagrees with what the source fixes."""
    entry, found = pair.entry, pair.found
    if entry is None or entry.role != "cache":
        return []
    problems = []
    if not _same_number(entry.field("maxsize"), found.maxsize_value):
        problems.append(
            f"{found.id}: the inventory says maxsize {entry.field('maxsize')}, the source {found.maxsize_value:g}"
        )
    if not _same_number(entry.field("ttl_s"), found.ttl_value):
        problems.append(
            f"{found.id}: the inventory says ttl {entry.field('ttl_s')}, the source {found.ttl_value:g}"
        )
    if entry.field("lock") == INTRINSIC and found.kind in ("TTLCache", "dict", "OrderedDict"):
        problems.append(f"{found.id}: a {found.kind} has no lock of its own")
    return problems


def _ancestors(module: _Module, node: ast.AST) -> Iterable[ast.AST]:
    current = module.parents.get(node)
    while current is not None:
        yield current
        current = module.parents.get(current)


def _under_lock(module: _Module, node: ast.AST, lock: str) -> bool:
    for ancestor in _ancestors(module, node):
        if isinstance(ancestor, ast.With | ast.AsyncWith):
            if any(ast.unparse(item.context_expr) == lock for item in ancestor.items):
                return True
    return False


def references(module: _Module, found: FoundCache) -> list[ast.AST]:
    """Every use of the cache in its own module, its definition left out."""
    uses: list[ast.AST] = []
    for node in ast.walk(module.tree):
        if found.scope == "instance":
            if (
                isinstance(node, ast.Attribute)
                and node.attr == found.name
                and isinstance(node.value, ast.Name)
                and node.value.id == "self"
                and isinstance(node.ctx, ast.Load)
            ):
                uses.append(node)
        elif isinstance(node, ast.Name) and node.id == found.name and isinstance(node.ctx, ast.Load):
            uses.append(node)
    return uses


def _is_len(module: _Module, node: ast.AST) -> bool:
    parent = module.parents.get(node)
    return (
        isinstance(parent, ast.Call)
        and isinstance(parent.func, ast.Name)
        and parent.func.id == "len"
    )


def unlocked_uses(module: _Module, found: FoundCache, lock: str) -> list[int]:
    """Lines where the cache is used outside ``with <lock>``; a ``len()`` read is atomic and allowed."""
    return sorted(
        {
            getattr(node, "lineno", 0)
            for node in references(module, found)
            if not _is_len(module, node) and not _under_lock(module, node, lock)
        }
    )


def lock_problems(pair: Classified, modules: Mapping[str, _Module]) -> list[str]:
    """A named lock must cover every use of the cache in its module."""
    entry, found = pair.entry, pair.found
    if entry is None or entry.role != "cache":
        return []
    lock = entry.field("lock")
    if lock in (None, INTRINSIC) or not isinstance(lock, str):
        return []
    module = modules.get(found.path)
    if module is None:
        return [f"{found.id}: its module does not parse"]
    lines = unlocked_uses(module, found, lock)
    if lines:
        return [f"{found.id}: used outside `with {lock}` on lines {lines}"]
    return []


def _function(module: _Module, qualname: str) -> ast.AST | None:
    parts = qualname.split(".")
    scope: Sequence[ast.stmt] = module.tree.body
    node: ast.AST | None = None
    for part in parts:
        node = next(
            (
                child
                for child in scope
                if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
                and child.name == part
            ),
            None,
        )
        if node is None:
            return None
        scope = getattr(node, "body", [])
    return node


def _touches(function: ast.AST, name: str) -> bool:
    """Whether a function applies an invalidating method to ``name`` or hands it to one."""
    for node in ast.walk(function):
        if isinstance(node, ast.Call):
            func = node.func
            target = func.value if isinstance(func, ast.Attribute) else None
            if _names(target, name) and isinstance(func, ast.Attribute):
                if func.attr in INVALIDATING_METHODS:
                    return True
            called = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if any(_names(arg, name) for arg in node.args) and re.search(
                "invalidat|clear|forget|evict|drop", str(called)
            ):
                return True
        if isinstance(node, ast.Delete) and any(
            isinstance(t, ast.Subscript) and _names(t.value, name) for t in node.targets
        ):
            return True
        if isinstance(node, ast.Assign) and any(_names(t, name) for t in node.targets):
            return True
    return False


def _names(node: ast.AST | None, name: str) -> bool:
    if isinstance(node, ast.Name):
        return node.id == name
    if isinstance(node, ast.Attribute):
        return node.attr == name
    return False


def _module_touches(module: _Module, found: FoundCache) -> bool:
    for node in ast.walk(module.tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.lineno not in found.lines:
            if _touches(node, found.name):
                return True
    return False


def invalidator_problems(
    pair: Classified, modules: Mapping[str, _Module], root: Path = REPO
) -> list[str]:
    """Each named invalidator exists and drops entries of this cache."""
    entry, found = pair.entry, pair.found
    if entry is None or entry.role != "cache":
        return []
    problems = []
    for item in entry.field("invalidated_by", []) or []:
        spec = item["by"] if isinstance(item, dict) else str(item)
        via = item.get("via", found.name) if isinstance(item, dict) else found.name
        if spec == SAME_MODULE:
            module = modules.get(found.path)
            if module is None or not _module_touches(module, found):
                problems.append(f"{found.id}: nothing in its module invalidates it")
            continue
        path, _, qualname = spec.partition(":")
        module = modules.get(path) or parse_module(root / path, root)
        function = _function(module, qualname) if module is not None else None
        if function is None:
            problems.append(f"{found.id}: invalidator {spec} does not exist")
        elif not _touches(function, via):
            problems.append(f"{found.id}: {spec} does not invalidate {via}")
    return problems


def guarded_without_invalidation(paired: Sequence[Classified]) -> list[str]:
    """Caches holding auth, mode or permission data that nothing invalidates."""
    return [
        pair.found.id
        for pair in paired
        if pair.entry is not None
        and pair.entry.role == "cache"
        and pair.entry.field("holds") in GUARDED_HOLDS
        and not pair.entry.field("invalidated_by")
    ]


def account_without_order_invalidation(paired: Sequence[Classified]) -> list[str]:
    """Caches of account data (funds, positions, holdings) that no order path invalidates."""
    return [
        pair.found.id
        for pair in paired
        if pair.entry is not None
        and pair.entry.role == "cache"
        and pair.entry.field("holds") == "account"
        and not pair.entry.field("invalidated_by")
    ]


def unbounded(paired: Sequence[Classified]) -> list[str]:
    return [
        pair.found.id
        for pair in paired
        if pair.entry is not None
        and pair.entry.role == "cache"
        and pair.entry.field("maxsize") is None
    ]


def unlocked(paired: Sequence[Classified]) -> list[str]:
    return [
        pair.found.id
        for pair in paired
        if pair.entry is not None and pair.entry.role == "cache" and not pair.entry.field("lock")
    ]


def durations(text: str) -> list[float]:
    """Every duration a comment states, in seconds: "5-minute", "10 hours", "30s"."""
    found = []
    for amount, unit in DURATION.findall(text):
        key = unit.lower()[0]
        if key == "m" and unit.lower().startswith("ms"):
            continue
        found.append(float(amount) * UNIT_SECONDS[key])
    return found


def documented_ttl_drift(pair: Classified) -> list[str]:
    """Durations the comments at a cache's definition state that differ from its real TTL.

    Also checks the further claims the inventory lists under ``documented``,
    each a place and the words it uses, found by reading the code.
    """
    entry, found = pair.entry, pair.found
    if entry is None or entry.role != "cache" or entry.field("doc_ttl_ignore"):
        return []
    real = found.ttl_value
    if real is None and isinstance(entry.field("ttl_s"), int | float):
        real = float(entry.field("ttl_s"))
    if real is None:
        return []
    drift = [
        f"{found.id}: the comment says {stated:g} s, the TTL is {real:g} s"
        for stated in durations(found.comment)
        if stated != real
    ]
    for claim in entry.field("documented", []) or []:
        for stated in durations(str(claim["says"])):
            if stated != real:
                drift.append(
                    f"{found.id}: {claim['where']} says {claim['says']!r}, the TTL is {real:g} s"
                )
    return drift


def modules_for(found: Sequence[FoundCache], root: Path = REPO) -> dict[str, _Module]:
    paths = sorted({item.path for item in found})
    modules = {}
    for path in paths:
        module = parse_module(root / path, root)
        if module is not None:
            modules[path] = module
    return modules
