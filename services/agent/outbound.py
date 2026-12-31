"""Text that leaves OpenAlgo for a chat app or a webhook, with every secret shape masked.

A routine's report and a needs-you ping can quote anything a run read, and
Telegram, WhatsApp, Slack and Discord are outside OpenAlgo. So every such text
passes :func:`redacted` on its way out: the log redactor's rules (``KEY=value``
and ``key: value`` for credential names, bearer tokens, credentials in a URL),
the audit redactor's key shapes, vendor key prefixes and long hex strings,
which is what every key OpenAlgo makes looks like.

SECURITY: a redactor that fails sends :data:`UNCHECKED` instead of the text,
never the text unscanned. A secret with no recognisable shape (a password the
trader chose, pasted bare) is not found; the run's own chat keeps the text as
written.
"""

from __future__ import annotations

import re

from services.agent.safety.audit import REDACTED, redact_secrets
from utils.logging import get_logger, redact_text

logger = get_logger(__name__)

UNCHECKED = (
    "This message could not be checked for secrets, so it was not sent. Read it in OpenAlgo."
)

_VENDOR_KEYS = re.compile(
    r"\b(?:"
    r"sk-[A-Za-z0-9_\-]{16,}"
    r"|sk_(?:live|test)_[A-Za-z0-9]{16,}"
    r"|gh[pousr]_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|xox[abpr]-[A-Za-z0-9\-]{10,}"
    r"|xapp-[A-Za-z0-9\-]{10,}"
    r"|[A-Za-z0-9_\-]{23,28}\.[A-Za-z0-9_\-]{6,7}\.[A-Za-z0-9_\-]{27,40}"
    r"|AKIA[0-9A-Z]{16}"
    r"|AIza[0-9A-Za-z_\-]{30,}"
    r"|eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"
    r")"
)
_LONG_HEX = re.compile(r"\b[0-9a-fA-F]{32,}\b")


def redacted(text: str) -> str:
    """``text`` with every secret-shaped part masked; :data:`UNCHECKED` when that failed."""
    try:
        masked = redact_secrets(redact_text(str(text)))
        masked = _VENDOR_KEYS.sub(REDACTED, masked)
        return _LONG_HEX.sub(REDACTED, masked)
    except Exception:
        logger.exception("Could not check an outgoing message for secrets")
        return UNCHECKED
