"""Agent tool registry.

This package holds every toolkit the agent can be given. The registry is the
only thing that decides which of them a particular run actually sees.

Adding a capability
-------------------

Adding a capability is **one new file plus one registry line**:

1. Write ``services/agent/tools/<name>.py`` holding a subclass of
   ``services.agent.tools.base.OpenAlgoToolkit``.
2. Add one ``ToolkitSpec(...)`` entry to :data:`TOOLKITS` below naming the
   module, the class, the surfaces it belongs to, any run capability it
   requires (:data:`CAPABILITIES`), and whether engines get it: ``engines=True``,
   or :class:`NotForEngines` with the reason.

Nothing else changes. ``builder.py`` passes :func:`build_toolkits` to agno as a
callable factory, so the list is re-evaluated on every run against the current
session state: a session that has not enabled trading never sees the order
tools in its schema at all, on any surface.

Import safety
-------------

This module must stay importable when ``agno`` is not installed, so the rest of
OpenAlgo and the whole test suite can import it without pulling in the agent's
optional dependency. That is why:

* ``agno`` is imported **inside** :func:`build_toolkits`, never at module level;
* :data:`TOOLKITS` holds module and attribute *names*, not imported classes, so
  a registry entry costs nothing until a toolkit is actually built;
* :class:`ToolContext` lives here rather than in ``base.py`` (which does need
  agno), so a context can be constructed and the registry filtered with no
  optional dependency present at all.

Selection rules
---------------

A spec is selected when its surface list contains the context's surface and
every capability it names in ``requires`` is true on the context. Selection
never inspects anything the model can influence.

A capability is a boolean on :class:`ToolContext` that the surface decides per
run: ``trading_enabled``, ``web_search_enabled`` and ``mcp_enabled`` today. Withholding the
toolkit is the whole enforcement -- a tool that is not built has no schema, so
the model cannot call it, cannot be talked into calling it, and does not pay for
its description. There is deliberately **one** mechanism for this rather than a
branch per switch, so the next capability is a constant and a spec field and
carries no new way to get the check wrong.
"""

from __future__ import annotations

import importlib
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field, fields
from typing import TYPE_CHECKING, Any, Literal

from services.agent.commands.levels import CommandGrant
from utils.logging import get_logger

if TYPE_CHECKING:  # pragma: no cover - typing only, never imported at runtime
    from agno.tools import Toolkit

logger = get_logger(__name__)

SURFACE_CHAT = "chat"
SURFACE_CHART = "chart"

#: The spoken surface. A voice run is an ordinary agent run whose answer is
#: also read aloud, so it shares the chat surface's toolkits; it is a distinct
#: value so a toolkit that cannot be driven by voice can say so.
SURFACE_VOICE = "voice"

#: Every surface the agent runs on. A toolkit that names all of them is offered
#: to the conversation page, the chart panel and the spoken surface alike.
ALL_SURFACES: frozenset[str] = frozenset({SURFACE_CHAT, SURFACE_CHART, SURFACE_VOICE})

#: The bot's typed chat: the Agent page and the panel beside the chart on
#: ``/trading``, which is the built-in bot's chat too. A toolkit whose output is
#: a thing to read, edit and keep - a strategy, a flow - belongs here: reviewing
#: one is a typing job, and the surface that asked for it by voice cannot do the
#: reviewing. Drawing is not in that category and reaches voice, because a
#: spoken turn has a screen.
CHAT_SURFACES: frozenset[str] = frozenset({SURFACE_CHAT, SURFACE_CHART})

#: The chart panel only.
CHART_ONLY: frozenset[str] = frozenset({SURFACE_CHART})

#: The toolkits offered on the chat surface that the chart surface goes
#: without, each with its reason. Empty: a question asked beside the chart gets
#: the whole agent.
NOT_ON_CHART: Mapping[str, str] = {}

#: A run capability a toolkit may require. Each names a boolean attribute of
#: :class:`ToolContext` that the surface sets per run.
CAPABILITY_TRADING = "trading_enabled"
CAPABILITY_WEB_SEARCH = "web_search_enabled"
CAPABILITY_MCP = "mcp_enabled"
#: The run has a skill on that its surface offers: ``ToolContext.skills`` is not empty.
CAPABILITY_SKILLS = "skills"
#: Its surface offers a skill that is off for the run's bot: ``ToolContext.skills_off``.
CAPABILITY_SKILLS_OFF = "skills_off"
CAPABILITY_COMMANDS = "commands_enabled"

#: Every capability a spec may name. Validated on the spec so a typo is a build
#: error rather than a gate that is silently always open.
CAPABILITIES: frozenset[str] = frozenset(
    {
        CAPABILITY_TRADING,
        CAPABILITY_WEB_SEARCH,
        CAPABILITY_MCP,
        CAPABILITY_SKILLS,
        CAPABILITY_SKILLS_OFF,
        CAPABILITY_COMMANDS,
    }
)

__all__ = [
    "ALL_SURFACES",
    "CAPABILITIES",
    "CAPABILITY_COMMANDS",
    "CAPABILITY_MCP",
    "CAPABILITY_TRADING",
    "CAPABILITY_WEB_SEARCH",
    "CHART_ONLY",
    "CHAT_APP_KEY",
    "CHAT_SURFACES",
    "NOT_ON_CHART",
    "SENT_AS_TEXT_KEY",
    "SURFACE_VOICE",
    "SURFACE_CHART",
    "SURFACE_CHAT",
    "TOOLKITS",
    "NOT_IN_CHAT_APPS",
    "NotForEngines",
    "ToolContext",
    "ToolkitSpec",
    "add_spec",
    "agno_available",
    "build_toolkits",
    "context_value",
    "engine_keys",
    "register",
    "registered_specs",
    "select_specs",
]


#: Set True in a run's ``extras`` when a paired chat app started the turn. Its
#: answer is read as text in Telegram or WhatsApp, which shows no view or card.
CHAT_APP_KEY = "chat_app"

#: Set True in a run's ``extras`` when a server-started turn's answer or report
#: also goes to the trader's chat apps as text.
SENT_AS_TEXT_KEY = "sent_as_text"

#: The toolkits a chat app's turn is not offered: a view the model writes shows
#: only in OpenAlgo's chat. show_data stays, its table sent as text.
NOT_IN_CHAT_APPS = frozenset({"openui"})


def _normalise_surface(value: Any) -> str:
    """Normalise a surface name to its canonical lower-case form.

    Args:
        value: Raw surface value from a context or a spec.

    Returns:
        The lower-case, whitespace-stripped surface name. An empty or
        unusable value becomes :data:`SURFACE_CHAT`.
    """
    if not isinstance(value, str):
        return SURFACE_CHAT
    cleaned = value.strip().lower()
    return cleaned or SURFACE_CHAT


@dataclass
class ToolContext:
    """Everything a toolkit needs to know about the run it is serving.

    One instance is built per agent run, before any tool is constructed. It
    carries no agno type and no database handle, so it can be created in a test
    or in a blueprint without the optional agent dependencies being installed.

    Attributes:
        api_key: The OpenAlgo API key the internal service layer resolves the
            user, broker and auth token from. Required.
        conversation_id: Primary key of the ``ag_conversation`` row this run
            belongs to, used to tie audit rows to a conversation.
        surface: ``chat``, ``chart`` or ``voice``. Decides which toolkits are offered.
        run_id: Agno run id for the current turn, when one is known.
        session_id: Agno session id for the current turn, when one is known.
        user_id: OpenAlgo user the run belongs to.
        trading_enabled: True when the operator has enabled trading for this
            session. Toolkits requiring :data:`CAPABILITY_TRADING` are withheld
            when it is false, so the model cannot see an order tool it may not
            use.
        web_search_enabled: True when this turn may reach the public web.
            Toolkits requiring :data:`CAPABILITY_WEB_SEARCH` are withheld when
            it is false, which is what the composer's Web search switch means:
            not "prefer not to search" but "the search tools are not in the
            request at all". Absent means on, so a surface that has no switch
            keeps the behaviour it had.
        mcp_enabled: True when this run may read the external MCP data
            servers. Toolkits requiring :data:`CAPABILITY_MCP` are withheld when
            it is false. Absent means on; the builder ANDs it with the
            operator's ``mcp_enabled`` setting.
        analyzer_mode: True when the platform analyzer toggle is on. Carried for
            the risk guard and for prompt wording; it never selects toolkits.
        paper: True when this run's bot trades on paper. Every tool then runs
            inside ``settings_db.paper_trading``, so its orders and account
            reads go to the sandbox whatever the platform's mode.
        session_state: The agno session state mapping this context was derived
            from. Kept so a tool can read a value the context does not model.
        extras: Free-form extras for a surface that needs more, such as the
            chart panel's current symbol and interval.
        toolkits: The toolkit keys this run's bot may use, None for every one.
        connectors: The MCP connector keys this run's bot may reach, None for
            every enabled one.
        bot_id: The id of the bot this run is, None for the built-in bot.
            Whose memory a memory write changes.
        bot_setup: True when this run's bot is setting itself up, the one time
            it may write its own standing instructions.
        turn_origin: Who started this turn when the trader did not:
            ``check_back`` or ``routine``. None for a turn the trader asked for.
        switches_off: The trader's switches, other than the platform's own,
            that keep an ability of this run off: values of
            :class:`services.agent.switches.Switch`. The run names them and
            offers their pages; it never turns one on.
        skills: The skills on for this run's bot that its surface offers.
            Empty withholds the skills toolkit and the skills prompt section.
        skill_toolkits: The toolkits those skills bring, offered whatever
            :attr:`toolkits` says.
        skills_off: The skills its surface offers that are off for this
            run's bot, ``(name, title)`` each, so it can say which to turn on.
        commands: The commands this turn may run on this computer, None for
            none. SECURITY: None in a run that may place orders without asking.
        approval_level: The chat's approval level for every tool but a command, as
            the turn read it when it started; None when it was not read.
    """

    api_key: str
    conversation_id: int | str | None = None
    surface: str = SURFACE_CHAT
    run_id: str | None = None
    session_id: str | None = None
    user_id: str | None = None
    trading_enabled: bool = False
    web_search_enabled: bool = True
    mcp_enabled: bool = True
    analyzer_mode: bool = False
    paper: bool = False
    session_state: dict[str, Any] = field(default_factory=dict)
    extras: dict[str, Any] = field(default_factory=dict)
    toolkits: frozenset[str] | None = None
    connectors: frozenset[str] | None = None
    bot_id: int | None = None
    bot_setup: bool = False
    turn_origin: str | None = None
    switches_off: frozenset[str] = frozenset()
    skills: frozenset[str] = frozenset()
    skill_toolkits: frozenset[str] = frozenset()
    skills_off: tuple[tuple[str, str], ...] = ()
    commands: CommandGrant | None = None
    approval_level: str | None = None

    @property
    def in_chat_app(self) -> bool:
        """Whether a paired chat app started the turn (:data:`CHAT_APP_KEY`)."""
        return self.extras.get(CHAT_APP_KEY) is True

    @property
    def sent_as_text(self) -> bool:
        """Whether the turn's answer also goes to chat apps as text (:data:`SENT_AS_TEXT_KEY`)."""
        return self.extras.get(SENT_AS_TEXT_KEY) is True

    @property
    def offered_toolkits(self) -> frozenset[str] | None:
        """The toolkit keys this run is offered and taught: :attr:`toolkits`, less
        :data:`NOT_IN_CHAT_APPS` in a chat app's turn. None for every one."""
        if not self.in_chat_app:
            return self.toolkits
        every = self.toolkits if self.toolkits is not None else {s.key for s in TOOLKITS}
        return frozenset(every) - NOT_IN_CHAT_APPS

    @property
    def commands_enabled(self) -> bool:
        """Whether the run may run commands, the gate of the ``commands`` toolkit."""
        return self.commands is not None

    def __post_init__(self) -> None:
        """Normalise the surface and reject a context with no API key."""
        if not self.api_key or not isinstance(self.api_key, str):
            raise ValueError("ToolContext requires a non-empty OpenAlgo api_key")
        self.surface = _normalise_surface(self.surface)
        self.trading_enabled = bool(self.trading_enabled)
        self.web_search_enabled = bool(self.web_search_enabled)
        self.mcp_enabled = bool(self.mcp_enabled)
        self.analyzer_mode = bool(self.analyzer_mode)
        self.paper = bool(self.paper)

    @classmethod
    def from_session_state(cls, session_state: Mapping[str, Any], **overrides: Any) -> ToolContext:
        """Build a context from an agno session-state mapping.

        ``builder.py`` hands the toolkit factory a run context whose session
        state carries the values below. Keys the context does not model are
        ignored but kept in :attr:`session_state`, so a later toolkit can read
        one without this class changing.

        Args:
            session_state: Mapping of session values. Recognised keys are the
                field names of this class.
            **overrides: Values that win over the mapping, used by callers that
                already know the run id or surface for the current turn.

        Returns:
            A populated :class:`ToolContext`.

        Raises:
            ValueError: If neither the mapping nor the overrides carry an
                ``api_key``.
        """
        known = {f.name for f in fields(cls)} - {"session_state", "extras"}
        # SECURITY: the command grant comes from the caller only, never from a
        # session state agno persisted.
        values: dict[str, Any] = {
            name: session_state[name] for name in known - {"commands"} if name in session_state
        }
        values.update({name: value for name, value in overrides.items() if name in known})
        extras = overrides.get("extras")
        return cls(
            session_state=dict(session_state),
            extras=dict(extras) if isinstance(extras, Mapping) else {},
            **values,
        )


def context_value(context: Any, *keys: str) -> Any:
    """Read the first of these keys a run's context carries, wherever it is.

    A surface hands a run its per-request objects through ``ToolContext.extras``:
    the rendering sink, the operator's own message for the turn, the chart panel's
    view of its chart. ``builder.tool_factory`` rebuilds the context from agno's
    session state on every run and copies ``extras`` across shallowly, which is
    what keeps those objects shared rather than duplicated, but it also means a
    value can be reached through either mapping depending on who built the
    context. Every reader therefore has to look in both, and this is that reader,
    once, rather than once per consumer.

    Args:
        context: The run's :class:`ToolContext`, or anything shaped like it.
        *keys: Keys to try, in order of preference.

    Returns:
        The first value found under any key, or None when the surface supplied
        none, which each caller treats as "this surface does not offer that"
        rather than as an error.
    """
    for source_name in ("extras", "session_state"):
        source = getattr(context, source_name, None)
        if not isinstance(source, Mapping):
            continue
        for key in keys:
            value = source.get(key)
            if value is not None:
                return value
    return None


@dataclass(frozen=True)
class NotForEngines:
    """Why an engine (Claude Code, Codex) is not offered a toolkit through the bridge.

    Attributes:
        reason: What the toolkit needs that an engine turn does not have.
    """

    reason: str

    def __post_init__(self) -> None:
        if not self.reason.strip():
            raise ValueError("an engine exclusion needs its reason")


@dataclass
class ToolkitSpec:
    """One registry entry: a toolkit class named by module and attribute.

    The class is not imported until a run actually selects it, which is what
    keeps this package importable without agno and keeps a broken toolkit from
    taking the whole agent down at import time.

    Attributes:
        key: Stable identifier, unique across the registry. Also the dedupe key.
        module: Fully qualified module holding the toolkit class.
        attr: Class name inside that module.
        surfaces: Surfaces the toolkit is offered on.
        requires: Capabilities from :data:`CAPABILITIES` that must all be true
            on the run's context for this toolkit to be built. Empty means the
            toolkit is always offered on its surfaces.
        order: Sort weight. Lower is offered first; ties break on ``key``.
        description: One line for logs and for the settings UI.
        engines: True when engines are offered the toolkit, on the same
            surfaces and gates as an API model; :class:`NotForEngines` with
            the reason when they are not. None is undecided: engines are not
            offered it, and :func:`add_spec` refuses it.
        cls: Resolved class, filled in by :meth:`resolve` or supplied up front
            by :func:`register`.
    """

    key: str
    module: str
    attr: str
    surfaces: frozenset[str] = ALL_SURFACES
    requires: frozenset[str] = frozenset()
    order: int = 100
    description: str = ""
    engines: Literal[True] | NotForEngines | None = None
    cls: type | None = None

    def __post_init__(self) -> None:
        """Normalise the surfaces and reject a capability that does not exist.

        A misspelt capability would name an attribute no context carries, and
        ``matches`` reads capabilities with a False default, so the toolkit
        would silently never be offered. Failing here instead makes that a
        startup error with the offending name in it.

        Raises:
            ValueError: The spec names no surface, or names a capability that
                is not in :data:`CAPABILITIES`.
        """
        self.surfaces = frozenset(_normalise_surface(s) for s in self.surfaces)
        if not self.surfaces:
            raise ValueError(f"Toolkit spec {self.key!r} names no surface")
        self.requires = frozenset(self.requires)
        unknown = sorted(self.requires - CAPABILITIES)
        if unknown:
            raise ValueError(
                f"Toolkit spec {self.key!r} requires unknown capabilities: {', '.join(unknown)}"
            )
        if not (
            self.engines is True or self.engines is None or isinstance(self.engines, NotForEngines)
        ):
            raise ValueError(
                f"Toolkit spec {self.key!r} sets engines to {self.engines!r}: True or NotForEngines"
            )

    def resolve(self) -> type:
        """Import the module and return the toolkit class, caching the result.

        Returns:
            The toolkit class named by :attr:`module` and :attr:`attr`.

        Raises:
            ImportError: If the module cannot be imported, which includes agno
                being absent because ``base.py`` requires it.
            AttributeError: If the module has no such attribute.
            TypeError: If the attribute is not a class.
        """
        if self.cls is not None:
            return self.cls
        module = importlib.import_module(self.module)
        obj = getattr(module, self.attr)
        if not isinstance(obj, type):
            raise TypeError(f"{self.module}.{self.attr} is not a class")
        self.cls = obj
        return obj

    def matches(self, context: Any) -> bool:
        """Report whether this toolkit should be offered to a run.

        Capabilities are read with ``getattr(context, name, False)`` so a
        duck-typed context from a test is accepted, and a context missing one is
        treated as not permitted rather than permitted. That default is the
        fail-closed direction for every capability: an order toolkit and a web
        search toolkit are both worse to hand out by accident than to withhold.

        Args:
            context: The run's :class:`ToolContext`, or anything shaped like it.

        Returns:
            True when the surface matches and every required capability is on.
        """
        surface = _normalise_surface(getattr(context, "surface", SURFACE_CHAT))
        if surface not in self.surfaces:
            return False
        return all(bool(getattr(context, name, False)) for name in self.requires)


# ---------------------------------------------------------------------------
# The registry
# ---------------------------------------------------------------------------

#: One entry per toolkit file. This is the single line an author adds when they
#: add a capability. Example, for ``services/agent/tools/market.py`` holding
#: ``class MarketToolkit(OpenAlgoToolkit)``::
#:
#:     ToolkitSpec(
#:         key="market",
#:         engines=True,
#:         module="services.agent.tools.market",
#:         attr="MarketToolkit",
#:         surfaces=ALL_SURFACES,
#:         order=10,
#:         description="Quotes, depth, history and intervals.",
#:     ),
#:
#: An order toolkit adds ``requires=frozenset({CAPABILITY_TRADING})``; a chart
#: toolkit narrows to ``surfaces=CHART_ONLY``. Engines get a toolkit with
#: ``engines=True`` on the same surfaces and gates as an API model; one they
#: cannot use yet says why in :class:`NotForEngines`. Entries name a module and an
#: attribute rather than importing anything, so a toolkit that is not selected
#: costs nothing.
TOOLKITS: list[ToolkitSpec] = [
    ToolkitSpec(
        key="market",
        engines=True,
        module="services.agent.tools.market",
        attr="MarketToolkit",
        surfaces=ALL_SURFACES,
        order=10,
        description="Quotes, depth, history and intervals.",
    ),
    ToolkitSpec(
        key="symbols",
        engines=True,
        module="services.agent.tools.symbols",
        attr="SymbolsToolkit",
        surfaces=ALL_SURFACES,
        order=20,
        description="Symbol search, contract lookup and expiry dates.",
    ),
    ToolkitSpec(
        key="indicators",
        engines=True,
        module="services.agent.tools.indicators",
        attr="IndicatorsToolkit",
        surfaces=ALL_SURFACES,
        order=25,
        description=(
            "Compute any of the 128 openalgo.ta indicators over real candles, several in "
            "one call, or screen a list of instruments for one condition."
        ),
    ),
    ToolkitSpec(
        key="account",
        engines=True,
        module="services.agent.tools.account",
        attr="AccountToolkit",
        surfaces=ALL_SURFACES,
        order=30,
        description="Funds, positions, holdings, order book, trade book and order status.",
    ),
    ToolkitSpec(
        key="options",
        engines=True,
        module="services.agent.tools.options",
        attr="OptionsToolkit",
        surfaces=ALL_SURFACES,
        order=40,
        description="Option chain, strike resolution, Greeks and the synthetic future.",
    ),
    ToolkitSpec(
        key="viz",
        engines=True,
        module="services.agent.tools.viz",
        attr="VizToolkit",
        surfaces=ALL_SURFACES,
        order=45,
        description=(
            "Draw a price chart or an option analytics chart in the conversation. "
            "The tool fetches the data, so the model never supplies a number."
        ),
    ),
    ToolkitSpec(
        key="instrument",
        engines=True,
        module="services.agent.tools.instrument",
        attr="InstrumentToolkit",
        surfaces=ALL_SURFACES,
        order=44,
        description=(
            "Draw a full instrument card: quote, the day's move, an intraday chart, the "
            "52 week range, the order book and the operator's own position in it."
        ),
    ),
    ToolkitSpec(
        key="option_viz",
        engines=True,
        module="services.agent.tools.option_viz",
        attr="OptionVizToolkit",
        surfaces=ALL_SURFACES,
        order=43,
        description=(
            "Draw a combined option premium over time, rolling ATM or on fixed legs, and a "
            "payoff diagram of named legs or of the operator's own open positions."
        ),
    ),
    ToolkitSpec(
        key="live",
        engines=True,
        module="services.agent.tools.live",
        attr="LiveToolkit",
        surfaces=ALL_SURFACES,
        order=47,
        description=(
            "Open a live streaming card: a list of instruments the browser subscribes to, or "
            "one derived value, such as an ATM straddle, recomputed on every tick of its legs."
        ),
    ),
    ToolkitSpec(
        key="chart",
        engines=True,
        module="services.agent.tools.chart",
        attr="ChartToolkit",
        surfaces=CHART_ONLY,
        order=5,
        description=(
            "Read the chart the operator has open, analyse its trend, structure, momentum "
            "and patterns, and draw levels, trendlines and zones on it. Every price drawn "
            "comes from real candles; the model supplies none."
        ),
    ),
    ToolkitSpec(
        key="openui",
        engines=True,
        module="services.agent.tools.openui",
        attr="OpenUiToolkit",
        surfaces=ALL_SURFACES,
        order=46,
        description=(
            "Render a card of general data: bar, line, area and pie charts, tables, "
            "metric callouts. The model composes the markup, so never prices."
        ),
    ),
    ToolkitSpec(
        key="show_data",
        engines=True,
        module="services.agent.tools.show_data",
        attr="ShowDataToolkit",
        surfaces=ALL_SURFACES,
        order=45,
        description=(
            "Draw a result this turn read as the chart or card its shape calls for: a "
            "ranking, a change, parts of a whole, lines over time and the rest. The view and "
            "its figures come from the stored result; the model names it and types no figure."
        ),
    ),
    ToolkitSpec(
        key="ask",
        # An engine's CLI goes on after a tool result, so the bridge refuses
        # the turn's later calls and the engine ends the turn itself.
        engines=True,
        module="services.agent.tools.ask",
        attr="AskToolkit",
        surfaces=CHAT_SURFACES,
        order=48,
        description=(
            "Ask the trader questions with their likely answers as buttons. The turn ends "
            "with the questions and their answer is their next message."
        ),
    ),
    ToolkitSpec(
        key="orders",
        engines=True,
        module="services.agent.tools.orders",
        attr="OrdersToolkit",
        # Every surface, but only ever through CAPABILITY_TRADING: the builder
        # ANDs the request with the operator's master switch, and for a spoken
        # run the route ANDs it again with `voice_trading_enabled`. The chart
        # panel was withheld at first because it had no approval card; it
        # renders the same one as the chat page now, so an order asked for
        # beside the chart pauses for the same human decision instead of being
        # refused with a pointer to another page.
        surfaces=ALL_SURFACES,
        requires=frozenset({CAPABILITY_TRADING}),
        order=50,
        description=(
            "Place, modify, cancel and close real orders and positions. "
            "Every tool requires human approval and runs the risk guard."
        ),
    ),
    ToolkitSpec(
        key="strategy_gen",
        engines=True,
        module="services.agent.tools.strategy_gen",
        attr="StrategyGenToolkit",
        surfaces=CHAT_SURFACES,
        order=60,
        description="Write a generated Python strategy to strategies/scripts/. Never starts it.",
    ),
    ToolkitSpec(
        key="sdk_guide",
        engines=True,
        module="services.agent.tools.sdk_guide",
        attr="SdkGuideToolkit",
        # Not voice, which speaks no code and is not taught the SDK.
        surfaces=CHAT_SURFACES,
        order=57,
        description="Read the guide to writing Python against OpenAlgo with the SDK.",
    ),
    ToolkitSpec(
        key="skills",
        engines=True,
        module="services.agent.tools.skills",
        attr="SkillsToolkit",
        # The surfaces services/agent/skills/registry.py offers a skill on. A
        # test pins the two together, so a skill offered on a new surface fails
        # loudly instead of being listed in a prompt whose tools cannot read it.
        # Not voice: authoring is a typing job, for the reason CHAT_SURFACES gives.
        surfaces=CHAT_SURFACES,
        requires=frozenset({CAPABILITY_SKILLS}),
        order=58,
        description="Read the instructions and reference pages of the skills turned on.",
    ),
    ToolkitSpec(
        key="skill_card",
        engines=True,
        module="services.agent.tools.skill_card",
        attr="SkillCardToolkit",
        surfaces=CHAT_SURFACES,
        requires=frozenset({CAPABILITY_SKILLS_OFF}),
        order=59,
        description="Show a button to a bot's Skills settings when a skill it needs is off.",
    ),
    ToolkitSpec(
        key="backtest",
        engines=True,
        module="services.agent.tools.backtest",
        attr="BacktestToolkit",
        # The chart panel too: a backtest of the chart's own symbol marks its
        # trades on that chart. Not voice, which writes no code.
        surfaces=frozenset({SURFACE_CHAT, SURFACE_CHART}),
        order=62,
        description=(
            "Backtest a strategy the model writes on the trader's bars, in a sandbox, and show "
            "its result card. Never places an order."
        ),
    ),
    ToolkitSpec(
        key="openscript_gen",
        engines=True,
        module="services.agent.tools.openscript_gen",
        attr="OpenScriptToolkit",
        surfaces=CHAT_SURFACES,
        order=65,
        description=(
            "Save an OpenScript source to strategies/openscript/ for the /trading editor to "
            "compile. Never compiles or runs it."
        ),
    ),
    ToolkitSpec(
        key="commands",
        engines=NotForEngines(
            "Claude Code and Codex run commands with their own shell tool, which the bot's "
            "command level governs (services.agent.commands.levels)"
        ),
        module="services.agent.tools.commands",
        attr="CommandsToolkit",
        # The /trading panel runs the built-in bot, whose command switch it
        # follows. Not voice: a command is read and approved on a screen.
        surfaces=frozenset({SURFACE_CHAT, SURFACE_CHART}),
        requires=frozenset({CAPABILITY_COMMANDS}),
        order=69,
        description="Run a command on this computer, in the bot's working folder.",
    ),
    ToolkitSpec(
        key="flow_gen",
        engines=True,
        module="services.agent.tools.flow_gen",
        attr="FlowGenToolkit",
        surfaces=CHAT_SURFACES,
        order=70,
        description="Validate Flow workflow JSON, and import a valid one as an inactive workflow.",
    ),
    ToolkitSpec(
        key="memory",
        engines=True,
        module="services.agent.tools.memory",
        attr="MemoryToolkit",
        surfaces=CHAT_SURFACES,
        order=75,
        description=(
            "Remember what the trader asks it to keep across chats, forget it on request, "
            "and change its own name when asked."
        ),
    ),
    ToolkitSpec(
        key="check_back",
        engines=True,
        module="services.agent.tools.check_back",
        attr="CheckBackToolkit",
        surfaces=CHAT_SURFACES,
        order=76,
        description="Come back to a chat at a set time to check on something.",
    ),
    ToolkitSpec(
        key="routines",
        engines=True,
        module="services.agent.tools.routines",
        attr="RoutinesToolkit",
        surfaces=CHAT_SURFACES,
        order=77,
        description="Do a task on a schedule, each run in a new chat.",
    ),
    ToolkitSpec(
        key="watch",
        engines=True,
        module="services.agent.tools.watch",
        attr="WatchToolkit",
        surfaces=CHAT_SURFACES,
        order=78,
        description="Watch a price and come back to a chat when it gets there.",
    ),
    ToolkitSpec(
        key="usage",
        engines=True,
        module="services.agent.tools.usage",
        attr="UsageToolkit",
        surfaces=CHAT_SURFACES,
        order=79,
        description="Read the agent's weekly usage report: tokens and spend by source and bot.",
    ),
    ToolkitSpec(
        key="websearch",
        engines=True,
        module="services.agent.tools.websearch",
        attr="WebSearchToolkit",
        surfaces=ALL_SURFACES,
        requires=frozenset({CAPABILITY_WEB_SEARCH}),
        order=80,
        description="Web search for links, and cited web research.",
    ),
    ToolkitSpec(
        key="mcp",
        engines=True,
        module="services.agent.tools.mcp",
        attr="McpToolkit",
        # One toolkit for every server in services/agent/mcp/registry.py; a
        # server is added there, not here. Each server narrows its own surfaces.
        surfaces=ALL_SURFACES,
        requires=frozenset({CAPABILITY_MCP}),
        order=85,
        description="Read external market data from the registered MCP servers.",
    ),
    ToolkitSpec(
        key="settings_card",
        engines=True,
        module="services.agent.tools.settings_card",
        attr="SettingsCardToolkit",
        surfaces=frozenset({SURFACE_CHAT, SURFACE_CHART}),
        order=90,
        description=(
            "Name a switch that keeps an ability off, with a button to its page. "
            "Changes no setting."
        ),
    ),
]


def add_spec(spec: ToolkitSpec) -> ToolkitSpec:
    """Add a spec to the registry, replacing any earlier one with the same key.

    Replacing rather than appending keeps a module reload, or a test that
    registers a stand-in toolkit, from producing two entries that both build.

    Args:
        spec: The spec to register.

    Returns:
        The spec that was registered.

    Raises:
        ValueError: The spec does not say whether engines get it.
    """
    if spec.engines is None:
        raise ValueError(
            f"Toolkit spec {spec.key!r} must say whether engines get it: "
            "engines=True or NotForEngines(reason)"
        )
    for index, existing in enumerate(TOOLKITS):
        if existing.key == spec.key:
            logger.debug("Replacing agent toolkit spec %r", spec.key)
            TOOLKITS[index] = spec
            return spec
    TOOLKITS.append(spec)
    return spec


def _default_key(cls: type) -> str:
    """Derive a registry key from a toolkit class name.

    ``MarketDataToolkit`` becomes ``market_data``.

    Args:
        cls: The toolkit class.

    Returns:
        A snake-case key.
    """
    name = cls.__name__
    if name.endswith("Toolkit"):
        name = name[: -len("Toolkit")] or cls.__name__
    out: list[str] = []
    for index, char in enumerate(name):
        if char.isupper() and index and not name[index - 1].isupper():
            out.append("_")
        out.append(char.lower())
    return "".join(out) or cls.__name__.lower()


def register(
    cls: type | None = None,
    /,
    *,
    key: str | None = None,
    surfaces: Iterable[str] = ALL_SURFACES,
    requires: Iterable[str] = (),
    order: int = 100,
    description: str = "",
    engines: Literal[True] | NotForEngines,
) -> Any:
    """Register a toolkit class, as a decorator or by direct call.

    Use this for a toolkit that is not part of the built-in :data:`TOOLKITS`
    table, such as one contributed by a test or loaded at runtime. Built-in
    toolkits use the table instead, because the table needs no import to be
    filtered and a decorator only runs once its module has been imported.

    Args:
        cls: The toolkit class, when called directly rather than as a decorator.
        key: Registry key. Defaults to the snake-case class name with a trailing
            ``Toolkit`` removed.
        surfaces: Surfaces the toolkit is offered on.
        requires: Capabilities from :data:`CAPABILITIES` the run must have.
        order: Sort weight, lower first.
        description: One line describing the toolkit.
        engines: Whether engines get it, as :attr:`ToolkitSpec.engines` says.

    Returns:
        The class when used directly, or the decorator when used with keywords.
    """

    def decorate(target: type) -> type:
        first_line = (target.__doc__ or "").strip().splitlines()
        add_spec(
            ToolkitSpec(
                key=key or _default_key(target),
                module=target.__module__,
                attr=target.__name__,
                surfaces=frozenset(surfaces),
                requires=frozenset(requires),
                order=order,
                description=description or (first_line[0] if first_line else ""),
                engines=engines,
                cls=target,
            )
        )
        return target

    if cls is not None:
        return decorate(cls)
    return decorate


def registered_specs() -> tuple[ToolkitSpec, ...]:
    """Return every registered spec, in registration order.

    Returns:
        A tuple snapshot of the registry, safe to iterate while it changes.
    """
    return tuple(TOOLKITS)


def engine_keys() -> frozenset[str]:
    """The keys of the toolkits engines are offered (``engines=True``).

    Returns:
        The keys, from the registry as it is now.
    """
    return frozenset(spec.key for spec in TOOLKITS if spec.engines is True)


def select_specs(context: Any, *, only: Collection[str] | None = None) -> list[ToolkitSpec]:
    """Return the specs a run should build, filtered and ordered.

    Nothing is imported here, so this is the cheap call for a status endpoint or
    a test that only wants to know what a given context would be offered.

    Args:
        context: The run's :class:`ToolContext`, or anything shaped like it.
        only: When given, the spec keys a run may be offered at most.

    Returns:
        Matching specs sorted by ``order`` then ``key``.
    """
    surface = _normalise_surface(getattr(context, "surface", SURFACE_CHAT))
    if surface not in ALL_SURFACES:
        logger.warning(
            "Agent tool registry asked for unknown surface %r; no toolkit selected", surface
        )
        return []
    allowed = getattr(context, "offered_toolkits", getattr(context, "toolkits", None))
    from services.agent.skills.registry import brought_toolkits

    brought: Collection[str] = getattr(context, "skill_toolkits", frozenset())
    selected = [
        spec
        for spec in TOOLKITS
        if spec.matches(context)
        and (only is None or spec.key in only)
        and _allowed(spec.key, allowed, brought, brought_toolkits())
    ]
    selected.sort(key=lambda spec: (spec.order, spec.key))
    return selected


def _allowed(
    key: str,
    allowed: Collection[str] | None,
    brought: Collection[str],
    skill_owned: Collection[str],
) -> bool:
    """Whether a run's bot may use toolkit ``key``: a toolkit a skill brings comes
    only with that skill on, whatever the bot's own list names; any other comes
    with a list that names it, or with no list at all."""
    if key in skill_owned:
        return key in brought
    return allowed is None or key in allowed


def agno_available() -> bool:
    """Report whether the optional ``agno`` dependency can be imported.

    Returns:
        True when ``agno.tools`` imports cleanly. Used by the setup gate so the
        UI can say the dependency is missing instead of failing mid-stream.
    """
    try:
        importlib.import_module("agno.tools")
    except ImportError:
        return False
    return True


def _require_agno() -> type:
    """Import agno's ``Toolkit`` base class or raise an actionable error.

    Returns:
        The ``agno.tools.Toolkit`` class.

    Raises:
        RuntimeError: When agno is not installed, with the command to fix it.
    """
    try:
        from agno.tools import Toolkit
    except ImportError as exc:
        raise RuntimeError(
            "The agent module requires the 'agno' package, which is not installed. "
            "Install it with: uv add agno"
        ) from exc
    return Toolkit


def build_toolkits(context: Any, *, only: Collection[str] | None = None) -> list[Toolkit]:
    """Build the toolkits a run may use.

    Called on every run by the callable factory ``builder.py`` hands to agno, so
    a change to the session state (trading enabled, a different surface) takes
    effect on the next turn without rebuilding the agent.

    Each toolkit is imported and constructed independently and a failure is
    logged and skipped, so one broken toolkit costs its own tools rather than
    the whole agent.

    Args:
        context: The run's :class:`ToolContext`, or anything shaped like it.
            Must carry ``api_key``, ``surface`` and every capability in
            :data:`CAPABILITIES`.
        only: When given, the spec keys that may be built at most.

    Returns:
        Toolkit instances, ordered by their spec's ``order`` then ``key``.

    Raises:
        RuntimeError: When the ``agno`` package is not installed.
    """
    toolkit_base = _require_agno()
    toolkits: list[Toolkit] = []

    for spec in select_specs(context, only=only):
        try:
            cls = spec.resolve()
        except Exception:
            logger.exception(
                "Agent toolkit %r could not be imported from %s.%s; skipping it",
                spec.key,
                spec.module,
                spec.attr,
            )
            continue

        try:
            instance = cls(context)
        except Exception:
            logger.exception("Agent toolkit %r could not be built; skipping it", spec.key)
            continue

        if not isinstance(instance, toolkit_base):
            logger.warning(
                "Agent toolkit %r built a %s, which is not an agno Toolkit; skipping it",
                spec.key,
                type(instance).__name__,
            )
            continue

        toolkits.append(instance)

    logger.debug(
        "Agent toolkits for surface=%s capabilities=%s: %s",
        getattr(context, "surface", SURFACE_CHAT),
        ",".join(f"{name}={bool(getattr(context, name, False))}" for name in sorted(CAPABILITIES)),
        ", ".join(getattr(t, "name", type(t).__name__) for t in toolkits) or "none",
    )
    return toolkits
