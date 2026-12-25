# Partly ported from OpenMausBot (server/drivers/agents-claude-defer.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""The tools the OpenAlgo bridge offers an engine, and how one call runs.

The toolkits come from :func:`services.agent.builder.run_toolkits` with
``engine=True``, the helper the agno tool factory calls too, so trading and the
connectors are resolved in one place. Each toolkit ``Function`` is prepared
the way agno prepares it for a model, so a tool's name, description and
argument schema cannot differ between an engine turn and an agno turn. A call
runs through agno's own ``FunctionCall`` with :func:`tool_guard.argument_guard`
as its hook, so pydantic validation, the argument correction, the toolkit's
service crossing to the hub, the result wrapping and the size caps all apply
exactly as on an agno run.

A turn that can ask the trader is also offered the order tools,
``request_mcp_action``, ``routine_code`` and ``routine_resume``, as gated
tools: the bridge host never runs one until the trader allows it
(``approvals.py``), so the gate is inside the tool and no CLI permission
setting can skip it.

Beside the toolkits, a turn offered ``render_ui`` or the live cards gets
:data:`~services.agent.prompts.UI_GUIDE_TOOL`, which answers the drawing
guides; an API turn reads the OpenUI one through :func:`guide_toolkit`.

agno is imported only when a tool list is built, so the engine modules stay
importable without it.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from services.agent.engines.approvals import Ask, RequestKind
from services.agent.prompts import SKILL_SETTING_TOOL, TOOL_PREFIX_KEY
from services.agent.switches import SETTING_TOOL
from services.agent.tools import SURFACE_CHART
from utils.logging import get_logger

if TYPE_CHECKING:  # pragma: no cover - typing only
    from agno.tools.function import Function

    from services.agent.tools import ToolContext

logger = get_logger(__name__)

UNKNOWN_TOOL = "OpenAlgo offers no tool named {name} in this conversation."
#: The key that marks an answer carrying a tool's schema to a call made before
#: the model had it (:func:`details_answer`).
DETAILS_KEY = "tool_details_loaded"
#: Claude Code 2.1.285 and later keep an MCP tool behind ToolSearch when its
#: ``tools/list`` entry carries this ``_meta`` key set to False (checked on 2.1.337).
ALWAYS_LOAD_META = "anthropic/alwaysLoad"
#: Listed whole by every model that reaches the other tools by name: the tools
#: most trading questions call first, the bot's own memory tools, which a
#: request to remember, forget or rename calls at once, and the chart tools a
#: question beside the chart calls first (built only on that surface).
CORE_TOOLS: frozenset[str] = frozenset(
    {
        "read_chart",
        "analyse_chart",
        "find_patterns",
        "draw_levels",
        "draw_zone",
        "get_quote",
        "get_quotes",
        "show_instrument",
        "search_symbols",
        "get_history",
        "compute_indicator",
        "get_positions",
        "get_holdings",
        "get_funds",
        "get_orderbook",
        "place_order",
        "read_sdk_guide",
        "ask_trader",
        "memory_update",
        "memory_search",
        "skill_manage",
        "profile_update",
        "run_backtest",
        "indicator_help",
    }
)
#: The tools that draw a chart or view of figures, sent whole on every surface:
#: a model that sees one by name only never learns which figures it draws.
VIEW_TOOLS: frozenset[str] = frozenset({"show_data", "render_ui"})
OPENING_TOOLS: frozenset[str] = VIEW_TOOLS | frozenset(
    {
        "get_option_chain",
        "get_option_greeks",
        "plot_payoff",
        "plot_combined_premium",
        "plot_price_chart",
        "plot_open_interest",
        "get_skill_instructions",
        "get_skill_reference",
    }
)
#: The settings cards a prompt section tells the model to show: the session
#: section's, and the SKILLS OFF section's for a skill that is off.
SETTING_CARD_TOOLS: frozenset[str] = frozenset({SETTING_TOOL, SKILL_SETTING_TOOL})
#: Sent whole to an engine with a tool lookup, with the settings cards. The rest
#: go by name, and one lookup loads a schema when needed.
ALWAYS_LOADED: frozenset[str] = CORE_TOOLS | OPENING_TOOLS | SETTING_CARD_TOOLS
#: Sent whole beside the chart, where a question calls the chart tools first:
#: the option and skill tools go by name there.
LOADED_BESIDE_THE_CHART: frozenset[str] = CORE_TOOLS | VIEW_TOOLS | SETTING_CARD_TOOLS


def always_loaded(surface: str) -> frozenset[str]:
    """The toolkit tools an engine with a tool lookup is sent whole on ``surface``."""
    return LOADED_BESIDE_THE_CHART if surface == SURFACE_CHART else ALWAYS_LOADED


TOOL_FAILED = "{name} failed inside OpenAlgo. Answer without it, or try it once more."


@dataclass(frozen=True)
class ToolOutcome:
    """What one call answers: the text the engine reads, and whether it is an error.

    ``names_refused`` marks an error the argument guard raised before the tool
    ran because argument names were wrong: required ones missing, or ones the
    tool does not take. A model that guessed a schema it was never sent makes
    that error.
    """

    text: str
    is_error: bool = False
    names_refused: bool = False

    def to_mcp(self) -> dict[str, Any]:
        """The MCP ``tools/call`` result."""
        return {"content": [{"type": "text", "text": self.text}], "isError": self.is_error}


@dataclass(frozen=True)
class ExtraTool:
    """A tool the bridge offers beside the toolkits, such as the Test's ``confinement_report``.

    Attributes:
        name: The bare tool name.
        description: What the engine reads about it.
        input_schema: Its JSON Schema, an ``object``.
        run: Called on a bridge worker thread with the call's arguments.
    """

    name: str
    description: str
    input_schema: Mapping[str, Any]
    run: Callable[[dict[str, Any]], ToolOutcome]


class BridgeTools:
    """One turn's tools: agno functions and extra tools, by bare name.

    ``gated`` names the functions that run only once the trader allows them.
    ``toolkits`` are the toolkits the functions belong to, told the turn's run id
    once it is known so their audit rows carry it.
    """

    def __init__(
        self,
        functions: Mapping[str, Function],
        extras: Iterable[ExtraTool],
        gated: Mapping[str, RequestKind] | None = None,
        toolkits: Iterable[Any] = (),
    ) -> None:
        self._toolkits = tuple(toolkits)
        self._functions = dict(functions)
        self._gated = {
            name: kind for name, kind in (gated or {}).items() if name in self._functions
        }
        self._extras = {tool.name: tool for tool in extras if tool.name not in self._functions}

    def gate(self, name: str) -> RequestKind | None:
        """The kind of request ``name`` needs before it runs, or None for a tool that just runs."""
        return self._gated.get(name)

    def name_run(self, run_id: str) -> None:
        """Give every toolkit the turn's run id, for its audit rows."""
        for toolkit in self._toolkits:
            toolkit.run_id = run_id

    @property
    def names(self) -> tuple[str, ...]:
        """Every tool name, toolkit tools first, in the order agno lists them."""
        return (*self._functions, *self._extras)

    def listing(self, *, defer: bool = False, surface: str = "chat") -> list[dict[str, Any]]:
        """The MCP ``tools/list`` entries.

        Args:
            defer: Mark every toolkit tool outside :func:`always_loaded` to be
                sent by name until the engine's lookup loads it. Extra tools
                are always sent whole.
            surface: The turn's surface, which decides what is sent whole.
        """
        whole = always_loaded(surface)
        listed = []
        for name, function in self._functions.items():
            schema = function.to_dict()
            entry: dict[str, Any] = {
                "name": name,
                "description": schema.get("description") or "",
                "inputSchema": schema.get("parameters") or {"type": "object"},
            }
            if defer and name not in whole:
                entry["_meta"] = {ALWAYS_LOAD_META: False}
            listed.append(entry)
        for tool in self._extras.values():
            listed.append(
                {
                    "name": tool.name,
                    "description": tool.description,
                    "inputSchema": dict(tool.input_schema),
                }
            )
        return listed

    def run(self, name: str, arguments: dict[str, Any]) -> ToolOutcome:
        """Run one call on the calling thread, a bridge worker.

        Never raises for a tool's own failure: a refusal, a pydantic error the
        argument guard rewrote or an exception inside the tool all come back as
        an error outcome.
        """
        extra = self._extras.get(name)
        if extra is not None:
            return extra.run(arguments)
        function = self._functions.get(name)
        if function is None:
            return ToolOutcome(UNKNOWN_TOOL.format(name=name[:80]), is_error=True)
        return run_function(function, arguments)

    def details(self, name: str, refusal: str) -> ToolOutcome | None:
        """The answer to a call of toolkit tool ``name`` refused before its schema
        reached the model, :func:`details_answer`; None for any other name."""
        function = self._functions.get(name)
        if function is None:
            return None
        return ToolOutcome(
            details_answer(function, refusal, f"Call {name} again now"), is_error=True
        )


def details_answer(function: Function, refusal: str, call_again: str) -> str:
    """What a call made before its schema reached the model reads: the refusal, the
    tool's description and parameters, and to call it again at once.

    Args:
        function: The prepared function the call named.
        refusal: The argument guard's correction.
        call_again: How to call it again, such as ``Call get_depth again now``.
    """
    schema = function.to_dict()
    return json.dumps(
        {
            DETAILS_KEY: schema.get("name") or function.name,
            "refused": refusal,
            "description": schema.get("description") or "",
            "parameters": schema.get("parameters") or {"type": "object"},
            "next_step": (
                f"Nothing ran. {call_again}, with arguments that match these parameters. "
                "This is not a failure to report."
            ),
        },
        ensure_ascii=False,
    )


def is_details_answer(text: object) -> bool:
    """Whether ``text`` is a :func:`details_answer`."""
    if not isinstance(text, str) or not text.startswith("{"):
        return False
    try:
        answer = json.loads(text)
    except ValueError:
        return False
    return isinstance(answer, dict) and isinstance(answer.get(DETAILS_KEY), str)


def run_function(function: Function, arguments: dict[str, Any]) -> ToolOutcome:
    """Run one prepared agno function outside an agno run. Never raises for the tool's own failure."""
    from agno.exceptions import AgentRunException
    from agno.utils.functions import get_function_call

    from services.agent.tool_guard import ArgumentsRefused

    call = get_function_call(
        function.name, json.dumps(arguments), functions={function.name: function}
    )
    if call is None:
        return ToolOutcome(UNKNOWN_TOOL.format(name=function.name), is_error=True)
    if call.error:
        return ToolOutcome(str(call.error), is_error=True)
    try:
        result = call.execute()
    except ArgumentsRefused as exc:
        return ToolOutcome(str(exc), is_error=True, names_refused=exc.names_only)
    except AgentRunException as exc:
        return ToolOutcome(str(exc), is_error=True)
    if result.status != "success":
        logger.warning("Bridge tool %s failed: %s", function.name, result.error)
        return ToolOutcome(TOOL_FAILED.format(name=function.name), is_error=True)
    value = call.result
    return ToolOutcome(value if isinstance(value, str) else str(value))


def ask_for(
    name: str,
    kind: RequestKind,
    arguments: Mapping[str, Any],
    *,
    paper: bool = False,
    chat: object = None,
) -> Ask:
    """The card for a gated call: what is shown, what approving does, what is missing.

    An order's arguments are redacted and bounded as the agno confirm card's
    are. A connector action's are shown exactly as they would be sent, so the
    trader approves what leaves the machine. A confirmation is shown through
    the view the API-model card uses (``approval_views.VIEWS``): a routine's
    whole code as it would be saved, a routine of ``chat``'s trader and bot as
    stored, a saved strategy, study or flow redacted and bounded; a field it
    cannot show whole is named in ``missing``. ``paper`` marks an order of a
    bot that trades on paper.
    """
    from services.agent.approval_views import VIEWS
    from services.agent.engines.approvals import (
        confirmation_summary,
        connector_summary,
        order_summary,
    )
    from services.agent.safety.audit import redact
    from services.agent.tool_guard import missing_arguments
    from services.agent.tools.mcp import approval_arguments

    if kind is RequestKind.CONFIRMATION:
        shown, unshown = VIEWS[name](arguments, chat)
        return Ask(
            kind=kind,
            tool=name,
            server=None,
            args=shown,
            summary=confirmation_summary(name, shown),
            missing=tuple(dict.fromkeys([*missing_arguments(name, arguments), *unshown])),
        )
    if kind is RequestKind.CONNECTOR:
        shown, unsendable = approval_arguments(arguments)
        server = str(shown.get("server") or "")
        tool = str(shown.get("tool") or "")
        return Ask(
            kind=kind,
            tool=name,
            server=server or None,
            args=shown,
            summary=connector_summary(server, tool),
            missing=tuple(unsendable),
        )
    safe = redact(dict(arguments))
    return Ask(
        kind=kind,
        tool=name,
        server=None,
        args=safe if isinstance(safe, dict) else {},
        summary=order_summary(name, arguments),
        missing=tuple(missing_arguments(name, arguments)),
        paper=paper,
    )


def asks_a_person(function: Function) -> bool:
    """Whether agno would pause a run on ``function`` for a person before it runs."""
    return bool(
        function.requires_confirmation
        or function.requires_user_input
        or function.external_execution
    )


def gated_kinds() -> dict[str, RequestKind]:
    """Every tool the bridge runs only once the trader allows it, with its request kind.

    SECURITY: a tool that asks for confirmation is gated only when its card can
    show what approving runs (``approval_views.VIEWS``); any other is left out
    of the bridge by :func:`prepared_functions`.
    """
    from services.agent.approval_views import VIEWS
    from services.agent.tools.mcp import MCP_ACTION_TOOL
    from services.agent.tools.orders import MUTATING_TOOLS

    return {
        **dict.fromkeys(MUTATING_TOOLS, RequestKind.ORDER),
        MCP_ACTION_TOOL: RequestKind.CONNECTOR,
        **dict.fromkeys(VIEWS, RequestKind.CONFIRMATION),
    }


def prepared_functions(
    toolkits: Iterable[Any], *, approvals: bool = False, confirmations: bool = True
) -> tuple[dict[str, Function], dict[str, RequestKind]]:
    """The toolkits' functions, prepared as agno prepares them for a model.

    agno 3.0.5 does this in ``agent/_tools.py`` ``parse_tools``: a per-run copy
    of each ``Function``, ``process_entrypoint`` with ``strict`` False unless
    the function sets it, and the agent's ``tool_hooks``. A function that
    would ask a person (confirmation, user input, external execution) is left
    out, except, with ``approvals``, the gated tools of :func:`gated_kinds`,
    which the bridge asks the trader about itself. Without ``confirmations``
    the gated tools of kind ``confirmation`` are left out too.

    Returns:
        ``(functions, gated)``: every offered function by name, and the gated
        ones among them with their request kind.
    """
    kinds = gated_kinds()
    functions: dict[str, Function] = {}
    gated: dict[str, RequestKind] = {}
    for toolkit in toolkits:
        hooks = run_hooks(toolkit, kinds)
        for name, function in toolkit.get_functions().items():
            confirmation = kinds.get(name) is RequestKind.CONFIRMATION
            if name in functions or (name in kinds and not approvals):
                continue
            if confirmation and not confirmations:
                continue
            prepared = prepare(function, hooks)
            if name in kinds:
                gated[name] = kinds[name]
            elif asks_a_person(prepared):
                logger.warning("Bridge left out %s, which asks the trader before it runs", name)
                continue
            functions[name] = prepared
    return functions, gated


def prepare(function: Function, hooks: Sequence[Callable[..., Any]] | None = None) -> Function:
    """A per-run copy of ``function``, prepared as agno prepares it for a model.

    Its hooks are ``hooks``, or the argument guard alone.
    """
    from services.agent import tool_guard

    prepared = function._per_run_copy()
    prepared.process_entrypoint(strict=bool(prepared.strict))
    prepared.tool_hooks = list(hooks) if hooks is not None else [tool_guard.argument_guard]
    return prepared


def run_hooks(toolkit: Any, gated: Iterable[str] = ()) -> list[Callable[..., Any]]:
    """The hooks an engine turn's tools from ``toolkit`` run with.

    The turn's result recorder goes first, when the turn keeps results, so it
    keeps what the engine is shown; then the argument guard. A gated tool or
    one that asks before it changes something is never kept.
    """
    from services.agent import data_results, tool_guard

    results = data_results.results_of(getattr(toolkit, "context", None))
    if results is None:
        return [tool_guard.argument_guard]
    changing = {*gated, *(getattr(toolkit, "requires_confirmation_tools", None) or ())}
    return [data_results.recorder(results, changing), tool_guard.argument_guard]


def guide_tool(
    toolkits: Iterable[Any], topics: Iterable[str] | None = None, tool_prefix: str = ""
) -> ExtraTool | None:
    """The guide to the drawing tools among ``toolkits``, or None when none is offered.

    ``topics`` limits the guides offered; None offers every one. ``tool_prefix``
    is what the engine's tool list puts before each tool's name: the guide names
    the tools it covers that way.

    Security invariant: every guide is a constant of ``services.agent.prompts``,
    written in this repository like the system prompt and never built from
    anything a person, a page or a tool sent, so it is returned as it is, not
    wrapped as data.
    """
    from services.agent.prompts import UI_GUIDE_TOOL, UI_GUIDE_TOOLKITS, UI_GUIDES, tools_in_full

    built = {getattr(toolkit, "name", "") for toolkit in toolkits}
    wanted = set(UI_GUIDES if topics is None else topics)
    offered = [
        topic for topic in UI_GUIDES if UI_GUIDE_TOOLKITS[topic] in built and topic in wanted
    ]
    if not offered:
        return None
    about = {
        "openui": "openui, the OpenUI Lang that render_ui takes for a root = Col( view and the "
        "reads a view can make",
        "dashboard": "dashboard, the charts, KPIs and tables render_ui takes for a "
        "root = Dashboard( view",
        "live": "live, when to open a live card with stream_quotes or stream_combo",
    }

    def read(arguments: dict[str, Any]) -> ToolOutcome:
        topic = arguments.get("topic")
        if topic in offered:
            return ToolOutcome(tools_in_full(UI_GUIDES[topic], tool_prefix))
        return ToolOutcome(
            f"There is no guide named {str(topic)[:40]!r} here. The guides are: "
            f"{', '.join(offered)}.",
            is_error=True,
        )

    return ExtraTool(
        name=UI_GUIDE_TOOL,
        description=(
            "Read a guide to drawing in this chat before your first call of the tools it "
            "covers in a conversation, and again once its text has left it. Topics: "
            + "; ".join(about[topic] for topic in offered)
            + "."
        ),
        input_schema={
            "type": "object",
            "properties": {"topic": {"type": "string", "enum": offered}},
            "required": ["topic"],
            "additionalProperties": False,
        },
        run=read,
    )


def guide_toolkit(context: ToolContext, toolkits: Iterable[Any]) -> Any | None:
    """The guide tool of an API turn, as a toolkit of the run, or None when no guide is offered.

    It offers the topics of :data:`~services.agent.prompts.API_GUIDE_TOPICS`; an
    API turn carries the others in its prompt. A wrong topic is raised as
    ``RetryAgentRun``, the way a listed tool fails. It is built on the run's
    ``context`` like every other toolkit, so a paper run wraps it as it wraps
    the rest.
    """
    import copy

    from agno.exceptions import RetryAgentRun

    from services.agent.prompts import API_GUIDE_TOPICS, UI_GUIDE_TOOL
    from services.agent.tools.base import OpenAlgoToolkit

    guide = guide_tool(toolkits, API_GUIDE_TOPICS)
    if guide is None:
        return None

    def read_ui_guide(topic: str) -> str:
        outcome = guide.run({"topic": topic})
        if outcome.is_error:
            raise RetryAgentRun(outcome.text)
        return outcome.text

    read_ui_guide.__name__ = UI_GUIDE_TOOL
    toolkit = OpenAlgoToolkit(context, name="ui_guide", tools=[read_ui_guide])
    toolkit.functions[UI_GUIDE_TOOL].description = guide.description
    toolkit.functions[UI_GUIDE_TOOL].parameters = copy.deepcopy(dict(guide.input_schema))
    return toolkit


def tools_of(
    toolkits: Iterable[Any],
    extra_tools: Iterable[ExtraTool] = (),
    *,
    approvals: bool = False,
    confirmations: bool = True,
    tool_prefix: str = "",
) -> BridgeTools:
    """The bridge's tools for ``toolkits``: their functions, the guide to the drawing
    tools among them, and ``extra_tools``."""
    toolkits = tuple(toolkits)
    functions, gated = prepared_functions(
        toolkits, approvals=approvals, confirmations=confirmations
    )
    guide = guide_tool(toolkits, tool_prefix=tool_prefix)
    extras = (guide, *extra_tools) if guide is not None else tuple(extra_tools)
    return BridgeTools(functions, extras, gated, toolkits)


def engine_tools(
    context: ToolContext,
    extra_tools: Iterable[ExtraTool] = (),
    *,
    approvals: bool = False,
) -> BridgeTools:
    """The tools of one engine turn, for ``context``.

    Args:
        context: The turn's tool context.
        extra_tools: Offered beside the toolkits.
        approvals: The turn can ask the trader, so the order tools (while
            trading is on), ``request_mcp_action``, ``routine_code`` and
            ``routine_resume`` are offered, gated. The routine pair only in a
            turn the trader started in the chat: they refuse any other.

    Raises:
        RuntimeError: agno is not installed.
    """
    from services.agent import builder

    toolkits = builder.run_toolkits(context, engine=True, orders=approvals)
    return tools_of(
        toolkits,
        extra_tools,
        approvals=approvals,
        confirmations=context.turn_origin is None,
        tool_prefix=context.extras.get(TOOL_PREFIX_KEY) or "",
    )
