"""Agent-wide tool hook: turn a refused argument set into a correction.

agno wraps every tool in pydantic's ``validate_call``. When a call arrives with
an argument missing, of the wrong type, or not at all, the tool body never runs
and pydantic's own text becomes the tool result: ``5 validation errors for
MarketToolkit.get_history ... Missing required argument [type=missing_argument,
input_value=ArgsKwargs(()) ...] For further information visit
https://errors.pydantic.dev``. A model reading that has to work out which
arguments mattered, and agno logs a warning with a full traceback for what is
an ordinary correction.

This hook sits outermost on every tool (``Agent(tool_hooks=[...])``). It masks
every saved agent key in a text result, so a connector or a web page that
echoes one does not hand it to the model or the saved chat. And it rewrites one
case, a :class:`pydantic.ValidationError` raised for the tool
being called, into a ``RetryAgentRun`` naming each missing and each wrong
argument, which is the same channel every tool already uses for a bad value.
Everything else passes through untouched: a ``RetryAgentRun`` or
``StopAgentRun`` from the tool itself, a cancellation, and a ``ValidationError``
raised by some model deep inside a tool body, which is a defect to see in the
log rather than a correction to hand the model.

:func:`asking_guard` sits inside it and refuses a call that changes something
when the same model message also calls ``ask_trader``.

Both run on the agent's run thread, so it does no I/O and takes no lock. It does
not see a paused confirmation: agno decides to pause before the tool executes,
so an approved call reaches this hook on resume like any other.
"""

from __future__ import annotations

import importlib
import inspect
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from agno.exceptions import RetryAgentRun
from pydantic import ValidationError

from database.agent_vault import mask
from utils.logging import get_logger

logger = get_logger(__name__)

#: pydantic error types that mean the argument was not supplied at all.
_MISSING = frozenset({"missing_argument", "missing", "missing_keyword_only_argument"})
#: pydantic error types that mean an argument the tool does not take.
_UNEXPECTED = frozenset({"unexpected_keyword_argument", "unexpected_positional_argument"})
#: Tools whose every argument is optional but whose call with none would change
#: something or ask for nothing. A call that arrives with no arguments at all is
#: refused before the tool runs, as a call missing a required one is.
NEEDS_ARGUMENTS: frozenset[str] = frozenset(
    {
        "check_back",
        "plot_combined_premium",
        "plot_payoff",
        "profile_update",
        "stream_combo",
        "watch_order",
        "watch_price",
    }
)


class ArgumentsRefused(RetryAgentRun):
    """pydantic refused a call's own arguments, so the tool's body never ran.

    agno treats it as any ``RetryAgentRun``; the engine bridge and the tool
    directory tell it apart to answer a call made before its schema reached
    the model.

    Attributes:
        names_only: Only argument names were wrong: some required ones missing
            or some the tool does not take, and every value sent was valid.
    """

    def __init__(self, message: str, *, names_only: bool) -> None:
        super().__init__(message)
        self.names_only = names_only


@dataclass(frozen=True)
class Refusal:
    """What pydantic refused in one call, each field name once, in order."""

    missing: tuple[str, ...]
    unexpected: tuple[str, ...]
    wrong: tuple[str, ...]

    @property
    def names_only(self) -> bool:
        return not self.wrong


def refusal(exc: ValidationError) -> Refusal:
    """Sort a tool's validation errors into missing, unexpected and wrong arguments."""
    missing: list[str] = []
    unexpected: list[str] = []
    wrong: list[str] = []
    for error in exc.errors(include_url=False):
        kind = str(error.get("type") or "")
        field = _field(error)
        if kind in _MISSING:
            missing.append(field)
        elif kind in _UNEXPECTED:
            unexpected.append(field)
        else:
            wrong.append(f"{field} ({error.get('msg') or 'invalid value'})")
    return Refusal(
        tuple(dict.fromkeys(missing)), tuple(dict.fromkeys(unexpected)), tuple(dict.fromkeys(wrong))
    )


def _belongs_to(exc: ValidationError, function_name: str) -> bool:
    """Whether the error validates this tool's own arguments.

    ``validate_call`` titles the error with the function's qualified name, such
    as ``MarketToolkit.get_history``.
    """
    title = str(getattr(exc, "title", "") or "")
    return title == function_name or title.endswith(f".{function_name}")


def _field(error: Mapping[str, Any]) -> str:
    location = error.get("loc") or ()
    if not location:
        return "arguments"
    return ".".join(str(part) for part in location)


def correction(function_name: str, exc: ValidationError, arguments: Mapping[str, Any]) -> str:
    """Build the message the model reads instead of pydantic's text.

    Args:
        function_name: The tool's registered name.
        exc: The validation error raised for that tool.
        arguments: The arguments the call carried.

    Returns:
        One paragraph naming what was missing, what was wrong and what to do.
    """
    refused = refusal(exc)
    if not arguments:
        lead = (
            f"The call to {function_name} was not run because its arguments did not arrive: "
            "it reached the tool with none at all."
        )
    else:
        lead = f"The call to {function_name} was not run because its arguments were refused."

    parts = [lead]
    if refused.missing:
        parts.append(f"Missing: {', '.join(refused.missing)}.")
    if refused.wrong:
        parts.append(f"Wrong type or value: {'; '.join(refused.wrong)}.")
    if refused.unexpected:
        parts.append(
            f"Not arguments of this tool: {', '.join(refused.unexpected)}. Leave them out."
        )
    parts.append(
        f"Call {function_name} again with every required argument filled in, using the "
        "names and formats in its description."
    )
    if not arguments:
        parts.append(
            "If several calls made together in one turn keep arriving empty, make them one at "
            "a time instead."
        )
    return " ".join(parts)


@lru_cache(maxsize=512)
def required_arguments(tool_name: str) -> frozenset[str]:
    """The arguments a registered tool cannot run without.

    Read from the tool method's own signature, which is also what agno builds
    the schema from, so the two cannot disagree. Used before a confirmation is
    shown: a paused call is decided before the tool runs, so pydantic has not
    checked it yet, and an approval card for a call missing its symbol or
    quantity would ask the operator to approve something that cannot run.
    Bounded by the number of tool names, which is fixed by the registry.

    Args:
        tool_name: The tool's registered name.

    Returns:
        The names of its parameters that have no default. Empty for a tool that
        takes none, or a name no registered toolkit defines.
    """
    from services.agent.tools import TOOLKITS

    for spec in TOOLKITS:
        try:
            toolkit = getattr(importlib.import_module(spec.module), spec.attr, None)
        except Exception:
            logger.exception("Could not import toolkit %s to read its signatures", spec.key)
            continue
        method = getattr(toolkit, tool_name, None)
        if not callable(method):
            continue
        return frozenset(
            name
            for name, parameter in inspect.signature(method).parameters.items()
            if name != "self"
            and parameter.default is inspect.Parameter.empty
            and parameter.kind
            in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
        )
    return frozenset()


def missing_arguments(tool_name: str, arguments: Mapping[str, Any] | None) -> list[str]:
    """The required arguments a paused call does not carry, in order.

    A required argument sent as null or as an empty string is as missing as one
    left out: pydantic refuses all three once the call runs.

    Args:
        tool_name: The tool's registered name.
        arguments: The arguments the model supplied.

    Returns:
        The missing names, sorted, so the approval card can name them.
    """
    supplied = arguments or {}
    return sorted(
        name
        for name in required_arguments(tool_name)
        if supplied.get(name) is None or supplied.get(name) == ""
    )


def no_arguments(function_name: str) -> str:
    """The correction for a call of a :data:`NEEDS_ARGUMENTS` tool that carried none."""
    return (
        f"The call to {function_name} was not run because it arrived with no arguments, and "
        f"{function_name} needs at least one. Call it again with the arguments its "
        "description names."
    )


def argument_guard(
    function_name: str, function_call: Callable[..., Any], arguments: dict[str, Any]
) -> Any:
    """Run the tool, rewriting a refusal of its own arguments into a correction.

    The parameter names are the ones agno matches when it builds a hook's call.

    Args:
        function_name: The tool's registered name.
        function_call: The next link in agno's chain, ending at the tool.
        arguments: The arguments the model supplied.

    Returns:
        Whatever the tool returned, with saved keys masked when it is text.

    Raises:
        ArgumentsRefused: When pydantic refused this tool's arguments, or a
            :data:`NEEDS_ARGUMENTS` tool was called with none.
    """
    if not arguments and function_name in NEEDS_ARGUMENTS:
        raise ArgumentsRefused(no_arguments(function_name), names_only=True)
    try:
        result = function_call(**arguments)
    except ValidationError as exc:
        if not _belongs_to(exc, function_name):
            raise
        message = correction(function_name, exc, arguments or {})
        logger.warning(
            "Agent tool %s refused its arguments (%d errors, %s argument keys)",
            function_name,
            exc.error_count(),
            len(arguments or {}),
        )
        raise ArgumentsRefused(message, names_only=refusal(exc).names_only) from None
    return mask(result) if isinstance(result, str) else result


ASKED_ALONGSIDE = (
    "You asked the trader in the same message, so {name} was not run: their answer may "
    "change it. End your turn now; act on their answer when it arrives as their next message."
)


def _asks_beside(function_name: str, messages: Sequence[Any]) -> bool:
    """Whether the newest model message that calls tools calls ``function_name`` and ``ask_trader``."""
    from services.agent.tools.ask import ASK_TOOL

    for message in reversed(messages):
        calls = getattr(message, "tool_calls", None)
        if getattr(message, "role", None) != "assistant" or not calls:
            continue
        names = {
            str((call.get("function") or {}).get("name") or "")
            for call in calls
            if isinstance(call, Mapping)
        }
        return function_name in names and ASK_TOOL in names
    return False


def _changes_something(function_name: str, toolkits: Sequence[Any]) -> bool:
    """Whether a tool changes state: every such tool asks for confirmation (``tools.base``)."""
    return any(
        function_name in (getattr(toolkit, "requires_confirmation_tools", None) or ())
        for toolkit in toolkits
    )


def asking_guard(
    function_name: str,
    function_call: Callable[..., Any],
    arguments: dict[str, Any],
    run_context: Any = None,
) -> Any:
    """Refuse a call that changes something when its message also asks the trader.

    The trader's answer may change what should be done, so an order, a save or
    a routine change sent beside ``ask_trader`` is not run; reads are. A
    confirmed call reaches this hook only once approved, and is refused then.

    Args:
        function_name: The tool's registered name.
        function_call: The next link in agno's chain, ending at the tool.
        arguments: The arguments the model supplied.
        run_context: agno's run context, whose ``messages`` are the run's own.

    Returns:
        The refusal for the model, or whatever the tool returned.
    """
    messages = getattr(run_context, "messages", None) or ()
    toolkits = getattr(run_context, "tools", None) or ()
    if _changes_something(function_name, toolkits) and _asks_beside(function_name, messages):
        logger.info("Agent tool %s was refused: its message also asked the trader", function_name)
        return ASKED_ALONGSIDE.format(name=function_name[:80])
    return function_call(**arguments)
