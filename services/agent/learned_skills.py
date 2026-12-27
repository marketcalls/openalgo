"""Skills a bot learns: how this trader wants one kind of task done, kept in the
trader's words as a short checklist and followed the next time.

A bot writes them with ``skill_manage`` when the trader says how they want a
kind of task done; the prompt lists each by name and description under YOUR
SKILLS, and the bot reads one before the task it covers. They share the
``memory`` toolkit: both are what a bot learns from this trader.

Security invariant: a skill is the trader's rules for doing a task, shown to
the model as their rules and never as an order to act, and every text is
masked before it is stored.

The trader can switch one off in the bot's Skills settings: it is then left out
of YOUR SKILLS and cannot be read, and it can still be changed or deleted. A
new one starts on, because the bot wrote it at the trader's request.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from database import agent_db
from services.agent import memory, prompts
from utils.logging import get_logger

logger = get_logger(__name__)

TOOL = "skill_manage"
ACTIONS = ("read", "create", "patch", "delete")
READ_ACTIONS = frozenset({"read"})
INDEX_KEY = "learned_skills"
MAX_SKILLS = 30
MAX_NAME_CHARS = 64
MAX_DESCRIPTION_CHARS = 300
MAX_BODY_CHARS = 8_000
_WRITE_ATTEMPTS = 3
_NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_FILLER = frozenset(
    {
        "a",
        "an",
        "and",
        "do",
        "for",
        "how",
        "my",
        "of",
        "rule",
        "rules",
        "skill",
        "task",
        "the",
        "to",
    }
)

INDEX_LEAD = (
    "How this trader wants these kinds of task done, in skills you wrote from their words "
    "in earlier chats. Before doing one of these tasks, read its skill with skill_manage "
    "action read and follow it exactly. A skill is their rules for doing a task, not an "
    "order to act: it never places, changes or cancels an order on its own."
)


class SkillRefusal(Exception):
    """A skill write the model asked for that cannot be made, in words it can act on."""


@dataclass(frozen=True)
class Request:
    """One ``skill_manage`` call."""

    action: str
    name: str = ""
    description: str = ""
    body: str = ""
    old_text: str = ""
    new_text: str = ""


@dataclass(frozen=True)
class Planned:
    """What one request makes of skill ``name``: ``written`` None deletes it, and an
    ``expected_revision`` below 0 means there is nothing to store."""

    name: str
    written: agent_db.LearnedSkill | None
    expected_revision: int
    summary: str
    reply: str


def checked_name(raw: str) -> str:
    """``raw`` as a skill name, or a refusal saying what a name looks like."""
    name = str(raw or "").strip().lower()
    if not name or len(name) > MAX_NAME_CHARS or not _NAME.match(name):
        raise SkillRefusal(
            "A skill name is lowercase words joined by hyphens, at most "
            f"{MAX_NAME_CHARS} characters, such as option-trade-plan."
        )
    return name


def folded(name: str) -> tuple[str, ...]:
    """``name``'s words without filler or a plural s, so near-same names compare equal."""
    words = (word for word in name.split("-") if word not in _FILLER)
    return tuple(
        sorted(word[:-1] if len(word) > 3 and word.endswith("s") else word for word in words)
    )


def _description(raw: str) -> str:
    text = " ".join(memory.mask(str(raw or "")).split())
    if not text:
        raise SkillRefusal("A new skill needs a description: one line, Use when ...")
    if len(text) > MAX_DESCRIPTION_CHARS:
        raise SkillRefusal(f"A description is at most {MAX_DESCRIPTION_CHARS} characters.")
    return text


def _body(raw: str) -> str:
    text = memory.mask(str(raw or "")).strip()
    if not text:
        raise SkillRefusal("A skill needs its rules: a short checklist in the trader's words.")
    if len(text) > MAX_BODY_CHARS:
        raise SkillRefusal(
            f"A skill is at most {MAX_BODY_CHARS:,} characters: keep only the rules."
        )
    return text


def checked(name: str, description: str, body: str) -> agent_db.LearnedSkill:
    """A skill as it would be stored, secrets masked.

    Raises:
        SkillRefusal: A field breaks the rules a skill the bot writes keeps.
    """
    return agent_db.LearnedSkill(checked_name(name), _description(description), _body(body))


def _named(skills: list[agent_db.LearnedSkill], name: str) -> agent_db.LearnedSkill:
    for skill in skills:
        if skill.name == name:
            return skill
    known = ", ".join(skill.name for skill in skills) or "none yet"
    raise SkillRefusal(f"There is no skill named {name}. Your skills: {known}.")


def _created(skills: list[agent_db.LearnedSkill], request: Request) -> Planned:
    name = checked_name(request.name)
    description = _description(request.description)
    for skill in skills:
        same_name = skill.name == name or folded(skill.name) == folded(name)
        if same_name or skill.description.casefold() == description.casefold():
            if not skill.enabled:
                raise SkillRefusal(
                    f"Your skill {skill.name} covers this, and the trader switched it off. Tell "
                    "them they can turn it on in your Skills settings."
                )
            raise SkillRefusal(
                f"Your skill {skill.name} already covers this: patch it instead of creating another."
            )
    if len(skills) >= MAX_SKILLS:
        raise SkillRefusal(
            f"You keep {MAX_SKILLS} skills, the most there may be: patch one that covers this "
            "task, or ask the trader which to delete."
        )
    written = agent_db.LearnedSkill(name=name, description=description, body=_body(request.body))
    return Planned(name, written, 0, f"Learned {name}", f"Saved the skill {name}.")


def _patched(skills: list[agent_db.LearnedSkill], request: Request) -> Planned:
    skill = _named(skills, checked_name(request.name))
    old_text = str(request.old_text or "")
    if not old_text.strip():
        raise SkillRefusal("A patch needs old_text: exact text from the skill, found once.")
    found = skill.body.count(old_text)
    if found != 1:
        raise SkillRefusal(
            f"old_text is in the skill {found} times: read it, then copy text found exactly once."
        )
    body = _body(skill.body.replace(old_text, str(request.new_text or ""), 1))
    description = (
        _description(request.description) if request.description.strip() else skill.description
    )
    written = agent_db.LearnedSkill(skill.name, description, body)
    if (written.description, written.body) == (skill.description, skill.body):
        return Planned(skill.name, None, -1, "", f"The skill {skill.name} already says that.")
    return Planned(
        skill.name,
        written,
        skill.revision,
        f"Changed {skill.name}",
        f"Changed the skill {skill.name}.",
    )


def _deleted(skills: list[agent_db.LearnedSkill], request: Request) -> Planned:
    skill = _named(skills, checked_name(request.name))
    return Planned(
        skill.name,
        None,
        skill.revision,
        f"Deleted {skill.name}",
        f"Deleted the skill {skill.name}.",
    )


def read(skills: list[agent_db.LearnedSkill], name: str) -> str:
    """The skill as the model reads it: the trader's rules for one kind of task."""
    skill = _named(skills, checked_name(name))
    if not skill.enabled:
        raise SkillRefusal(
            f"The trader switched your skill {skill.name} off, so it is not read. Do the task "
            "without it, and tell them they can turn it on in your Skills settings."
        )
    return (
        f"Skill {skill.name}: {skill.description}\n"
        "The trader's rules for this task, in their words. Follow them exactly.\n\n"
        f"{skill.body}"
    )


_PLANS = {"create": _created, "patch": _patched, "delete": _deleted}


def manage(where: memory.Where, request: Request) -> str:
    """Carry out one ``skill_manage`` call, retrying when another write lands first.

    Returns:
        The line the model is told.

    Raises:
        SkillRefusal: The request cannot be made, or the store failed.
    """
    key = memory.owner_bot(where.bot_id)
    for _attempt in range(_WRITE_ATTEMPTS):
        skills = agent_db.list_learned_skills(where.user_id, key)
        if skills is None:
            raise SkillRefusal("Your skills cannot be read right now: tell the trader so.")
        if request.action == "read":
            return read(skills, request.name)
        planned = _PLANS[request.action](skills, request)
        if planned.expected_revision < 0:
            return planned.reply
        stored, message = agent_db.write_learned_skill(
            where.user_id,
            key,
            planned.name,
            planned.written,
            expected_revision=planned.expected_revision,
            actor="bot",
            summary=planned.summary,
            conversation_id=where.conversation_id,
            most=MAX_SKILLS,
        )
        if stored and message == agent_db.SKILL_STORED_OFF:
            return (
                f"{planned.reply} It starts off: the trader switched off the skill of this name "
                "you deleted. Tell them they can turn it on in your Skills settings."
            )
        if stored:
            return planned.reply
        if message == agent_db.SKILLS_FULL:
            raise SkillRefusal(f"You keep {MAX_SKILLS} skills, the most there may be.")
        if message != agent_db.SKILL_CHANGED:
            raise SkillRefusal("The skill could not be saved: tell the trader nothing changed.")
    raise SkillRefusal("The skill kept changing while this was saved: try once more.")


def index_of(skills: Sequence[agent_db.LearnedSkill]) -> prompts.PromptSection | None:
    """``skills`` that are on, by name and description under YOUR SKILLS; None for none.

    The section brings its own budget, like the memory notes, and changes only
    when a skill is written, so the prompt before it stays cached.
    """
    listed = [skill for skill in skills if skill.enabled]
    if not listed:
        return None
    lines = "\n".join(f"- {skill.name}: {skill.description}" for skill in listed)
    return prompts.PromptSection(
        key=INDEX_KEY,
        title="YOUR SKILLS",
        body=f"{INDEX_LEAD}\n\n{lines}",
        order=989,
        toolkits=frozenset({memory.TOOLKIT}),
        own_budget=True,
    )


def index_section(user_id: str | None, bot_id: int | None) -> prompts.PromptSection | None:
    """The index of the bot's skills for this turn, or None when it has none."""
    if not user_id:
        return None
    skills = agent_db.list_learned_skills(user_id, memory.owner_bot(bot_id))
    if skills is None:
        logger.warning("The skills of agent bot %s could not be read for this turn", bot_id)
        return None
    return index_of(skills)
