"""
Fyers Data Mapping
Maps Fyers HSM data to OpenAlgo format for compatibility
"""

import time
from datetime import datetime
from typing import Any, Dict, Optional

from utils.logging import get_logger

logger = get_logger(__name__)


class FyersDataMapper:
    """
    Maps Fyers HSM WebSocket data to OpenAlgo format
    """

    def __init__(self):
        """Initialize the data mapper"""
        pass

    @staticmethod
    def _price_scale(fyers_data: dict[str, Any]) -> tuple[int, int]:
        """
        Return (divisor, precision) that turn an HSM integer price into rupees.

        The official SDK (fyers-apiv3 FyersWebsocket/data_ws.py) decodes every
        scrip, depth and index price as raw / (10 ** precision * multiplier).
        precision is per instrument: 2 for equity, F&O and commodity, 4 for
        currency (USDINR ticks in 0.0025), so a fixed /100 left CDS/BCD prices
        100x too large (USDINR 9574.25 on the socket vs 95.7425 from REST).
        A tick that lacks them (an index first answer cut short before them)
        keeps the defaults, so it stays at /100.
        """
        precision = fyers_data.get("precision", 2)
        multiplier = fyers_data.get("multiplier", 1)
        if not multiplier or multiplier <= 0:
            # The SDK would divide by zero here; never let a bad field zero or
            # skip the conversion.
            multiplier = 1
        return (10**precision) * multiplier, precision

    def map_to_openalgo_ltp(self, fyers_data: dict[str, Any]) -> dict[str, Any] | None:
        """
        Map Fyers data to OpenAlgo LTP format

        Args:
            fyers_data: Raw data from Fyers HSM WebSocket

        Returns:
            OpenAlgo LTP format dict or None if mapping fails
        """
        try:
            if not fyers_data or "ltp" not in fyers_data:
                return None

            # Get the symbol - prefer original_symbol if available
            symbol = fyers_data.get("original_symbol") or fyers_data.get("symbol", "")

            # Parse exchange and symbol from original_symbol (e.g., "BSE:TCS-A")
            if ":" in symbol:
                exchange, symbol_name = symbol.split(":", 1)
                # Clean symbol name for consistent display (remove suffixes like -EQ, -A, etc.)
                if "-" in symbol_name:
                    symbol_name = symbol_name.split("-")[0]
            else:
                exchange = fyers_data.get("exchange", "")
                symbol_name = symbol

            logger.debug(
                f"LTP Mapping: original_symbol={symbol}, parsed exchange={exchange}, symbol_name={symbol_name}"
            )

            divisor, precision = self._price_scale(fyers_data)
            ltp = round(fyers_data.get("ltp", 0) / divisor, precision)

            # Map to OpenAlgo LTP format
            openalgo_data = {
                "symbol": f"{exchange}:{symbol_name}",
                "exchange": exchange,
                "token": fyers_data.get("exchange_token", ""),
                "ltp": ltp,
                "timestamp": int(time.time()),
                "data_type": "LTP",
            }

            return openalgo_data

        except Exception as e:
            logger.debug(f"Error mapping LTP data: {e}")
            return None

    def map_to_openalgo_quote(self, fyers_data: dict[str, Any]) -> dict[str, Any] | None:
        """
        Map Fyers data to OpenAlgo Quote format

        Args:
            fyers_data: Raw data from Fyers HSM WebSocket

        Returns:
            OpenAlgo Quote format dict or None if mapping fails
        """
        try:
            if not fyers_data:
                return None

            # Get the symbol
            symbol = fyers_data.get("original_symbol") or fyers_data.get("symbol", "")

            # Parse exchange and symbol
            if ":" in symbol:
                exchange, symbol_name = symbol.split(":", 1)
                # Clean symbol name for consistent display (remove suffixes like -EQ, -A, etc.)
                if "-" in symbol_name:
                    symbol_name = symbol_name.split("-")[0]
            else:
                exchange = fyers_data.get("exchange", "")
                symbol_name = symbol

            divisor, precision = self._price_scale(fyers_data)

            def convert_price(value):
                if not value:
                    return 0.0
                return round(value / divisor, precision)

            ltp = convert_price(fyers_data.get("ltp", 0))
            prev_close = convert_price(fyers_data.get("prev_close_price", 0))

            # The HSM frame carries no ch/chp fields; the official SDK derives
            # them from ltp and prev_close_price, so do the same here
            change = 0.0
            change_percent = 0.0
            if ltp and prev_close:
                change = round(ltp - prev_close, precision)
                change_percent = round(change / prev_close * 100, 2)

            avg_trade_price = convert_price(fyers_data.get("avg_trade_price", 0))
            last_trade_quantity = fyers_data.get("last_traded_qty", 0)
            last_traded_time = fyers_data.get("last_traded_time", 0)

            # Map to OpenAlgo Quote format. The Fyers-era names stay for the
            # consumers that read them; average_price, percent_change,
            # last_quantity and last_trade_time are the reference names other
            # brokers publish, carrying the same values.
            openalgo_data = {
                "symbol": f"{exchange}:{symbol_name}",
                "exchange": exchange,
                "token": fyers_data.get("exchange_token", ""),
                "ltp": ltp,
                "open": convert_price(fyers_data.get("open_price", 0)),
                "high": convert_price(fyers_data.get("high_price", 0)),
                "low": convert_price(fyers_data.get("low_price", 0)),
                "close": prev_close,
                "bid_price": convert_price(fyers_data.get("bid_price", 0)),
                "ask_price": convert_price(fyers_data.get("ask_price", 0)),
                "bid_size": fyers_data.get("bid_size", 0),
                "ask_size": fyers_data.get("ask_size", 0),
                "volume": fyers_data.get("vol_traded_today", 0),
                "oi": fyers_data.get("OI", 0),
                "upper_circuit": convert_price(fyers_data.get("upper_ckt", 0)),
                "lower_circuit": convert_price(fyers_data.get("lower_ckt", 0)),
                "last_traded_time": last_traded_time,
                "exchange_time": fyers_data.get("exch_feed_time", 0),
                "avg_trade_price": avg_trade_price,
                "last_trade_quantity": last_trade_quantity,
                "total_buy_quantity": fyers_data.get("tot_buy_qty", 0),
                "total_sell_quantity": fyers_data.get("tot_sell_qty", 0),
                "change": change,
                "change_percent": change_percent,
                "percent_change": change_percent,
                "timestamp": int(time.time()),
                "data_type": "Quote",
            }

            # The reference names go out only when the frame carried their
            # source. Index (if) frames have no trade time, average price or
            # traded quantity, and a 0 there would read as real data.
            for name, raw_key, value in (
                ("last_trade_time", "last_traded_time", last_traded_time),
                ("average_price", "avg_trade_price", avg_trade_price),
                ("last_quantity", "last_traded_qty", last_trade_quantity),
            ):
                if raw_key in fyers_data:
                    openalgo_data[name] = value

            return openalgo_data

        except Exception as e:
            logger.debug(f"Error mapping Quote data: {e}")
            return None

    def map_to_openalgo_depth(self, fyers_data: dict[str, Any]) -> dict[str, Any] | None:
        """
        Map Fyers depth data to OpenAlgo Depth format

        Args:
            fyers_data: Raw depth data from Fyers HSM WebSocket

        Returns:
            OpenAlgo Depth format dict or None if mapping fails
        """
        try:
            if not fyers_data or fyers_data.get("type") != "dp":
                return None

            # Get the symbol
            symbol = fyers_data.get("original_symbol") or fyers_data.get("symbol", "")

            # Parse exchange and symbol
            if ":" in symbol:
                exchange, symbol_name = symbol.split(":", 1)
                # Clean symbol name for consistent display (remove suffixes like -EQ, -A, etc.)
                if "-" in symbol_name:
                    symbol_name = symbol_name.split("-")[0]
            else:
                exchange = fyers_data.get("exchange", "")
                symbol_name = symbol

            divisor, precision = self._price_scale(fyers_data)

            def convert_price(value):
                if value:
                    return round(value / divisor, precision)
                return 0.0

            # Build buy and sell arrays (matching other brokers' format)
            buy_levels = []
            sell_levels = []

            for i in range(1, 6):  # 5 levels
                bid_price = convert_price(fyers_data.get(f"bid_price{i}", 0))
                bid_size = fyers_data.get(f"bid_size{i}", 0)
                bid_orders = fyers_data.get(f"bid_order{i}", 0)

                ask_price = convert_price(fyers_data.get(f"ask_price{i}", 0))
                ask_size = fyers_data.get(f"ask_size{i}", 0)
                ask_orders = fyers_data.get(f"ask_order{i}", 0)

                if bid_price > 0:
                    buy_levels.append(
                        {
                            "price": bid_price,
                            "quantity": bid_size,  # Changed from "size" to "quantity"
                            "orders": bid_orders,
                        }
                    )

                if ask_price > 0:
                    sell_levels.append(
                        {
                            "price": ask_price,
                            "quantity": ask_size,  # Changed from "size" to "quantity"
                            "orders": ask_orders,
                        }
                    )

            # Map to OpenAlgo Depth format (matching other brokers). A Fyers
            # depth message has no LTP, so none is set here: the adapter adds
            # the real one from the quote feed when it has it.
            openalgo_data = {
                "symbol": f"{exchange}:{symbol_name}",
                "exchange": exchange,
                "token": fyers_data.get("exchange_token", ""),
                "depth": {"buy": buy_levels, "sell": sell_levels},
                "timestamp": int(time.time()),
                "data_type": "Depth",
            }

            return openalgo_data

        except Exception as e:
            logger.debug(f"Error mapping Depth data: {e}")
            return None

    def map_tbt_depth_to_openalgo(
        self, ticker: str, tbt_depth: dict[str, Any], symbol: str, exchange: str
    ) -> dict[str, Any] | None:
        """
        Map Fyers TBT 50-level depth data to OpenAlgo Depth format

        Args:
            ticker: Original Fyers ticker (e.g., 'NSE:RELIANCE-EQ')
            tbt_depth: Depth data from TBT WebSocket
            symbol: OpenAlgo symbol name
            exchange: OpenAlgo exchange name

        Returns:
            OpenAlgo Depth format dict or None if mapping fails
        """
        try:
            if not tbt_depth:
                return None

            # Get buy and sell levels (already extracted by TBT client)
            buy_levels = tbt_depth.get("buy", [])
            sell_levels = tbt_depth.get("sell", [])

            # Map to OpenAlgo Depth format. TBT depth has no LTP; the adapter
            # adds the real one from the quote feed when it has it.
            openalgo_data = {
                "symbol": symbol,
                "exchange": exchange,
                "token": ticker,
                "depth": {"buy": buy_levels, "sell": sell_levels},
                "total_buy_qty": tbt_depth.get("total_buy_qty", 0),
                "total_sell_qty": tbt_depth.get("total_sell_qty", 0),
                "timestamp": int(time.time()),
                "feed_time": tbt_depth.get("feed_time", 0),
                "data_type": "Depth",
                "depth_levels": tbt_depth.get("levels", 50),
                "is_50_depth": True,
            }

            return openalgo_data

        except Exception as e:
            logger.debug(f"Error mapping TBT Depth data: {e}")
            return None

    def map_index_to_depth(self, fyers_data: dict[str, Any]) -> dict[str, Any] | None:
        """
        Map Fyers index data to OpenAlgo Depth format
        An index has no order book, so the depth levels are empty and only the
        real index value is sent

        Args:
            fyers_data: Raw index data from Fyers HSM WebSocket

        Returns:
            OpenAlgo Depth format dict or None if mapping fails
        """
        try:
            if not fyers_data or fyers_data.get("type") != "if":
                return None

            # Get the symbol
            symbol = fyers_data.get("original_symbol") or fyers_data.get("symbol", "")

            # Parse exchange and symbol
            if ":" in symbol:
                exchange, symbol_name = symbol.split(":", 1)
                # Clean symbol name for consistent display (remove suffixes like -EQ, -A, etc.)
                if "-" in symbol_name:
                    symbol_name = symbol_name.split("-")[0]
            else:
                exchange = fyers_data.get("exchange", "")
                symbol_name = symbol

            logger.debug(
                f"Index Depth Mapping: original_symbol={symbol}, parsed exchange={exchange}, symbol_name={symbol_name}"
            )

            # Get LTP from index data and apply proper conversion
            raw_ltp = fyers_data.get("ltp", 0)
            if not raw_ltp:
                return None

            divisor, precision = self._price_scale(fyers_data)
            ltp = round(raw_ltp / divisor, precision)

            # Map to OpenAlgo Depth format
            openalgo_data = {
                "symbol": f"{exchange}:{symbol_name}",
                "exchange": exchange,
                "token": fyers_data.get("exchange_token", ""),
                "ltp": ltp,
                "depth": {"buy": [], "sell": []},
                "timestamp": int(time.time()),
                "data_type": "Depth",
            }

            return openalgo_data

        except Exception as e:
            logger.debug(f"Error mapping Index to Depth data: {e}")
            return None

    def map_fyers_data(
        self, fyers_data: dict[str, Any], requested_type: str = "Quote"
    ) -> dict[str, Any] | None:
        """
        Map Fyers data to appropriate OpenAlgo format based on requested type

        Args:
            fyers_data: Raw data from Fyers HSM WebSocket
            requested_type: Requested data type ("LTP", "Quote", or "Depth")

        Returns:
            Mapped OpenAlgo data or None if mapping fails
        """
        if not fyers_data:
            return None

        # Determine data type from Fyers data if not specified
        fyers_type = fyers_data.get("type", "sf")

        if requested_type == "LTP":
            return self.map_to_openalgo_ltp(fyers_data)
        elif requested_type == "Quote":
            return self.map_to_openalgo_quote(fyers_data)
        elif requested_type == "Depth" and fyers_type == "dp":
            return self.map_to_openalgo_depth(fyers_data)
        elif requested_type == "Depth" and fyers_type == "if":
            # Index depth request - indices have no order book
            return self.map_index_to_depth(fyers_data)
        elif fyers_type == "sf":
            # Default to Quote for symbol feed
            return self.map_to_openalgo_quote(fyers_data)
        elif fyers_type == "if":
            # Index data - treat as Quote
            return self.map_to_openalgo_quote(fyers_data)
        elif fyers_type == "dp":
            # Depth data
            return self.map_to_openalgo_depth(fyers_data)

        return None

    def extract_symbol_info(self, symbol: str) -> dict[str, str]:
        """
        Extract exchange and symbol from OpenAlgo format

        Args:
            symbol: Symbol in format "EXCHANGE:SYMBOL" or just "SYMBOL"

        Returns:
            Dict with exchange and symbol keys
        """
        if ":" in symbol:
            exchange, symbol_name = symbol.split(":", 1)
        else:
            # Default to NSE if no exchange specified
            exchange = "NSE"
            symbol_name = symbol

        return {
            "exchange": exchange,
            "symbol": symbol_name,
            "full_symbol": f"{exchange}:{symbol_name}",
        }

    def is_valid_data(self, data: dict[str, Any]) -> bool:
        """
        Check if the data contains valid market data

        Args:
            data: Market data dictionary

        Returns:
            True if data is valid, False otherwise
        """
        if not data:
            return False

        # Check for required fields
        required_fields = ["symbol", "exchange"]
        for field in required_fields:
            if field not in data or not data[field]:
                return False

        # Check for at least one price field
        price_fields = ["ltp", "open", "high", "low", "close", "bid_price", "ask_price"]
        has_price = any(field in data and data[field] is not None for field in price_fields)

        return has_price

    def format_timestamp(self, timestamp: int) -> str:
        """
        Format timestamp to readable string

        Args:
            timestamp: Unix timestamp

        Returns:
            Formatted timestamp string
        """
        try:
            if timestamp > 0:
                return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M:%S")
            return ""
        except Exception:
            return ""
