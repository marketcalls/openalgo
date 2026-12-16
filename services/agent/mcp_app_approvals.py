"""One-time approvals for the Ask first calls a connector's view makes.

When a view in the chat calls a tool set to Ask first, OpenAlgo opens one
approval for exactly that call and the chat shows the trader a dialog. The
call runs only when the chat sends that approval's id back with the trader's
answer (``blueprints/agent_apps.py``).

Security invariants
-------------------

* **One call, once.** An approval names the trader, the chat, the view's kept
  page, the connector, the tool and a digest of the arguments. It is taken
  when it is answered, matched or not, so it never runs a second call or a
  call it was not opened for.
* **Short lived and bounded.** It lapses after :data:`APPROVAL_TTL_S`, and at
  most :data:`MAX_OPEN` are kept, the oldest dropped first.
* **Kept in this process.** The Agent is served by one worker. An approval
  opened in another process is not found, and the view has to ask again.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from utils import real_threading

__all__ = ["APPROVAL_TTL_S", "MAX_OPEN", "AskedCall", "open_for", "take"]

APPROVAL_TTL_S = 600.0
MAX_OPEN = 256

_now = time.monotonic
_lock = real_threading.Lock()
_open: OrderedDict[str, tuple[float, str]] = OrderedDict()


@dataclass(frozen=True)
class AskedCall:
    """One Ask first call a view made.

    Attributes:
        username: The trader whose chat holds the view.
        conversation_id: That chat.
        page: The digest of the view's kept page.
        server: The connector's key.
        tool: The tool the view called.
        arguments: The arguments it called it with.
    """

    username: str
    conversation_id: int
    page: str
    server: str
    tool: str
    arguments: Mapping[str, Any]

    def digest(self) -> str:
        body = json.dumps(
            [
                self.username,
                self.conversation_id,
                self.page,
                self.server,
                self.tool,
                self.arguments,
            ],
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        return hashlib.sha256(body.encode("utf-8")).hexdigest()


def open_for(call: AskedCall) -> str:
    """Open an approval for one call.

    Returns:
        The approval's id, which the chat sends back with the trader's answer.
    """
    approval = secrets.token_urlsafe(24)
    now = _now()
    with _lock:
        for key in [key for key, (opened, _) in _open.items() if now - opened > APPROVAL_TTL_S]:
            del _open[key]
        while len(_open) >= MAX_OPEN:
            _open.popitem(last=False)
        _open[approval] = (now, call.digest())
    return approval


def take(approval: Any, call: AskedCall) -> bool:
    """Take an approval, whether or not it fits.

    Returns:
        True when ``approval`` was opened for exactly ``call`` and has not lapsed.
    """
    if not isinstance(approval, str) or not approval:
        return False
    with _lock:
        held = _open.pop(approval, None)
    if held is None:
        return False
    opened, digest = held
    return _now() - opened <= APPROVAL_TTL_S and secrets.compare_digest(digest, call.digest())
