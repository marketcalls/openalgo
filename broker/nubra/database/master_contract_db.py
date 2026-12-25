#database/master_contract_db.py

import os
from datetime import datetime

import pandas as pd
from sqlalchemy import Column, Float, Index, Integer, Sequence, String
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import scoped_session, sessionmaker

from broker.nubra.api.baseurl import INDEX_MASTER_PATH, get_nubra_headers, get_url
from database.auth_db import Auth, get_auth_token
from database.engine_factory import create_db_engine
from extensions import socketio
from utils.httpx_client import get_httpx_client
from utils.logging import get_logger

logger = get_logger(__name__)


DATABASE_URL = os.getenv('DATABASE_URL')

engine = create_db_engine(DATABASE_URL)
db_session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
Base = declarative_base()
Base.query = db_session.query_property()

class SymToken(Base):
    __tablename__ = 'symtoken'
    id = Column(Integer, Sequence('symtoken_id_seq'), primary_key=True)
    symbol = Column(String, nullable=False, index=True)
    brsymbol = Column(String, nullable=False, index=True)
    name = Column(String)
    exchange = Column(String, index=True)
    brexchange = Column(String, index=True)
    token = Column(String, index=True)
    expiry = Column(String)
    strike = Column(Float)
    lotsize = Column(Integer)
    instrumenttype = Column(String)
    tick_size = Column(Float)

    __table_args__ = (Index('idx_symbol_exchange', 'symbol', 'exchange'),)

def init_db():
    logger.info("Initializing Master Contract DB")
    Base.metadata.create_all(bind=engine)

def replace_symtoken_table(df):
    """Swap the master contract in one transaction.

    The delete and the insert commit together, so any failure rolls back to the
    previous contract instead of leaving the table empty or half-filled. When one
    contract is listed twice under the same (symbol, exchange) the newest listing
    (highest token, compared as a string) is kept.
    """
    logger.info("Replacing symtoken table")
    df = df.assign(_tok=df['token'].astype(str))
    # The table is read back in insertion order (the symbol search has no
    # ranking), so the file's order is restored after the duplicates are removed.
    df = (
        df.sort_values('_tok', kind='stable')
        .drop_duplicates(subset=['symbol', 'exchange'], keep='last')
        .sort_index()
    )
    records = df.drop(columns=['_tok']).to_dict(orient='records')

    try:
        SymToken.query.delete()
        db_session.bulk_insert_mappings(SymToken, records)
        db_session.commit()
        logger.info(f"Replaced symtoken table with {len(records)} records")
    except Exception:
        db_session.rollback()
        raise


def download_nubra_instruments(output_path):
    """
    Downloads instrument data from Nubra API for NSE, BSE and MCX exchanges.
    """
    date = datetime.now().strftime('%Y-%m-%d')

    # Get the logged-in username for nubra broker from database
    auth_obj = Auth.query.filter_by(broker='nubra', is_revoked=False).first()
    if not auth_obj:
        raise Exception("No active Nubra session found. Please login first.")

    login_username = auth_obj.name
    auth_token = get_auth_token(login_username)

    if not auth_token:
        raise Exception(f"No valid auth token found for user '{login_username}'. Please login first.")

    headers = get_nubra_headers(auth_token, with_json=False)

    # Shared pooled HTTP/2 client. The per-exchange refdata payload is large
    # (NSE alone is ~75k instruments), so give it a longer explicit timeout than
    # an ordinary API call rather than inheriting the client default.
    client = get_httpx_client()

    all_data = []

    # Every exchange is needed: a refresh that went ahead with one missing
    # replaced the table without it, so that exchange's symbols vanished while
    # the status page said success.
    for exchange in ['NSE', 'BSE', 'MCX']:
        url = get_url(f'/refdata/refdata/{date}?exchange={exchange}')
        logger.info(f"Downloading Nubra instruments for {exchange}")

        response = client.get(url, headers=headers, timeout=120)

        if response.status_code != 200:
            logger.error(f"{exchange} failed: {response.text}")
            raise Exception(f"Nubra {exchange} instrument download failed with status {response.status_code}")

        rows = response.json().get('refdata') or []
        if not rows:
            raise Exception(f"Nubra {exchange} instrument file is empty")
        all_data.extend(rows)

    if not all_data:
        raise Exception("No Nubra instruments downloaded")

    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    pd.DataFrame(all_data).to_json(output_path, orient='records')
    logger.info(f"Download complete with {len(all_data)} instruments")


def process_nubra_json(path):
    """
    Processes the Nubra JSON file to fit the existing database schema
    and converts it into OpenAlgo master contract format.

    Rules:
    - NSE + non-STOCK  -> exchange = NFO, brexchange = NSE
    - BSE + non-STOCK  -> exchange = BFO, brexchange = BSE
    - MCX (commodity FUT/OPT) -> exchange stays MCX, brexchange = MCX
    - STOCK instruments keep their original exchange
    - Expiry column remains in DB as DD-MMM-YY
    - Symbol format follows OpenAlgo F&O spec:
        FUT : [BASE][DDMMMYY]FUT       e.g. CRUDEOILM20MAY24FUT (MCX)
        OPT : [BASE][DDMMMYY][STRIKE][CE/PE]  e.g. CRUDEOIL17APR246750CE (MCX)

    Note: strike_price and tick_size are scaled by /100 (paise) uniformly across
    NSE/BSE/MCX per Nubra's unified refdata schema. Verify MCX strike/tick
    scaling against a live MCX master download (commodity scaling can differ).
    """

    df = pd.read_json(path)

    # Basic field mappings
    # IMPORTANT: Use ref_id as token because Nubra's order API uses ref_id, not exchange token
    df['token'] = df['ref_id'].astype(str)  # ref_id is what Nubra order API needs
    df['lotsize'] = df['lot_size']
    df['tick_size'] = pd.to_numeric(df['tick_size'], errors='coerce') / 100
    df['name'] = df['asset']
    df['brsymbol'] = df['stock_name']

    # Preserve broker exchange
    df['brexchange'] = df['exchange']

    # OpenAlgo exchange mapping
    df['exchange'] = df.apply(
        lambda r: (
            'NFO' if (r['exchange'] == 'NSE' and r['derivative_type'] != 'STOCK')
            else 'BFO' if (r['exchange'] == 'BSE' and r['derivative_type'] != 'STOCK')
            else r['exchange']
        ),
        axis=1
    )

    # Instrument type mapping
    df['instrumenttype'] = None
    df.loc[df['derivative_type'] == 'FUT', 'instrumenttype'] = 'FUT'
    df.loc[df['option_type'] == 'CE', 'instrumenttype'] = 'CE'
    df.loc[df['option_type'] == 'PE', 'instrumenttype'] = 'PE'
    df.loc[df['derivative_type'] == 'STOCK', 'instrumenttype'] = 'EQ'

    # A row that is none of EQ/FUT/CE/PE carries '' rather than NULL.
    df['instrumenttype'] = df['instrumenttype'].fillna('')

    # Default symbol = broker symbol (cash). Only the -EQ series suffix is
    # stripped; brsymbol keeps the broker's full tradingsymbol for orders.
    df['symbol'] = df['brsymbol']
    eq_mask = df['instrumenttype'] == 'EQ'
    stripped = df['symbol'].str.replace(r'-EQ$', '', regex=True)
    # Never create a duplicate: keep the suffix where the bare name is already
    # a symbol on that exchange.
    bare = df.loc[eq_mask & (df['symbol'] == stripped)]
    bare_taken = set(zip(bare['symbol'], bare['exchange'], strict=True))
    clash = pd.Series(
        [(sym, exch) in bare_taken for sym, exch in zip(stripped, df['exchange'], strict=True)],
        index=df.index,
    )
    strip_mask = eq_mask & (stripped != df['symbol']) & ~clash & (stripped != '')
    df.loc[strip_mask, 'symbol'] = stripped[strip_mask]

    # name is never blank: fall back to the tradingsymbol.
    df['name'] = df['name'].where(df['name'].fillna('').astype(str).str.strip() != '', df['symbol'])

    # ---- Expiry Handling (keep DB format as DD-MMM-YY) ----
    expiry_series = df.get('expiry')

    expiry_dt = pd.to_datetime(
        expiry_series.fillna(0).astype('Int64').astype(str),
        format='%Y%m%d',
        errors='coerce'
    )

    # Apply expiry only for derivatives (FUT / CE / PE)
    df['expiry'] = None
    fo_mask = df['instrumenttype'].isin(['FUT', 'CE', 'PE'])
    df.loc[fo_mask, 'expiry'] = (
        expiry_dt[fo_mask]
        .dt.strftime('%d-%b-%y')   # keep DB format
        .str.upper()
    )

    # Strike price (options)
    df['strike'] = df.get('strike_price', 0).fillna(0).astype(float) / 100

    # ---------------- Symbol Construction (OpenAlgo format) ----------------

    valid_expiry = df['expiry'].notna()

    # Convert expiry for symbol: DD-MMM-YY -> DDMMMYY
    sym_expiry = df['expiry'].str.replace('-', '', regex=False)

    # Futures: BASE + DDMMMYY + FUT
    fut_mask = (df['instrumenttype'] == 'FUT') & valid_expiry
    df.loc[fut_mask, 'symbol'] = (
        df.loc[fut_mask, 'asset']
        + sym_expiry[fut_mask]
        + 'FUT'
    )

    # Options: BASE + DDMMMYY + STRIKE + CE/PE
    opt_mask = df['instrumenttype'].isin(['CE', 'PE']) & valid_expiry
    df.loc[opt_mask, 'symbol'] = (
        df.loc[opt_mask, 'asset']
        + sym_expiry[opt_mask]
        + df.loc[opt_mask, 'strike'].astype(str).str.replace(r'\.0$', '', regex=True)
        + df.loc[opt_mask, 'instrumenttype']
    )

    return df[[
        'symbol',
        'brsymbol',
        'name',
        'exchange',
        'brexchange',
        'token',
        'expiry',
        'strike',
        'lotsize',
        'instrumenttype',
        'tick_size',
    ]]


def download_nubra_indexes(output_path):
    """
    Downloads index data from Nubra public API (no authentication required).
    Path: /public/indexes?format=csv
    """
    url = get_url(INDEX_MASTER_PATH)
    logger.info("Downloading Nubra index data")

    response = get_httpx_client().get(url, timeout=30)

    if response.status_code != 200:
        logger.error(f"Failed to download index data: {response.text}")
        raise Exception(f"Index data download failed with status {response.status_code}")

    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(output_path, 'wb') as f:
        f.write(response.content)

    logger.info("Index data download complete")


def process_nubra_indexes(path):
    """
    Processes the Nubra index CSV file to fit the OpenAlgo database schema.
    
    CSV Structure from Nubra API:
    - EXCHANGE: NSE or BSE
    - INDEX_SYMBOL: Index symbol from Nubra (e.g., NIFTY, Nifty 50, etc.)
    - ZANSKAR_INDEX_SYMBOL: Zanskar's internal symbol (preserved as brsymbol)
    - INDEX_NAME: Full index name (e.g., "Nifty 50", "Nifty Bank")
    
    Output format follows OpenAlgo convention:
    - exchange = NSE_INDEX or BSE_INDEX
    - brexchange = NSE or BSE (original exchange)
    - instrumenttype = 'EQ' (indices are told apart by the exchange)
    - symbol = Standardized OpenAlgo format (NIFTY, BANKNIFTY, SENSEX, etc.)
    - brsymbol = ZANSKAR_INDEX_SYMBOL (original broker symbol)
    - token = INDEX_SYMBOL (the name Market Data V2 takes)
    
    Common NSE Index Symbols: NIFTY, NIFTYNXT50, FINNIFTY, BANKNIFTY, MIDCPNIFTY, INDIAVIX
    Common BSE Index Symbols: SENSEX, BANKEX, SENSEX50
    """
    df = pd.read_csv(path)

    # Map CSV columns to OpenAlgo database schema
    df = df.rename(columns={
        'EXCHANGE': 'brexchange',
        'INDEX_SYMBOL': 'symbol',
        'ZANSKAR_INDEX_SYMBOL': 'brsymbol',
        'INDEX_NAME': 'name'
    })

    # Market Data V2 knows an index by INDEX_SYMBOL only, so it is kept as the
    # token before the symbol is renamed to OpenAlgo's.
    df['token'] = df['symbol'].astype(str)

    # Map to OpenAlgo index exchange format
    # NSE indexes → NSE_INDEX, BSE indexes → BSE_INDEX
    df['exchange'] = df['brexchange'].apply(
        lambda x: (
            'NSE_INDEX' if x == 'NSE'
            else 'BSE_INDEX' if x == 'BSE'
            else x + '_INDEX'
        )
    )

    # Common Index Symbol Formats - map Nubra INDEX_SYMBOL to OpenAlgo standard
    # Reference: OpenAlgo symbols.md
    nubra_to_openalgo_index = {
        # ---- NSE Indexes ----
        'INDIA_VIX': 'INDIAVIX',
        'NIFTYALPHA': 'NIFTYALPHA50',
        'NIFTYCDTY': 'NIFTYCOMMODITIES',
        'NIFTYCONSUMP': 'NIFTYCONSUMPTION',
        'NIFTYDIVOPPT': 'NIFTYDIVOPPS50',
        'NIFTYGSCOMP': 'NIFTYGSCOMPSITE',
        'NIFTYINFRAST': 'NIFTYINFRA',
        'LIX15MIDCAP': 'NIFTYMIDLIQ15',
        'NIFTYMIDCAP': 'NIFTYMIDCAP100',
        'NIFTYSMALL': 'NIFTYSMLCAP100',
        'NIFTYSMALLCAP250': 'NIFTYSMLCAP250',
        'NIFTYSMALLCAP50': 'NIFTYSMLCAP50',
        'NIFTYMIDSMALL400': 'NIFTYMIDSML400',
        'NIFTYEQWGT': 'NIFTY50EQLWGT',
        'NIFTY100WEIGHT': 'NIFTY100EQLWGT',
        'LIQ15': 'NIFTY100LIQ15',
        'NIFTYLOWVOL': 'NIFTY100LOWVOL30',
        'NSEQ30': 'NIFTY100QUALTY30',
        'NIFTY200QLTY30': 'NIFTY200QUALTY30',
        'NIFTYPR1X': 'NIFTY50PR1XINV',
        'NIFTYPR2X': 'NIFTY50PR2XLEV',
        'NIFTYTR1X': 'NIFTY50TR1XINV',
        'NIFTYTR2X': 'NIFTY50TR2XLEV',
        'NIFTYV20': 'NIFTY50VALUE20',
        'NIFTY10YRBMGSEC': 'NIFTYGS10YR',
        'NIFTY10YRBMSECCP': 'NIFTYGS10YRCLN',
        'NIFTY11-15YRGSEC': 'NIFTYGS1115YR',
        'NIFTY15YRABOVEGSEC': 'NIFTYGS15YRPLUS',
        'NIFTY4-8YRGESC': 'NIFTYGS48YR',
        'NIFTY8-13YRGSEC': 'NIFTYGS813YR',
        'NIFTYSERVICE': 'NIFTYSERVSECTOR',
        'NIFTYPTBNK': 'NIFTYPVTBANK',
        'NIFTY50DIVPOINT': 'NIFTY50DIVPOINT',
        # ---- BSE Indexes ----
        'SNXT50': 'BSESENSEXNEXT50',
        'MID150': 'BSE150MIDCAPINDEX',
        'LMI250': 'BSE250LARGEMIDCAPINDEX',
        'MSL400': 'BSE400MIDSMALLCAPINDEX',
        'AUTO': 'BSEAUTO',
        'BSECG': 'BSECAPITALGOODS',
        'BSECD': 'BSECONSUMERDURABLES',
        'CPSE': 'BSECPSE',
        'DOL100': 'BSEDOLLEX100',
        'DOL200': 'BSEDOLLEX200',
        'DOL30': 'BSEDOLLEX30',
        'ENERGY': 'BSEENERGY',
        'BSEFMC': 'BSEFASTMOVINGCONSUMERGOODS',
        'FINSER': 'BSEFINANCIALSERVICES',
        'BSEHC': 'BSEHEALTHCARE',
        'INDSTR': 'BSEINDUSTRIALS',
        'BSEIT': 'BSEINFORMATIONTECHNOLOGY',
        'BSEIPO': 'BSEIPO',
        'LRGCAP': 'BSELARGECAP',
        'METAL': 'BSEMETAL',
        'MIDCAP': 'BSEMIDCAP',
        'MIDSEL': 'BSEMIDCAPSELECTINDEX',
        'OILGAS': 'BSEOIL&GAS',
        'POWER': 'BSEPOWER',
        'BSEPSU': 'BSEPSU',
        'REALTY': 'BSEREALTY',
        'SMLCAP': 'BSESMALLCAP',
        'SMLSEL': 'BSESMALLCAPSELECTINDEX',
        'SMEIPO': 'BSESMEIPO',
        'TECK': 'BSETECK',
        'TELCOM': 'BSETELECOM',
    }
    df['symbol'] = df['symbol'].replace(nubra_to_openalgo_index)

    # Index-specific fields. Indices use EQ; the NSE_INDEX / BSE_INDEX exchange
    # is what marks them as indices.
    df['instrumenttype'] = 'EQ'
    df['expiry'] = None
    df['strike'] = 0.0
    df['lotsize'] = 0
    df['tick_size'] = 0.05  # Default tick size for indexes

    return df[[
        'symbol',
        'brsymbol',
        'name',
        'exchange',
        'brexchange',
        'token',
        'expiry',
        'strike',
        'lotsize',
        'instrumenttype',
        'tick_size',
    ]]


def delete_nubra_temp_data(output_path):
    try:
        if os.path.exists(output_path):
            os.remove(output_path)
            logger.info(f"The temporary file {output_path} has been deleted.")
        else:
            logger.info(f"The temporary file {output_path} does not exist.")
    except Exception as e:
        logger.error(f"An error occurred while deleting the file: {e}")


# Segments the plugin serves that must come out of a refresh with rows. BFO is
# left out: Nubra may list no BSE derivatives on a given day.
REQUIRED_EXCHANGES = ("NSE", "NFO", "BSE", "MCX", "NSE_INDEX", "BSE_INDEX")


def check_required_exchanges(df):
    """Raise when a known segment parsed to zero rows.

    Without this a file that arrives non-empty but yields nothing for one
    segment replaces the table without it and the refresh reports success.
    """
    counts = df['exchange'].value_counts()
    missing = [exch for exch in REQUIRED_EXCHANGES if counts.get(exch, 0) == 0]
    if missing:
        raise Exception(
            f"The Nubra symbol files had no usable rows for {', '.join(missing)}. "
            "Your existing symbols were kept; try the download again."
        )


def master_contract_download():
    logger.info("Downloading Master Contract")
    instruments_path = 'tmp/nubra_instruments.json'
    indexes_path = 'tmp/nubra_indexes.csv'

    try:
        # Download and process instrument data
        download_nubra_instruments(instruments_path)
        instruments_df = process_nubra_json(instruments_path)
        delete_nubra_temp_data(instruments_path)

        # Download and process index data
        download_nubra_indexes(indexes_path)
        indexes_df = process_nubra_indexes(indexes_path)
        delete_nubra_temp_data(indexes_path)

        # Indices go first, shortest symbol first. The symbol search returns
        # rows in table order, so this is what puts NIFTY and SENSEX at the top
        # of a search for "nifty" or "sensex" instead of after every stock.
        indexes_df = indexes_df.assign(_len=indexes_df['symbol'].str.len())
        indexes_df = indexes_df.sort_values(['_len', 'symbol'], kind='stable').drop(columns=['_len'])
        combined_df = pd.concat([indexes_df, instruments_df], ignore_index=True)

        check_required_exchanges(combined_df)
        replace_symtoken_table(combined_df)

        return socketio.emit('master_contract_download', {'status': 'success', 'message': 'Successfully Downloaded'})

    except Exception as e:
        logger.exception("Nubra master contract download failed")
        socketio.emit('master_contract_download', {'status': 'error', 'message': str(e)})
        # Re-raise: the shared caller records success unless the download raises.
        raise
    finally:
        db_session.remove()


def search_symbols(symbol, exchange):
    return SymToken.query.filter(SymToken.symbol.like(f'%{symbol}%'), SymToken.exchange == exchange).all()
