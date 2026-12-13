"""Every skill a bot can turn on: those that ship in the repository and those the
trader uploaded, and which of them one run has on.

A run reads its bot's switches (``Bot.skills``) once, when it is scoped
(``services.agent.bots.scoped``): the skills on and offered on its surface
become ``ToolContext.skills``, the ones offered there and off become
``ToolContext.skills_off``. The prompt lists only the first and the tools read
only those, so a skill that is off costs a run nothing beyond its name.

A name is one skill: an uploaded skill never shares a name with one that ships
with OpenAlgo. An upload under such a name is refused, and one a later release
ships a skill under is renamed at start (:func:`settle_uploaded_names`).
"""

from __future__ import annotations

import math
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path

from database import agent_db
from services.agent.skills import registry
from services.agent.skills.loader import LoadedSkill, SkillError, load_skill, uploaded_skill
from services.agent.skills.registry import SkillSpec
from services.agent.skills.uploads import AGENT_NOTES, UploadRefused, named, pack_of, renamed
from services.agent.tools import SURFACE_CHART, SURFACE_CHAT
from utils.logging import get_logger

logger = get_logger(__name__)

#: Where an uploaded skill is offered: where the skills toolkit is.
UPLOADED_SURFACES = frozenset({SURFACE_CHAT, SURFACE_CHART})
#: How a prompt's characters are counted as tokens on the Skills page.
CHARS_PER_TOKEN = 4

UPLOADED = "uploaded"
BUILTIN = "builtin"


def tokens(text: str) -> int:
    """About how many tokens ``text`` costs a message."""
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def uploaded_spec(name: str) -> SkillSpec:
    """The registry entry an uploaded skill is read through: no folder, no toolkits."""
    return SkillSpec(
        name=name,
        title=name,
        folder="",
        surfaces=UPLOADED_SURFACES,
        agent_notes=AGENT_NOTES,
        reference_dirs=(),
    )


def _uploaded_names() -> frozenset[str]:
    names = agent_db.uploaded_skill_names()
    if names is None:
        logger.warning("The uploaded skills could not be read; they are off for this run")
        return frozenset()
    return frozenset(names)


def _free_name(name: str, taken: Collection[str]) -> str:
    number = 1
    while renamed(name, number) in taken:
        number += 1
    return renamed(name, number)


def _renamed_pack(name: str, new_name: str) -> agent_db.UploadedPack | None:
    """Uploaded skill ``name`` under ``new_name``, its ``SKILL.md`` saying so when it can."""
    stored = agent_db.get_uploaded_skill(name)
    if stored is None:
        return None
    files = stored["files"]
    try:
        files = named(files, new_name)
    except UploadRefused:
        logger.warning("The SKILL.md of the uploaded skill %s still names it %s", new_name, name)
    return pack_of(new_name, stored["description"], files)


def settle_uploaded_names() -> list[str]:
    """Rename each uploaded skill whose name a skill that ships with OpenAlgo now has.

    ``backtesting`` becomes ``backtesting-uploaded``, in its ``SKILL.md`` too,
    every bot's switch following it, so the shipped skill never takes the
    uploaded one's place on a bot that had it on, and starts off like any new
    skill. Never raises.

    Returns:
        The new names.
    """
    moved: list[str] = []
    try:
        uploaded = agent_db.uploaded_skill_names()
        if uploaded is None:
            return moved
        builtin = registry.builtin_names()
        for name in sorted(builtin & frozenset(uploaded)):
            new_name = _free_name(name, builtin | frozenset(uploaded) | frozenset(moved))
            pack = _renamed_pack(name, new_name)
            refusal = (
                agent_db.UPLOADED_SKILL_NOT_FOUND
                if pack is None
                else agent_db.rename_uploaded_skill(name, pack)
            )
            if refusal is None:
                logger.warning(
                    "The uploaded skill %s is now %s: a skill that ships with OpenAlgo has its name",
                    name,
                    new_name,
                )
                moved.append(new_name)
            else:
                logger.warning("The uploaded skill %s was not renamed: %s", name, refusal)
    except Exception:
        logger.exception("Could not rename the uploaded skills that ship with OpenAlgo now")
    return moved


def known_names() -> frozenset[str]:
    """Every skill a bot may turn on now."""
    return registry.builtin_names() | _uploaded_names()


@dataclass(frozen=True)
class RunSkills:
    """The skills of one run.

    Attributes:
        on: Names on for the bot and offered on the run's surface.
        off: ``(name, title)`` of each offered there and off, in listing order.
        toolkits: The toolkits the skills on bring.
    """

    on: frozenset[str]
    off: tuple[tuple[str, str], ...]
    toolkits: frozenset[str]


def for_run(names: Collection[str], surface: str, *, uploaded: bool = True) -> RunSkills:
    """Split what ``surface`` offers into the skills ``names`` turn on and the rest.

    SECURITY: with ``uploaded`` false, a run is offered no uploaded skill, on or
    off: a run that places orders without asking never reads text the trader
    uploaded and did not necessarily write.
    """
    wanted = frozenset(names)
    builtin = registry.skills_for_surface(surface)
    offers_uploaded = uploaded and surface in UPLOADED_SURFACES
    uploaded_names = sorted(_uploaded_names()) if offers_uploaded else []
    offered = [(spec.name, spec.title or spec.name) for spec in builtin]
    offered.extend((name, name) for name in uploaded_names)
    on = frozenset(name for name, _title in offered if name in wanted)
    return RunSkills(
        on=on,
        off=tuple(item for item in offered if item[0] not in on),
        toolkits=registry.toolkits_of(on, surface),
    )


def loaded(names: Collection[str], surface: str, root: Path | None = None) -> list[LoadedSkill]:
    """The skills ``names`` offered on ``surface`` that load cleanly, built-in ones first.

    A skill that cannot be read is left out and logged, costing only itself.
    """
    wanted = frozenset(names)
    found = [
        skill
        for spec in registry.skills_for_surface(surface)
        if spec.name in wanted and (skill := load_skill(spec, root)) is not None
    ]
    if surface not in UPLOADED_SURFACES:
        return found
    rows = agent_db.uploaded_skills_named(wanted - registry.builtin_names())
    if rows is None:
        return found
    for row in rows:
        try:
            found.append(
                uploaded_skill(uploaded_spec(row["name"]), row["description"], row["files"])
            )
        except SkillError:
            logger.warning("The uploaded skill %s cannot be read; it is left out", row["name"])
    return found


def offered(names: Collection[str], surface: str) -> list[str]:
    """``names`` that ``surface`` offers, in listing order: built-in ones first."""
    wanted = frozenset(names)
    found = [spec.name for spec in registry.skills_for_surface(surface) if spec.name in wanted]
    if surface in UPLOADED_SURFACES:
        found.extend(sorted(wanted - registry.builtin_names()))
    return found


def find(name: str, names: Collection[str], surface: str) -> LoadedSkill | None:
    """The skill ``name`` when it is on in ``names`` and offered on ``surface``."""
    wanted = (name or "").strip().lower()
    if wanted not in frozenset(names):
        return None
    for skill in loaded((wanted,), surface):
        return skill
    return None
