"""Rules on MCP tool names that hold for every connector, whoever added it.

Security invariant
------------------

No connector tool may place, modify, cancel or exit an order, square off a
position, or move money or securities. Orders go only through OpenAlgo's own
order tools, the trader's approval and RiskGuard. :func:`is_trading_action`
is the one test of that: the module validator refuses a manifest naming such a
tool, and :meth:`~services.agent.mcp.registry.McpServerSpec.offers` never
offers or calls one, so a connector the trader adds cannot expose one either.
It reads the name only, so it is a backstop to review, not a proof: a server
can call its order tool anything.

A tool name a server lists is also third-party text that reaches the model
outside a ``<tool_result>`` block (in a correction naming the tools offered),
so only a plain name (:func:`is_plain_tool_name`) is ever listed.

The rules, on the name in snake case (``placeOrder``, ``place-order`` and
``broker.place_order`` read as ``place_order`` and ``broker_place_order``):

* **Trading action**, refused whatever its access:

  * it contains ``square_off``, ``squareoff`` or ``withdraw``;
  * a part is an action word (:data:`ACTION_WORDS`) and the name mentions an
    order, a position, holdings, funds, margin, a trade or a payout;
  * a part is an action word glued to one of those, or to ``all``
    (``placeorder``, ``exitall``);
  * every part is an action word or ``all`` (``sell``, ``exit_all``);
  * the first or the last part is ``buy`` or ``sell`` (``buy_stock``).

* **Named for an action**: a part is ``place``, ``modify``, ``cancel``,
  ``exit`` or ``transfer``. A reviewed module may offer such a tool only as
  ``write``, for an action on the vendor's own data (``cancel_alert``).
"""

from __future__ import annotations

import re
from typing import Any

__all__ = [
    "ACTION_WORDS",
    "ORDER_VERBS",
    "TOOL_NAME",
    "is_named_for_action",
    "is_plain_tool_name",
    "is_trading_action",
    "snake_case",
]

#: A tool name OpenAlgo will list: a letter, then up to 63 letters, digits,
#: ``_``, ``.`` or ``-``.
TOOL_NAME = re.compile(r"\A[A-Za-z][A-Za-z0-9_.-]{0,63}\Z")

#: The plan's order-verb list: a tool with one of these as a part is named for
#: an action.
ORDER_VERBS: frozenset[str] = frozenset({"place", "modify", "cancel", "exit", "transfer"})

#: Words that make a name an action when it also names something a trader owns.
ACTION_WORDS: frozenset[str] = ORDER_VERBS | frozenset(
    {
        "amend",
        "buy",
        "close",
        "convert",
        "create",
        "delete",
        "edit",
        "execute",
        "new",
        "replace",
        "sell",
        "square",
        "submit",
        "update",
    }
)

_TRADES_ALONE = frozenset({"buy", "sell"})
_ALWAYS = re.compile(r"square_?off|withdraw")
_TRADING_OBJECT = re.compile(r"order|position|holding|fund(?!amental)|margin|trade(?!r)|payout")
_GLUED = re.compile(
    r"\A(?:"
    + "|".join(sorted(ACTION_WORDS, key=len, reverse=True))
    + r")(?:order|position|holding|fund(?!amental)|margin|trade(?!r)|payout|all\Z)"
)


def is_plain_tool_name(name: Any) -> bool:
    """Whether ``name`` is a tool name OpenAlgo lists: see :data:`TOOL_NAME`."""
    return isinstance(name, str) and TOOL_NAME.match(name) is not None


def snake_case(name: str) -> str:
    """``name`` in lower snake case: camelCase split, ``.`` and ``-`` read as ``_``."""
    split = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", str(name))
    return re.sub(r"[.\-\s]+", "_", split).lower()


def _parts(name: str) -> tuple[str, list[str]]:
    normalised = snake_case(name)
    return normalised, [part for part in normalised.split("_") if part]


def is_trading_action(name: Any) -> bool:
    """Whether a tool name reads as placing, changing or closing a trade, or moving money.

    Args:
        name: The tool name as a server or manifest gives it.

    Returns:
        True when no connector may offer the tool. See the module docstring.
    """
    normalised, parts = _parts(str(name or ""))
    if not parts:
        return False
    if _ALWAYS.search(normalised):
        return True
    actions = [part for part in parts if part in ACTION_WORDS]
    if actions and _TRADING_OBJECT.search(normalised):
        return True
    if any(_GLUED.match(part) for part in parts):
        return True
    if all(part in ACTION_WORDS or part == "all" for part in parts):
        return True
    return parts[0] in _TRADES_ALONE or parts[-1] in _TRADES_ALONE


def is_named_for_action(name: Any) -> bool:
    """Whether a tool name has a part from :data:`ORDER_VERBS`, or is a trading action."""
    if is_trading_action(name):
        return True
    _normalised, parts = _parts(str(name or ""))
    return any(part in ORDER_VERBS for part in parts)
