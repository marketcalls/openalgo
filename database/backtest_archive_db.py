"""
Database module for Backtest Archive (db/backtest_archive.db).

Stores every archived OpenScript backtest run (summary metrics, trades,
compressed equity/drawdown curve, parameters/inputs, contract facts, and user
notes/tags/favorites) in an isolated SQLite database so core openalgo.db
migrations stay completely untouched.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import uuid
from typing import Any

from sqlalchemy import Boolean, Column, Float, Integer, String, Text, create_engine, func, or_, text
from sqlalchemy.orm import declarative_base, scoped_session, sessionmaker

from database.db_init_helper import _ensure_sqlite_dir
from utils.logging import get_logger

logger = get_logger(__name__)

BACKTEST_ARCHIVE_DATABASE_URL = os.getenv(
    "BACKTEST_ARCHIVE_DATABASE_URL",
    "sqlite:///db/backtest_archive.db",
)

_engine_kwargs: dict[str, Any] = {}
if BACKTEST_ARCHIVE_DATABASE_URL.startswith("sqlite"):
    _engine_kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}

engine = create_engine(BACKTEST_ARCHIVE_DATABASE_URL, **_engine_kwargs)
SessionLocal = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
Base = declarative_base()

_UNDERLYING_RE = re.compile(
    r"^([A-Z&\-]+?)\d{2}(?:JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC|\d{2}|[OND]\d{2})",
    re.IGNORECASE,
)


def extract_underlying(symbol: str) -> str:
    """Extract canonical underlying prefix (e.g. NIFTY from NIFTY08DEC2625650PE)."""
    clean = str(symbol or "").strip().upper()
    if not clean:
        return ""
    m = _UNDERLYING_RE.match(clean)
    if m:
        return m.group(1).upper()
    return clean


def _to_float(value: Any, default: float | None = None) -> float | None:
    if value is None or value == "":
        return default
    try:
        parsed = float(value)
        return parsed if parsed == parsed and abs(parsed) != float("inf") else default
    except (TypeError, ValueError):
        return default


def _to_int(value: Any, default: int = 0) -> int:
    if value is None or value == "":
        return default
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _loads_json(raw: str | None, fallback: Any) -> Any:
    if not raw:
        return fallback
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, type(fallback)) else fallback
    except Exception:
        return fallback


class BacktestArchiveRun(Base):
    """Persisted OpenScript backtest run with queryable metrics and payloads."""

    __tablename__ = "backtest_archive_runs"

    id = Column(String(64), primary_key=True)
    strategy_file = Column(String(192), nullable=False, index=True)
    strategy_name = Column(String(192), nullable=False, default="", index=True)
    symbol = Column(String(96), nullable=False, index=True)
    underlying = Column(String(64), nullable=False, default="", index=True)
    exchange = Column(String(32), nullable=False, default="NSE", index=True)
    interval = Column(String(16), nullable=False, default="1m", index=True)
    start_date = Column(String(16), nullable=False, default="")
    end_date = Column(String(16), nullable=False, default="")
    currency = Column(String(16), nullable=False, default="INR")
    bar_count = Column(Integer, nullable=False, default=0)
    ran_ms = Column(Float, nullable=False, default=0.0)

    net_profit = Column(Float, nullable=False, default=0.0, index=True)
    return_percent = Column(Float, nullable=False, default=0.0)
    gross_profit = Column(Float, nullable=False, default=0.0)
    gross_loss = Column(Float, nullable=False, default=0.0)
    trade_count = Column(Integer, nullable=False, default=0)
    win_rate = Column(Float, nullable=True)
    profit_factor = Column(Float, nullable=True)
    expectancy = Column(Float, nullable=True)
    max_drawdown = Column(Float, nullable=False, default=0.0)
    max_drawdown_percent = Column(Float, nullable=True)
    max_run_up = Column(Float, nullable=True)
    capital = Column(Float, nullable=True)

    is_favorite = Column(Boolean, nullable=False, default=False)
    trigger_source = Column(String(16), nullable=False, default="manual")
    fingerprint = Column(String(128), nullable=True, index=True)
    notes = Column(Text, nullable=False, default="")
    tags_json = Column(Text, nullable=False, default="[]")

    summary_json = Column(Text, nullable=False, default="{}")
    inputs_json = Column(Text, nullable=False, default="{}")
    declared_json = Column(Text, nullable=False, default="{}")
    contract_json = Column(Text, nullable=False, default="{}")
    instrument_json = Column(Text, nullable=False, default="{}")
    trades_json = Column(Text, nullable=False, default="[]")
    equity_json = Column(Text, nullable=False, default="[]")

    created_at = Column(Integer, nullable=False, index=True)
    updated_at = Column(Integer, nullable=False)

    def to_summary_dict(self) -> dict[str, Any]:
        """Lightweight dict without large trades/equity arrays for list views."""
        return {
            "id": self.id,
            "strategyFile": self.strategy_file,
            "strategyName": self.strategy_name or self.strategy_file,
            "symbol": self.symbol,
            "underlying": self.underlying or self.symbol,
            "exchange": self.exchange,
            "interval": self.interval,
            "startDate": self.start_date,
            "endDate": self.end_date,
            "currency": self.currency,
            "barCount": self.bar_count,
            "ranMs": self.ran_ms,
            "netProfit": self.net_profit,
            "returnPercent": self.return_percent,
            "grossProfit": self.gross_profit,
            "grossLoss": self.gross_loss,
            "tradeCount": self.trade_count,
            "winRate": self.win_rate,
            "profitFactor": self.profit_factor,
            "expectancy": self.expectancy,
            "maxDrawdown": self.max_drawdown,
            "maxDrawdownPercent": self.max_drawdown_percent,
            "maxRunUp": self.max_run_up,
            "capital": self.capital,
            "isFavorite": bool(self.is_favorite),
            "triggerSource": self.trigger_source,
            "notes": self.notes or "",
            "tags": _loads_json(self.tags_json, []),
            "summary": _loads_json(self.summary_json, {}),
            "inputs": _loads_json(self.inputs_json, {}),
            "declared": _loads_json(self.declared_json, {}),
            "contract": _loads_json(self.contract_json, {}),
            "instrument": _loads_json(self.instrument_json, {}),
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
        }

    def to_detail_dict(self) -> dict[str, Any]:
        """Full dict including trades and equity/drawdown points."""
        data = self.to_summary_dict()
        data["trades"] = _loads_json(self.trades_json, [])
        data["equity"] = _loads_json(self.equity_json, [])
        return data


_initialized = False


def init_backtest_archive_db() -> None:
    """Initialize db/backtest_archive.db tables and SQLite pragmas."""
    global _initialized
    if _initialized:
        return
    _ensure_sqlite_dir(engine)
    if BACKTEST_ARCHIVE_DATABASE_URL.startswith("sqlite"):
        with engine.begin() as conn:
            conn.execute(text("PRAGMA journal_mode=WAL"))
            conn.execute(text("PRAGMA synchronous=NORMAL"))
            conn.execute(text("PRAGMA busy_timeout=30000"))
    Base.metadata.create_all(bind=engine)
    _initialized = True
    try:
        deduped = deduplicate_runs()
        if deduped:
            logger.info(f"Removed {deduped} exact duplicate backtest archive run(s)")
    except Exception as exc:
        logger.warning(f"Backtest archive deduplication skipped: {exc}")
    logger.info("Backtest archive database initialized successfully")


def reset_db_for_tests() -> None:
    """Reset initialization flag when tests override engine/URL."""
    global _initialized
    _initialized = False


def _compute_fingerprint(
    strategy_file: str,
    symbol: str,
    exchange: str,
    interval: str,
    start_date: str,
    end_date: str,
    inputs: dict[str, Any],
    declared: dict[str, Any],
    net_profit: float,
    gross_profit: float,
    gross_loss: float,
    max_drawdown: float,
    trade_count: int,
    bar_count: int,
    trades: list[Any],
) -> str:
    raw = json.dumps(
        {
            "strategyFile": strategy_file,
            "symbol": symbol,
            "exchange": exchange,
            "interval": interval,
            "startDate": start_date,
            "endDate": end_date,
            "inputs": inputs,
            "declared": declared,
            "netProfit": round(net_profit, 4),
            "grossProfit": round(gross_profit, 4),
            "grossLoss": round(gross_loss, 4),
            "maxDrawdown": round(max_drawdown, 4),
            "tradeCount": trade_count,
            "barCount": bar_count,
            "trades": trades,
        },
        sort_keys=True,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def save_run(payload: dict[str, Any]) -> dict[str, Any]:
    """Persist a completed backtest run in db/backtest_archive.db."""
    init_backtest_archive_db()

    strategy_file = str(payload.get("strategyFile") or "").strip()
    symbol = str(payload.get("symbol") or "").strip().upper()
    if not strategy_file or not symbol:
        raise ValueError("strategyFile and symbol are required")

    exchange = str(payload.get("exchange") or "NSE").strip().upper() or "NSE"
    interval = str(payload.get("interval") or "1m").strip() or "1m"
    start_date = str(payload.get("startDate") or "").strip()
    end_date = str(payload.get("endDate") or "").strip()
    strategy_name = str(payload.get("strategyName") or strategy_file).strip()
    underlying = str(payload.get("underlying") or extract_underlying(symbol)).strip().upper()

    summary = payload.get("summary")
    if not isinstance(summary, dict):
        summary = {}
    inputs = payload.get("inputs")
    if not isinstance(inputs, dict):
        inputs = {}
    declared = payload.get("declared")
    if not isinstance(declared, dict):
        declared = {}
    contract = payload.get("contract")
    if not isinstance(contract, dict):
        contract = {}
    instrument = payload.get("instrument")
    if not isinstance(instrument, dict):
        instrument = {}
    trades = payload.get("trades")
    if not isinstance(trades, list):
        trades = []
    equity = payload.get("equity")
    if not isinstance(equity, list):
        equity = []
    tags = payload.get("tags")
    if not isinstance(tags, list):
        tags = []

    currency = str(payload.get("currency") or contract.get("currency") or declared.get("currency") or "INR")
    bar_count = _to_int(payload.get("barCount"), 0)
    ran_ms = _to_float(payload.get("ranMs"), 0.0) or 0.0

    net_profit = _to_float(summary.get("netProfit"), 0.0) or 0.0
    return_percent = _to_float(summary.get("returnPercent"), 0.0) or 0.0
    gross_profit = _to_float(summary.get("grossProfit"), 0.0) or 0.0
    gross_loss = _to_float(summary.get("grossLoss"), 0.0) or 0.0
    trade_count = _to_int(summary.get("tradeCount"), len(trades))
    win_rate = _to_float(summary.get("winRate"), None)
    profit_factor = _to_float(summary.get("profitFactor"), None)
    expectancy = _to_float(summary.get("expectancy"), None)
    max_drawdown = _to_float(summary.get("maxDrawdown"), 0.0) or 0.0
    max_drawdown_percent = _to_float(summary.get("maxDrawdownPercent"), None)
    max_run_up = _to_float(summary.get("maxRunUp"), None)
    capital = _to_float(declared.get("capital"), _to_float(summary.get("capital"), None))

    now_ms = int(payload.get("createdAt") or time.time() * 1000)
    trigger_source = str(payload.get("triggerSource") or "manual").strip().lower()
    if trigger_source not in ("manual", "auto"):
        trigger_source = "manual"

    fingerprint = _compute_fingerprint(
        strategy_file,
        symbol,
        exchange,
        interval,
        start_date,
        end_date,
        inputs,
        declared,
        net_profit,
        gross_profit,
        gross_loss,
        max_drawdown,
        trade_count,
        bar_count,
        trades,
    )

    db = SessionLocal()
    try:
        # Never record the exact same backtest more than once in the archive.
        existing = (
            db.query(BacktestArchiveRun)
            .filter(BacktestArchiveRun.fingerprint == fingerprint)
            .order_by(BacktestArchiveRun.is_favorite.desc(), BacktestArchiveRun.created_at.desc())
            .first()
        )
        if existing is not None:
            existing.updated_at = now_ms
            db.commit()
            db.refresh(existing)
            result = existing.to_summary_dict()
            result["deduplicated"] = True
            return result

        run_id = str(payload.get("id") or "").strip() or f"bt_{now_ms}_{uuid.uuid4().hex[:8]}"
        row = BacktestArchiveRun(
            id=run_id,
            strategy_file=strategy_file,
            strategy_name=strategy_name,
            symbol=symbol,
            underlying=underlying,
            exchange=exchange,
            interval=interval,
            start_date=start_date,
            end_date=end_date,
            currency=currency,
            bar_count=bar_count,
            ran_ms=ran_ms,
            net_profit=net_profit,
            return_percent=return_percent,
            gross_profit=gross_profit,
            gross_loss=gross_loss,
            trade_count=trade_count,
            win_rate=win_rate,
            profit_factor=profit_factor,
            expectancy=expectancy,
            max_drawdown=max_drawdown,
            max_drawdown_percent=max_drawdown_percent,
            max_run_up=max_run_up,
            capital=capital,
            is_favorite=bool(payload.get("isFavorite", False)),
            trigger_source=trigger_source,
            fingerprint=fingerprint,
            notes=str(payload.get("notes") or ""),
            tags_json=json.dumps([str(t).strip() for t in tags if str(t).strip()]),
            summary_json=json.dumps(summary),
            inputs_json=json.dumps(inputs),
            declared_json=json.dumps(declared),
            contract_json=json.dumps(contract),
            instrument_json=json.dumps(instrument),
            trades_json=json.dumps(trades),
            equity_json=json.dumps(equity),
            created_at=now_ms,
            updated_at=now_ms,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        result = row.to_summary_dict()
        result["deduplicated"] = False
        return result
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


_SORT_COLUMNS = {
    "createdAt": BacktestArchiveRun.created_at,
    "netProfit": BacktestArchiveRun.net_profit,
    "returnPercent": BacktestArchiveRun.return_percent,
    "winRate": BacktestArchiveRun.win_rate,
    "profitFactor": BacktestArchiveRun.profit_factor,
    "maxDrawdown": BacktestArchiveRun.max_drawdown,
    "tradeCount": BacktestArchiveRun.trade_count,
    "symbol": BacktestArchiveRun.symbol,
    "strategyFile": BacktestArchiveRun.strategy_file,
}


def list_runs(
    *,
    security: str = "",
    strategy: str = "",
    pnl: str = "all",
    interval: str = "",
    exchange: str = "",
    query: str = "",
    min_pnl: float | None = None,
    max_pnl: float | None = None,
    min_win_rate: float | None = None,
    min_trades: int | None = None,
    favorites_only: bool = False,
    sort_by: str = "createdAt",
    sort_dir: str = "desc",
    limit: int = 200,
    offset: int = 0,
) -> dict[str, Any]:
    """Query archived backtests with rich filters, aggregates, and filter facets."""
    init_backtest_archive_db()
    db = SessionLocal()
    try:
        q_stmt = db.query(BacktestArchiveRun)

        sec_clean = security.strip().upper()
        if sec_clean:
            q_stmt = q_stmt.filter(
                or_(
                    func.upper(BacktestArchiveRun.symbol) == sec_clean,
                    func.upper(BacktestArchiveRun.underlying) == sec_clean,
                )
            )

        strat_clean = strategy.strip()
        if strat_clean:
            q_stmt = q_stmt.filter(
                or_(
                    BacktestArchiveRun.strategy_file == strat_clean,
                    BacktestArchiveRun.strategy_name == strat_clean,
                )
            )

        pnl_clean = pnl.strip().lower()
        if pnl_clean == "profit":
            q_stmt = q_stmt.filter(BacktestArchiveRun.net_profit > 0)
        elif pnl_clean == "loss":
            q_stmt = q_stmt.filter(BacktestArchiveRun.net_profit < 0)
        elif pnl_clean == "breakeven":
            q_stmt = q_stmt.filter(BacktestArchiveRun.net_profit == 0)

        iv_clean = interval.strip()
        if iv_clean:
            q_stmt = q_stmt.filter(BacktestArchiveRun.interval == iv_clean)

        exch_clean = exchange.strip().upper()
        if exch_clean:
            q_stmt = q_stmt.filter(func.upper(BacktestArchiveRun.exchange) == exch_clean)

        if min_pnl is not None:
            q_stmt = q_stmt.filter(BacktestArchiveRun.net_profit >= min_pnl)
        if max_pnl is not None:
            q_stmt = q_stmt.filter(BacktestArchiveRun.net_profit <= max_pnl)
        if min_win_rate is not None:
            q_stmt = q_stmt.filter(
                BacktestArchiveRun.win_rate.isnot(None),
                BacktestArchiveRun.win_rate >= min_win_rate,
            )
        if min_trades is not None:
            q_stmt = q_stmt.filter(BacktestArchiveRun.trade_count >= min_trades)
        if favorites_only:
            q_stmt = q_stmt.filter(BacktestArchiveRun.is_favorite.is_(True))

        search = query.strip().lower()
        if search:
            like_pat = f"%{search}%"
            q_stmt = q_stmt.filter(
                or_(
                    func.lower(BacktestArchiveRun.symbol).like(like_pat),
                    func.lower(BacktestArchiveRun.underlying).like(like_pat),
                    func.lower(BacktestArchiveRun.strategy_file).like(like_pat),
                    func.lower(BacktestArchiveRun.strategy_name).like(like_pat),
                    func.lower(BacktestArchiveRun.notes).like(like_pat),
                    func.lower(BacktestArchiveRun.tags_json).like(like_pat),
                )
            )

        sort_col = _SORT_COLUMNS.get(sort_by, BacktestArchiveRun.created_at)
        order_expr = sort_col.asc() if sort_dir.strip().lower() == "asc" else sort_col.desc()
        matched_rows = q_stmt.order_by(order_expr, BacktestArchiveRun.created_at.desc()).all()

        # Aggregates across all matched rows
        total_matched = len(matched_rows)
        profitable_runs = sum(1 for r in matched_rows if r.net_profit > 0)
        losing_runs = sum(1 for r in matched_rows if r.net_profit < 0)
        breakeven_runs = total_matched - profitable_runs - losing_runs
        total_net_profit = sum(float(r.net_profit or 0.0) for r in matched_rows)
        avg_net_profit = total_net_profit / total_matched if total_matched else 0.0
        avg_return = (
            sum(float(r.return_percent or 0.0) for r in matched_rows) / total_matched
            if total_matched
            else 0.0
        )
        win_rates = [float(r.win_rate) for r in matched_rows if r.win_rate is not None]
        avg_win_rate = sum(win_rates) / len(win_rates) if win_rates else None
        total_trades = sum(int(r.trade_count or 0) for r in matched_rows)

        best_row = max(matched_rows, key=lambda r: r.net_profit) if matched_rows else None
        worst_row = min(matched_rows, key=lambda r: r.net_profit) if matched_rows else None

        paged = matched_rows[max(0, offset) : max(0, offset) + max(1, min(limit, 500))]

        # Facets across entire archive so filter dropdowns always stay populated
        all_meta = (
            db.query(
                BacktestArchiveRun.strategy_file,
                BacktestArchiveRun.strategy_name,
                BacktestArchiveRun.symbol,
                BacktestArchiveRun.underlying,
                BacktestArchiveRun.interval,
                BacktestArchiveRun.exchange,
            )
            .distinct()
            .all()
        )
        strategies = sorted({r[0] for r in all_meta if r[0]})
        symbols = sorted({r[2] for r in all_meta if r[2]})
        underlyings = sorted({r[3] for r in all_meta if r[3] and r[3] not in symbols})
        intervals = sorted({r[4] for r in all_meta if r[4]})
        exchanges = sorted({r[5] for r in all_meta if r[5]})

        return {
            "runs": [row.to_summary_dict() for row in paged],
            "total": total_matched,
            "aggregates": {
                "totalRuns": total_matched,
                "profitableRuns": profitable_runs,
                "losingRuns": losing_runs,
                "breakevenRuns": breakeven_runs,
                "totalNetProfit": round(total_net_profit, 2),
                "avgNetProfit": round(avg_net_profit, 2),
                "avgReturnPercent": round(avg_return, 2),
                "avgWinRate": round(avg_win_rate, 2) if avg_win_rate is not None else None,
                "totalTrades": total_trades,
                "bestRun": (
                    {
                        "id": best_row.id,
                        "symbol": best_row.symbol,
                        "strategyFile": best_row.strategy_file,
                        "netProfit": best_row.net_profit,
                    }
                    if best_row
                    else None
                ),
                "worstRun": (
                    {
                        "id": worst_row.id,
                        "symbol": worst_row.symbol,
                        "strategyFile": worst_row.strategy_file,
                        "netProfit": worst_row.net_profit,
                    }
                    if worst_row
                    else None
                ),
            },
            "facets": {
                "strategies": strategies,
                "symbols": symbols,
                "underlyings": underlyings,
                "intervals": intervals,
                "exchanges": exchanges,
            },
        }
    finally:
        db.close()


def get_run(run_id: str) -> dict[str, Any] | None:
    """Return full archived run payload (including trades & equity curve)."""
    init_backtest_archive_db()
    db = SessionLocal()
    try:
        row = db.query(BacktestArchiveRun).filter(BacktestArchiveRun.id == run_id).first()
        return row.to_detail_dict() if row else None
    finally:
        db.close()


def update_run(run_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
    """Update notes, tags, or favorite status on an archived run."""
    init_backtest_archive_db()
    db = SessionLocal()
    try:
        row = db.query(BacktestArchiveRun).filter(BacktestArchiveRun.id == run_id).first()
        if row is None:
            return None
        if "notes" in patch:
            row.notes = str(patch.get("notes") or "")
        if "tags" in patch and isinstance(patch["tags"], list):
            row.tags_json = json.dumps([str(t).strip() for t in patch["tags"] if str(t).strip()])
        if "isFavorite" in patch:
            row.is_favorite = bool(patch["isFavorite"])
        row.updated_at = int(time.time() * 1000)
        db.commit()
        db.refresh(row)
        return row.to_summary_dict()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def delete_run(run_id: str) -> bool:
    """Delete one archived backtest run by id."""
    init_backtest_archive_db()
    db = SessionLocal()
    try:
        row = db.query(BacktestArchiveRun).filter(BacktestArchiveRun.id == run_id).first()
        if row is None:
            return False
        db.delete(row)
        db.commit()
        return True
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def clear_runs() -> int:
    """Delete all archived backtest runs."""
    init_backtest_archive_db()
    db = SessionLocal()
    try:
        deleted = db.query(BacktestArchiveRun).delete()
        db.commit()
        return int(deleted or 0)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def deduplicate_runs() -> int:
    """Remove any duplicate exact backtest runs, keeping pinned/annotated/newest."""
    init_backtest_archive_db()
    db = SessionLocal()
    try:
        rows = db.query(BacktestArchiveRun).all()
        if not rows:
            return 0

        # Group by canonical recomputed fingerprint. Keep the best row:
        # favorite > has notes/tags > latest created_at.
        groups: dict[str, list[BacktestArchiveRun]] = {}
        for row in rows:
            fp = _compute_fingerprint(
                row.strategy_file,
                row.symbol,
                row.exchange,
                row.interval,
                row.start_date,
                row.end_date,
                _loads_json(row.inputs_json, {}),
                _loads_json(row.declared_json, {}),
                float(row.net_profit or 0.0),
                float(row.gross_profit or 0.0),
                float(row.gross_loss or 0.0),
                float(row.max_drawdown or 0.0),
                int(row.trade_count or 0),
                int(row.bar_count or 0),
                _loads_json(row.trades_json, []),
            )
            if row.fingerprint != fp:
                row.fingerprint = fp
            groups.setdefault(fp, []).append(row)

        removed = 0
        for bucket in groups.values():
            if len(bucket) <= 1:
                continue
            bucket.sort(
                key=lambda r: (
                    bool(r.is_favorite),
                    bool((r.notes or "").strip()) or len(_loads_json(r.tags_json, [])) > 0,
                    int(r.created_at or 0),
                ),
                reverse=True,
            )
            for dup in bucket[1:]:
                db.delete(dup)
                removed += 1

        db.commit()
        return removed
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
