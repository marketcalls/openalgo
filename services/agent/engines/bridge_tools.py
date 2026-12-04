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

agno is imported only when a tool list is built, so the engine modules stay
importable without it.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from utils.logging import get_logger

if TYPE_CHECKING:  # pragma: no cover - typing only
    from agno.tools.function import Function

    from services.agent.tools import ToolContext

logger = get_logger(__name__)

UNKNOWN_TOOL = "OpenAlgo offers no tool named {name} in this conversation."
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
    """One turn's tools: agno functions and extra tools, by bare name."""

    def __init__(self, functions: Mapping[str, Function], extras: Iterable[ExtraTool]) -> None:
        self._functions = dict(functions)
        self._extras = {tool.name: tool for tool in extras if tool.name not in self._functions}

    @property
    def names(self) -> tuple[str, ...]:
        """Every tool name, toolkit tools first, in the order agno lists them."""
        return (*self._functions, *self._extras)

    def listing(self) -> list[dict[str, Any]]:
        """The MCP ``tools/list`` entries."""
        listed = []
        for name, function in self._functions.items():
            schema = function.to_dict()
            listed.append(
                {
                    "name": name,
                    "description": schema.get("description") or "",
                    "inputSchema": schema.get("parameters") or {"type": "object"},
                }
            )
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
        return _run_function(function, arguments)


def _run_function(function: Function, arguments: dict[str, Any]) -> ToolOutcome:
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


def _asks_a_person(function: Function) -> bool:
    return bool(
        function.requires_confirmation
        or function.requires_user_input
        or function.external_execution
    )


def _never_offered() -> frozenset[str]:
    from services.agent.tools.mcp import MCP_ACTION_TOOL
    from services.agent.tools.orders import MUTATING_TOOLS

    return frozenset({MCP_ACTION_TOOL, *MUTATING_TOOLS})


def prepared_functions(toolkits: Iterable[Any]) -> dict[str, Function]:
    """The toolkits' functions, prepared as agno prepares them for a model.

    agno 3.0.5 does this in ``agent/_tools.py`` ``parse_tools``: a per-run copy
    of each ``Function``, ``process_entrypoint`` with ``strict`` False unless
    the function sets it, and the agent's ``tool_hooks``. A function that
    would ask a person (confirmation, user input, external execution) is left
    out, as are the order tools and ``request_mcp_action``: the bridge cannot
    ask the trader yet.
    """
    from services.agent import tool_guard

    never = _never_offered()
    functions: dict[str, Function] = {}
    for toolkit in toolkits:
        for name, function in toolkit.get_functions().items():
            if name in functions or name in never:
                continue
            prepared = function._per_run_copy()
            prepared.process_entrypoint(strict=bool(prepared.strict))
            if _asks_a_person(prepared):
                logger.warning("Bridge left out %s, which asks the trader before it runs", name)
                continue
            prepared.tool_hooks = [tool_guard.argument_guard]
            functions[name] = prepared
    return functions


def engine_tools(context: ToolContext, extra_tools: Iterable[ExtraTool] = ()) -> BridgeTools:
    """The tools of one engine turn, for ``context``.

    Raises:
        RuntimeError: agno is not installed.
    """
    from services.agent import builder

    return BridgeTools(prepared_functions(builder.run_toolkits(context, engine=True)), extra_tools)
