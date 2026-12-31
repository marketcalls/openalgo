# database/master_contract_db.py
#
# CoinDCX master contract. Two public sources, no authentication:
#   Spot     GET /exchange/v1/markets_details               one call, every market
#   Futures  GET /exchange/v1/derivatives/futures/data/active_instruments
#            GET /exchange/v1/derivatives/futures/data/instrument?pair=..   one call per pair
#   Options  GET public.coindcx.com/api/v1/options/instruments   one call, every contract
#
# OpenAlgo symbols (docs/prompt/crypto-symbol-format.md), exchange CRYPTO:
#   spot             BTCINR, BTCUSDT          (CoinDCX market name)   instrumenttype SPOT
#   perpetual future BTCUSDFUT                (underlying + USDFUT)   instrumenttype PERPFUT
#   option           BTC17DEC2644250CE        (underlying, expiry, strike, CE/PE)   CE / PE
#
# The perpetual is named {underlying}USDFUT because the option chain, expiry
# and Greeks tools look up a crypto underlying's perpetual by that name. The
# contract is USDT margined; the name is the platform's, not the margin currency.
#
# Tokens: a futures token is the pair ("B-BTC_USDT"); a spot token is "S:" plus
# the pair ("S:B-BTC_USDT"). The pair alone is the same string for the spot
# market and the futures contract, so the prefix keeps tokens unique. An
# option's token is its CoinDCX symbol ("BTC-17DEC26-44250-C-USDT").
# brsymbol is the name the broker's API takes: the market name for spot
# ("BTCINR"), the pair for futures ("B-BTC_USDT"), the symbol for an option.

import os
from datetime import datetime

import pandas as pd
import pytz
from sqlalchemy import Column, Float, Index, Integer, Sequence, String, text
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import scoped_session, sessionmaker

from broker.coindcx.api.client import public_get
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
except Exception as e:
    logger.warning(f"Could not set SQLite pragmas for master_contract_db: {e}")

db_session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
Base = declarative_base()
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


def init_db():
    logger.info("Initializing Master Contract DB")
    Base.metadata.create_all(bind=engine)


EXCHANGE = "CRYPTO"
BREXCHANGE = "COINDCX"
SPOT_TOKEN_PREFIX = "S:"
FUTURES_MARGIN = "USDT"
IST = pytz.timezone("Asia/Kolkata")
OPTION_KINDS = {"Call": "CE", "Put": "PE"}

# A refresh that loses more than this share of futures instruments to failed
# detail calls is treated as a failed download, so the stored table is kept.
MAX_FAILED_INSTRUMENT_SHARE = 0.02


def _num(value):
    from broker.coindcx.mapping.numbers import to_number

    return to_number(value)


def spot_symbol(coindcx_name: str) -> str:
    return coindcx_name.replace("-", "").replace("_", "").upper()


def futures_symbol(pair: str) -> str:
    """B-BTC_USDT -> BTCUSDFUT, the name the option tools look an underlying up by."""
    return futures_underlying(pair) + "USDFUT"


def futures_underlying(pair: str) -> str:
    body = pair.split("-", 1)[1] if "-" in pair else pair
    return body.split("_", 1)[0].upper()


def process_spot_markets(markets) -> pd.DataFrame:
    """markets_details -> SymToken rows. Only active markets."""
    rows = []
    seen = set()
    for m in markets:
        if not isinstance(m, dict) or m.get("status") != "active":
            continue
        name = m.get("coindcx_name")
        pair = m.get("pair")
        if not name or not pair or name in seen:
            continue
        seen.add(name)
        step = _num(m.get("step"))
        min_qty = _num(m.get("min_quantity"))
        lot = max(v for v in (step, min_qty, 0.0) if v is not None) or None
        precision = _num(m.get("base_currency_precision"))
        tick = (10 ** -int(precision)) if precision is not None else None
        rows.append(
            {
                "token": SPOT_TOKEN_PREFIX + pair,
                "symbol": spot_symbol(name),
                "brsymbol": name,
                "name": (m.get("target_currency_short_name") or name).upper(),
                "exchange": EXCHANGE,
                "brexchange": BREXCHANGE,
                "expiry": "",
                "strike": 0.0,
                "lotsize": lot,
                "instrumenttype": "SPOT",
                "tick_size": tick,
                "contract_value": 1.0,
            }
        )
    return pd.DataFrame(rows)


def process_futures_instruments(instruments) -> pd.DataFrame:
    """Instrument detail dicts -> SymToken rows. Only active, not exit-only."""
    rows = []
    for inst in instruments:
        if not isinstance(inst, dict) or inst.get("status") != "active":
            continue
        if inst.get("exit_only"):
            continue
        pair = inst.get("pair")
        if not pair:
            continue
        step = _num(inst.get("quantity_increment"))
        min_qty = _num(inst.get("min_quantity"))
        lot = max(v for v in (step, min_qty, 0.0) if v is not None) or None
        rows.append(
            {
                "token": pair,
                "symbol": futures_symbol(pair),
                "brsymbol": pair,
                "name": futures_underlying(pair),
                "exchange": EXCHANGE,
                "brexchange": BREXCHANGE,
                "expiry": "",
                "strike": 0.0,
                "lotsize": lot,
                "instrumenttype": "PERPFUT",
                "tick_size": _num(inst.get("price_increment")),
                "contract_value": _num(inst.get("unit_contract_value")) or 1.0,
            }
        )
    return pd.DataFrame(rows)


def option_expiry(expiry_ms) -> datetime | None:
    """An option's expiry as an IST datetime, or None when the field is unusable."""
    ms = _num(expiry_ms)
    if ms is None or ms <= 0:
        return None
    return datetime.fromtimestamp(ms / 1000, pytz.UTC).astimezone(IST)


def option_symbol(underlying: str, expiry: datetime, strike: float, kind: str) -> str:
    """BTC, 17 Dec 2026, 44250, CE -> BTC17DEC2644250CE."""
    strike_text = str(int(strike)) if strike == int(strike) else str(strike)
    return f"{underlying}{expiry.strftime('%d%b%y').upper()}{strike_text}{kind}"


def process_option_instruments(instruments) -> pd.DataFrame:
    """options/instruments -> SymToken rows. Only active contracts."""
    rows = []
    for inst in instruments:
        if not isinstance(inst, dict) or inst.get("isActive") is not True:
            continue
        kind = OPTION_KINDS.get(inst.get("optionsType"))
        symbol, underlying = inst.get("symbol"), inst.get("baseCoin")
        strike = _num(inst.get("strikePrice"))
        expiry = option_expiry(inst.get("expiryTime"))
        if not (kind and symbol and underlying and strike and expiry):
            continue
        underlying = underlying.upper()
        rows.append(
            {
                "token": symbol,
                "symbol": option_symbol(underlying, expiry, strike, kind),
                "brsymbol": symbol,
                "name": underlying,
                "exchange": EXCHANGE,
                "brexchange": BREXCHANGE,
                "expiry": expiry.strftime("%d-%b-%y").upper(),
                "strike": strike,
                "lotsize": _num((inst.get("lotSizeFilter") or {}).get("qtyStep")),
                "instrumenttype": kind,
                "tick_size": _num((inst.get("priceFilter") or {}).get("tickSize")),
                "contract_value": 1.0,
            }
        )
    return pd.DataFrame(rows)


def fetch_option_instruments():
    """Every listed option contract, or raise."""
    status, data, _ = public_get("/api/v1/options/instruments", host="public", timeout=60.0)
    rows = data.get("data") if isinstance(data, dict) else None
    if status != 200 or not isinstance(rows, list) or not rows:
        raise Exception(f"CoinDCX options instruments failed (HTTP {status})")
    return rows


def fetch_spot_markets():
    status, data, text_ = public_get("/exchange/v1/markets_details")
    if status != 200 or not isinstance(data, list) or not data:
        raise Exception(f"CoinDCX markets_details failed (HTTP {status})")
    return data


def fetch_futures_instruments():
    """Every active futures instrument's details, or raise."""
    status, pairs, _ = public_get(
        "/exchange/v1/derivatives/futures/data/active_instruments",
        params={"margin_currency_short_name[]": FUTURES_MARGIN},
    )
    if status != 200 or not isinstance(pairs, list) or not pairs:
        raise Exception(f"CoinDCX active_instruments failed (HTTP {status})")

    instruments, failed = [], []
    for pair in pairs:
        try:
            status, data, _ = public_get(
                "/exchange/v1/derivatives/futures/data/instrument",
                params={"pair": pair, "margin_currency_short_name": FUTURES_MARGIN},
            )
            inst = data.get("instrument") if isinstance(data, dict) else None
            if status == 200 and isinstance(inst, dict):
                instruments.append(inst)
            else:
                failed.append(pair)
        except Exception as e:
            logger.warning(f"CoinDCX instrument {pair} failed: {e}")
            failed.append(pair)

    if len(failed) > max(1, int(len(pairs) * MAX_FAILED_INSTRUMENT_SHARE)):
        raise Exception(
            f"CoinDCX futures download incomplete: {len(failed)} of {len(pairs)} "
            f"instrument calls failed"
        )
    if failed:
        logger.warning(f"CoinDCX futures instruments skipped (detail call failed): {failed}")
    return instruments


def replace_symtoken_table(frames):
    """Swap the master contract in one transaction.

    The delete and the insert commit together, so a failed insert rolls back
    to the previous contract rather than leaving the table empty.
    """
    records = []
    seen_tokens = set()
    for df in frames:
        for row in df.to_dict(orient="records"):
            token = str(row["token"])
            if token in seen_tokens:
                continue
            seen_tokens.add(token)
            records.append(row)
    try:
        SymToken.query.delete()
        db_session.bulk_insert_mappings(SymToken, records)
        db_session.commit()
        logger.info(f"Replaced symtoken table with {len(records)} records")
        return len(records)
    except Exception:
        db_session.rollback()
        raise


def master_contract_download():
    """Download spot markets, futures instruments and options, then replace symtoken."""
    logger.info("Downloading Master Contract from CoinDCX")
    try:
        spot_df = process_spot_markets(fetch_spot_markets())
        if spot_df.empty:
            raise Exception("CoinDCX returned no active spot markets")
        fut_df = process_futures_instruments(fetch_futures_instruments())
        if fut_df.empty:
            raise Exception("CoinDCX returned no active futures instruments")

        opt_df = process_option_instruments(fetch_option_instruments())
        if opt_df.empty:
            raise Exception("CoinDCX returned no active option contracts")

        total = replace_symtoken_table([spot_df, fut_df, opt_df])
        return socketio.emit(
            "master_contract_download",
            {
                "status": "success",
                "message": f"Successfully Downloaded {total} CoinDCX instruments "
                f"({len(spot_df)} spot, {len(fut_df)} futures, {len(opt_df)} options)",
            },
        )
    except Exception as e:
        logger.exception(f"CoinDCX master contract download failed: {e}")
        socketio.emit("master_contract_download", {"status": "error", "message": str(e)})
        # The shared caller records success unless this raises.
        raise
    finally:
        db_session.remove()


def search_symbols(symbol, exchange):
    return SymToken.query.filter(
        SymToken.symbol.like(f"%{symbol}%"), SymToken.exchange == exchange
    ).all()
