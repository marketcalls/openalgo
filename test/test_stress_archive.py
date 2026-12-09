"""Tests for db/stress_archive.db persistence and multi-batch sweep collation."""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.pool import StaticPool

from database import stress_archive_db


@pytest.fixture()
def isolated_stress_db(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    session_factory = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(stress_archive_db, "engine", engine)
    monkeypatch.setattr(stress_archive_db, "SessionLocal", session_factory)
    monkeypatch.setattr(stress_archive_db, "STRESS_ARCHIVE_DATABASE_URL", "sqlite://")
    stress_archive_db.reset_db_for_tests()
    stress_archive_db.init_stress_archive_db()
    yield
    session_factory.remove()


def test_save_robustness_filter_update_and_delete(isolated_stress_db):
    saved = stress_archive_db.save_stress_run(
        {
            "kind": "robustness",
            "contextKey": "ctx_rob_1",
            "strategyFile": "MA_DualMode_ADX.oscript",
            "strategyHash": "sha256:abc123",
            "symbol": "NIFTY08DEC2625650PE",
            "exchange": "NFO",
            "interval": "1m",
            "startDate": "2026-11-01",
            "endDate": "2026-12-05",
            "currency": "INR",
            "barCount": 1200,
            "grade": "Robust",
            "score": 88,
            "breakEvenSlippage": 4.2,
            "baselineNetProfit": 5400.0,
            "comboCount": 10,
            "inputs": {"baseLen": 50},
            "payload": {"scorecard": {"grade": "Robust", "score": 88}},
        }
    )
    assert saved["id"].startswith("st_")
    assert saved["underlying"] == "NIFTY"
    assert saved["grade"] == "Robust"

    listed = stress_archive_db.list_stress_runs(kind="robustness", security="NIFTY")
    assert listed["total"] == 1
    assert listed["runs"][0]["score"] == 88

    updated = stress_archive_db.update_stress_run(
        saved["id"], {"isFavorite": True, "notes": "Strong across regimes", "tags": ["nifty", "ema"]}
    )
    assert updated is not None
    assert updated["isFavorite"] is True
    assert updated["tags"] == ["nifty", "ema"]

    assert stress_archive_db.delete_stress_run(saved["id"]) is True
    assert stress_archive_db.list_stress_runs()["total"] == 0


def test_sweep_collation_across_batches_and_context_isolation(isolated_stress_db):
    ctx_a = "ctx_hash_v1"
    ctx_b = "ctx_hash_v2_edited_script"

    # Batch 1: 4 combinations
    batch1 = [
        {"values": {"fast": 2, "slow": 10}, "ok": True, "netProfit": 100, "tradeCount": 10, "maxDrawdown": 50},
        {"values": {"fast": 3, "slow": 10}, "ok": True, "netProfit": 300, "tradeCount": 12, "maxDrawdown": 60},
        {"values": {"fast": 2, "slow": 12}, "ok": True, "netProfit": 150, "tradeCount": 11, "maxDrawdown": 45},
        {"values": {"fast": 3, "slow": 12}, "ok": True, "netProfit": 420, "tradeCount": 14, "maxDrawdown": 70},
    ]
    run1 = stress_archive_db.save_stress_run(
        {
            "kind": "sweep",
            "contextKey": ctx_a,
            "strategyFile": "ema_cross.oscript",
            "strategyHash": "sha256:v1",
            "symbol": "RELIANCE",
            "exchange": "NSE",
            "interval": "5m",
            "startDate": "2026-10-01",
            "endDate": "2026-12-01",
            "barCount": 900,
            "axes": [
                {"key": "fast", "label": "Fast", "values": [2, 3]},
                {"key": "slow", "label": "Slow", "values": [10, 12]},
            ],
            "cells": batch1,
            "payload": {},
        }
    )
    assert run1["comboCount"] == 4
    assert run1["bestNetProfit"] == 420.0

    # Batch 2: overlaps (3,10) & (3,12), adds (4,10) & (4,12) on same ctx_a
    batch2 = [
        {"values": {"fast": 3, "slow": 10}, "ok": True, "netProfit": 300, "tradeCount": 12, "maxDrawdown": 60},
        {"values": {"fast": 4, "slow": 10}, "ok": True, "netProfit": 550, "tradeCount": 15, "maxDrawdown": 55},
        {"values": {"fast": 3, "slow": 12}, "ok": True, "netProfit": 420, "tradeCount": 14, "maxDrawdown": 70},
        {"values": {"fast": 4, "slow": 12}, "ok": True, "netProfit": 250, "tradeCount": 9, "maxDrawdown": 80},
    ]
    run2 = stress_archive_db.save_stress_run(
        {
            "kind": "sweep",
            "contextKey": ctx_a,
            "strategyFile": "ema_cross.oscript",
            "strategyHash": "sha256:v1",
            "symbol": "RELIANCE",
            "exchange": "NSE",
            "interval": "5m",
            "startDate": "2026-10-01",
            "endDate": "2026-12-01",
            "barCount": 900,
            "axes": [
                {"key": "fast", "label": "Fast", "values": [3, 4]},
                {"key": "slow", "label": "Slow", "values": [10, 12]},
            ],
            "cells": batch2,
            "payload": {},
        }
    )

    assert run2["comboCount"] == 6
    assert run2["bestNetProfit"] == 550.0

    detail = stress_archive_db.get_stress_run(run2["id"])
    assert detail is not None
    assert len(detail["cells"]) == 6
    fast_axis = next(a for a in detail["axes"] if a["key"] == "fast")
    assert fast_axis["values"] == [2, 3, 4]

    # Different contextKey (e.g. modified strategyHash) stays strictly isolated
    stress_archive_db.save_stress_run(
        {
            "kind": "sweep",
            "contextKey": ctx_b,
            "strategyFile": "ema_cross.oscript",
            "strategyHash": "sha256:v2",
            "symbol": "RELIANCE",
            "exchange": "NSE",
            "interval": "5m",
            "startDate": "2026-10-01",
            "endDate": "2026-12-01",
            "barCount": 900,
            "axes": [{"key": "fast", "label": "Fast", "values": [5]}],
            "cells": [{"values": {"fast": 5, "slow": 15}, "ok": True, "netProfit": 999, "tradeCount": 5, "maxDrawdown": 10}],
            "payload": {},
        }
    )
    assert len(stress_archive_db.get_collated_cells(ctx_a)) == 6
    assert len(stress_archive_db.get_collated_cells(ctx_b)) == 1

    cleared = stress_archive_db.clear_collated_cells(ctx_a)
    assert cleared == 6
    assert len(stress_archive_db.get_collated_cells(ctx_a)) == 0
