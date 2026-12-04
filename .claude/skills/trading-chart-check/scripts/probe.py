"""API and WebSocket probe for the /trading chart check.

Run from the OpenAlgo repo root:
    uv run python .claude/skills/trading-chart-check/scripts/probe.py [--seconds 25] [--exchanges NSE,NFO]

Read-only. The API key is read in process and never printed.
"""

import argparse
import json
import os
import sqlite3
import sys
import time
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, ".")

import httpx  # noqa: E402
import websocket  # noqa: E402
from dotenv import load_dotenv  # noqa: E402

load_dotenv(".env")
from database.auth_db import get_api_key_for_tradingview  # noqa: E402

IST = ZoneInfo("Asia/Kolkata")
HOST = os.getenv("OPENALGO_HOST", "http://127.0.0.1:5000")
WS_URL = os.getenv("OPENALGO_WS", "ws://127.0.0.1:8765")
DB = "db/openalgo.db"


def nearest(c, exchange, name, kind, today, monthly=False):
    rows = c.execute(
        "select symbol, expiry, strike from symtoken where exchange=? and name=? and instrumenttype like ?",
        (exchange, name, f"{kind}%"),
    ).fetchall()
    out = []
    for sym, exp, strike in rows:
        try:
            d = datetime.strptime(exp, "%d-%b-%y").date()
        except (TypeError, ValueError):
            continue
        if d >= today:
            out.append((d, sym, strike))
    out.sort()
    if monthly and out:
        # the last expiry of the nearest month that has more than today left
        by_month = defaultdict(list)
        for d, s, k in out:
            by_month[(d.year, d.month)].append((d, s, k))
        for key in sorted(by_month):
            last = max(by_month[key])
            if last[0] > today:
                return last[1]
    return out[0][1] if out else None


def session_for(c, timings, cal, t):
    """(open, close) of the calendar session on t's date, special sessions first; None if closed."""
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
    if t.weekday() >= 5 or cal not in timings:
        return None
    mid = t.replace(hour=0, minute=0, second=0, microsecond=0)
    s, e = timings[cal]
    return (mid + timedelta(milliseconds=s), mid + timedelta(milliseconds=e))


def pick_samples(c, exchanges, today, client, key):
    s = []
    if "NSE" in exchanges:
        s += [("RELIANCE", "NSE"), ("SBIN", "NSE")]
    if "BSE" in exchanges:
        s += [("RELIANCE", "BSE")]
    for sym, ex in [
        ("NIFTY", "NSE_INDEX"),
        ("BANKNIFTY", "NSE_INDEX"),
        ("FINNIFTY", "NSE_INDEX"),
        ("INDIAVIX", "NSE_INDEX"),
        ("SENSEX", "BSE_INDEX"),
        ("BANKEX", "BSE_INDEX"),
    ]:
        if (
            ex in exchanges
            and c.execute(
                "select 1 from symtoken where symbol=? and exchange=?", (sym, ex)
            ).fetchone()
        ):
            s.append((sym, ex))
    if "NFO" in exchanges:
        for n in ("NIFTY", "BANKNIFTY"):
            f = nearest(c, "NFO", n, "FUT", today)
            if f:
                s.append((f, "NFO"))
        # near-ATM call on the nearest NIFTY expiry
        try:
            ltp = float(
                client.post(
                    f"{HOST}/api/v1/quotes",
                    json={"apikey": key, "symbol": "NIFTY", "exchange": "NSE_INDEX"},
                ).json()["data"]["ltp"]
            )
            rows = c.execute(
                "select symbol, expiry, strike from symtoken where exchange='NFO' and name='NIFTY' "
                "and instrumenttype='CE'"
            ).fetchall()
            live = [
                (datetime.strptime(e, "%d-%b-%y").date(), abs(float(k) - ltp), sym)
                for sym, e, k in rows
                if datetime.strptime(e, "%d-%b-%y").date() >= today
            ]
            live.sort()
            first = live[0][0]
            s.append((min((x for x in live if x[0] == first), key=lambda x: x[1])[2], "NFO"))
        except Exception as e:  # noqa: BLE001
            print("ATM option pick failed:", e)
    if "BFO" in exchanges:
        f = nearest(c, "BFO", "SENSEX", "FUT", today)
        if f:
            s.append((f, "BFO"))
    if "CDS" in exchanges:
        f = nearest(c, "CDS", "USDINR", "FUT", today, monthly=True)
        if f:
            s.append((f, "CDS"))
    if "MCX" in exchanges:
        for n in ("CRUDEOIL", "GOLDM"):
            f = nearest(c, "MCX", n, "FUT", today + timedelta(days=1))
            if f:
                s.append((f, "MCX"))
    return s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=int, default=25)
    ap.add_argument("--exchanges", default="")
    a = ap.parse_args()

    c = sqlite3.connect(DB)
    row = c.execute(
        "select name, broker from auth where is_revoked=0 or is_revoked is null"
    ).fetchone()
    if not row:
        sys.exit("No logged-in broker session in db/openalgo.db - log in first.")
    user, broker = row
    plugin = json.loads(Path(f"broker/{broker}/plugin.json").read_text(encoding="utf-8"))
    exchanges = a.exchanges.split(",") if a.exchanges else plugin["supported_exchanges"]
    timings = {
        r[0]: (r[1], r[2])
        for r in c.execute("select exchange_code, start_offset, end_offset from market_timings")
    }

    key = get_api_key_for_tradingview(user)
    if not key:
        sys.exit("No API key - generate one at /apikey.")
    client = httpx.Client(timeout=30)
    today = datetime.now(IST).date()
    samples = pick_samples(c, exchanges, today, client, key)
    print(f"Broker: {broker}  exchanges: {exchanges}  samples: {len(samples)}\n")

    report, defects = {}, []
    for sym, ex in samples:
        r = {}
        q = client.post(
            f"{HOST}/api/v1/quotes", json={"apikey": key, "symbol": sym, "exchange": ex}
        ).json()
        r["ltp"] = (
            q["data"].get("ltp") if q.get("status") == "success" else f"ERR {q.get('message')}"
        )
        d = client.post(
            f"{HOST}/api/v1/depth", json={"apikey": key, "symbol": sym, "exchange": ex}
        ).json()
        r["depth"] = (
            f"b{len(d['data'].get('bids', []))}/a{len(d['data'].get('asks', []))}"
            if d.get("status") == "success"
            else f"ERR {d.get('message')}"
        )
        # The lookbacks /trading uses for the native sources of derived intervals
        # (2m <- 1m 30d, 45m <- 15m 60d, 3h/4h <- 1h 180d); one out-of-session bar
        # anywhere in them fails the derived chart with "Unknown source candle boundaries".
        for iv, days in (("1m", 30), ("5m", 60), ("15m", 60), ("1h", 180), ("D", 60)):
            h = client.post(
                f"{HOST}/api/v1/history",
                json={
                    "apikey": key,
                    "symbol": sym,
                    "exchange": ex,
                    "interval": iv,
                    "start_date": str(today - timedelta(days=days)),
                    "end_date": str(today),
                },
            ).json()
            if h.get("status") != "success":
                r[iv] = f"ERR {h.get('message')}"
                continue
            rows = h.get("data") or []
            r[iv] = len(rows)
            if iv != "D":
                if iv == "1m":
                    r["today"] = sum(
                        1
                        for x in rows
                        if datetime.fromtimestamp(x["timestamp"], IST).date() == today
                    )
                cal = {"NSE_INDEX": "NSE", "BSE_INDEX": "BSE"}.get(ex, ex)
                bad = []
                for x in rows:
                    t = datetime.fromtimestamp(x["timestamp"], IST)
                    sess = session_for(c, timings, cal, t)
                    if sess is None or t < sess[0] or t >= sess[1]:
                        bad.append(f"{t:%d-%b %H:%M} O{x['open']} C{x['close']} V{x['volume']}")
                if bad:
                    defects.append(
                        f"{ex}:{sym} {iv}: {len(bad)} bar(s) outside the calendar session, "
                        f"first {bad[0]}, last {bad[-1]}"
                    )
            else:
                for x in rows:
                    if min(x["open"], x["high"], x["low"]) <= 0:
                        t = datetime.fromtimestamp(x["timestamp"], IST)
                        defects.append(
                            f"{ex}:{sym} D candle with a zero at {t:%d-%m} "
                            f"O{x['open']} H{x['high']} L{x['low']} C{x['close']}"
                        )
        report[(sym, ex)] = r

    ticks = defaultdict(list)
    errors = []
    ws = websocket.create_connection(WS_URL, timeout=10)
    ws.send(json.dumps({"action": "authenticate", "api_key": key}))
    print("WS auth:", json.loads(ws.recv()).get("status"))
    for mode in (1, 2):
        for sym, ex in samples:
            ws.send(
                json.dumps({"action": "subscribe", "symbol": sym, "exchange": ex, "mode": mode})
            )
    ws.settimeout(2)
    end = time.time() + a.seconds
    while time.time() < end:
        try:
            m = json.loads(ws.recv())
        except websocket.WebSocketTimeoutException:
            continue
        if m.get("type") == "market_data":
            ticks[(m.get("symbol"), m.get("exchange"))].append((m.get("data") or {}).get("ltp"))
        elif m.get("status") == "error" or m.get("type") == "error":
            errors.append(m)
    ws.close()

    print(
        f"\n{'symbol':24}{'exchange':11}{'ltp':>12}  {'depth':10}{'1m':>6}{'today':>7}{'D':>5}{'ticks':>7}  range"
    )
    for (sym, ex), r in report.items():
        t = [x for x in ticks.get((sym, ex), []) if x is not None]
        rng = f"{min(t)}..{max(t)}" if t else "-"
        print(
            f"{sym:24}{ex:11}{str(r['ltp']):>12}  {r['depth'][:9]:10}{str(r.get('1m')):>6}"
            f"{str(r.get('today', '-')):>7}{str(r.get('D')):>5}{len(t):>7}  {rng}"
        )
        if not t:
            defects.append(f"{ex}:{sym} no WebSocket ticks in {a.seconds}s")
    if errors:
        print("\nWS errors:", *errors[:20], sep="\n  ")
    print("\nDefects:" if defects else "\nNo defects flagged.")
    for x in defects:
        print("  " + x)
    print("\nVisual check URLs:")
    for sym, ex in samples:
        print(f"  {HOST}/trading?symbol={sym}&exchange={ex}")


if __name__ == "__main__":
    main()
