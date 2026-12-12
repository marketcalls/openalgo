"""Characters that reorder how text is shown (Trojan Source, CVE-2021-42574).

SECURITY: a trader approves code and workflows by reading them, and one of
these makes the text they read differ from the text that runs. Every save the
trader approves refuses them, and a card shows each as its code point.
"""

from __future__ import annotations

BIDI_CONTROLS = frozenset(
    "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u200e\u200f\u061c"
)


def first_reordering(text: str) -> str | None:
    """Where the first reordering character of ``text`` is, such as ``U+202E on line 3``;
    None when there is none."""
    at = next((index for index, char in enumerate(text) if char in BIDI_CONTROLS), None)
    if at is None:
        return None
    return f"U+{ord(text[at]):04X} on line {text.count(chr(10), 0, at) + 1}"


def visible(text: str) -> str:
    """``text`` with each reordering character written out as ``<U+202E>``."""
    return "".join(f"<U+{ord(char):04X}>" if char in BIDI_CONTROLS else char for char in text)
