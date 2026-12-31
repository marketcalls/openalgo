"""
Zerodha websocket prices must be scaled by segment.

Kite divides int32 prices by 100 for most segments, but by 10000000 for
currencies (cds) and by 10000 for bcd and nco. The segment is the low byte of
the instrument token (https://kite.trade/docs/connect/v3/websocket/, and the
official pykiteconnect, gokiteconnect and kiteconnectjs tickers).
"""

import logging
import struct
import threading

import pytest

# Load the proxy first: the streaming package and the proxy import each other.
import websocket_proxy  # noqa: F401
from broker.zerodha.streaming.zerodha_websocket import ZerodhaWebSocket

CDS_TOKEN = (1234 << 8) | 3
BCD_TOKEN = (1234 << 8) | 6
NCO_TOKEN = (1234 << 8) | 12
NSE_TOKEN = (1234 << 8) | 1


@pytest.fixture
def ws():
    """A parser with no connection: _parse_packet reads only these attributes."""
    client = ZerodhaWebSocket.__new__(ZerodhaWebSocket)
    client.lock = threading.Lock()
    client.token_exchange_map = {}
    client.mode_map = {}
    client.logger = logging.getLogger(__name__)
    return client


@pytest.mark.parametrize(
    "token, raw, expected",
    [
        (CDS_TOKEN, 832575000, 83.2575),
        (BCD_TOKEN, 832575, 83.2575),
        (NCO_TOKEN, 832575, 83.2575),
        (NSE_TOKEN, 2450050, 24500.5),
    ],
)
def test_ltp_packet_divisor_by_segment(ws, token, raw, expected):
    tick = ws._parse_packet(struct.pack(">Ii", token, raw))

    assert tick["last_price"] == pytest.approx(expected)
    assert tick["last_traded_price"] == pytest.approx(expected)
    assert tick["mode"] == ws.MODE_LTP


def test_cds_quote_packet_scales_prices_not_quantities(ws):
    # token, ltp, ltq, atp, volume, buy qty, sell qty, open, high, low, close
    packet = struct.pack(
        ">I10i",
        CDS_TOKEN,
        832575000,
        7,
        832500000,
        123456,
        1000,
        2000,
        832000000,
        833000000,
        831000000,
        831500000,
    )
    assert len(packet) == 44

    tick = ws._parse_packet(packet)

    assert tick["last_price"] == pytest.approx(83.2575)
    assert tick["average_price"] == pytest.approx(83.25)
    assert tick["ohlc"] == pytest.approx({"open": 83.2, "high": 83.3, "low": 83.1, "close": 83.15})
    assert tick["open_price"] == pytest.approx(83.2)
    assert tick["close_price"] == pytest.approx(83.15)
    assert tick["last_traded_quantity"] == 7
    assert tick["volume"] == 123456
    assert tick["total_buy_quantity"] == 1000
    assert tick["total_sell_quantity"] == 2000


def test_cds_full_packet_scales_depth_prices_not_quantities(ws):
    head = struct.pack(
        ">I10i",
        CDS_TOKEN,
        832575000,
        7,
        832500000,
        123456,
        1000,
        2000,
        832000000,
        833000000,
        831000000,
        831500000,
    )
    meta = struct.pack(">5I", 1762156700, 5555, 6000, 5000, 1762156800)
    buys = b"".join(
        struct.pack(">IIH2x", 100 * (i + 1), 832570000 - i * 10000, i + 1) for i in range(5)
    )
    sells = b"".join(
        struct.pack(">IIH2x", 200 * (i + 1), 832580000 + i * 10000, i + 10) for i in range(5)
    )
    packet = head + meta + buys + sells
    assert len(packet) == 184

    tick = ws._parse_packet(packet)

    assert tick["last_price"] == pytest.approx(83.2575)
    for i, level in enumerate(tick["depth"]["buy"]):
        assert level["price"] == pytest.approx(83.257 - i * 0.001)
        assert level["quantity"] == 100 * (i + 1)
        assert level["orders"] == i + 1
    for i, level in enumerate(tick["depth"]["sell"]):
        assert level["price"] == pytest.approx(83.258 + i * 0.001)
        assert level["quantity"] == 200 * (i + 1)
        assert level["orders"] == i + 10
    assert tick["open_interest"] == 5555
    assert tick["exchange_timestamp"] == 1762156800
