"""API and WebSocket probe for the /trading chart check.

Run from the OpenAlgo repo root with the app running:
    uv run python .claude/skills/trading-chart-check/scripts/probe.py [--seconds 25] [--exchanges NSE,NFO]

Read-only. The API key is read in process and never printed.

It samples every exchange the logged-in broker's plugin.json lists, works out
which intervals the chart can offer and which native interval each one is
built from, reads each native interval over the widest range the chart reads
it, and flags what makes /trading refuse or misdraw a series: a bar outside
the calendar session, an invalid candle, a zero price, an exchange with no
market calendar. Then it streams LTP and Quote
ticks. An exchange it could not sample is reported as untested, never as clean.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sqlite3
import sys
import time
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

sys.path.insert(0, ".")

import httpx  # noqa: E402
import websocket  # noqa: E402
from dotenv import load_dotenv  # noqa: E402

load_dotenv(".env")
from database.auth_db import get_api_key_for_tradingview  # noqa: E402

Json = dict[str, Any]
Sample = tuple[str, str]
Session = tuple[datetime, datetime]

IST = ZoneInfo("Asia/Kolkata")
HOST = os.getenv("OPENALGO_HOST", "http://127.0.0.1:5000")
WS_URL = os.getenv("OPENALGO_WS", "ws://127.0.0.1:8765")
DB = "db/openalgo.db"

# The timeframe menu's presets (TimeframeMenu.tsx). Q and Y are a quarter and a
# year (3 and 12 months). Which of these a broker's menu offers depends on its
# native intervals, so the probe works the list out instead of assuming one.
PRESETS = [
    "1s", "5s", "10s", "15s", "30s", "45s",
    "1m", "2m", "3m", "5m", "10m", "15m", "30m", "45m",
    "1h", "2h", "3h", "4h",
    "D", "W", "M", "Q", "Y",
]  # fmt: skip
CALENDAR_SOURCE = {"W": ("D",), "M": ("D",), "Q": ("M", "D"), "Y": ("M", "D")}
# Calendars that trade every day: no weekend rule.
ALWAYS_OPEN = {"CRYPTO"}
# Index exchanges use their cash market's session in the market calendar.
CALENDAR_OF = {"NSE_INDEX": "NSE", "BSE_INDEX": "BSE", "MCX_INDEX": "MCX"}
INDICES = {
    "NSE_INDEX": ("NIFTY", "BANKNIFTY", "FINNIFTY", "INDIAVIX"),
    "BSE_INDEX": ("SENSEX", "BANKEX"),
    "GLOBAL_INDEX": ("GIFTNIFTY",),
}
CASH = {"NSE": ("RELIANCE", "SBIN"), "BSE": ("RELIANCE",)}
FUTURES = {
    "NFO": (("NIFTY", False), ("BANKNIFTY", False)),
    "BFO": (("SENSEX", False),),
    "CDS": (("USDINR", True),),  # weekly USDINR is often untraded: take a monthly
    "MCX": (("CRUDEOIL", False), ("GOLDM", False)),
}


def out(*parts: object) -> None:
    """Write one line to stdout."""
    sys.stdout.write(" ".join(str(p) for p in parts) + "\n")


@dataclass
class Report:
    """Everything the probe found, printed at the end."""

    rows: dict[Sample, Json] = field(default_factory=dict)
    defects: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    untested: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- intervals


def intraday_seconds(interval: str) -> int | None:
    """Length of a seconds, minutes or hours interval in seconds; None for calendar ones."""
    m = re.fullmatch(r"(\d+)([smh])", interval)
    if not m:
        return None
    return int(m.group(1)) * {"s": 1, "m": 60, "h": 3600}[m.group(2)]


def lookback_days(interval: str) -> int:
    """Mirror of lookbackDays in frontend/src/lib/trading/intervals.ts."""
    m = re.fullmatch(r"(\d+)([smh])", interval)
    if m:
        n = int(m.group(1))
        if m.group(2) == "s":
            return 2
        if m.group(2) == "h":
            return 180
        return 7 if n <= 1 else 30 if n <= 5 else 60 if n <= 15 else 120
    months = {"Q": 3, "Y": 12}.get(interval)
    if months:
        return min(30 * 365, max(10 * 365, months * 31 * 40))
    return {"D": 3 * 365, "W": 5 * 365, "M": 10 * 365}.get(interval, 30)


def source_for(interval: str, native: list[str]) -> str | None:
    """The native interval the chart builds this one from, or None if it cannot."""
    if interval in native:
        return interval
    if interval in CALENDAR_SOURCE:
        return next((s for s in CALENDAR_SOURCE[interval] if s in native), None)
    secs = intraday_seconds(interval)
    if secs is None:
        return None
    divisors = [
        (n_secs, n)
        for n in native
        if (n_secs := intraday_seconds(n)) and n_secs < secs and secs % n_secs == 0
    ]
    return max(divisors)[1] if divisors else None


def read_plan(native: list[str]) -> tuple[dict[str, str], dict[str, int]]:
    """Each offered interval's source, and how many days of each source the chart reads.

    The menu offers every interval the broker lists, even one outside the
    presets (Fyers' 20m), as well as the presets it can build.
    """
    offered = dict.fromkeys([*PRESETS, *native])
    sources = {iv: src for iv in offered if (src := source_for(iv, native))}
    days: dict[str, int] = {}
    for iv, src in sources.items():
        days[src] = max(days.get(src, 0), lookback_days(iv))
    return sources, days


# ---------------------------------------------------------------- calendar


_SESSIONS: dict[tuple[str, date], Session | None] = {}


def session_for(
    c: sqlite3.Connection, timings: dict[str, tuple[int, int]], cal: str, t: datetime
) -> Session | None:
    """(open, close) of the calendar session on t's date, special sessions first; None if closed.

    Looked up once per calendar and date.
    """
    key = (cal, t.date())
    if key not in _SESSIONS:
        _SESSIONS[key] = _lookup_session(c, timings, cal, t)
    return _SESSIONS[key]


def _lookup_session(
    c: sqlite3.Connection, timings: dict[str, tuple[int, int]], cal: str, t: datetime
) -> Session | None:
    row = c.execute(
        "select x.is_open, x.start_time, x.end_time from market_holidays h "
        "join market_holiday_exchanges x on x.holiday_id = h.id "
        "where h.holiday_date = ? and x.exchange_code = ?",
        (t.strftime("%Y-%m-%d"), cal),
    ).fetchone()
    if row:
        if not row[0] or not row[1]:
            return None
        return (
            datetime.fromtimestamp(row[1] / 1000, IST),
            datetime.fromtimestamp(row[2] / 1000, IST),
        )
    if cal not in timings or (t.weekday() >= 5 and cal not in ALWAYS_OPEN):
        return None
    mid = t.replace(hour=0, minute=0, second=0, microsecond=0)
    s, e = timings[cal]
    return (mid + timedelta(milliseconds=s), mid + timedelta(milliseconds=e))


# ---------------------------------------------------------------- samples


def _expiry(text: str | None) -> date | None:
    try:
        return datetime.strptime(text or "", "%d-%b-%y").date()
    except ValueError:
        return None


def nearest_future(
    c: sqlite3.Connection, exchange: str, name: str | None, today: date, monthly: bool = False
) -> str | None:
    """The nearest live futures contract; with monthly, the last expiry of the nearest month."""
    sql = "select symbol, expiry from symtoken where exchange=? and instrumenttype like 'FUT%'"
    args: tuple[str, ...] = (exchange,)
    if name:
        sql += " and name=?"
        args = (exchange, name)
    live = sorted(
        (d, sym) for sym, exp in c.execute(sql, args) if (d := _expiry(exp)) and d >= today
    )
    if not live:
        return None
    if not monthly:
        return live[0][1]
    by_month: dict[tuple[int, int], list[tuple[date, str]]] = defaultdict(list)
    for d, sym in live:
        by_month[(d.year, d.month)].append((d, sym))
    lasts = [max(by_month[k]) for k in sorted(by_month)]
    return next((sym for d, sym in lasts if d > today), live[0][1])


def atm_call(c: sqlite3.Connection, today: date, ltp: float) -> str | None:
    """The NIFTY call nearest the money on the nearest expiry."""
    rows = c.execute(
        "select symbol, expiry, strike from symtoken where exchange='NFO' and name='NIFTY' "
        "and instrumenttype='CE'"
    ).fetchall()
    live = [(d, abs(float(k) - ltp), sym) for sym, e, k in rows if (d := _expiry(e)) and d >= today]
    if not live:
        return None
    first = min(live)[0]
    return min(x for x in live if x[0] == first)[2]


def exists(c: sqlite3.Connection, symbol: str, exchange: str) -> bool:
    """True if the master contract has this symbol."""
    sql = "select 1 from symtoken where symbol=? and exchange=?"
    return c.execute(sql, (symbol, exchange)).fetchone() is not None


def any_symbol(c: sqlite3.Connection, exchange: str, today: date) -> str | None:
    """A fallback sample for an exchange with no picker: a near future, else any listed symbol."""
    fut = nearest_future(c, exchange, None, today)
    if fut:
        return fut
    row = c.execute(
        "select symbol from symtoken where exchange=? and (expiry is null or expiry='') "
        "order by symbol limit 1",
        (exchange,),
    ).fetchone()
    return row[0] if row else None


def samples_for(c: sqlite3.Connection, ex: str, today: date, nifty_ltp: float | None) -> list[str]:
    """The sample symbols for one exchange; empty if the master contract has none."""
    if ex in CASH or ex in INDICES:
        picked = [s for s in {**CASH, **INDICES}[ex] if exists(c, s, ex)]
    elif ex in FUTURES:
        # MCX contracts expiring today stop trading early: start from tomorrow.
        start = today + timedelta(days=1) if ex == "MCX" else today
        found = (nearest_future(c, ex, n, start, monthly) for n, monthly in FUTURES[ex])
        picked = [f for f in found if f]
        if ex == "NFO" and nifty_ltp:
            call = atm_call(c, today, nifty_ltp)
            picked += [call] if call else []
    else:
        picked = []
    if not picked:
        fallback = any_symbol(c, ex, today)
        picked = [fallback] if fallback else []
    return picked


# ---------------------------------------------------------------- API


def api(client: httpx.Client, endpoint: str, payload: Json) -> Json:
    """POST to /api/v1/<endpoint>; a transport or decoding failure comes back as an error reply."""
    try:
        reply = client.post(f"{HOST}/api/v1/{endpoint}", json=payload).json()
    except (httpx.HTTPError, ValueError) as exc:
        return {"status": "error", "message": f"{type(exc).__name__}: {exc}"}
    return reply if isinstance(reply, dict) else {"status": "error", "message": "not an object"}


PRICES = ("open", "high", "low", "close")


def _finite(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def candle_fault(x: Json) -> str | None:
    """Why the chart would refuse this bar ("History contains an invalid candle"), or None.

    The check openalgo-charts makes: every price a finite number, the high at or
    above the open, close and low, the low at or below the open and close, and a
    volume that is absent or a finite number not below zero (a null volume is
    refused).
    """
    if not all(_finite(x.get(k)) for k in PRICES):
        return "a missing or non-numeric price"
    o, h, lo, cl = (x[k] for k in PRICES)
    if h < max(o, cl, lo) or lo > min(o, cl):
        return "a high below the open, close or low, or a low above the open or close"
    if "volume" in x and not (_finite(x["volume"]) and x["volume"] >= 0):
        return "a volume that is negative or not a number"
    return None


def has_zero_price(x: Json) -> bool:
    """A bar the chart draws down to 0, which flattens the price scale (TR-06)."""
    return any(_finite(x.get(k)) and x[k] == 0 for k in PRICES)


@dataclass
class Ctx:
    """What every check needs."""

    db: sqlite3.Connection
    client: httpx.Client
    key: str
    today: date
    timings: dict[str, tuple[int, int]]
    days: dict[str, int]


def check_quotes(ctx: Ctx, sym: str, ex: str, rep: Report) -> Json:
    """Quote and depth for one sample; failures become defects."""
    body = {"apikey": ctx.key, "symbol": sym, "exchange": ex}
    row: Json = {}
    q = api(ctx.client, "quotes", body)
    row["ltp"] = q["data"].get("ltp") if q.get("status") == "success" else "ERR"
    d = api(ctx.client, "depth", body)
    if d.get("status") == "success":
        row["depth"] = f"b{len(d['data'].get('bids', []))}/a{len(d['data'].get('asks', []))}"
    else:
        row["depth"] = "ERR"
    for name, reply in (("quotes", q), ("depth", d)):
        if reply.get("status") != "success":
            rep.defects.append(f"{ex}:{sym} {name} failed: {reply.get('message')}")
    return row


def check_bars(ctx: Ctx, sym: str, ex: str, iv: str, rows: list[Json]) -> list[str]:
    """Defects in one source interval's bars."""
    found: list[str] = []
    faults = [(x, f) for x in rows if (f := candle_fault(x))]
    if faults:
        x, why = faults[0]
        t = datetime.fromtimestamp(x["timestamp"], IST)
        found.append(
            f"{ex}:{sym} {iv}: {len(faults)} invalid candle(s), first {t:%d-%b-%y %H:%M} with {why} "
            f"O{x.get('open')} H{x.get('high')} L{x.get('low')} C{x.get('close')}"
        )
    zeros = [x for x in rows if not candle_fault(x) and has_zero_price(x)]
    if zeros:
        t = datetime.fromtimestamp(zeros[0]["timestamp"], IST)
        found.append(
            f"{ex}:{sym} {iv}: {len(zeros)} bar(s) with a zero price, first {t:%d-%b-%y %H:%M}; "
            "the chart draws them down to 0, which flattens the price scale"
        )
    cal = CALENDAR_OF.get(ex, ex)
    if intraday_seconds(iv) is None or cal not in ctx.timings:
        return found
    bad = []
    for x in rows:
        t = datetime.fromtimestamp(x["timestamp"], IST)
        sess = session_for(ctx.db, ctx.timings, cal, t)
        if sess is None or t < sess[0] or t >= sess[1]:
            bad.append(f"{t:%d-%b-%y %H:%M:%S} O{x['open']} C{x['close']} V{x.get('volume')}")
    if bad:
        found.append(
            f"{ex}:{sym} {iv}: {len(bad)} bar(s) outside the calendar session, "
            f"first {bad[0]}, last {bad[-1]}"
        )
    return found


def check_history(ctx: Ctx, sym: str, ex: str, rep: Report) -> Json:
    """Read every source interval over the widest range the chart reads it."""
    row: Json = {}
    for iv, days in ctx.days.items():
        h = api(
            ctx.client,
            "history",
            {
                "apikey": ctx.key,
                "symbol": sym,
                "exchange": ex,
                "interval": iv,
                "start_date": str(ctx.today - timedelta(days=days)),
                "end_date": str(ctx.today),
            },
        )
        if h.get("status") != "success":
            row[iv] = "ERR"
            rep.defects.append(f"{ex}:{sym} {iv} history ({days}d) failed: {h.get('message')}")
            continue
        rows = h.get("data") or []
        row[iv] = len(rows)
        rep.defects.extend(check_bars(ctx, sym, ex, iv, rows))
    return row


# ---------------------------------------------------------------- stream


def stream(key: str, samples: list[Sample], seconds: int, rep: Report) -> dict[Sample, list[float]]:
    """Subscribe LTP and Quote for every sample and collect LTPs for a while."""
    ticks: dict[Sample, list[float]] = defaultdict(list)
    try:
        ws = websocket.create_connection(WS_URL, timeout=10)
    except (OSError, websocket.WebSocketException) as exc:
        rep.defects.append(f"WebSocket proxy at {WS_URL} unreachable: {exc}")
        return ticks
    try:
        ws.send(json.dumps({"action": "authenticate", "api_key": key}))
        auth = json.loads(ws.recv())
        if auth.get("status") != "success":
            rep.defects.append(f"WebSocket authentication refused: {auth.get('message')}")
            return ticks
        for mode in (1, 2):
            for sym, ex in samples:
                sub = {"action": "subscribe", "symbol": sym, "exchange": ex, "mode": mode}
                ws.send(json.dumps(sub))
        ws.settimeout(2)
        end = time.time() + seconds
        while time.time() < end:
            try:
                m = json.loads(ws.recv())
            except websocket.WebSocketTimeoutException:
                continue
            if m.get("type") == "market_data" and (ltp := (m.get("data") or {}).get("ltp")):
                ticks[(m.get("symbol"), m.get("exchange"))].append(ltp)
            elif m.get("status") == "error" or m.get("type") == "error":
                rep.defects.append(f"WebSocket error: {m.get('message') or m}")
    except (OSError, ValueError, websocket.WebSocketException) as exc:
        rep.defects.append(f"WebSocket stream failed: {exc}")
    finally:
        ws.close()
    return ticks


def judge_ticks(ctx: Ctx, ticks: dict[Sample, list[float]], seconds: int, rep: Report) -> None:
    """No ticks is a defect only while the exchange's session is open."""
    now = datetime.now(IST)
    for sym, ex in rep.rows:
        rep.rows[(sym, ex)]["ticks"] = ticks.get((sym, ex), [])
        if ticks.get((sym, ex)):
            continue
        sess = session_for(ctx.db, ctx.timings, CALENDAR_OF.get(ex, ex), now)
        msg = f"{ex}:{sym} no WebSocket ticks in {seconds}s"
        if sess and sess[0] <= now < sess[1]:
            rep.defects.append(msg)
        else:
            rep.warnings.append(f"{msg} (no open session in the calendar now)")


# ---------------------------------------------------------------- main


def print_report(rep: Report, sources: dict[str, str], samples: list[Sample]) -> None:
    """The table, then defects, warnings and what was not tested."""
    built = ", ".join(f"{iv}<-{src}" for iv, src in sources.items() if iv != src)
    native = " ".join(iv for iv, src in sources.items() if iv == src)
    out(f"Native intervals: {native}\nBuilt by the chart: {built}\n")
    skip = {"ltp", "depth", "ticks"}
    cols = list(dict.fromkeys(k for r in rep.rows.values() for k in r if k not in skip))
    head = f"{'symbol':26}{'exchange':13}{'ltp':>12}  {'depth':9}"
    out(head + "".join(f"{c:>7}" for c in cols) + "  ticks")
    for (sym, ex), r in rep.rows.items():
        t = r.get("ticks") or []
        rng = f" {min(t)}..{max(t)}" if t else ""
        out(
            f"{sym:26}{ex:13}{r['ltp']!s:>12}  {r['depth']!s:9}"
            + "".join(f"{r.get(c, '-')!s:>7}" for c in cols)
            + f"  {len(t)}{rng}"
        )
    sections = (("Defects", rep.defects), ("Warnings", rep.warnings), ("Untested", rep.untested))
    for title, items in sections:
        if items:
            out(f"\n{title}:")
            for x in items:
                out("  " + x)
    if not rep.rows:
        out("\nNothing was checked: no samples.")
    elif not rep.defects:
        out(f"\nNo defects flagged on the {len(rep.rows)} samples above.")
    out("\nVisual check URLs:")
    for sym, ex in samples:
        out(f"  {HOST}/trading?symbol={sym}&exchange={ex}")


def open_context(
    c: sqlite3.Connection, client: httpx.Client, exchanges_arg: str
) -> tuple[Ctx, list[str], dict[str, str]]:
    """Broker, exchanges, API key, market calendar and the interval plan."""
    sql = "select name, broker from auth where is_revoked=0 or is_revoked is null"
    row = c.execute(sql).fetchone()
    if not row:
        sys.exit("No logged-in broker session in db/openalgo.db - log in first.")
    user, broker = row
    plugin = json.loads(Path(f"broker/{broker}/plugin.json").read_text(encoding="utf-8"))
    supported: list[str] = plugin["supported_exchanges"]
    exchanges = exchanges_arg.split(",") if exchanges_arg else supported
    unknown = [e for e in exchanges if e not in supported]
    if unknown:
        sys.exit(
            f"{broker} does not support {', '.join(unknown)}; it supports {', '.join(supported)}."
        )
    key = get_api_key_for_tradingview(user)
    if not key:
        sys.exit("No API key - generate one at /apikey.")
    iv = api(client, "intervals", {"apikey": key})
    if iv.get("status") != "success":
        sys.exit(f"Could not read the broker's intervals: {iv.get('message')}")
    native = [x for group in iv["data"].values() for x in group]
    sources, days = read_plan(native)
    timings = {
        r[0]: (r[1], r[2])
        for r in c.execute("select exchange_code, start_offset, end_offset from market_timings")
    }
    ctx = Ctx(c, client, key, datetime.now(IST).date(), timings, days)
    out(f"Broker: {broker}  exchanges: {', '.join(exchanges)}")
    return ctx, exchanges, sources


def main() -> None:
    """Probe every sample, stream, and print the report."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=int, default=25, help="stream window")
    ap.add_argument("--exchanges", default="", help="comma list; default every supported exchange")
    a = ap.parse_args()

    rep = Report()
    with closing(sqlite3.connect(DB)) as c, httpx.Client(timeout=60) as client:
        ctx, exchanges, sources = open_context(c, client, a.exchanges)
        nq = api(client, "quotes", {"apikey": ctx.key, "symbol": "NIFTY", "exchange": "NSE_INDEX"})
        nifty = float(nq["data"]["ltp"]) if nq.get("status") == "success" else None
        samples: list[Sample] = []
        for ex in exchanges:
            picked = samples_for(c, ex, ctx.today, nifty)
            if not picked:
                rep.untested.append(f"{ex}: no symbol in the master contract to sample")
            samples += [(s, ex) for s in picked]
        built = [iv for iv, src in sources.items() if iv != src]
        for ex in exchanges:
            cal = CALENDAR_OF.get(ex, ex)
            if built and cal not in ctx.timings:
                rep.warnings.append(
                    f"{ex}: no market calendar (market_timings has no {cal} row), so every "
                    f"interval the chart builds ({', '.join(built)}) fails with 'Unknown source "
                    "candle boundaries'. Not a broker history fault; its bars were not "
                    "session-checked."
                )
        for sym, ex in samples:
            rep.rows[(sym, ex)] = check_quotes(ctx, sym, ex, rep) | check_history(ctx, sym, ex, rep)
        if samples:
            judge_ticks(ctx, stream(ctx.key, samples, a.seconds, rep), a.seconds, rep)
    print_report(rep, sources, samples)


if __name__ == "__main__":
    main()
