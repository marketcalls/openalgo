"""Unit tests for Nifty Two Options config, state, and option execution logic."""

from __future__ import annotations

import json
from datetime import datetime
from unittest.mock import MagicMock

import pytz

from openscript_host.nifty_options_runner import (
    OptionExecutionController,
    collect_closed_bars,
    fetch_history_candles,
    select_expiry_ddmmmyy,
)
from services.nifty_options_config import validate_config
from services.nifty_options_service import list_oscript_strategies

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
    client.analyzerstatus.return_value = {
        "status": "success",
        "data": {"analyze_mode": False, "mode": "live"},
    }
    client.positionbook.return_value = {"status": "success", "data": []}

    ctrl = OptionExecutionController(client, state_path=state_file)
    ctrl.state["active_leg"] = {
        "symbol": "NIFTY08DEC2625600CE",
        "exchange": "NFO",
        "quantity": 65,
    }
    ctrl.reconcile_startup()
    assert ctrl.state["active_leg"] is None


_PROGRAM = {
    "meta": {"kind": "strategy", "title": "WaveTrend"},
    "inputs": [
        {
            "key": "useZones",
            "label": "Only enter in OB/OS zones",
            "kind": "bool",
            "default": ["b", True],
        },
        {
            "key": "n1",
            "label": "Channel length",
            "kind": "number",
            "default": ["n", 10],
            "min": 1,
            "max": 200,
            "step": 1,
        },
        {
            "key": "tradeWindow",
            "label": "Trading window",
            "kind": "string",
            "default": ["s", "0000-1530"],
        },
    ],
}


def _stage_program(tmp_path, monkeypatch) -> str:
    (tmp_path / "WaveTrend.oscript.program.json").write_text(json.dumps(_PROGRAM), encoding="utf-8")
    monkeypatch.setattr("services.nifty_options_config.SCRIPTS_DIR", tmp_path)
    monkeypatch.setattr("services.nifty_options_service.SCRIPTS_DIR", tmp_path)
    return "WaveTrend.oscript"


def test_script_inputs_are_unwrapped_from_the_tagged_default(tmp_path, monkeypatch):
    """A tagged default must become a value, not the text "b,false".

    The compiled program carries ``["b", true]``. Printing that pair into a text
    box saved ``"b,false"``, the engine refused it with OS6019 naming no field,
    and the strategy could not start at all.
    """
    script = _stage_program(tmp_path, monkeypatch)

    listed = list_oscript_strategies()
    inputs = {inp["key"]: inp for inp in listed[0]["inputs"]}
    assert inputs["useZones"]["type"] == "bool"
    assert inputs["useZones"]["default"] is True
    assert inputs["n1"]["type"] == "number"
    assert inputs["n1"]["default"] == 10
    assert inputs["tradeWindow"]["default"] == "0000-1530"

    bad, err = validate_config({"script_file": script, "script_inputs": {"useZones": "b,false"}})
    assert bad is None
    assert "Only enter in OB/OS zones" in (err or "")
    assert "true or false" in (err or "")

    ok, err = validate_config(
        {
            "script_file": script,
            "script_inputs": {"useZones": False, "n1": "20", "tradeWindow": "0915-1510"},
        }
    )
    assert err is None
    assert ok is not None
    assert ok["script_inputs"] == {
        "useZones": False,
        "n1": 20,
        "tradeWindow": "0915-1510",
    }

    out_of_range, err = validate_config({"script_file": script, "script_inputs": {"n1": 500}})
    assert out_of_range is None
    assert "Channel length" in (err or "")
    assert "at most 200" in (err or "")

    unknown, err = validate_config({"script_file": script, "script_inputs": {"nope": 1}})
    assert unknown is None
    assert "no setting called" in (err or "")


def test_runtime_paths_are_anchored_to_the_repository():
    """The files the page and the runner share must not depend on the process's
    working directory.

    They were relative, so a server started from another directory used a second
    strategies folder: a saved configuration looked lost, and the runner started
    by the page could not find its own script.
    """
    from pathlib import Path

    from services import nifty_options_config, nifty_options_service, nifty_options_state

    root = Path(__file__).resolve().parents[1]
    expected = {
        nifty_options_config.CONFIG_FILE: root / "strategies" / "nifty_options_config.json",
        nifty_options_config.SCRIPTS_DIR: root / "strategies" / "openscript",
        nifty_options_state.STATE_FILE: root / "strategies" / "nifty_options_state.json",
        nifty_options_state.COMMAND_FILE: root / "strategies" / "nifty_options_commands.json",
        nifty_options_service.LOGS_DIR: root / "log" / "strategies",
        nifty_options_service.RUNNER_SCRIPT: root / "openscript_host" / "nifty_options_runner.py",
    }
    for actual, want in expected.items():
        assert actual.is_absolute(), f"{actual} is relative and follows the working directory"
        assert actual == want


class _Feed:
    """A stand-in for LiveBars that records whether it was asked for bars."""

    def __init__(self, live: bool, bars: list) -> None:
        self.live = live
        self.bars = bars
        self.asked = 0

    def closed(self, now_ms: int) -> list:
        self.asked += 1
        return self.bars


def test_closed_bars_come_from_the_feed_once_it_is_up(monkeypatch):
    """With the feed up, a bar is taken the moment the feed closes it.

    The runner used to ignore the feed entirely and ask the broker for history
    on every poll, which was a history call every couple of seconds.
    """
    from openscript_host import nifty_options_runner as runner

    def never(*_args, **_kwargs):
        raise AssertionError("history was read while the live feed was up")

    monkeypatch.setattr(runner, "fetch_history_candles", never)
    feed = _Feed(True, ["feed-bar"])
    bars, _ = collect_closed_bars(feed, None, "5s", 5, 0, 1_000)
    assert bars == ["feed-bar"]
    assert feed.asked == 1


def test_history_fallback_is_read_once_per_bar_not_every_poll(monkeypatch):
    """A run without a feed reads history once a bar, not once a poll."""
    from openscript_host import nifty_options_runner as runner

    calls: list[str] = []

    def history(client, interval, days):
        calls.append(interval)
        return ["history-bar"]

    monkeypatch.setattr(runner, "fetch_history_candles", history)
    feed = _Feed(False, [])

    bars, last = collect_closed_bars(feed, None, "5s", 5, 0, 10_000_000)
    assert bars == ["history-bar"]
    assert calls == ["5s"]

    bars, last = collect_closed_bars(feed, None, "5s", 5, last, 10_001_000)
    assert bars == []
    assert calls == ["5s"]

    bars, last = collect_closed_bars(feed, None, "5s", 5, last, 10_006_001)
    assert bars == ["history-bar"]
    assert calls == ["5s", "5s"]


def test_history_is_read_at_the_interval_the_strategy_runs_on():
    """A 5s strategy must not be fed 1m bars.

    The warmup asked for 1m whenever the interval ended in s, and the live loop
    then stepped those 1m bars into an engine declared at 5s: the strategy
    traded on a cadence it was not configured for, with nothing saying so.
    """

    class _Client:
        def __init__(self) -> None:
            self.intervals: list[str] = []

        def history(self, **kwargs):
            self.intervals.append(kwargs["interval"])
            return {"message": "no data"}

    client = _Client()
    assert fetch_history_candles(client, "5s", 1) == []
    assert client.intervals == ["5s"]


def _trade_cfg(**overrides):
    cfg, err = validate_config(
        {"lots": 1, "product": "MIS", "cooldown_seconds": 0},
        require_script_program=False,
    )
    assert err is None and cfg is not None
    cfg.update(overrides)
    return cfg


def _client_for_a_ce_entry() -> MagicMock:
    client = MagicMock()
    client.expiry.return_value = {"status": "success", "data": ["08-DEC-26", "15-DEC-26"]}
    client.optionsymbol.return_value = {
        "status": "success",
        "symbol": "NIFTY08DEC2625600CE",
        "exchange": "NFO",
        "lotsize": 65,
    }
    client.placeorder.return_value = {"status": "success", "orderid": "ORD-1"}
    client.quotes.return_value = {"status": "success", "data": {"ltp": 118.5}}
    return client


def _open_a_leg(ctrl, cfg) -> None:
    ctrl.state["active_leg"] = {
        "direction": "CE",
        "symbol": "NIFTY08DEC2625600CE",
        "exchange": "NFO",
        "action": "BUY",
        "quantity": 65,
        "lots": 1,
        "lotsize": 65,
        "product": "MIS",
        "entry_price": 118.5,
        "entry_order_id": "ORD-OLD",
        "entered_at": "2026-12-09T09:20:00+05:30",
        "highest_ltp": 118.5,
    }
    ctrl._save()


def test_unconfirmed_entry_is_adopted_from_the_position_book(tmp_path, monkeypatch):
    """A buy whose status cannot be read must not be forgotten.

    The old path returned False on a status timeout before writing the leg, so
    a filled BUY left a real position with no stop, no target and no square-off.
    """
    monkeypatch.setattr(
        "openscript_host.nifty_options_runner._in_hhmm_window", lambda *_a, **_k: True
    )
    monkeypatch.setattr("openscript_host.nifty_options_runner._past_hhmm", lambda *_a, **_k: False)

    client = _client_for_a_ce_entry()
    client.orderstatus.side_effect = RuntimeError("broker status unavailable")
    client.positionbook.return_value = {
        "status": "success",
        "data": [
            {
                "symbol": "NIFTY08DEC2625600CE",
                "exchange": "NFO",
                "quantity": 65,
                "average_price": 118.5,
            }
        ],
    }

    ctrl = OptionExecutionController(client, state_path=tmp_path / "state.json")
    cfg = _trade_cfg()
    assert ctrl.enter_option_leg("CE", cfg, 1796630100000) is True

    leg = ctrl.state["active_leg"]
    assert leg is not None
    assert leg["symbol"] == "NIFTY08DEC2625600CE"
    assert leg["quantity"] == 65
    assert ctrl.state["pending_entry"] is None

    # The adopted leg is managed: a stop can close it.
    client.orderstatus.side_effect = None
    client.orderstatus.return_value = {
        "status": "success",
        "data": {"order_status": "complete", "average_price": 130.0},
    }
    client.positionbook.return_value = {"status": "success", "data": []}
    assert ctrl.exit_active_leg("OPTION_SL", cfg) is True
    assert ctrl.state["active_leg"] is None


def test_unconfirmed_exit_is_finalised_once_the_book_says_flat(tmp_path):
    """An exit whose status cannot be read is settled from the position book.

    The old path kept the leg and retried the SELL, which sold a second time and
    opened a short when the first sell had actually filled.
    """
    client = MagicMock()
    client.placeorder.return_value = {"status": "success", "orderid": "ORD-2"}
    client.orderstatus.side_effect = RuntimeError("status unavailable")
    client.positionbook.return_value = {"status": "success", "data": []}
    client.quotes.return_value = {"status": "success", "data": {"ltp": 125.0}}

    ctrl = OptionExecutionController(client, state_path=tmp_path / "state.json")
    cfg = _trade_cfg()
    _open_a_leg(ctrl, cfg)

    assert ctrl.exit_active_leg("OPTION_SL", cfg) is True
    assert ctrl.state["active_leg"] is None
    assert ctrl.state["pending_exit"] is None
    assert client.placeorder.call_count == 1

    # Nothing left to sell: a second exit must not send another order.
    assert ctrl.exit_active_leg("OPTION_SL", cfg) is True
    assert client.placeorder.call_count == 1


def test_an_unresolved_exit_is_never_sent_twice(tmp_path):
    """While a sell's fate is unknown, another sell must not be sent."""
    client = MagicMock()
    client.placeorder.return_value = {"status": "success", "orderid": "ORD-3"}
    client.orderstatus.side_effect = RuntimeError("status unavailable")
    client.positionbook.return_value = {
        "status": "success",
        "data": [
            {
                "symbol": "NIFTY08DEC2625600CE",
                "exchange": "NFO",
                "quantity": 65,
                "average_price": 118.5,
            }
        ],
    }

    ctrl = OptionExecutionController(client, state_path=tmp_path / "state.json")
    cfg = _trade_cfg()
    _open_a_leg(ctrl, cfg)

    assert ctrl.exit_active_leg("OPTION_SL", cfg) is False
    assert ctrl.state["active_leg"] is not None
    assert ctrl.state["pending_exit"] is not None

    assert ctrl.exit_active_leg("OPTION_SL", cfg) is False
    assert client.placeorder.call_count == 1


def test_the_new_stance_is_not_adopted_until_the_exit_resolves(tmp_path):
    """A failed signal exit must be asked for again, not forgotten.

    The main loop used to advance prev_stance whatever the exit did, so the
    engine believed it was flat and the signal path never asked again.
    """
    client = MagicMock()
    client.placeorder.return_value = {"status": "success", "orderid": "ORD-4"}
    client.orderstatus.side_effect = RuntimeError("status unavailable")
    client.positionbook.return_value = {
        "status": "success",
        "data": [
            {
                "symbol": "NIFTY08DEC2625600CE",
                "exchange": "NFO",
                "quantity": 65,
                "average_price": 118.5,
            }
        ],
    }

    ctrl = OptionExecutionController(client, state_path=tmp_path / "state.json")
    cfg = _trade_cfg()
    _open_a_leg(ctrl, cfg)

    assert ctrl.handle_stance_transition(1, 0, cfg, 1796630100000) is False

    # The sell fills after all: the pending exit settles from the book.
    client.positionbook.return_value = {"status": "success", "data": []}
    client.quotes.return_value = {"status": "success", "data": {"ltp": 125.0}}
    assert ctrl.resolve_pending(cfg) is True
    assert ctrl.state["active_leg"] is None
    assert ctrl.handle_stance_transition(1, 0, cfg, 1796630100000) is True


def test_eod_adopts_a_position_this_run_bought_before_stamping_the_day(tmp_path, monkeypatch):
    """A broker position the state forgot must be squared off, not stamped over.

    With the leg missing, the old EOD path reported "squared off" and made no
    further attempt that day.
    """
    monkeypatch.setattr("openscript_host.nifty_options_runner._past_hhmm", lambda *_a, **_k: True)

    client = MagicMock()
    client.placeorder.return_value = {"status": "success", "orderid": "ORD-5"}
    client.orderstatus.side_effect = RuntimeError("status unavailable")
    client.positionbook.side_effect = [
        {
            "status": "success",
            "data": [
                {
                    "symbol": "NIFTY08DEC2625600CE",
                    "exchange": "NFO",
                    "quantity": 65,
                    "average_price": 118.5,
                }
            ],
        },
        {"status": "success", "data": []},
    ]
    client.orderbook.return_value = {
        "status": "success",
        "data": [
            {
                "strategy": "Nifty Two Options",
                "symbol": "NIFTY08DEC2625600CE",
                "exchange": "NFO",
                "action": "BUY",
                "order_status": "complete",
            }
        ],
    }
    client.quotes.return_value = {"status": "success", "data": {"ltp": 125.0}}

    ctrl = OptionExecutionController(client, state_path=tmp_path / "state.json")
    cfg = _trade_cfg(strategy_name="Nifty Two Options")

    ctrl.check_risk_and_eod(cfg)

    assert client.placeorder.call_count == 1
    assert ctrl.state["active_leg"] is None
    assert ctrl.state["eod_squared_off_date"] == datetime.now(IST).strftime("%Y-%m-%d")


def test_eod_refuses_to_stamp_when_the_books_cannot_be_read(tmp_path, monkeypatch):
    """An unreadable book is not evidence of being flat."""
    monkeypatch.setattr("openscript_host.nifty_options_runner._past_hhmm", lambda *_a, **_k: True)

    client = MagicMock()
    client.positionbook.return_value = {"status": "error", "message": "unavailable"}

    ctrl = OptionExecutionController(client, state_path=tmp_path / "state.json")
    cfg = _trade_cfg()
    ctrl.check_risk_and_eod(cfg)

    assert ctrl.state["eod_squared_off_date"] is None
    assert client.placeorder.call_count == 0


def _mode(answer: str) -> dict:
    """An analyzer answer, in the shape the platform returns."""
    return {
        "status": "success",
        "data": {"analyze_mode": answer == "analyze", "mode": answer},
    }


def test_a_mode_flip_before_an_exit_sends_nothing_and_keeps_the_leg(tmp_path):
    """The platform's toggle is asked before an exit, not discovered after it.

    An operator switching to Analyze while a Live leg is open used to send the
    next SELL to the sandbox, where it filled and reported success, so the run
    closed the leg in its own state while the broker still held it.
    """
    client = MagicMock()
    client.placeorder.return_value = {"status": "success", "orderid": "ORD-1"}
    client.orderstatus.return_value = {
        "status": "success",
        "data": {"order_status": "complete", "average_price": 131.0},
    }
    client.quotes.return_value = {"status": "success", "data": {"ltp": 131.0}}
    client.analyzerstatus.side_effect = [_mode("analyze"), _mode("live")]

    ctrl = OptionExecutionController(client, state_path=tmp_path / "state.json")
    cfg = _trade_cfg()
    _open_a_leg(ctrl, cfg)
    ctrl.state["mode"] = "live"
    ctrl._save()

    assert ctrl.exit_active_leg("OPTION_SL", cfg) is False
    assert client.placeorder.call_count == 0
    assert ctrl.state["active_leg"] is not None
    assert ctrl.state["halted_code"] == "mode"
    assert "Analyze" in ctrl.state["halted_reason"]

    # The platform is put back; the stop is sent and the leg is closed.
    assert ctrl.exit_active_leg("OPTION_SL", cfg) is True
    assert client.placeorder.call_count == 1
    assert ctrl.state["active_leg"] is None
    assert ctrl.state["halted_reason"] is None


def test_an_exit_that_lands_in_another_destination_is_never_finalised(tmp_path):
    """A sell that answers Analyze did not close a Live leg.

    The check before sending narrows the window, but the toggle can still flip
    between the check and the order. The platform's answer is the evidence, and
    an order at the other destination must not be polled as this leg's exit.
    """
    client = MagicMock()
    client.analyzerstatus.return_value = _mode("live")
    client.placeorder.return_value = {"status": "success", "orderid": "SB-1", "mode": "analyze"}
    client.orderstatus.return_value = {
        "status": "success",
        "data": {"order_status": "complete", "average_price": 99.0},
    }
    client.quotes.return_value = {"status": "success", "data": {"ltp": 131.0}}

    ctrl = OptionExecutionController(client, state_path=tmp_path / "state.json")
    cfg = _trade_cfg()
    _open_a_leg(ctrl, cfg)
    ctrl.state["mode"] = "live"
    ctrl._save()

    assert ctrl.exit_active_leg("OPTION_SL", cfg) is False
    assert ctrl.state["active_leg"] is not None
    assert ctrl.state["pending_exit"] is None
    assert ctrl.state["halted_code"] == "mode"
    assert ctrl.state["realized_pnl_today"] == 0.0

    assert ctrl.resolve_pending(cfg) is True
    assert ctrl.state["active_leg"] is not None
    assert client.orderstatus.call_count == 0


def test_a_flat_run_follows_a_mode_change_instead_of_stopping(tmp_path, monkeypatch):
    """Nothing open at the old destination means nothing can be stranded."""
    monkeypatch.setattr(
        "openscript_host.nifty_options_runner._in_hhmm_window", lambda *_a, **_k: True
    )
    monkeypatch.setattr("openscript_host.nifty_options_runner._past_hhmm", lambda *_a, **_k: False)

    client = MagicMock()
    client.analyzerstatus.return_value = _mode("analyze")
    client.placeorder.return_value = {"status": "success", "orderid": "SB-2", "mode": "analyze"}
    client.orderstatus.return_value = {
        "status": "success",
        "data": {"order_status": "complete", "average_price": 118.5},
    }
    client.quotes.return_value = {"status": "success", "data": {"ltp": 118.5}}
    client.expiry.return_value = {"status": "success", "data": ["08-DEC-26", "15-DEC-26"]}
    client.optionsymbol.return_value = {
        "status": "success",
        "symbol": "NIFTY08DEC2625600CE",
        "exchange": "NFO",
        "lotsize": 65,
    }

    ctrl = OptionExecutionController(client, state_path=tmp_path / "state.json")
    cfg = _trade_cfg()
    ctrl.state["mode"] = "live"
    ctrl._save()

    assert ctrl.enter_option_leg("CE", cfg, 1796630100000) is True
    assert client.placeorder.call_count == 1
    assert ctrl.state["mode"] == "analyze"
    assert ctrl.state["halted_reason"] is None


def test_startup_keeps_a_live_leg_when_the_platform_is_on_analyze(tmp_path):
    """Analyze answers from the sandbox's book; it cannot prove a Live leg is gone."""
    client = MagicMock()
    client.analyzerstatus.return_value = _mode("analyze")
    client.positionbook.return_value = {"status": "success", "data": []}

    ctrl = OptionExecutionController(client, state_path=tmp_path / "state.json")
    _open_a_leg(ctrl, _trade_cfg())
    ctrl.state["mode"] = "live"
    ctrl._save()

    ctrl.reconcile_startup()

    assert ctrl.state["active_leg"] is not None
    assert ctrl.state["halted_code"] == "mode"
    assert "Analyze" in ctrl.state["halted_reason"]
    assert client.positionbook.call_count == 0


def test_a_status_read_is_not_settled_from_the_other_mode_s_book(tmp_path):
    """The sandbox saying flat is not evidence about a Live leg."""
    client = MagicMock()
    client.placeorder.return_value = {"status": "success", "orderid": "ORD-6"}
    client.orderstatus.side_effect = RuntimeError("status unavailable")
    client.positionbook.return_value = {"status": "success", "data": []}
    client.quotes.return_value = {"status": "success", "data": {"ltp": 131.0}}
    client.analyzerstatus.side_effect = [_mode("live"), _mode("analyze"), _mode("live")]

    ctrl = OptionExecutionController(client, state_path=tmp_path / "state.json")
    cfg = _trade_cfg()
    _open_a_leg(ctrl, cfg)
    ctrl.state["mode"] = "live"
    ctrl._save()

    # Sent while Live, but the platform flipped before the books could be read.
    assert ctrl.exit_active_leg("OPTION_SL", cfg) is False
    assert ctrl.state["active_leg"] is not None
    assert ctrl.state["pending_exit"] is not None
    assert ctrl.state["halted_code"] == "mode"
    assert client.positionbook.call_count == 0

    # Put back on Live: the flat book is now this leg's book, and settles it.
    assert ctrl.resolve_pending(cfg) is True
    assert ctrl.state["active_leg"] is None
    assert ctrl.state["pending_exit"] is None
