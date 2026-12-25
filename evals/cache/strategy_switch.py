"""A strategy's webhook kill switch and token rotation take effect on the next webhook (#1098).

The webhook path caches a token's digest to the strategy's id and reads the
strategy row itself on every call, so a lock or a rotation must show at once,
with the lookup cache warm.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import uuid4

from evals.cache.runner import Verdict
from evals.common.context import SuiteContext

USER = "evals-strategy-switch"


def _strategy(store: Any, name: str) -> tuple[int, str]:
    created, error = store.create_strategy(
        USER,
        {
            "name": name,
            "underlying": "NIFTY",
            "underlying_exchange": "NSE_INDEX",
            "legs": [{"id": 1, "segment": "options", "position": "S", "lots": 1}],
        },
    )
    if error or created is None:
        raise RuntimeError(f"could not create the strategy: {error}")
    return int(created["id"]), str(created["webhook_token"])


def _locked(store: Any, token: str) -> bool | None:
    row = store.get_strategy_by_webhook_token(token)
    return None if row is None else bool(row.webhook_locked)


def kill_switch(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """Lock, unlock and rotate with the lookup cache warm; each answers the change at once."""
    import database.strategy_module_db as store

    store.init_db()
    verdict = Verdict()
    strategy_id, token = _strategy(store, f"kill switch {uuid4().hex[:8]}")
    steps: list[str] = []
    try:
        verdict.expect(_locked(store, token) is False, "a new strategy's webhook starts locked")
        store.set_webhook_locked(strategy_id, USER, True)
        locked = _locked(store, token)
        steps.append(f"locked: {locked}")
        verdict.expect(
            locked is True,
            "the kill switch was engaged but the next webhook saw it released; orders keep going",
        )
        store.set_webhook_locked(strategy_id, USER, False)
        released = _locked(store, token)
        steps.append(f"released: {released}")
        verdict.expect(
            released is False, "the kill switch was released but the next webhook saw it engaged"
        )
        new_token, error = store.rotate_webhook_token(strategy_id, USER)
        old = store.get_strategy_by_webhook_token(token)
        fresh = store.get_strategy_by_webhook_token(new_token) if new_token else None
        fresh_id = None if fresh is None else int(fresh.id)
        steps.append(f"rotated: old {old is not None}, new resolves to {fresh_id}")
        verdict.expect(error is None and new_token is not None, f"the rotation failed: {error}")
        verdict.expect(old is None, "the token rotated away still resolves to the strategy")
        verdict.expect(fresh_id == strategy_id, "the new token does not resolve to its strategy")
    finally:
        store.delete_strategy(strategy_id, USER)
        store.db_session.remove()
    verdict.evidence = "; ".join(steps)
    return verdict
