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
from services.nifty_options_lock import (
    claim as claim_runner_lock,
)
from services.nifty_options_lock import (
    probe as probe_runner_lock,
)
from services.nifty_options_lock import (
    release as release_runner_lock,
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

    def _platform_mode(self) -> str | None:
        """Where the platform is sending orders right now, or None if unreadable.

        The platform reads its analyzer toggle per order, not per run, so this
        is asked before an order goes out as well as taken from the answer
        afterwards. ``None`` is "could not be read", never a guess.
        """
        try:
            res = self.client.analyzerstatus()
        except Exception:
            return None
        if not isinstance(res, dict) or res.get("status") != "success":
            return None
        data = res.get("data")
        if not isinstance(data, dict):
            return None
        if "analyze_mode" in data:
            return "analyze" if data.get("analyze_mode") else "live"
        mode = str(data.get("mode") or "").lower()
        if mode in ("live", "analyze"):
            return mode
        return None

    @staticmethod
    def _mode_label(mode: str) -> str:
        return "Live" if mode == "live" else "Analyze"

    def _halt_mode(self, message: str) -> None:
        """Stop trading on a mode mismatch, saying it once rather than every tick."""
        if self.state.get("halted_code") == "mode" and self.state.get("halted_reason") == message:
            return
        self.state["halted_code"] = "mode"
        self.state["halted_reason"] = message
        self._save()
        say(f"HALTED: {message}")

    def _note_mode_restored(self) -> None:
        if self.state.get("halted_code") != "mode":
            return
        self.state["halted_code"] = None
        self.state["halted_reason"] = None
        self._save()
        say("The platform is back on this run's destination; the run resumes managing its position.")

    def _books_match_run(self) -> bool:
        """Whether the platform's books describe this run's destination.

        In Analyze mode the platform answers position and order reads from the
        sandbox's books, so they are not evidence about a leg opened in Live
        mode (or the other way round). A caller that would act on them must ask
        this first.
        """
        run_mode = self.state.get("mode")
        if run_mode is None:
            return True
        now = self._platform_mode()
        if now is None or now == run_mode:
            return True
        self._halt_mode(
            f"The platform is now in {self._mode_label(now)} mode, so its books are not the ones this "
            f"run's {self._mode_label(run_mode)} position is in. The order's outcome cannot be read from "
            "them; switch the platform back and the run will settle it."
        )
        return False

    def _destination_allowed(self, holding: bool) -> bool:
        """Whether the platform is still pointed where this run trades.

        Read before an order goes out, so a mode flipped while the run was idle
        cannot turn its exit into a sandbox order that reports success. A run
        that is holding nothing simply follows the platform, as upstream's
        runner does: there is nothing open at the earlier destination to strand.
        """
        run_mode = self.state.get("mode")
        if run_mode is None:
            return True
        now = self._platform_mode()
        if now is None or now == run_mode:
            if now == run_mode:
                self._note_mode_restored()
            return True
        if not holding:
            self.state["mode"] = now
            self._note_mode_restored()
            self._save()
            say(
                f"The platform's mode changed to {self._mode_label(now)} while this run was flat; "
                "it now sends there."
            )
            return True
        symbol = (self.state.get("active_leg") or {}).get("symbol") or "the option leg"
        if run_mode == "live":
            self._halt_mode(
                f"The platform is set to Analyze, but {symbol} was bought in Live mode. No exit will be "
                "sent there. Switch the platform back to Live and the runner will manage it, or close "
                "the position from Positions."
            )
        else:
            self._halt_mode(
                f"The platform is set to Live, but {symbol} was opened in Analyze mode. An exit sent now "
                "would be a real order for a position that does not exist at the broker. Switch the "
                "platform back to Analyze."
            )
        return False

    def reconcile_startup(self) -> None:
        leg = self.state.get("active_leg")
        run_mode = self.state.get("mode")
        now = self._platform_mode()

        if leg and run_mode is None:
            # A state file written before the destination was recorded cannot
            # say which world the saved leg lives in. Live can reconcile it
            # against the real book; Analyze cannot prove a Live leg is gone.
            if now == "live":
                self.state["mode"] = "live"
                self._save()
                run_mode = "live"
            elif now == "analyze":
                self._halt_mode(
                    f"State holds {leg['symbol']} but does not record where it was bought, and the "
                    "platform is set to Analyze, whose book does not show Live positions. If it is a real "
                    "position, switch the platform to Live and start the runner, or close it from Positions."
                )
                return
            else:
                say(f"Could not read the platform mode; keeping saved leg {leg['symbol']} untouched.")
                return
        elif not leg and run_mode is None and now is not None:
            self.state["mode"] = now
            self._save()

        if not leg:
            return
        if run_mode is not None and now is not None and now != run_mode:
            self._halt_mode(
                f"The saved leg {leg['symbol']} was opened in {self._mode_label(run_mode)} mode, but the "
                f"platform is set to {self._mode_label(now)}. Its books are not the ones the leg lives in. "
                f"Switch the platform back to {self._mode_label(run_mode)} and start the runner to manage "
                "it, or close the position from Positions."
            )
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
            if now is None:
                say(
                    f"Saved leg {leg['symbol']} is not in the book, but the platform mode could not be "
                    "read; keeping it rather than assuming it is gone."
                )
                return
            say(f"Saved leg {leg['symbol']} is flat in positionbook; clearing stale state.")
            self.state["active_leg"] = None
            self._save()
        else:
            say(f"Reconciled open option leg: {leg['symbol']} qty={matched_qty}")

    def _order_status(self, order_id: str, strategy_name: str) -> tuple[str, float | None]:
        """One order-status read: (state, average price).

        ``state`` is ``complete``, ``rejected``, ``cancelled`` or ``unknown``.
        Unknown is what a status that could not be read at all answers - a rate
        limit, a timeout, a disconnected session - and it is not the same as
        "nothing happened".
        """
        try:
            res = self.client.orderstatus(order_id=order_id, strategy=strategy_name)
        except Exception:
            return "unknown", None
        if not isinstance(res, dict) or res.get("status") != "success":
            return "unknown", None
        data = res.get("data") or {}
        status = str(data.get("order_status", "")).lower()
        if status == "complete":
            avg_raw = data.get("average_price") or data.get("price")
            try:
                avg = float(avg_raw) if avg_raw is not None else None
            except (TypeError, ValueError):
                avg = None
            return "complete", avg
        if status == "rejected":
            return "rejected", None
        if status in ("cancelled", "canceled"):
            return "cancelled", None
        return "unknown", None

    def _position_quantity(self, symbol: str, exchange: str) -> tuple[int | None, float | None]:
        """Net quantity and average price this account holds for one symbol.

        Returns ``(None, None)`` when the position book cannot be read, which is
        different from ``(0, None)``: a book that answers and says flat is
        evidence, a book that does not answer is not.
        """
        try:
            pb = self.client.positionbook()
        except Exception:
            return None, None
        if not isinstance(pb, dict) or pb.get("status") != "success":
            return None, None
        qty = 0
        avg: float | None = None
        for row in pb.get("data") or []:
            if str(row.get("symbol", "")).upper() != symbol.upper():
                continue
            if str(row.get("exchange", "")).upper() != exchange.upper():
                continue
            try:
                qty += int(float(row.get("quantity", 0)))
            except (TypeError, ValueError):
                pass
            if avg is None:
                try:
                    candidate = float(row.get("average_price") or 0)
                except (TypeError, ValueError):
                    candidate = 0.0
                if candidate > 0:
                    avg = candidate
        return qty, avg

    def _option_positions(self, cfg: dict[str, Any]) -> dict[str, tuple[int, float | None]] | None:
        """Every non-zero option position on the configured exchange, or None.

        None means the position book could not be read, and a caller that has to
        decide whether a position is open must not read that as "flat".
        """
        try:
            pb = self.client.positionbook()
        except Exception:
            return None
        if not isinstance(pb, dict) or pb.get("status") != "success":
            return None
        positions: dict[str, tuple[int, float | None]] = {}
        underlying = str(cfg.get("underlying") or "").upper()
        exchange = str(cfg.get("option_exchange") or "").upper()
        for row in pb.get("data") or []:
            symbol = str(row.get("symbol", "")).upper()
            if not symbol.startswith(underlying):
                continue
            if not symbol.endswith(("CE", "PE")):
                # This run trades options only; a future or an index row is not
                # a position it could have opened.
                continue
            if str(row.get("exchange", "")).upper() != exchange:
                continue
            try:
                qty = int(float(row.get("quantity", 0)))
            except (TypeError, ValueError):
                continue
            if qty == 0:
                continue
            try:
                avg = float(row.get("average_price") or 0) or None
            except (TypeError, ValueError):
                avg = None
            positions[symbol] = (qty, avg)
        return positions

    def _strategy_holds(self, symbol: str, exchange: str, cfg: dict[str, Any]) -> bool | None:
        """Whether this strategy's own order book holds a completed BUY of the symbol.

        The position book is account-wide and carries no strategy, so a position
        found there is only adopted when this strategy's own completed order
        explains it. None means the order book could not be read.
        """
        try:
            ob = self.client.orderbook()
        except Exception:
            return None
        if not isinstance(ob, dict) or ob.get("status") != "success":
            return None
        strategy = str(cfg["strategy_name"])
        for row in ob.get("data") or []:
            if str(row.get("strategy") or "") != strategy:
                continue
            if str(row.get("symbol", "")).upper() != symbol.upper():
                continue
            if str(row.get("exchange", "")).upper() != exchange.upper():
                continue
            if str(row.get("action", "")).upper() != "BUY":
                continue
            if str(row.get("order_status", "")).lower() in ("complete", "completed", "filled"):
                return True
        return False

    def _adopt_unknown_leg(self, cfg: dict[str, Any]) -> bool | None:
        """Take up a NIFTY option this run bought but no longer has in state.

        Only used at the end of the day, and only for a position this strategy's
        own order book explains: adopting somebody else's option would sell
        their position. True when a leg was adopted, False when this run holds
        nothing, None when the books could not be read and nothing may be
        assumed.
        """
        if not self._books_match_run():
            return None
        positions = self._option_positions(cfg)
        if positions is None:
            say("Position book is unreadable; cannot confirm this run is flat.")
            return None
        if not positions:
            return False
        for symbol, (qty, avg) in positions.items():
            exchange = str(cfg.get("option_exchange") or "")
            holds = self._strategy_holds(symbol, exchange, cfg)
            if holds is None:
                say(f"Order book is unreadable; cannot tell whether {symbol} is this run's.")
                return None
            if not holds:
                continue
            direction = "CE" if symbol.upper().endswith("CE") else "PE"
            self.state["active_leg"] = {
                "direction": direction,
                "symbol": symbol,
                "exchange": exchange,
                "action": "BUY",
                "quantity": abs(qty),
                "lots": 0,
                "lotsize": abs(qty),
                "product": cfg["product"],
                "entry_price": float(avg or 0.0),
                "entry_order_id": None,
                "entry_bar_time": None,
                "entered_at": datetime.now(IST).isoformat(),
                "highest_ltp": float(avg or 0.0),
            }
            self._save()
            say(f"Adopted uncatalogued position {symbol} qty={abs(qty)} from the broker; it will be squared off.")
            return True
        return False

    def _finish_entry(self, pending: dict[str, Any], fill_price: float | None) -> None:
        entry_px = float(fill_price or 0.0)
        if entry_px <= 0:
            entry_px = self._quote_ltp(pending["symbol"], pending["exchange"]) or 0.0
        qty = int(pending["quantity"])
        self.state["active_leg"] = {
            "direction": pending["direction"],
            "symbol": pending["symbol"],
            "exchange": pending["exchange"],
            "action": "BUY",
            "quantity": qty,
            "lots": int(pending.get("lots") or 0),
            "lotsize": int(pending.get("lotsize") or qty),
            "product": pending["product"],
            "entry_price": entry_px,
            "entry_order_id": pending["order_id"],
            "entry_bar_time": pending.get("bar_time"),
            "entered_at": datetime.now(IST).isoformat(),
            "highest_ltp": entry_px,
        }
        self.state["pending_entry"] = None
        self.state["trades_today"] = int(self.state.get("trades_today") or 0) + 1
        self.state["last_signal"] = f"BUY_{pending['direction']}"
        self._save()
        say(f"Entered {pending['symbol']} @ {entry_px:.2f} (Order {pending['order_id']})")

    def _resolve_entry(self, cfg: dict[str, Any]) -> bool:
        pending = self.state.get("pending_entry")
        if not pending:
            return True
        state, avg = self._order_status(pending["order_id"], cfg["strategy_name"])
        if state == "complete":
            self._finish_entry(pending, avg)
            return True
        if state in ("rejected", "cancelled"):
            say(f"Entry order {pending['order_id']} was {state}; nothing was bought.")
            self.state["pending_entry"] = None
            self._save()
            return True
        if not self._books_match_run():
            return False
        qty, avg = self._position_quantity(pending["symbol"], pending["exchange"])
        if qty is None:
            return False
        if qty > 0:
            # The buy reached the market even though its status could not be
            # read. Take up what the broker actually holds, so a stop covers it.
            pending = {**pending, "quantity": abs(qty)}
            self._finish_entry(pending, avg)
            return True
        say(f"Entry order {pending['order_id']} is not filled and not held; forgetting it.")
        self.state["pending_entry"] = None
        self._save()
        return True

    def _finish_exit(self, pending: dict[str, Any], fill_price: float | None) -> None:
        leg = self.state.get("active_leg") or {}
        exit_px = float(fill_price or 0.0)
        if exit_px <= 0:
            exit_px = self._quote_ltp(pending["symbol"], pending["exchange"]) or float(
                leg.get("entry_price") or 0.0
            )
        entry_px = float(leg.get("entry_price") or 0.0)
        qty = int(pending["quantity"])
        pnl = (exit_px - entry_px) * qty if entry_px > 0 and exit_px > 0 else 0.0
        self.state["realized_pnl_today"] = round(
            float(self.state.get("realized_pnl_today") or 0.0) + pnl, 2
        )
        self.state["active_leg"] = None
        self.state["pending_exit"] = None
        self.state["last_signal"] = f"EXIT_{leg.get('direction') or pending.get('direction')}_{pending['reason']}"
        self._last_exit_ts = time.time()
        self._save()
        say(
            f"Closed {pending['symbol']} @ {exit_px:.2f} | Trade PnL: {pnl:+.2f} | "
            f"Day PnL: {self.state['realized_pnl_today']:+.2f}"
        )

    def _resolve_exit(self, cfg: dict[str, Any]) -> bool:
        pending = self.state.get("pending_exit")
        if not pending:
            return True
        state, avg = self._order_status(pending["order_id"], cfg["strategy_name"])
        if state == "complete":
            self._finish_exit(pending, avg)
            return True
        if state in ("rejected", "cancelled"):
            say(f"Exit order {pending['order_id']} was {state}; the leg is still open and will be retried.")
            self.state["pending_exit"] = None
            self._save()
            return True
        if not self._books_match_run():
            return False
        qty, avg = self._position_quantity(pending["symbol"], pending["exchange"])
        if qty is not None and qty <= 0:
            # The book says flat, so the sell reached the market even though its
            # status could not be read. Sending it again would open a short.
            self._finish_exit(pending, avg)
            return True
        return False

    def resolve_pending(self, cfg: dict[str, Any]) -> bool:
        """Settle an in-flight order. True when nothing is left pending.

        Runs before anything else on every tick. A pending order is never sent
        a second time: orderstatus answers first, and when it cannot be read,
        the position book decides whether the order reached the market.
        """
        if self.state.get("pending_exit"):
            return self._resolve_exit(cfg)
        if self.state.get("pending_entry"):
            return self._resolve_entry(cfg)
        return True

    def _check_mode(self, order_resp: dict[str, Any], kind: str) -> bool:
        """Whether an accepted order went where this run's position lives.

        The platform reads its analyzer toggle per order, not per run, so its
        answer is the only evidence of the destination. A changed destination
        while something is open means the order may not have moved it, and the
        caller must not record it as if it had.
        """
        went_to = "analyze" if str(order_resp.get("mode", "")) == "analyze" else "live"
        prev = self.state.get("mode")
        if prev is None:
            self.state["mode"] = went_to
            self._save()
            say(f"Orders from this run are going to the {self._mode_label(went_to)} destination.")
            return True
        if prev == went_to:
            self._note_mode_restored()
            return True
        held = bool(
            self.state.get("active_leg")
            or self.state.get("pending_entry")
            or self.state.get("pending_exit")
        )
        if not held:
            # Nothing is open at the earlier destination, so there is nothing to
            # strand: the run follows the platform, as a trader expects of a
            # strategy left running across a toggle.
            self.state["mode"] = went_to
            self._note_mode_restored()
            self._save()
            say(
                f"The platform's mode changed to {self._mode_label(went_to)} while this run was flat; "
                "it now sends there."
            )
            return True

        if kind == "entry":
            if went_to == "live":
                self._halt_mode(
                    "An entry order went to Live while this run was set up in Analyze mode. A real "
                    "position may have been opened at the broker. Check Positions in Live mode and close "
                    "it there if it exists; this run will send nothing further."
                )
            else:
                self._halt_mode(
                    "An entry order went to Analyze while this run was set up in Live mode, so nothing was "
                    "bought at the broker. This run will send nothing further until the platform is back "
                    "on Live."
                )
        else:
            leg = self.state.get("active_leg") or {}
            symbol = leg.get("symbol") or "the option leg"
            if went_to == "analyze":
                self._halt_mode(
                    f"An exit order for {symbol} went to Analyze mode, so the Live position it was meant "
                    "to close is still open. Switch the platform back to Live and close it from Positions; "
                    "this run will not send another exit while the modes differ."
                )
            else:
                self._halt_mode(
                    f"An exit order for {symbol} went to Live mode while the leg was opened in Analyze "
                    "mode. That sell may have opened a real position. Check Positions in Live mode; this "
                    "run will send nothing further."
                )
        return False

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
            # A pending entry may still become a position, so an exit cannot
            # call itself done while that entry's fate is unknown.
            if self.state.get("pending_entry"):
                say("An entry is still settling; the exit will be sent once it is known.")
                return False
            return True

        if self.state.get("pending_exit"):
            # A sell is already in flight. Sending another would sell twice and
            # leave the run short.
            self.resolve_pending(cfg)
            return self.state.get("active_leg") is None

        if not self._destination_allowed(holding=True):
            return False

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

        if not self._check_mode(resp, kind="exit"):
            # The sell went to the other destination, so it did not close this
            # leg. It is deliberately not recorded as pending: polling it would
            # only let the sandbox's answer look like this leg's fill.
            return False

        # Record the order before anything else can fail. From here the run has
        # a sell it cannot prove the outcome of, and that record is what stops
        # the next tick from selling again.
        self.state["pending_exit"] = {
            "order_id": str(resp.get("orderid") or ""),
            "symbol": leg["symbol"],
            "exchange": leg["exchange"],
            "quantity": int(leg["quantity"]),
            "product": leg["product"],
            "direction": leg.get("direction"),
            "reason": reason,
            "sent_at": datetime.now(IST).isoformat(),
        }
        self._save()

        self.resolve_pending(cfg)
        return self.state.get("active_leg") is None

    def enter_option_leg(self, option_type: str, cfg: dict[str, Any], bar_time_ms: int) -> bool:
        if self.state.get("active_leg") is not None:
            return False
        if self.state.get("halted_reason"):
            if self.state.get("halted_code") != "mode":
                return False
            # A mode halt can lift: the platform may have been put back. Flat,
            # a changed mode is followed rather than stopped on.
            if not self._destination_allowed(holding=False):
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

        if not self._destination_allowed(holding=False):
            return False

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

        if not self._check_mode(order_resp, kind="entry"):
            return False

        # Record the buy before anything else can fail, so a status that cannot
        # be read is settled against the position book instead of forgotten.
        self.state["pending_entry"] = {
            "order_id": str(order_resp.get("orderid") or ""),
            "symbol": resolved_symbol,
            "exchange": resolved_exchange,
            "quantity": qty,
            "lots": int(cfg["lots"]),
            "lotsize": lotsize,
            "product": cfg["product"],
            "direction": option_type,
            "bar_time": bar_time_ms,
            "sent_at": datetime.now(IST).isoformat(),
        }
        self._save()

        self.resolve_pending(cfg)
        return self.state.get("active_leg") is not None

    def handle_stance_transition(
        self, prev_stance: int, new_stance: int, cfg: dict[str, Any], bar_time_ms: int
    ) -> bool:
        """Act on a stance change. True when no order is left unresolved.

        A false answer means the engine's new stance must not be adopted as the
        previous one yet: the exit it asked for has not been confirmed, and the
        signal path has to be asked again rather than believe it is flat.
        """
        if prev_stance == new_stance:
            return self.resolve_pending(cfg)
        if new_stance == 0:
            if self.state.get("active_leg") or self.state.get("pending_entry"):
                return self.exit_active_leg("SIGNAL_CLOSE", cfg)
            return True

        target_opt = "CE" if new_stance == 1 else "PE"
        leg = self.state.get("active_leg")
        if leg and leg["direction"] != target_opt:
            if not self.exit_active_leg("SIGNAL_REVERSE", cfg):
                say("Reversal aborted because closing existing leg failed.")
                return False
        if self.state.get("active_leg") is None:
            if self.state.get("pending_entry"):
                return False
            return self.enter_option_leg(target_opt, cfg, bar_time_ms)
        return True

    def check_risk_and_eod(self, cfg: dict[str, Any]) -> None:
        self.state = roll_day_if_needed(self.state)
        self.resolve_pending(cfg)
        leg = self.state.get("active_leg")

        now_ist = datetime.now(IST)
        today_str = now_ist.strftime("%Y-%m-%d")
        if (
            cfg["product"] == "MIS"
            and _past_hhmm(now_ist, cfg["eod_squareoff_time"])
            and self.state.get("eod_squared_off_date") != today_str
        ):
            if self.state.get("pending_entry") or self.state.get("pending_exit"):
                say("End of day: an order is still settling; the day is not marked squared off yet.")
                return
            if not leg:
                adopted = self._adopt_unknown_leg(cfg)
                if adopted is None:
                    say("End of day: cannot confirm this run is flat, so the day is not marked squared off.")
                    return
                leg = self.state.get("active_leg")
                if not leg:
                    self.state["eod_squared_off_date"] = today_str
                    self._save()
                    return
            if self.exit_active_leg("EOD_SQUAREOFF", cfg):
                self.state["eod_squared_off_date"] = today_str
                self._save()
            return

        if not leg:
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
    """One runner at a time, whichever server started it.

    The lock is taken before the configuration is even read, so a second copy
    refuses in milliseconds and the service's start can tell the difference
    between "started" and "another one already is".
    """
    if claim_runner_lock() is None:
        held, other = probe_runner_lock()
        if not held:
            say("The runner lock could not be taken; the strategies folder is not writable.")
            return 3
        where = f" (pid {other})" if other else ""
        say(f"Another Nifty Two Options runner is already running{where}; this one will stop.")
        return 3
    try:
        return run()
    finally:
        release_runner_lock()


def run() -> int:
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
            # Settle any order whose fill was not confirmed before reading the
            # next command, so the state on disk is the truth.
            controller.resolve_pending(cfg)
            cmd = read_command()
            if cmd == CMD_CLOSE:
                controller.exit_active_leg("MANUAL_STOP", cfg)
                mark_command_done(CMD_CLOSED)
                break
            if cmd == CMD_SQUAREOFF:
                if controller.exit_active_leg("MANUAL_SQUAREOFF", cfg):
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
                    resolved = controller.handle_stance_transition(
                        prev_stance, new_stance, cfg, int(candle.time)
                    )
                    # The engine's new stance is adopted as the previous one only
                    # once the order it asked for is settled. Otherwise a failed
                    # exit would be forgotten and never asked for again.
                    if resolved:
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
