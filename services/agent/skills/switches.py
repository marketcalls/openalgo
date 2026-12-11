"""What a bot's Skills settings show and change: each skill, whether it is on for
the bot, and what it costs every message while on.

The cost is the skill's lines in the SKILLS section, counted the way
:func:`services.agent.skills.catalog.tokens` counts. The first skill on also
brings the section's lead and the two skill tools' schemas, shown once as the
page's base cost. A skill that is off costs a message only its name, in the
SKILLS OFF line that lets the bot say which skill to turn on.
"""

from __future__ import annotations

import inspect
from typing import Any

from database import agent_db
from services.agent import bots
from services.agent.skills import catalog, registry
from services.agent.skills.loader import LoadedSkill, SkillError, load_skill, uploaded_skill
from services.agent.skills.prompt import base_text, entry
from services.agent.skills.uploads import UploadRefused, checked_pack
from utils.logging import get_logger

logger = get_logger(__name__)

NOT_READABLE = "OpenAlgo could not read this skill, so it cannot be turned on until it is fixed."


def base_tokens() -> int:
    """What the first skill on adds to every message: the section's lead and the tools."""
    from services.agent.tools.skills import SkillsToolkit

    schemas = " ".join(
        f"{tool.__name__} {inspect.getdoc(tool) or ''}"
        for tool in (SkillsToolkit.get_skill_instructions, SkillsToolkit.get_skill_reference)
    )
    return catalog.tokens(base_text()) + catalog.tokens(schemas)


def _row(skill: LoadedSkill | None, name: str, title: str, on: bool) -> dict[str, Any]:
    if skill is None:
        return {
            "name": name,
            "title": title,
            "description": NOT_READABLE,
            "on": on,
            "tokens": 0,
            "readable": False,
        }
    return {
        "name": name,
        "title": title,
        "description": skill.description,
        "on": on,
        "tokens": catalog.tokens(entry(skill)),
        "readable": True,
    }


def listing(bot: bots.Bot) -> dict[str, Any]:
    """Every skill for ``bot``'s Skills settings, the built-in ones first.

    Raises:
        RuntimeError: The uploaded skills could not be read.
    """
    rows: list[dict[str, Any]] = []
    for spec in registry.SKILLS:
        row = _row(load_skill(spec), spec.name, spec.title or spec.name, spec.name in bot.skills)
        rows.append(
            {
                **row,
                "source": catalog.BUILTIN,
                "surfaces": sorted(spec.surfaces),
                "toolkits": list(spec.toolkits),
            }
        )
    uploaded = agent_db.list_uploaded_skills(files=True)
    if uploaded is None:
        raise RuntimeError("The uploaded skills could not be read")
    for stored in uploaded:
        name = stored["name"]
        try:
            skill: LoadedSkill | None = uploaded_skill(
                catalog.uploaded_spec(name), stored["description"], stored["files"]
            )
        except SkillError:
            skill = None
        rows.append(
            {
                **_row(skill, name, name, name in bot.skills),
                "source": catalog.UPLOADED,
                "surfaces": sorted(catalog.UPLOADED_SURFACES),
                "toolkits": [],
                "revision": stored["revision"],
                "uploaded_at": stored["uploaded_at"],
                "size": stored["size"],
                "sha256": stored["sha256"],
                "paths": stored["paths"],
            }
        )
    on_tokens = sum(row["tokens"] for row in rows if row["on"])
    base = base_tokens()
    return {
        "skills": rows,
        "base_tokens": base,
        "tokens_on": on_tokens + (base if on_tokens else 0),
    }


def upload(file_name: str, data: bytes, *, replacing: str | None = None) -> dict[str, Any]:
    """Store an uploaded pack, or replace ``replacing`` with it, keeping every bot's switch.

    Returns:
        The stored skill, with ``changed`` saying whether a replace changed its text.

    Raises:
        UploadRefused: The pack breaks a rule, its name is taken, or the
            replace names another skill.
    """
    pack = checked_pack(file_name, data)
    before = None
    if replacing is not None:
        if pack.name != replacing:
            raise UploadRefused(
                f"This pack is the skill {pack.name}, not {replacing}. Replace {replacing} with "
                f"a pack named {replacing}, or upload it as a new skill."
            )
        before = agent_db.get_uploaded_skill(replacing)
    stored, error = agent_db.store_uploaded_skill(pack, replacing=replacing is not None)
    if stored is None:
        if error == agent_db.UPLOADED_SKILL_EXISTS:
            raise UploadRefused(
                f"A skill named {pack.name} is already uploaded. Replace it from its row, or "
                "give this one another name."
            )
        if error == agent_db.UPLOADED_SKILL_NOT_FOUND:
            raise UploadRefused(f"No uploaded skill is named {replacing}. Upload it as new.")
        raise RuntimeError(error or "Could not save the skill")
    if replacing is None:
        agent_db.turn_skill_off_everywhere(pack.name)
    changed = before is None or before.get("sha256") != stored["sha256"]
    return {**stored, "changed": changed}
