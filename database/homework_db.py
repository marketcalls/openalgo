"""
Database module for Trading Homework sessions (orders, metadata, psychology notes).

Uses a dedicated SQLite database (db/homework.db) so OpenAlgo's core openalgo.db
migrations stay completely isolated during upstream OpenAlgo updates.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any

from sqlalchemy import Column, Integer, String, Text, create_engine, text
from sqlalchemy.orm import declarative_base, scoped_session, sessionmaker

from database.db_init_helper import _ensure_sqlite_dir
from utils.logging import get_logger

logger = get_logger(__name__)

HOMEWORK_DATABASE_URL = os.getenv("HOMEWORK_DATABASE_URL", "sqlite:///db/homework.db")

_engine_kwargs: dict[str, Any] = {}
if HOMEWORK_DATABASE_URL.startswith("sqlite"):
    _engine_kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}

engine = create_engine(HOMEWORK_DATABASE_URL, **_engine_kwargs)
SessionLocal = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
Base = declarative_base()


class HomeworkSession(Base):
    """Persisted Trading Homework session metadata, orders, and psychology notes."""

    __tablename__ = "homework_sessions"

    id = Column(String(192), primary_key=True)
    symbol = Column(String(96), nullable=False, index=True)
    exchange = Column(String(32), nullable=False, default="NSE_INDEX")
    date_iso = Column(String(16), nullable=False, index=True)
    date_label = Column(String(32), nullable=False, default="")
    currency_symbol = Column(String(8), nullable=False, default="₹")
    lot_size = Column(Integer, nullable=False, default=65)
    orders_json = Column(Text, nullable=False, default="[]")
    psychology_notes_json = Column(Text, nullable=False, default="[]")
    updated_at = Column(Integer, nullable=False, default=0)

    def to_dict(self) -> dict[str, Any]:
        """Serialize row to frontend HomeworkSessionRecord shape."""
        try:
            orders = json.loads(self.orders_json or "[]")
        except Exception:
            orders = []
        try:
            notes = json.loads(self.psychology_notes_json or "[]")
        except Exception:
            notes = []

        return {
            "id": self.id,
            "symbol": self.symbol,
            "exchange": self.exchange,
            "dateISO": self.date_iso,
            "dateLabel": self.date_label,
            "currencySymbol": self.currency_symbol,
            "lotSize": self.lot_size,
            "orders": orders if isinstance(orders, list) else [],
            "psychologyNotes": notes if isinstance(notes, list) else [],
            "updatedAt": self.updated_at,
        }


_initialized = False


_SYMBOL_CANONICAL_MAP = {
    "NIFTY": "NIFTY",
    "NIFTY 50": "NIFTY",
    "NIFTY50": "NIFTY",
    "NIFTY-50": "NIFTY",
    "NIFTY_50": "NIFTY",
    "NIFTY 50 INDEX": "NIFTY",
    "BANKNIFTY": "BANKNIFTY",
    "NIFTY BANK": "BANKNIFTY",
    "BANK NIFTY": "BANKNIFTY",
    "FINNIFTY": "FINNIFTY",
    "NIFTY FIN SERVICE": "FINNIFTY",
    "MIDCPNIFTY": "MIDCPNIFTY",
    "NIFTY MID SELECT": "MIDCPNIFTY",
}


def canonical_homework_symbol(raw_symbol: Any) -> str:
    """Collapse index display aliases (e.g. 'Nifty', 'NIFTY 50') to canonical symbol."""
    sym = str(raw_symbol or "").strip()
    if not sym:
        return ""
    if "(DEMO)" in sym.upper():
        return sym
    upper = " ".join(sym.upper().split())
    return _SYMBOL_CANONICAL_MAP.get(upper, sym)


def init_homework_db() -> None:
    """Initialize db/homework.db tables and SQLite pragmas."""
    global _initialized
    if _initialized:
        return
    _ensure_sqlite_dir(engine)
    if HOMEWORK_DATABASE_URL.startswith("sqlite"):
        with engine.begin() as conn:
            conn.execute(text("PRAGMA journal_mode=WAL"))
            conn.execute(text("PRAGMA synchronous=NORMAL"))
            conn.execute(text("PRAGMA busy_timeout=30000"))
    Base.metadata.create_all(bind=engine)
    _initialized = True
    logger.info("Homework database initialized successfully")


def list_sessions() -> list[dict[str, Any]]:
    """Return all saved homework sessions ordered by symbol and date."""
    init_homework_db()
    db = SessionLocal()
    try:
        rows = (
            db.query(HomeworkSession)
            .order_by(HomeworkSession.symbol.asc(), HomeworkSession.date_iso.asc())
            .all()
        )
        return [row.to_dict() for row in rows]
    finally:
        db.close()


def upsert_session(payload: dict[str, Any]) -> dict[str, Any]:
    """Create or update one homework session (orders + psychology notes)."""
    init_homework_db()
    symbol = canonical_homework_symbol(payload.get("symbol"))
    date_iso = str(payload.get("dateISO") or "").strip()
    if not symbol or not date_iso:
        raise ValueError("Both symbol and dateISO are required")

    session_id = f"{symbol}::{date_iso}"
    exchange = str(payload.get("exchange") or "NSE_INDEX").strip().upper() or "NSE_INDEX"
    date_label = str(payload.get("dateLabel") or date_iso).strip()
    currency_symbol = str(payload.get("currencySymbol") or "₹").strip() or "₹"
    try:
        lot_size = max(1, int(payload.get("lotSize") or 65))
    except (TypeError, ValueError):
        lot_size = 65

    orders = payload.get("orders")
    if not isinstance(orders, list):
        orders = []
    notes = payload.get("psychologyNotes")
    if not isinstance(notes, list):
        notes = []

    updated_at = int(payload.get("updatedAt") or time.time() * 1000)

    db = SessionLocal()
    try:
        row = db.query(HomeworkSession).filter(HomeworkSession.id == session_id).first()
        if row is None:
            row = HomeworkSession(id=session_id)
            db.add(row)

        row.symbol = symbol
        row.exchange = exchange
        row.date_iso = date_iso
        row.date_label = date_label
        row.currency_symbol = currency_symbol
        row.lot_size = lot_size
        row.orders_json = json.dumps(orders)
        row.psychology_notes_json = json.dumps(notes)
        row.updated_at = updated_at
        db.commit()
        db.refresh(row)
        return row.to_dict()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def bulk_upsert_sessions(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Bulk upsert homework sessions in one transaction."""
    results: list[dict[str, Any]] = []
    for item in items:
        if isinstance(item, dict) and item.get("symbol") and item.get("dateISO"):
            results.append(upsert_session(item))
    return results


def delete_session(session_id: str) -> bool:
    """Delete one homework session by id."""
    init_homework_db()
    db = SessionLocal()
    try:
        row = db.query(HomeworkSession).filter(HomeworkSession.id == session_id).first()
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


def clear_all_sessions() -> int:
    """Delete all homework sessions from db/homework.db."""
    init_homework_db()
    db = SessionLocal()
    try:
        deleted = db.query(HomeworkSession).delete()
        db.commit()
        return int(deleted or 0)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _note_dedup_key(note: dict[str, Any]) -> str:
    nid = str(note.get("id") or "").strip()
    if nid:
        return nid
    return f"{note.get('startTime', '')}|{note.get('endTime', '')}|{note.get('title', '')}"


def merge_alias_sessions() -> tuple[int, int]:
    """
    Merge existing Homework sessions whose symbol aliases map to the same canonical
    symbol (e.g. 'NIFTY 50' / 'Nifty' -> 'NIFTY') in db/homework.db.

    Returns (merged_dates_count, deleted_alias_rows_count).
    """
    init_homework_db()
    rows = list_sessions()
    if not rows:
        return 0, 0

    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for s in rows:
        canon = canonical_homework_symbol(s.get("symbol"))
        date_iso = str(s.get("dateISO") or "").strip()
        if not canon or not date_iso:
            continue
        grouped.setdefault((canon, date_iso), []).append(s)

    merged_count = 0
    deleted_count = 0
    for (canon, date_iso), bucket in grouped.items():
        canonical_id = f"{canon}::{date_iso}"
        needs_work = len(bucket) > 1 or any(item["id"] != canonical_id or item["symbol"] != canon for item in bucket)
        if not needs_work:
            continue

        # Sort oldest first so newer records win on conflicting metadata/orders
        bucket.sort(key=lambda item: (item["id"] == canonical_id, item.get("updatedAt") or 0))
        chosen_orders: list[Any] = []
        chosen_updated = 0
        notes_map: dict[str, dict[str, Any]] = {}
        lot_size = 65
        currency_symbol = "₹"
        date_label = date_iso
        exchange = "NSE_INDEX"

        for item in bucket:
            item_orders = item.get("orders") or []
            item_upd = int(item.get("updatedAt") or 0)
            if item_orders and (not chosen_orders or item_upd >= chosen_updated):
                chosen_orders = item_orders
                chosen_updated = item_upd
            elif not chosen_orders and item_upd > chosen_updated:
                chosen_updated = item_upd

            for note in item.get("psychologyNotes") or []:
                if isinstance(note, dict):
                    notes_map[_note_dedup_key(note)] = note

            if item.get("lotSize"):
                lot_size = int(item["lotSize"])
            if item.get("currencySymbol"):
                currency_symbol = str(item["currencySymbol"])
            if item.get("dateLabel"):
                date_label = str(item["dateLabel"])
            if item.get("exchange"):
                exchange = str(item["exchange"]).upper()

        upsert_session(
            {
                "id": canonical_id,
                "symbol": canon,
                "exchange": exchange,
                "dateISO": date_iso,
                "dateLabel": date_label,
                "currencySymbol": currency_symbol,
                "lotSize": lot_size,
                "orders": chosen_orders,
                "psychologyNotes": list(notes_map.values()),
                "updatedAt": max(chosen_updated, int(time.time() * 1000)),
            }
        )
        merged_count += 1
        for item in bucket:
            if item["id"] != canonical_id:
                if delete_session(item["id"]):
                    deleted_count += 1

    return merged_count, deleted_count
