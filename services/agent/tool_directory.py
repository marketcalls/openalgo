"""An API chat's tools beyond the core, sent by name and reached through a directory.

agno sends every tool definition with every model request, so an API chat
lists its core tools whole: :data:`~services.agent.engines.bridge_tools.CORE_TOOLS`,
the tools the prompt's sections name, and every tool that asks the trader
before it runs. The rest are one line each in the description of
``describe_tools``, which answers the full schemas of the tools it is asked
for; ``call_tool`` then runs one of them, through the same preparation and
argument guard as a listed tool. A gated tool is never behind the directory, so
``call_tool`` never needs an approval.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from services.agent.engines.bridge_tools import (
    CORE_TOOLS,
    NO_ARGUMENTS,
    ToolOutcome,
    asks_a_person,
    details_answer,
    prepare,
    run_function,
    takes_arguments,
)
from services.agent.switches import SETTING_TOOL
from utils import real_threading

if TYPE_CHECKING:
    from agno.tools.function import Function

DESCRIBE_TOOL = "describe_tools"
CALL_TOOL = "call_tool"
#: Listed whole beside CORE_TOOLS, because a prompt section tells the model to call them.
NAMED_BY_PROMPT: frozenset[str] = frozenset(
    {
        "render_ui",
        "list_mcp_tools",
        "call_mcp_tool",
        "show_media",
        "get_skill_instructions",
        "get_skill_reference",
        "memory_update",
        "memory_search",
        "skill_manage",
        "profile_update",
        "web_search",
        "web_fetch",
        "web_research",
        "list_indicators",
        "describe_indicator",
        "compute_indicators_batch",
        "scan_symbols",
        "stream_quotes",
        "stream_combo",
        "plot_price_chart",
        "plot_open_interest",
        "plot_gamma_exposure",
        "plot_volatility_surface",
        SETTING_TOOL,
    }
)
MAX_DESCRIBED = 8
SUMMARY_CHARS = 140

DESCRIBE_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "properties": {
        "names": {
            "type": "array",
            "items": {"type": "string"},
            "minItems": 1,
            "maxItems": MAX_DESCRIBED,
            "description": "The tool names, as the list in this description gives them.",
        }
    },
    "required": ["names"],
    "additionalProperties": False,
}
CALL_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "description": "The tool's name."},
        "arguments": {
            "type": "object",
            "description": "The tool's arguments, matching the schema describe_tools gave.",
        },
    },
    "required": ["name"],
    "additionalProperties": False,
}
CALL_DESCRIPTION = (
    "Run one of the tools describe_tools lists, by name, with arguments that match the "
    "schema describe_tools gave for it. Its answer is that tool's own."
)
UNKNOWN = "There is no tool named {name} behind call_tool. The ones there are: {names}."
THROUGH = "{name} is reached only through call_tool."


class Directory:
    """The tools one turn sends by name, by name."""

    def __init__(self, functions: Mapping[str, Function]) -> None:
        self._functions = dict(functions)
        self._lock = real_threading.Lock()
        self._sent: set[str] = set()

    def __bool__(self) -> bool:
        return bool(self._functions)

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(self._functions)

    def describe_description(self) -> str:
        """``describe_tools``' own description, which carries the index of the tools behind it."""
        lines = [f"- {name}: {_summary(function)}" for name, function in self._functions.items()]
        return (
            "Answers the full description and JSON Schema of up to "
            f"{MAX_DESCRIBED} of OpenAlgo's other tools. Call it before your first "
            "call_tool to one of them. The other tools:\n" + "\n".join(lines)
        )

    def describe(self, names: Sequence[str]) -> ToolOutcome:
        """The schemas of ``names``, in order; an unknown name is listed as unknown."""
        asked = [str(name) for name in names][:MAX_DESCRIBED]
        found = [self._functions[name].to_dict() for name in asked if name in self._functions]
        unknown = [name for name in asked if name not in self._functions]
        if not found:
            return ToolOutcome(self._unknown(", ".join(unknown) or "(none)"), is_error=True)
        with self._lock:
            self._sent.update(name for name in asked if name in self._functions)
        answer: dict[str, Any] = {"tools": found}
        if unknown:
            answer["unknown"] = unknown
        return ToolOutcome(json.dumps(answer, ensure_ascii=False))

    def call(self, name: str, arguments: Mapping[str, Any] | None) -> ToolOutcome:
        """Run ``name`` with ``arguments``. Never raises for the tool's own failure."""
        function = self._functions.get(name)
        if function is None:
            return ToolOutcome(self._unknown(name[:80]), is_error=True)
        again = f"Call call_tool again now, with name {name}"
        given = dict(arguments or {})
        if not given and takes_arguments(function) and self._first_sent(name):
            return ToolOutcome(details_answer(function, NO_ARGUMENTS, again), is_error=True)
        outcome = run_function(function, given)
        if not outcome.is_error:
            return outcome
        if outcome.names_refused and self._first_sent(name):
            return ToolOutcome(details_answer(function, outcome.text, again), is_error=True)
        return ToolOutcome(f"{outcome.text} {THROUGH.format(name=name)}", is_error=True)

    def _first_sent(self, name: str) -> bool:
        """Mark ``name``'s schema sent; whether it had not been sent this turn."""
        with self._lock:
            first = name not in self._sent
            self._sent.add(name)
        return first

    def _unknown(self, name: str) -> str:
        return UNKNOWN.format(name=name, names=", ".join(self._functions))


def as_sent(surface: str, toolkits: Sequence[Any]) -> list[Any]:
    """The toolkits a run on ``surface`` sends: a chat's behind the directory, the rest whole.

    The chart and voice surfaces keep every tool listed: their turns are short
    and a lookup would cost them a round trip.
    """
    from services.agent.tools import SURFACE_CHAT

    return behind_directory(toolkits) if surface == SURFACE_CHAT else list(toolkits)


def behind_directory(toolkits: Sequence[Any]) -> list[Any]:
    """An agno run's ``toolkits``, the tools outside the core moved behind ``describe_tools``
    and ``call_tool``.

    The toolkits are this run's own, built for it, so their tools are taken out
    in place. A tool that pauses the run for the trader stays where it is.
    """
    keep = CORE_TOOLS | NAMED_BY_PROMPT
    behind: dict[str, Function] = {}
    for toolkit in toolkits:
        for name, function in list(toolkit.functions.items()):
            if name in keep or name in behind or asks_a_person(function):
                continue
            behind[name] = prepare(function)
            del toolkit.functions[name]
            toolkit.async_functions.pop(name, None)
    if not behind:
        return list(toolkits)
    return [*toolkits, _directory_toolkit(Directory(behind))]


def _directory_toolkit(directory: Directory) -> Any:
    """The two tools as an agno toolkit.

    A failed outcome is raised as ``RetryAgentRun``, the way a listed tool
    fails, so the chat marks the call failed and the model reads the
    correction. The schemas are set whole: agno 3.0.5 derives
    ``dict[str, Any]`` as an object whose every value must be an empty object.
    """
    from agno.exceptions import RetryAgentRun
    from agno.tools.toolkit import Toolkit

    def answered(outcome: ToolOutcome) -> str:
        if outcome.is_error:
            raise RetryAgentRun(outcome.text)
        return outcome.text

    def describe_tools(names: list[str]) -> str:
        return answered(directory.describe(names))

    def call_tool(name: str, arguments: dict[str, Any] | None = None) -> str:
        return answered(directory.call(name, arguments))

    describe_tools.__name__, call_tool.__name__ = DESCRIBE_TOOL, CALL_TOOL
    toolkit = Toolkit(name="tool_directory", tools=[describe_tools, call_tool])
    for name, description, schema in (
        (DESCRIBE_TOOL, directory.describe_description(), DESCRIBE_SCHEMA),
        (CALL_TOOL, CALL_DESCRIPTION, CALL_SCHEMA),
    ):
        toolkit.functions[name].description = description
        toolkit.functions[name].parameters = copy.deepcopy(dict(schema))
    return toolkit


def shown(name: str, arguments: Any) -> tuple[str, Any]:
    """The tool a call stands for, as the chat shows it: ``call_tool``'s target and its arguments."""
    if name == CALL_TOOL and isinstance(arguments, Mapping):
        target = arguments.get("name")
        if isinstance(target, str) and target:
            inner = arguments.get("arguments")
            return target, inner if isinstance(inner, Mapping) else {}
    return name, arguments


def _summary(function: Function) -> str:
    text = " ".join(str(function.description or "").split())
    end = text.find(". ")
    first = text[: end + 1] if 0 <= end < SUMMARY_CHARS else text
    return first if len(first) <= SUMMARY_CHARS else first[: SUMMARY_CHARS - 3].rstrip() + "..."
