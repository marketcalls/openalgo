#!/usr/bin/env python3
"""Bring the stored NSE freeze limits to the ones in data/qtyfreeze.csv.

NSE revises its freeze limits on the last trading day of a month: the index limits
in a circular (NSE/FAOP/77683 for December 2026), and the limit of every underlying
in the Quantity Freeze file on its Contract Information page.

A fresh install picks the limits up from data/qtyfreeze.csv, but the startup hook
only seeds an empty table, so an existing install would keep its old limits, and
the exchange does not accept an order above the new ones. This migration updates
the NFO rows in place.

qty_freeze_shipped remembers the limit this install was last given for each
underlying. A row is changed only while it still holds that limit. One an admin set
to anything else on the Freeze Quantities page is left alone and reported, and one
an admin deleted stays deleted. An underlying this install was never given is added.
A row of a stock that has left F&O is not touched: it has no contracts.

An install from before that table existed is recognised by the values OpenAlgo
shipped or NSE published until December 2026 (`EARLIER`).

For the next revision, replace data/qtyfreeze.csv with NSE's file. Never add a
second script beside this one: migrate_all.py runs every script on every upgrade,
and NSE moves limits back to values an older script would treat as stale.

The table stores NSE's figure as published, not a whole number of lots: the order
paths round down to whole lots themselves.

An empty or missing table is left alone: the app seeds it from the CSV, and a
single inserted row would stop that.

The running app reads the table into memory at startup, so the new limits apply
once the app restarts (the update scripts restart it after migrating).

Idempotent, and safe to re-run.

Usage:
    cd upgrade
    uv run migrate_qty_freeze.py
    uv run migrate_qty_freeze.py --status
"""

import argparse
import csv
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

sys.path.insert(0, PROJECT_ROOT)
# Register the app's SQLite pragmas on this process's engines, so a migration
# waits the same 15s for a write lock the running app does instead of the
# sqlite3 default of 5s (GitHub issue #1726).
import _pragmas  # noqa: F401,E402
from sqlalchemy import Engine, create_engine, inspect  # noqa: E402
from sqlalchemy.exc import SQLAlchemyError  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402
from sqlalchemy.pool import NullPool  # noqa: E402

#: Symbol, limit held, NSE's limit, and what happens to the row.
Step = tuple[str, int | None, int, str]

TABLE = "qty_freeze"
EXCHANGE = "NFO"

SEED = os.path.join(PROJECT_ROOT, "data", "qtyfreeze.csv")

#: The first limits OpenAlgo shipped, in December 2025. Every install without a record in
#: qty_freeze_shipped was given these. The stocks kept them until December 2026.
FIRST_SEED = """
BANKNIFTY=600 FINNIFTY=1200 MIDCPNIFTY=2800 NIFTY=1800 NIFTYNXT50=600
360ONE=20000 ABB=5000 ABCAPITAL=93000 ADANIENSOL=27000 ADANIENT=9270 ADANIGREEN=24000
ADANIPORTS=14250 ALKEM=5000 AMBER=3000 AMBUJACEM=42000 ANGELONE=10000 APLAPOLLO=14000
APOLLOHOSP=3750 ASHOKLEY=150000 ASIANPAINT=10000 ASTRAL=17000 AUBANK=30000
AUROPHARMA=22000 AXISBANK=18750 BAJAJ-AUTO=3000 BAJAJFINSV=12500 BAJFINANCE=22500
BANDHANBNK=144000 BANKBARODA=87750 BANKINDIA=156000 BDL=14000 BEL=57000 BHARATFORG=20000
BHARTIARTL=14250 BHEL=78750 BIOCON=75000 BLUESTARCO=13000 BOSCHLTD=750 BPCL=59250
BRITANNIA=3750 BSE=7500 CAMS=30000 CANBK=202500 CDSL=14250 CGPOWER=34000 CHOLAFIN=12500
CIPLA=15000 COALINDIA=67500 COFORGE=15000 COLPAL=11250 CONCOR=50000 CROMPTON=90000
CUMMINSIND=6000 CYIENT=21250 DABUR=50000 DALBHARAT=13000 DELHIVERY=62250 DIVISLAB=4000
DIXON=1500 DLF=33000 DMART=6000 DRREDDY=18750 EICHERMOT=4000 ETERNAL=72750
EXIDEIND=72000 FEDERALBNK=100000 FORTIS=23250 GAIL=126000 GLENMARK=11250
GMRAIRPORT=209250 GODREJCP=20000 GODREJPROP=11000 GRASIM=10000 HAL=4500 HAVELLS=15000
HCLTECH=14000 HDFCAMC=9000 HDFCBANK=27500 HDFCLIFE=33000 HEROMOTOCO=4500 HFCL=285000
HINDALCO=28000 HINDPETRO=60750 HINDUNILVR=9000 HINDZINC=49000 HUDCO=111000
ICICIBANK=21000 ICICIGI=13000 ICICIPRULI=37000 IDEA=2144250 IDFCFIRSTB=278250 IEX=150000
IIFL=49500 INDHOTEL=30000 INDIANB=30000 INDIGO=4500 INDUSINDBK=28000 INDUSTOWER=68000
INFY=16000 INOXWIND=143000 IOC=146250 IRCTC=35000 IREDA=172500 IRFC=212500 ITC=64000
JINDALSTEL=25000 JIOFIN=70500 JSWENERGY=40000 JSWSTEEL=20250 JUBLFOOD=37500
KALYANKJIL=47000 KAYNES=4000 KEI=5250 KFINTECH=20000 KOTAKBANK=12000 KPITTECH=21250
LAURUSLABS=25500 LICHSGFIN=40000 LICI=28000 LODHA=22500 LT=7000 LTF=90000 LTIM=4500
LUPIN=12750 M&M=6000 MANAPPURAM=90000 MANKIND=11250 MARICO=36000 MARUTI=1500
MAXHEALTH=21000 MAZDOCK=8000 MCX=2500 MFSL=16000 MOTHERSON=246000 MPHASIS=8250
MUTHOOTFIN=8250 NATIONALUM=112500 NAUKRI=18750 NBCC=195000 NCC=108000 NESTLEIND=20000
NHPC=256000 NMDC=337500 NTPC=75000 NUVAMA=3000 NYKAA=93750 OBEROIRLTY=14000 OFSS=3000
OIL=56000 ONGC=90000 PAGEIND=600 PATANJALI=36000 PAYTM=21750 PERSISTENT=4000
PETRONET=95000 PFC=65000 PGEL=38000 PHOENIXLTD=14000 PIDILITIND=15000 PIIND=7000
PNB=240000 PNBHOUSING=26000 POLICYBZR=14000 POLYCAB=3750 POWERGRID=76000 POWERINDIA=1000
PPLPHARMA=131250 PRESTIGE=13500 RBLBANK=95250 RECLTD=56000 RELIANCE=15000 RVNL=76250
SAIL=188000 SAMMAANCAP=129000 SBICARD=32000 SBILIFE=11250 SBIN=30000 SHREECEM=750
SHRIRAMFIN=33000 SIEMENS=7000 SOLARINDS=2000 SONACOMS=49000 SRF=8000 SUNPHARMA=14000
SUPREMEIND=7000 SUZLON=451250 SYNGENE=40000 TATACONSUM=22000 TATAELXSI=4000
TATAPOWER=58000 TATASTEEL=165000 TATATECH=32000 TCS=7000 TECHM=18000 TIINDIA=8000
TITAGARH=29000 TITAN=7000 TMPV=56000 TORNTPHARM=7500 TORNTPOWER=17000 TRENT=5000
TVSMOTOR=7000 ULTRACEMCO=2000 UNIONBANK=177000 UNITDSPR=16000 UNOMINDA=16500 UPL=40650
VBL=45000 VEDL=46000 VOLTAS=18750 WIPRO=90000 YESBANK=933000 ZYDUSLIFE=27000
"""

FIRST_LIMITS = {
    symbol: int(limit) for symbol, limit in (entry.split("=") for entry in FIRST_SEED.split())
}

#: Underlying -> limits an install without a record may hold that the seed replaces.
EARLIER = {
    **{symbol: {limit} for symbol, limit in FIRST_LIMITS.items()},
    "NIFTY": {1800, 3510},
    "BANKNIFTY": {600, 900, 1440},
    "FINNIFTY": {1200, 1800, 3240},
    "MIDCPNIFTY": {2800, 5760},
    "NIFTYNXT50": {600, 1125},
    "NIFTYFPI": {8500, 53900},
}


def seeded_limits() -> dict[str, int]:
    """The limits a fresh install starts with.

    Returns:
        dict[str, int]: Underlying -> freeze limit.
    """
    with open(SEED, newline="") as handle:
        rows = csv.reader(handle)
        next(rows)
        return {row[1].strip(): int(row[2]) for row in rows if len(row) >= 3}


def resolve_sqlite_path(db_url: str) -> str:
    """Make a relative sqlite:/// path absolute against the project root.

    The documented invocation runs from upgrade/, and DATABASE_URL is relative
    by default ("sqlite:///db/openalgo.db"). Left relative it would point at
    upgrade/db/openalgo.db, which SQLAlchemy creates empty on connect, and the
    migration would report success against a database the app never opens.

    Args:
        db_url: The database URL.

    Returns:
        str: The URL with any relative SQLite path made absolute.
    """
    prefix = "sqlite:///"
    if not db_url.startswith(prefix):
        return db_url
    path = db_url[len(prefix) :]
    if not path or path == ":memory:" or os.path.isabs(path):
        return db_url
    return prefix + os.path.join(PROJECT_ROOT, path)


def get_database_url() -> str:
    """The database this instance uses.

    Returns:
        str: The SQLAlchemy URL.
    """
    from dotenv import load_dotenv

    load_dotenv(os.path.join(PROJECT_ROOT, ".env"))
    return resolve_sqlite_path(os.getenv("DATABASE_URL", "sqlite:///db/openalgo.db"))


def sqlite_file(db_url: str) -> str | None:
    """The file a sqlite URL points at, or None for any other backend.

    Args:
        db_url: The database URL.

    Returns:
        str | None: The file path.
    """
    prefix = "sqlite:///"
    if not db_url.startswith(prefix):
        return None
    path = db_url[len(prefix) :]
    return path if path and path != ":memory:" else None


def plan(engine: Engine) -> list[Step] | None:
    """What this migration would do to each underlying.

    Args:
        engine: An engine bound to the target database.

    Returns:
        list[Step] | None: One (symbol, current,
        new, action) per underlying, where action is "update", "insert",
        "current" (already at the new limit), "custom" or "deleted" (an admin's
        choice, left alone). None when the table is missing or empty and the
        app will seed it.
    """
    tables = set(inspect(engine).get_table_names())
    if TABLE not in tables:
        return None

    from database.qty_freeze_db import QtyFreeze, QtyFreezeShipped

    limits = seeded_limits()
    with Session(engine) as session:
        if session.query(QtyFreeze).count() == 0:
            return None
        rows = session.query(QtyFreeze.symbol, QtyFreeze.freeze_qty).filter(
            QtyFreeze.exchange == EXCHANGE, QtyFreeze.symbol.in_(list(limits))
        )
        current = {row.symbol: row.freeze_qty for row in rows}
        shipped = {}
        if QtyFreezeShipped.__tablename__ in tables:
            record = session.query(QtyFreezeShipped.symbol, QtyFreezeShipped.freeze_qty).filter(
                QtyFreezeShipped.exchange == EXCHANGE
            )
            shipped = {row.symbol: {row.freeze_qty} for row in record}
    replaceable = shipped or EARLIER
    given = shipped or FIRST_LIMITS

    steps = []
    for symbol, new in limits.items():
        value = current.get(symbol)
        if value is None:
            action = "deleted" if symbol in given else "insert"
        elif value == new:
            action = "current"
        else:
            action = "update" if value in replaceable.get(symbol, ()) else "custom"
        steps.append((symbol, value, new, action))
    return steps


def describe(step: Step) -> str:
    """One report line for a planned step.

    Args:
        step: A (symbol, current, new, action) tuple from plan().

    Returns:
        str: The line.
    """
    symbol, value, new, action = step
    shown = "absent" if value is None else str(value)
    if action == "update":
        return f"  {symbol:<11} {shown:>7} -> {new}"
    if action == "insert":
        return f"  {symbol:<11} {shown:>7} -> {new} (row added)"
    if action == "deleted":
        return f"  {symbol:<11} {shown:>7}    deleted by an admin, left out (NSE limit is {new})"
    return f"  {symbol:<11} {shown:>7}    set by an admin, left alone (NSE limit is {new})"


def report(steps: list[Step]) -> int:
    """Print every row that changes or that an admin decided on, and count the rest.

    Args:
        steps: What plan() returned.

    Returns:
        int: How many rows change.
    """
    for step in steps:
        if step[3] != "current":
            print(describe(step))
    actions = [step[3] for step in steps]
    print(f"  {actions.count('current')} row(s) already at NSE's limit.")
    if "custom" in actions:
        print("  To use NSE's limit for a row set by an admin, change it on the")
        print("  Freeze Quantities page.")
    return actions.count("update") + actions.count("insert")


def status(engine: Engine | None) -> bool:
    """Report what would change, without changing anything.

    Args:
        engine: An engine bound to the target database, or None when the
            database file does not exist yet.

    Returns:
        bool: True when the report was produced.
    """
    print("NSE freeze limits status")
    print("-" * 62)
    steps = plan(engine) if engine is not None else None
    if steps is None:
        print("No freeze quantities stored yet. The app seeds them from")
        print("data/qtyfreeze.csv, which already has the new limits.")
        return True
    pending = report(steps)
    print(f"Would change {pending} row(s)." if pending else "Nothing to change.")
    return True


def apply(engine: Engine) -> bool:
    """Write the new limits to every row this revision replaces.

    Args:
        engine: An engine bound to the target database.

    Returns:
        bool: True on success.
    """
    try:
        steps = plan(engine)
    except (SQLAlchemyError, OSError, ValueError) as exc:
        print(f"  [FAIL] Could not read the freeze quantities: {type(exc).__name__}: {exc}")
        return False

    if steps is None:
        print("  No freeze quantities stored yet. The app seeds them from")
        print("  data/qtyfreeze.csv, which already has the new limits.")
        return True

    pending = [step for step in steps if step[3] in ("update", "insert")]
    try:
        from database.qty_freeze_db import QtyFreeze, QtyFreezeShipped, record_shipped

        QtyFreezeShipped.__table__.create(engine, checkfirst=True)
        with Session(engine) as session:
            if session.query(QtyFreezeShipped).filter_by(exchange=EXCHANGE).count() == 0:
                record_shipped(session, EXCHANGE, FIRST_LIMITS)
            record_shipped(session, EXCHANGE, {step[0]: step[2] for step in steps})
            for symbol, value, new, action in pending:
                if action == "insert":
                    session.add(QtyFreeze(exchange=EXCHANGE, symbol=symbol, freeze_qty=new))
                    continue
                # Guarded on the old value, so a change an admin made since
                # plan() read the row is not overwritten.
                session.query(QtyFreeze).filter(
                    QtyFreeze.exchange == EXCHANGE,
                    QtyFreeze.symbol == symbol,
                    QtyFreeze.freeze_qty == value,
                ).update({QtyFreeze.freeze_qty: new}, synchronize_session=False)
            session.commit()
    except (SQLAlchemyError, OSError, ValueError) as exc:
        print(f"  [FAIL] Could not update the freeze quantities: {type(exc).__name__}: {exc}")
        return False

    report(steps)
    if pending:
        print(f"  [OK] Updated {len(pending)} row(s). Restart OpenAlgo to apply them.")
    else:
        print("  [OK] Nothing to change.")
    return True


def main() -> int:
    """Entry point.

    Returns:
        int: 0 on success, 1 on failure.
    """
    parser = argparse.ArgumentParser(
        description="Bring the stored NSE freeze limits to the ones in data/qtyfreeze.csv"
    )
    parser.add_argument(
        "--status", action="store_true", help="Report what would change without changing it"
    )
    args = parser.parse_args()

    db_url = get_database_url()
    # database.qty_freeze_db builds its own engine from DATABASE_URL at import;
    # unset, that import fails. Nothing is written through that engine.
    os.environ.setdefault("DATABASE_URL", db_url)
    path = sqlite_file(db_url)
    if path is not None and not os.path.exists(path):
        # Nothing to migrate, and connecting would create an empty file.
        return 0 if status(None) else 1

    engine = create_engine(db_url, poolclass=NullPool)
    try:
        if args.status:
            return 0 if status(engine) else 1
        print("=" * 62)
        print("Migration: NSE freeze limits")
        print("=" * 62)
        ok = apply(engine)
        print("-" * 62)
        print("Migration complete." if ok else "Migration failed. See the messages above.")
        return 0 if ok else 1
    finally:
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
