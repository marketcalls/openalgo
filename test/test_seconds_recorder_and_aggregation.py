"""Tests for 1s storage, seconds timeframe aggregation, history fallback, and live recorder."""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import duckdb
import pandas as pd
import pytest

from database import historify_db
from services import history_service, intervals_service, seconds_recorder_service


def epoch(text: str) -> int:
    return int(datetime.fromisoformat(text).replace(tzinfo=UTC).timestamp())


@pytest.fixture
def isolated_duckdb(monkeypatch, tmp_path):
    path = str(tmp_path / "seconds_test.duckdb")
    with duckdb.connect(path) as conn:
        conn.execute(
            """
            CREATE TABLE market_data(
                symbol VARCHAR, exchange VARCHAR, interval VARCHAR,
                timestamp BIGINT, open DOUBLE, high DOUBLE, low DOUBLE,
                close DOUBLE, volume BIGINT, oi BIGINT,
                created_at TIMESTAMP DEFAULT current_timestamp,
                PRIMARY KEY (symbol, exchange, interval, timestamp)
            )
            """
        )
        conn.execute("CREATE SEQUENCE data_catalog_id_seq START 1")
        conn.execute(
            """
            CREATE TABLE data_catalog(
                id INTEGER PRIMARY KEY, symbol VARCHAR, exchange VARCHAR,
                interval VARCHAR, first_timestamp BIGINT, last_timestamp BIGINT,
                record_count BIGINT, last_download_at TIMESTAMP,
                UNIQUE (symbol, exchange, interval)
            )
            """
        )

    @contextmanager
    def connection():
        with duckdb.connect(path) as conn:
            yield conn

    monkeypatch.setattr(historify_db, "get_connection", connection)
    monkeypatch.setattr(historify_db, "_get_market_open_seconds", lambda _: 33300)
    return path


def test_1s_storage_and_seconds_aggregation(isolated_duckdb):
    opening = epoch("2026-12-04T03:45:00")  # 09:15:00 IST
    rows = [
        {"timestamp": opening + i, "open": 100 + i, "high": 102 + i, "low": 99 + i, "close": 101 + i, "volume": 10, "oi": 500 + i}
        for i in range(10)
    ]
    written = historify_db.upsert_market_data(pd.DataFrame(rows), "NIFTY", "NSE_INDEX", "1s")
    assert written == 10

    df_5s = historify_db.get_ohlcv("NIFTY", "NSE_INDEX", "5s")
    assert len(df_5s) == 2
    assert df_5s["timestamp"].tolist() == [opening, opening + 5]
    assert df_5s.iloc[0]["open"] == 100
    assert df_5s.iloc[0]["high"] == 106
    assert df_5s.iloc[0]["low"] == 99
    assert df_5s.iloc[0]["close"] == 105
    assert df_5s.iloc[0]["volume"] == 50
    assert df_5s.iloc[0]["oi"] == 504


def test_intervals_service_exposes_seconds(monkeypatch):
    fake_data_handler = SimpleNamespace(timeframe_map={"1m": "1", "5m": "5", "D": "D"})
    fake_module = SimpleNamespace(BrokerData=lambda _token: fake_data_handler)
    monkeypatch.setattr(intervals_service, "import_broker_module", lambda _b: fake_module)

    ok, payload, status = intervals_service.get_intervals_with_auth("tok", "dhan")
    assert ok is True
    assert status == 200
    assert payload["data"]["seconds"] == ["1s", "5s", "10s", "15s", "30s", "45s"]


def test_history_service_serves_seconds_from_duckdb(isolated_duckdb, monkeypatch):
    opening = epoch("2026-12-04T03:45:00")
    rows = [
        {"timestamp": opening + i, "open": 24000.0 + i, "high": 24002.0 + i, "low": 23999.0, "close": 24001.0 + i, "volume": 5, "oi": 0}
        for i in range(6)
    ]
    historify_db.upsert_market_data(pd.DataFrame(rows), "NIFTY", "NSE_INDEX", "1s")

    fake_data_handler = SimpleNamespace(timeframe_map={"1m": "1", "D": "D"})
    fake_module = SimpleNamespace(BrokerData=lambda _token: fake_data_handler)
    monkeypatch.setattr(history_service, "validate_symbol_exchange", lambda s, e: (True, None))
    monkeypatch.setattr(history_service, "import_broker_module", lambda _b: fake_module)

    ok, resp, status = history_service.get_history_with_auth(
        "tok", None, "dhan", "NIFTY", "NSE_INDEX", "5s", "2026-12-04", "2026-12-04"
    )
    assert ok is True
    assert status == 200
    assert len(resp["data"]) == 2

    # When no data is stored for another symbol, returns empty 200 so live chart still opens
    ok_empty, resp_empty, status_empty = history_service.get_history_with_auth(
        "tok", None, "dhan", "BANKNIFTY", "NSE_INDEX", "5s", "2026-12-04", "2026-12-04"
    )
    assert ok_empty is True
    assert status_empty == 200
    assert resp_empty["data"] == []


def test_seconds_recorder_aggregates_and_flushes(isolated_duckdb, monkeypatch):
    rec = seconds_recorder_service.SecondsRecorderService()
    monkeypatch.setattr(rec, "get_config", lambda: {"fill_empty_seconds": False, "save_raw_ticks": False, "symbols": []})
    rec._subscribed_keys.add(("NFO", "NIFTY26DECFUT", "Quote"))

    base_ms = 1796355900_000  # exact second boundary
    rec._on_market_data({"symbol": "NIFTY26DECFUT", "exchange": "NFO", "data": {"ltp": 24100.0, "volume": 1000, "oi": 50000, "timestamp": base_ms}})
    rec._on_market_data({"symbol": "NIFTY26DECFUT", "exchange": "NFO", "data": {"ltp": 24105.0, "volume": 1025, "oi": 50010, "timestamp": base_ms + 400}})
    rec._on_market_data({"symbol": "NIFTY26DECFUT", "exchange": "NFO", "data": {"ltp": 24098.0, "volume": 1040, "oi": 50020, "timestamp": base_ms + 1100}})

    rec._flush_all(force_open=True)

    df = historify_db.get_ohlcv("NIFTY26DECFUT", "NFO", "1s")
    assert len(df) == 2
    assert df.iloc[0]["open"] == 24100.0
    assert df.iloc[0]["high"] == 24105.0
    assert df.iloc[0]["close"] == 24105.0
    assert df.iloc[0]["volume"] == 25
    assert df.iloc[1]["open"] == 24098.0
    assert df.iloc[1]["volume"] == 15


def test_resolve_option_entry_formats_expiry_without_hyphens(monkeypatch):
    from services import expiry_service, option_symbol_service

    # The recorder picks the nearest unexpired expiry, so a hardcoded date is a
    # test that passes today and fails tomorrow. The list is built from today.
    today = datetime.now(seconds_recorder_service._IST).date()
    nearest = today + timedelta(days=1)
    later = today + timedelta(days=8)
    dates = [nearest.strftime("%d-%b-%y").upper(), later.strftime("%d-%b-%y").upper()]
    expiry_code = nearest.strftime("%d%b%y").upper()
    symbol = f"NIFTY{expiry_code}26100CE"

    captured = {}

    monkeypatch.setattr(
        expiry_service,
        "get_expiry_dates",
        lambda sym, exch, kind: (True, {"data": dates}, 200),
    )

    def fake_get_option_symbol(**kwargs):
        captured.update(kwargs)
        return True, {"symbol": symbol}, 200

    monkeypatch.setattr(option_symbol_service, "get_option_symbol", fake_get_option_symbol)

    entry = {
        "id": "nifty-atm-ce",
        "kind": "auto_opt",
        "underlying": "NIFTY",
        "exchange": "NFO",
        "offset": "ATM",
        "option_type": "CE",
    }
    sym, err = seconds_recorder_service._resolve_option_entry(
        entry, api_key="test-key", spot_ltp_map={"NSE_INDEX:NIFTY": 26100.0}
    )
    assert err is None
    assert sym == symbol
    assert captured["expiry_date"] == expiry_code


def test_save_seconds_recorder_config_upsert(isolated_duckdb):
    cfg1 = {
        "auto_enabled": True,
        "market_hours_only": True,
        "market_start": "09:15",
        "market_end": "15:30",
        "fill_empty_seconds": False,
        "save_raw_ticks": False,
        "symbols": [{"id": "nifty-spot", "kind": "symbol", "symbol": "NIFTY", "exchange": "NSE_INDEX", "enabled": True}],
    }
    saved1 = historify_db.save_seconds_recorder_config(cfg1)
    assert len(saved1["symbols"]) == 1

    # Second call triggers ON CONFLICT (id) DO UPDATE
    cfg2 = {
        **cfg1,
        "symbols": [
            *cfg1["symbols"],
            {"id": "opt1", "kind": "symbol", "symbol": "NIFTY08DEC2626100CE", "exchange": "NFO", "enabled": True},
        ],
    }
    saved2 = historify_db.save_seconds_recorder_config(cfg2)
    assert len(saved2["symbols"]) == 2
    assert saved2["symbols"][1]["symbol"] == "NIFTY08DEC2626100CE"


def test_custom_2s_schema_and_aggregation(isolated_duckdb):
    from restx_api.data_schemas import HistorySchema

    loaded = HistorySchema().load(
        {
            "apikey": "test-key",
            "symbol": "NIFTY",
            "exchange": "NSE_INDEX",
            "interval": "2s",
            "start_date": "2026-12-04",
            "end_date": "2026-12-04",
        }
    )
    assert loaded["interval"] == "2s"

    opening = epoch("2026-12-04T03:45:00")
    rows = [
        {"timestamp": opening + i, "open": 24000.0 + i, "high": 24001.0 + i, "low": 23999.0, "close": 24000.5 + i, "volume": 10, "oi": 0}
        for i in range(6)
    ]
    historify_db.upsert_market_data(pd.DataFrame(rows), "NIFTY", "NSE_INDEX", "1s")
    df_2s = historify_db.get_ohlcv("NIFTY", "NSE_INDEX", "2s")
    assert len(df_2s) == 3
    assert df_2s["timestamp"].tolist() == [opening, opening + 2, opening + 4]


def test_nearest_strike_multiples_and_default_config():
    nifty = seconds_recorder_service._nearest_strike_multiples(25681.35, step=100, count=10)
    assert nifty == [25200, 25300, 25400, 25500, 25600, 25700, 25800, 25900, 26000, 26100]

    banknifty = seconds_recorder_service._nearest_strike_multiples(64118.75, step=500, count=10)
    assert banknifty == [62000, 62500, 63000, 63500, 64000, 64500, 65000, 65500, 66000, 66500]

    cfg = seconds_recorder_service.default_recorder_config()
    assert cfg["fill_empty_seconds"] is True
    assert len(cfg["symbols"]) == 44
    nifty_opts = [s for s in cfg["symbols"] if s.get("kind") == "auto_strike" and s.get("underlying") == "NIFTY"]
    bn_opts = [s for s in cfg["symbols"] if s.get("kind") == "auto_strike" and s.get("underlying") == "BANKNIFTY"]
    assert len(nifty_opts) == 20
    assert all(s["strike_step"] == 100 for s in nifty_opts)
    assert len(bn_opts) == 20
    assert all(s["strike_step"] == 500 for s in bn_opts)


def test_resolve_strike_ladder_and_fill_empty_seconds(isolated_duckdb, monkeypatch):
    rec = seconds_recorder_service.SecondsRecorderService()

    sample_entries = [
        {
            "id": f"nifty-step100-{idx}-{side.lower()}",
            "kind": "auto_strike",
            "underlying": "NIFTY",
            "strike_step": 100,
            "ladder_count": 10,
            "ladder_index": idx,
            "option_type": side,
            "symbol": "",
            "exchange": "NFO",
            "enabled": True,
        }
        for idx in range(10)
        for side in ("CE", "PE")
    ]
    monkeypatch.setattr(
        rec,
        "get_config",
        lambda: {"fill_empty_seconds": True, "save_raw_ticks": False, "symbols": sample_entries},
    )

    from database import symbol as symbol_mod
    from services import expiry_service

    monkeypatch.setattr(
        expiry_service,
        "get_expiry_dates",
        lambda sym, exch, kind: (True, {"data": ["08-DEC-26"]}, 200),
    )

    fake_rows = [
        SimpleNamespace(symbol=f"NIFTY08DEC26{s}{t}", strike=float(s), instrumenttype=t)
        for s in range(25000, 26550, 50)
        for t in ("CE", "PE")
    ]

    class FakeQuery:
        def filter(self, *args, **kwargs):
            return self

        def all(self):
            return fake_rows

    monkeypatch.setattr(symbol_mod.SymToken, "query", FakeQuery(), raising=False)
    monkeypatch.setattr(
        seconds_recorder_service,
        "_lookup_spot_ltp",
        lambda *args, **kwargs: 25681.0,
    )

    resolved = rec.resolve_all_entries()
    assert len(resolved) == 20
    assert all(r["resolve_error"] is None for r in resolved)
    syms = {r["resolved_symbol"] for r in resolved}
    assert "NIFTY08DEC2625200CE" in syms
    assert "NIFTY08DEC2626100PE" in syms
    assert "NIFTY08DEC2625650CE" not in syms  # only 100-pt multiples

    # Verify fill_empty_seconds=True fills quiet intermediate seconds
    rec._subscribed_keys.add(("NFO", "NIFTY08DEC2625700CE", "Quote"))
    base_ms = 1796355900_000
    rec._on_market_data({"symbol": "NIFTY08DEC2625700CE", "exchange": "NFO", "data": {"ltp": 150.0, "volume": 100, "timestamp": base_ms}})
    rec._on_market_data({"symbol": "NIFTY08DEC2625700CE", "exchange": "NFO", "data": {"ltp": 152.0, "volume": 120, "timestamp": base_ms + 4000}})
    rec._flush_all(force_open=True)

    df = historify_db.get_ohlcv("NIFTY08DEC2625700CE", "NFO", "1s")
    assert df["timestamp"].tolist() == [1796355900 + i for i in range(5)]
    assert df.iloc[1]["close"] == 150.0
    assert df.iloc[1]["volume"] == 0
    assert df.iloc[4]["close"] == 152.0



