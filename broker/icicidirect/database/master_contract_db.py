"""ICICI Direct master contract: NSE equity and NFO derivatives as SymToken rows.

The download is Breeze's security master zip. Two files are read: the NSE cash
scrip master (equities) and the NSE F&O scrip master (futures and options).
Both are comma separated with a space after each comma, so the reader skips
that space before each quoted field.

- An equity's OpenAlgo symbol is the NSE ``ExchangeCode`` column (the ``Symbol``
  column is empty in the file). Its ``ShortName`` is the Breeze ``stock_code``
  that orders carry, and is kept as ``brsymbol``.
- A stock derivative's base is its ``ExchangeCode``. An index derivative's base
  comes from an explicit table, because Breeze names the index in full
  (``NIFTY BANK``).
- The table is replaced in one transaction once every file has been read. A
  failed download or read keeps the previous symbols.
"""

import io
import os
import shutil
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pandas as pd
from sqlalchemy import Float, Index, Integer, Sequence, String, delete
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, scoped_session, sessionmaker

from broker.icicidirect.api.errors import BreezeError
from broker.icicidirect.mapping import expiry
from broker.icicidirect.mapping.instrument import derivative_symbol
from broker.icicidirect.mapping.numbers import parse_number
from database.engine_factory import create_db_engine
from extensions import socketio
from utils.httpx_client import get_httpx_client
from utils.logging import get_logger

logger = get_logger(__name__)

DATABASE_URL = os.getenv("DATABASE_URL")

engine = create_db_engine(DATABASE_URL)
db_session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))

SECURITY_MASTER_URL = "https://directlink.icicidirect.com/MotherAppMaster/SecurityMaster.zip"
DOWNLOAD_TIMEOUT = 300.0
TEMP_DIR = Path("tmp") / "icicidirect"
EQUITY_FILE = "NSEScripMaster.txt"
DERIVATIVE_FILE = "FONSEScripMaster.txt"

# Equity series that trade as OpenAlgo equities. Debt and government series
# (GB, GS, TB, N0 to NX, E1) are left out: they are not stock symbols.
EQUITY_SERIES = ("EQ", "BE", "BZ", "BL", "SM", "ST", "RR", "IV")

# Breeze's index underlyings, as they appear in ExchangeCode, mapped to OpenAlgo's
# short names. An index not listed here is not offered rather than guessed at.
INDEX_BASES: dict[str, str] = {
    "NIFTY 50": "NIFTY",
    "NIFTY BANK": "BANKNIFTY",
    "NIFTY FINANCIAL": "FINNIFTY",
    "NIFTY MIDCAP": "MIDCPNIFTY",
    "NIFTY NEXT 50": "NIFTYNXT50",
}

_DOWNLOAD_FAILED = (
    "Could not download the ICICI Direct symbol list. Check this server's internet connection "
    "and try again. Your existing symbols were kept."
)
_READ_FAILED = (
    "The ICICI Direct symbol list could not be read. Your existing symbols were kept; "
    "try the download again."
)


class Base(DeclarativeBase):
    """Declarative base for the ICICI Direct symbol table."""


class SymToken(Base):
    __tablename__ = "symtoken"
    id: Mapped[int] = mapped_column(Integer, Sequence("symtoken_id_seq"), primary_key=True)
    symbol: Mapped[str] = mapped_column(String, nullable=False, index=True)
    brsymbol: Mapped[str] = mapped_column(String, nullable=False, index=True)
    name: Mapped[str | None] = mapped_column(String)
    exchange: Mapped[str | None] = mapped_column(String, index=True)
    brexchange: Mapped[str | None] = mapped_column(String, index=True)
    token: Mapped[str | None] = mapped_column(String, index=True)
    expiry: Mapped[str | None] = mapped_column(String)
    strike: Mapped[float | None] = mapped_column(Float)
    lotsize: Mapped[int | None] = mapped_column(Integer)
    instrumenttype: Mapped[str | None] = mapped_column(String)
    tick_size: Mapped[float | None] = mapped_column(Float)
    contract_value: Mapped[float | None] = mapped_column(Float)

    __table_args__ = (Index("idx_symbol_exchange", "symbol", "exchange"),)


def init_db() -> None:
    logger.info("Initializing ICICI Direct master contract DB")
    Base.metadata.create_all(bind=engine)


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _whole(value: Any) -> int | None:
    number = parse_number(value)
    if number is None:
        return None
    return int(round(number))


def _read_scrip_master(path: Path) -> pd.DataFrame:
    return pd.read_csv(path, dtype=str, keep_default_na=False, skipinitialspace=True)


def parse_equity(path: Path) -> pd.DataFrame:
    """Read the NSE cash scrip master into SymToken rows keyed by the NSE symbol."""
    frame = _read_scrip_master(path)
    records: list[dict[str, Any]] = []
    for row in frame.to_dict(orient="records"):
        series = _text(row.get("Series")).upper()
        symbol = _text(row.get("ExchangeCode")).upper()
        brsymbol = _text(row.get("ShortName"))
        if series not in EQUITY_SERIES or not symbol or not brsymbol:
            continue
        records.append(
            {
                "symbol": symbol,
                "brsymbol": brsymbol,
                "name": _text(row.get("CompanyName")) or symbol,
                "exchange": "NSE",
                "brexchange": "NSE",
                "token": _text(row.get("Token")),
                "expiry": "",
                "strike": None,
                "lotsize": _whole(row.get("Lotsize")),
                "instrumenttype": "EQ",
                "tick_size": parse_number(row.get("ticksize")),
                "contract_value": None,
                "_series_rank": 0 if series == "EQ" else 1,
            }
        )
    rows = pd.DataFrame.from_records(records)
    if rows.empty:
        return rows
    # One row per symbol: the EQ listing wins over a BE, SM or ST listing of the same name.
    rows = rows.sort_values("_series_rank", kind="stable").drop_duplicates(
        subset=["symbol", "exchange"], keep="first"
    )
    return rows.drop(columns=["_series_rank"]).reset_index(drop=True)


def parse_derivatives(path: Path) -> pd.DataFrame:
    """Read the NSE F&O scrip master into SymToken rows for futures and options."""
    frame = _read_scrip_master(path)
    records: list[dict[str, Any]] = []
    skipped = 0
    for row in frame.to_dict(orient="records"):
        kind = _text(row.get("InstrumentName")).upper()
        if kind not in ("FUTSTK", "FUTIDX", "OPTSTK", "OPTIDX"):
            continue
        underlying = _text(row.get("ExchangeCode")).upper()
        base = INDEX_BASES.get(underlying) if kind.endswith("IDX") else underlying
        brsymbol = _text(row.get("ShortName"))
        try:
            expiry_master = expiry.to_master(_text(row.get("ExpiryDate")))
        except BreezeError:
            skipped += 1
            continue
        if not base or not brsymbol:
            skipped += 1
            continue
        if kind.startswith("FUT"):
            instrument_type = "FUT"
            strike = None
        else:
            instrument_type = _text(row.get("OptionType")).upper()
            strike = parse_number(row.get("StrikePrice"))
            if instrument_type not in ("CE", "PE") or strike is None or strike <= 0:
                skipped += 1
                continue
        suffix = expiry.suffix(expiry_master)
        records.append(
            {
                "symbol": derivative_symbol(base, suffix, strike, instrument_type),
                "brsymbol": brsymbol,
                "name": base,
                "exchange": "NFO",
                "brexchange": "NFO",
                "token": _text(row.get("Token")),
                "expiry": expiry_master,
                "strike": strike,
                "lotsize": _whole(row.get("LotSize")),
                "instrumenttype": instrument_type,
                "tick_size": parse_number(row.get("TickSize")),
                "contract_value": None,
                "_token_rank": parse_number(row.get("Token")) or 0.0,
            }
        )
    if skipped:
        logger.info(f"ICICI Direct master: {skipped} derivative rows were not usable and skipped")
    rows = pd.DataFrame.from_records(records)
    if rows.empty:
        return rows
    # The same contract listed twice keeps the newest listing (the highest token).
    rows = rows.sort_values("_token_rank", kind="stable").drop_duplicates(
        subset=["symbol", "exchange"], keep="last"
    )
    return rows.drop(columns=["_token_rank"]).reset_index(drop=True)


def _download_security_master(target: Path) -> None:
    """Fetch the security master zip and extract the two files this plugin reads."""
    client = get_httpx_client()
    try:
        response = client.get(SECURITY_MASTER_URL, timeout=DOWNLOAD_TIMEOUT)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        logger.exception("ICICI Direct security master download failed")
        raise RuntimeError(_DOWNLOAD_FAILED) from exc
    try:
        archive = zipfile.ZipFile(io.BytesIO(response.content))
    except zipfile.BadZipFile as exc:
        logger.exception("ICICI Direct security master is not a zip archive")
        raise RuntimeError(_DOWNLOAD_FAILED) from exc
    members = {name.rsplit("/", 1)[-1].lower(): name for name in archive.namelist()}
    for wanted in (EQUITY_FILE, DERIVATIVE_FILE):
        member = members.get(wanted.lower())
        if member is None:
            logger.error(f"ICICI Direct security master has no {wanted}")
            raise RuntimeError(_READ_FAILED)
        (target / wanted).write_bytes(archive.read(member))


def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


def replace_symtoken_table(frames: list[tuple[str, pd.DataFrame]]) -> int:
    """Swap the master contract in one transaction; a failure leaves the old contract.

    Args:
        frames: ``(segment, rows)`` pairs. A row is unique on (symbol, exchange).

    Returns:
        The number of rows now stored.
    """
    records: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for _segment, rows in frames:
        for record in rows.to_dict(orient="records"):
            key = (str(record["symbol"]), str(record["exchange"]))
            if key in seen:
                continue
            seen.add(key)
            records.append({k: (None if _is_missing(v) else v) for k, v in record.items()})
    session = db_session()
    try:
        session.execute(delete(SymToken))
        session.bulk_insert_mappings(SymToken, records)
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("ICICI Direct symbol table swap failed; the previous table is kept")
        raise
    finally:
        db_session.remove()
    logger.info(f"ICICI Direct symbol table replaced with {len(records)} rows")
    return len(records)


def master_contract_download() -> None:
    """Download, read and swap in the ICICI Direct master contract."""
    logger.info("Downloading ICICI Direct master contract")
    try:
        shutil.rmtree(TEMP_DIR, ignore_errors=True)
        TEMP_DIR.mkdir(parents=True, exist_ok=True)
        _download_security_master(TEMP_DIR)
        try:
            equity = parse_equity(TEMP_DIR / EQUITY_FILE)
            derivatives = parse_derivatives(TEMP_DIR / DERIVATIVE_FILE)
        except (OSError, ValueError, KeyError) as exc:
            logger.exception("ICICI Direct symbol files could not be read")
            raise RuntimeError(_READ_FAILED) from exc
        if equity.empty or derivatives.empty:
            logger.error("ICICI Direct symbol file had no usable rows")
            raise RuntimeError(_READ_FAILED)
        total = replace_symtoken_table([("NSE", equity), ("NFO", derivatives)])
        socketio.emit(
            "master_contract_download",
            {"status": "success", "message": f"Successfully Downloaded {total} records"},
        )
    except Exception as exc:
        logger.exception("ICICI Direct master contract download failed")
        message = str(exc) if isinstance(exc, RuntimeError) else _DOWNLOAD_FAILED
        socketio.emit("master_contract_download", {"status": "error", "message": message})
        raise
    finally:
        shutil.rmtree(TEMP_DIR, ignore_errors=True)


@dataclass(frozen=True)
class StoredContract:
    """The master-contract fields an order needs, read from one SymToken row."""

    symbol: str
    brsymbol: str
    expiry: str
    strike: float | None
    instrumenttype: str
    lotsize: int | None
    tick_size: float | None


def lookup_contract(symbol: str, exchange: str) -> StoredContract | None:
    """The stored contract for an OpenAlgo symbol on an exchange, or None when it is not listed."""
    session = db_session()
    try:
        row = (
            session.query(SymToken)
            .filter(SymToken.symbol == symbol, SymToken.exchange == exchange)
            .first()
        )
        if row is None:
            return None
        return StoredContract(
            symbol=row.symbol,
            brsymbol=row.brsymbol,
            expiry=row.expiry or "",
            strike=row.strike,
            instrumenttype=(row.instrumenttype or "").upper(),
            lotsize=row.lotsize,
            tick_size=row.tick_size,
        )
    finally:
        db_session.remove()


def find_symbol_for_code(
    stock_code: str,
    exchange: str,
    expiry_master: str,
    strike: float | None,
    instrument_type: str,
) -> str | None:
    """The OpenAlgo symbol of a stored contract, from its Breeze code, expiry, strike and type."""
    session = db_session()
    try:
        query = session.query(SymToken.symbol).filter(
            SymToken.exchange == exchange,
            SymToken.brsymbol == stock_code,
            SymToken.expiry == expiry_master,
            SymToken.instrumenttype == instrument_type,
        )
        if instrument_type in ("CE", "PE") and strike is not None:
            query = query.filter(SymToken.strike.between(strike - 1e-6, strike + 1e-6))
        row = query.first()
        return row[0] if row else None
    finally:
        db_session.remove()
