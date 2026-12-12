# database/master_contract_db.py

import gzip
import http.client
import io
import json
import os
import re
import shutil
import time

import numpy as np
import pandas as pd
import requests
from sqlalchemy import Column, Float, Index, Integer, Sequence, String, text
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import scoped_session, sessionmaker

from database.auth_db import get_auth_token
from database.engine_factory import create_db_engine
from extensions import socketio  # Import SocketIO
from utils.logging import get_logger

logger = get_logger(__name__)

DATABASE_URL = os.getenv("DATABASE_URL")  # Replace with your database path

# Create engine with optimized settings for SQLite concurrency
engine = create_db_engine(DATABASE_URL)

# Enable WAL mode for better concurrent access
try:
    with engine.connect() as conn:
        conn.execute(text("PRAGMA journal_mode=WAL"))
        conn.execute(text("PRAGMA synchronous=NORMAL"))
        conn.execute(text("PRAGMA temp_store=memory"))
        conn.execute(text("PRAGMA mmap_size=268435456"))  # 256MB
        conn.commit()
except Exception as e:
    logger.warning(f"Could not set SQLite pragmas for master_contract_db: {e}")

db_session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
Base = declarative_base()
Base.query = db_session.query_property()


class SymToken(Base):
    __tablename__ = "symtoken"
    id = Column(Integer, Sequence("symtoken_id_seq"), primary_key=True)
    symbol = Column(String, nullable=False, index=True)  # Single column index
    brsymbol = Column(String, nullable=False, index=True)  # Single column index
    name = Column(String)
    exchange = Column(String, index=True)  # Include this column in a composite index
    brexchange = Column(String, index=True)
    token = Column(String, index=True)  # Indexed for performance
    expiry = Column(String)
    strike = Column(Float)
    lotsize = Column(Integer)
    instrumenttype = Column(String)
    tick_size = Column(Float)

    # Define a composite index on symbol and exchange columns
    __table_args__ = (Index("idx_symbol_exchange", "symbol", "exchange"),)


def init_db():
    logger.info("Initializing Master Contract DB")
    Base.metadata.create_all(bind=engine)


def delete_symtoken_table():
    logger.info("Deleting Symtoken Table")
    SymToken.query.delete()
    db_session.commit()


def copy_from_dataframe(df, broker="indmoney"):
    logger.info("Performing Bulk Insert")
    from database.master_contract_status_db import update_status

    # Convert DataFrame to a list of dictionaries
    data_dict = df.to_dict(orient="records")

    # Retrieve existing tokens to filter them out from the insert
    existing_tokens = {result.token for result in db_session.query(SymToken.token).all()}

    # Filter out data_dict entries with tokens that already exist
    filtered_data_dict = [row for row in data_dict if row["token"] not in existing_tokens]
    total_to_insert = len(filtered_data_dict)

    # Insert in smaller chunks to minimize database lock time
    chunk_size = 500  # Reduced chunk size for shorter lock duration
    total_inserted = 0

    try:
        if filtered_data_dict:  # Proceed only if there's anything to insert
            logger.info(
                f"Starting bulk insert of {total_to_insert} records in chunks of {chunk_size}"
            )

            # Process data in chunks
            for i in range(0, total_to_insert, chunk_size):
                chunk = filtered_data_dict[i : i + chunk_size]

                # Use a separate transaction for each chunk with retry logic
                try:
                    # Insert chunk
                    db_session.bulk_insert_mappings(SymToken, chunk)
                    db_session.commit()  # Commit each chunk immediately

                    total_inserted += len(chunk)

                    # Update status message with progress every 5 chunks
                    if (i // chunk_size + 1) % 5 == 0 or total_inserted == total_to_insert:
                        import_pct = int((total_inserted / total_to_insert) * 100)
                        stages = {"download": 100, "process": 100, "import": import_pct}

                        # Overall progress: importing is 60% to 100% of the total task
                        overall_progress = 60 + int(import_pct * 0.4)

                        progress_msg = f"Importing: {total_inserted:,} / {total_to_insert:,} symbols"
                        update_status(broker, "downloading", progress_msg)
                        socketio.emit(
                            "master_contract_download",
                            {"status": "downloading", "message": progress_msg, "progress": overall_progress, "stages": stages},
                        )

                    # Log progress every 20 chunks (10,000 records)
                    if (i // chunk_size + 1) % 20 == 0:
                        logger.debug(f"Processed {total_inserted} records so far...")

                except Exception as chunk_error:
                    logger.warning(
                        f"Error inserting chunk {i // chunk_size + 1}, retrying: {chunk_error}"
                    )
                    db_session.rollback()

                    # Retry once for this chunk
                    try:
                        time.sleep(0.1)  # Brief pause before retry
                        db_session.bulk_insert_mappings(SymToken, chunk)
                        db_session.commit()
                        total_inserted += len(chunk)
                    except Exception as retry_error:
                        logger.error(
                            f"Failed to insert chunk {i // chunk_size + 1} after retry: {retry_error}"
                        )
                        db_session.rollback()
                        # Continue with next chunk instead of failing completely
                        continue

                # Small delay to allow other operations
                time.sleep(0.005)  # 5ms delay between chunks (reduced from 10ms)

            logger.info(f"Bulk insert completed successfully with {total_inserted} new records.")
        else:
            logger.info("No new records to insert.")
    except Exception as e:
        logger.exception(f"Error during bulk insert: {e}")
        db_session.rollback()


def download_csv_indmoney_data(output_path):
    logger.info("Downloading Master Contract CSV Files from Indmoney")
    from database.master_contract_status_db import update_status

    # Get the access token for Indmoney broker from the database
    try:
        from database.auth_db import Auth, db_session
        auth_obj = Auth.query.filter_by(broker="indmoney", is_revoked=False).first()
        if auth_obj:
            from database.auth_db import decrypt_token
            auth_token = decrypt_token(auth_obj.auth)
        else:
            auth_token = None
    except Exception as e:
        logger.error(f"Error getting auth token from database: {e}")
        auth_token = None

    if not auth_token:
        logger.error("No authentication token available for Indmoney broker")
        return

    # Indmoney instrument files (docs 05-instruments): equity, fno, index and
    # mcx (MCX commodity futures and options).
    segments = SEGMENTS
    headers = {"Authorization": auth_token}

    # Download CSV files for each segment
    total_segments = len(segments)
    for i, segment in enumerate(segments):
        url = f"https://api.indstocks.com/market/instruments?source={segment}"

        # Update status for download progress
        progress_pct = int(((i + 1) / total_segments) * 100)
        stages = {"download": progress_pct, "process": 0, "import": 0}
        progress_msg = f"Downloading: {segment.upper()} instruments ({i+1}/{total_segments})"

        # Overall progress: download is first 30% of the total task
        overall_progress = int(progress_pct * 0.3)

        update_status("indmoney", "downloading", progress_msg)
        socketio.emit(
            "master_contract_download",
            {"status": "downloading", "message": progress_msg, "progress": overall_progress, "stages": stages},
        )

        try:
            # Send GET request with authorization header
            response = requests.get(url, headers=headers, timeout=60)

            # Check if the request was successful
            if response.status_code == 200:
                file_path = f"{output_path}/{segment}.csv"
                with open(file_path, "wb") as file:
                    file.write(response.content)
                logger.info(f"Successfully downloaded {segment} instruments")
            else:
                logger.error(
                    f"Failed to download {segment} from {url}. Status code: {response.status_code}"
                )
        except Exception as e:
            logger.error(f"Error downloading {segment} instruments: {e}")


# Instrument files downloaded and processed, in this order. A token is kept once
# (first file wins), so the order only matters for a duplicate across files.
SEGMENTS = ["equity", "fno", "index", "mcx"]

# INDstocks index display names that do not fold to the OpenAlgo symbol
# (docs/prompt/symbol-format.md). Every other index name is folded by
# canonical_index_symbol(): "Nifty Auto" -> NIFTYAUTO, "S&P BSE 500" -> BSE500.
INDEX_RENAMES = {
    # NSE_INDEX
    "NIFTY 50": "NIFTY",
    "Nifty Next 50": "NIFTYNXT50",
    "Nifty Financial": "FINNIFTY",
    "BANK NIFTY": "BANKNIFTY",
    "Nifty Midcap Sel": "MIDCPNIFTY",
    "India VIX": "INDIAVIX",
    "Nifty 100 Liquid 15": "NIFTY100LIQ15",
    "Nifty Consumer Durables": "NIFTYCONSRDURBL",
    "Nifty India Consumption": "NIFTYCONSUMPTION",
    "Nifty LargeMidcap 250": "NIFTYLARGEMID250",
    "Nifty MidSmallcap 400": "NIFTYMIDSML400",
    "Nifty Midcap Liquid 15": "NIFTYMIDLIQ15",
    "Nifty Private Bank": "NIFTYPVTBANK",
    "Nifty Services Sector": "NIFTYSERVSECTOR",
    "Nifty Small 100": "NIFTYSMLCAP100",
    "Nifty Smallcap 250": "NIFTYSMLCAP250",
    "Nifty Smallcap 50": "NIFTYSMLCAP50",
    "Nifty100 Eq Weig": "NIFTY100EQLWGT",
    "Nifty100 Low Volatility 30": "NIFTY100LOWVOL30",
    "Nifty100 Quality": "NIFTY100QUALTY30",
    # BSE_INDEX
    "S&P BSE SENSEX 50": "SENSEX50",
    "S&P BSE SEN. N50": "BSESENSEXNEXT50",
    "S&P BSE 100 LargeCap TMC": "BSE100LARGECAPTMCINDEX",
    "S&P BSE 150 MidCap": "BSE150MIDCAPINDEX",
    "S&P BSE 250 LargeMidCap": "BSE250LARGEMIDCAPINDEX",
    "S&P BSE 250 SmallCap": "BSE250SMALLCAPINDEX",
    "S&P BSE 400 MidSmallCap": "BSE400MIDSMALLCAPINDEX",
    "S&P BSE Bharat 22": "BSEBHARAT22INDEX",
    "S&P BSE MidCap Select": "BSEMIDCAPSELECTINDEX",
    "S&P BSE SmallCap Select": "BSESMALLCAPSELECTINDEX",
    "S&P BSE Fin. Ser": "BSEFINANCIALSERVICES",
    "S&P BSE Indus.": "BSEINDUSTRIALS",
    "S&P BSE Infra.": "BSEINDIAINFRASTRUCTUREINDEX",
    "BSE FMCG Sector": "BSEFASTMOVINGCONSUMERGOODS",
    "BSE IT Sector": "BSEINFORMATIONTECHNOLOGY",
    "BSE MFG": "BSEINDIAMANUFACTURING",
    "BSE Tech": "BSETECK",
    "DFRGRI Indices": "BSEDIVERSIFIEDFINANCIALSREVENUEGROWTHINDEX",
}


def canonical_index_symbol(display_name):
    """OpenAlgo symbol for an INDstocks index display name.

    A name in INDEX_RENAMES takes its entry; any other is folded the way
    OpenAlgo spells indices: no "S&P " prefix, upper case, only letters,
    digits and "&" ("Nifty Auto" -> NIFTYAUTO, "S&P BSE OIL & GAS" ->
    BSEOIL&GAS).
    """
    name = str(display_name or "").strip()
    if name in INDEX_RENAMES:
        return INDEX_RENAMES[name]
    if name.upper().startswith("S&P "):
        name = name[4:]
    return re.sub(r"[^A-Z0-9&]", "", name.upper())


# NSE series in which a company's own shares (or a trust's units) trade. See
# .claude/skills/broker-integration/references/master-contract.md, "series
# suffixes".
NSE_EQUITY_SERIES = ("EQ", "BE", "BZ", "RR", "IV", "SM", "ST")


def suffix_shared_nse_series(df):
    """Keep NSE cash symbols unique where a share and a debt row share a name.

    INDstocks lists a company's debentures and warrants under the share's own
    TRADING_SYMBOL, with only SERIES telling them apart: MOTHERSON is the share
    (EQ, token 4204) and a debenture (D1, token 25510); ELECTCAST the share and
    a warrant (W1); IMC1 three strips (N1, N2, N3). Left as they were, the
    symbol resolved to whichever row the lookup met first - MOTHERSON quoted
    and ordered the debenture.

    Where a symbol is shared, the row in an equity series keeps it and every
    other row becomes SYMBOL-SERIES (MOTHERSON-D1). brsymbol and token are
    unchanged, and the books map back by token, so only the OpenAlgo symbol
    changes. A symbol no other row shares is left alone, whatever its series.

    Returns the number of rows renamed.
    """
    cash = (df["exchange"] == "NSE") & (df["instrumenttype"] == "EQ")
    # One instrument listed twice (same token) is not a clash.
    distinct = df[cash].drop_duplicates(subset=["token"])
    tokens_per_symbol = distinct.groupby("symbol")["token"].nunique()
    shared = tokens_per_symbol[tokens_per_symbol > 1].index

    series = df["SERIES"].fillna("").astype(str).str.strip().str.upper()
    rename = cash & df["symbol"].isin(shared) & (series != "") & ~series.isin(NSE_EQUITY_SERIES)
    df.loc[rename, "symbol"] = df.loc[rename, "symbol"] + "-" + series[rename]
    return int(rename.sum())


def base_symbol(row):
    """
    The underlying root of a derivative row, e.g. "NIFTY" or "CRUDEOIL".

    The fno file hyphenates TRADING_SYMBOL ("NIFTY-Dec2026-FUT"), so the root
    is the part before the first hyphen. The mcx file spaces it instead
    ("CRUDEOIL 15 Jan 11850 PE", "CRUDEOIL 18 Dec Fut") and fills SYMBOL_NAME
    with the root, so MCX reads SYMBOL_NAME, else the first word.
    """
    trading_symbol = str(row.get("TRADING_SYMBOL", "") or "").strip()
    if str(row.get("EXCH", "") or "").strip().upper() == "MCX":
        symbol_name = row.get("SYMBOL_NAME")
        if pd.notna(symbol_name) and str(symbol_name).strip():
            return str(symbol_name).strip().upper()
        return trading_symbol.split()[0].upper() if trading_symbol else ""
    return trading_symbol.split("-")[0].strip() if "-" in trading_symbol else trading_symbol


def reformat_symbol(row, file_segment=None):
    """
    Reformat symbols according to OpenAlgo standards based on Indmoney data structure
    """
    instrument_name = str(row.get("INSTRUMENT_NAME", ""))
    option_type = str(row.get("OPTION_TYPE", "")) if pd.notna(row.get("OPTION_TYPE")) else ""
    symbol_name = str(row.get("SYMBOL_NAME", "")) if pd.notna(row.get("SYMBOL_NAME")) else ""
    trading_symbol = str(row.get("TRADING_SYMBOL", "")) if pd.notna(row.get("TRADING_SYMBOL")) else ""
    expiry_date = str(row.get("EXPIRY_DATE", "")) if pd.notna(row.get("EXPIRY_DATE")) else ""
    strike_price = row.get("STRIKE_PRICE", 0)

    # Format expiry date for OpenAlgo format (DDMMMYY)
    if expiry_date and expiry_date != "-1":
        expiry_formatted = expiry_date.replace("-", "").upper()
    else:
        expiry_formatted = ""

    # Format symbol based on instrument type
    if instrument_name == "EQUITY":
        return trading_symbol
    elif instrument_name == "INDEX" or file_segment == "index":
        # For index symbols, use the SEGMENT column value directly
        if file_segment == "index":
            segment_value = row.get("SEGMENT", "")
            if segment_value:
                return segment_value

        # Fallback to available fields
        if symbol_name:
            return symbol_name
        elif trading_symbol:
            return trading_symbol
        else:
            return row.get("name", "")
    elif instrument_name in ["FUTSTK", "FUTIDX", "FUTCOM"] or (
        instrument_name.startswith("FUT") and not option_type
    ):
        # Futures - Format: [Base Symbol][Expiration Date]FUT
        # Examples: POONAWALLA28AUG25FUT, CRUDEOIL18DEC26FUT
        return f"{base_symbol(row)}{expiry_formatted}FUT"
    elif instrument_name in ["OPTSTK", "OPTIDX", "OPTFUT"] or option_type in ["CE", "PE"]:
        # Options - Format: [Base Symbol][Expiration Date][Strike Price][Option Type]
        # Examples: NIFTY28MAR2420800CE, VEDL25APR24292.5CE, CRUDEOIL15JAN2711850PE

        # Format strike price properly - preserve decimals if needed
        if pd.notna(strike_price) and strike_price > 0:
            # If strike price is a whole number, format as integer
            if strike_price == int(strike_price):
                strike = str(int(strike_price))
            else:
                # Preserve decimal places, remove trailing zeros
                strike = f"{strike_price:g}"
        else:
            strike = ""

        opt_type = option_type if option_type else ""
        return f"{base_symbol(row)}{expiry_formatted}{strike}{opt_type}"
    else:
        # Default to trading symbol
        return trading_symbol


def derive_name(row):
    """
    Underlying root for SymToken.name.

    `name` must hold the UNDERLYING (e.g. "NIFTY"), not the contract
    description. Every F&O tool filters it with an exact match - the option
    chain's expiry lookup does `SymToken.name.ilike("NIFTY")` - so anything
    else silently returns zero rows and the tool renders empty.

    IndMoney's SYMBOL_NAME is unusable for this: it is the full contract
    description on derivatives ("NIFTY-Aug2026-18500-CE") and blank on indices.
    Derive the root the same way reformat_symbol() does, from the part of
    TRADING_SYMBOL before the first hyphen, and fall back to the OpenAlgo
    symbol for cash and index rows where the two coincide.

    Must run AFTER `symbol` and `instrumenttype` are assigned.
    """
    instrumenttype = str(row.get("instrumenttype", "") or "")
    if instrumenttype in ("CE", "PE", "FUT"):
        base = base_symbol(row)
        if base:
            return base
    return str(row.get("symbol", "") or "")


def assign_values(row, file_segment=None):
    """
    Assign exchange and instrument type values based on Indmoney data structure
    """
    exch = str(row.get("EXCH", ""))
    segment = str(row.get("SEGMENT", ""))
    instrument_name = str(row.get("INSTRUMENT_NAME", ""))
    option_type = str(row.get("OPTION_TYPE", "")) if pd.notna(row.get("OPTION_TYPE")) else ""

    # If instrument name starts with 'FUT', set option type to 'FUT'
    if instrument_name.startswith("FUT"):
        option_type = "FUT"

    # Handle Indices first (prioritize over segment-based identification)
    # Check for INDEX instrument name or if processing index.csv file.
    # OpenAlgo has no INDEX instrument type: an index is EQ on NSE_INDEX /
    # BSE_INDEX (docs/prompt/symbol-format.md), like every other broker.
    if exch == "NSE" and (instrument_name == "INDEX" or file_segment == "index"):
        return "NSE_INDEX", "NSE", "EQ"

    elif exch == "BSE" and (instrument_name == "INDEX" or file_segment == "index"):
        return "BSE_INDEX", "BSE", "EQ"

    # Handle NSE Equity
    elif exch == "NSE" and segment == "E":
        return "NSE", "NSE", "EQ"

    # Handle BSE Equity
    elif exch == "BSE" and segment == "E":
        return "BSE", "BSE", "EQ"

    # Handle NSE D segment (Derivatives)
    elif exch == "NSE" and segment == "D":
        return "NFO", "NSE", option_type if option_type else "FUT"

    # Handle BSE D segment (Derivatives)
    elif exch == "BSE" and segment == "D":
        return "BFO", "BSE", option_type if option_type else "FUT"

    # Handle NSE F&O segment
    elif exch == "NSE" and segment == "FNO":
        return "NFO", "NSE", option_type if option_type else "FUT"

    # Handle BSE F&O segment
    elif exch == "BSE" and segment == "FNO":
        return "BFO", "BSE", option_type if option_type else "FUT"

    # MCX commodity futures and options (the mcx instrument file). Every row
    # there is an MCX contract, so the file is enough when the SEGMENT code is
    # one this mapping has not seen.
    elif exch == "MCX" or file_segment == "mcx":
        return "MCX", "MCX", option_type if option_type else "FUT"

    # Default case
    else:
        return "Unknown", "Unknown", "Unknown"


def process_indmoney_csv(path):
    """
    Processes the Indmoney CSV files to fit the existing database schema.
    Based on the official Indmoney API documentation CSV structure.
    """
    logger.info("Processing Indmoney Instrument Master CSV Data")
    from database.master_contract_status_db import update_status

    # List to hold all dataframes
    all_dfs = []
    segments = SEGMENTS

    # Process each segment CSV file
    for segment in segments:
        file_path = f"{path}/{segment}.csv"

        if not os.path.exists(file_path):
            logger.warning(f"File {file_path} not found, skipping...")
            continue

        # Update status for processing phase
        progress_pct = int(((segments.index(segment) + 1) / len(segments)) * 100)
        stages = {"download": 100, "process": progress_pct, "import": 0}
        progress_msg = f"Formatting: {segment.upper()} instruments..."

        # Overall progress: processing is 30% to 60% of the total task
        overall_progress = 30 + int(progress_pct * 0.3)

        update_status("indmoney", "downloading", progress_msg)
        socketio.emit(
            "master_contract_download",
            {"status": "downloading", "message": progress_msg, "progress": overall_progress, "stages": stages},
        )

        df = pd.read_csv(file_path, low_memory=False)
        df.columns = df.columns.str.strip()

        # Handle missing columns with defaults
        required_columns = [
            "EXCH",
            "SEGMENT",
            "SECURITY_ID",
            "INSTRUMENT_NAME",
            "EXPIRY_CODE",
            "TRADING_SYMBOL",
            "LOT_UNITS",
            "CUSTOM_SYMBOL",
            "EXPIRY_DATE",
            "STRIKE_PRICE",
            "OPTION_TYPE",
            "TICK_SIZE",
            "EXPIRY_FLAG",
            "SEM_EXCH_INSTRUMENT_TYPE",
            "SERIES",
            "SYMBOL_NAME",
        ]

        # Add missing columns with default values
        for col in required_columns:
            if col not in df.columns:
                if col == "OPTION_TYPE":
                    df[col] = ""
                elif col in ["STRIKE_PRICE", "TICK_SIZE"]:
                    df[col] = 0.0
                elif col in ["LOT_UNITS", "EXPIRY_CODE"]:
                    df[col] = 1
                else:
                    df[col] = ""

        # Convert expiry date to standard format
        if "EXPIRY_DATE" in df.columns:
            df["EXPIRY_DATE"] = pd.to_datetime(df["EXPIRY_DATE"], errors="coerce")
            df["EXPIRY_DATE"] = df["EXPIRY_DATE"].dt.strftime("%d-%b-%y")
            df["EXPIRY_DATE"] = df["EXPIRY_DATE"].fillna("-1")
        else:
            df["EXPIRY_DATE"] = "-1"

        # Map Indmoney columns to our database schema
        df["token"] = df["SECURITY_ID"].astype(str)
        # `name` is derived below, once symbol and instrumenttype exist.
        df["expiry"] = df["EXPIRY_DATE"].str.upper()
        df["strike"] = pd.to_numeric(df["STRIKE_PRICE"], errors="coerce").fillna(0.0)
        df["lotsize"] = pd.to_numeric(df["LOT_UNITS"], errors="coerce").fillna(1).astype(int)
        # TICK_SIZE is in paise in every file: SBIN 5, NIFTY futures 10,
        # CRUDEOIL 100 (docs 16-glossary: CRUDEOIL ticks in Rs 1). OpenAlgo
        # stores rupees, the unit order prices are sent in.
        df["tick_size"] = (
            pd.to_numeric(df["TICK_SIZE"], errors="coerce") / 100.0
        ).fillna(0.05)
        # Set brsymbol - use SEGMENT for index records, TRADING_SYMBOL for others
        if segment == "index":
            df["brsymbol"] = df["SEGMENT"].fillna("")
        else:
            df["brsymbol"] = df["TRADING_SYMBOL"].fillna("")

        # Apply exchange and instrument type mapping
        df[["exchange", "brexchange", "instrumenttype"]] = df.apply(
            lambda row: assign_values(row, segment), axis=1, result_type="expand"
        )

        # Generate OpenAlgo formatted symbol
        df["symbol"] = df.apply(lambda row: reformat_symbol(row, segment), axis=1)

        # Index rows: INDstocks' display name -> the OpenAlgo index symbol.
        # brsymbol keeps the display name.
        is_index = df["exchange"].isin(["NSE_INDEX", "BSE_INDEX"])
        df.loc[is_index, "symbol"] = df.loc[is_index, "symbol"].map(canonical_index_symbol)

        # Derive `name` last: it needs the final symbol (after the index
        # special-cases above) and instrumenttype. See derive_name().
        df["name"] = df.apply(derive_name, axis=1)

        # After derive_name, so `name` keeps the bare company symbol.
        renamed = suffix_shared_nse_series(df)
        if renamed:
            logger.info(f"NSE series suffix added to {renamed} rows sharing a share's symbol")

        # Keep only required columns for the database
        db_columns = [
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
        ]

        # Filter to keep only required columns that exist
        existing_columns = [col for col in db_columns if col in df.columns]
        token_df = df[existing_columns]

        # Remove rows with empty or invalid tokens
        token_df = token_df[token_df["token"].notna() & (token_df["token"] != "")]

        all_dfs.append(token_df)

    # Combine all dataframes
    if all_dfs:
        combined_df = pd.concat(all_dfs, ignore_index=True)
        # Remove duplicates based on token
        combined_df = combined_df.drop_duplicates(subset=["token"], keep="first")
        return combined_df
    else:
        logger.error("No data files were processed successfully")
        return pd.DataFrame()


def delete_indmoney_temp_data(output_path):
    """
    Delete temporary CSV files after processing
    """
    # Check each file in the directory
    for filename in os.listdir(output_path):
        # Construct the full file path
        file_path = os.path.join(output_path, filename)
        # If the file is a CSV, delete it
        if filename.endswith(".csv") and os.path.isfile(file_path):
            os.remove(file_path)
            logger.info(f"Deleted {file_path}")


def master_contract_download():
    """
    Main function to download and process Indmoney master contract data
    """
    logger.info("Downloading Master Contract from Indmoney")
    from database.master_contract_status_db import update_status

    output_path = "tmp"

    # Create output directory if it doesn't exist
    if not os.path.exists(output_path):
        os.makedirs(output_path)

    try:
        download_csv_indmoney_data(output_path)
        delete_symtoken_table()
        token_df = process_indmoney_csv(output_path)

        if not token_df.empty:
            copy_from_dataframe(token_df, broker="indmoney")
            delete_indmoney_temp_data(output_path)
            success_msg = "Successfully Downloaded Indmoney Instruments"
            update_status("indmoney", "success", success_msg, total_symbols=len(token_df))
            return socketio.emit(
                "master_contract_download",
                {"status": "success", "message": success_msg},
            )
        else:
            error_msg = "No data downloaded from Indmoney"
            update_status("indmoney", "error", error_msg)
            return socketio.emit(
                "master_contract_download",
                {"status": "error", "message": error_msg},
            )

    except Exception as e:
        logger.exception(f"Error during master contract download: {e}")
        update_status("indmoney", "error", str(e))
        return socketio.emit("master_contract_download", {"status": "error", "message": str(e)})


def search_symbols(symbol, exchange):
    """
    Search for symbols in the database
    """
    return SymToken.query.filter(
        SymToken.symbol.like(f"%{symbol}%"), SymToken.exchange == exchange
    ).all()
