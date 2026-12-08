"""Unit tests for Nifty Two Options config, state, and option execution logic."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import MagicMock

import pytz

from openscript_host.nifty_options_runner import (
    OptionExecutionController,
    select_expiry_ddmmmyy,
)
from services.nifty_options_config import validate_config

IST = pytz.timezone("Asia/Kolkata")


def test_validate_config_defaults_and_rejections():
    cfg, err = validate_config({"lots": 1, "product": "MIS"}, require_script_program=False)
    assert err is None
    assert cfg is not None
    assert cfg["lots"] == 1
    assert cfg["product"] == "MIS"
    assert cfg["expiry_rank"] == "current_week"

    bad, err = validate_config({"lots": 0}, require_script_program=False)
    assert bad is None
    assert "between 1 and 100" in (err or "")

    bad_bool, err = validate_config({"lots": True}, require_script_program=False)
    assert bad_bool is None
    assert "whole integer" in (err or "")

    bad_off, err = validate_config({"ce_offset": "ATM99"}, require_script_program=False)
    assert bad_off is None
    assert "ce_offset" in (err or "")


def test_select_expiry_ddmmmyy():
    today = IST.localize(datetime(2026, 12, 8, 9, 30))
    dates = ["01-DEC-26", "08-DEC-26", "15-DEC-26", "29-DEC-26", "05-JAN-27"]
    assert select_expiry_ddmmmyy(dates, "current_week", today) == "08DEC26"
    assert select_expiry_ddmmmyy(dates, "next_week", today) == "15DEC26"
    assert select_expiry_ddmmmyy(dates, "monthly", today) == "29DEC26"


def test_option_buying_and_spot_drift_exit(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "openscript_host.nifty_options_runner._in_hhmm_window",
        lambda *_args, **_kwargs: True,
    )
    monkeypatch.setattr(
        "openscript_host.nifty_options_runner._past_hhmm",
        lambda *_args, **_kwargs: False,
    )

    client = MagicMock()
    client.expiry.return_value = {"status": "success", "data": ["08-DEC-26", "15-DEC-26"]}
    client.optionsymbol.return_value = {
        "status": "success",
        "symbol": "NIFTY08DEC2625600CE",
        "exchange": "NFO",
        "lotsize": 65,
    }
    client.placeorder.return_value = {"status": "success", "orderid": "ORD-1", "mode": "analyze"}
    client.orderstatus.return_value = {
        "status": "success",
        "data": {"order_status": "complete", "average_price": 120.0},
    }

    state_file = tmp_path / "state.json"
    ctrl = OptionExecutionController(client, state_path=state_file)
    cfg, _ = validate_config({"lots": 1, "product": "MIS", "cooldown_seconds": 0}, require_script_program=False)
    assert cfg is not None

    # Bullish (+1) -> BUY 65 NIFTY08DEC2625600CE
    ctrl.handle_stance_transition(0, 1, cfg, 1796630100000)
    assert ctrl.state["active_leg"]["symbol"] == "NIFTY08DEC2625600CE"
    assert ctrl.state["active_leg"]["quantity"] == 65
    assert ctrl.state["active_leg"]["direction"] == "CE"

    # Even if optionsymbol would now return 25750CE due to spot drift, exit MUST sell 25600CE
    client.optionsymbol.return_value = {
        "status": "success",
        "symbol": "NIFTY08DEC2625750CE",
        "exchange": "NFO",
        "lotsize": 65,
    }
    client.placeorder.return_value = {"status": "success", "orderid": "ORD-2", "mode": "analyze"}
    client.orderstatus.return_value = {
        "status": "success",
        "data": {"order_status": "complete", "average_price": 150.0},
    }

    ctrl.handle_stance_transition(1, 0, cfg, 1796630400000)
    assert ctrl.state["active_leg"] is None
    last_call = client.placeorder.call_args.kwargs
    assert last_call["symbol"] == "NIFTY08DEC2625600CE"
    assert last_call["action"] == "SELL"
    assert last_call["quantity"] == 65
    assert ctrl.state["realized_pnl_today"] == 1950.0


def test_startup_reconcile_clears_flat_position(tmp_path):
    state_file = tmp_path / "state.json"
    client = MagicMock()
    client.positionbook.return_value = {"status": "success", "data": []}

    ctrl = OptionExecutionController(client, state_path=state_file)
    ctrl.state["active_leg"] = {
        "symbol": "NIFTY08DEC2625600CE",
        "exchange": "NFO",
        "quantity": 65,
    }
    ctrl.reconcile_startup()
    assert ctrl.state["active_leg"] is None
