"""The quick model for one message, when the operator switched it on.

Engines move to a fast model of their own list; API chats to an enabled,
tested model row of the same provider and address. A routed run is offered no
order tools, by the caller.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from database import agent_db
from services.agent import settings, turn_route
from services.agent.catalog import get_model_meta
from services.agent.engines import models as engine_models
from services.agent.engines.spec import EngineSpec
from utils.logging import get_logger

logger = get_logger(__name__)

#: The notice an answer carries when the quick model gave it.
NOTICE = "quick_model"


@dataclass(frozen=True)
class Quick:
    """Where a routed message goes: the model the engine or provider takes, and its name."""

    model: str
    label: str
    row_id: int | None = None

    def notice(self) -> dict[str, Any]:
        return {"type": NOTICE, "model": self.label}


@dataclass(frozen=True)
class _Signals:
    prior_turn_used_tools: bool = False
    context_tokens: int | None = None


def _signals(conversation_id: int | None) -> _Signals:
    last = agent_db.last_answer(conversation_id) if conversation_id is not None else None
    if last is None:
        return _Signals()
    tools = [tool for tool in last["tools"] if isinstance(tool, Mapping)]
    usage: Mapping[str, Any] = next(
        (n for n in last["notices"] if isinstance(n, Mapping) and n.get("type") == "usage"), {}
    )
    used = usage.get("context_tokens")
    tokens = used if isinstance(used, int) and not isinstance(used, bool) and used > 0 else None
    return _Signals(bool(tools), tokens)


def _window(model: str) -> int | None:
    try:
        meta = get_model_meta(model)
    except Exception:
        logger.exception("Could not read the context window of %s", model)
        return None
    window = meta.max_input_tokens if meta is not None else None
    return window if isinstance(window, int) and window > 0 else None


def for_engine(
    spec: EngineSpec, current: str | None, message: str, conversation_id: int | None
) -> Quick | None:
    """The engine's quick model for this message, or None to keep ``current``.

    None for a row on the engine's own default (``current`` empty): its next
    message names no model, so a resumed session could stay on the quick one.
    """
    if not current or not settings.is_quick_model_enabled():
        return None
    known = engine_models.known_models(spec)
    signals = _signals(conversation_id)
    route = turn_route.route(
        message,
        current=current,
        options=[model.id for model in known],
        prior_turn_used_tools=signals.prior_turn_used_tools,
        context_tokens=signals.context_tokens,
    )
    if route.quick is None:
        return None
    label = next((model.label for model in known if model.id == route.quick), route.quick)
    return Quick(route.quick, label)


def _rows_like(current: Any) -> dict[str, Mapping[str, Any]]:
    """Enabled, tested API rows of ``current``'s provider and address, by model name."""
    return {
        str(row["model_name"]): row
        for row in agent_db.list_models(enabled_only=True)
        if row["id"] != current.id
        and row["provider_kind"] == current.provider_kind
        and (row["base_url"] or None) == (current.base_url or None)
        and row["last_test_ok"] is True
    }


def for_api(
    current: Any, message: str, *, attachments: int, conversation_id: int | None
) -> Quick | None:
    """The provider's quick model row for this message, or None to keep ``current``.

    Args:
        current: The resolved model the message would run on.
        message: What the operator typed.
        attachments: How many files ride with it.
        conversation_id: The conversation, None for a new one.
    """
    if not settings.is_quick_model_enabled():
        return None
    by_name = _rows_like(current)
    signals = _signals(conversation_id)
    route = turn_route.route(
        message,
        current=str(current.model_name),
        options=list(by_name),
        attachments=attachments,
        prior_turn_used_tools=signals.prior_turn_used_tools,
        context_tokens=signals.context_tokens,
        window_of=_window,
    )
    if route.quick is None:
        return None
    row = by_name[route.quick]
    return Quick(route.quick, str(row["display_name"] or route.quick), int(row["id"]))


def for_summary(current: Any) -> int | None:
    """The quick model row that writes a conversation's summary, or None for ``current``."""
    if not settings.is_quick_model_enabled():
        return None
    by_name = _rows_like(current)
    quick = turn_route.fast_model(by_name, str(current.model_name))
    return int(by_name[quick]["id"]) if quick is not None else None
