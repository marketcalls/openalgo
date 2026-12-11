"""Which agent settings a file may change here, and which it only shows.

A file's settings are someone's choices on another OpenAlgo. A choice that keeps
the agent as safe or safer (a lower limit, a narrower list) or only changes how
it looks may be applied when the trader ticks it. A switch that lets the agent
trade, spend, listen or reach further never is: the review shows it, and the
trader sets it on its own page.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from services.agent import settings as agent_settings
from services.agent.transfer.package import masked

#: Settings never exported: a path on the other computer, and the model choices.
NOT_EXPORTED = frozenset(
    {
        agent_settings.KEY_KILL_SWITCH_FILE,
        agent_settings.KEY_BACKUP_MODEL_ID,
        agent_settings.KEY_QUICK_MODEL,
    }
)

NEVER = (
    "It changes what the agent may do, so set it yourself on its settings page if you want it."
)
WIDER = "The file's value is less strict than yours, so yours stays."
UNREADABLE = "The file's value is not one this setting takes."

_NEVER_APPLIED = frozenset(
    {
        agent_settings.KEY_TRADING_ENABLED,
        agent_settings.KEY_REQUIRE_ANALYZER_MODE,
        agent_settings.KEY_KILL_SWITCH,
        agent_settings.KEY_ALLOW_BULK_DESTRUCTIVE,
        agent_settings.KEY_VOICE_ENABLED,
        agent_settings.KEY_VOICE_TRADING_ENABLED,
        agent_settings.KEY_MCP_ENABLED,
        agent_settings.KEY_MEMORY_NOTICE,
        agent_settings.KEY_ENGINE_RETEST,
        agent_settings.KEY_SYSTEM_PROMPT_OVERRIDE,
    }
)


def _lower(here: Any, there: Any) -> bool:
    return Decimal(there) < Decimal(here)


def _higher(here: Any, there: Any) -> bool:
    return Decimal(there) > Decimal(here)


def _narrower(here: Any, there: Any) -> bool:
    return set(there) < set(here)


def _wider_blocklist(here: Any, there: Any) -> bool:
    return set(there) > set(here)


def _allowlist(here: Any, there: Any) -> bool:
    """An empty allowlist lets every symbol through, so any list is narrower than none."""
    return bool(there) and (not here or set(there) < set(here))


def _spend_limit(here: Any, there: Any) -> bool:
    """Zero is no limit, so a limit is stricter than none and a lower one than a higher."""
    return Decimal(there) > 0 and (Decimal(here) == 0 or Decimal(there) < Decimal(here))


def _any(_here: Any, _there: Any) -> bool:
    return True


_STRICTER: dict[str, Callable[[Any, Any], bool]] = {
    agent_settings.KEY_MAX_ORDERS_PER_SESSION: _lower,
    agent_settings.KEY_MAX_ORDER_QUANTITY: _lower,
    agent_settings.KEY_MAX_ORDER_VALUE: _lower,
    agent_settings.KEY_MAX_PRICE_DEVIATION_PCT: _lower,
    agent_settings.KEY_MAX_FUNDS_UTILIZATION_PCT: _lower,
    agent_settings.KEY_DUPLICATE_ORDER_WINDOW_SECONDS: _higher,
    agent_settings.KEY_ALLOWED_EXCHANGES: _narrower,
    agent_settings.KEY_ALLOWED_PRODUCTS: _narrower,
    agent_settings.KEY_SYMBOL_ALLOWLIST: _allowlist,
    agent_settings.KEY_SYMBOL_BLOCKLIST: _wider_blocklist,
    agent_settings.KEY_MONTHLY_SPEND_LIMIT_USD: _spend_limit,
    agent_settings.KEY_DEFAULT_REASONING_EFFORT: _any,
    agent_settings.KEY_SHOW_USAGE: _any,
    agent_settings.KEY_VOICE_PROVIDER: _any,
    agent_settings.KEY_VOICE_MODEL: _any,
    agent_settings.KEY_VOICE_SPEAKER: _any,
    agent_settings.KEY_VOICE_AGENT_NAME: _any,
    agent_settings.KEY_VOICE_CONFIRM_WINDOW_SECONDS: _any,
    agent_settings.KEY_VOICE_IDLE_TIMEOUT_SECONDS: _any,
}

_KINDS: dict[type, tuple[type, ...]] = {
    bool: (bool,),
    int: (int,),
    Decimal: (str, int),
    frozenset: (list,),
    str: (str,),
}


@dataclass(frozen=True)
class SettingChoice:
    """One setting whose value in the file differs from this OpenAlgo's.

    Attributes:
        value: The file's value, typed, for :func:`services.agent.settings.stored_text`.
        shown: The file's value as the review shows it.
        reason: Why it is not offered; empty when it may be applied.
    """

    key: str
    value: Any
    here: Any
    shown: Any
    reason: str = ""

    @property
    def offered(self) -> bool:
        return not self.reason


def exported() -> dict[str, Any]:
    """This OpenAlgo's agent settings as a file holds them: JSON-safe, none of the excluded."""
    return {
        key: masked(value) if isinstance(value, str) else value
        for key, value in agent_settings.get_all(fresh=True).items()
        if key not in NOT_EXPORTED
    }


def _typed(key: str, raw: Any, here: Any) -> Any | None:
    """The file's value typed like this OpenAlgo's, or None when it is not one."""
    allowed = _KINDS.get(type(here), (str,))
    if isinstance(raw, bool) and bool not in allowed:
        return None
    if raw is None and key == agent_settings.KEY_SYSTEM_PROMPT_OVERRIDE:
        return here
    if not isinstance(raw, allowed):
        return None
    if isinstance(raw, list) and not all(isinstance(item, str) for item in raw):
        return None
    try:
        return agent_settings.checked_value(key, raw)
    except ValueError:
        return None


def choices(raw: Mapping[str, Any]) -> list[SettingChoice]:
    """The file's settings that differ from this OpenAlgo's, each offered or not, and why."""
    current = agent_settings.get_all(fresh=True)
    found: list[SettingChoice] = []
    for key in sorted(raw):
        if key in NOT_EXPORTED or key not in current:
            continue
        here = agent_settings.checked_value(key, current[key])
        value = _typed(key, raw[key], here)
        if value is not None and value == here:
            continue
        shown = raw[key] if isinstance(raw[key], str | int | bool | list) else None
        found.append(SettingChoice(key, value, current[key], shown, _reason(key, here, value)))
    return found


def _reason(key: str, here: Any, value: Any) -> str:
    if value is None:
        return UNREADABLE
    if key in _NEVER_APPLIED or key not in _STRICTER:
        return NEVER
    return "" if _STRICTER[key](here, value) else WIDER
