"""5paisa XTS live ticks come from /feedmarketdata as binary packets.

5paisa accepts subscriptions on /apimarketdata but never sends a tick on
/apimarketdata/socket.io. Its own XTS web app streams from
/feedmarketdata/socket.io, where ticks arrive as `xts-binary-packet` events,
raw-deflate compressed. The packets below were recorded there on 2026-11-23
around 12:41 IST; the expected values come from XTS's JSON quote API (1502)
taken within 0.2 s of each packet, an independent source.
"""

import json
import struct
import zlib

import pytest

from broker.fivepaisaxts.streaming import fivepaisaxts_binary

# One packet: a NIFTY 50 touchline frame and a NIFTY 50 depth frame.
NIFTY_PACKET = bytes.fromhex(
    "0401dd0501009065000001000100cc005400bbcbcac28000a52995536fed6207b3191926a4323034f499"
    "46309008607ace9e3973e6cd931b0e84d4c3d4c1f41983c1e7fdb366ce9ce91974d3210d08d4926e3a80"
    "442f03d581f94637a1e6fef80f712d23030001de0501009065000001000100b0015c00bbc7cac28000ff"
    "92fba7dddac50e6633324c48656068e8338d00f15819e80de86f232900162e67cf9c39f3e6c90d0742ea"
    "61ea60fa8cc1e0f3fe593367cef40cbae99006046a49371d40a29781eac07ca39b50737ffc07918c4008"
    "00"
)

# One packet with frames for NIFTY 50 and the NIFTY23NOV26FUT future (61471).
MIXED_PACKET = bytes.fromhex(
    "0401dd0501009065000001000100cc005200bbcbcac28000a52995536fed6207b3191926a4323034f499"
    "46309008607ad280e0da931b0e84d4c3d4c1f41983c1e7fdb366ce9ce91974d30124af9674d3e1ec1920"
    "00aa03f38d6e42cdfdf11fe25a46060001dd0502001ff0000001000100cc007500bbcbcac28000ee97fd"
    "67dfdec50e663331c87f606068e8338d00f15c19212ace9e397326e7f90d0708d79101217a062e0ad363"
    "0c049781a230558bfa20f2227e4c60fad91a53305d68cb75fd31c74d0798be69958557d21e7dd80f623b"
    "c4dc74002b4a81d240f3c0e66a43f90c3ffe83484620040001de0501009065000001000100b0015a00bb"
    "c7cac28000b752faa7dddac50e6633324c48656068e8338d00f15819e80de86f232900162e694070edc9"
    "0d0742ea61ea60fa8cc1e0f3fe593367cef40cbae90092574bbae970f60c1000d581f94637a1e6fef80f"
    "221981100001de0502001ff0000001000100b001b300bbc7cac2800046d762e6dedec50e663331c87f60"
    "6068e8338d00f15881d89511a2eaec993367729edf7080701d1910a23e70d1d34c08531d80a2106e1392"
    "5a1db8da36a8b96940c00617654533fb0c5c06668a31105c869b0d530b020f30d482cc7e06577b18c9dc"
    "37405166308fb0ff106e80850bcc0d30558bfa20f2227e109b9ead3105d385b65cd71f73dc7480e99b56"
    "597825edd187fde0f089b9e900569402a581e681cdd586f2197efc07918c400800"
)

NIFTY = {"exchangeSegment": 1, "exchangeInstrumentID": "26000"}

# How far a last, bid or ask price may move between a packet and the JSON
# quote taken up to 0.2 s later: a few ticks of 0.05, far less than a wrong
# offset or scale would give.
PRICE_MOVE = 1.0


def _by_key(messages):
    return {(m["MessageCode"], m["ExchangeInstrumentID"]): m for m in messages}


# ------------------------------------------------------------------ decoder


def test_a_packet_decodes_into_touchline_and_depth_for_nifty():
    messages = _by_key(fivepaisaxts_binary.decode(NIFTY_PACKET))

    assert set(messages) == {(1501, 26000), (1502, 26000)}
    touchline = messages[(1501, 26000)]
    assert touchline["ExchangeSegment"] == 1
    # JSON quote: LTP 25491.8, open 25929.15, high 25992.6, close 25800.6.
    # The quote came up to 0.2 s after the packet, so the last price may have
    # moved a few ticks; open, high and close cannot have.
    assert touchline["LastTradedPrice"] == pytest.approx(25491.8, abs=PRICE_MOVE)
    assert (touchline["Open"], touchline["High"], touchline["Close"]) == (
        25929.15,
        25992.6,
        25800.6,
    )
    # Unix seconds: 2026-11-23 12:41:36 IST. XTS sends 1479904896, seconds
    # since 1980-01-01 IST.
    assert touchline["LastTradedTime"] == 1795417896
    depth = messages[(1502, 26000)]
    assert len(depth["Bids"]) == len(depth["Asks"]) == 5
    assert depth["Touchline"]["Open"] == 25929.15


def test_frames_for_several_instruments_in_one_packet_are_all_decoded():
    messages = _by_key(fivepaisaxts_binary.decode(MIXED_PACKET))

    assert set(messages) == {(1501, 26000), (1502, 26000), (1501, 61471), (1502, 61471)}
    future = messages[(1502, 61471)]
    assert future["ExchangeSegment"] == 2
    # JSON quote: LTP 25504, OHLC 25969 / 26000 / 25500 / 25775.3,
    # best bid 25501.8, best ask 25503.1.
    touchline = future["Touchline"]
    assert (touchline["Open"], touchline["High"], touchline["Low"], touchline["Close"]) == (
        25969.0,
        26000.0,
        25500.0,
        25775.3,
    )
    assert touchline["LastTradedPrice"] == pytest.approx(25504, abs=PRICE_MOVE)
    assert future["Bids"][0]["Price"] == pytest.approx(25501.8, abs=PRICE_MOVE)
    assert future["Asks"][0]["Price"] == pytest.approx(25503.1, abs=PRICE_MOVE)


def _uncompressed_touchline_packet(segment, instrument, last_price, last_traded_time=None):
    """A packet with one uncompressed 1501 frame: NIFTY 50's recorded data
    with another instrument and last price."""
    [(_code, _seg, _id, data)] = [
        f for f in fivepaisaxts_binary.frames(NIFTY_PACKET) if f[0] == fivepaisaxts_binary.TOUCHLINE
    ]
    data = bytearray(data)
    struct.pack_into("<d", data, 92, last_price)  # LastTradedPrice
    if last_traded_time is not None:
        struct.pack_into("<i", data, 140, last_traded_time)  # LastTradedTime
    head = struct.pack("<BHhihhH", 0, 1501, segment, instrument, 1, 1, len(data))
    return b"\x04" + head + bytes(data)


def test_a_price_with_four_decimals_keeps_them():
    """Currency derivatives (NSECD) tick in 0.0025."""
    [message] = fivepaisaxts_binary.decode(_uncompressed_touchline_packet(3, 1234, 84.1225))

    assert message["LastTradedPrice"] == 84.1225


@pytest.mark.parametrize(
    "segment, xts_time",
    [
        (1, 1479904896),  # NSE cash: seconds since 1980-01-01 IST
        (11, 1479904896 - 86400),  # BSE cash: seconds since 1980-01-02 IST
        (12, 1479904896 - 86400),  # BSE F&O
    ],
)
def test_trade_times_become_unix_seconds_on_nse_and_bse(segment, xts_time):
    """Measured on 2 Dec 2026: live BSE quotes read one day behind with NSE's epoch."""
    packet = _uncompressed_touchline_packet(segment, 1234, 100.0, xts_time)

    [message] = fivepaisaxts_binary.decode(packet)

    assert message["LastTradedTime"] == 1795417896  # 2026-11-23 12:41:36 IST


def test_a_cut_off_packet_is_refused():
    with pytest.raises(zlib.error):
        fivepaisaxts_binary.decode(NIFTY_PACKET[:150])


# ------------------------------------------------------------------ client


class _Response:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.text = str(payload)

    def json(self):
        return self._payload


_OK = _Response({"type": "success", "result": {"listQuotes": []}})
_DUPLICATE = _Response(
    {"type": "error", "code": "e-session-0002", "description": "Instrument Already Subscribed !"},
    status_code=400,
)


class _FakeSio:
    def __init__(self):
        self.connected = False
        self.urls = []
        self.paths = []

    def connect(self, url, **kwargs):
        self.urls.append(url)
        self.paths.append(kwargs.get("socketio_path"))


@pytest.fixture
def client():
    import websocket_proxy  # noqa: F401  (resolves the adapter import cycle)
    from broker.fivepaisaxts.streaming.fivepaisaxts_websocket import FivepaisaXTSWebSocketClient

    c = FivepaisaXTSWebSocketClient(api_key="k", api_secret="s", user_id="admin")
    yield c
    c._stop_health_check()
    c._stop_engineio_pings()


@pytest.fixture
def xts(monkeypatch, client):
    """A connected client whose subscribe and unsubscribe requests are recorded."""
    from broker.fivepaisaxts.streaming import fivepaisaxts_websocket as ws

    requests_sent = []

    def record(method, reply):
        def send(url, json=None, **kwargs):
            requests_sent.append((method, url, json["xtsMessageCode"]))
            return reply(json) if callable(reply) else reply

        return send

    held = set()

    def subscribe_reply(body):
        code = body["xtsMessageCode"]
        if code in held:
            return _DUPLICATE
        held.add(code)
        return _OK

    monkeypatch.setattr(ws.requests, "post", record("POST", subscribe_reply))
    monkeypatch.setattr(ws.requests, "put", record("PUT", _OK))
    client.connected = True
    client.market_data_token = "T"
    return requests_sent


def test_the_feed_connects_on_feedmarketdata(monkeypatch, client):
    client.sio = _FakeSio()
    monkeypatch.setattr(client, "marketdata_login", lambda: True)
    client.market_data_token, client.actual_user_id = "T", "1"

    client.connect()

    assert client.sio.paths == ["/feedmarketdata/socket.io"]


def test_subscriptions_go_to_feedmarketdata(client, xts):
    client.subscribe("s1", client.QUOTE_MODE, [NIFTY])

    [(method, url, code)] = xts
    assert url.endswith("/feedmarketdata/instruments/subscription")
    assert (method, code) == ("POST", 1501)


def test_ltp_subscribes_to_the_touchline(client, xts):
    """/feedmarketdata sends no 1512 (LTP) frames."""
    client.subscribe("s1", client.LTP_MODE, [NIFTY])

    assert [code for _, _, code in xts] == [1501]


def test_ltp_and_quote_on_one_instrument_are_both_kept(client, xts):
    client.subscribe("s1", client.QUOTE_MODE, [NIFTY])
    client.subscribe("s2", client.LTP_MODE, [NIFTY])

    assert client._modes_for(1, 26000) == {client.QUOTE_MODE, client.LTP_MODE}


def test_unsubscribing_ltp_keeps_the_touchline_while_quote_holds_it(client, xts):
    client.subscribe("s1", client.QUOTE_MODE, [NIFTY])
    client.subscribe("s2", client.LTP_MODE, [NIFTY])
    xts.clear()

    client.unsubscribe("s2", client.LTP_MODE, [NIFTY])

    assert xts == []
    assert client._modes_for(1, 26000) == {client.QUOTE_MODE}


def test_unsubscribing_the_last_mode_releases_the_touchline(client, xts):
    client.subscribe("s1", client.QUOTE_MODE, [NIFTY])
    xts.clear()

    client.unsubscribe("s1", client.QUOTE_MODE, [NIFTY])

    assert [(m, c) for m, _, c in xts] == [("PUT", 1501)]
    assert client._modes_for(1, 26000) == set()


def test_a_binary_packet_reaches_each_subscribed_mode(client, xts):
    client.subscribe("s1", client.QUOTE_MODE, [NIFTY])
    client.subscribe("s2", client.LTP_MODE, [NIFTY])
    received = []
    client.on_data = lambda _client, message: received.append(message["MessageCode"])

    client._on_xts_binary_packet(NIFTY_PACKET)

    # The touchline as Quote (1501) and as LTP (1512); no depth subscriber.
    assert sorted(received) == [1501, 1512]


def test_a_binary_packet_for_an_instrument_not_subscribed_is_dropped(client, xts):
    received = []
    client.on_data = lambda _client, message: received.append(message)

    client._on_xts_binary_packet(NIFTY_PACKET)

    assert received == []


def test_binary_packets_feed_the_stall_watchdog(client):
    client.last_message_time = None
    client.sio = None
    client._setup_socketio()

    client.sio.handlers["/"]["xts-binary-packet"](b"\x04")

    assert client.last_message_time is not None


def _snapshot_reply(code):
    quote = {
        "MessageCode": code,
        "ExchangeSegment": 1,
        "ExchangeInstrumentID": 26000,
        "Touchline": {"LastTradedPrice": 25491.8},
    }
    return _Response({"type": "success", "result": {"listQuotes": [json.dumps(quote)]}})


@pytest.mark.parametrize("mode_name, expected_code", [("LTP_MODE", 1512), ("QUOTE_MODE", 1501)])
def test_the_subscription_snapshot_reaches_the_mode_that_asked(
    monkeypatch, client, mode_name, expected_code
):
    """XTS answers a subscription with the current touchline (1501 for LTP too)."""
    from broker.fivepaisaxts.streaming import fivepaisaxts_websocket as ws

    monkeypatch.setattr(ws.requests, "post", lambda url, json=None, **kw: _snapshot_reply(1501))
    client.connected = True
    client.market_data_token = "T"
    received = []
    client.on_data = lambda _client, message: received.append(message["MessageCode"])

    client.subscribe("s1", getattr(client, mode_name), [NIFTY])

    assert received == [expected_code]
