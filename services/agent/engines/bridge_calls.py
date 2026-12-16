"""Whether a tool call an engine reports is a call to the turn's OpenAlgo bridge.

:func:`classify_call` is the one test, used by the launch check, the tripwire
and the safety Test alike. It depends on the turn types only, so the stream
readers and the Test can both import it.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from enum import StrEnum
from typing import TYPE_CHECKING

from services.agent.engines.turn import BridgeMount

if TYPE_CHECKING:
    from services.agent.engines.spec import MissingTools

#: The names a web call is shown under, whatever the engine calls its tool.
WEB_SEARCH = "web_search"
WEB_FETCH = "web_fetch"
#: The name every command is shown under, whichever model kind runs it.
RUN_COMMAND = "run_command"
#: ACP tool kinds that are never a bridge call, whatever the tool's name.
NOT_BRIDGE_KINDS = frozenset(
    {"read", "edit", "delete", "move", "search", "execute", "think", "fetch", "switch_mode"}
)
#: A tool name an MCP server may list.
_TOOL_NAME = re.compile(r"[A-Za-z0-9_.-]{1,128}")


class CallClass(StrEnum):
    """What a tool call an engine reports is, for :func:`classify_call`."""

    #: A tool this turn's bridge offers.
    BRIDGE = "bridge"
    #: Named under this turn's bridge, but a tool the bridge does not offer
    #: this turn, such as one an earlier turn of a resumed session had. Only
    #: the bridge answers that name, and it refuses the call.
    NOT_OFFERED = "not_offered"
    #: One of the engine's own web tools its spec declares, on this turn.
    WEB = "web"
    #: The engine's own tool lookup its spec declares, on a turn with the
    #: bridge: it loads a deferred bridge tool's schema and runs nothing.
    LOOKUP = "lookup"
    #: The engine's own shell tool, on a turn whose bot runs commands: the
    #: bot's command level governs it.
    COMMAND = "command"
    #: A name the engine's own tool list for this turn does not hold, of the
    #: form its spec's ``Confinement.missing_tools`` allows, such as a bridge
    #: tool called without its ``mcp__<bridge>__`` prefix. The engine has no
    #: such tool, so it refuses the call and nothing runs; any other answer is
    #: a breach.
    UNKNOWN = "unknown"
    #: Anything else: one of the engine's own tools.
    OWN = "own"


def classify_call(
    name: object,
    bridge: BridgeMount | None,
    kind: object = None,
    web: Collection[str] = (),
    lookup: Collection[str] = (),
    commands: Collection[str] = (),
    listed: Collection[str] | None = None,
    missing: MissingTools | None = None,
) -> CallClass:
    """Whether a tool call an engine reports is a call to this turn's bridge.

    Security invariant: the one classifier for the launch check, the tripwire
    and the Test. A call reaches the bridge only when its name is
    ``mcp__<bridge name>__<tool>`` and an ACP ``kind`` it carries is not one
    of :data:`NOT_BRIDGE_KINDS`. It is :attr:`CallClass.BRIDGE` when the
    bridge offers that tool this turn, and :attr:`CallClass.NOT_OFFERED` when
    it does not: the launch check holds the CLI to the bridge as its only MCP
    server under that name, so nothing else can answer it. A name in ``web``
    is :attr:`CallClass.WEB`: the engine's own web tool, which the turn
    allows only while its program runs behind the egress guard. A name in
    ``lookup`` is :attr:`CallClass.LOOKUP` on a turn with the bridge. With
    ``listed`` and ``missing``, a name ``listed`` does not hold that
    ``missing`` allows is :attr:`CallClass.UNKNOWN`; without them, and for any
    other name, the call is :attr:`CallClass.OWN`.

    Args:
        name: The tool name as the engine reported it.
        bridge: The turn's bridge, or None for a turn with no tools.
        kind: The ACP tool kind, or None where the protocol has none.
        web: The engine's own web tools on this turn, empty when they are off.
        lookup: The engine's own tool lookup (``Confinement.lookup_tools``).
        commands: The engine's own shell tools, on a turn with commands on;
            empty on every other turn.
        listed: Every tool the engine reported it has this turn, from the
            report the launch check read; None before that report.
        missing: How the engine refuses a name it has no tool for
            (``Confinement.missing_tools``); None when its spec declares none.
    """
    if not isinstance(name, str):
        return CallClass.OWN
    if name in web:
        return CallClass.WEB
    if name in commands:
        return CallClass.COMMAND
    if bridge is None:
        return CallClass.OWN
    if name in lookup:
        return CallClass.LOOKUP
    if kind is not None and (not isinstance(kind, str) or kind in NOT_BRIDGE_KINDS):
        return CallClass.OWN
    if bridge.bare_name(name) is not None:
        return CallClass.BRIDGE
    prefix = f"mcp__{bridge.name}__"
    if name.startswith(prefix) and _TOOL_NAME.fullmatch(name[len(prefix) :]):
        return CallClass.NOT_OFFERED
    if missing is not None and listed is not None and name not in listed and missing.holds(name):
        return CallClass.UNKNOWN
    return CallClass.OWN


def is_bridge_call(name: object, bridge: BridgeMount | None, kind: object = None) -> bool:
    """Whether :func:`classify_call` reads the call as a tool the bridge offers this turn."""
    return classify_call(name, bridge, kind) is CallClass.BRIDGE
