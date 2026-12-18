"""Decode 5paisa XTS binary market data (`xts-binary-packet` on /feedmarketdata).

5paisa streams ticks only on the /feedmarketdata Socket.IO endpoint, and only
as binary packets, whatever publishFormat asks for. Layout, worked out from
packets recorded on 2026-11-23 and checked field by field against the JSON
quote API at the same moment:

    packet  = 1 byte (4), then one or more frames
    frame   = flag (1: bit 0 set means compressed)
              message code (uint16), exchange segment (int16),
              exchange instrument id (int32), book type (int16),
              market type (int16), uncompressed size (uint16),
              [compressed size (uint16), only when compressed]
              data (raw deflate when compressed, else `uncompressed size` bytes)

The decoded data of 1501 (touchline, 204 bytes) and 1502 (5-level depth,
432 bytes) is turned into the same dictionaries the JSON events carry, so the
adapter handles them unchanged, except that times are Unix seconds. XTS
counts seconds from 1980-01-01 00:00 IST; passed on as is, the Built-in charts
read them as Unix time, put each tick in a candle from 2016, and today's candle
never moves.
"""

import struct
import zlib

# 1980-01-01 00:00 IST as Unix time: add to an XTS time to get Unix time.
XTS_EPOCH = 315513000
# BSE segments (11 cash, 12 F&O) count from 1980-01-02 IST: live BSE quotes
# read exactly one day behind with the NSE epoch (measured 2026-12-02).
XTS_EPOCH_BY_SEGMENT = {11: XTS_EPOCH + 86400, 12: XTS_EPOCH + 86400}

TOUCHLINE = 1501
DEPTH = 1502

# Offsets in a frame's data. The exchange time is at the same place in 1501
# and 1502. In a 1502 frame the touchline follows the depth ladder and sits
# DEPTH_TOUCHLINE_SHIFT bytes later than in a 1501 frame.
_EXCHANGE_TIME = 32
_BID_INFO = 36
_ASK_INFO = 58
_LAST_TRADED_PRICE = 92
_LAST_TRADED_QUANTITY = 100
_TOTAL_BUY_QUANTITY = 108
_TOTAL_SELL_QUANTITY = 116
_TOTAL_TRADED_QUANTITY = 124
_AVERAGE_TRADED_PRICE = 132
_LAST_TRADED_TIME = 140
_PERCENT_CHANGE = 148
_OPEN, _HIGH, _LOW, _CLOSE = 156, 164, 172, 180
DEPTH_TOUCHLINE_SHIFT = 228

# A depth level: size (int64), price (double), orders (int32), 2 more bytes.
_LEVEL = 22
_DEPTH_BIDS = 40
_DEPTH_ASKS = 154
_LEVELS = 5


def frames(packet: bytes):
    """Yield (message code, segment, instrument id, data) for each frame."""
    offset = 1
    while offset + 15 <= len(packet):
        flag = packet[offset]
        code, segment, instrument, _book, _market, size = struct.unpack_from(
            "<HhihhH", packet, offset + 1
        )
        if flag & 1:
            (compressed,) = struct.unpack_from("<H", packet, offset + 15)
            start = offset + 17
            data = zlib.decompress(packet[start : start + compressed], -15)
            offset = start + compressed
        else:
            start = offset + 15
            data = packet[start : start + size]
            offset = start + size
        if len(data) != size:
            raise ValueError(f"frame {code} for {segment}:{instrument} is cut off")
        yield code, segment, instrument, data


def _level(data: bytes, offset: int) -> dict:
    size, price, orders = struct.unpack_from("<qdi", data, offset)
    return {"Size": size, "Price": price, "TotalOrders": orders}


def _touchline(data: bytes, shift: int = 0, epoch: int = XTS_EPOCH) -> dict:
    # Prices are passed on unrounded: currency derivatives tick in 0.0025.
    def d(offset):
        return struct.unpack_from("<d", data, offset + shift)[0]

    def q(offset):
        return struct.unpack_from("<q", data, offset + shift)[0]

    def i(offset):
        return struct.unpack_from("<i", data, offset + shift)[0]

    return {
        "BidInfo": _level(data, _BID_INFO + 4 + shift),
        "AskInfo": _level(data, _ASK_INFO + 4 + shift),
        "LastTradedPrice": d(_LAST_TRADED_PRICE),
        "LastTradedQunatity": q(_LAST_TRADED_QUANTITY),
        "TotalBuyQuantity": q(_TOTAL_BUY_QUANTITY),
        "TotalSellQuantity": q(_TOTAL_SELL_QUANTITY),
        "TotalTradedQuantity": q(_TOTAL_TRADED_QUANTITY),
        "AverageTradedPrice": d(_AVERAGE_TRADED_PRICE),
        "LastTradedTime": i(_LAST_TRADED_TIME) + epoch,
        "LastUpdateTime": struct.unpack_from("<i", data, _EXCHANGE_TIME)[0] + epoch,
        "PercentChange": round(struct.unpack_from("<d", data, _PERCENT_CHANGE + shift)[0], 4),
        "Open": d(_OPEN),
        "High": d(_HIGH),
        "Low": d(_LOW),
        "Close": d(_CLOSE),
    }


def decode(packet: bytes) -> list[dict]:
    """Messages in the shape of the JSON events: 1501 flat, 1502 with
    Touchline, Bids and Asks. Frames of other codes are left out."""
    messages = []
    for code, segment, instrument, data in frames(packet):
        head = {"MessageCode": code, "ExchangeSegment": segment, "ExchangeInstrumentID": instrument}
        epoch = XTS_EPOCH_BY_SEGMENT.get(segment, XTS_EPOCH)
        if code == TOUCHLINE and len(data) >= _CLOSE + 8:
            messages.append({**head, **_touchline(data, epoch=epoch)})
        elif code == DEPTH and len(data) >= _CLOSE + DEPTH_TOUCHLINE_SHIFT + 8:
            messages.append(
                {
                    **head,
                    "Bids": [_level(data, _DEPTH_BIDS + 4 + n * _LEVEL) for n in range(_LEVELS)],
                    "Asks": [_level(data, _DEPTH_ASKS + 4 + n * _LEVEL) for n in range(_LEVELS)],
                    "Touchline": _touchline(data, DEPTH_TOUCHLINE_SHIFT, epoch),
                }
            )
    return messages
