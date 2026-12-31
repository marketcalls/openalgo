"""A routine's check that watches a page: it wakes the bot only when the page's words change.

Each run reads the page through the agent's guarded reader
(``services.agent.page_reader``: public addresses only, checked again on every
redirect, standard ports, a size cap and a deadline), keeps its readable text,
each line with its spaces folded and blank lines dropped, cut to
:data:`TEXT_CHARS`, and the SHA-256 of that text. The first read is kept and
wakes nobody. A read whose text hashes the same as the one kept wakes nobody.
A changed text wakes the bot with what changed, the lines removed and added,
cut to :data:`DIFF_CHARS`. A page that cannot be read fails the run, and is
never taken for a change.

SECURITY: the address is one the trader typed, on the Automations page or in
the chat where the bot set the routine, accepted as ``web_fetch`` accepts an
address (``websearch.check_fetch_url``), so an address a model made up cannot
carry data out in its path or query.
"""

from __future__ import annotations

import difflib
import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from services.agent import page_reader
from services.agent.tools.websearch import check_fetch_url

TEXT_CHARS = 20_000
DIFF_CHARS = 4000
FIRST_READ = "Read the page for the first time; the bot wakes when it changes."
SAME = "The page has not changed."
NOT_TYPED = "The trader did not type that address here: ask them for the link to watch."


class PageRefusal(ValueError):
    """An address a routine cannot watch; the message says why."""


def checked_url(raw: Any, typed: str) -> str:
    """The address to watch, as the trader typed it in ``typed``.

    Raises:
        PageRefusal: It is not an http or https address on a standard port of
            a public host, or the trader did not type it.
    """
    asked = raw.strip() if isinstance(raw, str) else ""
    if not asked:
        raise PageRefusal("A page watch needs the address of the page.")
    alone = check_fetch_url(asked, asked, {})
    if not alone.allowed:
        raise PageRefusal(f"That page cannot be watched. {alone.reason}")
    found = check_fetch_url(asked, typed, {})
    if not found.allowed:
        raise PageRefusal(NOT_TYPED)
    if asked.lower().startswith("http://"):
        return "http://" + found.url.split("://", 1)[1]
    return found.url


def text_of(page: page_reader.Page) -> str:
    """A page's readable text as the watch keeps and compares it."""
    lines = (" ".join(line.split()) for line in page.text.splitlines())
    return "\n".join(line for line in lines if line)[:TEXT_CHARS]


@dataclass(frozen=True)
class Reading:
    """One read of a watched page.

    Attributes:
        wakes: Whether the bot wakes for it: the text changed since the read kept.
        state: What to keep of it: ``hash``, ``text`` and ``at``, UTC ISO.
        diff: The lines removed and added since the read kept, cut to size.
        outcome: What the run's row says when it wakes nobody.
    """

    wakes: bool
    state: dict[str, str]
    diff: str = ""
    outcome: str = ""


def read(url: str, kept: Mapping[str, Any], now_utc: datetime) -> Reading:
    """Read the page and compare it with what was ``kept`` of the read before.

    Raises:
        page_reader.PageUnreadable: The page could not be read; the message says why.
    """
    text = text_of(page_reader.read(url))
    state = {
        "hash": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "text": text,
        "at": now_utc.replace(tzinfo=UTC).isoformat(),
    }
    if not kept.get("hash"):
        return Reading(False, state, outcome=FIRST_READ)
    if kept["hash"] == state["hash"]:
        return Reading(False, state, outcome=SAME)
    return Reading(True, state, diff=_diff(str(kept.get("text") or ""), text))


def _diff(before: str, after: str) -> str:
    changed = difflib.unified_diff(
        before.splitlines(), after.splitlines(), "before", "after", n=1, lineterm=""
    )
    text = "\n".join(changed)
    if len(text) <= DIFF_CHARS:
        return text
    return f"{text[:DIFF_CHARS].rstrip()}\n(more changed than is shown)"


def findings(url: str, reading: Reading, kept_at: str) -> str:
    """What the woken bot reads of a change: the address, when it was read before, the diff."""
    return (
        f"The page {url} changed since it was read at {kept_at or 'the last run'}.\n"
        "Lines starting with - were removed and lines starting with + were added:\n\n"
        f"{reading.diff}"
    )
