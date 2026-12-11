"""One checked strategy, run on the trader's bars in a process of its own.

The bars are fetched inside OpenAlgo before the run (``tools/backtest.py``)
and written beside the strategy in a scratch folder, so the run needs no
client, no API key and no network. :mod:`services.agent.backtest.child` runs
the strategy there through :func:`services.agent.routine_code.run_script`: the
routine sandbox, with its environment free of the server's secrets, its time
limit, output cap, memory cap and, on Windows, its Job Object.

At most :data:`RUNNING_AT_ONCE` run at a time on this server; one more is
refused at once rather than queued, and the model is told to try again.
"""

from __future__ import annotations

import json
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

from services.agent import routine_code
from services.agent.backtest import check, store
from utils import real_threading
from utils.logging import get_logger

logger = get_logger(__name__)

TIME_LIMIT = 90
RUNNING_AT_ONCE = 2
RESULT_BYTES = 2_000_000
SCRATCH_PREFIX = "openalgo-backtest-"
CHILD_SCRIPT = Path(__file__).resolve().with_name("child.py")
#: The files the run reads and writes in its folder, handed to it by name.
FILES = {
    "strategy": store.STRATEGY_FILE,
    "bars": "bars.csv",
    "benchmark": "benchmark.csv",
    "result": store.RESULT_FILE,
    "trades": store.TRADES_FILE,
    "tearsheet": store.TEARSHEET_FILE,
}
BUSY = (
    f"{RUNNING_AT_ONCE} backtests are running on this server already. "
    "Run this one again in a minute; nothing was run."
)


@dataclass(frozen=True)
class Plan:
    """What one run runs: the checked strategy, its period, its capital and its bars."""

    checked: check.Checked
    code: str
    start: str
    end: str
    capital: float
    bars: pd.DataFrame
    benchmark: pd.DataFrame | None = None


@dataclass
class Ran:
    """How a run went.

    Attributes:
        result: ``result.json`` as the run wrote it, or the reason it has none.
        folder: The scratch folder holding its trades and tearsheet, removed
            by :meth:`close`; None when nothing ran.
        printed: What the strategy printed.
        seconds: How long its process ran.
    """

    result: dict[str, Any]
    folder: Path | None = None
    printed: str = ""
    seconds: float = 0.0

    def close(self) -> None:
        """Remove the scratch folder."""
        if self.folder is not None:
            shutil.rmtree(self.folder, ignore_errors=True)
            self.folder = None


@dataclass
class _Slots:
    lock: Any = field(default_factory=real_threading.Lock)
    running: int = 0

    def take(self) -> bool:
        with self.lock:
            if self.running >= RUNNING_AT_ONCE:
                return False
            self.running += 1
            return True

    def give_back(self) -> None:
        with self.lock:
            self.running -= 1


_slots = _Slots()


def run(plan: Plan) -> Ran:
    """Run the plan's strategy to its end or its limits; blocks the caller until then."""
    if not _slots.take():
        return Ran(result=error(BUSY))
    try:
        return _run(plan)
    finally:
        _slots.give_back()


def _run(plan: Plan) -> Ran:
    folder = Path(tempfile.mkdtemp(prefix=SCRATCH_PREFIX))
    ran = Ran(result={}, folder=folder)
    try:
        _write_inputs(folder, plan)
        outcome = routine_code.run_script(
            folder, CHILD_SCRIPT, seconds=TIME_LIMIT, handed=_handed(plan)
        )
    except Exception:
        ran.close()
        raise
    ran.printed = outcome.output
    ran.seconds = round(outcome.seconds, 2)
    written = None if outcome.stopped else _read_result(folder / FILES["result"])
    if written is not None and (outcome.ok or written.get("status") == "error"):
        ran.result = written
    else:
        ran.result = error(_stopped(outcome))
    return ran


def _write_inputs(folder: Path, plan: Plan) -> None:
    (folder / FILES["strategy"]).write_text(plan.code, encoding="utf-8", newline="")
    plan.bars.to_csv(folder / FILES["bars"], index=False)
    if plan.benchmark is not None and len(plan.benchmark):
        plan.benchmark.to_csv(folder / FILES["benchmark"], index=False)


def _handed(plan: Plan) -> dict[str, Any]:
    return {
        "backtest": {
            "class_name": plan.checked.class_name,
            "start": plan.start,
            "end": plan.end,
            "capital": plan.capital,
            "builtins": sorted(check.BUILTINS),
            "files": FILES,
        }
    }


def _read_result(path: Path) -> dict[str, Any] | None:
    try:
        if not path.is_file() or path.stat().st_size > RESULT_BYTES:
            return None
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return loaded if isinstance(loaded, dict) else None


def _stopped(outcome: routine_code.Outcome) -> str:
    reason = outcome.failure() or "It ended without writing a result."
    if outcome.errors and not outcome.stopped:
        return f"{reason}\n{outcome.errors[-600:]}"
    return reason


def error(message: str) -> dict[str, Any]:
    """A failed run's result, in the shape the model reads."""
    return {"status": "error", "error": message, "traceback": []}
