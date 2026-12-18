"""Exchange, mode and channel mappings for the CoinDCX WebSocket adapter."""

FUTURES_PRICES_CHANNEL = "currentPrices@futures@rt"
SPOT_PRICES_CHANNEL = "currentPrices@spot@1s"
SPOT_STATS_CHANNEL = "priceStats@spot@60s"
OPTIONS_STREAM_URL = "wss://options-stream.coindcx.com/socket.io/?EIO=3&transport=websocket"
OPTIONS_STREAM_ORIGIN = "https://coindcx.com"


class CoinDCXChannelMapper:
    """Which CoinDCX channels each OpenAlgo subscription mode needs.

    Prices come from one broadcast channel per product (every market in one
    join), order books from one channel per instrument.

    Futures  prices   currentPrices@futures@rt     events ...#snapshot / ...#update
             depth    {pair}@orderbook@10-futures  events depth-snapshot / depth-update
    Spot     prices   currentPrices@spot@1s        events ...#snapshot / ...#update
             stats    priceStats@spot@60s          24h change per market
             depth    {pair}@orderbook@20          events depth-snapshot / depth-update
    Options  (a second host, options-stream.coindcx.com, one channel per contract)
             ticker   {symbol}.ticker              event ticker: prices, Greeks, open interest
             depth    {symbol}.orderbook.25        event depth-snapshot (whole book, about 1 a second)
    """

    @staticmethod
    def option_channels(symbol: str, mode: int) -> tuple[str, ...]:
        ticker = f"{symbol}.ticker"
        return (ticker,) if mode in (1, 2) else (ticker, f"{symbol}.orderbook.25")

    @staticmethod
    def depth_channel(is_spot: bool, pair: str) -> str:
        return f"{pair}@orderbook@20" if is_spot else f"{pair}@orderbook@10-futures"

    @classmethod
    def channels(cls, is_spot: bool, pair: str, mode: int) -> tuple[str, ...]:
        if is_spot:
            if mode == 1:
                return (SPOT_PRICES_CHANNEL,)
            if mode == 2:
                return (SPOT_PRICES_CHANNEL, SPOT_STATS_CHANNEL)
            return (SPOT_PRICES_CHANNEL, cls.depth_channel(True, pair))
        if mode in (1, 2):
            return (FUTURES_PRICES_CHANNEL,)
        return (FUTURES_PRICES_CHANNEL, cls.depth_channel(False, pair))

    @staticmethod
    def get_mode_str(mode: int) -> str:
        return {1: "LTP", 2: "QUOTE", 3: "DEPTH"}.get(mode, "LTP")


class CoinDCXCapabilityRegistry:
    exchanges = ["CRYPTO"]
    subscription_modes = [1, 2, 3]
    depth_support = {"CRYPTO": [5]}

    @classmethod
    def get_supported_depth_levels(cls, exchange: str) -> list:
        return cls.depth_support.get(exchange, [5])

    @classmethod
    def is_depth_level_supported(cls, exchange: str, depth_level: int) -> bool:
        return depth_level in cls.get_supported_depth_levels(exchange)

    @classmethod
    def get_fallback_depth_level(cls, exchange: str, requested_depth: int) -> int:
        supported = cls.get_supported_depth_levels(exchange)
        return requested_depth if requested_depth in supported else max(supported)

    @classmethod
    def supports_mode(cls, mode: int) -> bool:
        return mode in cls.subscription_modes
