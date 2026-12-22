# database/master_contract_db.py

import os
from datetime import datetime
from typing import Any

import pandas as pd
import pytz
from sqlalchemy import Column, Float, Index, Integer, Sequence, String, text
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import scoped_session, sessionmaker

from broker.xt.api.client import public_get
from database.engine_factory import create_db_engine
from extensions import socketio
from utils.logging import get_logger

logger = get_logger(__name__)

DATABASE_URL = os.getenv("DATABASE_URL")

engine = create_db_engine(DATABASE_URL)

try:
    with engine.connect() as conn:
        conn.execute(text("PRAGMA journal_mode=WAL"))
        conn.execute(text("PRAGMA synchronous=NORMAL"))
        conn.execute(text("PRAGMA temp_store=memory"))
        conn.execute(text("PRAGMA mmap_size=268435456"))
        conn.commit()
except Exception:
    logger.exception("Could not set SQLite pragmas for master_contract_db")

db_session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
Base: Any = declarative_base()
Base.query = db_session.query_property()


class SymToken(Base):
    __tablename__ = "symtoken"
    id = Column(Integer, Sequence("symtoken_id_seq"), primary_key=True)
    symbol = Column(String, nullable=False, index=True)
    brsymbol = Column(String, nullable=False, index=True)
    name = Column(String)
    exchange = Column(String, index=True)
    brexchange = Column(String, index=True)
    token = Column(String, index=True)
    expiry = Column(String)
    strike = Column(Float)
    lotsize = Column(Float)
    instrumenttype = Column(String)
    tick_size = Column(Float)
    contract_value = Column(Float, default=1.0)

    __table_args__ = (Index("idx_symbol_exchange", "symbol", "exchange"),)


def init_db() -> None:
    logger.info("Initializing Master Contract DB")
    Base.metadata.create_all(bind=engine)


EXCHANGE = "CRYPTO"
BREXCHANGE = "XT"
IST = pytz.timezone("Asia/Kolkata")


def _spot_symbol(xt_symbol: str) -> str:
    # btc_usdt -> BTCUSDT
    return str(xt_symbol).replace("-", "").replace("_", "").upper()


def _tick_size(price_precision: Any) -> float:
    try:
        p = int(price_precision)
    except (TypeError, ValueError):
        return 0.0
    if p < 0:
        return 0.0
    return 10 ** (-p) if p > 0 else 1.0


def _num_or(value: Any, default: float) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _futures_symbol(xt_symbol: str) -> str:
    # btc_usdt -> BTCUSDFUT (USDT-margined perpetual, OpenAlgo crypto convention)
    base = str(xt_symbol).replace("-", "_").upper()
    if base.endswith("_USDT"):
        return base.replace("_USDT", "USDFUT")
    if base.endswith("USDT"):
        return base[:-4] + "USDFUT"
    return base.replace("_", "") + "FUT"


def process_spot_symbols(symbols: list[dict[str, Any]]) -> pd.DataFrame:
    rows = []
    seen = set()
    for item in symbols:
        if not isinstance(item, dict):
            continue
        xt_symbol = str(item.get("symbol") or "").strip()
        if not xt_symbol:
            continue
        state = str(item.get("state") or "").upper()
        if state in {"OFFLINE", "DELISTED", "SUSPEND", "SUSPENDED"}:
            continue
        if item.get("tradingEnabled") is False:
            continue

        symbol = _spot_symbol(xt_symbol)
        if not symbol or symbol in seen:
            continue
        seen.add(symbol)

        base = str(item.get("baseCurrency") or "").upper()
        quote = str(item.get("quoteCurrency") or "").upper()
        name = f"{base}/{quote}" if base and quote else symbol

        rows.append(
            {
                "symbol": symbol,
                "brsymbol": xt_symbol.lower(),
                "name": name,
                "exchange": EXCHANGE,
                "brexchange": BREXCHANGE,
                "token": symbol,
                "expiry": "",
                "strike": 0.0,
                "lotsize": 1.0,
                "instrumenttype": "SPOT",
                "tick_size": _tick_size(item.get("pricePrecision")),
                "contract_value": 1.0,
            }
        )

    return pd.DataFrame(
        rows,
        columns=[
            "symbol",
            "brsymbol",
            "name",
            "exchange",
            "brexchange",
            "token",
            "expiry",
            "strike",
            "lotsize",
            "instrumenttype",
            "tick_size",
            "contract_value",
        ],
    )


def process_futures_symbols(symbols: list[dict[str, Any]]) -> pd.DataFrame:
    rows = []
    seen = set()
    for item in symbols:
        if not isinstance(item, dict):
            continue
        xt_symbol = str(item.get("symbol") or item.get("id") or "").strip()
        if not xt_symbol:
            continue
        state = str(item.get("state") or item.get("symbolState") or "").upper()
        if state in {"OFFLINE", "DELISTED", "SUSPEND", "SUSPENDED", "SETTLE", "SETTLEMENT"}:
            continue
        contract_type = str(item.get("contractType") or item.get("productType") or "").upper()
        if contract_type and contract_type not in {"PERPETUAL", "PERP"}:
            # keep perpetuals only for now
            continue

        symbol = _futures_symbol(xt_symbol)
        if not symbol or symbol in seen:
            continue
        seen.add(symbol)

        base = str(item.get("baseCoin") or item.get("underlying") or "").upper()
        name = base or symbol.removesuffix("USDFUT")

        tick = _tick_size(item.get("pricePrecision") if item.get("pricePrecision") is not None else item.get("priceScale"))
        lot = _num_or(item.get("contractSize") or item.get("quantityPrecision"), 1.0)
        # quantityPrecision may be decimals count; contractSize is lot size. Prefer contractSize.
        contract_size = item.get("contractSize")
        if contract_size is not None:
            lot = _num_or(contract_size, 1.0)
        else:
            qty_prec = item.get("quantityPrecision")
            if qty_prec is not None:
                # quantityPrecision is decimal places; lot size is min step
                lot = _tick_size(qty_prec)

        rows.append(
            {
                "symbol": symbol,
                "brsymbol": xt_symbol.lower(),
                "name": name,
                "exchange": EXCHANGE,
                "brexchange": BREXCHANGE,
                "token": f"F:{xt_symbol.lower()}",
                "expiry": "",
                "strike": 0.0,
                "lotsize": lot if lot and lot > 0 else 1.0,
                "instrumenttype": "PERPFUT",
                "tick_size": tick,
                "contract_value": _num_or(item.get("contractSize"), 1.0),
            }
        )

    return pd.DataFrame(
        rows,
        columns=[
            "symbol",
            "brsymbol",
            "name",
            "exchange",
            "brexchange",
            "token",
            "expiry",
            "strike",
            "lotsize",
            "instrumenttype",
            "tick_size",
            "contract_value",
        ],
    )


def fetch_spot_symbols() -> pd.DataFrame:
    status, data, _text = public_get("/v4/public/symbol", timeout=30.0)
    if status != 200 or not isinstance(data, dict) or data.get("rc") != 0:
        raise RuntimeError(f"XT spot symbol fetch failed: HTTP {status}")
    result = data.get("result") or {}
    symbols = result.get("symbols") if isinstance(result, dict) else None
    if not isinstance(symbols, list):
        raise RuntimeError("XT spot symbol fetch returned no symbols")
    df = process_spot_symbols(symbols)
    if df.empty:
        raise RuntimeError("XT spot symbol fetch produced no tradable spot symbols")
    return df


def fetch_futures_symbols() -> pd.DataFrame:
    status, data, _text = public_get("/future/market/v1/public/symbol/list", timeout=30.0)
    if status != 200 or not isinstance(data, dict):
        raise RuntimeError(f"XT futures symbol fetch failed: HTTP {status}")
    # XT futures APIs commonly use returnCode=0 or rc=0
    rc = data.get("returnCode")
    if rc is None:
        rc = data.get("rc")
    if rc not in (0, "0", None) and data.get("error") is not None:
        raise RuntimeError(f"XT futures symbol fetch failed: {data.get('error')}")
    result = data.get("result")
    symbols = result if isinstance(result, list) else None
    if symbols is None and isinstance(result, dict):
        symbols = result.get("symbols") or result.get("list")
    if not isinstance(symbols, list):
        raise RuntimeError("XT futures symbol fetch returned no symbols")
    df = process_futures_symbols(symbols)
    if df.empty:
        raise RuntimeError("XT futures symbol fetch produced no tradable perpetual symbols")
    return df


def replace_symtoken_table(df: pd.DataFrame) -> None:
    """Replace XT symbols in one transaction after the new data is ready."""
    rows = df.to_dict(orient="records")
    try:
        db_session.execute(text("DELETE FROM symtoken WHERE brexchange = :b"), {"b": BREXCHANGE})
        if rows:
            db_session.bulk_insert_mappings(SymToken, rows)
        db_session.commit()
        logger.info(f"Replaced XT symbols: {len(rows)} rows")
    except Exception:
        logger.exception("Error replacing XT symtoken rows")
        db_session.rollback()
        raise
    finally:
        db_session.remove()


def master_contract_download() -> dict[str, str]:
    logger.info("Downloading XT.com master contract")
    started = datetime.now(IST)
    try:
        init_db()
        spot_df = fetch_spot_symbols()
        frames = [spot_df]
        futures_count = 0
        try:
            futures_df = fetch_futures_symbols()
            if not futures_df.empty:
                frames.append(futures_df)
                futures_count = len(futures_df)
        except Exception as e:
            # Keep spot update working if futures endpoint is unavailable.
            logger.warning(f"XT futures symbol fetch skipped: {e}")

        df = pd.concat(frames, ignore_index=True)
        # Replace only XT rows, not the whole symtoken table.
        replace_symtoken_table(df)
        message = f"XT.com master contract downloaded ({len(spot_df)} spot"
        if futures_count:
            message += f", {futures_count} futures"
        message += ")"
        socketio.emit(
            "master_contract_download",
            {"status": "success", "message": message, "broker": "xt"},
        )
        logger.info(f"XT master contract download completed in {datetime.now(IST) - started}")
        return {"status": "success", "message": message}
    except Exception as e:
        logger.exception("XT master contract download failed")
        socketio.emit(
            "master_contract_download",
            {"status": "error", "message": str(e), "broker": "xt"},
        )
        raise
    finally:
        db_session.remove()
