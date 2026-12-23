"""The text of a chat app's approval card, exactly as the call holds it.

SECURITY: a trader approves what the card shows, so nothing in a call may be
there without being seen. A character a reader cannot see, or one that moves
the words around it, is written as its code point, and a long call is cut into
parts that together hold every character.
"""

from __future__ import annotations

import re
import unicodedata

HIDDEN_SHOWN = (
    "A name such as [U+200B] stands for one character of this request that would not show here "
    "as it is."
)

#: Characters that show as nothing, or as a plain space, outside the categories below.
_BLANK = re.compile(
    "[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2800\u3164\ufe00-\ufe0f\uffa0"
    "\U000e0100-\U000e01ef]"
)
_HIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Cn", "Co", "Cs", "Zl", "Zp", "Zs"})
_SHOWN_AS_IS = frozenset(" \n\t")


def _named(char: str) -> str:
    return f"[U+{ord(char):04X}]"


def _hidden(char: str) -> bool:
    if char in _SHOWN_AS_IS:
        return False
    return unicodedata.category(char) in _HIDDEN_CATEGORIES or _BLANK.match(char) is not None


def visible(text: str, also: re.Pattern[str] | None = None) -> str:
    """``text`` with every hidden character written out, and a note when there was one.

    ``also`` matches what the app itself would not show as typed.
    """
    shown = "".join(_named(char) if _hidden(char) else char for char in text)
    if also is not None:
        shown = also.sub(lambda found: "".join(map(_named, found.group())), shown)
    return text if shown == text else f"{shown}\n\n{HIDDEN_SHOWN}"


def parts(text: str, limit: int) -> list[str]:
    """``text`` in parts of at most ``limit`` characters, after a line end where one is near;
    joined, they are ``text`` again."""
    found: list[str] = []
    start = 0
    while len(text) - start > limit:
        line_end = text.rfind("\n", start + limit // 2, start + limit)
        end = line_end + 1 if line_end >= 0 else start + limit
        found.append(text[start:end])
        start = end
    return [*found, text[start:]] if text[start:] else found
