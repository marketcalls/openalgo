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


def _evaluate_binary(
    node: ast.BinOp, constants: Mapping[str, ast.expr], depth: int
) -> float | None:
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


def evaluate(
    node: ast.expr | None, constants: Mapping[str, ast.expr], depth: int = 0
) -> float | None:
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


@dataclass(frozen=True)
class Signature:
    """A cache class's constructor: its parameter names in order and their defaults.

    ``module`` is the module whose constants the defaults are read against.
    """

    params: tuple[str, ...]
    defaults: Mapping[str, ast.expr]
    module: _Module | None = None


#: Caches from libraries, by the parameter order they document.
LIBRARY_SIGNATURES: dict[str, Signature] = {
    "TTLCache": Signature(("maxsize", "ttl", "timer", "getsizeof"), {}),
    "TLRUCache": Signature(("maxsize", "ttu", "timer", "getsizeof"), {}),
    "LRUCache": Signature(("maxsize", "getsizeof"), {}),
    "LFUCache": Signature(("maxsize", "getsizeof"), {}),
    "FIFOCache": Signature(("maxsize", "getsizeof"), {}),
    "RRCache": Signature(("maxsize", "choice", "getsizeof"), {}),
}
MAXSIZE_PARAMS: tuple[str, ...] = ("maxsize", "max_size")
TTL_PARAMS: tuple[str, ...] = ("ttl", "ttl_s", "ttl_seconds")


def class_signatures(modules: Iterable[_Module]) -> dict[str, Signature]:
    """The constructor of every class named ``*Cache`` defined in ``modules``.

    A name defined twice with different parameters is left out: a call to it
    cannot be read without knowing which one it is.
    """
    found: dict[str, Signature] = {}
    clashing: set[str] = set()
    for module in modules:
        for node in ast.walk(module.tree):
            if not isinstance(node, ast.ClassDef) or not node.name.endswith("Cache"):
                continue
            signature = _init_signature(node, module)
            before = found.get(node.name)
            if before is not None and before.params != signature.params:
                clashing.add(node.name)
            found[node.name] = signature
    return {name: sig for name, sig in found.items() if name not in clashing}


def _init_signature(node: ast.ClassDef, module: _Module) -> Signature:
    init = next(
        (
            item
            for item in node.body
            if isinstance(item, ast.FunctionDef) and item.name == "__init__"
        ),
        None,
    )
    if init is None:
        return Signature((), {}, module)
    positional = [*init.args.posonlyargs, *init.args.args][1:]
    params = tuple(arg.arg for arg in positional)
    defaults = dict(
        zip(params[len(params) - len(init.args.defaults) :], init.args.defaults, strict=True)
    )
    for arg, default in zip(init.args.kwonlyargs, init.args.kw_defaults, strict=True):
        params += (arg.arg,)
        if default is not None:
            defaults[arg.arg] = default
    return Signature(params, defaults, module)


def _passed(call: ast.Call, signature: Signature, names: Sequence[str]) -> ast.expr | None:
    """The argument a call gives the first parameter in ``names``, or None."""
    for item in call.keywords:
        if item.arg in names:
            return item.value
    for index, param in enumerate(signature.params):
        if param in names and index < len(call.args):
            return call.args[index]
    return None


def _parameter(
    module: _Module, call: ast.Call, signature: Signature, names: Sequence[str]
) -> tuple[str | None, float | None, bool]:
    """(source text, value, whether the class takes the parameter at all)."""
    if not any(name in signature.params for name in names):
        return None, None, False
    given = _passed(call, signature, names)
    if given is not None:
        return ast.unparse(given), evaluate(given, module.constants), True
    default = next((signature.defaults[n] for n in names if n in signature.defaults), None)
    if default is None:
        return None, None, True
    constants = signature.module.constants if signature.module is not None else {}
    return f"default {ast.unparse(default)}", evaluate(default, constants), True


def _bounds(
    module: _Module, kind: str, value: ast.expr, signatures: Mapping[str, Signature]
) -> tuple[str | None, str | None, float | None, float | None]:
    if not isinstance(value, ast.Call) or not kind.endswith("Cache"):
        return None, None, (math.inf if kind else None), None
    signature = signatures.get(kind) or LIBRARY_SIGNATURES.get(kind)
    if signature is None:
        return None, None, None, None
    maxsize, maxsize_value, _ = _parameter(module, value, signature, MAXSIZE_PARAMS)
    ttl, ttl_value, _ = _parameter(module, value, signature, TTL_PARAMS)
    return maxsize, ttl, maxsize_value, ttl_value


def _from_assignments(module: _Module, signatures: Mapping[str, Signature]) -> Iterator[FoundCache]:
    for statement, target, value in _assignments(module):
        identity = _target_identity(module, statement, target)
        if identity is None:
            continue
        qualname, scope, name = identity
        kind = _wanted(value, scope, name)
        if kind is None:
            continue
        maxsize, ttl, maxsize_value, ttl_value = _bounds(module, kind, value, signatures)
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


def _from_returns(module: _Module, signatures: Mapping[str, Signature]) -> Iterator[FoundCache]:
    for node in ast.walk(module.tree):
        if isinstance(node, ast.Return) and node.value is not None:
            if not _is_cache_constructor(node.value):
                continue
            kind = str(_call_name(node.value))
            scopes = _scope_names(module, node)
            maxsize, ttl, maxsize_value, ttl_value = _bounds(module, kind, node.value, signatures)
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


def _takes_arguments(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    args = function.args
    return bool(args.posonlyargs or args.args or args.kwonlyargs or args.vararg or args.kwarg)


def _decorator_bound(
    decorator: ast.expr, name: str, function: ast.FunctionDef | ast.AsyncFunctionDef
) -> tuple[str | None, float | None]:
    """The most entries a memoising decorator keeps; a function of no arguments keeps one."""
    if name in ("cache", "lru_cache") and not _takes_arguments(function):
        return "no arguments", 1.0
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
            maxsize, maxsize_value = _decorator_bound(decorator, str(name), node)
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


def scan_module(
    module: _Module, signatures: Mapping[str, Signature] | None = None
) -> list[FoundCache]:
    known = class_signatures([module]) if signatures is None else signatures
    return _merge(
        [
            *_from_assignments(module, known),
            *_from_returns(module, known),
            *_from_decorators(module),
        ]
    )


def parse_all(root: Path = REPO, files: Sequence[Path] | None = None) -> list[_Module]:
    """Every runtime module under ``root`` that parses, or the ``files`` given."""
    modules = [
        parse_module(path, root) for path in (files if files is not None else runtime_files(root))
    ]
    return [module for module in modules if module is not None]


def scan_modules(modules: Sequence[_Module]) -> list[FoundCache]:
    """Every cache in ``modules``, by id, each constructor read against their cache classes."""
    signatures = class_signatures(modules)
    return _merge([cache for module in modules for cache in scan_module(module, signatures)])


def scan(root: Path = REPO, files: Sequence[Path] | None = None) -> list[FoundCache]:
    """Every cache under ``root``, by id."""
    return scan_modules(parse_all(root, files))
