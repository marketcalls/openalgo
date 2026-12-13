"""Another assistant's export: the prompt that asks for it, and reading its reply.

The trader pastes :data:`PROMPT` into any assistant, which answers with one JSON
object in the ``openalgo.assistant`` format. A reply copied out of a chat window
is often damaged: a code fence around it, words before or after, curly quotes,
a comma before a closing bracket. :func:`document` repairs those, one at a time,
and stops at the first version that reads.

SECURITY: a reply that carries a field named like a credential is refused
whole, and every text is masked as an export's is. What it brings becomes notes,
skills that start off and routines that start paused: nothing in it is ever an
instruction the agent acts on unread.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator, Mapping
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from database import agent_db
from services.agent import bots, learned_skills, memory, routines
from services.agent.skills.loader import SKILL_FILE
from services.agent.transfer import package, skill_packs
from services.agent.transfer.package import FileRefused, masked

FORMAT = "openalgo.assistant"
VERSION = 1
MAX_REPLY_BYTES = 2 * 1024 * 1024
MAX_ITEMS = 500
IST_NAMES = frozenset({"asia/kolkata", "asia/calcutta", "ist", "india", "utc+5:30", "+05:30"})
IST = ZoneInfo("Asia/Kolkata")

PROMPT = """I am moving to a new trading assistant, OpenAlgo. Write down everything it should \
know about me and about how you work for me, as one JSON object in exactly the format \
below. Reply with the JSON only, in one code block.

Rules:
- Never include an API key, token, password, cookie, account number or any other \
credential. Leave them out completely.
- Copy my standing instructions and my skills word for word. Do not summarise them.
- Write one memory or fact per item, in plain words.
- Leave out any field you have nothing for.

{
  "format": "openalgo.assistant",
  "version": 1,
  "assistant": "<your name>",
  "bots": [
    {
      "name": "<the name I call you; one entry for each assistant or profile I set up>",
      "job": "<one line: what you do for me>",
      "instructions": "<my standing instructions to you, word for word>",
      "memories": ["<one thing you remember about me or my trading>"],
      "facts": ["<one fact about me: markets, instruments, risk limits, style, hours>"],
      "handover": "<a note to the new assistant: what we were working on, what is open, \
what to watch>",
      "skills": [
        {
          "name": "<short-name-with-hyphens>",
          "description": "<Use when ...>",
          "instructions": "<the skill, word for word>"
        }
      ],
      "routines": [
        {
          "name": "<name>",
          "instruction": "<what it does, word for word>",
          "cron": "<five-field cron line>",
          "schedule_words": "<the schedule in words>",
          "time_zone": "<time zone, such as Asia/Kolkata>",
          "paused": false
        }
      ],
      "apps": [
        {"name": "<an app or service I connected>", "address": "<its MCP server address, if \
it has one>"}
      ]
    }
  ]
}
"""

NOT_JSON = (
    "OpenAlgo could not read the reply as the format the prompt asks for. Copy the "
    "assistant's whole reply again, or ask it for the JSON only."
)

_CREDENTIAL_KEY = re.compile(
    r"(?i)(api[_-]?key|apikey|secret|passw(or)?d|passwd|token|bearer|authori[sz]ation|cookie|"
    r"private[_-]?key|credential|session[_-]?id|otp|pin\b|totp)"
)
_FENCE = re.compile(r"```[a-zA-Z]*[ \t]*\n(.*?)```", re.DOTALL)
_TRAILING_COMMA = re.compile(r",(\s*[}\]])")
_QUOTES = str.maketrans({"“": '"', "”": '"', "„": '"', "‘": "'", "’": "'"})
_SLUG = re.compile(r"[a-z0-9]+")


def _fenced(text: str) -> str:
    for match in _FENCE.finditer(text):
        if "{" in match.group(1):
            return match.group(1).strip()
    return text


def _first_object(text: str) -> str:
    """The first balanced ``{...}`` in ``text``, strings respected; ``text`` when there is none."""
    start = text.find("{")
    if start < 0:
        return text
    depth, in_string, escaped = 0, False, False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            escaped = char == "\\" and not escaped
            in_string = not (char == '"' and not escaped)
            continue
        if char == '"':
            in_string, escaped = True, False
        elif char in "{}":
            depth += 1 if char == "{" else -1
            if depth == 0:
                return text[start : index + 1]
    return text[start:]


_REPAIRS: tuple[Callable[[str], str], ...] = (
    _fenced,
    _first_object,
    lambda text: text.translate(_QUOTES),
    _first_object,
    lambda text: _TRAILING_COMMA.sub(r"\1", text),
)


def _attempts(text: str) -> Iterator[str]:
    current = text.lstrip("﻿").strip()
    yield current
    for repair in _REPAIRS:
        current = repair(current)
        yield current


def document(text: str) -> dict[str, Any]:
    """The reply as a JSON object, chat-window damage repaired.

    Raises:
        FileRefused: Nothing in it reads as one.
    """
    for attempt in _attempts(text):
        try:
            found = json.loads(attempt)
        except json.JSONDecodeError:
            continue
        if isinstance(found, dict):
            return found
    raise FileRefused(NOT_JSON)


def credential_field(value: Any, depth: int = 0) -> str | None:
    """The name of the first field in ``value`` named like a credential, else None."""
    if depth > 20:
        return "a field nested too deep"
    if isinstance(value, dict):
        for key, item in value.items():
            if _CREDENTIAL_KEY.search(str(key)):
                return str(key)
            found = credential_field(item, depth + 1)
            if found:
                return found
    if isinstance(value, list):
        for item in value:
            found = credential_field(item, depth + 1)
            if found:
                return found
    return None


class _Reader:
    """Reads loosely, as a reply from a chat is written: a wrong type is skipped, a long
    text cut, and both are counted for the review."""

    def __init__(self, source: str, today: date, now: datetime) -> None:
        self.source = source
        self.today = today
        self.now = now
        self.hidden = 0
        self.left_out: list[str] = []

    def text(self, value: Any, limit: int) -> str:
        if not isinstance(value, str | int | float) or isinstance(value, bool):
            return ""
        raw = str(value).strip()
        shown = masked(raw)
        if shown != raw:
            self.hidden += 1
        return shown[:limit].strip()

    def texts(self, value: Any, limit: int) -> list[str]:
        items = value if isinstance(value, list) else [value] if isinstance(value, str) else []
        found = [self.text(item, limit) for item in items[:MAX_ITEMS]]
        return [item for item in found if item]

    def entry(self, fact: str) -> str:
        words = " ".join(fact.split())[: memory.MAX_ENTRY_CHARS]
        source = memory.imported_source(self.source)
        return f"- {self.today.isoformat()} · {source} · {words}"


def _profile(
    raw: Mapping[str, Any], reader: _Reader, fallback: str, instructions: str
) -> dict[str, Any]:
    name = reader.text(raw.get("name"), bots.NAME_CHARS) or fallback
    if len(instructions) > bots.INSTRUCTIONS_CHARS:
        reader.left_out.append(
            f"The instructions of {name} were longer than {bots.INSTRUCTIONS_CHARS:,} "
            "characters; the whole text is in its memory archive."
        )
    profile = bots.checked(
        {
            "name": " ".join(name.split()),
            "description": reader.text(raw.get("job"), bots.DESCRIPTION_CHARS) or None,
            "instructions": instructions[: bots.INSTRUCTIONS_CHARS] or None,
        },
        creating=True,
    )
    profile["connectors"] = []
    return profile


def _memory(raw: Mapping[str, Any], reader: _Reader) -> tuple[list[str], list[str]]:
    facts = reader.texts(raw.get("memories"), 5_000) + reader.texts(raw.get("facts"), 5_000)
    notes: list[str] = []
    for fact in facts:
        line = reader.entry(fact)
        if not any(memory.same_fact(memory.fact_of(line), memory.fact_of(o)) for o in notes):
            notes.append(line)
    archive: list[str] = []
    handover = reader.text(raw.get("handover"), 50_000)
    if handover:
        notes.append(reader.entry(f"Handover note from {reader.source}: {handover}"))
        if len(handover) > memory.MAX_ENTRY_CHARS - 40:
            archive += [reader.entry(line) for line in memory.note_lines(handover) if line.strip()]
    return notes, archive


def _slug(name: str) -> str:
    return "-".join(_SLUG.findall(name.lower()))[: learned_skills.MAX_NAME_CHARS].strip("-")


def _pack(name: str, description: str, body: str) -> package.SkillPack:
    text = f"---\nname: {name}\ndescription: {json.dumps(description)}\n---\n\n{body}\n"
    return skill_packs.pack_of({SKILL_FILE: text}, name)


def _skill(
    raw: Any, reader: _Reader, kept: list[package.LearnedSkill]
) -> package.LearnedSkill | package.SkillPack | None:
    fields = raw if isinstance(raw, dict) else {}
    name = _slug(reader.text(fields.get("name"), 200))
    body = reader.text(fields.get("instructions") or fields.get("body"), 200_000)
    description = reader.text(fields.get("description"), learned_skills.MAX_DESCRIPTION_CHARS)
    description = description or f"Use when {name.replace('-', ' ')}."
    if not name or not body:
        return None
    if len(body) > learned_skills.MAX_BODY_CHARS or len(kept) >= learned_skills.MAX_SKILLS:
        return _pack(name, description, body)
    taken = {learned_skills.folded(skill.name) for skill in kept}
    for number in range(1, 100):
        candidate = name if number == 1 else f"{name[:60]}-{number}"
        if learned_skills.folded(candidate) not in taken:
            checked = learned_skills.checked(candidate, description, body)
            return package.LearnedSkill(checked.name, checked.description, checked.body)
    return None


def _skills(
    raw: Mapping[str, Any], reader: _Reader
) -> tuple[list[package.LearnedSkill], list[package.SkillPack]]:
    learned: list[package.LearnedSkill] = []
    packs: list[package.SkillPack] = []
    listed = _listed(raw, "skills")
    for number, entry in enumerate(listed[:MAX_ITEMS], start=1):
        try:
            found = _skill(entry, reader, learned)
        except (learned_skills.SkillRefusal, FileRefused) as refusal:
            reader.left_out.append(f"Skill {number} was left out: {refusal}")
            continue
        if isinstance(found, package.LearnedSkill):
            learned.append(found)
        elif found is not None:
            packs.append(found)
    return learned, packs


def ist_cron(line: str, zone_name: str, now: datetime) -> str | None:
    """A cron line read in ``zone_name`` as the same times in IST, or None when no one
    line says it (a minute list, or a day that moves with the zone)."""
    if zone_name.strip().lower() in IST_NAMES or not zone_name.strip():
        return line
    try:
        zone = ZoneInfo(zone_name.strip())
    except (ZoneInfoNotFoundError, ValueError):
        return None
    there = zone.utcoffset(now)
    if there is None:
        return None
    shift = 330 - int(there.total_seconds() // 60)
    fields = line.split()
    if len(fields) != 5:
        return None
    if fields[1] == "*" and fields[2:] == ["*", "*", "*"] and shift % 60 == 0:
        return line
    if not fields[0].isdigit():
        return None
    hours = fields[1].split(",")
    if not all(hour.isdigit() for hour in hours):
        return None
    times = [int(hour) * 60 + int(fields[0]) + shift for hour in hours]
    if any(not 0 <= at < 1440 for at in times) and fields[2:] != ["*", "*", "*"]:
        return None
    moved = sorted({(at % 1440) // 60 for at in times})
    return " ".join([str(times[0] % 60), ",".join(map(str, moved)), *fields[2:]])


def _schedule(fields: Mapping[str, Any], reader: _Reader) -> str | None:
    zone = reader.text(fields.get("time_zone"), 60)
    cron = reader.text(fields.get("cron"), 120)
    if cron:
        return ist_cron(cron, zone, reader.now)
    words = reader.text(fields.get("schedule_words"), 200)
    if words and (not zone or zone.lower() in IST_NAMES):
        return words
    return None


def _routine(raw: Any, reader: _Reader) -> package.Routine | None:
    fields = raw if isinstance(raw, dict) else {}
    name = reader.text(fields.get("name"), routines.NAME_CHARS) or "Imported routine"
    task = reader.text(fields.get("instruction") or fields.get("task"), routines.TASK_CHARS)
    schedule = _schedule(fields, reader)
    if not task or schedule is None:
        when = reader.text(fields.get("cron") or fields.get("schedule_words"), 200) or "no time"
        zone = reader.text(fields.get("time_zone"), 60)
        reader.left_out.append(
            f'The routine "{name}" ({when}{", " + zone if zone else ""}) could not be read as '
            "an OpenAlgo schedule in IST, so it is in the bot's memory archive to set up again."
        )
        return None
    values = {
        "name": name,
        "task": task,
        "trigger": "schedule",
        "schedule": schedule,
        "kind": "ai",
        "enabled": False,
        "options": {"web_search": True, "trading_enabled": False},
    }
    try:
        checked = routines.checked(values, creating=True, now_utc=reader.now)
    except routines.RoutineRefusal as refusal:
        reader.left_out.append(f'The routine "{name}" was left out: {refusal}')
        return None
    return package.Routine(checked["name"], checked)


def _apps(raw: Mapping[str, Any], reader: _Reader) -> list[package.Connector]:
    found = []
    listed = _listed(raw, "apps")
    for entry in listed[:MAX_ITEMS]:
        fields = entry if isinstance(entry, dict) else {}
        name = reader.text(fields.get("name"), 80)
        address = reader.text(fields.get("address") or fields.get("url"), 2_048)
        if not address.startswith("https://"):
            if name:
                reader.left_out.append(f"{name} has no server address: connect it again here.")
            continue
        found.append(
            package.Connector(
                key=_slug(name or address).replace("-", "_")[:26] or "connector",
                source="custom",
                module_slug=None,
                title=name or address[:80],
                url=address,
                description=f"Connected in {reader.source}.",
                use_for="",
                header_names=(),
                auth_method=None,
            )
        )
    return found


def _routines(raw: Mapping[str, Any], reader: _Reader) -> tuple[list[package.Routine], list[str]]:
    """The routines that read as OpenAlgo schedules, and archive lines for the rest."""
    listed = _listed(raw, "routines")
    kept: list[package.Routine] = []
    unread: list[str] = []
    for entry in listed[:MAX_ITEMS]:
        routine = _routine(entry, reader)
        if routine is not None and len(kept) < agent_db.ROUTINES_PER_BOT:
            kept.append(routine)
        else:
            text = masked(json.dumps(entry, ensure_ascii=False))[:900]
            unread.append(reader.entry(f"Routine to set up again: {text}"))
    return kept, unread


def _bot(
    raw: Mapping[str, Any], number: int, reader: _Reader
) -> tuple[package.Bot, list[package.SkillPack]]:
    instructions = reader.text(raw.get("instructions"), 100_000)
    fallback = reader.source if number == 1 else f"{reader.source} {number}"
    profile = _profile(raw, reader, fallback, instructions)
    notes, archive = _memory(raw, reader)
    if len(instructions) > bots.INSTRUCTIONS_CHARS:
        archive += [reader.entry(line) for line in memory.note_lines(instructions) if line.strip()]
    learned, packs = _skills(raw, reader)
    kept, unread = _routines(raw, reader)
    bot = package.Bot(
        key=f"bot-{number}",
        builtin=False,
        profile=profile,
        notes=tuple(notes),
        archive=tuple(archive + unread),
        skills=tuple(learned),
        routines=tuple(kept),
    )
    return bot, packs


def _listed(raw: Mapping[str, Any], name: str) -> list[Any]:
    found = raw.get(name)
    return found if isinstance(found, list) else []


def _bot_entries(top: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    listed = top.get("bots")
    entries: list[Mapping[str, Any]]
    if isinstance(listed, list):
        entries = [entry for entry in listed if isinstance(entry, dict)]
    else:
        entries = [top]
    if not entries:
        raise FileRefused("The reply holds no assistant to import. Ask it again with the prompt.")
    if len(entries) > bots.MAX_BOTS:
        raise FileRefused(
            f"The reply holds {len(entries)} assistants; at most {bots.MAX_BOTS} come in."
        )
    return entries


def _checked_top(top: Mapping[str, Any]) -> None:
    fmt = top.get("format")
    if fmt is not None and fmt != FORMAT:
        raise FileRefused(NOT_JSON)
    version = top.get("version")
    if version is not None and version != VERSION:
        raise FileRefused("The reply says it is a newer format. Update OpenAlgo, then try again.")
    field = credential_field(top)
    if field:
        raise FileRefused(
            f'The reply holds a credential (the field "{field[:60]}"), so nothing in it was '
            "imported. Ask the assistant again without keys, tokens or passwords, or delete "
            "that field from the reply."
        )


def assistant_file(data: bytes, sha256: str, now: datetime, today: date) -> package.Package:
    """Another assistant's reply, repaired, refused if it holds a credential, and mapped.

    Raises:
        FileRefused: It is too large, not JSON, not this format, or holds a credential.
    """
    if len(data) > MAX_REPLY_BYTES:
        raise FileRefused("The reply is over 2 MB. Ask the assistant for a shorter export.")
    top = document(data.decode("utf-8", errors="replace"))
    _checked_top(top)
    source = " ".join(str(top.get("assistant") or "").split())[:60] or "another assistant"
    reader = _Reader(masked(source), today, now)
    found: list[package.Bot] = []
    packs: list[package.SkillPack] = []
    connectors: list[package.Connector] = []
    for number, raw in enumerate(_bot_entries(top), start=1):
        bot, bot_packs = _bot(raw, number, reader)
        found.append(bot)
        packs += bot_packs
        connectors += _apps(raw, reader)
    if reader.hidden:
        reader.left_out.append(f"{reader.hidden} value(s) that looked like keys were hidden.")
    return package.Package(
        kind=package.KIND_ASSISTANT,
        label=reader.source,
        sha256=sha256,
        bots=tuple(found),
        packs=tuple(packs),
        connectors=tuple(connectors),
        left_out=tuple(dict.fromkeys(reader.left_out)),
    )
