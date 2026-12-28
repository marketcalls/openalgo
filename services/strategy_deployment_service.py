"""Resolve Live vs Sandbox execution mode per strategy.

When a trader tests multiple strategies simultaneously, they may keep most
strategies in Sandbox while promoting one or two specific strategies to Live
(or hold a single strategy in Sandbox while the platform is Live).

Precedence:
1. Explicit caller pin (``force_live=True`` or ``force_analyze=True``) wins.
2. Per-strategy deployment rule in ``strategy_deployments`` (``'live'`` or
   ``'sandbox'``). If the strategy book is initialized and reading the rule
   fails, we fail closed and return an error so an order is never routed to
   the wrong destination.
3. Platform-wide ``get_analyze_mode()`` toggle.
"""

from database.settings_db import get_analyze_mode
from database.strategy_book_db import (
    StrategyBookUnavailable,
    get_order_tag,
    get_strategy_deployment_mode,
    is_initialized,
    normalize_book_mode,
)
from utils.logging import get_logger

logger = get_logger(__name__)


def _resolve_user_id(api_key: str | None, user_id: str | None) -> str | None:
    if user_id:
        return user_id
    if not api_key:
        return None
    try:
        from database.auth_db import verify_api_key

        return verify_api_key(api_key)
    except Exception:
        logger.exception("Could not resolve user from API key for strategy deployment lookup")
        return None


def resolve_strategy_analyze_mode(
    strategy: str | None,
    *,
    api_key: str | None = None,
    user_id: str | None = None,
    force_live: bool = False,
    force_analyze: bool = False,
) -> tuple[bool, str | None]:
    """Return ``(use_analyze_mode, error_message)`` for an order operation.

    When ``error_message`` is not None, the caller MUST refuse the order
    rather than guessing Live vs Sandbox.
    """
    if force_live and force_analyze:
        return True, "Conflicting execution mode pins; cannot route order safely"
    if force_live:
        return False, None
    if force_analyze:
        return True, None

    clean_strategy = (strategy or "").strip() if isinstance(strategy, str) else ""
    if clean_strategy and is_initialized():
        owner = _resolve_user_id(api_key, user_id)
        try:
            override = get_strategy_deployment_mode(clean_strategy, user_id=owner)
        except StrategyBookUnavailable as exc:
            logger.error(f"Refusing order for strategy {clean_strategy!r}: {exc}")
            return (
                True,
                f"Could not verify Live or Sandbox deployment mode for strategy "
                f"{clean_strategy!r}. Open Strategy Book to check its deployment setting.",
            )
        if override == "live":
            return False, None
        if override == "sandbox":
            return True, None

    return bool(get_analyze_mode()), None


def resolve_order_analyze_mode(
    orderid: str | None,
    *,
    strategy: str | None = None,
    api_key: str | None = None,
    user_id: str | None = None,
    force_live: bool = False,
    force_analyze: bool = False,
) -> tuple[bool, str | None]:
    """Resolve Live vs Sandbox for an existing order (cancel/modify).

    Checks the recorded order tag first so a cancel or modify always hits the
    same pipe (Live or Sandbox) that created the order, even if the global
    toggle or strategy deployment rule was changed afterward.
    """
    if force_live and force_analyze:
        return True, "Conflicting execution mode pins; cannot route order safely"
    if force_live:
        return False, None
    if force_analyze:
        return True, None

    clean_orderid = str(orderid).strip() if orderid else ""
    if clean_orderid and is_initialized():
        tag = get_order_tag(clean_orderid)
        if tag is not None:
            tag_mode = normalize_book_mode(getattr(tag, "mode", None))
            return tag_mode == "analyze", None

    return resolve_strategy_analyze_mode(
        strategy,
        api_key=api_key,
        user_id=user_id,
    )
