"""Which tool calls change something the trader owns.

Every call that waits for the trader's approval
(:func:`services.agent.engines.bridge_tools.gated_kinds`: an order, a
connector's action, a routine's code, resume and delete, and the strategy,
OpenScript and Flow saves) and a routine made, changed, paused or resumed.
The chat shows such a call that failed even while it hides tool steps.
"""

from __future__ import annotations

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
