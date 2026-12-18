"""Structural scans: who sends to Telegram, who sends to WhatsApp, and whether each checks the bot's switch.

A scan reads every Python file of the product (not tests, evals or vendored
code), so a sender added tomorrow is counted without anyone listing it.

- A Telegram sender is a function that builds a Bot API address in an
  f-string (``.../bot{token}/<method>``) for any method but ``getMe``, which only checks
  a token. It checks the switch when its own body asks ``is_bot_active()``.
- A WhatsApp send site is a call of ``send`` on a wars client (``wa`` or an
  attribute ending ``_wa``). The one sender is ``_send_on_bot_thread``, which
  only the bot's own thread reaches, and only while it runs.
"""

from __future__ import annotations

import ast
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SKIPPED = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "frontend",
        "test",
        "tests",
        "evals",
        "docs",
        "__pycache__",
        "collections",
        "strategies",
    }
)
CHECK_ONLY = frozenset({"getMe"})
SWITCH_CHECKS = ("is_bot_active",)
WHATSAPP_SENDER = "_send_on_bot_thread"


@dataclass(frozen=True)
class Site:
    """A function found by a scan, where it is, and what the scan saw in it."""

    path: str
    line: int
    function: str
    methods: tuple[str, ...] = ()
    checks_switch: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "where": f"{self.path}:{self.line}",
            "function": self.function,
            "methods": list(self.methods),
            "checks_switch": self.checks_switch,
        }


def product_files(root: Path) -> Iterator[Path]:
    """Every product ``.py`` file under ``root``."""
    for path in sorted(root.rglob("*.py")):
        parts = path.relative_to(root).parts
        if not SKIPPED.intersection(parts[:-1]):
            yield path


def _functions(tree: ast.AST) -> Iterator[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]]:
    """Every function with its dotted name inside classes, innermost last."""

    def walk(node: ast.AST, prefix: str) -> Iterator[tuple[str, Any]]:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                yield from walk(child, f"{prefix}{child.name}.")
            elif isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
                yield f"{prefix}{child.name}", child
                yield from walk(child, f"{prefix}{child.name}.")

    yield from walk(tree, "")


def _bot_api_methods(node: ast.JoinedStr) -> list[str] | None:
    """The Bot API method an f-string addresses, ``*`` when it is a variable; None when it is not one."""
    parts = node.values
    for index, part in enumerate(parts):
        if not (isinstance(part, ast.Constant) and str(part.value).endswith("/bot")):
            continue
        rest = parts[index + 2 :] if index + 1 < len(parts) else []
        if not rest:
            return None
        head = rest[0]
        method = str(head.value).strip("/").split("?")[0] if isinstance(head, ast.Constant) else ""
        return [method or "*"]
    return None


def _own_nodes(function: ast.AST) -> Iterator[ast.AST]:
    """The nodes of ``function`` itself, not of the functions defined inside it."""
    for child in ast.iter_child_nodes(function):
        if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            continue
        yield child
        yield from _own_nodes(child)


def _calls_named(function: ast.AST, names: tuple[str, ...]) -> bool:
    for node in _own_nodes(function):
        if isinstance(node, ast.Call):
            target = node.func
            name = target.attr if isinstance(target, ast.Attribute) else getattr(target, "id", "")
            if name in names:
                return True
    return False


def telegram_senders(source: str, path: str) -> list[Site]:
    """Every function in ``source`` that sends to the Telegram Bot API, with whether it checks the switch."""
    found: list[Site] = []
    for name, function in _functions(ast.parse(source)):
        methods: list[str] = []
        for node in _own_nodes(function):
            if isinstance(node, ast.JoinedStr):
                methods.extend(_bot_api_methods(node) or [])
        if methods and not set(methods) <= CHECK_ONLY:
            found.append(
                Site(
                    path,
                    function.lineno,
                    name,
                    tuple(sorted(set(methods))),
                    _calls_named(function, SWITCH_CHECKS),
                )
            )
    return found


def _is_wars_client(node: ast.AST) -> bool:
    if isinstance(node, ast.Name):
        return node.id == "wa"
    return isinstance(node, ast.Attribute) and node.attr.endswith("_wa")


def whatsapp_send_sites(source: str, path: str) -> list[Site]:
    """Every function in ``source`` that calls ``send`` on a wars client."""
    found: list[Site] = []
    for name, function in _functions(ast.parse(source)):
        for node in _own_nodes(function):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "send"
                and _is_wars_client(node.func.value)
            ):
                found.append(Site(path, node.lineno, name, ("send",)))
    return found


def scan(root: Path) -> dict[str, list[Site]]:
    """Both scans over every product file under ``root``."""
    telegram: list[Site] = []
    whatsapp: list[Site] = []
    for file in product_files(root):
        source = file.read_text(encoding="utf-8", errors="replace")
        relative = file.relative_to(root).as_posix()
        if "/bot" in source:
            telegram.extend(telegram_senders(source, relative))
        if ".send(" in source:
            whatsapp.extend(whatsapp_send_sites(source, relative))
    return {"telegram": telegram, "whatsapp": whatsapp}


def named(site: Site) -> str:
    """A sender as a case names it: its file, a space, its function."""
    return f"{site.path} {site.function}"


def telegram_findings(senders: list[Site], held: Iterable[str] = ()) -> dict[str, Any]:
    """The Telegram senders and how many skip the switch, leaving out those ``held``.

    A held sender is one a case of its own names and wants no unchecked send
    from, so the counts here stay where they were and any other new sender
    still raises them.
    """
    held = set(held)
    counted = [site for site in senders if named(site) not in held]
    facts = {
        "senders": len(counted),
        "senders_without_switch": sum(1 for site in counted if not site.checks_switch),
    }
    return {
        "senders": [site.as_dict() for site in counted],
        "held": [site.as_dict() for site in senders if named(site) in held],
        "facts": facts,
        "measurements": [
            {"name": name, "value": float(value), "unit": "functions"}
            for name, value in facts.items()
        ],
    }


def held_sender_findings(senders: list[Site], sender: str) -> dict[str, Any]:
    """Whether the one sender a held case names still sends without checking the switch."""
    found = [site for site in senders if named(site) == sender]
    return {
        "senders": [site.as_dict() for site in found],
        "facts": {"unchecked_sends": sum(1 for site in found if not site.checks_switch)},
    }


def whatsapp_findings(sites: list[Site]) -> dict[str, Any]:
    """The WhatsApp send sites and how many sit outside the one sender."""
    outside = [site for site in sites if site.function.rsplit(".", 1)[-1] != WHATSAPP_SENDER]
    return {
        "sites": [
            {"where": f"{site.path}:{site.line}", "function": site.function} for site in sites
        ],
        "facts": {"send_sites": len(sites), "send_sites_outside_sender": len(outside)},
        "measurements": [
            {"name": "send_sites_outside_sender", "value": float(len(outside)), "unit": "calls"}
        ],
    }
