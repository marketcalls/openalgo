# Partly ported from OpenMausBot (server/drivers/acp/opencode-model-refresh.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python, kept per engine kind in an agent setting, checked from the agent clock.
"""When an engine with a model catalog of its own (``ModelList.refresh``) reads
it again past its cache, so a model its maker adds appears by itself.

The agent clock asks :func:`check` on every tick; it looks at most once per
``check_every_s`` and, for each installed engine switched on whose last
refetch is ``every_s`` old on the wall clock, or recorded later than now,
records the time and has discovery refetch it on its next check. No prompt is
spent.
"""

from __future__ import annotations

import json
import time

from sqlalchemy.exc import SQLAlchemyError

from database import agent_db, agent_engines_db
from services.agent.engines import discovery
from services.agent.engines.spec import CatalogRefresh, EngineSpec, all_specs
from utils import real_threading
from utils.logging import get_logger

logger = get_logger(__name__)

_lock = real_threading.Lock()
_looked_at: float | None = None


def _refreshing() -> list[EngineSpec]:
    return [spec for spec in all_specs() if spec.models.refresh is not None]


def read_at() -> dict[str, float]:
    """When each engine kind last refetched its catalog, in unix seconds."""
    try:
        stored = json.loads(agent_db.get_setting(agent_db.SETTING_ENGINE_CATALOGS_READ) or "{}")
    except ValueError:
        return {}
    if not isinstance(stored, dict):
        return {}
    return {
        str(kind): float(at)
        for kind, at in stored.items()
        if isinstance(at, int | float) and not isinstance(at, bool)
    }


def _switched_on(kind: str) -> bool:
    try:
        return agent_engines_db.engine_switch(kind).enabled
    except SQLAlchemyError:
        logger.warning(f"Could not read whether {kind} is on for chats")
        return False


def _due(refresh: CatalogRefresh, read_at_s: float | None, now: float) -> bool:
    if read_at_s is None:
        return True
    elapsed = now - read_at_s
    return elapsed < 0 or elapsed >= refresh.every_s


def check(now: float | None = None) -> list[str]:
    """Have discovery refetch the catalog of each engine that is due. Call with
    an app context. Returns the kinds asked for."""
    global _looked_at
    specs = _refreshing()
    if not specs:
        return []
    now = time.time() if now is None else now
    every_check = min(spec.models.refresh.check_every_s for spec in specs if spec.models.refresh)
    with _lock:
        if _looked_at is not None and 0 <= now - _looked_at < every_check:
            return []
        _looked_at = now
    read = read_at()
    due = []
    for spec in specs:
        refresh = spec.models.refresh
        state = discovery.current_state(spec.kind)
        if refresh is None or state is None or state.installed is not True:
            continue
        if _due(refresh, read.get(spec.kind), now) and _switched_on(spec.kind):
            due.append(spec.kind)
    if not due:
        return []
    read.update(dict.fromkeys(due, now))
    if not agent_db.set_setting(agent_db.SETTING_ENGINE_CATALOGS_READ, json.dumps(read)):
        logger.warning("Could not record when the engines last read their model catalogs")
        return []
    saved = agent_db.engine_settings() or {}
    discovery.request_refresh(
        discovery.saved_cli_paths(saved), rescan=False, refetch=due, forced=False
    )
    return due


def forget() -> None:
    """Look again at the next :func:`check`. For tests."""
    global _looked_at
    with _lock:
        _looked_at = None
