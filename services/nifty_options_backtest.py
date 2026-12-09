"""Backtest runner for Nifty Two Options using historify.duckdb + openscript."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import pytz

from database.historify_db import get_data_catalog, get_ohlcv
from openscript_host.nifty_options_runner import OpenScriptSignalEngine
from services.nifty_options_config import validate_config

IST = pytz.timezone("Asia/Kolkata")


@dataclass
class _SimpleCandle:
    time: int
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def bs_atm_option_price(spot: float, strike: float, days_to_expiry: float, opt_type: str, iv: float = 0.15, r: float = 0.065) -> float:
    """Black-Scholes approximation when historical option candles are unavailable."""
    t = max(days_to_expiry, 0.05) / 365.0
    if spot <= 0 or strike <= 0:
        return 0.0
    d1 = (math.log(spot / strike) + (r + 0.5 * iv * iv) * t) / (iv * math.sqrt(t))
    d2 = d1 - iv * math.sqrt(t)
    if opt_type == "CE":
        return max(0.05, spot * _norm_cdf(d1) - strike * math.exp(-r * t) * _norm_cdf(d2))
    return max(0.05, strike * math.exp(-r * t) * _norm_cdf(-d2) - spot * _norm_cdf(-d1))


def _date_to_epoch_bounds(start_date: str, end_date: str) -> tuple[int, int]:
    s_dt = IST.localize(datetime.strptime(start_date, "%Y-%m-%d"))
    e_dt = IST.localize(datetime.strptime(end_date, "%Y-%m-%d").replace(hour=23, minute=59, second=59))
    return int(s_dt.timestamp()), int(e_dt.timestamp())


def run_backtest(params: dict[str, Any]) -> dict[str, Any]:
    """Run spot-signal + recorded-or-synthetic option-buying backtest."""
    cfg, err = validate_config(params, require_script_program=True)
    if err or cfg is None:
        raise ValueError(err or "Invalid backtest configuration.")

    start_date = str(params.get("start_date") or "").strip()
    end_date = str(params.get("end_date") or "").strip()
    if not start_date or not end_date:
        raise ValueError("start_date and end_date (YYYY-MM-DD) are required.")

    start_ts, end_ts = _date_to_epoch_bounds(start_date, end_date)
    df = get_ohlcv("NIFTY", "NSE_INDEX", cfg["interval"], start_timestamp=start_ts, end_timestamp=end_ts)
    if df is None or df.empty:
        raise ValueError(f"No NIFTY {cfg['interval']} bars found in historify.duckdb for {start_date}..{end_date}.")

    option_mode = str(params.get("option_mode") or "recorded_or_synthetic")
    initial_capital = float(params.get("initial_capital") or 100000.0)
    lot_qty = int(cfg["lots"]) * 65

    engine = OpenScriptSignalEngine(cfg["script_file"], cfg["script_inputs"], cfg["interval"])

    catalog = get_data_catalog() if option_mode == "recorded_or_synthetic" else []
    nfo_catalog = [row for row in catalog if row.get("exchange") == "NFO" and str(row.get("symbol", "")).startswith("NIFTY")]

    trades: list[dict[str, Any]] = []
    equity_curve: list[dict[str, Any]] = []
    equity = initial_capital
    peak = initial_capital
    max_dd = 0.0

    prev_stance = 0
    open_trade: dict[str, Any] | None = None
    recorded_count = 0
    synthetic_count = 0

    for row in df.itertuples(index=False):
        ts_sec = int(row.timestamp)
        ts_ms = ts_sec * 1000
        candle = _SimpleCandle(
            time=ts_ms,
            open=float(row.open),
            high=float(row.high),
            low=float(row.low),
            close=float(row.close),
            volume=float(getattr(row, "volume", 0.0) or 0.0),
        )
        new_stance = engine.step_bar(candle, is_realtime=True)

        if new_stance != prev_stance:
            if open_trade is not None:
                exit_spot = candle.close
                if option_mode == "spot_only":
                    pnl = (exit_spot - open_trade["entry_spot"]) * (1 if open_trade["direction"] == "CE" else -1) * lot_qty
                    exit_opt_px = exit_spot
                    src = "spot_points"
                else:
                    exit_opt_px = bs_atm_option_price(exit_spot, open_trade["strike"], 2.0, open_trade["direction"])
                    pnl = (exit_opt_px - open_trade["entry_price"]) * lot_qty
                    src = open_trade["price_source"]

                equity += pnl
                peak = max(peak, equity)
                dd = ((peak - equity) / peak) * 100.0 if peak > 0 else 0.0
                max_dd = max(max_dd, dd)

                trades.append({
                    "direction": open_trade["direction"],
                    "strike": open_trade["strike"],
                    "entry_time": open_trade["entry_time"],
                    "exit_time": ts_sec,
                    "entry_price": round(open_trade["entry_price"], 2),
                    "exit_price": round(exit_opt_px, 2),
                    "quantity": lot_qty,
                    "pnl": round(pnl, 2),
                    "price_source": src,
                })
                equity_curve.append({"time": ts_sec, "equity": round(equity, 2)})
                open_trade = None

            if new_stance != 0:
                direction = "CE" if new_stance == 1 else "PE"
                allowed = (
                    cfg["trade_direction"] == "BOTH"
                    or (cfg["trade_direction"] == "CE_ONLY" and direction == "CE")
                    or (cfg["trade_direction"] == "PE_ONLY" and direction == "PE")
                )
                if allowed:
                    strike = round(candle.close / 50.0) * 50.0
                    src = "spot_points"
                    entry_px = candle.close
                    if option_mode == "recorded_or_synthetic":
                        # Check if recorded NFO contract exists in catalog for this timestamp
                        matched = next(
                            (
                                c for c in nfo_catalog
                                if str(c["symbol"]).endswith(f"{int(strike)}{direction}")
                                and int(c.get("first_timestamp") or 0) <= ts_sec <= int(c.get("last_timestamp") or 0)
                            ),
                            None,
                        )
                        if matched is not None:
                            opt_df = get_ohlcv(matched["symbol"], "NFO", cfg["interval"], start_timestamp=ts_sec, end_timestamp=ts_sec + 300)
                            if opt_df is not None and not opt_df.empty:
                                entry_px = float(opt_df.iloc[0]["close"])
                                src = "recorded_duckdb"
                                recorded_count += 1
                            else:
                                entry_px = bs_atm_option_price(candle.close, strike, 3.0, direction)
                                src = "synthetic_bs_estimate"
                                synthetic_count += 1
                        else:
                            entry_px = bs_atm_option_price(candle.close, strike, 3.0, direction)
                            src = "synthetic_bs_estimate"
                            synthetic_count += 1

                    open_trade = {
                        "direction": direction,
                        "strike": strike,
                        "entry_time": ts_sec,
                        "entry_spot": candle.close,
                        "entry_price": entry_px,
                        "price_source": src,
                    }

            prev_stance = new_stance

    wins = sum(1 for t in trades if t["pnl"] > 0)
    net_profit = round(equity - initial_capital, 2)
    win_rate = round((wins / len(trades)) * 100.0, 2) if trades else 0.0

    return {
        "summary": {
            "initial_capital": initial_capital,
            "final_equity": round(equity, 2),
            "net_profit": net_profit,
            "total_trades": len(trades),
            "winning_trades": wins,
            "win_rate_pct": win_rate,
            "max_drawdown_pct": round(max_dd, 2),
            "bar_count": len(df),
            "lots": cfg["lots"],
            "quantity": lot_qty,
            "option_mode": option_mode,
        },
        "data_coverage": {
            "spot_bars": len(df),
            "recorded_option_trades": recorded_count,
            "synthetic_option_trades": synthetic_count,
        },
        "trades": trades,
        "equity": equity_curve,
    }
