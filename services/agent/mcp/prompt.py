"""The prompt section that teaches the model what each MCP server is for.

Generated from the registry, so a new server is described the moment it is
registered, and added to a run only when the MCP toolkit is offered to it: a
surface is never taught a tool it does not have.
"""

from __future__ import annotations

from collections.abc import Collection

from services.agent.mcp.registry import McpServerSpec, connectors_for_surface
from services.agent.prompts import PromptSection

__all__ = ["MCP_SECTION_KEY", "mcp_prompt_section"]

MCP_SECTION_KEY = "mcp"

# Straight after USING TOOLS (20) and before the domain sections. At 65 it sat
# at the very end of a prompt over 30k characters long, and in live testing the
# model answered every exchange statistic from web search instead; the surface
# section still comes later, so a surface's own rules keep the last word.
_ORDER = 22

_RULES = """
- The broker tools come first for live quotes, intraday candles, depth, option
  chains, funds, positions and orders. Use these servers for what the broker
  does not give.
- Each server below is the publisher's own data, not a website about it. When
  the operator asks for data its line names, call the server. Never answer
  those from web search or web research, which restate the same numbers second
  hand; keep web search for news, commentary and events.
- A server holds only what its line names, not everything its publisher puts
  out. For anything else, do not call it or list its tools to look: answer from
  the broker tools, or from web search when you have it.
- Pass the server key exactly. When unsure of a tool's name or arguments, call
  list_mcp_tools first, with tool set for one tool's full arguments. Cached.
- A long list answer comes page by page as columns and rows. To find, sort,
  rank or count rows in it, call call_mcp_tool again with the same arguments
  and sql, one SELECT over the table result, instead of reading every page.
- If a server fails, say the source is unavailable right now and answer from
  the broker tools where you can. Do not retry it more than once.
- Media a server returns as media (an image or audio block, a media link)
  shows in the chat by itself, and the answer's note says so. An address in
  an answer's text shows nothing: when it is the output the operator asked
  for, call show_media with it. Never show an example, a sample or a
  thumbnail. Say something is on screen only when the note or show_media
  says it is.
"""


_APPROVAL_RULE = (
    "- A tool list_mcp_tools marks approval_required runs only through "
    "request_mcp_action, with the same server, tool and arguments: the operator "
    "sees the exact arguments and approves or declines. call_mcp_tool refuses it. "
    "Say what the call will do before asking."
)

_NO_APPROVAL_RULE = (
    "- A tool list_mcp_tools marks approval_required needs the operator's approval, which "
    "cannot be asked for in this conversation: do not call it, and say it cannot run here."
)


def _sentence(text: str) -> str:
    """``text`` ending in exactly one full stop, or "" for empty text."""
    text = " ".join(str(text or "").split()).rstrip(" .")
    return f"{text}." if text else ""


_NEEDS_SIGN_IN = (
    " It needs the operator to sign in first and answers nothing until then; a call shows "
    "them the sign-in."
)


def _needs_sign_in(spec: McpServerSpec) -> bool:
    """Whether a connector that signs in holds no working sign-in now."""
    if not spec.oauth:
        return False
    from services.agent.mcp import oauth

    try:
        state = oauth.on_hub(oauth.auth_state, spec.key, spec.url)
    except Exception:
        return False
    return state in (oauth.STATE_NEEDS_SIGN_IN, oauth.STATE_EXPIRED)


def _server_line(spec: McpServerSpec) -> str:
    """One bullet describing one server.

    Args:
        spec: The server.

    Returns:
        ``- key (title): use for ... caveats``, and whether it needs a sign-in.
    """
    purpose = _sentence(spec.use_for) or _sentence(spec.description)
    line = f"- {spec.key} ({spec.title})"
    if purpose:
        line += f": use for {purpose}" if spec.use_for else f": {purpose}"
    caveats = _sentence(spec.caveats)
    if caveats:
        line += f" {caveats}"
    if _needs_sign_in(spec):
        line += _NEEDS_SIGN_IN
    return line


def mcp_prompt_section(
    surface: str, *, approvals: bool = True, connectors: Collection[str] | None = None
) -> PromptSection | None:
    """The section for one surface, or None when no server is offered there.

    Args:
        surface: ``chat``, ``chart`` or ``voice``.
        approvals: The run can ask the operator to approve a call with
            ``request_mcp_action``. Without it a tool that needs approval is
            described as unavailable.
        connectors: The connector keys the run's bot may reach, None for every one.

    Returns:
        A :class:`PromptSection` keyed :data:`MCP_SECTION_KEY`, or None.
    """
    offered = connectors_for_surface(surface, connectors)
    if not offered:
        return None
    servers = [connector.spec for connector in offered]
    approval = any(connector.asks_approval for connector in offered)
    if approval and approvals:
        intro = (
            "External data services, reached with list_mcp_tools, call_mcp_tool and "
            "request_mcp_action."
        )
    elif approval:
        intro = "External data services, reached with list_mcp_tools and call_mcp_tool."
    else:
        intro = "Read-only data services, reached with list_mcp_tools and call_mcp_tool."
    lines = [intro, *(_server_line(spec) for spec in servers), _RULES.strip()]
    if approval:
        lines.append(_APPROVAL_RULE if approvals else _NO_APPROVAL_RULE)
    providers = sorted({spec.provider for spec in servers if spec.provider})
    if providers:
        # Once for every server rather than once per server: it is the
        # publisher's condition on the data, and the prompt budget is shared.
        lines.append(
            f"- Name {' and '.join(providers)} as the source. The data is published for "
            "information and education."
        )
    body = "\n".join(lines)
    return PromptSection(key=MCP_SECTION_KEY, title="EXTERNAL DATA (MCP)", body=body, order=_ORDER)
