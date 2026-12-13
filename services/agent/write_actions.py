"""Which tool calls change something the trader owns, and which of them failed.

Every call that waits for the trader's approval
(:func:`services.agent.engines.bridge_tools.gated_kinds`: an order, a
connector's action, a routine's code, resume and delete, and the strategy,
OpenScript and Flow saves) and a routine made, changed, paused or resumed.
The chat shows such a call that failed even while it hides tool steps.

A call failed when it raised, when the engine reported it as an error, or
when its toolkit marked its result failed (``prompts.wrap_tool_result``),
which every order, save, routine and connector refusal is, a broker's
rejection included.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from functools import cache
from typing import Any

_CONNECTOR_PREFIX = re.compile(r"^mcp__.+?__(?=.)")


@cache
def _approved() -> frozenset[str]:
    from services.agent.engines.bridge_tools import gated_kinds

    return frozenset(gated_kinds())


def writes(name: str, args: Any) -> bool:
    """Whether a call of ``name`` with ``args`` changes something the trader owns.

    ``name`` may carry the ``mcp__<server>__`` prefix an engine calls OpenAlgo's
    tools by.
    """
    from services.agent.tools import routines

    bare = _CONNECTOR_PREFIX.sub("", name)
    if bare in _approved():
        return True
    if bare != routines.TOOL:
        return False
    action = args.get("action") if isinstance(args, Mapping) else None
    return str(action or "").strip().lower() not in routines.READ_ACTIONS


#: The longest reason the chat shows for a call that did not go through.
MAX_REASON_CHARS = 300


def failed(ok: bool, result: Any) -> bool:
    """Whether a finished call did not do what it was asked."""
    from services.agent.prompts import reports_failure

    return not ok or reports_failure(result)


def failure_reason(result: Any) -> str | None:
    """Why a call did not go through, in the platform's, the broker's or a
    connector's words; None when its result does not say.

    Read from the block the toolkit wrapped its result in: the ``message`` or
    ``error`` of a JSON payload, or the toolkit's own sentence.
    """
    from services.agent.prompts import tool_result_body

    body = tool_result_body(result)
    if body is None:
        return None
    try:
        value = json.loads(body)
    except ValueError:
        return _sentence(body)
    if not isinstance(value, Mapping):
        return None
    for key in ("message", "error"):
        said = value.get(key)
        if isinstance(said, str) and said.strip():
            return _sentence(said)
    return None


def _sentence(text: str) -> str | None:
    words = " ".join(text.split())
    if len(words) > MAX_REASON_CHARS:
        words = words[: MAX_REASON_CHARS - 3].rstrip() + "..."
    return words or None
