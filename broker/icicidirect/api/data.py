"""Quotes and candles from ICICI Direct's Breeze API.

Breeze gives the best bid and offer only: there is no market depth here, and
no index quote, because the index spot codes are not verified against a live
account yet. A price the broker did not send is absent from the quote, and a
last traded price of zero or none refuses the quote rather than reporting zero.
"""

import math
from datetime import datetime, timedelta, timezone
from typing import Any

import pandas as pd

from broker.icicidirect.api.baseurl import API_V2, app_keys, signed_request, unsigned_request
from broker.icicidirect.api.errors import NO_DEPTH, BreezeError
from broker.icicidirect.api.instruments import require_supported_exchange, resolve_instrument
from broker.icicidirect.mapping import expiry
from broker.icicidirect.mapping.instrument import Instrument
from broker.icicidirect.mapping.numbers import parse_number
from broker.icicidirect.mapping.order_data import reply_rows
from utils.logging import get_logger

logger = get_logger(__name__)

IST = timezone(timedelta(hours=5, minutes=30))
CANDLE_COLUMNS = ["timestamp", "open", "high", "low", "close", "volume", "oi"]
_DATE_FORMAT = "%Y-%m-%d"
_QUOTE_UNAVAILABLE = (
    "ICICI Direct did not return a price for {symbol} right now. Try again when the market is open."
)


def _contract_fields(instrument: Instrument) -> dict[str, str]:
    """The contract fields Breeze takes with a quote or a candle request."""
    if not instrument.is_derivative:
        return {"expiry_date": "", "right": "others", "strike_price": ""}
    return {
        "expiry_date": expiry.to_breeze_iso(instrument.expiry),
        "right": instrument.right,
        "strike_price": instrument.strike_text,
    }


def _first_row(success: Any) -> dict[str, Any] | None:
    rows = reply_rows(success)
    return rows[0] if rows else None


def quote_from_row(row: dict[str, Any], symbol: str) -> dict[str, Any]:
    """Turn a Breeze quote row into OpenAlgo's quote, keeping only the prices Breeze sent."""
    ltp = parse_number(row.get("ltp"))
    if ltp is None or ltp <= 0:
        raise BreezeError(_QUOTE_UNAVAILABLE.format(symbol=symbol))
    quote: dict[str, Any] = {"ltp": ltp}
    prices = (
        ("open", "open"),
        ("high", "high"),
        ("low", "low"),
        ("prev_close", "previous_close"),
        ("bid", "best_bid_price"),
        ("ask", "best_offer_price"),
    )
    for out_key, in_key in prices:
        value = parse_number(row.get(in_key))
        if value is not None:
            quote[out_key] = value
    volume = parse_number(row.get("total_quantity_traded"))
    if volume is not None:
        quote["volume"] = int(volume)
    open_interest = parse_number(row.get("open_interest"))
    if open_interest is not None:
        quote["oi"] = int(open_interest)
    return quote


def read_quote(auth_token: str, instrument: Instrument) -> dict[str, Any]:
    """The last price and the day's prices for one contract."""
    body = {
        "stock_code": instrument.stock_code,
        "exchange_code": instrument.exchange,
        "product_type": instrument.product,
        **_contract_fields(instrument),
    }
    reply = signed_request("GET", "quotes", auth_token, body)
    row = _first_row(reply.get("Success"))
    if row is None:
        raise BreezeError(_QUOTE_UNAVAILABLE.format(symbol=instrument.symbol))
    return quote_from_row(row, instrument.symbol)


def _window(start_date: str, end_date: str) -> tuple[str, str]:
    """The request window as Breeze's ISO timestamps; a date that is not YYYY-MM-DD is refused."""
    try:
        start = datetime.strptime(str(start_date).strip(), _DATE_FORMAT).date()
        end = datetime.strptime(str(end_date).strip(), _DATE_FORMAT).date()
    except ValueError as exc:
        raise BreezeError("The date range must be given as YYYY-MM-DD.") from exc
    if end < start:
        raise BreezeError("The end date is before the start date.")
    return f"{start.isoformat()}T00:00:00.000Z", f"{end.isoformat()}T23:59:59.000Z"


def _candle_epoch(value: Any) -> int | None:
    """The epoch seconds of a candle's IST wall-clock time; None when it cannot be read."""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text.replace(" ", "T"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=IST)
    return int(moment.timestamp())


def candles_frame(success: Any) -> pd.DataFrame:
    """Breeze candles as OpenAlgo's frame; an incomplete candle is left out, never zero-filled."""
    records: list[dict[str, Any]] = []
    dropped = 0
    for row in reply_rows(success):
        stamp = _candle_epoch(row.get("datetime"))
        opened, high, low, close = (
            parse_number(row.get(key)) for key in ("open", "high", "low", "close")
        )
        if stamp is None or opened is None or high is None or low is None or close is None:
            dropped += 1
            continue
        volume = parse_number(row.get("volume"))
        # Breeze sends no open interest for cash, where zero is the true value.
        open_interest = parse_number(row.get("open_interest"))
        records.append(
            {
                "timestamp": stamp,
                "open": opened,
                "high": high,
                "low": low,
                "close": close,
                "volume": math.nan if volume is None else volume,
                "oi": 0.0 if open_interest is None else open_interest,
            }
        )
    if dropped:
        logger.warning(f"ICICI Direct returned {dropped} incomplete candles; they were left out")
    frame = pd.DataFrame.from_records(records, columns=CANDLE_COLUMNS)
    if frame.empty:
        return frame
    return frame.drop_duplicates(subset="timestamp").sort_values("timestamp").reset_index(drop=True)


class BrokerData:
    """The OpenAlgo data interface for ICICI Direct: quotes and candles."""

    # OpenAlgo interval -> Breeze historical interval. Only these four are offered.
    timeframe_map: dict[str, str] = {
        "1m": "1minute",
        "5m": "5minute",
        "30m": "30minute",
        "D": "1day",
    }

    def __init__(self, auth_token: str) -> None:
        self.auth_token = auth_token

    def get_quotes(self, symbol: str, exchange: str) -> dict[str, Any]:
        """The last price and day prices for an NSE equity or NFO contract."""
        instrument = resolve_instrument(symbol, exchange)
        return read_quote(self.auth_token, instrument)

    def get_depth(self, symbol: str, exchange: str) -> dict[str, Any]:
        """Refused: Breeze sends the best bid and offer, not a depth ladder.

        A ladder padded with empty levels would read as a thin book, so the
        request is refused with the reason instead.
        """
        raise BreezeError(NO_DEPTH)

    def get_history(
        self,
        symbol: str,
        exchange: str,
        interval: str,
        start_date: str,
        end_date: str,
    ) -> pd.DataFrame:
        """Candles for a date range, as a frame of timestamp, OHLC, volume and oi."""
        breeze_interval = self.timeframe_map.get(interval)
        if breeze_interval is None:
            raise BreezeError(
                f"ICICI Direct does not give {interval} candles through OpenAlgo. "
                "Choose 1 minute, 5 minutes, 30 minutes or daily."
            )
        require_supported_exchange(exchange)
        start, end = _window(start_date, end_date)
        instrument = resolve_instrument(symbol, exchange)
        params = {
            "interval": breeze_interval,
            "from_date": start,
            "to_date": end,
            "stock_code": instrument.stock_code,
            "exch_code": instrument.exchange,
            "product_type": instrument.product,
            **_contract_fields(instrument),
        }
        headers = {
            "Content-Type": "application/json",
            "X-SessionToken": self.auth_token,
            "apikey": app_keys()[0],
        }
        reply = unsigned_request("GET", API_V2 + "historicalcharts", headers, params=params)
        return candles_frame(reply.get("Success"))
