"""Reading an ``openalgo.agent`` zip or an older one-bot file into a :class:`Package`.

Every field is read with its exact type and its cap, and checked by the rule
the same thing made here keeps: a bot by ``bots.checked``, a skill by
``learned_skills.checked``, a routine by ``routines.checked``. A routine or a
watch that no longer fits (a time passed) is left out with a sentence; any
other broken field refuses the whole file.

SECURITY: what a file says about trading (a bot's may-trade switch, a
routine's trading options) is read only as data for the review. No reader
returns a value that lets anything trade, run or call out.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from database import agent_db
from services.agent import bot_file, bots, learned_skills, memory, routines
from services.agent.mcp import registry
from services.agent.transfer import archive, package, skill_packs
from services.agent.transfer import fields as f
from services.agent.transfer.package import FileRefused

_BOT_PATH = re.compile(r"\Abots/(builtin|bot-[0-9]{1,3})/([a-z]+)\.json\Z")
_PACK_PATH = re.compile(r"\Askills/([^/]+)/(.+)\Z")
_TOP = frozenset({"manifest.json", "settings.json", "connectors.json"})
_DOCUMENTS = frozenset({"bot", "memory", "skills", "journal", "routines", "watches", "chats"})
_LINE_CHARS = memory.MAX_ENTRY_CHARS + 400
_PROFILE = ("name", "description", "instructions", "color", "face_color", "shape")
_SWITCHES = ("may_trade", "paper", "automations_on", "archived")
_CHAT_ROLES = ("user", "assistant")
_OUTCOMES = ("done", "failed", "blocked", "approved", "declined")
_MAX_SETTINGS = 100


def _wanted(path: str) -> bool:
    return path in _TOP or bool(_BOT_PATH.match(path) or _PACK_PATH.match(path))


def _json(raw: bytes, where: str) -> Any:
    try:
        return json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise f.refused(where, "is not JSON") from None


def _manifest(document: Any) -> dict[str, Any]:
    manifest = f.mapping(document, "manifest")
    if manifest.get("format") != package.FORMAT:
        raise FileRefused("This zip is not an OpenAlgo agent file: it has no OpenAlgo manifest.")
    version = manifest.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise FileRefused("The file's version is not a whole number, so nothing was imported.")
    if version > package.VERSION:
        raise FileRefused(
            "This file was made by a newer OpenAlgo. Update OpenAlgo, then import it again."
        )
    return manifest


def _profile(raw: Any, where: str, builtin: bool) -> dict[str, Any]:
    fields = f.mapping(raw, where)
    profile: dict[str, Any] = {
        name: f.optional_text(fields.get(name), f"{where} {name}", 6_000) for name in _PROFILE
    }
    if builtin:
        name = " ".join((profile["name"] or "").split())[: bots.NAME_CHARS]
        profile["name"] = name or bots.BUILTIN_NAME
    known = bots.toolkit_choices()
    toolkits = f.names(fields.get("toolkits"), f"{where} toolkits", 100)
    profile["toolkits"] = None if toolkits is None else sorted(set(toolkits) & set(known))
    try:
        checked = bots.checked(profile, creating=True)
    except ValueError as exc:
        raise f.refused(where, f"breaks a rule: {exc}") from None
    checked["connectors"] = f.names(fields.get("connectors"), f"{where} connectors", 100)
    return checked


def _switches(raw: Any, where: str) -> dict[str, Any]:
    fields = f.mapping(raw if raw is not None else {}, where)
    found: dict[str, Any] = {
        name: f.optional_flag(fields.get(name), f"{where} {name}") for name in _SWITCHES
    }
    found["skills"] = f.names(fields.get("skills"), f"{where} skills", 200) or []
    return found


def _lines(raw: Any, where: str, most: int) -> tuple[str, ...]:
    found = []
    for number, line in enumerate(f.items(raw, where, most), start=1):
        text = f.text(line, f"{where} line {number}", _LINE_CHARS)
        if "\n" in text or "\r" in text:
            raise f.refused(f"{where} line {number}", "holds more than one line")
        text = memory.one_line(text)
        if text.strip():
            found.append(text.rstrip())
    return tuple(found)


def _memory(raw: Any, where: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    fields = f.mapping(raw if raw is not None else {}, where)
    notes = _lines(fields.get("notes"), f"{where} notes", memory.MAX_LINES)
    archived = _lines(fields.get("archive"), f"{where} archive", package.MAX_ARCHIVE_LINES)
    return notes, archived


def _version_json(raw: Any, where: str) -> str | None:
    """A history row's before or after: the skill as JSON text, or None."""
    text = f.optional_text(raw, where, 20_000)
    if text is None:
        return None
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        raise f.refused(where, "is not a skill") from None
    if not (
        isinstance(value, dict)
        and isinstance(value.get("description"), str)
        and isinstance(value.get("body"), str)
    ):
        raise f.refused(where, "is not a skill")
    return json.dumps({"description": value["description"], "body": value["body"]}, sort_keys=True)


def _change(raw: Any, where: str) -> package.SkillChange:
    fields = f.mapping(raw, where)
    actor = fields.get("actor")
    if actor not in agent_db.SKILL_ACTORS:
        raise f.refused(f"{where} actor", "is not the bot, the trader or an undo")
    return package.SkillChange(
        at=f.moment(fields.get("at"), f"{where} time"),
        actor=str(actor),
        summary=f.text(fields.get("summary"), f"{where} summary", 1_000),
        before=_version_json(fields.get("before"), f"{where} before"),
        after=_version_json(fields.get("after"), f"{where} after"),
    )


def _skill(raw: Any, where: str) -> package.LearnedSkill:
    fields = f.mapping(raw, where)
    try:
        skill = learned_skills.checked(
            f.text(fields.get("name"), f"{where} name", learned_skills.MAX_NAME_CHARS),
            f.text(fields.get("description"), f"{where} description", 2_000),
            f.text(fields.get("body"), f"{where} rules", 20_000),
        )
    except learned_skills.SkillRefusal as refusal:
        raise f.refused(where, f"breaks a rule: {refusal}") from None
    history = f.items(fields.get("history"), f"{where} history", package.MAX_HISTORY)
    return package.LearnedSkill(
        skill.name,
        skill.description,
        skill.body,
        tuple(_change(row, f"{where} change {n}") for n, row in enumerate(history, start=1)),
    )


def _skills(raw: Any, where: str) -> tuple[package.LearnedSkill, ...]:
    kept: list[package.LearnedSkill] = []
    listed = f.items(raw, where, learned_skills.MAX_SKILLS)
    for number, entry in enumerate(listed, start=1):
        skill = _skill(entry, f"{where} {number}")
        if any(learned_skills.folded(o.name) == learned_skills.folded(skill.name) for o in kept):
            raise f.refused(where, f"hold two skills named like {skill.name}")
        kept.append(skill)
    return tuple(kept)


def _call(raw: Any, where: str) -> package.Call:
    fields = f.mapping(raw, where)
    outcome = fields.get("outcome")
    if outcome not in _OUTCOMES:
        raise f.refused(f"{where} outcome", "is not one a journal shows")
    order_ids = f.names(fields.get("order_ids"), f"{where} orders", 20) or []
    return package.Call(
        at=f.moment(fields.get("at"), f"{where} time"),
        tool=f.text(fields.get("tool"), f"{where} tool", 120, required=True),
        line=f.text(fields.get("line"), f"{where} line", 2_000),
        outcome=str(outcome),
        paper=f.optional_flag(fields.get("paper"), f"{where} paper"),
        order_ids=tuple(f.text(order_id, f"{where} order", 120) for order_id in order_ids),
        chat=f.optional_text(fields.get("chat"), f"{where} chat", 300),
    )


def _calls(raw: Any, where: str) -> tuple[package.Call, ...]:
    fields = f.mapping(raw if raw is not None else {}, where)
    listed = f.items(fields.get("calls"), f"{where} calls", package.MAX_CALLS)
    return tuple(_call(entry, f"{where} call {n}") for n, entry in enumerate(listed, start=1))


def routine_values(fields: Mapping[str, Any], where: str) -> dict[str, Any]:
    """A routine's fields as ``routines.checked`` reads them for a new one: off, never trading."""
    values = {
        name: fields.get(name)
        for name in ("trigger", "schedule", "event", "kind", "code", "check", "time_limit")
    }
    values["name"] = f.text(fields.get("name"), f"{where} name", 200)
    values["task"] = f.text(fields.get("task"), f"{where} task", 20_000)
    if values["code"] is not None:
        values["code"] = f.text(values["code"], f"{where} code", 100_000)
    values["ai_runs_per_day"] = fields.get("ai_runs_per_day")
    values["enabled"] = False
    values["options"] = {
        "web_search": f.flag(fields.get("web_search"), f"{where} web search", default=True),
        "trading_enabled": False,
    }
    return values


def _routines(raw: Any, where: str, now: datetime) -> tuple[tuple[package.Routine, ...], list[str]]:
    kept: list[package.Routine] = []
    left_out: list[str] = []
    for number, entry in enumerate(f.items(raw, where, agent_db.ROUTINES_PER_BOT), start=1):
        fields = f.mapping(entry, f"{where} {number}")
        values = routine_values(fields, f"{where} {number}")
        try:
            checked = routines.checked(values, creating=True, now_utc=now)
        except routines.RoutineRefusal as refusal:
            left_out.append(f'The routine "{values["name"]}" was left out: {refusal}')
            continue
        if f.flag(fields.get("address_hidden"), f"{where} {number} address"):
            left_out.append(
                f'The routine "{checked["name"]}" comes off, the address of the page it watches '
                "missing its values: give it the real address before you turn it on."
            )
        kept.append(package.Routine(checked["name"], checked))
    return tuple(kept), left_out


def _watch(raw: Any, where: str) -> package.Watch:
    fields = f.mapping(raw, where)
    condition = fields.get("condition")
    if condition not in ("above", "below"):
        raise f.refused(f"{where} condition", "is not above or below")
    level = f.number(fields.get("level"), f"{where} level")
    if level <= 0:
        raise f.refused(f"{where} level", "is not a price above zero")
    return package.Watch(
        symbol=f.text(fields.get("symbol"), f"{where} symbol", 60, required=True),
        exchange=f.text(fields.get("exchange"), f"{where} exchange", 20, required=True),
        condition=str(condition),
        level=level,
        note=" ".join(f.text(fields.get("note"), f"{where} note", 500).split()) or "Check it.",
        expires_at=f.moment(fields.get("expires_at"), f"{where} end"),
    )


def _watches(raw: Any, where: str, now: datetime) -> tuple[tuple[package.Watch, ...], list[str]]:
    listed = f.items(raw, where, package.MAX_WATCHES)
    found = [_watch(entry, f"{where} {n}") for n, entry in enumerate(listed, start=1)]
    kept = tuple(watch for watch in found if watch.expires_at > now)
    ended = len(found) - len(kept)
    left_out = [f"{ended} watch(es) had ended, so they were left out."] if ended else []
    return kept, left_out


def _message(raw: Any, where: str) -> package.Message | None:
    fields = f.mapping(raw, where)
    if fields.get("role") not in _CHAT_ROLES:
        return None
    origin = fields.get("origin")
    tools = fields.get("tools")
    if tools is not None and not isinstance(tools, list):
        raise f.refused(f"{where} tools", "is not a list")
    return package.Message(
        role=str(fields["role"]),
        content=f.text(fields.get("content"), f"{where} text", package.MAX_MESSAGE_CHARS),
        origin=origin if origin in agent_db.MESSAGE_ORIGINS else None,
        created_at=f.moment(fields.get("created_at"), f"{where} time"),
        tools=tools,
    )


def _chats(raw: Any, where: str, budget: list[int]) -> tuple[package.Chat, ...]:
    found: list[package.Chat] = []
    for number, entry in enumerate(f.items(raw, where, budget[0]), start=1):
        here = f"{where} {number}"
        fields = f.mapping(entry, here)
        listed = f.items(fields.get("messages"), f"{here} messages", budget[1])
        budget[1] -= len(listed)
        messages = [_message(item, f"{here} message {n}") for n, item in enumerate(listed, 1)]
        found.append(
            package.Chat(
                title=f.optional_text(fields.get("title"), f"{here} title", 300),
                surface="chat",
                created_at=f.moment(fields.get("created_at"), f"{here} time"),
                messages=tuple(message for message in messages if message is not None),
            )
        )
    budget[0] -= len(found)
    return tuple(found)


def _bot(key: str, documents: Mapping[str, Any], now: datetime, budget: list[int]) -> package.Bot:
    where = "the built-in bot" if key == package.BUILTIN_KEY else f"bot {key}"
    head = f.mapping(documents.get("bot"), f"{where} profile")
    builtin = key == package.BUILTIN_KEY
    if f.flag(head.get("builtin"), f"{where} built-in flag") != builtin:
        raise f.refused(where, "is marked as the built-in bot in one place and not in another")
    notes, archived = _memory(documents.get("memory"), f"{where} memory")
    kept_routines, routines_out = _routines(documents.get("routines"), f"{where} routines", now)
    kept_watches, watches_out = _watches(documents.get("watches"), f"{where} watches", now)
    return package.Bot(
        key=key,
        builtin=builtin,
        profile=_profile(head.get("profile"), f"{where} profile", builtin),
        switches=_switches(head.get("switches"), f"{where} switches"),
        notes=notes,
        archive=archived,
        skills=_skills(documents.get("skills"), f"{where} skills"),
        calls=_calls(documents.get("journal"), f"{where} journal"),
        routines=kept_routines,
        watches=kept_watches,
        chats=_chats(documents.get("chats"), f"{where} chats", budget),
        left_out=tuple(routines_out + watches_out),
    )


def _bots(found: Mapping[str, bytes], now: datetime) -> tuple[package.Bot, ...]:
    grouped: dict[str, dict[str, Any]] = {}
    for path, raw in found.items():
        match = _BOT_PATH.match(path)
        if match is None or match.group(2) not in _DOCUMENTS:
            continue
        grouped.setdefault(match.group(1), {})[match.group(2)] = _json(raw, path)
    if len(grouped) > package.MAX_BOTS:
        raise FileRefused(
            f"The file holds {len(grouped)} bots; an import holds at most {package.MAX_BOTS}."
        )
    missing = sorted(key for key, documents in grouped.items() if "bot" not in documents)
    if missing:
        raise FileRefused(f"The file's {missing[0]} has no profile, so nothing was imported.")
    budget = [package.MAX_CHATS, package.MAX_MESSAGES]
    order = sorted(grouped, key=lambda key: (key != package.BUILTIN_KEY, len(key), key))
    return tuple(_bot(key, grouped[key], now, budget) for key in order)


def _packs(found: Mapping[str, bytes]) -> tuple[package.SkillPack, ...]:
    grouped: dict[str, dict[str, bytes]] = {}
    for path, raw in found.items():
        match = _PACK_PATH.match(path)
        if match is not None:
            grouped.setdefault(match.group(1), {})[match.group(2)] = raw
    if len(grouped) > skill_packs.MAX_PACKS:
        raise FileRefused(f"The file holds {len(grouped)} uploaded skills; at most 100 come in.")
    packs = []
    for name, files in sorted(grouped.items()):
        packs.extend(skill_packs.packs_in({f"{name}/{path}": raw for path, raw in files.items()}))
    return tuple(packs)


def _connector(raw: Any, where: str) -> package.Connector:
    fields = f.mapping(raw, where)
    source = fields.get("source")
    if source not in (registry.SOURCE_BUILTIN, registry.SOURCE_MODULE, registry.SOURCE_CUSTOM):
        raise f.refused(f"{where} source", "is not one OpenAlgo knows")
    auth = fields.get("auth_method")
    return package.Connector(
        key=f.text(fields.get("key"), f"{where} key", 64, required=True),
        source=str(source),
        module_slug=f.optional_text(fields.get("module_slug"), f"{where} module", 64),
        title=f.text(fields.get("title"), f"{where} title", 200),
        url=f.text(fields.get("url"), f"{where} address", 2_048),
        description=f.text(fields.get("description"), f"{where} description", 1_000),
        use_for=f.text(fields.get("use_for"), f"{where} note", 1_000),
        header_names=tuple(f.names(fields.get("header_names"), f"{where} headers", 20) or ()),
        auth_method=auth if isinstance(auth, str) and len(auth) <= 20 else None,
        address_hidden=f.flag(fields.get("address_hidden"), f"{where} address"),
    )


def _connectors(raw: Any) -> tuple[package.Connector, ...]:
    fields = f.mapping(raw if raw is not None else {}, "connector list")
    listed = f.items(fields.get("connectors"), "connector list", package.MAX_CONNECTORS)
    return tuple(_connector(entry, f"connector {n}") for n, entry in enumerate(listed, start=1))


def _settings(raw: Any) -> dict[str, Any]:
    fields = f.mapping(raw if raw is not None else {}, "settings")
    settings = f.mapping(fields.get("settings") or {}, "settings")
    if len(settings) > _MAX_SETTINGS:
        raise f.refused("settings", f"hold more than {_MAX_SETTINGS} values")
    return {str(key)[:80]: value for key, value in settings.items()}


def _label(manifest: Mapping[str, Any], bots_in: tuple[package.Bot, ...]) -> str:
    if manifest.get("scope") == "bot" and len(bots_in) == 1:
        return bots_in[0].name or "a bot"
    when = manifest.get("exported_at")
    day = when[:10] if isinstance(when, str) else ""
    return f"OpenAlgo export of {day}" if day else "OpenAlgo export"


def openalgo_file(data: bytes, sha256: str, now: datetime) -> package.Package:
    """An ``openalgo.agent`` zip, read and checked.

    Raises:
        FileRefused: It is not one, breaks a cap, or a field breaks a rule.
    """
    found = archive.unpacked(data, _wanted)
    if "manifest.json" not in found:
        raise FileRefused("This zip is not an OpenAlgo agent file: it has no manifest.")
    manifest = _manifest(_json(found["manifest.json"], "manifest"))
    bots_in = _bots(found, now)
    exported = manifest.get("exported_at")
    version = manifest.get("openalgo_version")
    return package.Package(
        kind=package.KIND_OPENALGO,
        label=_label(manifest, bots_in),
        sha256=sha256,
        bots=bots_in,
        packs=_packs(found),
        connectors=_connectors(_json(found["connectors.json"], "connector list"))
        if "connectors.json" in found
        else (),
        settings=_settings(_json(found["settings.json"], "settings"))
        if "settings.json" in found
        else {},
        exported_at=exported if isinstance(exported, str) and len(exported) <= 40 else None,
        openalgo_version=version if isinstance(version, str) and len(version) <= 40 else None,
        left_out=tuple(line for bot in bots_in for line in bot.left_out),
    )


def bot_file_v1(data: bytes, sha256: str) -> package.Package:
    """An older one-bot JSON file (``openalgo.bot`` version 1), read and checked.

    Raises:
        FileRefused: It is not one, or a field breaks a rule.
    """
    try:
        imported = bot_file.parsed(data)
    except bot_file.FileRefusal as refusal:
        raise FileRefused(str(refusal)) from None
    bot = package.Bot(
        key="bot-0",
        builtin=False,
        profile=dict(imported.values),
        notes=tuple(line for line in memory.note_lines(imported.notes) if line.strip()),
        skills=tuple(
            package.LearnedSkill(skill.name, skill.description, skill.body)
            for skill in imported.skills
        ),
    )
    return package.Package(
        kind=package.KIND_BOT_FILE, label=bot.name or "a bot", sha256=sha256, bots=(bot,)
    )
