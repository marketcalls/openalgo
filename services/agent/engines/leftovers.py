"""What engines leave on this machine beside their programs, cleared: a deleted
chat's folders and app container once its turn has let go, those of chats that
are gone at app start, and all of them before an engine's own copy is removed."""

from __future__ import annotations

from collections.abc import Callable

from services.agent.engines import run
from services.agent.engines.spec import EngineSpec, Leftovers, all_specs, get_spec
from utils import real_threading
from utils.logging import get_logger

logger = get_logger(__name__)

RELEASE_WAIT_S = 120.0


def _of(spec: EngineSpec) -> Leftovers | None:
    return spec.install.leftovers


def _in_background(name: str, work: Callable[[], None]) -> None:
    def guarded() -> None:
        try:
            work()
        except Exception:
            logger.exception(f"Could not clear what an engine left ({name})")

    real_threading.Thread(target=guarded, name=name, daemon=True).start()


def after_delete(kind: str | None, conversation_id: int) -> bool:
    """Clear a deleted chat's leftovers of ``kind`` on a thread of its own, once
    its turn has let go. False for an engine that leaves none."""
    if kind is None:
        return False
    try:
        leftovers = _of(get_spec(kind))
    except KeyError:
        return False
    if leftovers is None:
        return False

    def clear() -> None:
        run.wait_released(conversation_id, RELEASE_WAIT_S)
        leftovers.conversation(conversation_id)

    _in_background(f"engine-{kind}-leftovers", clear)
    return True


def stale_in_background() -> None:
    """At app start: clear what each engine left for chats that are gone."""
    for spec in all_specs():
        leftovers = _of(spec)
        if leftovers is not None:
            _in_background(f"engine-{spec.kind}-stale", leftovers.stale)


def everything(spec: EngineSpec) -> None:
    """Clear all ``spec`` left for this install. Real threads only."""
    leftovers = _of(spec)
    if leftovers is not None:
        leftovers.everything()


def shared(spec: EngineSpec) -> bool:
    """Whether another install under this account still uses ``spec``'s own copy."""
    leftovers = _of(spec)
    return leftovers is not None and leftovers.shared()
