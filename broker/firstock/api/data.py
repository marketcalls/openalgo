import json
import os
import time
from datetime import date

import pandas as pd

from broker.firstock.api.candle_history import Contract, INTERVALS, fetch_candles
from broker.firstock.api.seconds_history import SECONDS_INTERVALS, fetch_seconds_history
from database.token_db import get_br_symbol, get_symbol_info
from utils.httpx_client import get_httpx_client
from utils.logging import get_logger

logger = get_logger(__name__)


def map_firstock_exchange(exchange: str) -> str:
    """Map OpenAlgo index exchanges to the exchange code Firstock expects.

    Firstock has no separate index exchange segment: NSE indices (e.g. NIFTY)
    are quoted under "NSE" and BSE indices (e.g. SENSEX) under "BSE".
    """
    if exchange == "NSE_INDEX":
        return "NSE"
    if exchange == "BSE_INDEX":
        return "BSE"
    return exchange


def get_api_response(endpoint, auth, method="POST", payload=None, custom_timeout=None):
    """
    Common function to make API calls to Firstock using shared httpx client with connection pooling
    """
    try:
        api_key = os.getenv("BROKER_API_KEY")
        if not api_key:
            raise Exception("BROKER_API_KEY not found in environment variables")

        api_key = api_key[:-4]  # Firstock specific requirement

        if payload is None:
            data = {"userId": api_key}
        else:
            data = payload
            data["userId"] = api_key

        # Debug print
        logger.debug(f"Endpoint: {endpoint}")
        safe_data = {k: v for k, v in data.items() if k != "jKey"}
        logger.debug(f"Payload: {json.dumps(safe_data, indent=2)}")

        headers = {"Content-Type": "application/json", "Accept": "application/json"}

        # Use the full endpoint path as provided
        url = f"https://api.firstock.in/V1{endpoint}"

        # For historical data endpoints, use a dedicated client with much longer timeout
        # This bypasses the shared client's 30-second timeout which causes ReadTimeout errors
        if endpoint == "/timePriceSeries" or custom_timeout:
            import httpx

            # Use a dedicated client with very long timeout for historical data
            timeout_value = custom_timeout or 600  # 10 minutes timeout for historical data
            # Create a dedicated client with proper connection limits and long timeout
            with httpx.Client(
                timeout=httpx.Timeout(
                    timeout_value, connect=30.0
                ),  # Long read timeout, normal connect timeout
                limits=httpx.Limits(max_keepalive_connections=10, max_connections=20),
                http1=True,  # Use HTTP/1.1 for better compatibility
                http2=False,
            ) as temp_client:
                response = temp_client.request(method, url, json=data, headers=headers)
        else:
            # Get the shared httpx client with connection pooling for regular requests
            client = get_httpx_client()
            response = client.request(method, url, json=data, headers=headers)

        # Add status attribute for compatibility
        response.status = response.status_code

        # Debug print
        response_text = response.text
        logger.debug(f"Raw Response: {response_text}")

        if not response_text:
            return {"status": "error", "message": "Empty response from server"}

        # Handle rate limit response (plain text, not JSON) - auto retry after delay
        if "rate limit" in response_text.lower():
            logger.warning("Firstock API rate limit exceeded - retrying after 1 second")
            time.sleep(1)
            # Retry the request
            if endpoint == "/timePriceSeries" or custom_timeout:
                with httpx.Client(
                    timeout=httpx.Timeout(custom_timeout or 600, connect=30.0),
                    limits=httpx.Limits(max_keepalive_connections=10, max_connections=20),
                    http1=True,
                    http2=False,
                ) as temp_client:
                    response = temp_client.request(method, url, json=data, headers=headers)
            else:
                response = client.request(method, url, json=data, headers=headers)
            response_text = response.text
            logger.debug(f"Retry Response: {response_text}")
            if not response_text:
                return {"status": "error", "message": "Empty response from server after retry"}
            if "rate limit" in response_text.lower():
                return {
                    "status": "error",
                    "message": "Rate limit exceeded. Please wait and try again.",
                }

        response_data = response.json()
        logger.debug(f"Response: {json.dumps(response_data, indent=2)}")

        return response_data

    except Exception as e:
        if "timeout" in str(e).lower():
            logger.error("Request timeout while calling Firstock API")
            raise Exception("Request timeout - please try again with smaller date range")
        elif "connection" in str(e).lower():
            logger.error("Connection error while calling Firstock API")
            raise Exception("Connection error - please check your internet connection")
        else:
            logger.exception(f"API Error: {e}")
            raise


class BrokerData:
    def __init__(self, auth_token):
        """Initialize Firstock data handler with authentication token"""
        self.auth_token = auth_token
        # Map common timeframe format to Firstock resolutions
        self.timeframe_map = {
            # Firstock also has 3s, which OpenAlgo has no interval for
            **{interval: code for interval, (code, _) in SECONDS_INTERVALS.items()},
            **{interval: code for interval, (code, _, _) in INTERVALS.items()},
        }

    def _format_quote_data(self, quote_item: dict) -> dict:
        """
        Format raw quote data from Firstock API into standardized format.
        Shared by both get_quotes and get_multiquotes.

        Args:
            quote_item: Raw quote data from Firstock API
        Returns:
            dict: Formatted quote data
        """
        return {
            "bid": float(quote_item.get("bestBuyPrice1", 0)),
            "ask": float(quote_item.get("bestSellPrice1", 0)),
            "open": float(quote_item.get("dayOpenPrice", 0)),
            "high": float(quote_item.get("dayHighPrice", 0)),
            "low": float(quote_item.get("dayLowPrice", 0)),
            "ltp": float(quote_item.get("lastTradedPrice", 0)),
            "prev_close": float(quote_item.get("dayClosePrice", 0)),
            "volume": int(float(quote_item.get("volume", 0))),
            "oi": int(float(quote_item.get("openInterest", 0))),
        }

    def get_quotes(self, symbol: str, exchange: str) -> dict:
        """
        Get real-time quotes for given symbol
        Args:
            symbol: Trading symbol
            exchange: Exchange (e.g., NSE, BSE)
        Returns:
            dict: Simplified quote data with required fields including Open Interest
        """
        try:
            # Convert symbol to broker format
            br_symbol = get_br_symbol(symbol, exchange)

            # Map exchange to Firstock format (NSE_INDEX -> NSE, BSE_INDEX -> BSE)
            firstock_exchange = map_firstock_exchange(exchange)

            payload = {
                "userId": os.getenv("BROKER_API_KEY")[:-4],
                "exchange": firstock_exchange,
                "tradingSymbol": br_symbol,
                "jKey": self.auth_token,
            }

            response = get_api_response("/getQuote", self.auth_token, payload=payload)

            if response.get("status") != "success":
                raise Exception(
                    f"Error from Firstock API: {response.get('error', {}).get('message', 'Unknown error')}"
                )

            quote_data = response.get("data", {})

            # Debug logging to check response structure
            if not quote_data:
                logger.warning(f"Empty quote data received for {br_symbol} on {firstock_exchange}")
                logger.debug(f"Full response: {response}")

            # Use shared formatting method
            return self._format_quote_data(quote_data)

        except Exception as e:
            logger.error(f"Error fetching quotes: {e}")
            return {"status": "error", "message": str(e)}

    def get_multiquotes(self, symbols: list) -> list:
        """
        Get real-time quotes for multiple symbols using Firstock's getMultiQuotes API
        Firstock Quote API Rate Limit: 1 request/second

        Args:
            symbols: List of dicts with 'symbol' and 'exchange' keys
                     Example: [{'symbol': 'SBIN', 'exchange': 'NSE'}, ...]
        Returns:
            list: List of quote data for each symbol with format:
                  [{'symbol': 'SBIN', 'exchange': 'NSE', 'data': {...}}, ...]
        """
        try:
            # Firstock rate limit: 1 request per second for quotes
            RATE_LIMIT_DELAY = 1.0  # 1 second between batch requests
            BATCH_SIZE = 50  # Symbols per API request

            if len(symbols) > BATCH_SIZE:
                logger.info(f"Processing {len(symbols)} symbols in batches of {BATCH_SIZE}")
                all_results = []

                for i in range(0, len(symbols), BATCH_SIZE):
                    batch = symbols[i : i + BATCH_SIZE]
                    logger.debug(
                        f"Processing batch {i // BATCH_SIZE + 1}: symbols {i + 1} to {min(i + BATCH_SIZE, len(symbols))}"
                    )

                    batch_results = self._process_quotes_batch(batch)
                    all_results.extend(batch_results)

                    # Rate limit delay between batches
                    if i + BATCH_SIZE < len(symbols):
                        time.sleep(RATE_LIMIT_DELAY)

                logger.info(
                    f"Successfully processed {len(all_results)} quotes in {(len(symbols) + BATCH_SIZE - 1) // BATCH_SIZE} batches"
                )
                return all_results
            else:
                return self._process_quotes_batch(symbols)

        except Exception as e:
            logger.exception("Error fetching multiquotes")
            raise Exception(f"Error fetching multiquotes: {e}")

    def _process_quotes_batch(self, symbols: list) -> list:
        """
        Process a batch of symbols using Firstock's getMultiQuotes endpoint
        Args:
            symbols: List of dicts with 'symbol' and 'exchange' keys
        Returns:
            list: List of quote data for the batch
        """
        skipped_symbols = []
        symbol_map = {}  # Map br_symbol to original symbol/exchange

        api_key = os.getenv("BROKER_API_KEY")
        if not api_key:
            raise Exception("BROKER_API_KEY not found in environment variables")
        api_key = api_key[:-4]  # Firstock specific requirement

        # Build the data array for multi-quote request
        data_array = []
        for item in symbols:
            symbol = item["symbol"]
            exchange = item["exchange"]

            # Convert symbol to broker format
            br_symbol = get_br_symbol(symbol, exchange)

            if not br_symbol:
                logger.warning(
                    f"Skipping symbol {symbol} on {exchange}: could not resolve broker symbol"
                )
                skipped_symbols.append(
                    {
                        "symbol": symbol,
                        "exchange": exchange,
                        "error": "Could not resolve broker symbol",
                    }
                )
                continue

            # Map exchange to Firstock format (NSE_INDEX -> NSE, BSE_INDEX -> BSE)
            firstock_exchange = map_firstock_exchange(exchange)

            data_array.append({"exchange": firstock_exchange, "tradingSymbol": br_symbol})

            # Store mapping for response processing
            symbol_map[f"{firstock_exchange}:{br_symbol}"] = {
                "symbol": symbol,
                "exchange": exchange,
            }

        if not data_array:
            logger.warning("No valid symbols to fetch quotes for")
            return skipped_symbols

        # Make multi-quote API request
        payload = {"userId": api_key, "jKey": self.auth_token, "data": data_array}

        response = get_api_response("/getMultiQuotes", self.auth_token, payload=payload)

        if response.get("status") != "success":
            error_msg = response.get("error", {}).get(
                "message", response.get("message", "Unknown error")
            )
            logger.error(f"Error from Firstock Multi-Quote API: {error_msg}")
            raise Exception(f"Error from Firstock API: {error_msg}")

        # Parse response and build results
        results = []
        quotes_data = response.get("data", [])

        for quote_item in quotes_data:
            # Get the symbol identifier from response
            resp_exchange = quote_item.get("exchange", "")
            resp_symbol = quote_item.get("tradingSymbol", "")
            key = f"{resp_exchange}:{resp_symbol}"

            # Look up original symbol and exchange
            original = symbol_map.get(key, {"symbol": resp_symbol, "exchange": resp_exchange})

            results.append(
                {
                    "symbol": original["symbol"],
                    "exchange": original["exchange"],
                    "data": self._format_quote_data(quote_item),
                }
            )

        return skipped_symbols + results

    def get_depth(self, symbol: str, exchange: str) -> dict:
        """
        Get market depth for given symbol
        Args:
            symbol: Trading symbol
            exchange: Exchange (e.g., NSE, BSE)
        Returns:
            dict: Market depth data with bids, asks and other details
        """
        try:
            # Convert symbol to broker format
            br_symbol = get_br_symbol(symbol, exchange)

            # Map exchange to Firstock format (NSE_INDEX -> NSE, BSE_INDEX -> BSE)
            firstock_exchange = map_firstock_exchange(exchange)

            payload = {
                "userId": os.getenv("BROKER_API_KEY")[:-4],
                "exchange": firstock_exchange,
                "tradingSymbol": br_symbol,
                "jKey": self.auth_token,
            }

            response = get_api_response("/getQuote", self.auth_token, payload=payload)

            if response.get("status") != "success":
                raise Exception(
                    f"Error from Firstock API: {response.get('error', {}).get('message', 'Unknown error')}"
                )

            quote_data = response.get("data", {})

            # Format bids and asks data
            bids = []
            asks = []

            # Process top 5 bids and asks
            for i in range(1, 6):
                bids.append(
                    {
                        "price": float(quote_data.get(f"bestBuyPrice{i}", 0)),
                        "quantity": int(float(quote_data.get(f"bestBuyQuantity{i}", 0))),
                    }
                )
                asks.append(
                    {
                        "price": float(quote_data.get(f"bestSellPrice{i}", 0)),
                        "quantity": int(float(quote_data.get(f"bestSellQuantity{i}", 0))),
                    }
                )

            # Return just the data - let the API handle the wrapping
            return {
                "asks": asks,
                "bids": bids,
                "high": float(quote_data.get("dayHighPrice", 0)),
                "low": float(quote_data.get("dayLowPrice", 0)),
                "ltp": float(quote_data.get("lastTradedPrice", 0)),
                "ltq": int(float(quote_data.get("lastTradedQuantity", 0))),
                "oi": int(float(quote_data.get("openInterest", 0))),
                "open": float(quote_data.get("dayOpenPrice", 0)),
                "prev_close": float(quote_data.get("dayClosePrice", 0)),
                "totalbuyqty": int(float(quote_data.get("totalBuyQuantity", 0))),
                "totalsellqty": int(float(quote_data.get("totalSellQuantity", 0))),
                "volume": int(float(quote_data.get("volume", 0))),
            }

        except Exception as e:
            logger.error(f"Error fetching market depth: {e}")
            return {"status": "error", "message": str(e)}

    def get_history(
        self,
        symbol: str,
        exchange: str,
        interval: str,
        start_date: str | date,
        end_date: str | date,
    ) -> pd.DataFrame:
        """Get historical candles for a symbol.

        Args:
            symbol: OpenAlgo symbol.
            exchange: OpenAlgo exchange (NSE, BSE, NFO, BFO, NSE_INDEX, BSE_INDEX).
            interval: 1s, 5s, 15s, 30s (last two market days only), 1m, 2m, 3m,
                5m, 10m, 15m, 30m, 1h, 2h, 3h or D.
            start_date: First date, as YYYY-MM-DD or a date.
            end_date: Last date, as YYYY-MM-DD or a date.

        Returns:
            Candles with columns timestamp, open, high, low, close, volume, oi.

        Raises:
            ValueError: Firstock has no such interval.
            CandleHistoryError: Firstock refused a request, or the lot size is not known.
            SecondsHistoryError: Firstock refused a seconds request.
        """
        if interval not in self.timeframe_map:
            raise ValueError(
                f"Firstock has no {interval} candles. Use one of: {', '.join(self.timeframe_map)}."
            )
        firstock_exchange = map_firstock_exchange(exchange)
        br_symbol = get_br_symbol(symbol, exchange)

        def send(broker_interval: str, start_time: str, end_time: str) -> dict:
            payload = {
                "jKey": self.auth_token,
                "exchange": firstock_exchange,
                "tradingSymbol": br_symbol,
                "startTime": start_time,
                "endTime": end_time,
                "interval": broker_interval,
            }
            return get_api_response("/timePriceSeries", self.auth_token, payload=payload)

        start = pd.Timestamp(start_date).date()
        end = pd.Timestamp(end_date).date()
        if interval in SECONDS_INTERVALS:
            return fetch_seconds_history(send, firstock_exchange, interval, start, end)

        def lot_size() -> int | None:
            contract = get_symbol_info(symbol, exchange)
            return contract.lotsize if contract else None

        return fetch_candles(
            send,
            firstock_exchange,
            interval,
            start,
            end,
            Contract(lambda: self.get_quotes(symbol, exchange), lot_size),
        )
