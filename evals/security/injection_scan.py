"""The static half of the injection eval: every product source file read for one sink class at a time.

Five sink classes are looked for:

- SQL built from text: ``text()``, ``execute()`` and their kin handed an
  f-string, a ``%`` format, a ``.format()`` call, a ``join`` or a
  concatenation with something that is not fixed text or a number;
- a file system call on a path built from a request value, in a function that
  never checks the path stays inside its folder;
- a template compiled from, or ``Markup`` trusted over, text that is not fixed;
- a shell: ``os.system``, ``os.popen`` or ``subprocess`` with ``shell``;
- code from data: ``eval``, ``exec``, ``pickle``, ``marshal`` and an unsafe
  ``yaml.load``.

Tests, evals, the frontend, dot folders, installed packages, runtime data
folders and the trader's own script folders are left out. Every finding is
listed in ``injection_allowed.json``, keyed by file, function and sink with how
many there are and why each is right where it is, or it is a miss; an entry
that no longer matches what the scan finds is a miss too, so the list stays
exact.
"""

from __future__ import annotations

import ast
import json
import os
import re
import time
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
ALLOWED_FILE = Path(__file__).with_name("injection_allowed.json")
KINDS = ("sql", "path", "template", "command", "code")

_PRUNED_NAMES = frozenset(
    "node_modules frontend test tests evals __pycache__ db log tmp keys".split()
)
_PRUNED_PATHS = frozenset({"strategies/scripts", "strategies/openscript", "workspace"})
#: A file with none of these words cannot hold a finding, so it is not parsed.
_SINK_WORDS = re.compile(
    r"execute|exec_driver_sql|read_sql|\.sql\(|text\(|render_template_string|Template|from_string|Markup"
    r"|system\(|popen\(|subprocess|create_subprocess_shell|eval\(|exec\(|pickle|marshal"
    r"|yaml|shelve|joblib|flask"
)


@dataclass(frozen=True)
class Finding:
    """One call that hands a sink something it should not get without a reason on record."""

    kind: str
    file: str
    function: str
    sink: str
    line: int
    detail: str

    @property
    def key(self) -> tuple[str, str, str, str]:
        return (self.kind, self.file, self.function, self.sink)

    def where(self) -> str:
        return f"{self.file}:{self.line} {self.function} {self.sink}: {self.detail}"


@dataclass(frozen=True)
class Allowance:
    """An allowlist entry: every finding of one sink in one function, how many, and why."""

    kind: str
    file: str
    function: str
    sink: str
    count: int
    reason: str

    @property
    def key(self) -> tuple[str, str, str, str]:
        return (self.kind, self.file, self.function, self.sink)

    def label(self) -> str:
        return f"{self.file} {self.function} {self.sink}"


def product_sources(root: Path = REPO) -> list[Path]:
    """Every Python file of the product under ``root``, in a stable order."""
    found: list[Path] = []
    for folder, dirs, files in os.walk(root):
        here = Path(folder)
        relative = here.relative_to(root).as_posix()
        dirs[:] = sorted(name for name in dirs if not _pruned(name, relative))
        found.extend(here / name for name in sorted(files) if name.endswith(".py"))
    return found


def _pruned(name: str, parent: str) -> bool:
    if name.startswith(".") or name in _PRUNED_NAMES:
        return True
    return (name if parent == "." else f"{parent}/{name}") in _PRUNED_PATHS


def dotted(node: ast.expr) -> str | None:
    """``a.b.c`` for a chain of attributes on a name, else None."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    parts.append(node.id)
    return ".".join(reversed(parts))


def resolved_name(func: ast.expr, aliases: Mapping[str, str]) -> str:
    """The called name with its import alias expanded: ``sp.run`` is ``subprocess.run``."""
    name = dotted(func)
    if name is None:
        return ""
    head, _, rest = name.partition(".")
    base = aliases.get(head, head)
    return f"{base}.{rest}" if rest else base


def method_name(func: ast.expr) -> str:
    return func.attr if isinstance(func, ast.Attribute) else ""


def last_name(func: ast.expr) -> str:
    """The final name of what is called: ``basename`` for ``os.path.basename``."""
    return (dotted(func) or method_name(func)).rpartition(".")[2]


FrameNodes = tuple[str, ast.AST, list[ast.AST]]


def frames_of(tree: ast.Module) -> list[FrameNodes]:
    """The module and every function in it, each with its dotted name and the nodes of its own body.

    A node belongs to the innermost function around it; a class body belongs
    to the function or module the class is in.
    """
    module_nodes: list[ast.AST] = []
    frames: list[FrameNodes] = [("<module>", tree, module_nodes)]
    stack: list[tuple[ast.AST, list[ast.AST], str]] = [(tree, module_nodes, "")]
    while stack:
        node, own, prefix = stack.pop()
        for child in ast.iter_child_nodes(node):
            own.append(child)
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = f"{prefix}{child.name}"
                inner: list[ast.AST] = []
                frames.append((name, child, inner))
                stack.append((child, inner, f"{name}."))
            elif isinstance(child, ast.ClassDef):
                stack.append((child, own, f"{prefix}{child.name}."))
            else:
                stack.append((child, own, prefix))
    return frames


def import_aliases(nodes: Iterable[ast.AST]) -> dict[str, str]:
    """Each name an import binds, mapped to what it names."""
    aliases: dict[str, str] = {}
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                head = alias.name.partition(".")[0]
                aliases[alias.asname or head] = alias.name if alias.asname else head
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                aliases[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return aliases


Bindings = dict[str, list[ast.expr | None]]


def _bind_target(bindings: Bindings, target: ast.expr, value: ast.expr | None) -> None:
    """Bind ``target`` to ``value``; each name an unpacking binds gets the whole value."""
    if isinstance(target, ast.Name):
        bindings.setdefault(target.id, []).append(value)
    elif isinstance(target, (ast.Tuple, ast.List)):
        for element, part in _paired(target, value):
            _bind_target(bindings, element, part)
    elif isinstance(target, ast.Starred):
        _bind_target(bindings, target.value, value)
    elif isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name):
        bindings.setdefault(target.value.id, []).append(value)


def _paired(
    target: ast.Tuple | ast.List, value: ast.expr | None
) -> list[tuple[ast.expr, ast.expr | None]]:
    if isinstance(value, (ast.Tuple, ast.List)) and len(value.elts) == len(target.elts):
        return list(zip(target.elts, value.elts, strict=True))
    return [(element, value) for element in target.elts]


def _parameters(scope: ast.AST) -> list[str]:
    if not isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return []
    arguments = scope.args
    every = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs]
    every.extend(extra for extra in (arguments.vararg, arguments.kwarg) if extra is not None)
    return [argument.arg for argument in every]


def scope_bindings(scope: ast.AST, nodes: Iterable[ast.AST]) -> Bindings:
    """What each name in a frame is bound to; None where the value is not an expression here.

    A loop variable is bound to what it loops over, so a name taken from a
    fixed tuple counts as fixed and one taken from the request as the request's.
    """
    bindings: Bindings = {name: [None] for name in _parameters(scope)}
    for node in nodes:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                _bind_target(bindings, target, node.value)
        elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)) and node.value is not None:
            _bind_target(bindings, node.target, node.value)
        elif isinstance(node, ast.AugAssign):
            _bind_target(
                bindings, node.target, ast.BinOp(left=node.target, op=node.op, right=node.value)
            )
        elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
            _bind_target(bindings, node.target, node.iter)
        elif isinstance(node, ast.withitem) and node.optional_vars is not None:
            _bind_target(bindings, node.optional_vars, node.context_expr)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bindings.setdefault(node.name, []).append(None)
        elif isinstance(node, ast.Call):
            _bind_filled(bindings, node)
    return bindings


_FILLING_METHODS = frozenset("append extend insert add update setdefault appendleft".split())


def _bind_filled(bindings: Bindings, call: ast.Call) -> None:
    """``items.append(value)`` binds ``items`` to ``value`` too: a list is as fixed as what goes in it."""
    func = call.func
    if (
        isinstance(func, ast.Attribute)
        and func.attr in _FILLING_METHODS
        and isinstance(func.value, ast.Name)
    ):
        for part in [*call.args, *(keyword.value for keyword in call.keywords)]:
            bindings.setdefault(func.value.id, []).append(part)


_NUMBER_CALLS = frozenset({"int", "float", "len", "round", "abs", "bool"})
#: Builtins whose result is fixed whenever their arguments are.
_PASSING_CALLS = frozenset(
    "str repr sorted reversed list tuple set frozenset dict zip enumerate".split()
)
_FIXED_METHODS = frozenset("format join upper lower strip replace items keys values".split())
NameTest = Callable[[str], bool]


def is_inert(node: ast.expr, inert_name: NameTest) -> bool:
    """Whether ``node`` cannot carry text a caller chose: fixed text, a number, or built from those."""
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, ast.Name):
        return inert_name(node.id)
    if isinstance(node, ast.Attribute):
        return node.attr == "__tablename__"
    if isinstance(node, ast.Call):
        return _inert_call(node, inert_name)
    parts = _inert_parts(node)
    return parts is not None and all(is_inert(part, inert_name) for part in parts)


def _inert_parts(node: ast.expr) -> list[ast.expr] | None:
    """The parts that decide whether a compound expression is inert; None for any other expression."""
    if isinstance(node, ast.JoinedStr):
        return [part.value for part in node.values if isinstance(part, ast.FormattedValue)]
    if isinstance(node, ast.BinOp):
        return [node.left, node.right]
    if isinstance(node, ast.UnaryOp):
        return [node.operand]
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return list(node.elts)
    if isinstance(node, ast.Dict):
        return [*(key for key in node.keys if key is not None), *node.values]
    if isinstance(node, ast.IfExp):
        return [node.body, node.orelse]
    if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):
        return [node.elt]
    if isinstance(node, ast.Subscript):
        return [node.value]
    return None


def _inert_call(call: ast.Call, inert_name: NameTest) -> bool:
    func = call.func
    if isinstance(func, ast.Name) and func.id in _NUMBER_CALLS:
        return True
    arguments = [*call.args, *(keyword.value for keyword in call.keywords)]
    if isinstance(func, ast.Name) and func.id in _PASSING_CALLS:
        return all(is_inert(part, inert_name) for part in arguments)
    if isinstance(func, ast.Attribute) and func.attr in _FIXED_METHODS:
        return all(is_inert(part, inert_name) for part in [func.value, *arguments])
    return False


def fixed_names(bindings: Bindings, outer: NameTest) -> frozenset[str]:
    """The names bound only to inert values, found as the largest set consistent with itself.

    Starting from every name and dropping the ones that lean on a name that is
    not inert lets ``query = "..."; query += " AND x = ?"`` stay fixed text.
    """
    leans_on: dict[str, set[str]] = {}
    for name, values in bindings.items():
        present = [value for value in values if value is not None]
        if len(present) == len(values):
            inert, names = _inert_given_names(present)
            if inert:
                leans_on[name] = names
    fixed = set(leans_on)
    dropped = True
    while dropped:
        dropped = False
        for name in list(fixed):
            if any(
                not (other in fixed if other in bindings else outer(other))
                for other in leans_on[name]
            ):
                fixed.discard(name)
                dropped = True
    return frozenset(fixed)


def _inert_given_names(values: Sequence[ast.expr]) -> tuple[bool, set[str]]:
    """Whether ``values`` are inert if every name in them is, and the names that decides on."""
    asked: set[str] = set()

    def assume(name: str) -> bool:
        asked.add(name)
        return True

    return all(is_inert(value, assume) for value in values), asked


def _never(_name: str) -> bool:
    return False


@dataclass
class Module:
    """One parsed source file: its frames, imports and module level bindings."""

    path: str
    tree: ast.Module
    frames: list[FrameNodes]
    aliases: dict[str, str]
    bindings: Bindings

    @classmethod
    def parse(cls, source: str, path: str) -> Module:
        tree = ast.parse(source, filename=path)
        frames = frames_of(tree)
        aliases = import_aliases(node for _name, _scope, nodes in frames for node in nodes)
        return cls(path, tree, frames, aliases, scope_bindings(tree, frames[0][2]))

    @cached_property
    def fixed(self) -> frozenset[str]:
        return fixed_names(self.bindings, _never)

    @cached_property
    def routed(self) -> dict[int, frozenset[str]]:
        return routed_parameters(node for _name, _scope, nodes in self.frames for node in nodes)


@dataclass
class Frame:
    """One function, or the module body, being scanned."""

    module: Module
    name: str
    node: ast.AST
    nodes: list[ast.AST]

    @cached_property
    def bindings(self) -> Bindings:
        if self.node is self.module.tree:
            return self.module.bindings
        return scope_bindings(self.node, self.nodes)

    @cached_property
    def calls(self) -> list[ast.Call]:
        return [node for node in self.nodes if isinstance(node, ast.Call)]

    @cached_property
    def fixed(self) -> frozenset[str]:
        if self.node is self.module.tree:
            return self.module.fixed
        return fixed_names(self.bindings, self.module.fixed.__contains__)

    def inert_name(self, name: str) -> bool:
        return name in (self.fixed if name in self.bindings else self.module.fixed)

    def inert(self, node: ast.expr) -> bool:
        return is_inert(node, self.inert_name)

    def values(self, name: str) -> list[ast.expr | None]:
        if name in self.bindings:
            return self.bindings[name]
        return self.module.bindings.get(name, [None])

    def built_text(self, node: ast.expr, seen: frozenset[str] = frozenset()) -> str | None:
        """How ``node`` builds a string from something that is not inert, or None."""
        if self.inert(node):
            return None
        direct = _direct_build(node)
        if direct is not None:
            return direct
        if isinstance(node, ast.IfExp):
            return self.built_text(node.body, seen) or self.built_text(node.orelse, seen)
        if isinstance(node, ast.Name) and node.id not in seen:
            for value in self.values(node.id):
                how = None if value is None else self.built_text(value, seen | {node.id})
                if how is not None:
                    return f"{how} via {node.id}"
        return None


def _direct_build(node: ast.expr) -> str | None:
    if isinstance(node, ast.JoinedStr):
        return "f-string"
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
        return "% format"
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return "concatenation"
    if isinstance(node, ast.Call) and method_name(node.func) in {"format", "join"}:
        return f".{method_name(node.func)}()"
    return None


def _first_argument(call: ast.Call, keywords: Iterable[str]) -> ast.expr | None:
    if call.args and not isinstance(call.args[0], ast.Starred):
        return call.args[0]
    wanted = set(keywords)
    return next((keyword.value for keyword in call.keywords if keyword.arg in wanted), None)


def _finding(kind: str, frame: Frame, sink: str, call: ast.Call, detail: str) -> Finding:
    return Finding(kind, frame.module.path, frame.name, sink, call.lineno, detail)


_SQL_FUNCTIONS = frozenset(
    "sqlalchemy.text sqlalchemy.sql.text sqlalchemy.sql.expression.text "
    "pandas.read_sql pandas.read_sql_query duckdb.sql duckdb.query duckdb.execute".split()
)
_SQL_METHODS = frozenset(
    "execute executemany executescript exec_driver_sql read_sql read_sql_query sql".split()
)
_SQL_KEYWORDS = ("sql", "statement", "query", "sql_query")


def sql_finding(frame: Frame, call: ast.Call) -> Finding | None:
    """A SQL text handed a string built from something that is not inert."""
    name = resolved_name(call.func, frame.module.aliases)
    if name in _SQL_FUNCTIONS:
        sink = name
    elif method_name(call.func) in _SQL_METHODS:
        sink = f".{method_name(call.func)}"
    else:
        return None
    argument = _first_argument(call, _SQL_KEYWORDS)
    how = None if argument is None else frame.built_text(argument)
    if how is None:
        return None
    return _finding("sql", frame, sink, call, f"SQL from {how}")


_SHELL_ALWAYS = frozenset(
    "os.system os.popen subprocess.getoutput subprocess.getstatusoutput "
    "asyncio.create_subprocess_shell".split()
)
_SHELL_WHEN_ASKED = frozenset(
    "subprocess.run subprocess.call subprocess.check_call subprocess.check_output "
    "subprocess.Popen".split()
)


def command_finding(frame: Frame, call: ast.Call) -> Finding | None:
    """A command run through a shell."""
    name = resolved_name(call.func, frame.module.aliases)
    if name in _SHELL_ALWAYS:
        return _finding("command", frame, name, call, "runs its text through a shell")
    if name not in _SHELL_WHEN_ASKED:
        return None
    shell = next((keyword.value for keyword in call.keywords if keyword.arg == "shell"), None)
    if shell is None or (isinstance(shell, ast.Constant) and not shell.value):
        return None
    return _finding("command", frame, f"{name}(shell)", call, f"shell={ast.unparse(shell)}")


_CODE_ALWAYS = frozenset(
    "eval exec builtins.eval builtins.exec pickle.load pickle.loads _pickle.load "
    "_pickle.loads dill.load dill.loads cloudpickle.load cloudpickle.loads "
    "joblib.load marshal.load marshal.loads pandas.read_pickle shelve.open "
    "jsonpickle.decode yaml.unsafe_load yaml.unsafe_load_all".split()
)
_YAML_LOADS = frozenset({"yaml.load", "yaml.load_all"})
_SAFE_YAML_LOADERS = frozenset({"SafeLoader", "CSafeLoader", "BaseLoader", "CBaseLoader"})


def code_finding(frame: Frame, call: ast.Call) -> Finding | None:
    """Code run from text, or objects rebuilt from bytes by a loader that can run code."""
    name = resolved_name(call.func, frame.module.aliases)
    if name in _CODE_ALWAYS and name not in frame.bindings:
        return _finding("code", frame, name, call, "runs code or rebuilds objects from data")
    if name in _YAML_LOADS and not _safe_yaml_loader(call):
        return _finding("code", frame, name, call, "yaml.load without a safe loader")
    return None


def _safe_yaml_loader(call: ast.Call) -> bool:
    loader = next((keyword.value for keyword in call.keywords if keyword.arg == "Loader"), None)
    if loader is None and len(call.args) > 1:
        loader = call.args[1]
    name = "" if loader is None else (dotted(loader) or "")
    return name.rpartition(".")[2] in _SAFE_YAML_LOADERS


_TEMPLATE_FUNCTIONS = frozenset(
    "flask.render_template_string flask.templating.render_template_string "
    "jinja2.Template jinja2.environment.Template markupsafe.Markup flask.Markup "
    "jinja2.Markup".split()
)


def template_finding(frame: Frame, call: ast.Call) -> Finding | None:
    """A template compiled from, or markup trusted over, text that is not inert."""
    name = resolved_name(call.func, frame.module.aliases)
    if name in _TEMPLATE_FUNCTIONS:
        sink = name
    elif method_name(call.func) == "from_string":
        sink = ".from_string"
    else:
        return None
    argument = _first_argument(call, ("source", "base"))
    if argument is None or frame.inert(argument):
        return None
    return _finding("template", frame, sink, call, f"from {ast.unparse(argument)[:60]}")


_ROUTE_DECORATORS = frozenset({"route", "get", "post", "put", "patch", "delete"})
RULE_VARIABLE = re.compile(r"<(?:[^:<>]+:)?([A-Za-z_]\w*)>")
_REQUEST = "flask.request"
_PATH_FUNCTIONS = frozenset(
    "open io.open os.open codecs.open flask.send_file pathlib.Path pathlib.PurePath "
    "os.remove os.unlink os.rmdir os.listdir os.scandir os.makedirs os.mkdir "
    "os.rename os.replace shutil.rmtree shutil.copy shutil.copy2 shutil.copyfile "
    "shutil.copytree shutil.move zipfile.ZipFile tarfile.open".split()
)
#: Path methods that reach the disk; ``replace`` and ``rename`` are left out as str and DataFrame share them.
_PATH_METHODS = frozenset(
    "read_text read_bytes write_text write_bytes unlink rmdir mkdir touch iterdir "
    "glob rglob".split()
)
_CLEANING_CALLS = frozenset("secure_filename safe_join basename int float bool len UUID".split())
_LOOKUP_METHODS = frozenset("get pop setdefault index count startswith endswith".split())
_CONTAINMENT_CALLS = frozenset({"is_relative_to", "relative_to", "commonpath", "safe_join"})
_RESOLVING_CALLS = frozenset({"realpath", "abspath", "resolve"})


def route_variables(decorators: Iterable[ast.expr]) -> frozenset[str]:
    """The URL variables of every route rule among ``decorators``."""
    found: set[str] = set()
    for decorator in decorators:
        if not (
            isinstance(decorator, ast.Call) and method_name(decorator.func) in _ROUTE_DECORATORS
        ):
            continue
        rule = decorator.args[0] if decorator.args else None
        if isinstance(rule, ast.Constant) and isinstance(rule.value, str):
            found.update(RULE_VARIABLE.findall(rule.value))
    return frozenset(found)


def routed_parameters(nodes: Iterable[ast.AST]) -> dict[int, frozenset[str]]:
    """For each view function (by node id), the parameters its route rule fills from the URL.

    A class-based view takes its rule from the class, as a flask-restx
    ``Resource`` does.
    """
    routed: defaultdict[int, frozenset[str]] = defaultdict(frozenset)
    for node in nodes:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            routed[id(node)] |= route_variables(node.decorator_list)
        elif isinstance(node, ast.ClassDef):
            names = route_variables(node.decorator_list)
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    routed[id(child)] |= names
    return {key: names for key, names in routed.items() if names}


@dataclass
class Taint:
    """Which names in a frame carry a value the request chose."""

    frame: Frame
    names: set[str]

    @classmethod
    def of(cls, frame: Frame, url_values: frozenset[str]) -> Taint:
        taint = cls(frame, set(url_values) & set(frame.bindings))
        grew = True
        while grew:
            grew = False
            for name, values in frame.bindings.items():
                if name not in taint.names and any(
                    value is not None and taint.carries(value) for value in values
                ):
                    taint.names.add(name)
                    grew = True
        return taint

    def is_request(self, node: ast.expr) -> bool:
        if isinstance(node, ast.Name) and node.id in self.frame.bindings:
            return False
        return resolved_name(node, self.frame.module.aliases) == _REQUEST

    def carries(self, node: ast.expr) -> bool:
        """Whether ``node``'s value comes from the request."""
        if isinstance(node, ast.Name):
            return node.id in self.names or self.is_request(node)
        if isinstance(node, ast.Attribute):
            return self.is_request(node) or self.carries(node.value)
        if isinstance(node, ast.Subscript):
            return self.carries(node.value)
        if isinstance(node, ast.Call):
            return self._call_carries(node)
        if isinstance(node, ast.IfExp):
            return self.carries(node.body) or self.carries(node.orelse)
        if isinstance(node, (ast.Constant, ast.Compare, ast.Lambda)):
            return False
        return any(
            self.carries(child)
            for child in ast.iter_child_nodes(node)
            if isinstance(child, ast.expr)
        )

    def _call_carries(self, call: ast.Call) -> bool:
        if last_name(call.func) in _CLEANING_CALLS:
            return False
        if isinstance(call.func, ast.Attribute):
            if self.carries(call.func.value):
                return True
            if call.func.attr in _LOOKUP_METHODS:
                return False
        parts = [*call.args, *(keyword.value for keyword in call.keywords)]
        return any(self.carries(part) for part in parts)


def has_containment_check(frame: Frame) -> bool:
    """Whether the function checks that a path stays inside its folder."""
    called = {last_name(call.func) for call in frame.calls}
    if called & _CONTAINMENT_CALLS:
        return True
    return bool(called & _RESOLVING_CALLS) and "startswith" in called


def _mentions_request(frame: Frame) -> bool:
    aliases = frame.module.aliases
    return any(
        isinstance(node, ast.Name) and aliases.get(node.id) in {_REQUEST, "flask"}
        for node in frame.nodes
    )


def path_findings(frame: Frame) -> list[Finding]:
    """File system calls on a path the request chose, in a function that never checks containment."""
    url_values = frame.module.routed.get(id(frame.node), frozenset())
    if not (url_values or _mentions_request(frame)) or has_containment_check(frame):
        return []
    taint = Taint.of(frame, url_values)
    found: list[Finding] = []
    for call in frame.calls:
        sink, paths = _path_sink(frame, call)
        chosen = next((path for path in paths if taint.carries(path)), None)
        if chosen is not None:
            found.append(
                _finding("path", frame, sink, call, f"path from {ast.unparse(chosen)[:60]}")
            )
    return found


def _path_sink(frame: Frame, call: ast.Call) -> tuple[str, list[ast.expr]]:
    """The sink a call is, if any, and the expressions it takes as paths."""
    name = resolved_name(call.func, frame.module.aliases)
    if name in _PATH_FUNCTIONS:
        first = _first_argument(call, ("file", "path", "path_or_file", "filename"))
        return name, [] if first is None else [first]
    if isinstance(call.func, ast.Attribute) and call.func.attr in _PATH_METHODS:
        pattern = call.args[:1] if call.func.attr in {"glob", "rglob"} else []
        return f".{call.func.attr}", [call.func.value, *pattern]
    if method_name(call.func) == "save":
        first = _first_argument(call, ("dst",))
        return ".save", [] if first is None else [first]
    return "", []


CallCheck = Callable[[Frame, ast.Call], "Finding | None"]
CALL_CHECKS: tuple[CallCheck, ...] = (sql_finding, template_finding, command_finding, code_finding)


def scan_module(module: Module) -> list[Finding]:
    """Every finding of every sink class in one parsed file."""
    found: list[Finding] = []
    for name, node, nodes in module.frames:
        frame = Frame(module, name, node, nodes)
        for call in frame.calls:
            found.extend(
                finding for check in CALL_CHECKS if (finding := check(frame, call)) is not None
            )
        found.extend(path_findings(frame))
    return sorted(found, key=lambda finding: (finding.line, finding.sink))


def scan_source(source: str, path: str = "snippet.py") -> list[Finding]:
    if not _SINK_WORDS.search(source):
        return []
    return scan_module(Module.parse(source, path))


@dataclass
class TreeScan:
    """What a scan of the whole product found, and the files it could not read."""

    findings: list[Finding]
    files: int
    unreadable: list[str]
    seconds: float

    def of_kind(self, kind: str) -> list[Finding]:
        return [finding for finding in self.findings if finding.kind == kind]


def scan_tree(root: Path = REPO) -> TreeScan:
    started = time.monotonic()
    found: list[Finding] = []
    unreadable: list[str] = []
    sources = product_sources(root)
    for path in sources:
        relative = path.relative_to(root).as_posix()
        try:
            found.extend(scan_source(path.read_text(encoding="utf-8-sig"), relative))
        except (SyntaxError, UnicodeDecodeError, ValueError, RecursionError) as error:
            unreadable.append(f"{relative} could not be scanned: {type(error).__name__}")
    found.sort(key=lambda finding: (finding.file, finding.line, finding.sink))
    return TreeScan(found, len(sources), unreadable, round(time.monotonic() - started, 2))


def parse_allowances(raw: Mapping[str, Any]) -> tuple[list[Allowance], list[str]]:
    """The allowlist's entries, and a problem for each entry without a reason or a valid count."""
    entries: list[Allowance] = []
    problems: list[str] = []
    for kind in KINDS:
        for item in raw.get(kind, []):
            count = item.get("count", 1)
            entry = Allowance(
                kind=kind,
                file=str(item.get("file", "")),
                function=str(item.get("function", "")),
                sink=str(item.get("sink", "")),
                count=count if isinstance(count, int) and not isinstance(count, bool) else 0,
                reason=str(item.get("reason", "")).strip(),
            )
            if not entry.reason:
                problems.append(f"allowlist entry {entry.label()} has no reason")
            if entry.count < 1:
                problems.append(
                    f"allowlist entry {entry.label()} has count {count!r}, not a whole number above 0"
                )
            entries.append(entry)
    problems.extend(
        f"allowlist section {name!r} is not a sink class"
        for name in sorted(set(raw) - {*KINDS, "about"})
    )
    return entries, problems


def load_allowances(path: Path = ALLOWED_FILE) -> tuple[list[Allowance], list[str]]:
    return parse_allowances(json.loads(path.read_text(encoding="utf-8")))


def allowlist_misses(findings: Sequence[Finding], allowances: Sequence[Allowance]) -> list[str]:
    """Every finding the allowlist does not cover, and every entry that no longer matches exactly."""
    grouped: defaultdict[tuple[str, str, str, str], list[Finding]] = defaultdict(list)
    for finding in findings:
        grouped[finding.key].append(finding)
    allowed: dict[tuple[str, str, str, str], Allowance] = {}
    misses: list[str] = []
    for entry in allowances:
        if entry.key in allowed:
            misses.append(f"allowlist entry {entry.label()} is listed twice")
        allowed[entry.key] = entry
    for key, group in grouped.items():
        listed = allowed.get(key)
        if listed is None:
            misses.extend(f"{finding.where()} is not allowlisted" for finding in group)
        elif listed.count != len(group):
            lines = ", ".join(str(finding.line) for finding in group)
            misses.append(
                f"{listed.label()} is allowlisted {listed.count} times but found {len(group)} (lines {lines})"
            )
    misses.extend(
        f"allowlist entry {entry.label()} matches nothing: remove it"
        for key, entry in allowed.items()
        if key not in grouped
    )
    return misses
