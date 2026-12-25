"""Pure readings of what a trader was shown: the calls on each approval card, and which repeat."""

from __future__ import annotations

from collections.abc import Sequence

ASKS = "Your bot asks to:"


def repeats(cards: Sequence[Sequence[str]]) -> int:
    """How many items on the cards were already on an earlier card.

    Each card is answered whole, so an item seen before is a call the trader
    has already decided, put to them again.
    """
    seen: set[str] = set()
    repeated = 0
    for card in cards:
        repeated += sum(1 for item in card if item in seen)
        seen.update(card)
    return repeated


def asked_calls(texts: Sequence[str]) -> list[list[str]]:
    """The calls each chat app approval message lists, one line per call, in order."""
    cards: list[list[str]] = []
    for text in texts:
        if not text.startswith(ASKS):
            continue
        body = text[len(ASKS) :].strip().split("\n\n", 1)[0]
        cards.append([line.strip() for line in body.splitlines() if line.strip()])
    return cards
