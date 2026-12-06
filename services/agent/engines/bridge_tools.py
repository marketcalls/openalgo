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

A turn that can ask the trader is also offered the order tools and
``request_mcp_action``, as gated tools: the bridge host never runs one until
the trader allows it (``approvals.py``), so the gate is inside the tool and no
CLI permission setting can skip it.

agno is imported only when a tool list is built, so the engine modules stay
importable without it.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from services.agent.engines.approvals import Ask, RequestKind
from utils.logging import get_logger

if TYPE_CHECKING:  # pragma: no cover - typing only
    from agno.tools.function import Function

    from services.agent.tools import ToolContext

logger = get_logger(__name__)

UNKNOWN_TOOL = "OpenAlgo offers no tool named {name} in this conversation."
#: Claude Code 2.1.285 and later keep an MCP tool behind ToolSearch when its
#: ``tools/list`` entry carries this ``_meta`` key set to False (checked on 2.1.337).
ALWAYS_LOAD_META = "anthropic/alwaysLoad"
#: Sent whole to an engine with a tool lookup: the tools most trading questions
#: call first. The rest go by name, and one lookup loads a schema when needed.
ALWAYS_LOADED: frozenset[str] = frozenset(
    {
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
    }
)
TOOL_FAILED = "{name} failed inside OpenAlgo. Answer without it, or try it once more."


@dataclass(frozen=True)
class ToolOutcome:
    """What one call answers: the text the engine reads, and whether it is an error."""

    text: str
    is_error: bool = False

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
    once it is known so their audit rows carry it. With ``directory``, the
    functions outside the core are offered through ``describe_tools`` and
    ``call_tool`` (:mod:`services.agent.tool_directory`).
    """

    def __init__(
        self,
        functions: Mapping[str, Function],
        extras: Iterable[ExtraTool],
        gated: Mapping[str, RequestKind] | None = None,
        toolkits: Iterable[Any] = (),
        *,
        directory: bool = False,
    ) -> None:
        self._toolkits = tuple(toolkits)
        self._functions = dict(functions)
        self._gated = {
            name: kind for name, kind in (gated or {}).items() if name in self._functions
        }
        extras = list(extras)
        if directory:
            from services.agent import tool_directory

            self._functions, behind = tool_directory.split(self._functions, self._gated)
            if behind:
                extras.extend(_directory_tools(behind))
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

    def listing(self, *, defer: bool = False) -> list[dict[str, Any]]:
        """The MCP ``tools/list`` entries.

        Args:
            defer: Mark every toolkit tool outside :data:`ALWAYS_LOADED` to be
                sent by name until the engine's lookup loads it. Extra tools
                are always sent whole.
        """
        listed = []
        for name, function in self._functions.items():
            schema = function.to_dict()
            entry: dict[str, Any] = {
                "name": name,
                "description": schema.get("description") or "",
                "inputSchema": schema.get("parameters") or {"type": "object"},
            }
            if defer and name not in ALWAYS_LOADED:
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


def _directory_tools(directory: Any) -> tuple[ExtraTool, ExtraTool]:
    from services.agent import tool_directory

    def describe(arguments: dict[str, Any]) -> ToolOutcome:
        names = arguments.get("names")
        return directory.describe(names if isinstance(names, list) else [])

    def call(arguments: dict[str, Any]) -> ToolOutcome:
        inner = arguments.get("arguments")
        return directory.call(
            str(arguments.get("name") or ""), inner if isinstance(inner, dict) else {}
        )

    return (
        ExtraTool(
            tool_directory.DESCRIBE_TOOL,
            directory.describe_description(),
            tool_directory.DESCRIBE_SCHEMA,
            describe,
        ),
        ExtraTool(
            tool_directory.CALL_TOOL,
            tool_directory.CALL_DESCRIPTION,
            tool_directory.CALL_SCHEMA,
            call,
        ),
    )


def run_function(function: Function, arguments: dict[str, Any]) -> ToolOutcome:
    """Run one prepared agno function outside an agno run. Never raises for the tool's own failure."""
    from agno.exceptions import AgentRunException
    from agno.utils.functions import get_function_call

    call = get_function_call(
        function.name, json.dumps(arguments), functions={function.name: function}
    )
    if call is None:
        return ToolOutcome(UNKNOWN_TOOL.format(name=function.name), is_error=True)
    if call.error:
        return ToolOutcome(str(call.error), is_error=True)
    try:
        result = call.execute()
    except AgentRunException as exc:
        return ToolOutcome(str(exc), is_error=True)
    if result.status != "success":
        logger.warning("Bridge tool %s failed: %s", function.name, result.error)
        return ToolOutcome(TOOL_FAILED.format(name=function.name), is_error=True)
    value = call.result
    return ToolOutcome(value if isinstance(value, str) else str(value))


def ask_for(name: str, kind: RequestKind, arguments: Mapping[str, Any]) -> Ask:
    """The card for a gated call: what is shown, what approving does, what is missing.

    An order's arguments are redacted and bounded as the agno confirm card's
    are. A connector action's are shown exactly as they would be sent, so the
    trader approves what leaves the machine.
    """
    from services.agent.engines.approvals import connector_summary, order_summary
    from services.agent.safety.audit import redact
    from services.agent.tool_guard import missing_arguments
    from services.agent.tools.mcp import approval_arguments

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
    )


def asks_a_person(function: Function) -> bool:
    """Whether agno would pause a run on ``function`` for a person before it runs."""
    return bool(
        function.requires_confirmation
        or function.requires_user_input
        or function.external_execution
    )


def gated_kinds() -> dict[str, RequestKind]:
    """Every tool the bridge runs only once the trader allows it, with its request kind."""
    from services.agent.tools.mcp import MCP_ACTION_TOOL
    from services.agent.tools.orders import MUTATING_TOOLS

    return {
        **dict.fromkeys(MUTATING_TOOLS, RequestKind.ORDER),
        MCP_ACTION_TOOL: RequestKind.CONNECTOR,
    }


def prepared_functions(
    toolkits: Iterable[Any], *, approvals: bool = False
) -> tuple[dict[str, Function], dict[str, RequestKind]]:
    """The toolkits' functions, prepared as agno prepares them for a model.

    agno 3.0.5 does this in ``agent/_tools.py`` ``parse_tools``: a per-run copy
    of each ``Function``, ``process_entrypoint`` with ``strict`` False unless
    the function sets it, and the agent's ``tool_hooks``. A function that
    would ask a person (confirmation, user input, external execution) is left
    out, except, with ``approvals``, the gated tools of :func:`gated_kinds`,
    which the bridge asks the trader about itself.

    Returns:
        ``(functions, gated)``: every offered function by name, and the gated
        ones among them with their request kind.
    """
    kinds = gated_kinds()
    functions: dict[str, Function] = {}
    gated: dict[str, RequestKind] = {}
    for toolkit in toolkits:
        for name, function in toolkit.get_functions().items():
            if name in functions or (name in kinds and not approvals):
                continue
            prepared = prepare(function)
            if name in kinds:
                gated[name] = kinds[name]
            elif asks_a_person(prepared):
                logger.warning("Bridge left out %s, which asks the trader before it runs", name)
                continue
            functions[name] = prepared
    return functions, gated


def prepare(function: Function) -> Function:
    """A per-run copy of ``function``, prepared as agno prepares it for a model, with the argument guard."""
    from services.agent import tool_guard

    prepared = function._per_run_copy()
    prepared.process_entrypoint(strict=bool(prepared.strict))
    prepared.tool_hooks = [tool_guard.argument_guard]
    return prepared


def engine_tools(
    context: ToolContext,
    extra_tools: Iterable[ExtraTool] = (),
    *,
    approvals: bool = False,
    directory: bool = False,
) -> BridgeTools:
    """The tools of one engine turn, for ``context``.

    Args:
        context: The turn's tool context.
        extra_tools: Offered beside the toolkits.
        approvals: The turn can ask the trader, so the order tools (while
            trading is on) and ``request_mcp_action`` are offered, gated.
        directory: Offer the tools outside the core through ``describe_tools``
            and ``call_tool``, for an engine with no tool lookup of its own.

    Raises:
        RuntimeError: agno is not installed.
    """
    from services.agent import builder

    toolkits = builder.run_toolkits(context, engine=True, orders=approvals)
    functions, gated = prepared_functions(toolkits, approvals=approvals)
    return BridgeTools(functions, extra_tools, gated, toolkits, directory=directory)
