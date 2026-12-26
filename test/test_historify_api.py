"""Exercise the registered API with a temporary DuckDB and no broker connection."""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from flask import Flask

from database import historify_db as db
from restx_api import api_v1_bp, historify
from services import historify_scheduler_service as schedules
from services import historify_service as service

ROOT = "/api/v1/historify/"
KEY = "fixture-key"
SYMBOL = {"symbol": "NIFTY", "exchange": "NSE_INDEX"}
DATES = {"from_date": "2026-03-22", "to_date": "2026-04-22"}


@pytest.fixture(scope="module")
def app():
    app = Flask(__name__)
    app.register_blueprint(api_v1_bp)
    return app


@pytest.fixture
def client(app, monkeypatch):
    monkeypatch.setattr(historify, "verify_api_key", lambda key: "user" if key == KEY else None)
    monkeypatch.setattr(
        historify, "find_user_by_exact_username", lambda name: SimpleNamespace(is_admin=True)
    )
    return app.test_client()


@pytest.fixture
def watchlist(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "HISTORIFY_DB_PATH", str(tmp_path / "local.duckdb"))
    monkeypatch.setattr(
        service,
        "get_symbol_info",
        lambda symbol, exchange: object() if symbol != "UNKNOWN" else None,
    )
    db.init_database()


def test_inventory_and_access(app, client, monkeypatch):
    inventory = json.loads(
        (Path(__file__).resolve().parents[1] / "evals/security/routes.json").read_text(
            encoding="utf-8"
        )
    )["routes"]
    routes = [r for r in app.url_map.iter_rules() if r.rule.startswith(ROOT)]
    assert len(routes) == 7
    monkeypatch.setattr(
        historify, "find_user_by_exact_username", lambda name: SimpleNamespace(is_admin=False)
    )
    for route in routes:
        assert inventory[f"{route.endpoint} {route.rule}"]["auth"] == "api_key"
        assert client.post(route.rule, json={}).status_code == 400
        for key in ("invalid", KEY):
            assert client.post(route.rule, json={"apikey": key}).status_code == 403


def test_round_trip(client, watchlist, monkeypatch):
    def post(path, **params):
        response = client.post(ROOT + path, json={"apikey": KEY, **params})
        assert response.status_code == 200, response.json
        return response.json

    post("watchlist/add", **SYMBOL)
    result = post(
        "watchlist/bulk",
        symbols=[{"symbol": s, "exchange": "NSE"} for s in ("SBIN", "INFY", "UNKNOWN")],
    )
    assert result["added"] == 2 and len(result["failed"]) == 1
    assert post("watchlist/list")["count"] == 3
    post("watchlist/remove", symbol="SBIN", exchange="NSE")
    assert post("watchlist/list")["count"] == 2
    submit = Mock()
    monkeypatch.setattr(service._job_executor, "submit", submit)
    job = post("download", **DATES, data_interval="daily", incremental=True)
    job_id = job["job_id"]
    try:
        submit.assert_called_once_with(service._process_download_job, job_id, KEY)
        record = db.get_download_job(job_id)
        assert record and record["interval"] == "D" and json.loads(record["config"])["incremental"]
        assert KEY not in repr(record)
        status = post("jobs/status", job_id=job_id)["job"]
        assert status["total_symbols"] == 2 and "config" not in status
    finally:
        service._cleanup_job(job_id)


@pytest.mark.parametrize(
    "path,params",
    [
        ("watchlist/add", {"symbol": "", "exchange": "NSE"}),
        ("watchlist/bulk", {"symbols": [SYMBOL] * 501}),
        ("watchlist/bulk", {"symbols": [{"symbol": "ABC"}]}),
        ("watchlist/list", {"username": "someone"}),
        ("download", {**DATES, "from_date": "2026-04-23"}),
        ("download", {**DATES, "incremental": "false"}),
        ("download", {**DATES, "to_date": "2026-02-30"}),
        ("download", {**DATES, "data_interval": "5m"}),
        ("jobs/status", {"job_id": "../secret"}),
        ("schedules/create", {"schedule_type": "daily", "run_time": "24:00"}),
        ("schedules/create", {"schedule_type": "daily", "run_time": "18:00", "lookback_days": 366}),
        ("schedules/create", {"schedule_type": "interval", "interval_value": 0}),
        ("schedules/create", {"schedule_type": "interval", "interval_value": True}),
        ("schedules/create", {"schedule_type": "daily", "interval_value": 1}),
    ],
)
def test_invalid(client, path, params):
    assert client.post(ROOT + path, json={"apikey": KEY, **params}).status_code == 400


def test_empty_and_missing(client, watchlist):
    assert client.post(ROOT + "download", json={"apikey": KEY, **DATES}).status_code == 400
    assert (
        client.post(ROOT + "jobs/status", json={"apikey": KEY, "job_id": "11111111"}).status_code
        == 404
    )


@pytest.mark.parametrize(
    "options",
    [
        {"schedule_type": "daily", "run_time": "18:00"},
        {"schedule_type": "interval", "interval_value": 2, "interval_unit": "hours"},
    ],
)
def test_schedule(client, monkeypatch, options):
    scheduler = Mock()
    scheduler.add_schedule.return_value = (True, "ok")
    monkeypatch.setattr(schedules, "get_historify_scheduler", lambda: scheduler)
    params = {"apikey": KEY, **options, "lookback_days": 1, "data_interval": "daily"}
    response = client.post(ROOT + "schedules/create", json=params)
    assert response.status_code == 200
    args = scheduler.add_schedule.call_args.kwargs
    assert args["schedule_id"] == response.json["schedule_id"]
    assert args["data_interval"] == "D" and args["time_of_day"] == options.get("run_time")
    assert args.get("interval_value") == options.get("interval_value")
    assert KEY not in repr(args)
    scheduler.scheduler.running = False
    assert client.post(ROOT + "schedules/create", json=params).status_code == 503
    scheduler.add_schedule.assert_called_once()


def test_persistent_schedule_uses_runtime_credentials(watchlist, client, monkeypatch):
    scheduler = schedules.get_historify_scheduler()
    clock = Mock(running=True)
    clock.get_job.return_value = None
    monkeypatch.setattr(scheduler, "_scheduler", clock)
    monkeypatch.setattr(scheduler, "_socketio", None)
    response = client.post(
        ROOT + "schedules/create",
        json={
            "apikey": KEY,
            "schedule_type": "daily",
            "run_time": "18:00",
            "lookback_days": 1,
        },
    )
    assert response.status_code == 200
    schedule_id = response.json["schedule_id"]
    row = db.get_schedule(schedule_id)
    assert row and row["time_of_day"] == "18:00" and row["data_interval"] == "D"
    assert KEY not in repr(row)
    assert clock.add_job.call_args.kwargs["args"] == [schedule_id]
    assert KEY not in repr(clock.add_job.call_args)
