#!/usr/bin/env python
"""Dedicated Nifty Index -> ATM Options Buying subprocess runner.

Evaluates a compiled OpenScript strategy (``.oscript.program.json``) on
``NIFTY`` (``NSE_INDEX``) and routes signal transitions to ATM ``NFO``
option buying:
- Bullish (+1) -> BUY ATM CE
- Bearish (-1) -> BUY ATM PE
- Exit / Flat (0) -> SELL the exact saved option symbol (never re-resolving ATM)

Hot-reloads ``strategies/nifty_options_config.json`` on every poll cycle.
"""

from __future__ import annotations

import json
import os
import re
import signal
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytz

if str(Path(__file__).resolve().parent.parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from openscript_host.live_bars import LiveBars  # noqa: E402
from openscript_host.openscript_runner import (  # noqa: E402
    Engine,
    candles_from,
    engine_interval,
    interval_seconds,
)
from services.nifty_options_config import (  # noqa: E402
    CONFIG_FILE,
    PROGRAM_SUFFIX,
    SCRIPTS_DIR,
    config_fingerprint,
    read_config,
    validate_config,
)
from services.nifty_options_state import (  # noqa: E402
    CMD_CLOSE,
    CMD_CLOSED,
    CMD_SQUARED_OFF,
    CMD_SQUAREOFF,
    mark_command_done,
    read_command,
    read_state,
    roll_day_if_needed,
    today_ist_str,
    write_state,
)

IST = pytz.timezone("Asia/Kolkata")
FINISHED_STATUSES = ("complete", "rejected", "cancelled", "canceled")


def say(message: str) -> None:
    stamp = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
    sys.stdout.write(f"[{stamp} IST] {message}\n")
    sys.stdout.flush()


@dataclass
class VirtualFill:
    index: int
    time_ms: float
    stance: int


def _parse_expiry_dd_mmm_yy(text: str) -> datetime | None:
    cleaned = str(text or "").strip().upper()
    for fmt in ("%d-%b-%y", "%d-%b-%Y", "%d%b%y", "%d%b%Y"):
        try:
            return datetime.strptime(cleaned, fmt)
        except ValueError:
            continue
    return None


def select_expiry_ddmmmyy(raw_dates: list[str], expiry_rank: str, today: datetime | None = None) -> str | None:
    """Resolve current_week / next_week / monthly expiry into DDMMMYY."""
    today_d = (today or datetime.now(IST)).date()
    pairs: list[tuple[datetime, str]] = []
    for raw in raw_dates or []:
        dt = _parse_expiry_dd_mmm_yy(raw)
        if dt is not None and dt.date() >= today_d:
            pairs.append((dt, dt.strftime("%d%b%y").upper()))
    if not pairs:
        return None
    pairs.sort(key=lambda item: item[0])

    if expiry_rank == "current_week":
        return pairs[0][1]
    if expiry_rank == "next_week":
        return pairs[1][1] if len(pairs) > 1 else pairs[0][1]

    # monthly: last expiry of each calendar month
    by_month: dict[tuple[int, int], tuple[datetime, str]] = {}
    for dt, code in pairs:
        by_month[(dt.year, dt.month)] = (dt, code)
    monthlies = [by_month[k] for k in sorted(by_month)]
    return monthlies[0][1] if monthlies else pairs[0][1]


def _in_hhmm_window(now_ist: datetime, window: str) -> bool:
    m = re.match(r"^(\d{2}):(\d{2})-(\d{2}):(\d{2})$", window.strip())
    if not m:
        return False
    cur = now_ist.hour * 60 + now_ist.minute
    start = int(m.group(1)) * 60 + int(m.group(2))
    end = int(m.group(3)) * 60 + int(m.group(4))
    return start <= cur <= end


def _past_hhmm(now_ist: datetime, hhmm: str) -> bool:
    m = re.match(r"^(\d{2}):(\d{2})$", hhmm.strip())
    if not m:
        return False
    cur = now_ist.hour * 60 + now_ist.minute
    target = int(m.group(1)) * 60 + int(m.group(2))
    return cur >= target


class OpenScriptSignalEngine:
    """Runs a compiled .oscript program on NIFTY spot bars and tracks virtual stance."""

    def __init__(self, script_file: str, script_inputs: dict[str, Any], interval: str) -> None:
        self.engine = Engine()
        self.script_file = script_file
        self.interval = interval
        program_path = SCRIPTS_DIR / f"{script_file}{PROGRAM_SUFFIX}"
        if not program_path.is_file():
            raise RuntimeError(f"Compiled program not found: {program_path}")

        text = program_path.read_text(encoding="utf-8")
        self.ledger = self.engine.Ledger()
        served = self.engine.Serving(self.ledger)
        self.engine.reads_calendar_in("Asia/Kolkata")
        self.engine.join_calendar(served)

        self.instrument = {
            "symbol": "NIFTY",
            "exchange": "NSE_INDEX",
            "timezone": "Asia/Kolkata",
            "hasVolume": False,
            "hasOpenInterest": False,
        }
        eng_iv = engine_interval(interval)
        if eng_iv:
            self.instrument["interval"] = eng_iv

        loaded = self.engine.load_text(
            text,
            dict(script_inputs or {}),
            served,
            capabilities=self.engine.capabilities("orders"),
            read_time=self.engine.time_reader("Asia/Kolkata"),
            instrument=self.instrument,
        )
        if loaded.diagnostic is not None:
            d = loaded.diagnostic
            raise RuntimeError(f"OpenScript load diagnostic {d.code} at line {d.line}: {script_file}")

        self.run = loaded.run
        self.ledger.options = self.engine.LedgerOptions(
            instrument=self.engine.Identity("NIFTY", "NSE_INDEX"),
            product="intraday",
            qty_type="units",
            declared_qty=1,
            tick_size=0.05,
            pyramiding=1,
        )
        self.times: list[int] = []
        self._next_order_seq = 1

    def stance(self) -> int:
        size = float(self.ledger.size())
        if size > 0:
            return 1
        if size < 0:
            return -1
        return 0

    def step_bar(self, candle: Any, *, is_realtime: bool) -> int:
        idx = len(self.times)
        bar = self.engine.Bar(
            time=float(candle.time),
            open=candle.open,
            high=candle.high,
            low=candle.low,
            close=candle.close,
            volume=candle.volume,
        )
        state = self.engine.BarState(
            is_new=True,
            is_confirmed=True,
            is_realtime=is_realtime,
            updates=1.0,
        )
        res = self.run.execute_bar(
            idx,
            bar,
            state,
            supplied=idx + 1,
            instrument=self.instrument,
            now=float(candle.time),
        )
        if res.diagnostic is not None:
            d = res.diagnostic
            raise RuntimeError(f"OpenScript runtime error {d.code} at bar {idx} line {d.line}")

        if res.applied:
            intent_bar = self.engine.IntentBar(index=idx, time=float(candle.time))
            for eff in res.applied:
                placed = self.ledger.place(eff.name, eff.arguments, intent_bar, eff.position)
                if placed.refusal is not None:
                    continue
                for intent in placed.intents:
                    if intent.kind == "place" and intent.qty and intent.qty > 0:
                        oid = f"virt-{self._next_order_seq}"
                        self._next_order_seq += 1
                        frame = self.engine.OrderFrame(
                            intent_id=intent.intent_id,
                            order_id=oid,
                            status="filled",
                            filled=float(intent.qty),
                            remaining=0.0,
                            avg_price=float(candle.close),
                            time=float(candle.time),
                        )
                        self.ledger.apply(frame)

        self.times.append(int(candle.time))
        return self.stance()


class OptionExecutionController:
    """Manages option buying entries, exact-symbol exits, SL/Target/EOD, and reconciliation."""

    def __init__(self, client: Any, state_path: Path | None = None) -> None:
        self.client = client
        self.state_path = state_path
        self.state = read_state(state_path) if state_path else read_state()
        self.state = roll_day_if_needed(self.state)
        self._last_exit_ts = 0.0

    def _save(self) -> None:
        if self.state_path:
            self.state = write_state(self.state, self.state_path)
        else:
            self.state = write_state(self.state)

    def reconcile_startup(self) -> None:
        leg = self.state.get("active_leg")
        if not leg:
            return
        try:
            pb = self.client.positionbook()
        except Exception as exc:
            say(f"Startup positionbook check failed (keeping saved leg): {exc}")
            return
        if not isinstance(pb, dict) or pb.get("status") != "success":
            return
        rows = pb.get("data") or []
        matched_qty = 0
        for row in rows:
            if (
                str(row.get("symbol", "")).upper() == str(leg["symbol"]).upper()
                and str(row.get("exchange", "")).upper() == str(leg["exchange"]).upper()
            ):
                try:
                    matched_qty += int(float(row.get("quantity", 0)))
                except (TypeError, ValueError):
                    pass
        if matched_qty <= 0:
            say(f"Saved leg {leg['symbol']} is flat in positionbook; clearing stale state.")
            self.state["active_leg"] = None
            self._save()
        else:
            say(f"Reconciled open option leg: {leg['symbol']} qty={matched_qty}")

    def _wait_order_fill(self, order_id: str, strategy_name: str, timeout_sec: float = 20.0) -> tuple[bool, float | None, str]:
        deadline = time.time() + timeout_sec
        while time.time() < deadline:
            try:
                res = self.client.orderstatus(order_id=order_id, strategy=strategy_name)
                if isinstance(res, dict) and res.get("status") == "success":
                    data = res.get("data") or {}
                    status = str(data.get("order_status", "")).lower()
                    if status == "complete":
                        avg_raw = data.get("average_price") or data.get("price")
                        try:
                            avg_p = float(avg_raw) if avg_raw is not None else None
                        except (TypeError, ValueError):
                            avg_p = None
                        return True, avg_p, status
                    if status in FINISHED_STATUSES:
                        return False, None, status
            except Exception:
                pass
            time.sleep(0.5)
        return False, None, "timeout"

    def _check_mode(self, order_resp: dict[str, Any]) -> bool:
        went_to = "analyze" if str(order_resp.get("mode", "")) == "analyze" else "live"
        prev = self.state.get("mode")
        if prev is None:
            self.state["mode"] = went_to
            self._save()
            return True
        if prev != went_to:
            if self.state.get("active_leg"):
                self.state["halted_reason"] = (
                    f"Platform mode changed from {prev} to {went_to} while holding {self.state['active_leg']['symbol']}."
                )
                self._save()
                say(f"HALTED: {self.state['halted_reason']}")
                return False
            self.state["mode"] = went_to
            self._save()
        return True

    def _quote_ltp(self, symbol: str, exchange: str) -> float | None:
        try:
            q = self.client.quotes(symbol=symbol, exchange=exchange)
            if isinstance(q, dict) and q.get("status") == "success":
                ltp = (q.get("data") or {}).get("ltp")
                return float(ltp) if ltp is not None else None
        except Exception:
            pass
        return None

    def exit_active_leg(self, reason: str, cfg: dict[str, Any]) -> bool:
        leg = self.state.get("active_leg")
        if not leg:
            return True

        say(f"Exiting {leg['symbol']} ({leg['quantity']} qty, {leg['product']}) due to {reason}")
        try:
            resp = self.client.placeorder(
                strategy=cfg["strategy_name"],
                symbol=leg["symbol"],
                exchange=leg["exchange"],
                action="SELL",
                price_type="MARKET",
                product=leg["product"],
                quantity=int(leg["quantity"]),
            )
        except Exception as exc:
            say(f"Exit order failed to send for {leg['symbol']}: {exc}")
            return False

        if not isinstance(resp, dict) or resp.get("status") != "success":
            say(f"Exit order rejected for {leg['symbol']}: {resp}")
            return False

        if not self._check_mode(resp):
            return False

        oid = str(resp.get("orderid") or "")
        ok, fill_price, status = self._wait_order_fill(oid, cfg["strategy_name"])
        if not ok:
            say(f"Exit order {oid} did not complete (status={status}).")
            return False

        exit_px = fill_price if fill_price and fill_price > 0 else (self._quote_ltp(leg["symbol"], leg["exchange"]) or leg.get("entry_price") or 0.0)
        entry_px = float(leg.get("entry_price") or 0.0)
        pnl = (exit_px - entry_px) * int(leg["quantity"]) if entry_px > 0 and exit_px > 0 else 0.0

        self.state["realized_pnl_today"] = round(float(self.state.get("realized_pnl_today") or 0.0) + pnl, 2)
        self.state["active_leg"] = None
        self.state["last_signal"] = f"EXIT_{leg['direction']}_{reason}"
        self._last_exit_ts = time.time()
        self._save()
        say(f"Closed {leg['symbol']} @ {exit_px:.2f} | Trade PnL: {pnl:+.2f} | Day PnL: {self.state['realized_pnl_today']:+.2f}")
        return True

    def enter_option_leg(self, option_type: str, cfg: dict[str, Any], bar_time_ms: int) -> bool:
        if self.state.get("active_leg") is not None:
            return False
        if self.state.get("halted_reason"):
            return False
        if cfg.get("pause_new_entries"):
            say("Skipping entry: pause_new_entries is enabled.")
            return False

        now_ist = datetime.now(IST)
        today_str = now_ist.strftime("%Y-%m-%d")
        if self.state.get("eod_squared_off_date") == today_str:
            return False
        if not _in_hhmm_window(now_ist, cfg["entry_window"]):
            say(f"Skipping entry: outside entry_window {cfg['entry_window']} IST.")
            return False
        if _past_hhmm(now_ist, cfg["eod_squareoff_time"]):
            return False

        direction = cfg.get("trade_direction", "BOTH")
        if direction == "CE_ONLY" and option_type != "CE":
            say("Skipping PE entry: trade_direction is CE_ONLY.")
            return False
        if direction == "PE_ONLY" and option_type != "PE":
            say("Skipping CE entry: trade_direction is PE_ONLY.")
            return False

        max_trades = int(cfg.get("max_trades_per_day") or 0)
        if max_trades > 0 and int(self.state.get("trades_today") or 0) >= max_trades:
            say(f"Skipping entry: max_trades_per_day ({max_trades}) reached.")
            return False

        max_loss = cfg.get("daily_max_loss_inr")
        if max_loss is not None and float(self.state.get("realized_pnl_today") or 0.0) <= -float(max_loss):
            say(f"Skipping entry: daily_max_loss_inr ({max_loss}) reached.")
            return False

        cooldown = int(cfg.get("cooldown_seconds") or 0)
        if cooldown > 0 and (time.time() - self._last_exit_ts) < cooldown:
            say("Skipping entry: cooldown_seconds active.")
            return False

        exp_resp = self.client.expiry(symbol=cfg["underlying"], exchange=cfg["option_exchange"], instrumenttype="options")
        if not isinstance(exp_resp, dict) or exp_resp.get("status") != "success":
            say(f"Expiry lookup failed: {exp_resp}")
            return False
        expiry_code = select_expiry_ddmmmyy(exp_resp.get("data") or [], cfg["expiry_rank"], now_ist)
        if not expiry_code:
            say("No unexpired NIFTY option expiry found.")
            return False

        offset = cfg["ce_offset"] if option_type == "CE" else cfg["pe_offset"]
        sym_resp = self.client.optionsymbol(
            underlying=cfg["underlying"],
            exchange=cfg["underlying_exchange"],
            expiry_date=expiry_code,
            offset=offset,
            option_type=option_type,
        )
        if not isinstance(sym_resp, dict) or sym_resp.get("status") != "success":
            say(f"Option symbol resolution failed: {sym_resp}")
            return False

        resolved_symbol = sym_resp["symbol"]
        resolved_exchange = sym_resp["exchange"]
        lotsize = int(sym_resp.get("lotsize") or 65)
        qty = int(cfg["lots"]) * lotsize

        say(f"Entering BUY {qty} {resolved_symbol} ({cfg['lots']} lot x {lotsize}, {cfg['product']}, expiry {expiry_code})")
        order_resp = self.client.placeorder(
            strategy=cfg["strategy_name"],
            symbol=resolved_symbol,
            exchange=resolved_exchange,
            action="BUY",
            price_type="MARKET",
            product=cfg["product"],
            quantity=qty,
        )
        if not isinstance(order_resp, dict) or order_resp.get("status") != "success":
            say(f"Entry order rejected: {order_resp}")
            return False

        if not self._check_mode(order_resp):
            return False

        oid = str(order_resp.get("orderid") or "")
        ok, fill_price, status = self._wait_order_fill(oid, cfg["strategy_name"])
        if not ok:
            say(f"Entry order {oid} did not complete (status={status}).")
            return False

        entry_px = fill_price if fill_price and fill_price > 0 else (self._quote_ltp(resolved_symbol, resolved_exchange) or 0.0)
        self.state["active_leg"] = {
            "direction": option_type,
            "symbol": resolved_symbol,
            "exchange": resolved_exchange,
            "action": "BUY",
            "quantity": qty,
            "lots": int(cfg["lots"]),
            "lotsize": lotsize,
            "product": cfg["product"],
            "entry_price": entry_px,
            "entry_order_id": oid,
            "entry_bar_time": bar_time_ms,
            "entered_at": datetime.now(IST).isoformat(),
            "highest_ltp": entry_px,
        }
        self.state["trades_today"] = int(self.state.get("trades_today") or 0) + 1
        self.state["last_signal"] = f"BUY_{option_type}"
        self._save()
        say(f"Entered {resolved_symbol} @ {entry_px:.2f} (Order {oid})")
        return True

    def handle_stance_transition(self, prev_stance: int, new_stance: int, cfg: dict[str, Any], bar_time_ms: int) -> None:
        if prev_stance == new_stance:
            return
        if new_stance == 0:
            if self.state.get("active_leg"):
                self.exit_active_leg("SIGNAL_CLOSE", cfg)
            return

        target_opt = "CE" if new_stance == 1 else "PE"
        leg = self.state.get("active_leg")
        if leg and leg["direction"] != target_opt:
            if not self.exit_active_leg("SIGNAL_REVERSE", cfg):
                say("Reversal aborted because closing existing leg failed.")
                return
        if self.state.get("active_leg") is None:
            self.enter_option_leg(target_opt, cfg, bar_time_ms)

    def check_risk_and_eod(self, cfg: dict[str, Any]) -> None:
        self.state = roll_day_if_needed(self.state)
        leg = self.state.get("active_leg")
        if not leg:
            return

        now_ist = datetime.now(IST)
        if cfg["product"] == "MIS" and _past_hhmm(now_ist, cfg["eod_squareoff_time"]):
            if self.exit_active_leg("EOD_SQUAREOFF", cfg):
                self.state["eod_squared_off_date"] = now_ist.strftime("%Y-%m-%d")
                self._save()
            return

        ltp = self._quote_ltp(leg["symbol"], leg["exchange"])
        if ltp is None or ltp <= 0:
            return
        entry_px = float(leg.get("entry_price") or 0.0)
        if entry_px <= 0:
            return

        highest = max(float(leg.get("highest_ltp") or entry_px), ltp)
        if highest > float(leg.get("highest_ltp") or 0.0):
            leg["highest_ltp"] = highest
            self._save()

        pnl_pct = ((ltp - entry_px) / entry_px) * 100.0
        sl_pct = cfg.get("option_sl_pct")
        if sl_pct is not None and pnl_pct <= -float(sl_pct):
            self.exit_active_leg("OPTION_SL", cfg)
            return

        tgt_pct = cfg.get("option_target_pct")
        if tgt_pct is not None and pnl_pct >= float(tgt_pct):
            self.exit_active_leg("OPTION_TARGET", cfg)
            return

        trail_act = cfg.get("option_trail_activate_pct")
        trail_step = cfg.get("option_trail_step_pct")
        if trail_act is not None and trail_step is not None:
            peak_pct = ((highest - entry_px) / entry_px) * 100.0
            if peak_pct >= float(trail_act):
                drawdown_from_peak_pct = ((highest - ltp) / highest) * 100.0
                if drawdown_from_peak_pct >= float(trail_step):
                    self.exit_active_leg("OPTION_TRAIL_SL", cfg)
                    return

        max_loss = cfg.get("daily_max_loss_inr")
        if max_loss is not None:
            unrealized = (ltp - entry_px) * int(leg["quantity"])
            total_day = float(self.state.get("realized_pnl_today") or 0.0) + unrealized
            if total_day <= -float(max_loss):
                if self.exit_active_leg("DAILY_MAX_LOSS", cfg):
                    self.state["halted_reason"] = f"Daily max loss {max_loss} INR breached."
                    self._save()


def build_sdk_client():
    from openalgo import api

    api_key = os.getenv("OPENALGO_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("OPENALGO_API_KEY is not set.")
    host = os.getenv("OPENALGO_HOST") or os.getenv("HOST_SERVER", "http://127.0.0.1:5000")
    ws_url = os.getenv("WEBSOCKET_URL", "ws://127.0.0.1:8765")
    return api(api_key=api_key, host=host, ws_url=ws_url)


def fetch_history_candles(client: Any, interval: str, history_days: int):
    end = datetime.now(IST)
    start = end - timedelta(days=history_days)
    # Ask for the interval the strategy runs on. OpenAlgo serves seconds bars
    # from the seconds recorder when the broker has none, and a broker that
    # refuses the interval answers with nothing. Reading 1m bars into a 5s
    # strategy instead produced a signal on another cadence than the one the
    # strategy declares, and nothing said so.
    hist_interval = interval
    try:
        resp = client.history(
            symbol="NIFTY",
            exchange="NSE_INDEX",
            interval=hist_interval,
            start_date=start.strftime("%Y-%m-%d"),
            end_date=end.strftime("%Y-%m-%d"),
        )
        return candles_from(resp)
    except Exception:
        return []


def collect_closed_bars(
    feed: Any,
    client: Any,
    interval: str,
    bar_seconds: int,
    last_history_at: int,
    now_ms: int,
) -> tuple[list[Any], int]:
    """The closed bars to act on this cycle, and when history was last read.

    The feed is the source whenever it is up: it says a bar closed the moment
    it does. Only a run whose feed never came up reads history, at most once per
    bar, because asking on every poll meant a broker history call every couple
    of seconds.
    """
    if getattr(feed, "live", False):
        return feed.closed(now_ms), last_history_at
    if now_ms - last_history_at < max(1, bar_seconds) * 1000:
        return [], last_history_at
    return fetch_history_candles(client, interval, 2), now_ms


def main() -> int:
    cfg = read_config()
    valid, err = validate_config(cfg)
    if err or valid is None:
        say(f"Refusing to start: {err}")
        return 2
    cfg = valid
    fp = config_fingerprint()

    client = build_sdk_client()
    controller = OptionExecutionController(client)
    controller.reconcile_startup()

    signal_engine = OpenScriptSignalEngine(cfg["script_file"], cfg["script_inputs"], cfg["interval"])
    hist = fetch_history_candles(client, cfg["interval"], cfg["history_days"])
    for candle in hist:
        signal_engine.step_bar(candle, is_realtime=False)
    prev_stance = signal_engine.stance()
    if hist:
        controller.state["last_bar_time"] = int(hist[-1].time)
        controller._save()
    say(
        f"Started Nifty Two Options | script={cfg['script_file']} ({cfg['interval']}) | "
        f"lots={cfg['lots']} | product={cfg['product']} | replayed={len(hist)} bars | stance={prev_stance}"
    )

    bar_sec = interval_seconds(cfg["interval"])
    feed = LiveBars(client, "NIFTY", "NSE_INDEX", bar_sec, say)
    feed.start()
    last_history_at = 0

    stopping = False

    def _on_stop(signum, frame):  # noqa: ARG001
        nonlocal stopping
        say("Stop signal received; exiting cleanly.")
        stopping = True

    for sig_name in ("SIGTERM", "SIGINT", "SIGBREAK"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _on_stop)
            except (ValueError, OSError):
                pass

    try:
        while not stopping:
            cmd = read_command()
            if cmd == CMD_CLOSE:
                controller.exit_active_leg("MANUAL_STOP", cfg)
                mark_command_done(CMD_CLOSED)
                break
            if cmd == CMD_SQUAREOFF:
                controller.exit_active_leg("MANUAL_SQUAREOFF", cfg)
                mark_command_done(CMD_SQUARED_OFF)

            new_fp = config_fingerprint()
            if new_fp is not None and new_fp != fp:
                fp = new_fp
                candidate = read_config()
                validated, cfg_err = validate_config(candidate)
                if cfg_err or validated is None:
                    say(f"Hot-reload rejected invalid config (keeping previous): {cfg_err}")
                else:
                    structural = (
                        validated["script_file"] != cfg["script_file"]
                        or validated["script_inputs"] != cfg["script_inputs"]
                        or validated["interval"] != cfg["interval"]
                    )
                    cfg = validated
                    say("Hot-reloaded configuration from disk.")
                    if structural:
                        say(f"Reloading signal engine for {cfg['script_file']} ({cfg['interval']})...")
                        feed.stop()
                        signal_engine = OpenScriptSignalEngine(
                            cfg["script_file"], cfg["script_inputs"], cfg["interval"]
                        )
                        hist = fetch_history_candles(client, cfg["interval"], cfg["history_days"])
                        for candle in hist:
                            signal_engine.step_bar(candle, is_realtime=False)
                        prev_stance = signal_engine.stance()
                        bar_sec = interval_seconds(cfg["interval"])
                        feed = LiveBars(client, "NIFTY", "NSE_INDEX", bar_sec, say)
                        feed.start()
                        last_history_at = 0

            # A bar is acted on once it has closed. The feed says so the moment
            # it does; history is only read by a run whose feed never came up,
            # and then once per bar rather than once per poll.
            now_ms = int(time.time() * 1000)
            fresh, last_history_at = collect_closed_bars(
                feed,
                client,
                cfg["interval"],
                bar_sec,
                last_history_at,
                now_ms,
            )
            last_seen = controller.state.get("last_bar_time") or 0
            for candle in fresh:
                if int(candle.time) > int(last_seen):
                    new_stance = signal_engine.step_bar(candle, is_realtime=True)
                    controller.handle_stance_transition(prev_stance, new_stance, cfg, int(candle.time))
                    prev_stance = new_stance
                    last_seen = int(candle.time)
                    controller.state["last_bar_time"] = last_seen
                    controller._save()

            controller.check_risk_and_eod(cfg)
            time.sleep(float(cfg.get("poll_seconds") or 2.0))
    finally:
        feed.stop()

    return 0


if __name__ == "__main__":
    sys.exit(main())
