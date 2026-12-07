"""A bot as a file the trader keeps, or gives to another OpenAlgo.

The file is the bot's definition: its name, look, job, instructions, tool
list and skills, and its notes only when the trader asks for them. Its ids,
model, connectors, trading and paper switches, chats, journal, archive and
history never go in, and an import keeps only the fields it knows.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from database import agent_db
from services.agent import bots, learned_skills, memory

FORMAT = "openalgo.bot"
VERSION = 1
MAX_BYTES = 1_000_000
IMPORTED = "Imported from a file"

_PROFILE = ("name", "description", "instructions", "color", "face_color", "shape")
_MASKED = ("name", "description", "instructions")


class FileRefusal(ValueError):
    """The file is not a bot this OpenAlgo can import; the message says why."""


@dataclass(frozen=True)
class Imported:
    """A bot file, checked: what an import stores."""

    values: dict[str, Any]
    skills: tuple[agent_db.LearnedSkill, ...]
    notes: str


def file_name(name: str) -> str:
    """The download's name: the bot's name as lowercase words joined by hyphens."""
    slug = "-".join(re.findall(r"[a-z0-9]+", name.lower()))[:40].strip("-")
    return f"{slug or 'bot'}.openalgo-bot.json"


def _skill_name(name: str, number: int) -> str:
    """A skill's name for the file; one shaped like a credential is replaced, since a
    masked name is not a name an import accepts."""
    return name if memory.mask(name) == name else f"redacted-skill-{number}"


def exported(
    profile: Mapping[str, Any],
    skills: Sequence[agent_db.LearnedSkill],
    notes: str | None,
    *,
    today: date,
) -> dict[str, Any]:
    """The file for a bot: ``notes`` None leaves its memory out."""
    bot: dict[str, Any] = {field: profile.get(field) for field in _PROFILE}
    for field in _MASKED:
        if bot[field]:
            bot[field] = memory.mask(bot[field])
    bot["toolkits"] = profile.get("toolkits")
    bot["skills"] = [
        {
            "name": _skill_name(skill.name, number),
            "description": memory.mask(skill.description),
            "body": memory.mask(skill.body),
        }
        for number, skill in enumerate(skills, start=1)
    ]
    if notes is not None:
        bot["memory"] = memory.person_edit(notes)
    return {"format": FORMAT, "version": VERSION, "exported_on": today.isoformat(), "bot": bot}


def _document(raw: bytes) -> dict[str, Any]:
    if len(raw) > MAX_BYTES:
        raise FileRefusal(f"A bot file is at most {MAX_BYTES // 1_000_000} MB.")
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise FileRefusal("This is not a bot file: it is not JSON.") from None
    if not isinstance(document, dict) or document.get("format") != FORMAT:
        raise FileRefusal("This is not an OpenAlgo bot file.")
    version = document.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise FileRefusal("The file's version is not a whole number.")
    if version > VERSION:
        raise FileRefusal("This file was made by a newer OpenAlgo. Update, then import it again.")
    bot = document.get("bot")
    if not isinstance(bot, dict):
        raise FileRefusal("The file has no bot in it.")
    return bot


def _narrowed(raw: Any) -> list[str] | None:
    """The file's tool list without the toolkits this OpenAlgo does not have."""
    if raw is None:
        return None
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise FileRefusal("The bot's toolkits must be a list of names, or null for all of them.")
    known = bots.toolkit_choices()
    return sorted({key for key in raw if key in known})


def _profile(bot: Mapping[str, Any]) -> dict[str, Any]:
    profile: dict[str, Any] = {}
    for field in _PROFILE:
        value = bot.get(field)
        if value is not None and not isinstance(value, str):
            raise FileRefusal(f"The bot's {field} must be text.")
        profile[field] = memory.mask(value) if value and field in _MASKED else value
    profile["toolkits"] = _narrowed(bot.get("toolkits"))
    try:
        # SECURITY: an imported bot never trades, whatever the file says: its
        # instructions are someone else's words until the trader has read them.
        return bots.checked(profile, creating=True)
    except ValueError as exc:
        raise FileRefusal(f"The bot's {exc}.") from None


def _skills(raw: Any) -> tuple[agent_db.LearnedSkill, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise FileRefusal("The bot's skills must be a list.")
    if len(raw) > learned_skills.MAX_SKILLS:
        raise FileRefusal(f"A bot keeps at most {learned_skills.MAX_SKILLS} skills.")
    kept: list[agent_db.LearnedSkill] = []
    for number, entry in enumerate(raw, start=1):
        fields = entry if isinstance(entry, dict) else {}
        name, description, body = fields.get("name"), fields.get("description"), fields.get("body")
        if not (isinstance(name, str) and isinstance(description, str) and isinstance(body, str)):
            raise FileRefusal(f"Skill {number} needs a name, a description and its rules.")
        try:
            skill = learned_skills.checked(name, description, body)
        except learned_skills.SkillRefusal as refusal:
            raise FileRefusal(f"Skill {number}: {refusal}") from None
        if any(
            learned_skills.folded(other.name) == learned_skills.folded(skill.name) for other in kept
        ):
            raise FileRefusal(f"The file has two skills named like {skill.name}.")
        kept.append(skill)
    return tuple(kept)


def _notes(raw: Any) -> str:
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise FileRefusal("The bot's memory must be text.")
    try:
        return memory.person_edit(raw)
    except memory.MemoryRefusal as refusal:
        raise FileRefusal(str(refusal)) from None


def parsed(raw: bytes) -> Imported:
    """The bot in a file, checked by the rules a bot made here keeps.

    Raises:
        FileRefusal: The file is not a bot file, is from a newer OpenAlgo, or
            breaks a rule. The message says which.
    """
    bot = _document(raw)
    return Imported(_profile(bot), _skills(bot.get("skills")), _notes(bot.get("memory")))


def preview(imported: Imported) -> dict[str, Any]:
    """What an import would store, for the trader to read before importing."""
    values = imported.values
    return {
        **{field: values.get(field) for field in _PROFILE},
        "toolkits": values.get("toolkits"),
        "skills": [skill.name for skill in imported.skills],
        "memory_lines": len([line for line in imported.notes.splitlines() if line.strip()]),
    }
