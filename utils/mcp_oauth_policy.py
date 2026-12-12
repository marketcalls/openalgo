"""Remote MCP's two OAuth settings, and the addresses of the AI apps it knows.

``MCP_OAUTH_REQUIRE_APPROVAL`` and ``MCP_OAUTH_WRITE_SCOPE_ENABLED`` are read
here and nowhere else, so the OAuth server, the MCP transport, the boot
warnings and the admin page agree on what a missing key means. ``.sample.env``
carries the same values, and a test holds the two together.
"""

from __future__ import annotations

import os
from collections.abc import Iterable
from urllib.parse import urlparse

from utils.mcp_tool_registry import SCOPE_WRITE_ORDERS

REQUIRE_APPROVAL_KEY = "MCP_OAUTH_REQUIRE_APPROVAL"
WRITE_SCOPE_KEY = "MCP_OAUTH_WRITE_SCOPE_ENABLED"

# Security invariant: a key that is missing, empty or holds anything but True
# or False keeps the safe setting. Approval turns off only on an explicit
# False, and order placement turns on only on an explicit True. Auto-approval
# lets anyone register a connector that sends the sign-in to their own site
# and then ask the trader to click Approve.
REQUIRE_APPROVAL_DEFAULT = True
WRITE_SCOPE_DEFAULT = False

#: Domains the hosted AI apps send a sign-in back to; their subdomains count.
KNOWN_AI_CLIENT_DOMAINS = ("claude.ai", "claude.com", "chatgpt.com", "openai.com")
#: A command-line tool on the trader's own computer signs in through these.
LOOPBACK_HOSTS = ("localhost", "127.0.0.1")

ORDER_PLACEMENT_OFF_MESSAGE = (
    "Placing, changing and cancelling orders through Remote MCP is turned off on "
    "this OpenAlgo server, so nothing was sent. The account owner can turn it on "
    "under Admin > Remote MCP."
)


def _setting(key: str, default: bool) -> bool:
    value = (os.getenv(key) or "").strip().lower()
    if value == "true":
        return True
    if value == "false":
        return False
    return default


def approval_required() -> bool:
    """Whether a newly registered connector waits for the admin's approval."""
    return _setting(REQUIRE_APPROVAL_KEY, REQUIRE_APPROVAL_DEFAULT)


def order_placement_allowed() -> bool:
    """Whether ``write:orders`` may be granted and used at all."""
    return _setting(WRITE_SCOPE_KEY, WRITE_SCOPE_DEFAULT)


def usable_scopes(scopes: Iterable[str]) -> list[str]:
    """``scopes`` in their order, less ``write:orders`` while order placement is off."""
    allowed = order_placement_allowed()
    return [scope for scope in scopes if allowed or scope != SCOPE_WRITE_ORDERS]


def redirect_host(uri: str) -> str:
    """The host a redirect URI sends the sign-in to, lower-cased; empty if none."""
    return (urlparse(uri).hostname or "").lower()


def is_known_ai_client_host(host: str) -> bool:
    """True for a hosted AI app's sign-in address or the trader's own computer."""
    name = host.lower().rstrip(".")
    if name in LOOPBACK_HOSTS:
        return True
    return any(name == domain or name.endswith(f".{domain}") for domain in KNOWN_AI_CLIENT_DOMAINS)
