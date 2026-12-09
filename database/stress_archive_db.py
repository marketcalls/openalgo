"""
Database module for Stress & Sweep Archive (db/stress_archive.db).

Stores:
1. `stress_archive_runs`: Saved Robustness scorecards and Parameter Sweep sessions.
2. `sweep_cached_cells`: Individual parameter-combination results keyed by
   `(context_key, combo_key)` so multi-batch sweeps on the exact same
   strategy source hash, security, interval, and date window collate seamlessly
   without re-simulating previously tested points.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import uuid
from typing import Any

from sqlalchemy import (
    Boolean,
    Column,
    Float,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    or_,
    text,
)
from sqlalchemy.orm import declarative_base, scoped_session, sessionmaker

from database.backtest_archive_db import (
    _loads_json,
    _to_float,
    _to_int,
    extract_underlying,
)
from database.db_init_helper import _ensure_sqlite_dir
from utils.logging import get_logger

logger = get_logger(__name__)

STRESS_ARCHIVE_DATABASE_URL = os.getenv(
    "STRESS_ARCHIVE_DATABASE_URL",
    "sqlite:///db/stress_archive.db",
)

_engine_kwargs: dict[str, Any] = {}
if STRESS_ARCHIVE_DATABASE_URL.startswith("sqlite"):
    _engine_kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}

engine = create_engine(STRESS_ARCHIVE_DATABASE_URL, **_engine_kwargs)
SessionLocal = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
Base = declarative_base()


class StressArchiveRun(Base):
    """Persisted Robustness scorecard or Parameter Sweep session."""

    __tablename__ = "stress_archive_runs"

    id = Column(String(64), primary_key=True)
    kind = Column(String(24), nullable=False, index=True)  # "robustness" | "sweep"
    context_key = Column(String(64), nullable=False, index=True)
    fingerprint = Column(String(64), nullable=False, default="", index=True)

    strategy_file = Column(String(192), nullable=False, index=True)
    strategy_name = Column(String(192), nullable=False, default="")
    strategy_hash = Column(String(128), nullable=False, default="")
    symbol = Column(String(96), nullable=False, index=True)
    underlying = Column(String(64), nullable=False, default="", index=True)
    exchange = Column(String(32), nullable=False, default="NSE", index=True)
    interval = Column(String(16), nullable=False, default="1m", index=True)
    start_date = Column(String(16), nullable=False, default="")
    end_date = Column(String(16), nullable=False, default="")
    currency = Column(String(16), nullable=False, default="INR")
    bar_count = Column(Integer, nullable=False, default=0)

    grade = Column(String(24), nullable=True, index=True)
    score = Column(Float, nullable=True)
    break_even_slippage = Column(Float, nullable=True)
    baseline_net_profit = Column(Float, nullable=False, default=0.0)
    best_net_profit = Column(Float, nullable=False, default=0.0)
    best_plateau_net_profit = Column(Float, nullable=True)
    combo_count = Column(Integer, nullable=False, default=0)

    is_favorite = Column(Boolean, nullable=False, default=False, index=True)
    notes = Column(Text, nullable=False, default="")
    tags_json = Column(Text, nullable=False, default="[]")
    axes_json = Column(Text, nullable=False, default="[]")
    inputs_json = Column(Text, nullable=False, default="{}")
    payload_json = Column(Text, nullable=False, default="{}")

    created_at = Column(Integer, nullable=False, index=True)
    updated_at = Column(Integer, nullable=False)

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "contextKey": self.context_key,
            "strategyFile": self.strategy_file,
            "strategyName": self.strategy_name or self.strategy_file,
            "strategyHash": self.strategy_hash,
            "symbol": self.symbol,
            "underlying": self.underlying or self.symbol,
            "exchange": self.exchange,
            "interval": self.interval,
            "startDate": self.start_date,
            "endDate": self.end_date,
            "currency": self.currency,
            "barCount": self.bar_count,
            "grade": self.grade,
            "score": self.score,
            "breakEvenSlippage": self.break_even_slippage,
            "baselineNetProfit": self.baseline_net_profit,
            "bestNetProfit": self.best_net_profit,
            "bestPlateauNetProfit": self.best_plateau_net_profit,
            "comboCount": self.combo_count,
            "isFavorite": bool(self.is_favorite),
            "notes": self.notes or "",
            "tags": _loads_json(self.tags_json, []),
            "axes": _loads_json(self.axes_json, []),
            "inputs": _loads_json(self.inputs_json, {}),
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
        }

    def to_detail_dict(self) -> dict[str, Any]:
        data = self.to_summary_dict()
        data["payload"] = _loads_json(self.payload_json, {})
        return data


class SweepCachedCell(Base):
    """Individual parameter combination outcome stored for incremental sweep collation."""

    __tablename__ = "sweep_cached_cells"
    __table_args__ = (
        UniqueConstraint("context_key", "combo_key", name="uq_sweep_context_combo"),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    context_key = Column(String(64), nullable=False, index=True)
    combo_key = Column(String(64), nullable=False, index=True)
    inputs_json = Column(Text, nullable=False, default="{}")
    ok = Column(Boolean, nullable=False, default=True)
    error = Column(String(256), nullable=False, default="")
    trade_count = Column(Integer, nullable=False, default=0)
    net_profit = Column(Float, nullable=False, default=0.0)
    return_percent_pct = Column(Float, nullable=True)
    max_drawdown = Column(Float, nullable=False, default=0.0)
    profit_factor = Column(Float, nullable=True)
    win_rate_pct = Column(Float, nullable=True)
    return_to_drawdown = Column(Float, nullable=True)
    ran_ms = Column(Float, nullable=False, default=0.0)
    created_at = Column(Integer, nullable=False)

    def to_cell_dict(self) -> dict[str, Any]:
        values = _loads_json(self.inputs_json, {})
        return {
            "id": self.combo_key,
            "comboKey": self.combo_key,
            "values": values,
            "ok": bool(self.ok),
            **({"error": self.error} if self.error else {}),
            "tradeCount": self.trade_count,
            "netProfit": self.net_profit,
            "returnPercentPct": self.return_percent_pct,
            "maxDrawdown": self.max_drawdown,
            "profitFactor": self.profit_factor,
            "winRatePct": self.win_rate_pct,
            "returnToDrawdown": self.return_to_drawdown,
            "ranMs": self.ran_ms,
        }


_initialized = False


def init_stress_archive_db() -> None:
    """Initialize db/stress_archive.db tables and SQLite pragmas."""
    global _initialized
    if _initialized:
        return
    _ensure_sqlite_dir(engine)
    if STRESS_ARCHIVE_DATABASE_URL.startswith("sqlite"):
        with engine.begin() as conn:
            conn.execute(text("PRAGMA journal_mode=WAL"))
            conn.execute(text("PRAGMA synchronous=NORMAL"))
            conn.execute(text("PRAGMA busy_timeout=30000"))
    Base.metadata.create_all(bind=engine)
    _initialized = True
    logger.info("Stress archive database initialized successfully")


def reset_db_for_tests() -> None:
    """Reset initialization flag when tests swap engines."""
    global _initialized
    _initialized = False


def compute_combo_key(inputs: dict[str, Any]) -> str:
    """Canonical SHA-256 digest of a parameter combination's values."""
    encoded = json.dumps(inputs or {}, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:32]


def _compute_run_fingerprint(kind: str, context_key: str, payload: dict[str, Any], axes: list[Any]) -> str:
    raw = json.dumps(
        {"kind": kind, "contextKey": context_key, "axes": axes, "payload": payload},
        sort_keys=True,
        default=str,
        separators=(",", ":"),
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def get_collated_cells(context_key: str) -> list[dict[str, Any]]:
    """Return all cached sweep combination results for an exact strategy/data context."""
    init_stress_archive_db()
    clean_ctx = str(context_key or "").strip()
    if not clean_ctx:
        return []
    db = SessionLocal()
    try:
        rows = (
            db.query(SweepCachedCell)
            .filter(SweepCachedCell.context_key == clean_ctx)
            .order_by(SweepCachedCell.id.asc())
            .all()
        )
        return [r.to_cell_dict() for r in rows]
    finally:
        db.close()


def upsert_sweep_cells(context_key: str, cells: list[dict[str, Any]]) -> int:
    """Upsert new sweep cells for `context_key` in one transaction."""
    init_stress_archive_db()
    clean_ctx = str(context_key or "").strip()
    if not clean_ctx or not cells:
        return 0

    db = SessionLocal()
    try:
        existing_rows = (
            db.query(SweepCachedCell)
            .filter(SweepCachedCell.context_key == clean_ctx)
            .all()
        )
        by_combo = {row.combo_key: row for row in existing_rows}
        now_ms = int(time.time() * 1000)
        written = 0

        for cell in cells:
            if not isinstance(cell, dict):
                continue
            values = cell.get("values") if isinstance(cell.get("values"), dict) else {}
            combo_key = str(cell.get("comboKey") or compute_combo_key(values))
            target = by_combo.get(combo_key)
            if target is None:
                target = SweepCachedCell(
                    context_key=clean_ctx,
                    combo_key=combo_key,
                    created_at=now_ms,
                )
                db.add(target)
                by_combo[combo_key] = target

            target.inputs_json = json.dumps(values, sort_keys=True, default=str)
            target.ok = bool(cell.get("ok", True))
            target.error = str(cell.get("error") or "")[:256]
            target.trade_count = _to_int(cell.get("tradeCount"), 0)
            target.net_profit = _to_float(cell.get("netProfit"), 0.0) or 0.0
            target.return_percent_pct = _to_float(cell.get("returnPercentPct"))
            target.max_drawdown = _to_float(cell.get("maxDrawdown"), 0.0) or 0.0
            target.profit_factor = _to_float(cell.get("profitFactor"))
            target.win_rate_pct = _to_float(cell.get("winRatePct"))
            target.return_to_drawdown = _to_float(cell.get("returnToDrawdown"))
            target.ran_ms = _to_float(cell.get("ranMs"), 0.0) or 0.0
            written += 1

        db.commit()
        return written
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def clear_collated_cells(context_key: str) -> int:
    """Clear all collated sweep combination cells for `context_key`."""
    init_stress_archive_db()
    clean_ctx = str(context_key or "").strip()
    if not clean_ctx:
        return 0
    db = SessionLocal()
    try:
        deleted = (
            db.query(SweepCachedCell)
            .filter(SweepCachedCell.context_key == clean_ctx)
            .delete()
        )
        db.commit()
        return int(deleted or 0)
    finally:
        db.close()


def _merge_collated_axes(cells: list[dict[str, Any]], fallback_axes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build union of axis values across all collated cells, preserving axis labels."""
    if not cells:
        return fallback_axes

    label_map: dict[str, str] = {}
    ordered_keys: list[str] = []
    for ax in fallback_axes:
        if isinstance(ax, dict) and ax.get("key"):
            k = str(ax["key"])
            if k not in label_map:
                ordered_keys.append(k)
            label_map[k] = str(ax.get("label") or k)

    # Also discover any additional swept keys present in earlier cached cells
    for cell in cells:
        vals = cell.get("values")
        if isinstance(vals, dict):
            for k in vals.keys():
                if k not in label_map:
                    ordered_keys.append(k)
                    label_map[k] = k

    merged: list[dict[str, Any]] = []
    for k in ordered_keys:
        seen_str: set[str] = set()
        raw_vals: list[Any] = []
        for cell in cells:
            vals = cell.get("values")
            if isinstance(vals, dict) and k in vals:
                v = vals[k]
                sv = str(v)
                if sv not in seen_str:
                    seen_str.add(sv)
                    raw_vals.append(v)
        if not raw_vals:
            continue
        if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in raw_vals):
            raw_vals.sort(key=lambda x: float(x))
        else:
            raw_vals.sort(key=lambda x: str(x))
        merged.append({"key": k, "label": label_map[k], "values": raw_vals})

    return merged


def save_stress_run(payload: dict[str, Any]) -> dict[str, Any]:
    """Persist a Robustness or Parameter Sweep run (and collate sweep cells if provided)."""
    init_stress_archive_db()

    kind = str(payload.get("kind") or "").strip().lower()
    if kind not in ("robustness", "sweep"):
        raise ValueError("kind must be 'robustness' or 'sweep'")

    strategy_file = str(payload.get("strategyFile") or "").strip()
    symbol = str(payload.get("symbol") or "").strip().upper()
    if not strategy_file or not symbol:
        raise ValueError("strategyFile and symbol are required")

    context_key = str(payload.get("contextKey") or "").strip()
    if not context_key:
        context_key = compute_combo_key(
            {
                "strategyFile": strategy_file,
                "strategyHash": payload.get("strategyHash") or "",
                "symbol": symbol,
                "exchange": str(payload.get("exchange") or "NSE").upper(),
                "interval": str(payload.get("interval") or "1m"),
                "startDate": str(payload.get("startDate") or ""),
                "endDate": str(payload.get("endDate") or ""),
            }
        )

    axes = payload.get("axes") if isinstance(payload.get("axes"), list) else []
    body_payload = payload.get("payload") if isinstance(payload.get("payload"), dict) else {}
    cells = payload.get("cells") if isinstance(payload.get("cells"), list) else []

    if kind == "sweep" and cells:
        upsert_sweep_cells(context_key, cells)
        collated_cells = get_collated_cells(context_key)
        axes = _merge_collated_axes(collated_cells, axes)
        ok_cells = [c for c in collated_cells if c.get("ok")]
        best_net = max((c["netProfit"] for c in ok_cells), default=0.0)
        combo_count = len(collated_cells)
    else:
        best_net = _to_float(payload.get("bestNetProfit"), 0.0) or 0.0
        combo_count = _to_int(payload.get("comboCount"), 0)

    fingerprint = _compute_run_fingerprint(kind, context_key, body_payload, axes)
    now_ms = int(time.time() * 1000)

    db = SessionLocal()
    try:
        existing = (
            db.query(StressArchiveRun)
            .filter(
                StressArchiveRun.kind == kind,
                StressArchiveRun.context_key == context_key,
                StressArchiveRun.fingerprint == fingerprint,
            )
            .first()
        )
        if existing is not None:
            existing.updated_at = now_ms
            existing.axes_json = json.dumps(axes, default=str)
            existing.best_net_profit = best_net
            existing.combo_count = combo_count
            db.commit()
            db.refresh(existing)
            out = existing.to_summary_dict()
            out["deduplicated"] = True
            return out

        run = StressArchiveRun(
            id=f"st_{uuid.uuid4().hex[:16]}",
            kind=kind,
            context_key=context_key,
            fingerprint=fingerprint,
            strategy_file=strategy_file,
            strategy_name=str(payload.get("strategyName") or strategy_file),
            strategy_hash=str(payload.get("strategyHash") or ""),
            symbol=symbol,
            underlying=extract_underlying(symbol),
            exchange=str(payload.get("exchange") or "NSE").upper(),
            interval=str(payload.get("interval") or "1m"),
            start_date=str(payload.get("startDate") or ""),
            end_date=str(payload.get("endDate") or ""),
            currency=str(payload.get("currency") or "INR"),
            bar_count=_to_int(payload.get("barCount"), 0),
            grade=str(payload["grade"]) if payload.get("grade") else None,
            score=_to_float(payload.get("score")),
            break_even_slippage=_to_float(payload.get("breakEvenSlippage")),
            baseline_net_profit=_to_float(payload.get("baselineNetProfit"), 0.0) or 0.0,
            best_net_profit=best_net,
            best_plateau_net_profit=_to_float(payload.get("bestPlateauNetProfit")),
            combo_count=combo_count,
            is_favorite=bool(payload.get("isFavorite", False)),
            notes=str(payload.get("notes") or ""),
            tags_json=json.dumps(payload.get("tags") or [], default=str),
            axes_json=json.dumps(axes, default=str),
            inputs_json=json.dumps(payload.get("inputs") or {}, default=str),
            payload_json=json.dumps(body_payload, default=str),
            created_at=now_ms,
            updated_at=now_ms,
        )
        db.add(run)
        db.commit()
        db.refresh(run)
        out = run.to_summary_dict()
        out["deduplicated"] = False
        return out
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def list_stress_runs(
    *,
    kind: str = "all",
    security: str = "",
    strategy: str = "",
    interval: str = "",
    grade: str = "",
    query: str = "",
    favorites_only: bool = False,
    sort_by: str = "createdAt",
    sort_dir: str = "desc",
    limit: int = 200,
    offset: int = 0,
) -> dict[str, Any]:
    """List saved stress & sweep runs with filtering and facets."""
    init_stress_archive_db()
    db = SessionLocal()
    try:
        q = db.query(StressArchiveRun)
        if kind in ("robustness", "sweep"):
            q = q.filter(StressArchiveRun.kind == kind)
        if security:
            sec = security.strip().upper()
            q = q.filter(or_(StressArchiveRun.symbol == sec, StressArchiveRun.underlying == sec))
        if strategy:
            q = q.filter(StressArchiveRun.strategy_file == strategy.strip())
        if interval:
            q = q.filter(StressArchiveRun.interval == interval.strip())
        if grade:
            q = q.filter(StressArchiveRun.grade == grade.strip())
        if favorites_only:
            q = q.filter(StressArchiveRun.is_favorite.is_(True))
        if query:
            like = f"%{query.strip()}%"
            q = q.filter(
                or_(
                    StressArchiveRun.symbol.ilike(like),
                    StressArchiveRun.strategy_file.ilike(like),
                    StressArchiveRun.notes.ilike(like),
                    StressArchiveRun.tags_json.ilike(like),
                )
            )

        sort_map = {
            "createdAt": StressArchiveRun.created_at,
            "netProfit": StressArchiveRun.best_net_profit,
            "score": StressArchiveRun.score,
            "symbol": StressArchiveRun.symbol,
            "strategyFile": StressArchiveRun.strategy_file,
        }
        col = sort_map.get(sort_by, StressArchiveRun.created_at)
        q = q.order_by(col.asc() if sort_dir == "asc" else col.desc())

        total = q.count()
        rows = q.offset(max(0, offset)).limit(min(500, max(1, limit))).all()

        all_rows = db.query(
            StressArchiveRun.strategy_file,
            StressArchiveRun.symbol,
            StressArchiveRun.underlying,
            StressArchiveRun.interval,
        ).all()
        facets = {
            "strategies": sorted({r[0] for r in all_rows if r[0]}),
            "symbols": sorted({r[1] for r in all_rows if r[1]}),
            "underlyings": sorted({r[2] for r in all_rows if r[2]}),
            "intervals": sorted({r[3] for r in all_rows if r[3]}),
        }

        return {
            "runs": [r.to_summary_dict() for r in rows],
            "total": total,
            "facets": facets,
        }
    finally:
        db.close()


def get_stress_run(run_id: str) -> dict[str, Any] | None:
    """Fetch full run detail, attaching collated cells when kind == 'sweep'."""
    init_stress_archive_db()
    db = SessionLocal()
    try:
        row = db.query(StressArchiveRun).filter(StressArchiveRun.id == run_id).first()
        if not row:
            return None
        out = row.to_detail_dict()
        if row.kind == "sweep":
            cells = get_collated_cells(row.context_key)
            out["cells"] = cells
            out["axes"] = _merge_collated_axes(cells, out.get("axes") or [])
        return out
    finally:
        db.close()


def update_stress_run(run_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
    """Update notes, tags, or favorite flag on a saved stress/sweep run."""
    init_stress_archive_db()
    db = SessionLocal()
    try:
        row = db.query(StressArchiveRun).filter(StressArchiveRun.id == run_id).first()
        if not row:
            return None
        if "isFavorite" in patch:
            row.is_favorite = bool(patch["isFavorite"])
        if "notes" in patch:
            row.notes = str(patch["notes"] or "")
        if "tags" in patch and isinstance(patch["tags"], list):
            row.tags_json = json.dumps([str(t) for t in patch["tags"] if str(t).strip()])
        row.updated_at = int(time.time() * 1000)
        db.commit()
        db.refresh(row)
        return row.to_summary_dict()
    finally:
        db.close()


def delete_stress_run(run_id: str) -> bool:
    """Delete one saved stress/sweep session row."""
    init_stress_archive_db()
    db = SessionLocal()
    try:
        deleted = db.query(StressArchiveRun).filter(StressArchiveRun.id == run_id).delete()
        db.commit()
        return bool(deleted)
    finally:
        db.close()
