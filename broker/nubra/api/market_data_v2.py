"""Quotes, depth and open interest from Nubra's Market Data V2 REST API.

One quotes call answers up to 500 instruments and indices, during the session
and after it. It carries no open interest, so that is read separately: from the
option chain for options, and from the daily candle for futures.

Nubra leaves out a field whose value is zero, so a missing key in an answered
item reads as 0. An item it does not know is reported as an error instead.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial
from typing import Any
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

from broker.nubra.api.baseurl import NubraSessionExpired
from database.token_db import get_symbol_info, get_token
from utils.logging import get_logger
from utils.thread_safe_cache import LockedTTLCache

logger = get_logger(__name__)

#: Sends one POST to Nubra (endpoint, body) and returns the decoded answer.
Post = Callable[[str, dict[str, Any]], dict[str, Any]]

QUOTES_ENDPOINT = "/marketdata/v2/entity/quotes"
OPTION_CHAIN_ENDPOINT = "/marketdata/v2/entity/optionchain"
TIMESERIES_ENDPOINT = "/marketdata/v2/charts/timeseries"

QUOTES_MAX_ENTRIES = 500
TIMESERIES_MAX_ENTRIES = 10
DEPTH_LEVELS = 5

#: Days of daily candles read for a future's open interest, enough to reach the
#: last session over a run of holidays.
OPEN_INTEREST_LOOKBACK_DAYS = 10

#: Futures open interest counts towards Nubra's 60 history requests a minute,
#: which the charts need. Holding it briefly keeps polled quotes from using them.
_open_interest: LockedTTLCache = LockedTTLCache(maxsize=20_000, ttl=30.0)

_IST = ZoneInfo("Asia/Kolkata")


class NubraMarketDataError(Exception):
    """Nubra answered a market data request with an error."""


class NubraRequestRefused(NubraMarketDataError):
    """Nubra refused a request as invalid (HTTP 400); sending it again cannot help."""


@dataclass(frozen=True)
class Instrument:
    """One symbol to quote, with the names or number Nubra may know it by."""

    symbol: str
    exchange: str
    ref_id: int | None
    tickers: tuple[str, ...] = ()

    @property
    def nubra_exchange(self) -> str:
        """The exchange of an index as Nubra writes it, NSE for NSE_INDEX."""
        return self.exchange.removesuffix("_INDEX")

    @property
    def index_type(self) -> str:
        """The asset type Nubra files an index under."""
        return "COM_INDEX" if self.nubra_exchange == "MCX" else "INDEX"

    @property
    def entries(self) -> int:
        """How many of a request's entries this symbol takes."""
        return len(self.tickers) or 1


def resolve(symbol: str, exchange: str) -> Instrument | None:
    """Find what to ask Nubra for, or None when the symbol is not in the master contract."""
    token = get_token(symbol, exchange)
    if not token:
        return None
    if exchange.endswith("_INDEX"):
        # The token is Nubra's index symbol. A symbol table downloaded by an
        # earlier version holds another name there, which V2 knows for some
        # indices only, so the OpenAlgo symbol is asked for as well.
        return Instrument(symbol, exchange, None, tuple(dict.fromkeys((str(token), symbol))))
    if not str(token).isdigit():
        return None
    return Instrument(symbol, exchange, int(token))


def checked(response: dict[str, Any]) -> dict[str, Any]:
    """Return the answer, or raise when Nubra refused the whole request."""
    if response.get("error"):
        raise NubraMarketDataError(f"Nubra did not answer the request: {response['error']}")
    return response


def _batches(instruments: Iterable[Instrument]) -> list[list[Instrument]]:
    """Split instruments so that no request holds more entries than Nubra accepts."""
    batches: list[list[Instrument]] = []
    room = 0
    for instrument in instruments:
        if instrument.entries > room:
            batches.append([])
            room = QUOTES_MAX_ENTRIES
        batches[-1].append(instrument)
        room -= instrument.entries
    return batches


def read_items(
    post: Post, instruments: list[Instrument], levels: int
) -> dict[Instrument, dict[str, Any]]:
    """Read the raw V2 quote of each instrument; one Nubra does not know is absent."""
    found: dict[Instrument, dict[str, Any]] = {}
    for batch in _batches(dict.fromkeys(instruments)):
        body = {
            "refIds": [i.ref_id for i in batch if i.ref_id is not None],
            "tickers": [
                {
                    "ticker": ticker,
                    "exchange": i.nubra_exchange,
                    "assetType": i.index_type,
                }
                for i in batch
                for ticker in i.tickers
            ],
        }
        try:
            response = checked(post(f"{QUOTES_ENDPOINT}?levels={levels}&dayCandle=true", body))
        except NubraRequestRefused as refusal:
            # Nubra refuses a well-formed quotes request only when it knows none
            # of the entries, so each of them is reported as unknown.
            logger.warning(f"Nubra quotes: {refusal}")
            continue
        by_ref: dict[int, dict[str, Any]] = {}
        by_ticker: dict[tuple[str, str], dict[str, Any]] = {}
        for item in response.get("quotes") or []:
            if item.get("invalid"):
                continue
            if item.get("refId"):
                by_ref[int(item["refId"])] = item
            else:
                by_ticker[(item.get("ticker", ""), item.get("exchange", ""))] = item
        for i in batch:
            if i.ref_id is not None:
                answer = by_ref.get(i.ref_id)
            else:
                names = ((ticker, i.nubra_exchange) for ticker in i.tickers)
                answer = next((by_ticker[n] for n in names if n in by_ticker), None)
            if answer is not None:
                found[i] = answer
    return found


def read_open_interest(
    post: Post, items: dict[Instrument, dict[str, Any]]
) -> dict[Instrument, int]:
    """Read the open interest of every future and option among the quoted items.

    A failed read is logged and leaves its contracts out: their prices are good
    and are not refused because of it.
    """
    contracts = [i for i, item in items.items() if str(item.get("assetType", "")).endswith("_FO")]
    known: dict[int, int] = {}
    chains: dict[str, None] = {}
    futures: list[int] = []
    for i in contracts:
        if i.ref_id is None:
            continue
        held = _open_interest.get(i.ref_id)
        if held is not None:
            known[i.ref_id] = held
            continue
        info = get_symbol_info(i.symbol, i.exchange)
        if info and info.instrumenttype in ("CE", "PE") and info.name and info.expiry:
            chains[_chain_endpoint(info.name, info.expiry, items[i])] = None
        else:
            futures.append(i.ref_id)

    reads = [partial(_chain_open_interest, post, endpoint) for endpoint in chains]
    reads += [
        partial(_candle_open_interest, post, futures[at : at + TIMESERIES_MAX_ENTRIES])
        for at in range(0, len(futures), TIMESERIES_MAX_ENTRIES)
    ]
    for read in reads:
        try:
            fresh = read()
        except NubraSessionExpired:
            raise
        except Exception:
            logger.exception("Nubra open interest could not be read")
            continue
        known.update(fresh)
        for ref_id, value in fresh.items():
            _open_interest[ref_id] = value
    return {i: known[i.ref_id] for i in contracts if i.ref_id in known}


def _chain_endpoint(name: str, expiry: str, item: dict[str, Any]) -> str:
    """The option chain request that holds a quoted option."""
    query = urlencode(
        {
            "exchange": item["exchange"],
            "assetType": item["assetType"],
            "expiry": datetime.strptime(expiry, "%d-%b-%y").strftime("%Y%m%d"),
        }
    )
    return f"{OPTION_CHAIN_ENDPOINT}/{quote(name, safe='')}?{query}"


def _chain_open_interest(post: Post, endpoint: str) -> dict[int, int]:
    """Open interest of every option of one expiry, by refId."""
    chain = checked(post(endpoint, {"strikeFields": ["openInterest"]}))
    legs = (row.get(side) for row in chain.get("strikes") or [] for side in ("CE", "PE"))
    return {int(leg["refId"]): int(leg.get("openInterest") or 0) for leg in legs if leg}


def _candle_open_interest(post: Post, ref_ids: list[int]) -> dict[int, int]:
    """Latest open interest of up to ten contracts, by refId, from their daily candles."""
    now = datetime.now(_IST)
    body = {
        "refIds": ref_ids,
        "resolution": "1d",
        "fields": ["openInterest"],
        "startTime": (now - timedelta(days=OPEN_INTEREST_LOOKBACK_DAYS)).isoformat(
            timespec="seconds"
        ),
        "endTime": (now + timedelta(days=1)).isoformat(timespec="seconds"),
    }
    latest: dict[int, int] = {}
    for series in checked(post(TIMESERIES_ENDPOINT, body)).get("series") or []:
        values = [row[1] for row in series.get("values") or [] if row[1] is not None]
        if series.get("refId") and values:
            latest[int(series["refId"])] = int(values[-1])
    return latest


def _rupees(paise: float | None) -> float:
    """Nubra's prices are whole paise, and a price that is absent is zero."""
    return float(paise or 0) / 100


def _day(item: dict[str, Any]) -> dict[str, Any]:
    """The fields a quote and a depth answer share, in OpenAlgo's format."""
    candle = item.get("dayCandle") or {}
    return {
        "open": _rupees(candle.get("openPrice")),
        "high": _rupees(candle.get("highPrice")),
        "low": _rupees(candle.get("lowPrice")),
        "ltp": _rupees(item.get("lastTradedPrice")),
        "prev_close": _rupees(item.get("prevClosePrice")),
        "volume": int(candle.get("bucketVolumeQuantity") or 0),
    }


def _book_side(levels: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """One side of the book, padded with empty levels to the five OpenAlgo shows."""
    side = [
        {"price": _rupees(level.get("price")), "quantity": int(level.get("quantity") or 0)}
        for level in (levels or [])[:DEPTH_LEVELS]
    ]
    return side + [{"price": 0, "quantity": 0} for _ in range(DEPTH_LEVELS - len(side))]


def to_quote(item: dict[str, Any], open_interest: int) -> dict[str, Any]:
    """Convert a V2 quote read with at least one book level to an OpenAlgo quote."""
    return {
        "bid": _book_side(item.get("bids"))[0]["price"],
        "ask": _book_side(item.get("asks"))[0]["price"],
        **_day(item),
        "oi": open_interest,
    }


def to_depth(item: dict[str, Any], open_interest: int) -> dict[str, Any]:
    """Convert a V2 quote read with five book levels to an OpenAlgo depth answer."""
    return {
        "bids": _book_side(item.get("bids")),
        "asks": _book_side(item.get("asks")),
        **_day(item),
        "ltq": int(item.get("lastTradedQuantity") or 0),
        "oi": open_interest,
        "totalbuyqty": int(item.get("totalBuyQuantity") or 0),
        "totalsellqty": int(item.get("totalSellQuantity") or 0),
    }
