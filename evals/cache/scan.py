"""Find every cache in the codebase by reading its source: nothing here imports OpenAlgo.

A cache is found by its shape, not by a list someone keeps:

- a call to a class whose name ends in ``Cache`` (``LockedTTLCache``,
  cachetools' ``TTLCache`` and ``LRUCache``, ``BrokerSymbolCache``), bound to a
  module name, a class attribute, ``self.<name>``, a local name or a return;
- a function decorated with ``functools.lru_cache``, ``functools.cache`` or
  cachetools' ``cached`` and ``cachedmethod``;
- an empty mutable mapping (``{}``, ``dict()``, ``OrderedDict()``,
  ``defaultdict(...)``, a weak dictionary) bound at module or class level,
  whatever its name, since a module-level dict filled at runtime is either a
  cache or a registry and the inventory says which;
- an empty mutable mapping bound to ``self.<name>`` where the name says cache
  or memo.

Every function is pure over source text, so the scan is the same on every
machine and can run before the scratch world exists.
"""

from __future__ import annotations

import ast
import math
import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
EXCLUDED_DIRS: frozenset[str] = frozenset(
    {
        ".claude",
        ".git",
        ".github",
        ".venv",
        "audit",
        "collections",
        "data",
        "db",
        "docs",
        "download",
        "evals",
        "examples",
        "frontend",
        "install",
        "keys",
        "log",
        "node_modules",
        "scripts",
        "strategies",
        "test",
        "third_party",
        "tmp",
        "upgrade",
        "workspace",
        "__pycache__",
    }
)
EXCLUDED_FILES: frozenset[str] = frozenset({"benchmark_api.py"})
CACHE_DECORATORS: frozenset[str] = frozenset({"lru_cache", "cache", "cached", "cachedmethod"})
EMPTY_MAPPINGS: frozenset[str] = frozenset(
    {"dict", "OrderedDict", "defaultdict", "WeakValueDictionary", "WeakKeyDictionary"}
)
CACHE_WORD = re.compile(r"cache|memo", re.IGNORECASE)
ENV_DEFAULT_CALLS: frozenset[str] = frozenset({"getenv", "get", "env_int", "env_float"})


@dataclass(frozen=True)
class FoundCache:
    """One cache as the source defines it.

    ``id`` is ``<path>:<qualified name>``: a module name (``auth_cache``), a
    class or instance attribute (``MarketDataService.market_data_cache``), a
    decorated function (``broker_type``), a local (``build.seen``) or a
    factory's return (``_dedupe()``). ``scope`` says which of those it is.
    ``maxsize`` and ``ttl`` are the source text of the arguments; ``maxsize_value``
    and ``ttl_value`` are their values when the source fixes them, ``inf``
    for no bound.
    """

    id: str
    path: str
    name: str
    lines: tuple[int, ...]
    kind: str
    scope: str
    maxsize: str | None = None
    ttl: str | None = None
    maxsize_value: float | None = None
    ttl_value: float | None = None
    comment: str = ""


@dataclass
class _Module:
    path: str
    tree: ast.Module
    lines: list[str]
    constants: dict[str, ast.expr] = field(default_factory=dict)
    parents: dict[ast.AST, ast.AST] = field(default_factory=dict)


def runtime_files(root: Path = REPO) -> list[Path]:
    """Every Python file the running platform can import, sorted."""
    found = []
    for path in root.rglob("*.py"):
        relative = path.relative_to(root)
        if relative.parts[0] in EXCLUDED_DIRS or "__pycache__" in relative.parts:
            continue
        if len(relative.parts) == 1 and relative.name in EXCLUDED_FILES:
            continue
        found.append(path)
    return sorted(found)


def _call_name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Name):
        return node.id
    return None


def _is_cache_constructor(value: ast.expr) -> bool:
    name = _call_name(value) if isinstance(value, ast.Call) else None
    return bool(name and name.endswith("Cache") and name[0].isupper())


def _is_empty_mapping(value: ast.expr) -> bool:
    if isinstance(value, ast.Dict):
        return not value.keys
    if not isinstance(value, ast.Call) or _call_name(value) not in EMPTY_MAPPINGS:
        return False
    if _call_name(value) == "dict":
        return not value.args and not value.keywords
    return True


def _mapping_kind(value: ast.expr) -> str:
    return "dict" if isinstance(value, ast.Dict) else str(_call_name(value))


def _argument(call: ast.Call, keyword: str, position: int) -> ast.expr | None:
    for item in call.keywords:
        if item.arg == keyword:
            return item.value
    if len(call.args) > position:
        return call.args[position]
    return None


def _module_constants(tree: ast.Module) -> dict[str, ast.expr]:
    constants: dict[str, ast.expr] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name):
                constants[target.id] = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value:
            constants[node.target.id] = node.value
    return constants


def _number(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


def _env_default(node: ast.Call, constants: Mapping[str, ast.expr], depth: int) -> float | None:
    """The default an environment read falls back to: what an install without the key gets."""
    if len(node.args) < 2:
        return None
    default = node.args[1]
    if isinstance(default, ast.Constant) and isinstance(default.value, str):
        return _number(default.value)
    return evaluate(default, constants, depth + 1)


def _evaluate_call(node: ast.Call, constants: Mapping[str, ast.expr], depth: int) -> float | None:
    name = _call_name(node)
    if name in ENV_DEFAULT_CALLS:
        return _env_default(node, constants, depth)
    values = [evaluate(arg, constants, depth + 1) for arg in node.args]
    if name in ("int", "float") and len(node.args) == 1:
        arg = node.args[0]
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            return _number(arg.value)
        return values[0]
    if name in ("max", "min") and values and None not in values:
        numbers = [value for value in values if value is not None]
        return max(numbers) if name == "max" else min(numbers)
    return None


def _evaluate_binary(node: ast.BinOp, constants: Mapping[str, ast.expr], depth: int) -> float | None:
    left = evaluate(node.left, constants, depth + 1)
    right = evaluate(node.right, constants, depth + 1)
    if left is None or right is None:
        return None
    operations = {
        ast.Add: lambda: left + right,
        ast.Sub: lambda: left - right,
        ast.Mult: lambda: left * right,
        ast.Div: lambda: left / right if right else None,
        ast.FloorDiv: lambda: left // right if right else None,
    }
    operation = operations.get(type(node.op))
    return operation() if operation else None


def evaluate(node: ast.expr | None, constants: Mapping[str, ast.expr], depth: int = 0) -> float | None:
    """The number an expression fixes at import, or None when the source does not fix one.

    Follows module constants, arithmetic, ``int``/``float``/``max``/``min``
    and an environment read's default. ``float("inf")`` is ``inf``.
    """
    if node is None or depth > 8:
        return None
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or node.value is None:
            return None
        if isinstance(node.value, int | float):
            return float(node.value)
        if isinstance(node.value, str) and node.value.lower() == "inf":
            return math.inf
        return None
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        inner = evaluate(node.operand, constants, depth + 1)
        return None if inner is None else -inner
    if isinstance(node, ast.BinOp):
        return _evaluate_binary(node, constants, depth)
    if isinstance(node, ast.Name) and node.id in constants:
        return evaluate(constants[node.id], constants, depth + 1)
    if isinstance(node, ast.Call):
        return _evaluate_call(node, constants, depth)
    return None


def _comment_block(lines: Sequence[str], first: int, last: int) -> str:
    """The comment lines directly above a statement and the comments on its own lines."""
    above = []
    index = first - 2
    while index >= 0 and lines[index].strip().startswith("#"):
        above.append(lines[index].strip().lstrip("#").strip())
        index -= 1
    inline = []
    for line in lines[first - 1 : last]:
        if "#" in line:
            inline.append(line.split("#", 1)[1].strip())
    return " ".join([*reversed(above), *inline]).strip()


def _scope_names(module: _Module, node: ast.AST) -> list[ast.AST]:
    chain = []
    current = module.parents.get(node)
    while current is not None and not isinstance(current, ast.Module):
        if isinstance(current, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            chain.append(current)
        current = module.parents.get(current)
    return list(reversed(chain))


def _qualname(scopes: Sequence[ast.AST]) -> str:
    return ".".join(getattr(scope, "name", "?") for scope in scopes)


def _enclosing_class(scopes: Sequence[ast.AST]) -> str | None:
    classes = [scope for scope in scopes if isinstance(scope, ast.ClassDef)]
    return classes[-1].name if classes else None


def _target_identity(
    module: _Module, statement: ast.stmt, target: ast.expr
) -> tuple[str, str, str] | None:
    """(qualified name, scope, bare name) of what an assignment binds, or None."""
    scopes = _scope_names(module, statement)
    innermost = scopes[-1] if scopes else None
    if isinstance(target, ast.Name):
        if innermost is None:
            return target.id, "module", target.id
        if isinstance(innermost, ast.ClassDef):
            return f"{_qualname(scopes)}.{target.id}", "class", target.id
        return f"{_qualname(scopes)}.{target.id}", "local", target.id
    if (
        isinstance(target, ast.Attribute)
        and isinstance(target.value, ast.Name)
        and target.value.id == "self"
    ):
        owner = _enclosing_class(scopes)
        if owner is None:
            return None
        return f"{owner}.{target.attr}", "instance", target.attr
    return None


def _wanted(value: ast.expr, scope: str, name: str) -> str | None:
    """The kind of cache an assigned value makes, or None when it is not one the scan keeps."""
    if _is_cache_constructor(value):
        return str(_call_name(value))
    if not _is_empty_mapping(value):
        return None
    if scope in ("module", "class"):
        return _mapping_kind(value)
    if scope == "instance" and CACHE_WORD.search(name):
        return _mapping_kind(value)
    return None


def _assignments(module: _Module) -> Iterator[tuple[ast.stmt, ast.expr, ast.expr]]:
    for node in ast.walk(module.tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                yield node, target, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            yield node, node.target, node.value


def _bounds(
    module: _Module, kind: str, value: ast.expr
) -> tuple[str | None, str | None, float | None, float | None]:
    if not isinstance(value, ast.Call) or not kind.endswith("Cache"):
        return None, None, (math.inf if kind else None), None
    maxsize = _argument(value, "maxsize", 0)
    ttl = _argument(value, "ttl", 1)
    return (
        ast.unparse(maxsize) if maxsize is not None else None,
        ast.unparse(ttl) if ttl is not None else None,
        evaluate(maxsize, module.constants),
        evaluate(ttl, module.constants),
    )


def _from_assignments(module: _Module) -> Iterator[FoundCache]:
    for statement, target, value in _assignments(module):
        identity = _target_identity(module, statement, target)
        if identity is None:
            continue
        qualname, scope, name = identity
        kind = _wanted(value, scope, name)
        if kind is None:
            continue
        maxsize, ttl, maxsize_value, ttl_value = _bounds(module, kind, value)
        last = getattr(statement, "end_lineno", statement.lineno) or statement.lineno
        yield FoundCache(
            id=f"{module.path}:{qualname}",
            path=module.path,
            name=name,
            lines=(statement.lineno,),
            kind=kind,
            scope=scope,
            maxsize=maxsize,
            ttl=ttl,
            maxsize_value=maxsize_value,
            ttl_value=ttl_value,
            comment=_comment_block(module.lines, statement.lineno, last),
        )


def _from_returns(module: _Module) -> Iterator[FoundCache]:
    for node in ast.walk(module.tree):
        if isinstance(node, ast.Return) and node.value is not None:
            if not _is_cache_constructor(node.value):
                continue
            kind = str(_call_name(node.value))
            scopes = _scope_names(module, node)
            maxsize, ttl, maxsize_value, ttl_value = _bounds(module, kind, node.value)
            yield FoundCache(
                id=f"{module.path}:{_qualname(scopes)}()",
                path=module.path,
                name=_qualname(scopes),
                lines=(node.lineno,),
                kind=kind,
                scope="factory",
                maxsize=maxsize,
                ttl=ttl,
                maxsize_value=maxsize_value,
                ttl_value=ttl_value,
                comment=_comment_block(module.lines, node.lineno, node.lineno),
            )


def _decorator_bound(decorator: ast.expr, name: str) -> tuple[str | None, float | None]:
    if name == "cache":
        return None, math.inf
    if not isinstance(decorator, ast.Call):
        return None, 128.0 if name == "lru_cache" else None
    maxsize = _argument(decorator, "maxsize", 0)
    if maxsize is None:
        return None, 128.0 if name == "lru_cache" else None
    if isinstance(maxsize, ast.Constant) and maxsize.value is None:
        return "None", math.inf
    return ast.unparse(maxsize), evaluate(maxsize, {})


def _from_decorators(module: _Module) -> Iterator[FoundCache]:
    for node in ast.walk(module.tree):
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        for decorator in node.decorator_list:
            name = _call_name(decorator)
            if name not in CACHE_DECORATORS:
                continue
            maxsize, maxsize_value = _decorator_bound(decorator, str(name))
            scopes = [*_scope_names(module, node), node]
            yield FoundCache(
                id=f"{module.path}:{_qualname(scopes)}",
                path=module.path,
                name=node.name,
                lines=(node.lineno,),
                kind=str(name),
                scope="function",
                maxsize=maxsize,
                maxsize_value=maxsize_value,
                comment=_comment_block(module.lines, decorator.lineno, decorator.lineno),
            )


def _parents(tree: ast.Module) -> dict[ast.AST, ast.AST]:
    parents: dict[ast.AST, ast.AST] = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    return parents


def parse_module(path: Path, root: Path = REPO) -> _Module | None:
    """A file's syntax tree with its constants and parent links, or None when it does not parse."""
    text = path.read_text(encoding="utf-8", errors="replace")
    try:
        tree = ast.parse(text, filename=str(path))
    except SyntaxError:
        return None
    return _Module(
        path=path.relative_to(root).as_posix(),
        tree=tree,
        lines=text.splitlines(),
        constants=_module_constants(tree),
        parents=_parents(tree),
    )


def _merge(found: Iterable[FoundCache]) -> list[FoundCache]:
    """One record per id: a name bound twice (a reset method) keeps every line it is bound on."""
    merged: dict[str, FoundCache] = {}
    for item in found:
        before = merged.get(item.id)
        if before is None:
            merged[item.id] = item
            continue
        lines = tuple(sorted({*before.lines, *item.lines}))
        merged[item.id] = FoundCache(**{**before.__dict__, "lines": lines})
    return sorted(merged.values(), key=lambda item: item.id)


def scan_module(module: _Module) -> list[FoundCache]:
    return _merge(
        [*_from_assignments(module), *_from_returns(module), *_from_decorators(module)]
    )


def scan(root: Path = REPO, files: Sequence[Path] | None = None) -> list[FoundCache]:
    """Every cache under ``root``, by id."""
    found: list[FoundCache] = []
    for path in files if files is not None else runtime_files(root):
        module = parse_module(path, root)
        if module is not None:
            found.extend(scan_module(module))
    return _merge(found)
