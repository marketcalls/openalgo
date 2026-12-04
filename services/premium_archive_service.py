"""Read-only NIFTY five-second archive. Combine samples before resampling."""
import csv
import gzip
import math
import os
import re
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

IST = timezone(timedelta(hours=5, minutes=30))
DEFAULT_ROOT = r"D:\Trading\Historical Data\NIFTY_Historical\Options"


def archive_root():
    return Path(os.environ.get("PREMIUM_OPTIONS_ARCHIVE", DEFAULT_ROOT)).resolve()


def contract(symbol):
    match = re.fullmatch(r"NIFTY(\d{2}[A-Z]{3}\d{2})(\d+)(CE|PE)", symbol)
    if not match:
        raise ValueError("The local archive supports NIFTY option contracts only")
    expiry = datetime.strptime(match[1], "%d%b%y").date()
    return expiry, match[2], match[3]


def files_for(symbol):
    expiry, strike, kind = contract(symbol)
    root = archive_root()
    folder = (root / expiry.isoformat()).resolve()
    if not folder.is_relative_to(root):
        raise ValueError("Invalid archive directory")
    # Files use either monthly YYMMM or weekly YY{1..9,O,N,D}DD symbols.
    prefixes = (expiry.strftime("%y%b").upper(),
                expiry.strftime("%y") + "123456789OND"[expiry.month - 1] + expiry.strftime("%d"))
    return sorted(p for p in folder.glob("*_5S.csv.gz")
                  if p.resolve().is_relative_to(root)
                  and any(p.name.startswith(f"NIFTY{prefix}{strike}{kind}_") for prefix in prefixes))


def search_contracts(query, expiry=None, limit=50):
    root = archive_root()
    if not root.is_dir():
        return []
    if expiry:
        dates = [datetime.strptime(expiry, "%Y-%m-%d").date()]
    else:
        match = re.search(r"\d{2}[A-Z]{3}\d{2}", query.upper())
        if match:
            dates = [datetime.strptime(match[0], "%d%b%y").date()]
        else:
            dates = sorted((datetime.strptime(p.name, "%Y-%m-%d").date()
                            for p in root.iterdir() if p.is_dir()
                            and re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.name)), reverse=True)[:8]
    rows = {}
    words = query.upper().split()
    for day in dates:
        folder = (root / day.isoformat()).resolve()
        if not folder.is_relative_to(root):
            continue
        prefixes = (day.strftime("%y%b").upper(),
                    day.strftime("%y") + "123456789OND"[day.month - 1] + day.strftime("%d"))
        for path in sorted(folder.glob("*_5S.csv.gz")):
            for prefix in prefixes:
                match = re.match(rf"NIFTY{prefix}(\d+)(CE|PE)_", path.name)
                if not match:
                    continue
                symbol = f"NIFTY{day.strftime('%d%b%y').upper()}{match[1]}{match[2]}"
                if all(word in symbol for word in words):
                    rows[symbol] = {"symbol": symbol, "exchange": "NFO", "name": symbol + " (5s archive)"}
                break
        if len(rows) >= limit:
            break
    return list(rows.values())[:limit]


@lru_cache(maxsize=8)
def _read_files(signatures):
    rows = {}
    for filename, _mtime, _size in signatures:
        with gzip.open(filename, "rt", newline="") as stream:
            for row in csv.DictReader(stream):
                stamp = int(row["timestamp"])
                values = tuple(float(row[key]) for key in ("open", "high", "low", "close", "volume"))
                if stamp % 5 or not all(math.isfinite(x) for x in values):
                    raise ValueError("Invalid five-second archive row")
                if stamp in rows and rows[stamp] != values:
                    raise ValueError("Conflicting overlapping archive rows")
                rows[stamp] = values
    return rows


def read_contract(symbol):
    files = files_for(symbol)
    if not files:
        raise FileNotFoundError(f"No five-second archive files for {symbol}")
    return _read_files(tuple((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in files))


def combined_history(ce, pe, interval, start, end):
    ce_expiry, _, ce_kind = contract(ce)
    pe_expiry, _, pe_kind = contract(pe)
    if ce_kind != "CE" or pe_kind != "PE" or ce_expiry != pe_expiry:
        raise ValueError("Choose CE and PE contracts with the same expiry")
    if not math.isfinite(start) or not math.isfinite(end) or end <= start or end - start > 366 * 86400:
        raise ValueError("Request a valid history window of at most one year")
    match = re.fullmatch(r"([1-9]\d*)(s|m|h)", interval)
    seconds = int(match[1]) * {"s": 1, "m": 60, "h": 3600}[match[2]] if match else None
    if seconds is not None and (seconds < 5 or seconds % 5 or seconds > 86400):
        raise ValueError("Archive intervals must be multiples of five seconds, up to one day")
    if seconds is None and interval not in ("D", "1d", "1D", "W", "1w", "M", "1M"):
        raise ValueError("Unsupported archive interval")
    calls, puts = read_contract(ce), read_contract(pe)
    output = {}
    paired = 0
    # Keep every aligned 5s opening and closing sample. Independent CE/PE
    # extrema cannot identify the actual combined extrema inside those 5s.
    for stamp in sorted(calls.keys() & puts.keys()):
        when = datetime.fromtimestamp(stamp, IST)
        midnight = when.replace(hour=0, minute=0, second=0, microsecond=0)
        if seconds is not None:
            anchor = int(midnight.timestamp()) + 9 * 3600 + 15 * 60
            bucket = anchor + (stamp - anchor) // seconds * seconds
        elif interval in ("W", "1w"):
            bucket = int((midnight - timedelta(days=midnight.weekday())).timestamp())
        elif interval in ("M", "1M"):
            bucket = int(midnight.replace(day=1).timestamp())
        else:
            bucket = int(midnight.timestamp())
        if not start <= bucket < end:
            continue
        a, b = calls[stamp], puts[stamp]
        opening, closing = a[0] + b[0], a[3] + b[3]
        high, low = max(opening, closing), min(opening, closing)
        bar = output.get(bucket)
        if bar is None:
            output[bucket] = {"time": bucket, "open": opening, "high": high,
                              "low": low, "close": closing, "volume": a[4] + b[4]}
        else:
            bar.update(high=max(bar["high"], high), low=min(bar["low"], low),
                       close=closing, volume=bar["volume"] + a[4] + b[4])
        paired += 1
    return {"bars": [{k: round(v, 6) if k != "time" else v for k, v in bar.items()}
                     for bar in output.values()], "source": "local-5s-archive", "sample_seconds": 5,
            "paired_samples": paired, "extrema": "paired-open-close-samples"}
