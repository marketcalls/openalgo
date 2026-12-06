"""An engine's plan reaching its usage limit: how the CLIs say it, and what the trader reads.

Claude Code 2.1.337 reports a refused window as a ``rate_limit_event`` line whose
``rate_limit_info.status`` is ``rejected``, and the refused call as an api-error
assistant line with ``api_error: usage_limit_reached``. codex-cli 0.174.0 sends
``codexErrorInfo: usageLimitExceeded`` on the turn's error. Both also say it in
words, which :data:`USAGE_LIMIT` reads for a version that sends neither field.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

USAGE_LIMIT = re.compile(
    r"\busage limit\b|\breached your (?:specified )?(?:API )?usage limits\b"
    r"|\bhit your (?:(?!rate\b)[\w'’-]+ ){0,3}(?:limit|budget)\b"
    r"|\b(?:weekly|daily|monthly|subscription|usage|session|5-hour) limit reached\b"
    r"|\bout of (?:usage(?: credits)?|extra usage|credits)\b",
    re.I,
)

CLAUDE_LIMIT_ERROR = "usage_limit_reached"
CODEX_LIMIT_INFO = "usageLimitExceeded"

_IST = ZoneInfo("Asia/Kolkata")
_CODEX_RESET = re.compile(r"\btry again at ([^.]+)", re.I)


def claude_refused(info: object) -> float | None:
    """When a ``rate_limit_info`` that refuses the account resets, in epoch seconds.

    Returns:
        The reset time, ``0.0`` for a refusal that names none, and None when
        the window is not refused or the turn runs on extra usage.
    """
    if not isinstance(info, Mapping):
        return None
    if info.get("status") != "rejected" or info.get("isUsingOverage") is True:
        return None
    resets = info.get("resetsAt")
    if isinstance(resets, (int, float)) and not isinstance(resets, bool) and resets > 0:
        return float(resets)
    return 0.0


def claude_sentence(title: str, resets_at: float | None) -> str:
    """What the trader reads when Claude Code's plan refused the turn."""
    when = ""
    if resets_at:
        at = datetime.fromtimestamp(resets_at, UTC).astimezone(_IST)
        when = f" It resets at {at:%H:%M} IST on {at:%d %b}."
    return f"{title} has reached its plan's usage limit, so it cannot answer now.{when}"


def codex_sentence(title: str, said: str) -> str:
    """What the trader reads when Codex's plan refused the turn, with its own reset words."""
    found = _CODEX_RESET.search(said)
    when = f" It says to try again at {found.group(1).strip()}." if found else ""
    return f"{title} has reached its plan's usage limit, so it cannot answer now.{when}"
