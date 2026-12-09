"""Tests for database/backtest_archive_db.py and blueprints/backtest_archive.py."""

from __future__ import annotations

import pytest
from flask import Flask
from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.pool import StaticPool

import database.backtest_archive_db as db_mod
import utils.session as session_mod
from blueprints.backtest_archive import backtest_archive_bp


@pytest.fixture()
def archive_client(monkeypatch):
    url = "sqlite://"
    monkeypatch.setattr(db_mod, "BACKTEST_ARCHIVE_DATABASE_URL", url)
    test_engine = create_engine(
        url,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    test_session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=test_engine))
    monkeypatch.setattr(db_mod, "engine", test_engine)
    monkeypatch.setattr(db_mod, "SessionLocal", test_session)
    monkeypatch.setattr(session_mod, "is_session_valid", lambda: True)
    db_mod.reset_db_for_tests()
    db_mod.init_backtest_archive_db()

    app = Flask(__name__)
    app.secret_key = "test-secret"
    app.register_blueprint(backtest_archive_bp)

    @app.before_request
    def _auth():
        from flask import session

        session["logged_in"] = True
        session["user"] = "tester"

    client = app.test_client()
    yield client
    test_session.remove()
    test_engine.dispose()


def _sample_run(
    *,
    strategy_file="MA_DualMode_ADX.oscript",
    symbol="NIFTY08DEC2625650PE",
    exchange="NFO",
    interval="1m",
    net_profit=12500.0,
    return_percent=12.5,
    win_rate=60.0,
    profit_factor=1.8,
    trade_count=10,
    max_drawdown=-2400.0,
    created_at=1700000000000,
    notes="",
    tags=None,
):
    return {
        "strategyFile": strategy_file,
        "strategyName": strategy_file.replace(".oscript", ""),
        "symbol": symbol,
        "exchange": exchange,
        "interval": interval,
        "startDate": "2026-12-01",
        "endDate": "2026-12-04",
        "barCount": 1200,
        "ranMs": 42.5,
        "createdAt": created_at,
        "summary": {
            "netProfit": net_profit,
            "returnPercent": return_percent,
            "grossProfit": max(0.0, net_profit) + 3000.0,
            "grossLoss": -3000.0 if net_profit >= 0 else net_profit - 3000.0,
            "tradeCount": trade_count,
            "winRate": win_rate,
            "profitFactor": profit_factor,
            "expectancy": net_profit / trade_count if trade_count else 0.0,
            "maxDrawdown": max_drawdown,
        },
        "inputs": {"tradeValue": 100000, "baseLen": 50},
        "declared": {"capital": 900000, "currency": "INR", "pyramiding": 1},
        "contract": {"currency": "INR", "tickSize": 0.05, "lotSize": 65, "pointValue": 1},
        "instrument": {"timezone": "Asia/Kolkata", "interval": interval},
        "trades": [
            {
                "index": 1,
                "side": "long",
                "units": 400,
                "openedAt": 1700000000000,
                "closedAt": 1700000300000,
                "entryPrice": 240.0,
                "exitPrice": 250.0,
                "netProfit": net_profit,
            }
        ],
        "equity": [{"time": 1700000000000, "equity": 900000 + net_profit, "drawdown": max_drawdown}],
        "notes": notes,
        "tags": tags or [],
    }


def test_save_filter_detail_update_delete(archive_client):
    # Save 3 runs: 2 NIFTY option contracts (profit, loss) + 1 BANKNIFTY (breakeven)
    r1 = archive_client.post(
        "/backtest-archive/api/runs",
        json=_sample_run(
            strategy_file="MA_DualMode_ADX.oscript",
            symbol="NIFTY08DEC2625650PE",
            net_profit=14500.0,
            win_rate=0.65,
            created_at=1700000100000,
            notes="Morning trend worked cleanly",
            tags=["trend", "nifty"],
        ),
    )
    assert r1.status_code == 200
    run1_id = r1.get_json()["run"]["id"]

    r2 = archive_client.post(
        "/backtest-archive/api/runs",
        json=_sample_run(
            strategy_file="EMA50_EMA5_ADX.oscript",
            symbol="NIFTY08DEC2625600CE",
            interval="3s",
            net_profit=-4200.0,
            return_percent=-0.042,
            win_rate=0.35,
            profit_factor=0.65,
            created_at=1700000200000,
            notes="Choppy range",
        ),
    )
    assert r2.status_code == 200
    run2_id = r2.get_json()["run"]["id"]

    r3 = archive_client.post(
        "/backtest-archive/api/runs",
        json=_sample_run(
            strategy_file="MA_DualMode_ADX.oscript",
            symbol="BANKNIFTY25DEC2664000CE",
            interval="5m",
            net_profit=0.0,
            return_percent=0.0,
            win_rate=0.50,
            created_at=1700000300000,
        ),
    )
    assert r3.status_code == 200

    # List all + aggregates + facets
    all_res = archive_client.get("/backtest-archive/api/runs").get_json()
    assert all_res["status"] == "success"
    assert all_res["total"] == 3
    assert all_res["aggregates"]["profitableRuns"] == 1
    assert all_res["aggregates"]["losingRuns"] == 1
    assert all_res["aggregates"]["breakevenRuns"] == 1
    assert set(all_res["facets"]["strategies"]) == {
        "EMA50_EMA5_ADX.oscript",
        "MA_DualMode_ADX.oscript",
    }
    assert "NIFTY" in all_res["facets"]["underlyings"]
    assert "BANKNIFTY" in all_res["facets"]["underlyings"]

    # Filter by underlying NIFTY matches both option contracts
    nifty_res = archive_client.get("/backtest-archive/api/runs?security=NIFTY").get_json()
    assert nifty_res["total"] == 2

    # Filter by exact option contract + profitable
    exact_res = archive_client.get(
        "/backtest-archive/api/runs?security=NIFTY08DEC2625650PE&pnl=profit"
    ).get_json()
    assert exact_res["total"] == 1
    assert exact_res["runs"][0]["id"] == run1_id

    # Filter by strategy + loss
    loss_res = archive_client.get(
        "/backtest-archive/api/runs?strategy=EMA50_EMA5_ADX.oscript&pnl=loss"
    ).get_json()
    assert loss_res["total"] == 1
    assert loss_res["runs"][0]["id"] == run2_id

    # Full detail endpoint includes trades and equity
    detail = archive_client.get(f"/backtest-archive/api/runs/{run1_id}").get_json()
    assert detail["status"] == "success"
    assert len(detail["run"]["trades"]) == 1
    assert len(detail["run"]["equity"]) == 1

    # Update favorite & notes, then filter favorites=true
    upd = archive_client.patch(
        f"/backtest-archive/api/runs/{run1_id}",
        json={"isFavorite": True, "notes": "Best setup so far", "tags": ["winner"]},
    )
    assert upd.status_code == 200
    fav_res = archive_client.get("/backtest-archive/api/runs?favorites=true").get_json()
    assert fav_res["total"] == 1
    assert fav_res["runs"][0]["notes"] == "Best setup so far"

    # Delete run2 and verify count
    del_res = archive_client.delete(f"/backtest-archive/api/runs/{run2_id}")
    assert del_res.status_code == 200
    assert archive_client.get("/backtest-archive/api/runs").get_json()["total"] == 2


def test_global_deduplication_and_cleanup(archive_client):
    first = archive_client.post(
        "/backtest-archive/api/runs",
        json=_sample_run(
            strategy_file="MA_DualMode_ADX.oscript",
            symbol="NIFTY08DEC2625650PE",
            net_profit=12500.0,
            created_at=1700000000000,
        ),
    )
    assert first.status_code == 200
    first_run = first.get_json()["run"]
    assert first_run["deduplicated"] is False

    # Re-run exact same backtest 10 hours later -> deduplicated, still only 1 row!
    repeat = archive_client.post(
        "/backtest-archive/api/runs",
        json=_sample_run(
            strategy_file="MA_DualMode_ADX.oscript",
            symbol="NIFTY08DEC2625650PE",
            net_profit=12500.0,
            created_at=1700036000000,
        ),
    )
    assert repeat.status_code == 200
    repeat_run = repeat.get_json()["run"]
    assert repeat_run["deduplicated"] is True
    assert repeat_run["id"] == first_run["id"]
    assert archive_client.get("/backtest-archive/api/runs").get_json()["total"] == 1

    # Different input parameter -> distinct archived run
    changed = _sample_run(
        strategy_file="MA_DualMode_ADX.oscript",
        symbol="NIFTY08DEC2625650PE",
        net_profit=12500.0,
        created_at=1700037000000,
    )
    changed["inputs"] = {"tradeValue": 200000, "baseLen": 50}
    diff_res = archive_client.post("/backtest-archive/api/runs", json=changed)
    assert diff_res.status_code == 200
    assert diff_res.get_json()["run"]["deduplicated"] is False
    assert archive_client.get("/backtest-archive/api/runs").get_json()["total"] == 2

    # Inject a manual legacy duplicate row directly in DB and verify /api/deduplicate removes it
    db = db_mod.SessionLocal()
    try:
        orig = db.query(db_mod.BacktestArchiveRun).filter_by(id=first_run["id"]).first()
        dup = db_mod.BacktestArchiveRun(
            id="bt_legacy_dup",
            strategy_file=orig.strategy_file,
            strategy_name=orig.strategy_name,
            symbol=orig.symbol,
            underlying=orig.underlying,
            exchange=orig.exchange,
            interval=orig.interval,
            start_date=orig.start_date,
            end_date=orig.end_date,
            currency=orig.currency,
            bar_count=orig.bar_count,
            ran_ms=orig.ran_ms,
            net_profit=orig.net_profit,
            return_percent=orig.return_percent,
            gross_profit=orig.gross_profit,
            gross_loss=orig.gross_loss,
            trade_count=orig.trade_count,
            win_rate=orig.win_rate,
            profit_factor=orig.profit_factor,
            expectancy=orig.expectancy,
            max_drawdown=orig.max_drawdown,
            max_drawdown_percent=orig.max_drawdown_percent,
            max_run_up=orig.max_run_up,
            capital=orig.capital,
            is_favorite=False,
            trigger_source="auto",
            fingerprint="stale_old_fingerprint",
            notes="",
            tags_json="[]",
            summary_json=orig.summary_json,
            inputs_json=orig.inputs_json,
            declared_json=orig.declared_json,
            contract_json=orig.contract_json,
            instrument_json=orig.instrument_json,
            trades_json=orig.trades_json,
            equity_json=orig.equity_json,
            created_at=1699999000000,
            updated_at=1699999000000,
        )
        db.add(dup)
        db.commit()
    finally:
        db.close()

    assert archive_client.get("/backtest-archive/api/runs").get_json()["total"] == 3
    dedup_resp = archive_client.post("/backtest-archive/api/deduplicate")
    assert dedup_resp.status_code == 200
    assert dedup_resp.get_json()["removed"] == 1
    assert archive_client.get("/backtest-archive/api/runs").get_json()["total"] == 2
