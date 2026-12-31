# Partly ported from OpenMausBot (server/turn-route.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python, trading and order words added, no effort or variant handling.
"""Which model answers a message: the one the operator chose, or a quicker one.

A short message with no code, no attachment and nothing to act on, after an
answer that used no tools, goes to a fast model of the same provider when the
operator has one: a Haiku, a Flash, a mini. The quick model never places an
order: a message that names one is never routed, and the caller offers a routed
run no order tools.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Literal

Tier = Literal["simple", "complex"]

SIMPLE_CHARS = 280
SIMPLE_LINES = 4
MAX_QUESTIONS = 2
#: A conversation that already fills this share of the quick model's window
#: stays on the chosen model, so a long chat never moves to a smaller window.
QUICK_CONTEXT_SHARE = 0.6

_ACTION = re.compile(
    r"\b(build|fix|debug|implement|refactor|write|create|generate|deploy|install|run|test"
    r"|search|find|look up|browse|open|edit|change|update|delete|remove|rename|move|migrate"
    r"|analy[sz]e|review|compare|research|summari[sz]e|translate|draft|send|email|schedule"
    r"|download|upload|scrape|plan|design|calculate|convert|backtest|scan|screen|optimi[sz]e"
    r"|code|script|strategy|strategies|python|pine|alert|alerts|watch|monitor)\b",
    re.I,
)
#: Anything that could lead to an order. Over-matching only keeps a message on
#: the chosen model.
_ORDER = re.compile(
    r"\b(buy|sell|order|orders|place|exit|square|squareoff|close|cancel|modify|short|cover"
    r"|hedge|book|stop ?loss|sl|trail|trade|trades|execute|enter|entry|quantity|qty|lot|lots"
    r"|invest|average|averaging|accumulate|add|reduce|trim)\b",
    re.I,
)
_CODE = re.compile(
    r"```|`[^`\n]+`|\b(function|const|let|class|import|def)\b|(?i:\bselect\b[\s\S]*\bfrom\b)"
    r"|[{};]\s*$"
    r"|\w+\.(ts|tsx|js|py|go|rs|json|md|sh|yml|yaml|sql|css|html|csv|xlsx|pdf)\b"
    r"|https?://|(^|\s)[~.]?/[\w.-]+/",
    re.M,
)
_CONTINUE = re.compile(
    r"^(yes|yep|yeah|ok(ay)?|sure|go( ahead| on)?|do it|continue|proceed|please do"
    r"|sounds good|retry|try again)(?=$|\W)",
    re.I,
)
_ACK = re.compile(
    r"^(thanks|thank you|thx|ty|cool|nice|great|perfect|awesome|got it|lol|haha)\b[\s!.]*$",
    re.I,
)
_FAST = re.compile(
    r"(^|[-_/. ])(haiku|flash|mini|nano|lite|small|fast|instant|spark|turbo|air)(?=$|[-_/. \d])",
    re.I,
)
_VENDOR = re.compile(
    r"^(gpt|o\d|claude|gemini|glm|deepseek|grok|qwen|mistral|llama|composer|kimi)", re.I
)


def classify(text: str, *, attachments: int = 0, prior_turn_used_tools: bool = False) -> Tier:
    """Whether a message is simple enough for the quick model."""
    text = text.strip()
    if not text or attachments > 0:
        return "complex"
    if len(text) > SIMPLE_CHARS or len(text.splitlines()) > SIMPLE_LINES:
        return "complex"
    if _CODE.search(text) or _ACTION.search(text) or _ORDER.search(text):
        return "complex"
    if _CONTINUE.search(text):
        return "complex"
    if prior_turn_used_tools and not _ACK.search(text):
        return "complex"
    if text.count("?") > MAX_QUESTIONS:
        return "complex"
    return "simple"


def is_fast(model: str) -> bool:
    """Whether a model id names a provider's quick model."""
    return bool(_FAST.search(model))


def _vendor(model: str) -> str | None:
    match = _VENDOR.match(model.rsplit("/", 1)[-1])
    return match.group(1).lower() if match else None


def fast_model(options: Iterable[str], current: str) -> str | None:
    """The first quick model among ``options`` from the same vendor as ``current``.

    None when ``current`` is already quick, its vendor is not known, or no option
    qualifies. A caller passes only one provider's models; the vendor check
    keeps a router such as OpenRouter from moving a Claude chat to another
    vendor's model.
    """
    vendor = _vendor(current)
    if vendor is None or is_fast(current):
        return None
    for option in options:
        if option != current and is_fast(option) and _vendor(option) == vendor:
            return option
    return None


@dataclass(frozen=True)
class Signals:
    """What the conversation's last answer says about the next message.

    Attributes:
        prior_turn_used_tools: The last answer called a tool.
        context_tokens: How much of a model's context the conversation fills,
            None for a conversation with no answer yet.
    """

    prior_turn_used_tools: bool = False
    context_tokens: int | None = None


NO_SIGNALS = Signals()


@dataclass(frozen=True)
class Route:
    """The model a message goes to. ``quick`` is set only when it was moved."""

    tier: Tier
    quick: str | None = None


def route(
    text: str,
    *,
    current: str,
    options: Iterable[str],
    attachments: int = 0,
    signals: Signals = NO_SIGNALS,
    window_of: Callable[[str], int | None] = lambda _model: None,
) -> Route:
    """Where one message goes, given the chosen model and the provider's other models.

    A conversation with answers moves only when ``window_of`` knows the quick
    model's window and the conversation fits :data:`QUICK_CONTEXT_SHARE` of it.
    """
    tier = classify(
        text, attachments=attachments, prior_turn_used_tools=signals.prior_turn_used_tools
    )
    if tier == "complex":
        return Route(tier)
    quick = fast_model(options, current)
    if quick is None:
        return Route(tier)
    used = signals.context_tokens
    if used is not None and not fits(used, window_of(quick)):
        return Route(tier)
    return Route(tier, quick)


def fits(tokens: int, window: int | None) -> bool:
    """Whether ``tokens`` fit the quick model's ``window``; never when it is unknown."""
    return window is not None and tokens <= QUICK_CONTEXT_SHARE * window
