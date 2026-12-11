"""Every backtest the agent ran, kept on the data volume: per trader the newest
:data:`KEEP`, and of those only the newest that fit in :data:`KEEP_BYTES`.

A run is a folder ``db/agent_backtests/<owner>/<run id>/`` holding the
strategy's code, the run's settings, its result, and when it ran its trades
and tearsheet. ``<owner>`` is a digest of the trader's user name, so a run is
found only under the name of the trader who ran it: another trader's run id
reads as a missing one. A run id sorts by the time it was made, so the oldest
are the first names, and :func:`prune` removes the oldest past either cap. The
newest run is always kept, whatever its size: each file a run keeps has its own
cap (:data:`KEPT_OUTPUTS`).

A run is written into a folder of its own and renamed into place once whole,
so a reader never sees half of one.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import threading
import time
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from utils.logging import get_logger

logger = get_logger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
ROOT = PROJECT_ROOT / "db" / "agent_backtests"
KEEP = 200
KEEP_BYTES = 500 * 1024 * 1024
RUN_ID = re.compile(r"\A\d{8}-\d{6}-\d{6}-[0-9a-f]{6}\Z")
STAGING_PREFIX = ".new-"
STALE_STAGING_SECONDS = 3600

STRATEGY_FILE = "strategy.py"
SETTINGS_FILE = "settings.json"
RESULT_FILE = "result.json"
TRADES_FILE = "trades.csv"
TEARSHEET_FILE = "tearsheet.html"
#: What a run's own process wrote that is kept, and the most of each kept.
KEPT_OUTPUTS = {TRADES_FILE: 8_000_000, TEARSHEET_FILE: 12_000_000}
SERVED = frozenset({TRADES_FILE, TEARSHEET_FILE})


def owner_folder(user_id: str) -> Path:
    """The folder of one trader's runs."""
    digest = hashlib.sha256(str(user_id).encode("utf-8")).hexdigest()[:32]
    return ROOT / digest


_clock = threading.Lock()
_last_micros = [0]


def new_run_id() -> str:
    """A run id that sorts by when it was made: each a microsecond after the one before, at least."""
    with _clock:
        micros = max(time.time_ns() // 1000, _last_micros[0] + 1)
        _last_micros[0] = micros
    seconds, part = divmod(micros, 1_000_000)
    return f"{datetime.fromtimestamp(seconds).strftime('%Y%m%d-%H%M%S')}-{part:06d}-{secrets.token_hex(3)}"


def save(
    user_id: str,
    outputs: Path | None,
    *,
    code: str,
    settings: Mapping[str, Any],
    result: Mapping[str, Any],
) -> str:
    """Keep one run and prune the trader's oldest past :data:`KEEP`.

    Args:
        user_id: The trader who ran it.
        outputs: The folder its process wrote its trades and tearsheet into,
            or None when it never ran.
        code: The strategy as it ran.
        settings: What it ran with.
        result: What it found, or why it failed.

    Returns:
        The run's id.
    """
    owner = owner_folder(user_id)
    run_id = new_run_id()
    staging = owner / f"{STAGING_PREFIX}{run_id}"
    staging.mkdir(parents=True, exist_ok=False)
    try:
        (staging / STRATEGY_FILE).write_text(code, encoding="utf-8", newline="")
        (staging / SETTINGS_FILE).write_text(
            json.dumps(dict(settings), default=str), encoding="utf-8"
        )
        (staging / RESULT_FILE).write_text(json.dumps(dict(result), default=str), encoding="utf-8")
        if outputs is not None:
            _keep_outputs(outputs, staging)
        os.replace(staging, owner / run_id)
    except OSError:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    prune(user_id)
    return run_id


def _keep_outputs(outputs: Path, staging: Path) -> None:
    for name, most in KEPT_OUTPUTS.items():
        source = outputs / name
        if source.is_file() and not source.is_symlink() and source.stat().st_size <= most:
            shutil.copyfile(source, staging / name)
        elif source.exists():
            logger.warning(
                "A backtest's %s was not kept: it is not a file under %s bytes", name, most
            )


def runs(user_id: str) -> list[str]:
    """The trader's run ids, oldest first."""
    owner = owner_folder(user_id)
    if not owner.is_dir():
        return []
    return sorted(
        entry.name for entry in owner.iterdir() if RUN_ID.match(entry.name) and entry.is_dir()
    )


def prune(user_id: str) -> None:
    """Remove the trader's runs past :data:`KEEP` or :data:`KEEP_BYTES`, oldest first, and any half-written one left by a crash."""
    owner = owner_folder(user_id)
    for run_id in _past_the_caps(owner, runs(user_id)):
        shutil.rmtree(owner / run_id, ignore_errors=True)
    cutoff = time.time() - STALE_STAGING_SECONDS
    for entry in owner.glob(f"{STAGING_PREFIX}*"):
        try:
            stale = entry.stat().st_mtime < cutoff
        except OSError:
            continue
        if stale:
            shutil.rmtree(entry, ignore_errors=True)


def _past_the_caps(owner: Path, run_ids: list[str]) -> list[str]:
    """The oldest of ``run_ids`` (oldest first) past :data:`KEEP`, or past :data:`KEEP_BYTES` counted from the newest."""
    kept = run_ids[-KEEP:]
    past_count = len(run_ids) - len(kept)
    newest = len(kept) - 1
    total = 0
    for position in range(newest, -1, -1):
        total += _size(owner / kept[position])
        if total > KEEP_BYTES and position < newest:
            return run_ids[: past_count + position + 1]
    return run_ids[:past_count]


def _size(folder: Path) -> int:
    total = 0
    for entry in folder.iterdir():
        try:
            if entry.is_file() and not entry.is_symlink():
                total += entry.stat().st_size
        except OSError:
            continue
    return total


def find(user_id: str, run_id: str, name: str) -> Path | None:
    """One served file of the trader's own run, or None when it is not theirs, not there or not served."""
    if name not in SERVED or not RUN_ID.match(str(run_id)):
        return None
    path = owner_folder(user_id) / run_id / name
    if not path.is_file() or path.is_symlink():
        return None
    return path
