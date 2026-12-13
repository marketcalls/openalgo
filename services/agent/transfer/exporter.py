"""Writing an agent file: every bot, or one, with what each learned, as one zip.

The layout is in ``docs/agent/move-your-agent.md``. A bot is named in the file
by a key (``builtin`` or ``bot-<n>``), never by its id here.

Security invariant: nothing here reads a secret. Keys, tokens, sign-ins,
pairings and the vault stay in their tables, and every text written is masked
(:func:`services.agent.transfer.package.masked`), tool steps through the audit
redactor first.
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy.exc import SQLAlchemyError

from database import agent_db, agent_transfer_db
from services.agent import bots, journal, memory
from services.agent.mcp import store
from services.agent.safety.audit import redact
from services.agent.transfer import package, settings_policy
from services.agent.transfer.fields import iso
from services.agent.transfer.package import masked
from utils.version import get_version

PRICE_CONDITIONS = ("above", "below")


class ExportFailed(RuntimeError):
    """Something an export needs could not be read; ``str()`` says what."""


@dataclass(frozen=True)
class Scope:
    """What an export holds.

    Attributes:
        bot_key: One bot's id, 0 for the built-in bot; None for every bot,
            the uploaded skills, the connectors and the settings.
        memory: Its memory and journal.
        chats: Its chats.
    """

    bot_key: int | None = None
    memory: bool = True
    chats: bool = False


@dataclass(frozen=True)
class Exported:
    file_name: str
    data: bytes


def _bot_id(bot_key: int) -> int | None:
    return None if bot_key == memory.BUILTIN_BOT else bot_key


def _profile(row: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """A bot's profile and, as data, its switches; the built-in bot's as any bot's."""
    profile = {
        field: masked(row[field]) if isinstance(row.get(field), str) else row.get(field)
        for field in ("name", "description", "instructions", "color", "face_color", "shape")
    }
    profile["toolkits"] = row.get("toolkits")
    profile["connectors"] = row.get("connectors")
    switches = {
        field: row.get(field) for field in ("may_trade", "paper", "automations_on", "archived")
    }
    switches["skills"] = list(row.get("skills") or [])
    return profile, switches


def _memory(user_id: str, bot_key: int, today: date) -> dict[str, Any]:
    state = agent_db.read_memory(user_id, bot_key)
    if state is None:
        raise ExportFailed("A bot's memory could not be read, so nothing was exported.")
    phrases = memory.forgotten(state)

    def kept(line: str) -> bool:
        return bool(line.strip()) and not memory.names_forgotten(line, phrases)

    notes = [
        masked(line)
        for line in state.notes.splitlines()
        if kept(line) and not memory.is_struck(line) and not memory.is_expired(line, today)
    ]
    return {
        "notes": notes,
        "archive": [masked(line) for line in state.archive.splitlines() if kept(line)],
    }


def _history(rows: Sequence[agent_transfer_db.SkillHistoryRow]) -> list[dict[str, Any]]:
    return [
        {
            "at": iso(row.at),
            "actor": row.actor,
            "summary": masked(row.summary),
            "before": None if row.before is None else masked(row.before),
            "after": None if row.after is None else masked(row.after),
        }
        for row in rows[-package.MAX_HISTORY :]
    ]


def _skills(user_id: str, bot_key: int) -> list[dict[str, Any]]:
    skills = agent_db.list_learned_skills(user_id, bot_key)
    if skills is None:
        raise ExportFailed("A bot's skills could not be read, so nothing was exported.")
    history = agent_transfer_db.skill_history(user_id, bot_key)
    found = []
    for number, skill in enumerate(skills, start=1):
        name = skill.name if memory.mask(skill.name) == skill.name else f"redacted-skill-{number}"
        found.append(
            {
                "name": name,
                "description": masked(skill.description),
                "body": masked(skill.body),
                "enabled": skill.enabled,
                "history": _history([row for row in history if row.name == skill.name]),
            }
        )
    return found


def _calls(user_id: str, bot_id: int | None) -> list[dict[str, Any]]:
    own = agent_transfer_db.bot_calls(user_id, bot_id, package.MAX_CALLS)
    titles = agent_db.conversation_titles(
        user_id, (call.conversation_id for call in own if call.conversation_id is not None)
    )
    lines = [
        {
            "at": iso(call.at),
            "tool": call.tool,
            "line": masked(journal.args_line(call.args)),
            "outcome": journal.outcome(call),
            "paper": call.paper,
            "order_ids": [masked(str(order_id)) for order_id in call.order_ids or []],
            "chat": masked(titles.get(call.conversation_id or 0) or "") or None,
        }
        for call in own
    ]
    brought = agent_transfer_db.imported_calls(user_id, bot_id, limit=package.MAX_CALLS)
    lines += [
        {
            "at": iso(call.at),
            "tool": call.tool,
            "line": masked(call.line),
            "outcome": call.outcome,
            "paper": call.paper,
            "order_ids": [masked(str(order_id)) for order_id in call.order_ids or []],
            "chat": call.chat,
        }
        for call in brought
    ]
    lines.sort(key=lambda line: str(line["at"]))
    return lines[-package.MAX_CALLS :]


def _routines(user_id: str, bot_id: int | None) -> list[dict[str, Any]]:
    stored = agent_db.list_routines(user_id, bot_id)
    if stored is None:
        raise ExportFailed("A bot's routines could not be read, so nothing was exported.")
    return [
        {
            "name": masked(routine["name"]),
            "task": masked(routine["task"] or ""),
            "trigger": routine["trigger"],
            "schedule": routine["schedule"],
            "event": routine["event"],
            "kind": routine["kind"],
            "code": None if routine["code"] is None else masked(routine["code"]),
            "check": routine["check"],
            "time_limit": routine["time_limit"],
            "ai_runs_per_day": routine["ai_runs_per_day"],
            "enabled": routine["enabled"],
            "web_search": (routine["options"] or {}).get("web_search", True) is not False,
            "may_trade": bool((routine["options"] or {}).get("may_trade")),
        }
        for routine in stored
    ]


def _watches(user_id: str, bot_id: int | None) -> list[dict[str, Any]]:
    stored = agent_db.active_watches_of(user_id, bot_id)
    if stored is None:
        raise ExportFailed("A bot's watches could not be read, so nothing was exported.")
    return [
        {
            "symbol": watch["symbol"],
            "exchange": watch["exchange"],
            "condition": watch["condition"],
            "level": watch["level"],
            "note": masked(watch["note"]),
            "expires_at": watch["expires_at"],
        }
        for watch in stored
        if watch["condition"] in PRICE_CONDITIONS
    ][: package.MAX_WATCHES]


def _masked_json(value: Any) -> Any:
    if isinstance(value, str):
        return masked(value)
    if isinstance(value, list):
        return [_masked_json(item) for item in value]
    if isinstance(value, dict):
        return {key: _masked_json(item) for key, item in value.items()}
    return value


def _chats(user_id: str, bot_key: int, budget: list[int]) -> list[dict[str, Any]]:
    """The bot's chats, every message naming a forgotten phrase left out; ``budget`` counts
    the chats and messages the file may still hold."""
    state = agent_db.read_memory(user_id, bot_key)
    phrases = memory.forgotten(state) if state is not None else []
    found = []
    for conversation, messages in agent_transfer_db.bot_chats(user_id, _bot_id(bot_key)):
        if budget[0] <= 0 or budget[1] <= 0:
            break
        kept = [m for m in messages if not memory.names_forgotten(m.content or "", phrases)]
        kept = kept[: budget[1]]
        budget[0] -= 1
        budget[1] -= len(kept)
        found.append(
            {
                "title": masked(conversation.title or "") or None,
                "surface": conversation.surface,
                "created_at": iso(conversation.created_at),
                "messages": [
                    {
                        "role": message.role,
                        "content": masked(message.content or "")[: package.MAX_MESSAGE_CHARS],
                        "origin": message.origin,
                        "created_at": iso(message.created_at),
                        "tools": _masked_json(redact(message.tools)) if message.tools else None,
                    }
                    for message in kept
                ],
            }
        )
    return found


def _bot_documents(
    user_id: str, row: Mapping[str, Any], key: str, scope: Scope, budget: list[int]
) -> dict[str, Any]:
    bot_key = memory.owner_bot(row["id"])
    profile, switches = _profile(row)
    documents: dict[str, Any] = {
        "bot.json": {
            "key": key,
            "builtin": row["id"] is None,
            "profile": profile,
            "switches": switches,
        },
        "skills.json": _skills(user_id, bot_key),
        "routines.json": _routines(user_id, _bot_id(bot_key)),
        "watches.json": _watches(user_id, _bot_id(bot_key)),
    }
    if scope.memory:
        documents["memory.json"] = _memory(user_id, bot_key, journal.today())
        documents["journal.json"] = {"calls": _calls(user_id, _bot_id(bot_key))}
    if scope.chats:
        documents["chats.json"] = _chats(user_id, bot_key, budget)
    return documents


_SECRET_PARAM = re.compile(r"(?i)key|token|secret|pass|auth|sig|session|credential")


def portable_url(url: str) -> str:
    """A connector's address without a user, a key-like parameter or a fragment; empty when
    what is left still looks like a key."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    query = urlencode(
        [(name, value) for name, value in parse_qsl(parts.query) if not _SECRET_PARAM.search(name)]
    )
    host = parts.hostname or ""
    netloc = f"{host}:{parts.port}" if parts.port else host
    cleaned = urlunsplit((parts.scheme, netloc, parts.path, query, ""))
    return cleaned if masked(cleaned) == cleaned else ""


def _connectors(only: frozenset[str] | None) -> list[dict[str, Any]]:
    try:
        rows = store.read_rows()
    except SQLAlchemyError as exc:
        raise ExportFailed("The connectors could not be read, so nothing was exported.") from exc
    return [
        {
            "key": row.key,
            "source": row.source,
            "module_slug": row.module_slug,
            "title": masked(row.title),
            "url": portable_url(row.url) if row.source == store.SOURCE_CUSTOM else "",
            "description": masked(row.description),
            "use_for": masked(row.use_for),
            "header_names": list(row.header_names),
            "auth_method": row.auth_method,
            "tool_permissions": dict(row.tool_permissions),
            "default_permission": row.default_permission,
            "enabled": row.enabled,
        }
        for row in rows
        if only is None or row.key in only
    ]


def _packs(only: frozenset[str] | None) -> dict[str, str]:
    stored = agent_db.list_uploaded_skills(files=True)
    if stored is None:
        raise ExportFailed("The uploaded skills could not be read, so nothing was exported.")
    return {
        f"skills/{pack['name']}/{path}": masked(text)
        for pack in stored
        if only is None or pack["name"] in only
        for path, text in sorted(pack["files"].items())
    }


def _builtin(user_id: str) -> dict[str, Any]:
    try:
        found = bots.payload(None, user_id)
    except bots.BotUnreadable as exc:
        raise ExportFailed("The built-in bot could not be read, so nothing was exported.") from exc
    if found is None:
        raise ExportFailed("The built-in bot could not be read, so nothing was exported.")
    return found


def _rows(user_id: str, scope: Scope) -> list[dict[str, Any]]:
    """The bots an export holds, the built-in bot (id None) first."""
    if scope.bot_key == memory.BUILTIN_BOT:
        return [_builtin(user_id)]
    listed = agent_db.list_bots(user_id)
    if scope.bot_key is None:
        return [_builtin(user_id), *listed[: package.MAX_BOTS - 1]]
    return [row for row in listed if row["id"] == scope.bot_key]


def _counts(entries: Mapping[str, Any], packs: int) -> dict[str, int]:
    def total(name: str, size: Any = len) -> int:
        return sum(size(value) for path, value in entries.items() if path.endswith(f"/{name}"))

    return {
        "bots": total("bot.json", lambda _value: 1),
        "facts": total("memory.json", lambda value: len(value["notes"])),
        "skills": total("skills.json"),
        "uploaded": packs,
        "routines": total("routines.json"),
        "watches": total("watches.json"),
        "calls": total("journal.json", lambda value: len(value["calls"])),
        "chats": total("chats.json"),
        "messages": total("chats.json", lambda value: sum(len(chat["messages"]) for chat in value)),
    }


def _file_name(rows: Sequence[Mapping[str, Any]], scope: Scope, today: date) -> str:
    if scope.bot_key is None:
        return f"openalgo-agent-{today.isoformat()}.zip"
    name = str(rows[0]["name"])
    slug = "-".join(re.findall(r"[a-z0-9]+", masked(name).lower()))[:40].strip("-") or "bot"
    return f"openalgo-bot-{slug}-{today.isoformat()}.zip"


def _zipped(entries: Mapping[str, Any]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, value in entries.items():
            text = (
                value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=1)
            )
            archive.writestr(path, text)
    return buffer.getvalue()


def _reach(rows: Sequence[Mapping[str, Any]], scope: Scope) -> frozenset[str] | None:
    """The connectors a one-bot file carries: its allow-list, or every connector on."""
    if scope.bot_key is None:
        return None
    allowed = rows[0].get("connectors")
    if allowed is not None:
        return frozenset(allowed)
    return frozenset(row.key for row in store.read_rows() if row.enabled)


def _entries(user_id: str, rows: Sequence[Mapping[str, Any]], scope: Scope) -> dict[str, Any]:
    budget = [package.MAX_CHATS, package.MAX_MESSAGES]
    entries: dict[str, Any] = {}
    skills_on: set[str] = set()
    for number, row in enumerate(rows):
        key = package.BUILTIN_KEY if row["id"] is None else f"bot-{number}"
        for name, document in _bot_documents(user_id, row, key, scope, budget).items():
            entries[f"bots/{key}/{name}"] = document
        skills_on.update(entries[f"bots/{key}/bot.json"]["switches"]["skills"])
    entries["connectors.json"] = {"connectors": _connectors(_reach(rows, scope))}
    if scope.bot_key is None:
        entries["settings.json"] = {"settings": settings_policy.exported()}
    entries.update(_packs(None if scope.bot_key is None else frozenset(skills_on)))
    return entries


def export(user_id: str, scope: Scope) -> Exported:
    """The agent file for ``scope``.

    Raises:
        ExportFailed: Something it holds could not be read; nothing is returned.
        LookupError: ``scope`` names a bot ``user_id`` does not have.
    """
    rows = _rows(user_id, scope)
    if not rows:
        raise LookupError(agent_db.BOT_NOT_FOUND)
    try:
        entries = _entries(user_id, rows, scope)
    except SQLAlchemyError as exc:
        raise ExportFailed("The agent's store could not be read, so nothing was exported.") from exc
    packs = {path.split("/")[1] for path in entries if path.startswith("skills/")}
    manifest = {
        "format": package.FORMAT,
        "version": package.VERSION,
        "openalgo_version": get_version(),
        "exported_at": iso(datetime.now(UTC).replace(tzinfo=None)),
        "scope": "all" if scope.bot_key is None else "bot",
        "chats": scope.chats,
        "counts": _counts(entries, len(packs)),
    }
    name = _file_name(rows, scope, journal.today())
    return Exported(name, _zipped({"manifest.json": manifest, **entries}))


def summary(user_id: str) -> dict[str, Any]:
    """What an export of everything would hold, counted, for the page to show before it is made.

    Raises:
        ExportFailed: The store could not be read.
    """
    try:
        listed = agent_db.list_bots(user_id)
        totals = agent_transfer_db.chat_totals(user_id)
        uploaded = agent_db.uploaded_skill_names()
        custom = [row for row in store.read_rows() if row.source == store.SOURCE_CUSTOM]
    except SQLAlchemyError as exc:
        raise ExportFailed("The agent's store could not be read.") from exc
    return {
        "bots": len(listed) + 1,
        "uploaded": len(uploaded or []),
        "connectors": len(custom),
        "chats": {"count": totals.chats, "messages": totals.messages, "bytes": totals.bytes},
    }
