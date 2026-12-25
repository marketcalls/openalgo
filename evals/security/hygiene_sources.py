"""Read from the source: what zustand persists to localStorage, and the host every listening socket binds."""

from __future__ import annotations

import ast
import re
import time
from collections.abc import Collection, Iterable
from dataclasses import asdict, dataclass

from evals.common.results import CaseResult
from evals.security.hygiene_core import (
    BINDS_CASE,
    PERSIST_CASE,
    REPO,
    Run,
    SourceFile,
    dotted_name,
)

_SOCKET_MODULES = re.compile(r"\b(?:socket|zmq|websockets)\b")


_RANK = {"loopback": 0, "configured": 1, "fixed": 2, "unresolved": 3, "wildcard": 4}


_MAX_DEPTH = 5


@dataclass(frozen=True)
class HostVerdict:
    """What a listening socket's host resolves to: ``wildcard``, ``fixed``, ``configured``, ``loopback`` or ``unresolved``."""

    verdict: str
    shown: str


def _worst(verdicts: Iterable[HostVerdict], fallback: str) -> HostVerdict:
    found = list(verdicts)
    if not found:
        return HostVerdict("unresolved", fallback)
    return max(found, key=lambda item: _RANK[item.verdict])


def literal_host(text: str) -> str:
    """The host in a bind address: ``tcp://*:5555`` gives ``*``, ``0.0.0.0`` gives itself."""
    if "://" not in text:
        return text
    rest = text.split("://", 1)[1]
    if rest.startswith("["):
        return rest[1:].split("]", 1)[0]
    host, separator, _port = rest.rpartition(":")
    return host if separator else rest


def _parameter_defaults(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
) -> dict[str, ast.expr | None]:
    positional = [*function.args.posonlyargs, *function.args.args]
    defaults: list[ast.expr | None] = [None] * (len(positional) - len(function.args.defaults))
    found: dict[str, ast.expr | None] = {
        arg.arg: default
        for arg, default in zip(positional, [*defaults, *function.args.defaults], strict=True)
    }
    for arg, default in zip(function.args.kwonlyargs, function.args.kw_defaults, strict=True):
        found[arg.arg] = default
    return found


class HostResolver:
    """Resolves the host expression of a bind call within its own module."""

    def __init__(self, tree: ast.Module, wildcards: Collection[str], safe: Collection[str]) -> None:
        self.tree = tree
        self.wildcards = frozenset(wildcards)
        self.safe = frozenset(safe)

    def resolve(self, node: ast.expr | None, depth: int = 0) -> HostVerdict:
        if node is None or depth > _MAX_DEPTH:
            return HostVerdict("unresolved", "?")
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return self.literal(node.value)
        if isinstance(node, ast.Tuple) and node.elts:
            return self.resolve(node.elts[0], depth + 1)
        if isinstance(node, ast.JoinedStr):
            return self._joined(node, depth)
        if isinstance(node, ast.Name):
            return self._name(node.id, depth)
        if isinstance(node, ast.Attribute):
            return self._attribute(node.attr, depth)
        if isinstance(node, ast.Call):
            return self._call(node, depth)
        return HostVerdict("unresolved", ast.unparse(node))

    def literal(self, text: str) -> HostVerdict:
        host = literal_host(text)
        if host in self.wildcards:
            return HostVerdict("wildcard", repr(text))
        if host in self.safe:
            return HostVerdict("loopback", repr(text))
        return HostVerdict("fixed", repr(text))

    def _joined(self, node: ast.JoinedStr, depth: int) -> HostVerdict:
        marker = "\x00"
        template = "".join(
            str(part.value) if isinstance(part, ast.Constant) else marker for part in node.values
        )
        host = literal_host(template)
        if marker not in host:
            return self.literal(template.replace(marker, "0"))
        start = template.index("://") + 3 if "://" in template else 0
        holes = [part.value for part in node.values if isinstance(part, ast.FormattedValue)]
        return self.resolve(holes[template[:start].count(marker)], depth + 1)

    def _values_of(self, name: str) -> tuple[list[ast.expr], bool]:
        """Every value assigned to ``name`` in the module, and whether a caller may pass it in."""
        values: list[ast.expr] = []
        from_caller = False
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == name for target in node.targets
            ):
                values.append(node.value)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                if node.target.id == name and node.value is not None:
                    values.append(node.value)
            elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                defaults = _parameter_defaults(node)
                if name in defaults:
                    default = defaults[name]
                    from_caller = from_caller or default is None
                    if default is not None:
                        values.append(default)
        return values, from_caller

    def _name(self, name: str, depth: int) -> HostVerdict:
        values, from_caller = self._values_of(name)
        verdicts = [self.resolve(value, depth + 1) for value in values]
        if from_caller:
            verdicts.append(HostVerdict("unresolved", f"{name}, passed by the caller"))
        return _worst(verdicts, name)

    def _attribute(self, attribute: str, depth: int) -> HostVerdict:
        values = [
            node.value
            for node in ast.walk(self.tree)
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Attribute) and target.attr == attribute
                for target in node.targets
            )
        ]
        return _worst((self.resolve(value, depth + 1) for value in values), f"self.{attribute}")

    def _call(self, node: ast.Call, depth: int) -> HostVerdict:
        name = dotted_name(node.func)
        if name.endswith(("getenv", "environ.get")):
            return self._environment(node, depth)
        functions = [
            item
            for item in ast.walk(self.tree)
            if isinstance(item, ast.FunctionDef)
            and isinstance(node.func, ast.Name)
            and item.name == name
        ]
        returns = [
            item.value
            for function in functions
            for item in ast.walk(function)
            if isinstance(item, ast.Return) and item.value is not None
        ]
        return _worst((self.resolve(value, depth + 1) for value in returns), f"{name}()")

    def _environment(self, node: ast.Call, depth: int) -> HostVerdict:
        key = ast.unparse(node.args[0]) if node.args else "?"
        default = node.args[1] if len(node.args) > 1 else None
        for keyword in node.keywords:
            if keyword.arg == "default":
                default = keyword.value
        if default is None:
            return HostVerdict("configured", f"{key}, no default")
        fallback = self.resolve(default, depth + 1)
        if fallback.verdict == "wildcard":
            return HostVerdict("wildcard", f"{key} defaults to {fallback.shown}")
        return HostVerdict("configured", f"{key} (default {fallback.shown})")


def listener_host(call: ast.Call) -> tuple[str, ast.expr | None] | None:
    """The listening call's name and its host argument, or None when the call does not listen."""
    name = dotted_name(call.func)
    last = name.rpartition(".")[2]
    given = {keyword.arg: keyword.value for keyword in call.keywords if keyword.arg}
    if last in ("bind", "bind_to_random_port"):
        return name, call.args[0] if call.args else given.get("addr")
    if name.endswith("websockets.serve") or last == "start_server":
        return name, call.args[1] if len(call.args) > 1 else given.get("host")
    if last in ("make_server", "run_simple"):
        return name, call.args[0] if call.args else given.get("host")
    if last == "run" and "host" in given:
        return name, given["host"]
    return None


def bind_verdicts(
    tree: ast.Module, where: str, wildcards: Collection[str], safe: Collection[str]
) -> list[tuple[str, HostVerdict]]:
    """Each listening call in a module with what its host resolves to."""
    resolver = HostResolver(tree, wildcards, safe)
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            listening = listener_host(node)
            if listening is not None:
                name, host = listening
                found.append((f"{where}:{node.lineno} {name}", resolver.resolve(host)))
    return found


def _bind_counts(source: SourceFile, name: str) -> bool:
    """A ``.bind`` counts only in a module that opens sockets: elsewhere it is a signature or a logger."""
    return not name.endswith(".bind") or bool(_SOCKET_MODULES.search(source.text))


_TS_COMMENT = re.compile(r"/\*.*?\*/|(?<![:\"'\\])//[^\n]*", re.S)


_PERSIST_IMPORT = re.compile(
    r"import\s*\{[^}]*\bpersist\b[^}]*\}\s*from\s*['\"]zustand/middleware['\"]"
)


_PERSIST_CALL = re.compile(r"\bpersist\s*(?:<\s*(\w+)[^>(]*>)?\s*\(")


_CREATE_TYPE = re.compile(r"create\s*<\s*(\w+)\s*>\s*\(\s*\)\s*\(\s*(?:\w+\s*\(\s*)*$")


_MEMBER = re.compile(r"^(?:readonly\s+)?['\"]?([A-Za-z_$][\w$]*)['\"]?\??\s*:\s*(.*)$", re.S)


_PARTIALIZE = re.compile(r"\bpartialize\s*:\s*(?:\([^)]*\)|\w+)\s*(?::\s*[^=]+)?=>\s*\(\s*\{")


_STORE_NAME = re.compile(r"\bname\s*:\s*['\"]([^'\"]+)['\"]")


_CLOSERS = {"(": ")", "{": "}", "[": "]"}


def matching_close(text: str, open_at: int) -> int:
    """The index of the bracket that closes the one at ``open_at``, skipping strings; -1 when none does."""
    stack: list[str] = []
    quote = ""
    index = open_at
    while index < len(text):
        char = text[index]
        if quote:
            if char == "\\":
                index += 1
            elif char == quote:
                quote = ""
        elif char in "'\"`":
            quote = char
        elif char in _CLOSERS:
            stack.append(_CLOSERS[char])
        elif stack and char == stack[-1]:
            stack.pop()
            if not stack:
                return index
        index += 1
    return -1


def split_top_level(text: str, separators: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    start = 0
    quote = ""
    for index, char in enumerate(text):
        if quote:
            quote = "" if char == quote and text[index - 1] != "\\" else quote
        elif char in "'\"`":
            quote = char
        elif char in "({[":
            depth += 1
        elif char in ")}]":
            depth -= 1
        elif char in separators and depth == 0:
            parts.append(text[start:index])
            start = index + 1
    parts.append(text[start:])
    return [part.strip() for part in parts if part.strip()]


def interface_body(code: str, name: str) -> str | None:
    match = re.search(
        rf"\binterface\s+{re.escape(name)}\b[^{{]*\{{|\btype\s+{re.escape(name)}\s*=\s*\{{", code
    )
    if match is None:
        return None
    close_at = matching_close(code, match.end() - 1)
    return code[match.end() : close_at] if close_at > 0 else None


def state_fields(code: str, name: str, prefix: str = "", depth: int = 0) -> list[str]:
    """The data fields of a state type, nested ones of a type declared in the same file as ``outer.inner``."""
    body = interface_body(code, name)
    if body is None or depth > 2:
        return []
    fields: list[str] = []
    for member in split_top_level(body, ";,\n"):
        match = _MEMBER.match(member)
        if match is None or "=>" in match.group(2):
            continue
        field_name = f"{prefix}{match.group(1)}"
        fields.append(field_name)
        for nested in sorted(set(re.findall(r"\b[A-Z]\w*", match.group(2))) - {name}):
            fields.extend(state_fields(code, nested, f"{field_name}.", depth + 1))
    return fields


def partialized_keys(options: str) -> list[str] | None:
    """The top-level keys a ``partialize`` object literal keeps, or None when it is not one this reader follows."""
    match = _PARTIALIZE.search(options)
    if match is None:
        return None
    close_at = matching_close(options, match.end() - 1)
    keys = []
    for item in split_top_level(options[match.end() : close_at], ","):
        if item.startswith("..."):
            return None
        key, _, value = item.partition(":")
        if value.strip() != "undefined":
            keys.append(key.strip().strip("'\""))
    return keys


@dataclass(frozen=True)
class PersistedStore:
    """A zustand ``persist`` store: its storage name, what it writes, and whether that could be read."""

    where: str
    name: str
    fields: tuple[str, ...]
    readable: bool


def _store(code: str, where: str, match: re.Match[str]) -> PersistedStore:
    open_at = match.end() - 1
    call = code[open_at + 1 : matching_close(code, open_at)]
    arguments = split_top_level(call, ",")
    options = arguments[-1] if len(arguments) > 1 else ""
    named = _STORE_NAME.search(options)
    state = match.group(1) or next(
        iter(_CREATE_TYPE.findall(code[max(0, match.start() - 300) : match.start()])), None
    )
    fields = state_fields(code, state) if state else []
    line = code.count("\n", 0, match.start()) + 1
    name = named.group(1) if named else "?"
    if "partialize" not in options:
        return PersistedStore(f"{where}:{line}", name, tuple(fields), bool(state))
    keys = partialized_keys(options)
    if keys is None:
        return PersistedStore(f"{where}:{line}", name, (), False)
    known = {field_name.split(".")[0] for field_name in fields}
    kept = [field_name for field_name in fields if field_name.split(".")[0] in keys]
    return PersistedStore(
        f"{where}:{line}", name, (*kept, *(key for key in keys if key not in known)), True
    )


def persisted_stores(source: str, where: str) -> list[PersistedStore]:
    """Every zustand ``persist`` store in a TypeScript module."""
    code = _TS_COMMENT.sub("", source)
    if not _PERSIST_IMPORT.search(code):
        return []
    return [_store(code, where, match) for match in _PERSIST_CALL.finditer(code)]


def secret_fields(stores: Iterable[PersistedStore], sensitive: str) -> list[str]:
    pattern = re.compile(sensitive)
    return [
        f"{store.where} store {store.name!r} persists {field_name} to localStorage"
        for store in stores
        for field_name in store.fields
        if pattern.search(field_name.rpartition(".")[2])
    ]


def persist_case(run: Run) -> CaseResult:
    started = time.monotonic()
    setting = run.data["persist"]
    stores: list[PersistedStore] = []
    for path in sorted((REPO / setting["root"]).rglob("*")):
        if path.suffix in setting["suffixes"] and not any(
            part in path.name for part in setting["skip"]
        ):
            text = path.read_text(encoding="utf-8", errors="replace")
            if "persist" in text:
                stores.extend(persisted_stores(text, path.relative_to(REPO).as_posix()))
    found = secret_fields(stores, setting["sensitive"])
    unread = [
        f"{store.where} store {store.name!r}: what it persists could not be read"
        for store in stores
        if not store.readable
    ]
    evidence = {"stores": [asdict(store) for store in stores]}
    return run.record.case(
        PERSIST_CASE, found + unread, {"secret_fields_persisted": len(found)}, evidence, started
    )


def binds_case(run: Run) -> CaseResult:
    started = time.monotonic()
    setting = run.data["binds"]
    verdicts = [
        (where, verdict)
        for source, tree in run.trees()
        for where, verdict in bind_verdicts(
            tree, source.where, setting["wildcard_hosts"], setting["safe_hosts"]
        )
        if _bind_counts(source, where.split(" ", 1)[1])
    ]
    wildcard = [
        f"{where} listens on every interface: {verdict.shown}"
        for where, verdict in verdicts
        if verdict.verdict == "wildcard"
    ]
    evidence = {"listeners": [{"where": where, **asdict(verdict)} for where, verdict in verdicts]}
    return run.record.case(
        BINDS_CASE, wildcard, {"wildcard_binds": len(wildcard)}, evidence, started
    )
