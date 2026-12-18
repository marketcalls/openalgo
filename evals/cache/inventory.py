"""The committed cache inventory, and the checks that keep it true to the code.

``evals/cache/inventory.json`` classifies every cache :mod:`evals.cache.scan`
finds. An entry's ``id`` is a scan id, or a glob over scan ids for one shape
repeated across broker plugins; an exact id wins over a glob, and in a glob
entry ``{path}`` stands for the matched cache's own file.

A ``cache`` entry states:

- ``owner`` and ``holds`` (one of :data:`HOLDS`);
- ``ttl_s`` and ``maxsize``: a number the source must agree with, a sentence
  for a bound the source cannot state (a closed key space, a session-long
  TTL), or null for none;
- ``lock``: ``intrinsic`` for a cache that locks itself, ``rebind`` for a
  mapping published whole and never changed in place, the expression of the
  lock every use runs under, or null; ``lock_free_gets`` gives the reason a
  single ``.get()`` may run outside that lock;
- ``invalidated_by``: the functions that drop its entries;
- ``writers``: the functions that change what it holds, each of which must
  reach an invalidation of it;
- ``crosses_processes``, and when true ``reached_by``: how a change made in one
  process reaches the copy another process holds.

A function reference is ``path:qualname``, ``:module`` for anything in the
cache's own module, or ``{"by": ..., "via": name}`` when the function drops
another name the cache reads through (a snapshot it rebuilds, or with
``"generation": true`` a generation counter it bumps).
``why_no_invalidation``, ``order_invalidation_exempt`` and ``note`` are
reasons written for people.

Any other role (:data:`ROLES`) needs only the reason it is not a cache.

Every check here is a pure function of the scan, the inventory and the source.
"""

from __future__ import annotations

import ast
import fnmatch
import json
import math
import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from evals.cache.scan import REPO, FoundCache, _Module, evaluate, parse_module

INVENTORY = Path(__file__).resolve().parent / "inventory.json"
ROLES: frozenset[str] = frozenset(
    {"cache", "storage", "registry", "state", "throttle", "table", "locks", "local", "unused"}
)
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
SELF_LOCKING_KINDS: frozenset[str] = frozenset(
    {"LockedTTLCache", "PositionBookCache", "BrokerSymbolCache", "lru_cache", "cache"}
)
MAPPING_KINDS: frozenset[str] = frozenset(
    {"dict", "OrderedDict", "defaultdict", "WeakValueDictionary", "WeakKeyDictionary"}
)
MUTATING_METHODS: frozenset[str] = frozenset(
    {"clear", "pop", "popitem", "update", "setdefault", "move_to_end", "__setitem__"}
)
SAME_MODULE = ":module"
INTRINSIC = "intrinsic"
REBIND = "rebind"
PATH_PLACEHOLDER = "{path}"
CALL_DEPTH = 4
INVALIDATING_CALL = re.compile("invalidat|clear|forget|evict|drop")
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

    @property
    def is_cache(self) -> bool:
        return self.entry is not None and self.entry.role == "cache"


@dataclass
class SourceTree:
    """Modules parsed on first use and kept, so many checks read each file once."""

    root: Path = REPO
    _parsed: dict[str, _Module | None] = field(default_factory=dict)

    def module(self, path: str) -> _Module | None:
        if path not in self._parsed:
            file = self.root / path
            self._parsed[path] = parse_module(file, self.root) if file.is_file() else None
        return self._parsed[path]

    def seed(self, modules: Iterable[_Module]) -> SourceTree:
        for module in modules:
            self._parsed[module.path] = module
        return self

    def dotted(self, name: str) -> str | None:
        """The file of a dotted module name, or None when it is not in the tree."""
        base = name.replace(".", "/")
        for candidate in (f"{base}.py", f"{base}/__init__.py"):
            if (self.root / candidate).is_file():
                return candidate
        return None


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


def duplicate_entries(entries: Sequence[Entry]) -> list[str]:
    ids = [entry.id for entry in entries]
    return sorted({entry_id for entry_id in ids if ids.count(entry_id) > 1})


def shape_problems(entry: Entry) -> list[str]:
    """What an entry is missing for its role."""
    if entry.role not in ROLES:
        return [f"{entry.id}: role {entry.role!r} is not one of {sorted(ROLES)}"]
    if entry.role != "cache":
        if not str(entry.field("why", "")).strip():
            return [f"{entry.id}: a {entry.role} entry says why it is not a cache"]
        return []
    problems = [
        f"{entry.id}: a cache entry states {name}" for name in CACHE_FIELDS if name not in entry.raw
    ]
    if entry.field("holds") not in HOLDS:
        problems.append(f"{entry.id}: holds {entry.field('holds')!r} is not one of {sorted(HOLDS)}")
    for name in ("invalidated_by", "writers", "reached_by"):
        if not isinstance(entry.field(name, []), list):
            problems.append(f"{entry.id}: {name} is a list")
    if entry.field("crosses_processes") and not entry.field("reached_by"):
        problems.append(f"{entry.id}: it crosses processes, so it names what reaches the other")
    if not isinstance(entry.field("crosses_processes"), bool):
        problems.append(f"{entry.id}: crosses_processes is true or false")
    return problems


def _same_number(stated: Any, measured: float | None) -> bool:
    if measured is None or isinstance(stated, str):
        return True
    if stated is None:
        return math.isinf(measured)
    return isinstance(stated, int | float) and float(stated) == measured


def _len_limits(module: _Module, name: str) -> set[float]:
    """The numbers ``len(<name>)`` is compared with anywhere in the module."""
    limits: set[float] = set()
    for node in ast.walk(module.tree):
        if not isinstance(node, ast.Compare):
            continue
        sides = [node.left, *node.comparators]
        if not any(_is_len_of(side, name) for side in sides):
            continue
        for side in sides:
            if not _is_len_of(side, name):
                value = evaluate(side, module.constants)
                if value is not None:
                    limits.add(value)
    return limits


def _is_len_of(node: ast.expr, name: str) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "len"
        and len(node.args) == 1
        and _names(node.args[0], name)
    )


def _mapping_bound_problems(entry: Entry, found: FoundCache, module: _Module | None) -> list[str]:
    stated = entry.field("maxsize")
    if not isinstance(stated, int | float) or module is None:
        return []
    limits = _len_limits(module, found.name)
    if float(stated) in limits:
        return []
    seen = ", ".join(f"{limit:g}" for limit in sorted(limits)) or "none"
    return [
        f"{found.id}: the inventory says maxsize {stated}, but nothing in its module evicts "
        f"by that size (len() limits found: {seen})"
    ]


def fact_problems(pair: Classified, tree: SourceTree | None = None) -> list[str]:
    """Where an entry's bound, TTL or lock disagrees with what the source fixes."""
    entry, found = pair.entry, pair.found
    if entry is None or entry.role != "cache":
        return []
    module = tree.module(found.path) if tree is not None else None
    problems = []
    if found.kind in MAPPING_KINDS:
        problems.extend(_mapping_bound_problems(entry, found, module))
    elif not _same_number(entry.field("maxsize"), found.maxsize_value):
        problems.append(
            f"{found.id}: the inventory says maxsize {entry.field('maxsize')}, "
            f"the source {found.maxsize_value:g}"
        )
    if not _same_number(entry.field("ttl_s"), found.ttl_value):
        problems.append(
            f"{found.id}: the inventory says ttl {entry.field('ttl_s')}, "
            f"the source {found.ttl_value:g}"
        )
    lock = entry.field("lock")
    if lock == INTRINSIC and found.kind not in SELF_LOCKING_KINDS:
        problems.append(f"{found.id}: a {found.kind} has no lock of its own")
    if lock == REBIND and module is not None:
        problems.extend(_rebind_problems(module, found))
    return problems


def _rebind_problems(module: _Module, found: FoundCache) -> list[str]:
    """A mapping published by rebinding is never changed in place."""
    lines = []
    for node in references(module, found):
        parent = module.parents.get(node)
        if isinstance(parent, ast.Attribute) and parent.attr in MUTATING_METHODS:
            lines.append(getattr(node, "lineno", 0))
        if isinstance(parent, ast.Subscript) and isinstance(parent.ctx, ast.Store | ast.Del):
            lines.append(getattr(node, "lineno", 0))
    if lines:
        return [
            f"{found.id}: published by rebinding, yet changed in place on lines {sorted(lines)}"
        ]
    return []


def _ancestors(module: _Module, node: ast.AST) -> Iterator[ast.AST]:
    current = module.parents.get(node)
    while current is not None:
        yield current
        current = module.parents.get(current)


def _under_lock(module: _Module, node: ast.AST, lock: str) -> bool:
    for ancestor in _ancestors(module, node):
        if isinstance(ancestor, ast.With | ast.AsyncWith):
            if any(ast.unparse(item.context_expr) == lock for item in ancestor.items):
                return True
        if isinstance(ancestor, ast.FunctionDef | ast.AsyncFunctionDef):
            if ancestor.name == "__init__" or ancestor.name.endswith("_locked"):
                return True
    return False


def _in_class(module: _Module, node: ast.AST, class_name: str) -> bool:
    return any(
        isinstance(ancestor, ast.ClassDef) and ancestor.name == class_name
        for ancestor in _ancestors(module, node)
    )


def references(module: _Module, found: FoundCache) -> list[ast.AST]:
    """Every use of the cache in its own module, its definition left out.

    A module name is a bare name; an instance cache is ``self.<name>``; a
    class attribute is ``<anything>.<name>`` inside its class or a bare name
    in the class body.
    """
    owner = found.id.split(":", 1)[1].split(".")[0]
    uses: list[ast.AST] = []
    for node in ast.walk(module.tree):
        if found.scope == "instance":
            if (
                isinstance(node, ast.Attribute)
                and node.attr == found.name
                and isinstance(node.value, ast.Name)
                and node.value.id == "self"
                and isinstance(node.ctx, ast.Load)
                and _in_class(module, node, owner)
            ):
                uses.append(node)
        elif found.scope == "class":
            if (
                isinstance(node, ast.Attribute)
                and node.attr == found.name
                and isinstance(node.ctx, ast.Load)
            ) or (
                isinstance(node, ast.Name)
                and node.id == found.name
                and isinstance(node.ctx, ast.Load)
                and isinstance(module.parents.get(node), ast.ClassDef)
            ):
                uses.append(node)
        elif (
            isinstance(node, ast.Name) and node.id == found.name and isinstance(node.ctx, ast.Load)
        ):
            uses.append(node)
    return uses


def _is_len(module: _Module, node: ast.AST) -> bool:
    parent = module.parents.get(node)
    return (
        isinstance(parent, ast.Call)
        and isinstance(parent.func, ast.Name)
        and parent.func.id == "len"
    )


def _is_single_get(module: _Module, node: ast.AST) -> bool:
    parent = module.parents.get(node)
    return (
        isinstance(parent, ast.Attribute)
        and parent.attr == "get"
        and isinstance(module.parents.get(parent), ast.Call)
    )


def unlocked_uses(
    module: _Module, found: FoundCache, lock: str, *, lock_free_gets: bool = False
) -> list[int]:
    """Lines where the cache is used outside ``with <lock>``.

    A ``len()`` read is atomic and allowed, as is a use in ``__init__`` (no
    other thread holds the object yet) or in a function named ``*_locked``,
    which by this codebase's convention runs with the lock held. With
    ``lock_free_gets``, so is a single ``.get()``, for a mapping whose writers
    hold the lock and whose readers tolerate a miss.
    """
    return sorted(
        {
            getattr(node, "lineno", 0)
            for node in references(module, found)
            if not _is_len(module, node)
            and not (lock_free_gets and _is_single_get(module, node))
            and not _under_lock(module, node, lock)
        }
    )


def lock_problems(pair: Classified, tree: SourceTree) -> list[str]:
    """A named lock must cover every use of the cache in its module."""
    entry, found = pair.entry, pair.found
    if entry is None or entry.role != "cache":
        return []
    lock = entry.field("lock")
    if lock in (None, INTRINSIC, REBIND) or not isinstance(lock, str):
        return []
    module = tree.module(found.path)
    if module is None:
        return [f"{found.id}: its module does not parse"]
    lines = unlocked_uses(module, found, lock, lock_free_gets=bool(entry.field("lock_free_gets")))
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


def _names(node: ast.AST | None, name: str) -> bool:
    if isinstance(node, ast.Name):
        return node.id == name
    if isinstance(node, ast.Attribute):
        return node.attr == name
    return False


def _declares_global(function: ast.AST, name: str) -> bool:
    return any(
        isinstance(node, ast.Global | ast.Nonlocal) and name in node.names
        for node in ast.walk(function)
    )


def _touches(function: ast.AST, name: str) -> bool:
    """Whether a function drops entries of ``name`` itself.

    By an invalidating method on it, by handing it to a function whose name
    says it invalidates, by deleting a key, or by rebinding it (a module name
    only under a ``global`` declaration).
    """
    for node in ast.walk(function):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute) and _names(func.value, name):
                if func.attr in INVALIDATING_METHODS:
                    return True
            called = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if any(_names(arg, name) for arg in node.args) and INVALIDATING_CALL.search(
                str(called)
            ):
                return True
        if isinstance(node, ast.Delete) and any(
            isinstance(t, ast.Subscript) and _names(t.value, name) for t in node.targets
        ):
            return True
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Attribute) and target.attr == name:
                    return True
                if (
                    isinstance(target, ast.Name)
                    and target.id == name
                    and _declares_global(function, name)
                ):
                    return True
    return False


def _bumps(function: ast.AST, name: str) -> bool:
    """Whether a function stores into the mapping ``name``: a generation counter's bump."""
    for node in ast.walk(function):
        targets = (
            node.targets
            if isinstance(node, ast.Assign)
            else [node.target]
            if isinstance(node, ast.AugAssign)
            else []
        )
        if any(isinstance(t, ast.Subscript) and _names(t.value, name) for t in targets):
            return True
    return False


def _module_touches(module: _Module, found: FoundCache, name: str) -> bool:
    for node in ast.walk(module.tree):
        if (
            isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
            and node.lineno not in found.lines
        ):
            if _touches(node, name):
                return True
    return False


def _imports(module: _Module) -> dict[str, tuple[str, str | None]]:
    """Every name the module imports: alias -> (dotted module, attribute or None)."""
    package = module.path.rsplit("/", 1)[0].replace("/", ".") if "/" in module.path else ""
    found: dict[str, tuple[str, str | None]] = {}
    for node in ast.walk(module.tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    found[alias.asname] = (alias.name, None)
                else:
                    found[alias.name.split(".")[0]] = (alias.name.split(".")[0], None)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parts = package.split(".") if package else []
                parts = parts[: len(parts) - (node.level - 1)] if node.level > 1 else parts
                base = ".".join([*parts, base] if base else parts)
            for alias in node.names:
                found[alias.asname or alias.name] = (base, alias.name)
    return found


def _enclosing_class(module: _Module, function: ast.AST) -> str | None:
    for ancestor in _ancestors(module, function):
        if isinstance(ancestor, ast.ClassDef):
            return ancestor.name
    return None


def _callees(module: _Module, function: ast.AST, tree: SourceTree) -> Iterator[tuple[str, str]]:
    """(file, qualified name) of each function this one calls that the tree holds."""
    imports = _imports(module)
    owner = _enclosing_class(module, function)
    for node in ast.walk(function):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if isinstance(func, ast.Name):
            if _function(module, func.id) is not None:
                yield module.path, func.id
            elif func.id in imports:
                dotted, attribute = imports[func.id]
                path = tree.dotted(dotted)
                if path is not None and attribute is not None:
                    yield path, attribute
        elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            holder = func.value.id
            if holder in ("self", "cls") and owner is not None:
                yield module.path, f"{owner}.{func.attr}"
            elif holder in imports:
                dotted, attribute = imports[holder]
                target = f"{dotted}.{attribute}" if attribute else dotted
                path = tree.dotted(target)
                if path is not None:
                    yield path, func.attr


def reaches(
    tree: SourceTree,
    spec: str,
    name: str,
    *,
    generation: bool = False,
    depth: int = CALL_DEPTH,
    seen: set[str] | None = None,
) -> bool:
    """Whether the function ``spec`` (``path:qualname``), or one it calls, drops entries of ``name``.

    With ``generation``, ``name`` is a generation counter the cache's readers
    compare against, and a bump of it is the invalidation.
    """
    seen = set() if seen is None else seen
    if spec in seen:
        return False
    seen.add(spec)
    path, _, qualname = spec.partition(":")
    module = tree.module(path)
    function = _function(module, qualname) if module is not None else None
    if module is None or function is None:
        return False
    if _bumps(function, name) if generation else _touches(function, name):
        return True
    if depth <= 0:
        return False
    return any(
        reaches(
            tree,
            f"{callee_path}:{callee}",
            name,
            generation=generation,
            depth=depth - 1,
            seen=seen,
        )
        for callee_path, callee in _callees(module, function, tree)
    )


def calls(
    tree: SourceTree,
    spec: str,
    target: str,
    *,
    depth: int = CALL_DEPTH,
    seen: set[str] | None = None,
) -> bool:
    """Whether the function ``spec``, or one it calls, calls the function ``target``."""
    seen = set() if seen is None else seen
    if spec in seen:
        return False
    seen.add(spec)
    path, _, qualname = spec.partition(":")
    module = tree.module(path)
    function = _function(module, qualname) if module is not None else None
    if module is None or function is None:
        return False
    for callee_path, callee in _callees(module, function, tree):
        callee_spec = f"{callee_path}:{callee}"
        if callee_spec == target:
            return True
        if depth > 0 and calls(tree, callee_spec, target, depth=depth - 1, seen=seen):
            return True
    return False


def exists(tree: SourceTree, spec: str) -> bool:
    path, _, qualname = spec.partition(":")
    module = tree.module(path)
    return module is not None and _function(module, qualname) is not None


def _spec(item: Any, found: FoundCache) -> tuple[str, str]:
    """(function spec, name it must drop) of an inventory reference."""
    raw = item["by"] if isinstance(item, dict) else str(item)
    via = item.get("via", found.name) if isinstance(item, dict) else found.name
    return raw.replace(PATH_PLACEHOLDER, found.path), via


def _flag(item: Any, name: str) -> Any:
    return item.get(name) if isinstance(item, dict) else None


def _droppers(tree: SourceTree, pair: Classified, items: Sequence[Any], what: str) -> list[str]:
    found = pair.found
    problems = []
    for item in items:
        spec, via = _spec(item, found)
        if spec == SAME_MODULE:
            module = tree.module(found.path)
            if module is None or not _module_touches(module, found, via):
                problems.append(f"{found.id}: nothing in its module invalidates it")
        elif not exists(tree, spec):
            problems.append(f"{found.id}: {what} {spec} does not exist")
        elif not reaches(tree, spec, via, generation=bool(_flag(item, "generation"))):
            problems.append(f"{found.id}: {what} {spec} does not invalidate {via}")
    return problems


def invalidator_problems(pair: Classified, tree: SourceTree) -> list[str]:
    """Each named invalidator exists and drops entries of this cache, itself or by a call."""
    if not pair.is_cache or pair.entry is None:
        return []
    return _droppers(tree, pair, pair.entry.field("invalidated_by", []) or [], "invalidator")


def writer_problems(pair: Classified, tree: SourceTree) -> list[str]:
    """Each function that changes what the cache holds reaches an invalidation of it."""
    if not pair.is_cache or pair.entry is None:
        return []
    return _droppers(tree, pair, pair.entry.field("writers", []) or [], "writer")


def cross_process_problems(pair: Classified, tree: SourceTree) -> list[str]:
    """A cache another process copies names what reaches that copy, and every writer sends it.

    A ``reached_by`` item is either a handler in the other process that drops
    the copy (checked like an invalidator), with the ``publisher`` every
    writer must call, or ``{"fresh": spec}``: the other process reads the
    source itself where it matters.
    """
    entry, found = pair.entry, pair.found
    if not pair.is_cache or entry is None or not entry.field("crosses_processes"):
        return []
    problems = []
    for item in entry.field("reached_by", []) or []:
        if isinstance(item, dict) and "fresh" in item:
            if not exists(tree, str(item["fresh"])):
                problems.append(f"{found.id}: fresh read {item['fresh']} does not exist")
            continue
        problems.extend(_droppers(tree, pair, [item], "handler"))
        publisher = item.get("publisher") if isinstance(item, dict) else None
        if not publisher:
            continue
        for writer in entry.field("writers", []) or []:
            spec, _ = _spec(writer, found)
            if spec != SAME_MODULE and exists(tree, spec) and not calls(tree, spec, publisher):
                problems.append(
                    f"{found.id}: writer {spec} never publishes ({publisher}), "
                    "so the other process keeps its copy"
                )
    return problems


def guarded_without_invalidation(paired: Sequence[Classified]) -> list[str]:
    """Caches holding auth, mode or permission data that nothing invalidates."""
    return [
        pair.found.id
        for pair in paired
        if pair.is_cache
        and pair.entry is not None
        and pair.entry.field("holds") in GUARDED_HOLDS
        and not pair.entry.field("invalidated_by")
    ]


def account_without_order_invalidation(paired: Sequence[Classified]) -> list[str]:
    """Caches of account data (funds, positions, holdings) with no order path that invalidates them.

    An order path is a ``writers`` entry; an entry exempt by
    ``order_invalidation_exempt`` says why no order can change its value.
    """
    return [
        pair.found.id
        for pair in paired
        if pair.is_cache
        and pair.entry is not None
        and pair.entry.field("holds") == "account"
        and not pair.entry.field("writers")
        and not str(pair.entry.field("order_invalidation_exempt", "")).strip()
    ]


def unbounded(paired: Sequence[Classified]) -> list[str]:
    """Caches with no bound on their size: neither a number nor a closed key space."""
    return [
        pair.found.id
        for pair in paired
        if pair.is_cache and pair.entry is not None and pair.entry.field("maxsize") is None
    ]


def bounded_by_key_space(paired: Sequence[Classified]) -> list[str]:
    """Caches bounded only by a key space the inventory describes in words."""
    return [
        pair.found.id
        for pair in paired
        if pair.is_cache and pair.entry is not None and isinstance(pair.entry.field("maxsize"), str)
    ]


def unlocked(paired: Sequence[Classified]) -> list[str]:
    return [
        pair.found.id
        for pair in paired
        if pair.is_cache and pair.entry is not None and not pair.entry.field("lock")
    ]


def durations(text: str) -> list[float]:
    """Every duration a text states, in seconds: "5-minute", "10 hours", "30s"."""
    return [
        float(amount) * UNIT_SECONDS[unit.lower()[0]] for amount, unit in DURATION.findall(text)
    ]


def documented_ttl_drift(pair: Classified) -> list[str]:
    """Durations the comments at a cache's definition state that differ from its real TTL.

    Also checks the further claims the inventory lists under ``documented``,
    each a place and the words it uses, found by reading the code and docs.
    ``doc_ttl_ignore`` gives the reason a definition comment's durations are
    not about the TTL.
    """
    entry, found = pair.entry, pair.found
    if entry is None or entry.role != "cache":
        return []
    real = found.ttl_value
    if real is None and isinstance(entry.field("ttl_s"), int | float):
        real = float(entry.field("ttl_s"))
    if real is None:
        return []
    drift: list[str] = []
    if not entry.field("doc_ttl_ignore"):
        drift.extend(
            f"{found.id}: the comment says {stated:g} s, the TTL is {real:g} s"
            for stated in durations(found.comment)
            if stated != real
        )
    for claim in entry.field("documented", []) or []:
        drift.extend(
            f"{found.id}: {claim['where']} says {claim['says']!r}, the TTL is {real:g} s"
            for stated in durations(str(claim["says"]))
            if stated != real
        )
    return drift


def documented_claims_present(entries: Sequence[Entry], tree: SourceTree) -> list[str]:
    """Each ``documented`` claim still says what the inventory quotes, where it says it."""
    missing = []
    for entry in entries:
        for claim in entry.field("documented", []) or []:
            where = str(claim["where"]).split(":", 1)[0]
            file = tree.root / where
            if not file.is_file():
                missing.append(f"{entry.id}: {where} does not exist")
                continue
            text = file.read_text(encoding="utf-8", errors="replace")
            if str(claim["says"]) not in text:
                missing.append(f"{entry.id}: {where} no longer says {claim['says']!r}")
    return missing
