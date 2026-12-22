"""The latency monitor names the wait for the broker's limit and counts every broker call."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from flask import Flask
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.pool import NullPool

from blueprints.latency import generate_csv
from broker.flattrade.api import data as flattrade_data
from database import latency_db
from services import basket_order_service
from utils import broker_timing, latency_monitor
from utils.httpx_client import _BrokerClient
from utils.order_priority_limiter import OrderPriorityLimiter

ROOT = Path(__file__).resolve().parents[1]
OLD_TABLE = """
CREATE TABLE order_latency (
    id INTEGER PRIMARY KEY, timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
    order_id VARCHAR(100) NOT NULL, user_id INTEGER, broker VARCHAR(50), symbol VARCHAR(50),
    order_type VARCHAR(20), rtt_ms FLOAT, validation_latency_ms FLOAT, response_latency_ms FLOAT,
    overhead_ms FLOAT, total_latency_ms FLOAT NOT NULL, request_body JSON, response_body JSON,
    status VARCHAR(20), error VARCHAR(500)
)
"""
OLD_ROW = (
    "INSERT INTO order_latency (id, order_id, order_type, rtt_ms, overhead_ms, total_latency_ms)"
    " VALUES (7, 'A1', 'PLACE', 36, 9564, 9600)"
)


@pytest.fixture
def recorded(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    """What each tracked request stored, in place of writing it."""
    rows: list[dict] = []
    monkeypatch.setattr(
        latency_monitor,
        "_latency_log_executor",
        SimpleNamespace(submit=lambda _log, *args: rows.append(args[5])),
    )
    return rows


def _request(view) -> None:
    app = Flask(__name__)
    app.secret_key = "test"  # noqa: S105  a throwaway app, not a credential
    app.add_url_rule(
        "/order", "order", latency_monitor.track_latency("PLACE")(view), methods=["POST"]
    )
    app.testing = True
    app.test_client().post("/order", json={"symbol": "SBIN"})


def _answer(_request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={})


def test_every_broker_call_is_added_and_the_wait_is_apart(recorded, monkeypatch) -> None:
    ticks = iter([10.0, 10.040, 20.0, 20.050, 30.0, 30.036, 40.0])
    monkeypatch.setattr(broker_timing, "time", SimpleNamespace(monotonic=lambda: next(ticks)))
    monkeypatch.setattr(latency_monitor.LatencyTracker, "get_total_time", lambda self: 5226.0)

    def view():
        client = _BrokerClient(transport=httpx.MockTransport(_answer))
        for _ in range(3):
            client.send(httpx.Request("POST", "https://broker.invalid/"))
        broker_timing.add_queue_wait(5.0)
        return {"orderid": "1"}, 200

    _request(view)

    [row] = recorded
    assert row["broker_calls"] == 3
    assert row["rtt"] == pytest.approx(126.0)
    assert row["queue_wait"] == pytest.approx(5000.0)
    assert row["overhead"] == pytest.approx(100.0)
    assert row["total"] == 5226.0


def test_a_broker_call_that_fails_is_still_broker_time(recorded) -> None:
    def fail(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("no answer")

    def view():
        with pytest.raises(httpx.ReadTimeout):
            _BrokerClient(transport=httpx.MockTransport(fail)).send(
                httpx.Request("POST", "https://broker.invalid/")
            )
        return {"message": "failed"}, 500

    _request(view)
    assert recorded[0]["broker_calls"] == 1


def test_a_request_with_no_counted_call_is_reported_as_before(recorded) -> None:
    _request(lambda: ({"orderid": "1"}, 200))
    [row] = recorded
    assert (row["broker_calls"], row["queue_wait"]) == (0, None)
    assert row["total"] == pytest.approx(row["rtt"] + row["overhead"])


def test_outside_a_tracked_request_nothing_is_counted() -> None:
    with broker_timing.broker_call():
        broker_timing.add_queue_wait(1.0)
    with Flask(__name__).test_request_context():
        broker_timing.add_queue_wait(1.0)
        started = broker_timing.start()
        assert (started.calls, started.queue_wait_ms) == (0, None)


def test_a_broker_that_measures_no_wait_is_not_reported_as_zero(recorded) -> None:
    """Only a limiter that reports its wait can say that there was none."""

    def call() -> None:
        _BrokerClient(transport=httpx.MockTransport(_answer)).get("https://broker.invalid/")

    def paced() -> tuple[dict, int]:
        OrderPriorityLimiter("test", 9, 110).acquire()
        call()
        return {"orderid": "1"}, 200

    def unmeasured() -> tuple[dict, int]:
        call()
        return {"orderid": "1"}, 200

    _request(paced)
    _request(unmeasured)
    assert recorded[0]["queue_wait"] == pytest.approx(0, abs=50)
    assert recorded[1]["queue_wait"] is None
    assert [row["broker_calls"] for row in recorded] == [1, 1]


def test_time_on_pool_threads_is_counted_once_and_on_the_right_side() -> None:
    """Three calls and three waits at once are one stretch of time each."""
    spent = broker_timing.BrokerTime()
    for end in (12.0, 12.5, 13.0):
        spent.add_wait((10.0, end))
        spent.add_call((end, end + 0.75))
    assert spent.calls == 3
    assert spent.broker_ms == pytest.approx(1750.0)
    assert spent.queue_wait_ms == pytest.approx(2000.0)


@pytest.mark.parametrize("use_async", [False, True], ids=["thread pool", "asyncio dev server"])
def test_the_quotes_of_one_request_count_their_waits(recorded, monkeypatch, use_async) -> None:
    limiter = OrderPriorityLimiter("test", 5, 110)
    monkeypatch.setenv("BROKER_API_KEY", "client:::key")
    monkeypatch.setattr(flattrade_data, "USE_ASYNC", use_async)
    monkeypatch.setattr(flattrade_data, "_apply_rate_limit", limiter.acquire)
    monkeypatch.setattr(flattrade_data, "_apply_rate_limit_async", limiter.acquire_async)
    for name in ("get_token", "get_br_symbol"):
        monkeypatch.setattr(flattrade_data, name, lambda *_a: "1")
    quote = httpx.MockTransport(lambda _r: httpx.Response(200, json={"stat": "Ok", "lp": "1"}))
    client = _BrokerClient(transport=quote)
    monkeypatch.setattr(flattrade_data, "get_httpx_client", lambda: client)
    async_client = httpx.AsyncClient
    monkeypatch.setattr(
        flattrade_data.httpx, "AsyncClient", lambda **_k: async_client(transport=quote)
    )
    symbols = [{"symbol": f"S{i}", "exchange": "NSE"} for i in range(10)]

    def view() -> tuple[dict, int]:
        answers = flattrade_data.BrokerData("token").get_multiquotes(symbols)
        assert all("data" in answer for answer in answers), answers
        return {"status": "success"}, 200

    _request(view)
    [row] = recorded
    assert row["broker_calls"] == 10
    assert row["queue_wait"] > 1800
    assert row["overhead"] < 1000
    assert row["rtt"] + row["queue_wait"] <= row["total"] + 1


def test_a_basket_counts_the_calls_of_its_pool_threads(recorded, monkeypatch) -> None:
    client = _BrokerClient(transport=httpx.MockTransport(_answer))

    def place(_order: dict, _token: str) -> tuple:
        client.post("https://broker.invalid/")
        return SimpleNamespace(status=200), {}, "1"

    monkeypatch.setattr(basket_order_service, "get_analyze_mode", lambda: False)
    monkeypatch.setattr(basket_order_service, "bus", SimpleNamespace(publish=lambda _event: None))
    monkeypatch.setattr(
        basket_order_service,
        "import_broker_module",
        lambda _broker: SimpleNamespace(place_order_api=place),
    )
    order = {"symbol": "SBIN", "exchange": "NSE", "action": "BUY", "quantity": "1"}

    def view() -> tuple:
        basket = {"strategy": "test", "orders": [dict(order) for _ in range(3)]}
        _ok, answer, code = basket_order_service.process_basket_order_with_auth(
            basket, "token", "zerodha", dict(basket)
        )
        return answer, code

    _request(view)
    assert recorded[0]["broker_calls"] == 3


def _old_database(path: Path) -> str:
    url = f"sqlite:///{path.as_posix()}"
    engine = create_engine(url, poolclass=NullPool)
    with engine.begin() as connection:
        connection.execute(text(OLD_TABLE))
        connection.execute(text(OLD_ROW))
    return url


def _row(url: str) -> dict:
    with create_engine(url, poolclass=NullPool).connect() as connection:
        return dict(connection.execute(text("SELECT * FROM order_latency")).mappings().one())


def test_starting_the_app_adds_the_columns_and_keeps_every_record(tmp_path) -> None:
    url = _old_database(tmp_path / "latency.db")
    before = _row(url)
    engine = create_engine(url, poolclass=NullPool)

    assert latency_db.add_missing_columns(engine, dry_run=True) == ["queue_wait_ms", "broker_calls"]
    assert _row(url) == before
    assert latency_db.add_missing_columns(engine) == ["queue_wait_ms", "broker_calls"]
    assert latency_db.add_missing_columns(engine) == []
    assert _row(url) == {**before, "queue_wait_ms": None, "broker_calls": None}


def test_an_old_database_that_cannot_be_written_does_not_stop_the_app(
    tmp_path, monkeypatch
) -> None:
    path = (tmp_path / "latency.db").as_posix()
    _old_database(tmp_path / "latency.db")
    read_only = create_engine(
        f"sqlite:///{path}",
        creator=lambda: sqlite3.connect(f"file:{path}?mode=ro", uri=True),
        poolclass=NullPool,
    )
    monkeypatch.setattr(latency_db, "latency_engine", read_only)
    monkeypatch.setattr(latency_db, "LATENCY_DATABASE_URL", f"sqlite:///{path}")
    session = scoped_session(sessionmaker(bind=read_only))
    monkeypatch.setattr(latency_db, "latency_session", session)
    monkeypatch.setattr("restx_api.api", SimpleNamespace(namespaces=[]))
    logged: list[str] = []
    monkeypatch.setattr(latency_db.logger, "exception", lambda message, *_a: logged.append(message))
    latency_monitor.init_latency_monitoring(Flask(__name__))
    session.remove()
    assert any("could not be upgraded" in message for message in logged)


def test_a_database_without_the_table_is_left_to_the_app(tmp_path) -> None:
    engine = create_engine(f"sqlite:///{(tmp_path / 'new.db').as_posix()}", poolclass=NullPool)
    assert latency_db.add_missing_columns(engine) == []
    assert inspect(engine).get_table_names() == []


def test_the_upgrade_script_can_run_twice(tmp_path) -> None:
    url = _old_database(tmp_path / "latency.db")
    script = [sys.executable, str(ROOT / "upgrade" / "migrate_latency_queue_wait.py")]
    env = {**os.environ, "LATENCY_DATABASE_URL": url}

    def run(*args: str) -> str:
        done = subprocess.run(  # noqa: S603  this repository's own script
            [*script, *args], env=env, cwd=ROOT, capture_output=True, text=True, timeout=120
        )
        assert done.returncode == 0, done.stdout + done.stderr
        return done.stdout

    assert "[TODO] queue_wait_ms, broker_calls" in run("--status")
    assert "queue_wait_ms" not in _row(url)
    assert "[OK] queue_wait_ms, broker_calls" in run()
    assert "[SKIP]" in run()
    assert _row(url)["rtt_ms"] == 36


def test_an_average_wait_leaves_out_records_that_did_not_measure_it() -> None:
    old = latency_db._Totals.from_row([1, 0, 36, 9564, None, 0, 9600, 0, 0, 0, 0, 0])
    assert old.figures()["avg_queue_wait"] is None

    old.add(latency_db._Totals.from_row([1, 0, 120, 20, 4000, 1, 4140, 0, 0, 0, 0, 0]))
    assert old.figures()["avg_queue_wait"] == 4000.0


def test_the_export_keeps_its_columns_and_adds_two_at_the_end() -> None:
    record = latency_db.OrderLatency(
        timestamp=datetime(2026, 12, 21, 4, 0, tzinfo=UTC),
        order_id="A1",
        order_type="PLACE",
        rtt_ms=36,
        overhead_ms=9564,
        total_latency_ms=9600,
    )
    header, row = generate_csv([record]).strip("\r\n").split("\r\n")
    assert header.endswith("Status,Error (if any),Waiting for Broker Limit (ms),Broker Calls")
    assert row.endswith(",36,9564,9600,,,,")
