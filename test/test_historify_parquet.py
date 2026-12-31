"""Historify writes candles to Parquet and reads them back the same.

``pyarrow`` does both. A file that a trader imports may come from anyone, so the
release that reads it must hold the fixed Brotli decoder (GHSA-9v8h-qqgm-4m35).
"""

import tempfile

import pandas as pd
import pyarrow
import pytest

from database import historify_db

START = 1790827200
CANDLES = pd.DataFrame(
    {
        "timestamp": [START + 60 * i for i in range(500)],
        "open": [100.05 + i / 20 for i in range(500)],
        "high": [101.10 + i / 20 for i in range(500)],
        "low": [99.95 + i / 20 for i in range(500)],
        "close": [100.55 + i / 20 for i in range(500)],
        "volume": [1000 + i for i in range(500)],
        "oi": [75 * i for i in range(500)],
    }
)
PRICES = ["open", "high", "low", "close"]


@pytest.fixture
def historify(monkeypatch, tmp_path):
    monkeypatch.setattr(historify_db, "HISTORIFY_DB_PATH", str(tmp_path / "historify.duckdb"))
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    historify_db.init_database()
    return historify_db


def stored(historify, symbol):
    frame = historify.get_ohlcv(symbol, "NSE", "1m")
    return frame[list(CANDLES.columns)].reset_index(drop=True)


def test_the_installed_release_holds_the_fixed_decoder():
    major, minor, patch = (int(part) for part in pyarrow.__version__.split(".")[:3])
    assert (major, minor, patch) >= (26, 0, 1)


@pytest.mark.parametrize("compression", ["zstd", "snappy", "gzip", "none"])
def test_exported_candles_come_back_the_same(historify, tmp_path, compression):
    historify.upsert_market_data(CANDLES.copy(), "SBIN", "NSE", "1m")
    path = str(tmp_path / "out.parquet")

    done, message, count = historify.export_to_parquet(
        path, [{"symbol": "SBIN", "exchange": "NSE"}], "1m", compression=compression
    )
    assert done and count == len(CANDLES), message
    done, message, count = historify.import_from_parquet(path, "COPY", "NSE", "1m")
    assert done and count == len(CANDLES), message

    pd.testing.assert_frame_equal(stored(historify, "COPY"), CANDLES, check_dtype=False)


@pytest.mark.parametrize("compression", ["brotli", "zstd", "lz4"])
def test_a_file_of_another_program_is_read(historify, tmp_path, compression):
    path = str(tmp_path / "in.parquet")
    CANDLES.drop(columns="oi").to_parquet(path, compression=compression, index=False)

    done, message, count = historify.import_from_parquet(path, "INFY", "NSE", "1m")

    assert done and count == len(CANDLES), message
    pd.testing.assert_frame_equal(
        stored(historify, "INFY")[PRICES], CANDLES[PRICES], check_dtype=False
    )


def test_a_damaged_file_is_refused(historify, tmp_path):
    path = tmp_path / "damaged.parquet"
    CANDLES.to_parquet(path, compression="brotli", index=False)
    content = bytearray(path.read_bytes())
    content[4:204] = bytes(200)
    path.write_bytes(bytes(content))

    done, _, count = historify.import_from_parquet(str(path), "BAD", "NSE", "1m")

    assert not done and count == 0
    assert historify.get_ohlcv("BAD", "NSE", "1m").empty
