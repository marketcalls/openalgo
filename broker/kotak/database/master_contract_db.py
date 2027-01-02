# database/master_contract_db.py

import gzip
import io
import json
import os
import shutil
from concurrent.futures import ThreadPoolExecutor, as_completed

import httpx
import numpy as np
import pandas as pd
from sqlalchemy import Column, Float, Index, Integer, Sequence, String
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import scoped_session, sessionmaker

from database.auth_db import get_auth_token
from database.engine_factory import create_db_engine
from database.user_db import find_user_by_username
from extensions import socketio  # Import SocketIO
from utils.httpx_client import get_httpx_client
from utils.logging import get_logger

logger = get_logger(__name__)


DATABASE_URL = os.getenv("DATABASE_URL")  # Replace with your database path

engine = create_db_engine(DATABASE_URL)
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


def copy_from_dataframe(df):
    logger.info("Performing Bulk Insert")
    # Convert DataFrame to a list of dictionaries
    data_dict = df.to_dict(orient="records")

    # Retrieve existing tokens to filter them out from the insert
    existing_tokens = {result.token for result in db_session.query(SymToken.token).all()}

    # Filter out data_dict entries with tokens that already exist
    filtered_data_dict = [row for row in data_dict if row["token"] not in existing_tokens]

    # Insert in bulk the filtered records
    try:
        if filtered_data_dict:  # Proceed only if there's anything to insert
            db_session.bulk_insert_mappings(SymToken, filtered_data_dict)
            db_session.commit()
            logger.info(
                f"Bulk insert completed successfully with {len(filtered_data_dict)} new records."
            )
        else:
            logger.info("No new records to insert.")
    except Exception as e:
        logger.error(f"Error during bulk insert: {e}")
        db_session.rollback()


def replace_symtoken_table(frames):
    """Swap the master contract in one transaction.

    ``frames`` is a list of (segment, DataFrame). A row is dropped only when an
    earlier segment already supplied the same token on the same exchange.
    Kotak numbers each exchange on its own, so one token names a BSE share and
    an MCX contract at once (590145 was SILVERBEES on BSE and
    NATURALGAS27APR27FUT on MCX, seen 2026-12-21); matching on the token alone
    kept the first and lost the other. The delete and the insert commit
    together, so any failure rolls back to the previous contract instead of
    leaving the table empty or half-filled.
    """
    records = []
    seen = set()
    for _segment, df in frames:
        rows = [
            row
            for row in df.to_dict(orient="records")
            if (row["exchange"], str(row["token"])) not in seen
        ]
        seen.update((row["exchange"], str(row["token"])) for row in rows)
        records.extend(rows)

    try:
        SymToken.query.delete()
        db_session.bulk_insert_mappings(SymToken, records)
        db_session.commit()
        logger.info(f"Replaced symtoken table with {len(records)} records")
    except Exception:
        db_session.rollback()
        raise


# Segment files master_contract_download() loads into symtoken. NSE_COM is
# also listed by the scripmaster API but nothing reads it, so it is skipped.
REQUIRED_SEGMENTS = ("NSE_CM", "NSE_FO", "BSE_CM", "CDE_FO", "MCX_FO", "BSE_FO")

# One segment file can be a few megabytes, and a slow link needs longer than the
# 30 seconds each of them used to get. They are fetched together, so this is a
# bound on the whole set rather than a cost paid six times.
SEGMENT_DOWNLOAD_TIMEOUT_SECONDS = 60


def _fetch_kotak_segment(client, key, url):
    """Fetch one segment file, or raise with what that segment answered."""
    logger.info(f"Downloading {key} from {url}")
    response = client.get(url, timeout=SEGMENT_DOWNLOAD_TIMEOUT_SECONDS)
    if response.status_code != 200:
        raise Exception(f"status code {response.status_code}")
    if not response.content.strip():
        raise Exception("the file was empty")
    return response.content


def download_csv_kotak_data(output_path):
    """Download every segment file, or raise.

    Each file is needed: a refresh that went ahead with one segment missing
    replaced the table without it, silently dropping that segment's symbols.

    The six files are independent downloads from the same host, so they are
    fetched together. One at a time made a slow link pay the sum of six waits,
    and the failure that aborted the refresh did not name the segment until the
    last file had been tried.
    """
    logger.info("Downloading Master Contract CSV Files")

    # URLs of the CSV files to be downloaded
    csv_urls = get_kotak_master_filepaths()
    logger.info(f"Master contract URLs: {csv_urls}")

    if not csv_urls:
        logger.error("No master contract URLs found - scripmaster API failed")
        raise Exception("Scripmaster API failed - unable to get master contract URLs")

    # Get the shared httpx client with connection pooling
    client = get_httpx_client()

    # Create a list to hold the paths of the downloaded files
    downloaded_files = []
    failed = []
    contents = {}

    # Fetch the segments together, then write them once every answer is in.
    with ThreadPoolExecutor(max_workers=len(REQUIRED_SEGMENTS)) as pool:
        pending = {}
        for key in REQUIRED_SEGMENTS:
            url = csv_urls.get(key)
            if not url:
                logger.error(f"Scripmaster did not list a file for {key}")
                failed.append(key)
                continue
            pending[pool.submit(_fetch_kotak_segment, client, key, url)] = key

        for future in as_completed(pending):
            key = pending[future]
            try:
                contents[key] = future.result()
            except Exception as e:
                logger.error(f"Error downloading {key}: {e}")
                failed.append(key)

    for key in REQUIRED_SEGMENTS:
        content = contents.get(key)
        if content is None:
            continue
        # Construct the full output path for the file
        file_path = f"{output_path}/{key}.csv"
        # Write the content to the file
        with open(file_path, "wb") as file:
            file.write(content)
        downloaded_files.append(file_path)
        logger.info(f"Successfully downloaded {key} ({len(content)} bytes)")

    if failed:
        raise Exception(
            f"Could not download the Kotak symbol files for {', '.join(failed)}. "
            "Your existing symbols were kept; try the download again."
        )
def process_kotak_nse_csv(path):
    """
    Processes the kotak CSV file to fit the existing database schema and performs exchange name mapping.
    """
    logger.info("Processing kotak NSE CSV Data")
    file_path = f"{path}/NSE_CM.csv"

    df = pd.read_csv(file_path)

    filtereddataframe = pd.DataFrame()

    filtereddataframe["token"] = df["pSymbol"]
    filtereddataframe["name"] = df["pDesc"]
    filtereddataframe["expiry"] = df["pExpiryDate"]
    filtereddataframe["strike"] = df["dStrikePrice;"]
    filtereddataframe["lotsize"] = df["lLotSize"]
    filtereddataframe["tick_size"] = pd.to_numeric(df["dTickSize "], errors="coerce") / 100
    filtereddataframe["brsymbol"] = df["pTrdSymbol"]
    filtereddataframe["symbol"] = df["pSymbolName"]

    # Filtering the DataFrame based on 'Exchange Instrument type' and assigning values to 'exchange'

    df.loc[df["pGroup"].isin(["EQ", "BE"]), "instrumenttype"] = "EQ"
    df.loc[df["pISIN"].isna(), "exchange"] = "NSE_INDEX"
    df.loc[df["pGroup"].isin(["EQ", "BE"]), "exchange"] = "NSE"
    # An index carries no ISIN, which is how it is told apart here. It is typed
    # EQ, not INDEX: instrumenttype is the platform's own four-value vocabulary
    # -- EQ, FUT, CE, PE -- taken from Kite, which likewise types its INDICES
    # segment EQ. The exchange column (NSE_INDEX) is what says this is an index,
    # so an INDEX type here would be a fifth value no consumer knows (QA MC-04).
    df.loc[df["pISIN"].isna(), "instrumenttype"] = "EQ"
    df.loc[df["pISIN"].isna(), "pGroup"] = ""

    filtereddataframe["instrumenttype"] = df["instrumenttype"]
    filtereddataframe["exchange"] = df["exchange"]
    filtereddataframe["pGroup"] = df["pGroup"]

    # Keeping only rows where 'exchange' column has been filled ('NSE' or 'NSE_INDEX')
    df_filtered = filtereddataframe[filtereddataframe["pGroup"].isin(["EQ", "BE", ""])].copy()

    df_filtered["brexchange"] = "NSE"

    # List of columns to remove
    columns_to_remove = ["pGroup"]

    # Removing the specified columns
    token_df = df_filtered.drop(columns=columns_to_remove)

    return token_df


def process_kotak_bse_csv(path):
    """
    Processes the kotak CSV file to fit the existing database schema and performs exchange name mapping.
    """
    logger.info("Processing kotak BSE CSV Data")
    file_path = f"{path}/BSE_CM.csv"

    df = pd.read_csv(file_path)
    df.columns = df.columns.str.replace(" ", "")
    df.columns = df.columns.str.replace(";", "")
    df.dropna(subset=["pSymbolName"], inplace=True)

    filtereddataframe = pd.DataFrame()

    filtereddataframe["token"] = df["pSymbol"]
    filtereddataframe["name"] = df["pDesc"]
    filtereddataframe["expiry"] = df["pExpiryDate"]
    filtereddataframe["strike"] = df["dStrikePrice"]
    filtereddataframe["lotsize"] = df["lLotSize"]
    filtereddataframe["tick_size"] = pd.to_numeric(df["dTickSize"], errors="coerce") / 100
    filtereddataframe["brsymbol"] = df["pTrdSymbol"]
    filtereddataframe["symbol"] = df["pSymbolName"]

    # Filtering the DataFrame based on 'Exchange Instrument type' and assigning values to 'exchange'

    df["instrumenttype"] = "EQ"

    df["exchange"] = "BSE"
    df.loc[df["pISIN"].isna(), "exchange"] = "BSE_INDEX"
    # EQ rather than INDEX, for the reason given in the NSE branch above.
    df.loc[df["pISIN"].isna(), "instrumenttype"] = "EQ"
    df.loc[df["pISIN"].isna(), "pGroup"] = ""

    filtereddataframe["instrumenttype"] = df["instrumenttype"]
    filtereddataframe["exchange"] = df["exchange"]
    filtereddataframe["pGroup"] = df["pGroup"]

    # Keeping only rows where 'exchange' column has been filled ('NSE' or 'NSE_INDEX')
    df_filtered = filtereddataframe.copy()

    df_filtered["brexchange"] = "BSE"

    # List of columns to remove
    columns_to_remove = ["pGroup"]

    # Removing the specified columns
    token_df = df_filtered.drop(columns=columns_to_remove)

    return token_df


def _demote_non_expiring(tokensymbols, raw_expiry):
    """Strip the expiry, and the derivative type, from rows that never expire.

    Kotak marks a row that carries no expiry with a non-positive lExpiryDate,
    and the segments do not agree on which one: MCX uses 0 and CDS uses -1.
    Converted as a timestamp those became dates, so the table advertised 40 MCX
    rows expiring 01-JAN-70 and 14 CDS rows expiring 31-DEC-79, and
    combine_details baked each date into the symbol: GOLD01JAN70,
    EURINR31DEC79FUT (QA MC-05).

    The type goes with the expiry. Both sets are reference rows rather than
    contracts -- the MCX spot and index rows whose brsymbol ends COM, and the
    CDS currency pairs USDINR, EURINR, JPYINR and a DUMMY1 test row -- but
    pOptionType reads XX on the CDS ones, which the XX-to-FUT rewrite turns
    into a future. Emptying only the expiry would leave a future with no expiry
    date, which is a worse row than the one it replaced and fails MC-05 from
    the other side. A thing with no expiry is not a future.

    Read from the raw column, before the NFO and CDS branches add their
    315513000 epoch offset, so one rule recognises the sentinel in every
    segment rather than a different rendered date in each.
    """
    no_expiry = pd.to_numeric(raw_expiry, errors="coerce").fillna(0) <= 0
    if no_expiry.any():
        tokensymbols.loc[no_expiry, "expiry"] = ""
        tokensymbols.loc[no_expiry, "instrumenttype"] = ""
    return tokensymbols


def combine_details(row):
    base = f"{row['name']}{row['expiry'].replace('-', '')}"
    if row["instrumenttype"] == "FUT":
        return f"{base}FUT"
    elif row["instrumenttype"] in ["CE", "PE"]:
        row["strike"] = int(row["strike"]) if row["strike"].is_integer() else row["strike"]
        return f"{base}{row['strike']}{row['instrumenttype']}"
    else:
        return base


def process_kotak_nfo_csv(path):
    """
    Processes the kotak CSV file to fit the existing database schema and performs exchange name mapping.
    """
    logger.info("Processing kotak NFO CSV Data")
    file_path = f"{path}/NSE_FO.csv"

    df = pd.read_csv(file_path, dtype={"pOptionType": "str"})
    df.columns = df.columns.str.replace(" ", "")
    df.columns = df.columns.str.replace(";", "")
    tokensymbols = pd.DataFrame()
    tokensymbols["token"] = df["pSymbol"]
    tokensymbols["name"] = df["pSymbolName"]
    raw_expiry = df["lExpiryDate"].copy()
    df["lExpiryDate"] = df["lExpiryDate"] + 315513000

    # Convert 'Expiry date' from Unix timestamp to datetime
    tokensymbols["expiry"] = pd.to_datetime(df["lExpiryDate"], unit="s")

    # Format the datetime object to the desired format '15-APR-24'
    tokensymbols["expiry"] = tokensymbols["expiry"].dt.strftime("%d-%b-%y").str.upper()

    tokensymbols["strike"] = df["dStrikePrice"] / 100
    tokensymbols["strike"] = tokensymbols["strike"].apply(lambda x: int(x) if x.is_integer() else x)

    tokensymbols["lotsize"] = df["lLotSize"]
    tokensymbols["tick_size"] = pd.to_numeric(df["dTickSize"], errors="coerce") / 100
    tokensymbols["brsymbol"] = df["pTrdSymbol"]
    tokensymbols["brexchange"] = df["pExchSeg"]
    tokensymbols["exchange"] = "NFO"

    # df1['instrumenttype'] = df['pOptionType'].apply(lambda x: x.replace('XX', 'FUT'))
    tokensymbols["instrumenttype"] = df["pOptionType"].str.replace("XX", "FUT").str.strip()

    _demote_non_expiring(tokensymbols, raw_expiry)

    # pSymbolName  df['expiry']
    tokensymbols["symbol"] = tokensymbols.apply(combine_details, axis=1)
    return tokensymbols


def get_kotak_master_filepaths():
    """
    Get master contract file paths using Neo API v2
    Based on PowerShell test: scripmaster API works with access token and correct baseUrl
    """
    login_username = find_user_by_username().username
    auth_token = get_auth_token(login_username)

    # Updated for Neo API v2: trading_token:::trading_sid:::base_url:::access_token
    trading_token, trading_sid, base_url, access_token = auth_token.split(":::")[:4]

    # Use the baseUrl from auth token first, then try alternatives
    # Sometimes scripmaster API is on different servers
    base_urls_to_try = [
        base_url,  # From MPIN validation response
        "https://cis.kotaksecurities.com",  # Alternative server
        "https://neo-gw.kotaksecurities.com",  # Another alternative
    ]

    # Get the shared httpx client with connection pooling
    client = get_httpx_client()

    for base_url_attempt in base_urls_to_try:
        try:
            logger.info(f"Trying scripmaster API with baseUrl: {base_url_attempt}")

            endpoint = "/script-details/1.0/masterscrip/file-paths"

            # According to Neo API v2 docs and PowerShell test: use only Authorization header
            headers = {"Authorization": access_token, "Content-Type": "application/json"}

            # Construct full URL
            url = f"{base_url_attempt}{endpoint}"

            logger.info("SCRIPMASTER API - Using configured access token")
            logger.info(f"Making request to: {url}")

            response = client.get(url, headers=headers, timeout=30)

            logger.info(f"Response status: {response.status_code} from {base_url_attempt}")

            if response.status_code != 200:
                logger.warning(f"HTTP {response.status_code} from {base_url_attempt}")

            if response.status_code == 200:
                try:
                    data_dict = json.loads(response.text)
                    logger.debug("Scripmaster response fields: %s", list(data_dict.keys()))

                    # Check for the expected response structure
                    if "data" in data_dict and "filesPaths" in data_dict["data"]:
                        filepaths_list = data_dict["data"]["filesPaths"]
                        file_dict = {}

                        # Process each file path
                        for url in filepaths_list:
                            # Extract file name and create mapping
                            filename = url.split("/")[-1]

                            # Map to our expected format
                            if "nse_cm" in filename.lower():
                                file_dict["NSE_CM"] = url
                            elif "bse_cm" in filename.lower():
                                file_dict["BSE_CM"] = url
                            elif "nse_fo" in filename.lower():
                                file_dict["NSE_FO"] = url
                            elif "bse_fo" in filename.lower():
                                file_dict["BSE_FO"] = url
                            elif "cde_fo" in filename.lower():
                                file_dict["CDE_FO"] = url
                            elif "mcx_fo" in filename.lower():
                                file_dict["MCX_FO"] = url
                            elif "nse_com" in filename.lower():
                                file_dict["NSE_COM"] = url

                        logger.info(
                            f"Successfully retrieved {len(file_dict)} master contract files from {base_url_attempt}"
                        )
                        logger.info(f"Available files: {list(file_dict.keys())}")
                        return file_dict
                    else:
                        logger.warning(f"Unexpected response structure from {base_url_attempt}")

                except json.JSONDecodeError as e:
                    logger.error(f"Failed to parse JSON from {base_url_attempt}: {e}")
                    logger.debug("Scripmaster response was not valid JSON")

        except httpx.HTTPError as e:
            logger.error("HTTP error with %s; type=%s", base_url_attempt, type(e).__name__)
            continue
        except Exception as e:
            logger.error("Error with %s; type=%s", base_url_attempt, type(e).__name__)
            continue

    logger.error("All baseUrl attempts failed for scripmaster API")

    # Fallback: Use direct URLs from PowerShell test results
    logger.warning("API failed, using direct URLs from PowerShell test")
    from datetime import datetime

    today = datetime.now().strftime("%Y-%m-%d")

    fallback_urls = {
        "CDE_FO": f"https://lapi.kotaksecurities.com/wso2-scripmaster/v1/prod/{today}/transformed/cde_fo.csv",
        "MCX_FO": f"https://lapi.kotaksecurities.com/wso2-scripmaster/v1/prod/{today}/transformed/mcx_fo.csv",
        "NSE_FO": f"https://lapi.kotaksecurities.com/wso2-scripmaster/v1/prod/{today}/transformed/nse_fo.csv",
        "BSE_FO": f"https://lapi.kotaksecurities.com/wso2-scripmaster/v1/prod/{today}/transformed/bse_fo.csv",
        "NSE_COM": f"https://lapi.kotaksecurities.com/wso2-scripmaster/v1/prod/{today}/transformed/nse_com.csv",
        "BSE_CM": f"https://lapi.kotaksecurities.com/wso2-scripmaster/v1/prod/{today}/transformed-v1/bse_cm-v1.csv",
        "NSE_CM": f"https://lapi.kotaksecurities.com/wso2-scripmaster/v1/prod/{today}/transformed-v1/nse_cm-v1.csv",
    }

    # Test accessibility of fallback URLs using httpx.
    #
    # A plain HEAD request here reliably hits an infinite redirect loop on
    # Kotak's CDN (lapi.kotaksecurities.com) -- verified directly: httpx.head()
    # on these URLs raises "Exceeded maximum allowed redirects" every time,
    # while httpx.get() on the identical URL returns 200 immediately with the
    # full CSV, no redirects at all. Because every accessibility check failed,
    # accessible_urls stayed empty and the caller (download_csv_kotak_data)
    # raised "Scripmaster API failed" even though the files were fully
    # downloadable the whole time. Use a ranged GET (bytes=0-0) instead of
    # HEAD -- avoids the redirect loop. Kotak's CDN ignores the Range header
    # and answers with the full multi-MB body regardless, so stream the
    # request and close it after reading only the status line/headers --
    # otherwise a plain client.get() call buffers the entire CSV into memory
    # just for this check, then the real download in download_csv_kotak_data
    # pulls the same bytes again.
    accessible_urls = {}
    for key, url in fallback_urls.items():
        try:
            logger.info(f"Testing direct URL: {url}")
            with client.stream(
                "GET", url, timeout=10, follow_redirects=True, headers={"Range": "bytes=0-0"}
            ) as response:
                status_code = response.status_code
            if status_code in (200, 206):
                accessible_urls[key] = url
                logger.info(f"Direct URL accessible: {key}")
            else:
                logger.warning(f"Direct URL returned {status_code}: {key}")
        except httpx.HTTPError as e:
            logger.warning(f"Direct URL HTTP error: {key} - {e}")
        except Exception as e:
            logger.warning(f"Direct URL failed: {key} - {e}")

    if accessible_urls:
        logger.info(f"Using {len(accessible_urls)} direct URLs")
        return accessible_urls

    logger.error("All scripmaster sources failed")
    return {}


# Scale of every price in the cde_fo file; see process_kotak_cds_csv.
CDS_PRICE_DIVISOR = 10_000_000


def process_kotak_cds_csv(path):
    """
    Processes the kotak CSV file to fit the existing database schema and performs exchange name mapping.
    """
    logger.info("Processing kotak CDS CSV Data")
    file_path = f"{path}/CDE_FO.csv"

    df = pd.read_csv(file_path, dtype={"pOptionType": "str"})
    df.columns = df.columns.str.replace(" ", "")
    df.columns = df.columns.str.replace(";", "")
    tokensymbols = pd.DataFrame()
    tokensymbols["token"] = df["pSymbol"]
    tokensymbols["name"] = df["pSymbolName"]
    raw_expiry = df["lExpiryDate"].copy()
    df["lExpiryDate"] = df["lExpiryDate"] + 315513000

    # Convert 'Expiry date' from Unix timestamp to datetime
    tokensymbols["expiry"] = pd.to_datetime(df["lExpiryDate"], unit="s")

    # Format the datetime object to the desired format '15-APR-24'
    tokensymbols["expiry"] = tokensymbols["expiry"].dt.strftime("%d-%b-%y").str.upper()

    # cde_fo prices are in units of 10^-7 rupees (lPrecision 4 x lMultiplier
    # 1000), not paise like the other segments: USDINR26DEC101.75PE carries
    # dStrikePrice 1017500000 and USDINR's 0.0025 tick is dTickSize 25000.
    # Dividing by 100 stored strike 10175000 and built symbols from it.
    # Futures carry the placeholder -1; keep it at -0.01 like the other
    # Kotak segments rather than scaling it to -1e-07.
    tokensymbols["strike"] = (df["dStrikePrice"] / CDS_PRICE_DIVISOR).where(
        df["dStrikePrice"] > 0, df["dStrikePrice"] / 100
    )
    tokensymbols["strike"] = tokensymbols["strike"].apply(lambda x: int(x) if x.is_integer() else x)

    tokensymbols["lotsize"] = df["lLotSize"]
    tokensymbols["tick_size"] = pd.to_numeric(df["dTickSize"], errors="coerce") / CDS_PRICE_DIVISOR
    tokensymbols["brsymbol"] = df["pTrdSymbol"]
    tokensymbols["brexchange"] = df["pExchSeg"]
    tokensymbols["exchange"] = "CDS"

    # df1['instrumenttype'] = df['pOptionType'].apply(lambda x: x.replace('XX', 'FUT'))
    tokensymbols["instrumenttype"] = df["pOptionType"].str.replace("XX", "FUT").str.strip()

    _demote_non_expiring(tokensymbols, raw_expiry)

    # pSymbolName  df['expiry']
    tokensymbols["symbol"] = tokensymbols.apply(combine_details, axis=1)
    return tokensymbols


def process_kotak_mcx_csv(path):
    """
    Processes the kotak CSV file to fit the existing database schema and performs exchange name mapping.
    """
    logger.info("Processing kotak MCX CSV Data")
    file_path = f"{path}/MCX_FO.csv"

    df = pd.read_csv(file_path, dtype={"pOptionType": "str"})
    df.columns = df.columns.str.replace(" ", "")
    df.columns = df.columns.str.replace(";", "")
    df.dropna(subset=["pOptionType"], inplace=True)
    tokensymbols = pd.DataFrame()
    tokensymbols["token"] = df["pSymbol"]
    tokensymbols["name"] = df["pSymbolName"]
    raw_expiry = df["lExpiryDate"].copy()

    # Convert 'Expiry date' from Unix timestamp to datetime
    tokensymbols["expiry"] = pd.to_datetime(df["lExpiryDate"], unit="s")

    # Format the datetime object to the desired format '15-APR-24'
    tokensymbols["expiry"] = tokensymbols["expiry"].dt.strftime("%d-%b-%y").str.upper()

    tokensymbols["strike"] = df["dStrikePrice"] / 100
    tokensymbols["strike"] = tokensymbols["strike"].apply(lambda x: int(x) if x.is_integer() else x)

    tokensymbols["lotsize"] = df["lLotSize"]
    tokensymbols["tick_size"] = pd.to_numeric(df["dTickSize"], errors="coerce") / 100
    tokensymbols["brsymbol"] = df["pTrdSymbol"]
    tokensymbols["brexchange"] = df["pExchSeg"]
    tokensymbols["exchange"] = "MCX"

    # df1['instrumenttype'] = df['pOptionType'].apply(lambda x: x.replace('XX', 'FUT'))
    # Stripped because Kotak pads pOptionType out to two characters and leaves it
    # blank on the rows that are neither a future nor an option: the MCX spot and
    # index rows (GOLDCOM, MCXCOPRDEX and the like, all carrying epoch-zero
    # expiries). Untrimmed, that "  " lands in the table as a fifth instrument
    # type nothing recognises, where "" already means unclassified (QA MC-04).
    tokensymbols["instrumenttype"] = df["pOptionType"].str.replace("XX", "FUT").str.strip()

    _demote_non_expiring(tokensymbols, raw_expiry)

    # pSymbolName  df['expiry']
    tokensymbols["symbol"] = tokensymbols.apply(combine_details, axis=1)
    return tokensymbols


def process_kotak_bfo_csv(path):
    """
    Processes the kotak CSV file to fit the existing database schema and performs exchange name mapping.
    """
    logger.info("Processing kotak BFO CSV Data")
    file_path = f"{path}/BSE_FO.csv"

    df = pd.read_csv(file_path, dtype={"pOptionType": "str"})
    df.columns = df.columns.str.replace(" ", "")
    df.columns = df.columns.str.replace(";", "")
    df.dropna(subset=["pOptionType"], inplace=True)
    tokensymbols = pd.DataFrame()
    tokensymbols["token"] = df["pSymbol"]
    tokensymbols["name"] = df["pSymbolName"]
    raw_expiry = df["lExpiryDate"].copy()

    # Convert 'Expiry date' from Unix timestamp to datetime
    tokensymbols["expiry"] = pd.to_datetime(df["lExpiryDate"], unit="s")

    # Format the datetime object to the desired format '15-APR-24'
    tokensymbols["expiry"] = tokensymbols["expiry"].dt.strftime("%d-%b-%y").str.upper()

    tokensymbols["strike"] = df["dStrikePrice"] / 100
    tokensymbols["strike"] = tokensymbols["strike"].apply(lambda x: int(x) if x.is_integer() else x)

    tokensymbols["lotsize"] = df["lLotSize"]
    tokensymbols["tick_size"] = pd.to_numeric(df["dTickSize"], errors="coerce") / 100
    tokensymbols["brsymbol"] = df["pTrdSymbol"]
    tokensymbols["brexchange"] = df["pExchSeg"]
    tokensymbols["exchange"] = "BFO"

    # df1['instrumenttype'] = df['pOptionType'].apply(lambda x: x.replace('XX', 'FUT'))
    tokensymbols["instrumenttype"] = df["pOptionType"].str.replace("XX", "FUT").str.strip()

    _demote_non_expiring(tokensymbols, raw_expiry)

    # pSymbolName  df['expiry']
    tokensymbols["symbol"] = tokensymbols.apply(combine_details, axis=1)
    return tokensymbols


def delete_kotak_temp_data(output_path):
    # Check each file in the directory
    for filename in os.listdir(output_path):
        # Construct the full file path
        file_path = os.path.join(output_path, filename)
        # If the file is a CSV, delete it
        if filename.endswith(".csv") and os.path.isfile(file_path):
            os.remove(file_path)
            logger.info(f"Deleted {file_path}")


def master_contract_download():
    logger.info("Downloading Master Contract")

    output_path = "tmp"
    try:
        # Download and process every segment before touching the stored
        # contract. A failure anywhere up to the swap leaves it unchanged.
        download_csv_kotak_data(output_path)

        processors = [
            (process_kotak_nse_csv, "NSE Cash"),
            (process_kotak_nfo_csv, "NSE F&O"),
            (process_kotak_bse_csv, "BSE Cash"),
            (process_kotak_cds_csv, "CDS"),
            (process_kotak_mcx_csv, "MCX"),
            (process_kotak_bfo_csv, "BSE F&O"),
        ]

        frames = []
        for processor_func, exchange_name in processors:
            logger.info(f"Processing {exchange_name} data...")
            try:
                token_df = processor_func(output_path)
            except Exception as e:
                raise Exception(
                    f"Could not read the Kotak {exchange_name} symbol file ({e}). "
                    "Your existing symbols were kept; try the download again."
                ) from e
            if token_df is None or token_df.empty:
                raise Exception(
                    f"The Kotak {exchange_name} symbol file had no usable rows. "
                    "Your existing symbols were kept; try the download again."
                )
            logger.info(f"Processed {len(token_df)} records for {exchange_name}")
            frames.append((exchange_name, token_df))

        replace_symtoken_table(frames)

        # Clean up temporary files
        delete_kotak_temp_data(output_path)

        total_records = sum(len(df) for _name, df in frames)
        logger.info(f"Master contract download completed. Total records: {total_records}")
        return socketio.emit(
            "master_contract_download",
            {
                "status": "success",
                "message": f"Successfully Downloaded {total_records} records",
            },
        )

    except Exception as e:
        logger.error(f"Master contract download failed: {str(e)}")
        socketio.emit("master_contract_download", {"status": "error", "message": str(e)})
        # Raise so the shared caller (utils/auth_utils) records the download as
        # failed; it ignores the return value and reports success otherwise.
        raise


def search_symbols(symbol, exchange):
    return SymToken.query.filter(
        SymToken.symbol.like(f"%{symbol}%"), SymToken.exchange == exchange
    ).all()
