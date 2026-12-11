"""The skills the agent may read, and where each one is offered.

A skill is a folder of written guidance (a ``SKILL.md`` plus reference pages)
that teaches how to author one kind of thing for this platform. The folders live
in the repository under ``.claude/skills/`` and are shared with Claude Code,
which is why they talk about running validators and writing files: that is how
Claude Code applies them. The agent cannot run anything, so each entry here
carries ``agent_notes``, a few sentences that map those steps onto the agent's
own tools.

Adding a skill
--------------

One :class:`SkillSpec` in :data:`SKILLS` and nothing else. The loader reads the
folder live on every call, so editing a ``SKILL.md`` or a reference page takes
effect on the next message without a restart, and the prompt summary, the tool
results and the list of references all follow from the folder.

The one thing an entry cannot widen on its own is the surfaces the skills
toolkit is built for (``services/agent/tools/__init__.py``). A test pins that
every surface named here is one the toolkit is offered on, so a skill offered on
a new surface fails loudly instead of being listed in a prompt whose tools
cannot read it.

Voice is deliberately absent from every entry. Authoring a script or a workflow
is a typing job, for the reason ``CHAT_ONLY`` gives in the tool registry.

On and off
----------

Every skill is off for every bot until the trader turns it on in that bot's
Skills settings (``services.agent.bots.Bot.skills``). An off skill is not in the
prompt and cannot be read; a run with none on is not offered the skills
toolkit. A skill may bring toolkits of its own (:attr:`SkillSpec.toolkits`):
turning it on offers them to that bot, and turning it off takes them away
unless the bot's own toolkit list names them. Security invariant: a skill never
brings the order tools; ``may_trade`` alone decides those.
"""

from __future__ import annotations

from dataclasses import dataclass

from services.agent.tools import SURFACE_CHART, SURFACE_CHAT

#: The toolkit holding the order tools, which no skill may bring.
ORDERS_TOOLKIT = "orders"

#: Folders, relative to the skill folder, that hold reference pages. Both
#: spellings exist in this repository: the CI generators write ``reference/``
#: and older skills use ``references/``.
DEFAULT_REFERENCE_DIRS: tuple[str, ...] = ("reference", "references")

#: File types a reference may be. Text only: nothing in a skill folder is ever
#: executed, and a script is not a reference.
DEFAULT_REFERENCE_SUFFIXES: tuple[str, ...] = (".md", ".txt", ".json")


@dataclass(frozen=True)
class SkillSpec:
    """One skill the agent may read.

    Attributes:
        name: The name the model passes to the skill tools. Matches the
            ``name`` in the skill's frontmatter; the spec wins if they differ.
        folder: The skill folder, relative to the repository root.
        surfaces: Surfaces the skill is offered on.
        agent_notes: How the skill's own steps map onto the agent's tools.
            Shown in the prompt and with the instructions, because the
            ``SKILL.md`` itself was written for a reader that can run commands.
        reference_dirs: Folders inside the skill folder whose files the model
            may read with ``get_skill_reference``.
        reference_suffixes: File types those folders may serve.
        title: How the Skills settings name it.
        toolkits: The toolkit keys the skill brings: a bot with the skill on
            is offered them, whatever its own toolkit list says. Never the
            order toolkit.
    """

    name: str
    folder: str
    surfaces: frozenset[str]
    agent_notes: str
    reference_dirs: tuple[str, ...] = DEFAULT_REFERENCE_DIRS
    reference_suffixes: tuple[str, ...] = DEFAULT_REFERENCE_SUFFIXES
    title: str = ""
    toolkits: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Refuse a skill that would bring the order tools.

        Raises:
            ValueError: :attr:`toolkits` names the order toolkit.
        """
        if ORDERS_TOOLKIT in self.toolkits:
            raise ValueError(f"Skill {self.name!r} may not bring the order tools")

    def offered_on(self, surface: str) -> bool:
        """Report whether this skill is offered on a surface.

        Args:
            surface: ``chat``, ``chart`` or ``voice``.

        Returns:
            True when the surface is one of :attr:`surfaces`.
        """
        return (surface or "").strip().lower() in self.surfaces


#: Every skill the agent may read. Order is the order the prompt lists them in.
SKILLS: tuple[SkillSpec, ...] = (
    SkillSpec(
        name="openscript",
        title="OpenScript",
        folder=".claude/skills/openscript",
        # Chat and the chart panel: a study is written beside the chart it
        # plots on as often as on the conversation page.
        surfaces=frozenset({SURFACE_CHAT, SURFACE_CHART}),
        agent_notes=(
            "You cannot run validate.mjs, the importer or any node command, and nothing "
            "compiles here. Check every name against reference/library.md (a planned name "
            "fails with OS2020) and reference/pitfalls.md, show the operator the full "
            "source, then save it with save_openscript. It is stored as source only: the "
            "trader opens it in the OpenScript editor on /trading, where it compiles, and "
            "saving it there stores the compiled program a strategy needs to run."
        ),
        # The worked examples are the files that are known to compile, and the
        # skill tells its reader to study them, so they are served as text.
        reference_dirs=("reference", "examples"),
        reference_suffixes=(".md", ".txt", ".json", ".oscript"),
    ),
    SkillSpec(
        name="flow-builder",
        title="Flow",
        folder=".claude/skills/flow-builder",
        # Chat only, matching the Flow toolkit it hands off to.
        surfaces=frozenset({SURFACE_CHAT}),
        agent_notes=(
            "You cannot run validate.py, curl or SQL. Validate with validate_flow instead "
            "of validate.py, and save with save_flow instead of the import route; it "
            "imports the workflow inactive and the operator activates it in /flow. "
            "validate_flow does not flag a data key nothing reads, so copy every key from "
            "reference/nodes.md exactly."
        ),
    ),
    SkillSpec(
        name="backtesting",
        title="Backtesting",
        folder=".claude/skills/backtesting",
        # The chart panel too: a backtest of the chart's own symbol marks its
        # trades on that chart.
        surfaces=frozenset({SURFACE_CHAT, SURFACE_CHART}),
        agent_notes=(
            "You run nothing yourself. Step 1 is yours: the settings from the trader's words, "
            "with defaults you name. Step 2 is indicator_help for any indicator you are not "
            "sure of. Step 3 is run_backtest with the whole strategy, the dates and the "
            "capital: it checks the code, fetches the bars from Historify or the broker, runs "
            "it in a sandbox, keeps the run and shows the result card with the code. Step 4: "
            "on a refused or error result, fix the code and call run_backtest again, at most 3 "
            "times. Step 5 is the summary its result's report field describes, from its "
            "numbers only."
        ),
        reference_dirs=("reference", "examples"),
        reference_suffixes=(".md", ".txt", ".json", ".py"),
        toolkits=("backtest",),
    ),
)


def skills_for_surface(surface: str) -> tuple[SkillSpec, ...]:
    """Return the skills offered on one surface, in registry order.

    Args:
        surface: ``chat``, ``chart`` or ``voice``.

    Returns:
        The matching specs. Empty for a surface with none.
    """
    return tuple(spec for spec in SKILLS if spec.offered_on(surface))


def find_skill(name: str, surface: str) -> SkillSpec | None:
    """Find a skill by name among those offered on a surface.

    Args:
        name: The skill name, compared case-insensitively.
        surface: The run's surface. A skill not offered there is not found.

    Returns:
        The spec, or None.
    """
    wanted = (name or "").strip().lower()
    for spec in skills_for_surface(surface):
        if spec.name.lower() == wanted:
            return spec
    return None


#: The skills every bot had on before skills went per bot: what an upgraded
#: install's one Inbox item offers to turn back on. A skill shipped later is
#: never on until the trader turns it on.
ON_FOR_EVERY_BOT_BEFORE = frozenset({"openscript", "flow-builder"})


def builtin_names() -> frozenset[str]:
    """The names of the skills that ship with OpenAlgo."""
    return frozenset(spec.name for spec in SKILLS)


def brought_toolkits() -> frozenset[str]:
    """Every toolkit some skill brings: offered only with that skill on."""
    return frozenset(key for spec in SKILLS for key in spec.toolkits)


def toolkits_of(names: frozenset[str], surface: str) -> frozenset[str]:
    """The toolkits the skills ``names`` bring on ``surface``."""
    return frozenset(
        key for spec in skills_for_surface(surface) if spec.name in names for key in spec.toolkits
    )
