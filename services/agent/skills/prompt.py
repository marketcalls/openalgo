"""The prompt section that tells the model which skills it can read.

Progressive disclosure, in agno's sense: the prompt carries only each skill's
name, its one-paragraph description and the notes on how to apply it here. The
instructions and the reference pages are fetched with the skill tools when a job
calls for them, so a 34k-character reference costs nothing on a turn that does
not need it.

Agno's own skills snippet is never shown, because the builder passes the whole
system prompt as a verbatim system message. This section is its replacement.
"""

from __future__ import annotations

from collections.abc import Sequence

from services.agent.prompts import SKILL_SETTING_TOOL, PromptSection, wrap_attachment
from services.agent.skills.loader import LoadedSkill

#: Sort weight: after the code-writing rules (50), before the drawing rules (55).
SKILLS_SECTION_ORDER = 52
OFF_KEY = "skills_off"

_PREAMBLE = """
Some authoring jobs have a skill: written guidance you read on demand. Before
writing anything a skill below covers, call get_skill_instructions for it, then
get_skill_reference for each page those instructions tell you to read. Never
write it from memory. Instructions already read in this conversation need not be
fetched again.

The skills were written for a reader that can run commands and write files. You
cannot, so where a skill says to run something, do what its "Here" note says
instead.
""".strip()


_NO_SAVES = (
    "Nothing can be saved on this turn: where a note below says to save, show the "
    "trader what you wrote instead, and tell them they can ask for the save in a chat."
)


def skills_section(skills: Sequence[LoadedSkill], *, saves: bool = True) -> PromptSection | None:
    """Build the skills section for the skills a run has on.

    Args:
        skills: The skills on for the run's bot and offered on its surface, as
            :func:`services.agent.skills.catalog.loaded` reads them now.
        saves: The turn is offered the saves the skills end in.

    Returns:
        A :class:`PromptSection` keyed ``skills``, or None when no skill is on,
        so a run without skills is never taught tools it does not have.
    """
    if not skills:
        return None
    entries = [entry(skill) for skill in skills]
    return PromptSection(
        key="skills",
        title="SKILLS",
        order=SKILLS_SECTION_ORDER,
        toolkits=frozenset(
            {"skills", "flow_gen", "openscript_gen"}.union(
                *(skill.spec.toolkits for skill in skills)
            )
        ),
        body="\n\n".join((_PREAMBLE, *(() if saves else (_NO_SAVES,)), "\n".join(entries))),
    )


def entry(skill: LoadedSkill) -> str:
    """One skill's lines in the SKILLS section: what each skill on costs a message.

    SECURITY: an uploaded skill's description is fenced as an attachment, so
    its words carry no more authority than a file the trader attached.
    """
    about = wrap_attachment(skill.name, skill.description) if skill.uploaded else skill.description
    return f"- {skill.name}: {about}\n  Here: {' '.join(skill.spec.agent_notes.split())}"


def base_text() -> str:
    """What the section costs a message beside its skills, with any skill on."""
    return _PREAMBLE


def off_section(off: Sequence[tuple[str, str]], *, card: bool) -> PromptSection | None:
    """Name the skills that are off for this bot, so a request for one is not a dead end.

    Only each name is listed: what a skill says, and its tools, come with it on.

    Args:
        off: ``(name, title)`` of each skill offered here and off.
        card: The run offers :data:`~services.agent.prompts.SKILL_SETTING_TOOL`.
    """
    if not off:
        return None
    names = ", ".join(name for name, _title in off)
    show = (
        f"call {SKILL_SETTING_TOOL} with its name"
        if card
        else "say it is off in your Skills settings"
    )
    return PromptSection(
        key=OFF_KEY,
        title="SKILLS OFF",
        order=SKILLS_SECTION_ORDER,
        toolkits=frozenset({"skill_card"}) if card else frozenset(),
        body=f"Off for you: {names}. Asked for one, {show}. Only the trader turns skills on.",
    )
