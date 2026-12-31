# database/master_contract_db.py

import csv
import gzip
import io
import json
import os
import shutil
from datetime import datetime

import numpy as np
import pandas as pd
from sqlalchemy import Column, Float, Index, Integer, Sequence, String
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import scoped_session, sessionmaker

from broker.rmoney.baseurl import MARKET_DATA_URL
from database.auth_db import get_auth_token
from database.engine_factory import create_db_engine
from extensions import socketio  # Import SocketIO
from utils.httpx_client import get_httpx_client
from utils.logging import get_logger

logger = get_logger(__name__)
# Supportive segments for master contract download
# NSECM , NSEFO , BSECM , BSEFO AND index segments 1 and 11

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
    contract_value = Column(Float)  # left NULL; keeps a fresh create_all() equal to the shared table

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


#: Segments loaded into symtoken. Each one must download and hold rows.
REQUIRED_SEGMENTS = ["NSECM", "NSEFO", "BSECM", "BSEFO"]

#: XTS InstrumentType of a calendar spread contract. It shares the underlying,
#: expiry and FUT type of the real future, so it must not be stored.
SPREAD_INSTRUMENT_TYPE = "4"


def download_csv_compositedge_data(output_path):
    """Download every segment file, or raise.

    A refresh that went ahead with one segment missing would replace the table
    without it, so a failed or empty download stops the whole refresh.
    """
    logger.info("Downloading Master Contract CSV Files")
    exchange_segments = REQUIRED_SEGMENTS
    headers_equity = "ExchangeSegment,ExchangeInstrumentID,InstrumentType,Name,Description,Series,NameWithSeries,InstrumentID,PriceBand.High,PriceBand.Low, FreezeQty,TickSize,LotSize,Multiplier,DisplayName,ISIN,PriceNumerator,PriceDenominator,DetailedDescription,ExtendedSurvIndicator,CautionIndicator,GSMIndicator\n"
    headers_fo = "ExchangeSegment,ExchangeInstrumentID,InstrumentType,Name,Description,Series,NameWithSeries,InstrumentID,PriceBand.High,PriceBand.Low,FreezeQty,TickSize,LotSize,Multiplier,UnderlyingInstrumentId,UnderlyingIndexName,ContractExpiration,StrikePrice,OptionType,DisplayName, PriceNumerator,PriceDenominator,DetailedDescription\n"

    # Get the shared httpx client with connection pooling
    client = get_httpx_client()
    headers = {"Content-Type": "application/json"}

    # Own folder, emptied first: a stale file from an earlier run must never
    # load as today's, and another broker's download must not be touched.
    os.makedirs(output_path, exist_ok=True)
    for name in os.listdir(output_path):
        if name.endswith(".csv"):
            os.remove(os.path.join(output_path, name))

    for segment in exchange_segments:
        payload = json.dumps({"exchangeSegmentList": [segment]})
        response = client.post(
            f"{MARKET_DATA_URL}/instruments/master", headers=headers, content=payload
        )
        if response.status_code != 200:
            raise Exception(f"Failed to download {segment}. Status: {response.status_code}")

        data = response.json()
        if "result" not in data:
            raise Exception(f"Invalid response format for {segment}: Missing 'result' field")

        if segment in ["NSECM", "BSECM"]:
            header = headers_equity
        else:
            header = headers_fo

        segment_output_path = f"{output_path}/{segment}.csv"

        csv_data = data["result"].split("\n")  # Convert result string to list of rows
        csv_data = [
            row.split("|") for row in csv_data if row.strip()
        ]  # Convert each row into a list
        if not csv_data:
            raise Exception(f"The {segment} instrument file had no rows")

        with open(segment_output_path, "w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(header.strip().split(","))  # Write headers
            writer.writerows(csv_data)


def fetch_index_list():
    logger.info("Fetching Index List")
    exchange_segments = [1, 11]  # NSE and BSE indexes
    headers = {"Content-Type": "application/json"}

    # Get the shared httpx client with connection pooling
    client = get_httpx_client()
    index_data = []
    failed = False

    for segment in exchange_segments:
        url = f"{MARKET_DATA_URL}/instruments/indexlist?exchangeSegment={segment}"
        response = client.get(url, headers=headers)

        if response.status_code != 200:
            logger.error(
                f"Failed to fetch index list for segment {segment}. Status: {response.status_code}"
            )
            failed = True
            continue

        data = response.json()
        logger.debug(f"Index list response for segment {segment}: {data}")

        if "result" not in data or "indexList" not in data["result"]:
            logger.error(f"Invalid response format for segment {segment}: {data}")
            failed = True
            continue

        for index_entry in data["result"]["indexList"]:
            # Extract symbol name and token
            symbol_name, token = index_entry.rsplit("_", 1)

            index_data.append(
                {
                    "brsymbol": index_entry,  # Full format (e.g., "NIFTY 100_26004")
                    "symbol": symbol_name,  # Raw symbol before mapping
                    "exchange": "NSE_INDEX" if segment == 1 else "BSE_INDEX",
                    "token": token,
                }
            )

    return index_data, failed


def reformat_symbol_detail(s):
    parts = s.split()  # Split the string into parts
    # Reorder and format the parts to match the desired output
    # Assuming the format is consistent and always "Name DD Mon YY FUT"
    return f"{parts[0]}{parts[3]}{parts[2].upper()}{parts[1]}{parts[4]}"


# Shared BSE index normalization map used by both BSECM SPOT ingestion
# and indexlist ingestion paths.
BSE_INDEX_SYMBOL_MAP = {
    "SNSX50": "SENSEX50",
    "SNXT50": "BSESENSEXNEXT50",
    "MID150": "BSE150MIDCAPINDEX",
    "LMI250": "BSE250LARGEMIDCAPINDEX",
    "MSL400": "BSE400MIDSMALLCAPINDEX",
    "AUTO": "BSEAUTO",
    "BSE CG": "BSECAPITALGOODS",
    "CARBON": "BSECARBONEX",
    "BSE CD": "BSECONSUMERDURABLES",
    "CPSE": "BSECPSE",
    "DOL100": "BSEDOLLEX100",
    "DOL200": "BSEDOLLEX200",
    "DOL30": "BSEDOLLEX30",
    "ENERGY": "BSEENERGY",
    "BSEFMC": "BSEFASTMOVINGCONSUMERGOODS",
    "FIN": "BSEFINANCIALSERVICES",
    "FINSER": "BSEFINANCIALSERVICES",
    "GREENX": "BSEGREENEX",
    "BSE HC": "BSEHEALTHCARE",
    "INFRA": "BSEINDIAINFRASTRUCTUREINDEX",
    "INDSTR": "BSEINDUSTRIALS",
    "BSE IT": "BSEINFORMATIONTECHNOLOGY",
    "LRGCAP": "BSELARGECAP",
    "METAL": "BSEMETAL",
    "MIDCAP": "BSEMIDCAP",
    "MIDSEL": "BSEMIDCAPSELECTINDEX",
    "OILGAS": "BSEOIL&GAS",
    "POWER": "BSEPOWER",
    "BSEPBI": "BSEPSU",
    "REALTY": "BSEREALTY",
    "SMLCAP": "BSESMALLCAP",
    "SMLSEL": "BSESMALLCAPSELECTINDEX",
    "SMEIPO": "BSESMEIPO",
    "TECK": "BSETECK",
    "TELCOM": "BSETELECOM",
}


def normalize_bse_index_symbols(symbol_series: pd.Series) -> pd.Series:
    """Normalize raw BSE index symbols to OpenAlgo naming and format."""
    normalized = symbol_series.astype(str).str.upper().str.strip()
    normalized = normalized.str.replace(r"\s+", " ", regex=True)
    normalized = normalized.replace(BSE_INDEX_SYMBOL_MAP)
    return normalized.str.replace(r"[\s\-]+", "", regex=True)


def drop_spreads(df):
    """Drop calendar spread contracts (XTS InstrumentType 4).

    A spread such as NIFTY26DEC27JANFUT is listed as a future of the same
    underlying and expiry as the real one, so it would take the real future's
    OpenAlgo symbol and an order for the future could reach the spread.
    """
    return df[df["InstrumentType"].astype(str) != SPREAD_INSTRUMENT_TYPE].copy()


def dedupe_symbols(df):
    """Keep one row per (symbol, exchange): the newest listing (highest token)."""
    if df.empty:
        return df
    df = df.assign(_tok=pd.to_numeric(df["token"], errors="coerce").fillna(-1))
    df = df.sort_values("_tok").drop_duplicates(["symbol", "exchange"], keep="last")
    return df.drop(columns="_tok")


def process_compositedge_nse_csv(path):
    """
    Processes the compositedge CSV file to fit the existing database schema and performs exchange name mapping.
    """
    logger.info("Processing compositedge NSE CSV Data")
    file_path = f"{path}/NSECM.csv"

    df = pd.read_csv(file_path)

    df = df[df["Series"].isin(["EQ"])]

    token_df = pd.DataFrame()
    token_df["symbol"] = df["Name"]
    token_df["brsymbol"] = df["DisplayName"]
    token_df["name"] = df["Name"]
    token_df["exchange"] = df["ExchangeSegment"].map({"NSECM": "NSE"})
    token_df["brexchange"] = df["ExchangeSegment"]
    token_df["token"] = df["ExchangeInstrumentID"]
    token_df["expiry"] = ""
    token_df["strike"] = 1.0
    token_df["lotsize"] = df["LotSize"]
    token_df["instrumenttype"] = df["Series"]
    token_df["tick_size"] = df["TickSize"]

    return token_df


def process_compositedge_bse_csv(path):
    """
    Processes the compositedge CSV file to fit the existing database schema and performs exchange name mapping.
    """
    logger.info("Processing compositedge BSE CSV Data")
    file_path = f"{path}/BSECM.csv"

    df = pd.read_csv(file_path)

    # df = df[df['Series'].isin(['EQ'])]

    token_df = pd.DataFrame()
    token_df["symbol"] = df["Name"]
    token_df["brsymbol"] = df["DisplayName"]
    token_df["name"] = df["Name"]
    token_df["exchange"] = df.apply(
        lambda row: "BSE_INDEX" if row["Series"] == "SPOT" else "BSE", axis=1
    )
    token_df["brexchange"] = df["ExchangeSegment"]
    token_df["token"] = df["ExchangeInstrumentID"]
    token_df["expiry"] = ""
    token_df["strike"] = 1.0
    token_df["lotsize"] = df["LotSize"]
    # Every non-derivative cash row is EQ, as are the indices; the exchange
    # (BSE / BSE_INDEX) is what tells them apart. The broker series is kept
    # nowhere else, so nothing reads it.
    token_df["instrumenttype"] = "EQ"
    token_df["tick_size"] = df["TickSize"]

    # Normalize BSE index short codes from SPOT rows to OpenAlgo index symbols
    bse_idx_mask = token_df["exchange"] == "BSE_INDEX"
    token_df.loc[bse_idx_mask, "symbol"] = normalize_bse_index_symbols(
        token_df.loc[bse_idx_mask, "symbol"]
    )
    token_df.loc[bse_idx_mask, "name"] = token_df.loc[bse_idx_mask, "symbol"]

    return token_df


def process_compositedge_nfo_csv(path):
    """
    Processes the Compositedge CSV file to fit the existing database schema and performs exchange name mapping.
    """
    logger.info("Processing Compositedge NFO CSV Data")
    file_path = f"{path}/NSEFO.csv"

    df = pd.read_csv(
        file_path, dtype={"StrikePrice": str, " PriceNumerator": str}, low_memory=False
    )
    df = drop_spreads(df)

    # Convert 'Expiry Date' column to datetime format
    df["ContractExpiration"] = pd.to_datetime(df["ContractExpiration"])

    df["StrikePrice"] = pd.to_numeric(df["StrikePrice"], errors="coerce").fillna(1.0)

    df["symbol"] = df.apply(
        lambda row: f"{row['Name']}"
        f"{row['ContractExpiration'].strftime('%d%b%y').upper()}"
        f"{'' if row['OptionType'] == 1 else (str(int(float(row['StrikePrice']))) if float(row['StrikePrice']) == int(float(row['StrikePrice'])) else str(row['StrikePrice'])) if pd.notna(row['StrikePrice']) else ''}"
        f"{'FUT' if row['OptionType'] == 1 else 'CE' if row['OptionType'] == 3 else 'PE'}",
        axis=1,
    )

    # Create token_df with the relevant columns
    token_df = df[["symbol"]].copy()
    token_df["symbol"] = df["symbol"].values
    token_df["brsymbol"] = df["Description"].values
    token_df["name"] = df["Name"].values
    token_df["exchange"] = df["ExchangeSegment"].map({"NSEFO": "NFO"})
    token_df["brexchange"] = df["ExchangeSegment"]
    token_df["token"] = df["ExchangeInstrumentID"].values

    # Convert 'Expiry Date' to desired format
    token_df["expiry"] = df["ContractExpiration"].dt.strftime("%d-%b-%y").str.upper()
    token_df["strike"] = df["StrikePrice"].values
    token_df["lotsize"] = df["LotSize"].values
    token_df["instrumenttype"] = df["OptionType"].map({1: "FUT", 3: "CE", 4: "PE"})
    token_df["tick_size"] = df["TickSize"].values

    return token_df


def process_compositedge_cds_csv(path):
    """
    Processes the compositedge CSV file to fit the existing database schema and performs exchange name mapping.
    """
    logger.info("Processing compositedge CDS CSV Data")
    file_path = f"{path}/NSECD.csv"

    df = pd.read_csv(file_path)
    df = drop_spreads(df)

    df = df.dropna(subset=["OptionType"])

    # Convert 'Expiry Date' column to datetime format
    df["ContractExpiration"] = pd.to_datetime(df["ContractExpiration"])

    df["StrikePrice"] = pd.to_numeric(df["StrikePrice"], errors="coerce").fillna(1.0)

    df["symbol"] = df.apply(
        lambda row: f"{row['Name']}"
        f"{row['ContractExpiration'].strftime('%d%b%y').upper()}"
        f"{'' if row['OptionType'] == 1 else (str(int(float(row['StrikePrice']))) if float(row['StrikePrice']) == int(float(row['StrikePrice'])) else str(row['StrikePrice'])) if pd.notna(row['StrikePrice']) else ''}"
        f"{'FUT' if row['OptionType'] == 1 else 'CE' if row['OptionType'] == 3 else 'PE'}",
        axis=1,
    )

    # Generate symbols based on instrument type
    # df['symbol'] = df.apply(lambda x:
    #    f"{x['Name']}{x['ContractExpiration'].strftime('%d%b%y').upper()}{'FUT' if x['OptionType']=='1' else str(int(float(x['StrikePrice'])))+('CE' if x['OptionType']=='3' else 'PE')}",
    #    axis=1
    # )
    # Remove any rows where symbol generation failed
    # df = df[df['symbol'].notna()]

    # Create token_df with the relevant columns
    token_df = df[["symbol"]].copy()
    token_df["symbol"] = df["symbol"].values
    token_df["brsymbol"] = df["Description"].values
    token_df["name"] = df["Name"].values
    token_df["exchange"] = df["ExchangeSegment"].map({"NSECD": "CDS"})
    token_df["brexchange"] = df["ExchangeSegment"]
    token_df["token"] = df["ExchangeInstrumentID"].values

    # Convert 'Expiry Date' to desired format
    token_df["expiry"] = df["ContractExpiration"].dt.strftime("%d-%b-%y").str.upper()
    token_df["strike"] = df["StrikePrice"].values
    token_df["lotsize"] = df["LotSize"].values
    token_df["instrumenttype"] = token_df["symbol"].apply(
        lambda x: "FUT" if "FUT" in x else ("PE" if "PE" in x else "CE")
    )
    # token_df['instrumenttype'] = df['OptionType'].map({
    #        1: 'FUT',
    #        872604 : 'FUT',
    #        5892 : 'FUT',
    #        3: 'CE',
    #        4: 'PE'
    #    })
    token_df["tick_size"] = df["TickSize"].values

    return token_df


def process_compositedge_bfo_csv(path):
    """
    Processes the Compositedge CSV file to fit the existing database schema and performs exchange name mapping.
    """
    logger.info("Processing Compositedge BFO CSV Data")
    file_path = f"{path}/BSEFO.csv"

    df = pd.read_csv(
        file_path, dtype={"StrikePrice": str, " PriceNumerator": str}, low_memory=False
    )
    df = drop_spreads(df)

    # Convert 'Expiry Date' column to datetime format
    df["ContractExpiration"] = pd.to_datetime(df["ContractExpiration"])

    df["StrikePrice"] = pd.to_numeric(df["StrikePrice"], errors="coerce").fillna(1.0)

    df["symbol"] = df.apply(
        lambda row: f"{row['Name']}"
        f"{row['ContractExpiration'].strftime('%d%b%y').upper()}"
        f"{'' if row['OptionType'] == 1 else (str(int(float(row['StrikePrice']))) if float(row['StrikePrice']) == int(float(row['StrikePrice'])) else str(row['StrikePrice'])) if pd.notna(row['StrikePrice']) else ''}"
        f"{'FUT' if row['OptionType'] == 1 else 'CE' if row['OptionType'] == 3 else 'PE'}",
        axis=1,
    )

    token_df = df[["symbol"]].copy()
    token_df["symbol"] = df["symbol"].values
    token_df["brsymbol"] = df["Description"].values
    token_df["name"] = df["Name"].values
    token_df["exchange"] = df["ExchangeSegment"].map({"BSEFO": "BFO"})
    token_df["brexchange"] = df["ExchangeSegment"]
    token_df["token"] = df["ExchangeInstrumentID"].values

    # Convert 'Expiry Date' to desired format
    token_df["expiry"] = df["ContractExpiration"].dt.strftime("%d-%b-%y").str.upper()
    token_df["strike"] = df["StrikePrice"].values
    token_df["lotsize"] = df["LotSize"].values
    token_df["instrumenttype"] = df["OptionType"].map({1: "FUT", 3: "CE", 4: "PE"})
    token_df["tick_size"] = df["TickSize"].values

    return token_df


def process_compositedge_mcx_csv(path):
    """
    Processes the Compositedge CSV file to fit the existing database schema and performs exchange name mapping.
    """
    logger.info("Processing Compositedge MCX CSV Data")
    file_path = f"{path}/MCXFO.csv"

    df = pd.read_csv(file_path)
    df = drop_spreads(df)

    # Drop rows where the 'Exch Seg' column has the value 'COMTDY'
    df = df[df["ContractExpiration"] != "1"]

    df["ContractExpiration"] = pd.to_datetime(df["ContractExpiration"])
    df["StrikePrice"] = pd.to_numeric(df["StrikePrice"], errors="coerce").fillna(1.0)

    df["symbol"] = df.apply(
        lambda row: f"{row['Name']}"
        f"{row['ContractExpiration'].strftime('%d%b%y').upper()}"
        f"{'' if row['OptionType'] == 1 else (str(int(float(row['StrikePrice']))) if float(row['StrikePrice']) == int(float(row['StrikePrice'])) else str(row['StrikePrice'])) if pd.notna(row['StrikePrice']) else ''}"
        f"{'FUT' if row['OptionType'] == 1 else 'CE' if row['OptionType'] == 3 else 'PE'}",
        axis=1,
    )

    # Create token_df with the relevant columns
    token_df = df[["symbol"]].copy()
    token_df["symbol"] = df["symbol"].values
    token_df["brsymbol"] = df["Description"].values
    token_df["name"] = df["Name"].values
    token_df["exchange"] = df["ExchangeSegment"].map({"MCXFO": "MCX"})
    token_df["brexchange"] = df["ExchangeSegment"]
    token_df["token"] = df["ExchangeInstrumentID"].values

    # Convert 'Expiry Date' to desired format
    token_df["expiry"] = df["ContractExpiration"].dt.strftime("%d-%b-%y").str.upper()
    token_df["strike"] = df["StrikePrice"].values
    token_df["lotsize"] = df["LotSize"].values
    token_df["instrumenttype"] = df["OptionType"].map({1: "FUT", 3: "CE", 4: "PE"})
    token_df["tick_size"] = df["TickSize"].values

    return token_df


def process_index_data(index_data):
    """
    Processes index data from API to fit the OpenAlgo database schema.
    Uses regex normalization to handle spacing variations in symbol names.

    Input format from API (index_entry format: "SYMBOL_TOKEN"):
    - brsymbol: Full format (e.g., "NIFTY 100_26004")
    - symbol: Raw symbol before mapping (e.g., "NIFTY 100")
    - exchange: NSE_INDEX or BSE_INDEX
    - token: Token value
    """
    logger.info("Processing Index Data")
    df = pd.DataFrame(index_data)
    if df.empty:
        return df

    # Normalize casing and spacing first
    df["symbol"] = df["symbol"].astype(str).str.upper().str.strip()
    df["symbol"] = df["symbol"].str.replace(r"\s+", " ", regex=True)

    # NSE index mapping (raw broker index names -> OpenAlgo symbols)
    nse_index_map = {
        "NIFTY 50": "NIFTY",
        "NIFTY BANK": "BANKNIFTY",
        "INDIA VIX": "INDIAVIX",
        "NIFTY FIN SERVICE": "FINNIFTY",
        "NIFTY MID SELECT": "MIDCPNIFTY",
        "NIFTY NEXT 50": "NIFTYNXT50",
        "HANGSENG BEES NAV": "HANGSENGBEESNAV",
        "HANGSENG BEES-NAV": "HANGSENGBEESNAV",
    }
    df["symbol"] = df["symbol"].replace(nse_index_map)

    # BSE short-code mapping (applied only to BSE_INDEX symbols)
    bse_idx_mask = df["exchange"] == "BSE_INDEX"
    df.loc[bse_idx_mask, "symbol"] = normalize_bse_index_symbols(
        df.loc[bse_idx_mask, "symbol"]
    )

    # Final cleanup: enforce no spaces/hyphens in symbols
    df["symbol"] = df["symbol"].str.replace(r"[\s\-]+", "", regex=True)

    df["name"] = df["symbol"]
    df["brexchange"] = df["exchange"]
    df["expiry"] = ""
    df["strike"] = 1.0
    df["lotsize"] = 1  # Default index lot size
    df["instrumenttype"] = "EQ"
    df["tick_size"] = 0.05

    return df


def delete_compositedge_temp_data(output_path):
    # Check each file in the directory
    for filename in os.listdir(output_path):
        # Construct the full file path
        file_path = os.path.join(output_path, filename)
        # If the file is a CSV, delete it
        if filename.endswith(".csv") and os.path.isfile(file_path):
            os.remove(file_path)
            logger.info(f"Deleted {file_path}")


def replace_symtoken_table(frames):
    """Swap the master contract in one transaction.

    The delete and the insert commit together, so any failure rolls back to the
    previous contract instead of leaving the table empty or half-filled. A row
    is a duplicate only when its (exchange, token) was already taken: NSE and
    BSE number their instruments separately, so the same token on two
    exchanges is two instruments (26135 is a BSE index and an NSE index).
    """
    records = []
    seen = set()
    for _segment, df in frames:
        for row in df.to_dict(orient="records"):
            key = (row["exchange"], str(row["token"]))
            if key in seen:
                continue
            seen.add(key)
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


def stored_index_rows():
    """The index rows now in symtoken, as records, to carry forward if the list fails."""
    rows = SymToken.query.filter(SymToken.exchange.in_(["NSE_INDEX", "BSE_INDEX"])).all()
    columns = [c.name for c in SymToken.__table__.columns if c.name != "id"]
    return pd.DataFrame([{c: getattr(r, c) for c in columns} for r in rows])


def master_contract_download():
    logger.info("Downloading Master Contract")

    output_path = "tmp/rmoney"
    try:
        # Download and process every segment before touching the stored
        # contract. A failure anywhere up to the swap leaves it unchanged.
        download_csv_compositedge_data(output_path)

        processors = [
            (process_compositedge_nse_csv, "NSE Cash"),
            (process_compositedge_bse_csv, "BSE Cash"),
            (process_compositedge_nfo_csv, "NSE F&O"),
            (process_compositedge_bfo_csv, "BSE F&O"),
        ]

        frames = []
        for processor_func, name in processors:
            try:
                token_df = processor_func(output_path)
            except Exception as e:
                raise Exception(
                    f"Could not read the RMoney {name} symbol file ({e}). "
                    "Your existing symbols were kept; try the download again."
                ) from e
            token_df = dedupe_symbols(token_df)
            if token_df.empty:
                raise Exception(
                    f"The RMoney {name} symbol file had no usable rows. "
                    "Your existing symbols were kept; try the download again."
                )
            frames.append((name, token_df))

        # The index list is a separate call: if it fails, keep yesterday's rows.
        index_data, index_failed = fetch_index_list()
        index_df = process_index_data(index_data) if index_data and not index_failed else None
        if index_df is None or index_df.empty:
            logger.warning("RMoney index list unavailable; keeping the stored index rows")
            index_df = stored_index_rows()
        else:
            index_df = dedupe_symbols(index_df)
        if not index_df.empty:
            frames.append(("Index", index_df))

        total = replace_symtoken_table(frames)
        delete_compositedge_temp_data(output_path)

        return socketio.emit(
            "master_contract_download",
            {"status": "success", "message": f"Successfully Downloaded {total} records"},
        )

    except Exception as e:
        logger.error(f"Master contract download failed: {e}")
        socketio.emit("master_contract_download", {"status": "error", "message": str(e)})
        # Raise so the shared caller records the download as failed.
        raise
    finally:
        db_session.remove()


def search_symbols(symbol, exchange):
    return SymToken.query.filter(
        SymToken.symbol.like(f"%{symbol}%"), SymToken.exchange == exchange
    ).all()
