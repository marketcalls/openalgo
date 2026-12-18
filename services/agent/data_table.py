"""A stored tool result read as a table: its rows, its columns and what each column holds.

A data tool answers with JSON the platform or a connector produced. This module
finds the rows in that JSON, flattens each into cells, and says what every
column is: text, a figure or a time, and for a figure whether it is a price, a
count, money or a percent, read from the whole words of its key. The views
(:mod:`services.agent.data_shapes`) and their text (:mod:`services.agent.data_text`)
read only this table.
"""

from __future__ import annotations

import itertools
import math
import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, TypeGuard
from zoneinfo import ZoneInfo

__all__ = [
    "BROKER_READS",
    "MAX_ROWS",
    "NUMBER",
    "TEXT",
    "TIME",
    "Column",
    "Named",
    "Table",
    "axis_labels",
    "cell_kind",
    "currency_of",
    "exchange_of",
    "figure_format",
    "is_change",
    "is_number",
    "key_words",
    "read_table",
    "time_labels",
    "time_value",
]

IST = ZoneInfo("Asia/Kolkata")
#: Columns a table reads; an option chain with its Greeks is 41. A column a view names is read past it.
MAX_COLUMNS = 48
MAX_ROWS = 500

TEXT = "text"
NUMBER = "number"
TIME = "time"

_TIME_KEYS = {"time", "timestamp", "date", "datetime", "ts", "day", "month", "period", "quarter"}
_ISO_DATE = re.compile(r"^\d{4}-\d{2}(?:-\d{2})?(?:[ T]\d{2}:\d{2}(?::\d{2})?.*)?$")
#: Order and trade books carry the broker's own clock, such as AngelOne's
#: ``17-Dec-2025 10:54:03`` or Flattrade's ``09:41:01 17-12-2025``, in IST.
_BOOK_TIMES = ("%d-%b-%Y %H:%M:%S", "%H:%M:%S %d-%m-%Y", "%d-%m-%Y %H:%M:%S")
#: A month or a quarter as filings and shareholding patterns name it: ``Mar 2026``.
_MONTHS = ("%b %Y", "%b-%Y", "%B %Y")
#: Brokers send many figures as text ("342.50"); such a column is read as figures.
_FIGURE_TEXT = re.compile(r"^[+-]?\d+(?:\.\d+)?$")
#: Columns whose digits name a thing rather than count one: an order id, a
#: token, a scrip code or a BSE symbol stay text.
_NAMES_A_THING = re.compile(
    r"(?:^|_)(?:id|orderid|tradeid|token|code|isin|symbol|tradingsymbol|scrip)$", re.I
)
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_CURRENCY_CODE = re.compile(r"[A-Za-z]{3}")
#: What an Indian broker's read is in, unless it says otherwise.
RUPEES = "INR"
#: The exchange code of reads in another currency (Delta Exchange's crypto contracts).
_NOT_RUPEES = frozenset({"CRYPTO"})
#: The platform's reads of an Indian broker, whose money is in rupees unless they say otherwise.
BROKER_READS = frozenset(
    {
        "get_funds",
        "get_positions",
        "get_holdings",
        "get_orderbook",
        "get_tradebook",
        "get_open_position",
        "get_order_status",
        "get_quote",
        "get_quotes",
        "get_depth",
        "get_history",
        "get_option_chain",
        "get_option_greeks",
        "get_synthetic_future",
        "scan_symbols",
        "compute_indicator",
        "compute_indicators_batch",
        "run_backtest",
    }
)

#: Whole words of a key that say what its figure is. A key's words are split at
#: underscores, dots and camel case (``totalTradedVolume``); brokers also glue
#: words together (``availablecash``), read by the endings below.
_PERCENT_WORDS = frozenset({"pct", "percent", "perc", "percentage", "weight", "weightage", "%"})
_PERCENT_KEYS = frozenset({"pchange", "pnlpercent", "changepercent", "percentchange", "perchange"})
_PERCENT_ENDINGS = ("pct", "percent", "percentage")
_COUNT_WORDS = frozenset(
    {"qty", "quantity", "volume", "count", "lots", "oi", "orders", "trades", "shares"}
)
_COUNT_ENDINGS = ("qty", "quantity", "volume", "openinterest")
_MONEY_WORDS = frozenset(
    {
        "pnl",
        "value",
        "amount",
        "cash",
        "margin",
        "collateral",
        "investment",
        "cost",
        "turnover",
        "payout",
        "charges",
    }
)
_MONEY_ENDINGS = ("value", "cash", "amount", "pnl", "margin", "debits", "realized", "charges")
_CHANGE_WORDS = frozenset(
    {"chg", "change", "pnl", "return", "returns", "gain", "loss", "growth", "diff", "delta", "move"}
)
_CHANGE_ENDINGS = ("change", "chg", "pnl", "pnlpercent", "return", "returns")

#: Words in column keys as a trader reads them in a heading.
_SPOKEN = {
    "ltp": "LTP",
    "pnl": "P&L",
    "pnlpercent": "P&L %",
    "pct": "%",
    "pchange": "Change %",
    "oi": "OI",
    "fii": "FII",
    "dii": "DII",
    "pe": "PE",
    "pb": "PB",
    "eps": "EPS",
    "roe": "ROE",
    "nav": "NAV",
    "iv": "IV",
    "rsi": "RSI",
    "sma": "SMA",
    "ema": "EMA",
    "vwap": "VWAP",
    "atr": "ATR",
    "isin": "ISIN",
    "ce": "CE",
    "52w": "52 week",
    "availablecash": "Available cash",
    "utiliseddebits": "Utilised debits",
    "m2mrealized": "Realised M2M",
    "m2munrealized": "Unrealised M2M",
    "averageprice": "Average price",
    "pricetype": "Price type",
    "orderid": "Order ID",
}


@dataclass(frozen=True)
class Column:
    """One column of a table: its key in the rows, how it reads, and its kind."""

    key: str
    label: str
    kind: str


@dataclass(frozen=True)
class Table:
    """A result read as rows of cells, one cell per column."""

    columns: tuple[Column, ...]
    rows: tuple[tuple[Any, ...], ...]
    #: Rows the result held past :data:`MAX_ROWS`.
    dropped: int = 0
    #: What the read itself left out, in words, when its answer says it left rows out.
    cut: str | None = None
    #: The columns past :data:`MAX_COLUMNS` whose cells are not read.
    hidden: tuple[Column, ...] = ()

    def index(self, key: str) -> int | None:
        for position, column in enumerate(self.columns):
            if column.key == key:
                return position
        return None

    def values(self, key: str) -> list[Any]:
        position = self.index(key)
        return [] if position is None else [row[position] for row in self.rows]

    def at(self, row: Sequence[Any], column: Column) -> Any:
        """``row``'s cell in ``column``, one of this table's own columns."""
        return row[self.columns.index(column)]

    def numbers(self) -> list[Column]:
        return [column for column in self.columns if column.kind == NUMBER]

    def kind_of(self, key: str) -> str | None:
        position = self.index(key)
        return None if position is None else self.columns[position].kind

    def left_out(self) -> str | None:
        """What this table lacks of the whole result, in words, or None when it holds all of it."""
        if self.cut:
            return self.cut
        if self.dropped:
            return (
                f"it holds {len(self.rows) + self.dropped} rows and the view reads its "
                f"first {len(self.rows)}"
            )
        return None


@dataclass(frozen=True)
class Named:
    """One source's table, the name its series or row is shown under, and its money's currency."""

    name: str
    table: Table
    #: The three-letter code its money figures are in, None when the read does not say.
    currency: str | None = None
    #: The exchange its figures trade on, whose session says when a period is still running.
    exchange: str | None = None


def is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def key_words(key: str) -> frozenset[str]:
    """The whole words of a key, lowercased: ``totalTradedVolume`` is total, traded, volume."""
    return frozenset(re.findall(r"[a-z0-9%]+", _CAMEL.sub("_", key).lower()))


def _glued(key: str) -> str:
    return re.sub(r"[^a-z0-9%]", "", key.lower())


def _percent(key: str) -> bool:
    words, glued = key_words(key), _glued(key)
    if (
        "%" in key
        or words & _PERCENT_WORDS
        or glued in _PERCENT_KEYS
        or glued.endswith(_PERCENT_ENDINGS)
    ):
        return True
    return "share" in words and not words & _COUNT_WORDS


def _is_count(key: str) -> bool:
    """Whether a key counts things: a quantity, a volume, open interest, orders or trades."""
    return bool(key_words(key) & _COUNT_WORDS) or _glued(key).endswith(_COUNT_ENDINGS)


def is_change(key: str) -> bool:
    """Whether a key's figure is a move up or down, such as a change, a return or P&L."""
    glued = _glued(key)
    return (
        bool(key_words(key) & _CHANGE_WORDS)
        or glued.endswith(_CHANGE_ENDINGS)
        or glued.startswith(("pchange", "m2m"))
    )


def figure_format(key: str) -> str:
    """How a column's figures read, from its key: ``percent``, ``count``, ``money`` or ``number``."""
    if _percent(key):
        return "percent"
    if _is_count(key):
        return "count"
    if key_words(key) & _MONEY_WORDS or _glued(key).endswith(_MONEY_ENDINGS):
        return "money"
    return "number"


def _heading(key: str) -> str:
    """A column's key as a trader reads it in a heading: ``ce_ltp`` is CE LTP."""
    words = [_SPOKEN.get(word.lower(), word) for word in key.replace(".", "_").split("_") if word]
    text = " ".join(words)
    return text[:1].upper() + text[1:] if text else key


def _figure_text(cell: Any) -> TypeGuard[str]:
    return isinstance(cell, str) and _FIGURE_TEXT.match(cell) is not None


def time_value(value: Any) -> float | None:
    """A time cell as UTC epoch seconds, or None when it is not one."""
    if is_number(value):
        number = float(value)
        if number > 1e12:
            number /= 1000.0
        return number if number > 1e8 else None
    if isinstance(value, str) and _ISO_DATE.match(value.strip()):
        text = value.strip().replace("Z", "+00:00")
        if len(text) == 7:
            text += "-01"
        try:
            moment = datetime.fromisoformat(text)
        except ValueError:
            return None
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=IST)
        return moment.timestamp()
    if isinstance(value, str):
        for pattern in (*_BOOK_TIMES, *_MONTHS):
            try:
                return datetime.strptime(value.strip(), pattern).replace(tzinfo=IST).timestamp()
            except ValueError:
                continue
    return None


#: The latest day of a month its first trading day falls on.
_FIRST_TRADING_DAY_BY = 7
MONTHLY = "month"
DAILY = "day"
INTRADAY = "moment"


def time_step(seconds: Sequence[float]) -> str:
    """Whether times are whole months, whole days or moments within a day, all read in IST."""
    moments = [datetime.fromtimestamp(second, IST) for second in seconds]
    if _monthly(moments):
        return MONTHLY
    daily = len({(moment.hour, moment.minute) for moment in moments}) <= 1 and (
        len(moments) < 2 or (seconds[-1] - seconds[0]) / max(1, len(moments) - 1) >= 20 * 3600
    )
    return DAILY if daily else INTRADAY


def _monthly(moments: Sequence[datetime]) -> bool:
    """One bar a month at one clock time, each dated within its month's first days.

    A broker dates a monthly bar on the month's first trading day, which a
    weekend and a holiday can push past the 1st.
    """
    if len(moments) < 2 or len({(moment.hour, moment.minute) for moment in moments}) > 1:
        return False
    months = [moment.year * 12 + moment.month for moment in moments]
    return all(moment.day <= _FIRST_TRADING_DAY_BY for moment in moments) and all(
        later > earlier for earlier, later in itertools.pairwise(months)
    )


def time_labels(seconds: Sequence[float]) -> list[str]:
    """Times as text reads them: a month, a date, or a date and an IST clock."""
    moments = [datetime.fromtimestamp(second, IST) for second in seconds]
    step = time_step(seconds)
    if step == MONTHLY:
        return [moment.strftime("%b %Y") for moment in moments]
    if step == DAILY:
        return [moment.strftime("%Y-%m-%d") for moment in moments]
    return [moment.strftime("%Y-%m-%d %H:%M") for moment in moments]


def axis_labels(seconds: Sequence[float]) -> list[str]:
    """Times as the dashboard library reads them as dates: ``2025-11``, ``2026-12-07``, or an ISO moment in IST.

    @openuidev/dashboard-library 1.1.1 reads a year and month only as ``YYYY-MM``
    and a moment only as ISO text; a moment without its offset is read in the
    browser's own zone.
    """
    moments = [datetime.fromtimestamp(second, IST) for second in seconds]
    step = time_step(seconds)
    if step == MONTHLY:
        return [moment.strftime("%Y-%m") for moment in moments]
    if step == DAILY:
        return [moment.strftime("%Y-%m-%d") for moment in moments]
    return [moment.isoformat(timespec="seconds") for moment in moments]


def cell_kind(key: str, cells: Sequence[Any]) -> str:
    """What a column of ``cells`` under ``key`` holds: :data:`TEXT`, :data:`NUMBER` or :data:`TIME`."""
    present = [cell for cell in cells if cell is not None and cell != ""]
    if not present:
        return TEXT
    lowered = key.lower()
    if lowered in _TIME_KEYS and all(time_value(cell) is not None for cell in present):
        return TIME
    if all(is_number(cell) for cell in present):
        return NUMBER
    if not _NAMES_A_THING.search(lowered) and all(
        is_number(cell) or _figure_text(cell) for cell in present
    ):
        return NUMBER
    if all(isinstance(cell, str) and _ISO_DATE.match(cell) for cell in present):
        return TIME
    return TEXT


def currency_of(
    table: Table, answer: Any, tool: str, arguments: Mapping[str, Any] | None = None
) -> str | None:
    """The currency a read's money is in: the one it states, else rupees for a broker read.

    Args:
        table: The read as a table.
        answer: The read's answer, whose own ``currency`` and ``exchange`` fields
            state them for every row.
        tool: The tool that read it; any read but one of :data:`BROKER_READS`
            that states no currency has none.
        arguments: What the read was asked, whose ``exchange`` names the market.

    Returns:
        A three-letter code, or None when the read states none or several, or
        holds a crypto contract.
    """
    exchanges = list(table.values("exchange"))
    if isinstance(answer, Mapping):
        exchanges.append(answer.get("exchange"))
    if arguments is not None:
        exchanges.append(arguments.get("exchange"))
    if any(str(cell).strip().upper() in _NOT_RUPEES for cell in exchanges if cell):
        return None
    stated = {cell for cell in table.values("currency") if isinstance(cell, str) and cell}
    if isinstance(answer, Mapping) and isinstance(answer.get("currency"), str):
        stated.add(answer["currency"])
    if not stated:
        return RUPEES if tool in BROKER_READS else None
    if len(stated) != 1:
        return None
    code = stated.pop().strip()
    return code.upper() if _CURRENCY_CODE.fullmatch(code) else None


def exchange_of(table: Table, arguments: Mapping[str, Any]) -> str | None:
    """The one exchange a read is on: the one it was asked for, else the one all its rows name."""
    asked = arguments.get("exchange")
    if isinstance(asked, str) and asked.strip():
        return asked.strip().upper()
    named = {str(cell).strip().upper() for cell in table.values("exchange") if cell}
    return named.pop() if len(named) == 1 else None


def _scalar(value: Any) -> bool:
    return value is None or isinstance(value, (str, int, float, bool))


def _named_records(value: Any) -> list[Mapping[str, Any]] | None:
    """Records sent as names once and rows of cells, as a connector pages or queries them."""
    if not isinstance(value, Mapping):
        return None
    names, rows = value.get("columns"), value.get("rows")
    if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
        return None
    if not isinstance(rows, list) or not rows:
        return None
    if not all(isinstance(row, list) and len(row) == len(names) for row in rows):
        return None
    return [dict(zip(names, row, strict=True)) for row in rows]


def _rows_in(payload: Any, depth: int = 0) -> list[Mapping[str, Any]] | None:
    """The longest list of records in ``payload``, searched two levels down."""
    named = _named_records(payload)
    if named is not None:
        return named
    if isinstance(payload, list):
        rows = [row for row in payload if isinstance(row, Mapping)]
        return rows if rows and len(rows) == len(payload) else None
    if not isinstance(payload, Mapping) or depth > 2:
        return None
    best: list[Mapping[str, Any]] | None = None
    for value in payload.values():
        found = _rows_in(value, depth + 1)
        if found is not None and (best is None or len(found) > len(best)):
            best = found
    return best


def _cells(record: Mapping[str, Any]) -> Iterable[tuple[str, str | None, Any]]:
    """Each scalar of a record with the nested record it sits in, None for the record itself."""
    for key, value in record.items():
        if isinstance(value, Mapping):
            for inner, cell in value.items():
                if _scalar(cell):
                    yield str(inner), str(key), cell
        elif _scalar(value):
            yield str(key), None, value


def _clashing(records: Iterable[Mapping[str, Any]]) -> frozenset[str]:
    """Names that sit in two places of a record, such as an option chain's CE and PE ``ltp``."""
    home: dict[str, str | None] = {}
    clashes: set[str] = set()
    for record in records:
        for name, parent, _cell in _cells(record):
            if home.setdefault(name, parent) != parent:
                clashes.add(name)
    return frozenset(clashes)


def _flat(record: Mapping[str, Any], clashing: frozenset[str]) -> dict[str, Any]:
    """A record's scalars, with one level of nested record lifted beside them.

    A nested name that clashes with another place's is written with its parent's
    name, so the option chain's ``ce`` and ``pe`` sides both keep their ``ltp``.
    """
    out: dict[str, Any] = {}
    for name, parent, cell in _cells(record):
        key = f"{parent}_{name}" if parent is not None and name in clashing else name
        out.setdefault(key, cell)
    return out


def read_table(payload: Any, keep: Collection[str] = ()) -> Table | None:
    """``payload`` as a table, or None when it holds no record and no figure.

    The rows are the longest list of records in the result, two levels down
    at most, or a connector's names and rows of cells. A result with no such
    list is one row of its own scalars. Each record keeps its scalars, and one
    level of nested record is read beside them (``{"symbol": ..., "data":
    {"ltp": ...}}`` reads ``symbol`` and ``ltp``).

    Args:
        payload: The stored result.
        keep: Columns a view names, read even past :data:`MAX_COLUMNS`.
    """
    if is_number(payload):
        column = Column("value", "Value", NUMBER)
        return Table((column,), ((payload,),))
    records = _rows_in(payload)
    if records is None:
        if not isinstance(payload, Mapping):
            return None
        records = [payload]
    kept = records[:MAX_ROWS]
    clashing = _clashing(kept)
    flat = [_flat(record, clashing) for record in kept]
    keys: list[str] = []
    for record in flat:
        for key in record:
            if key not in keys:
                keys.append(key)
    past = keys[MAX_COLUMNS:]
    keys = keys[:MAX_COLUMNS] + [key for key in past if key in keep]
    if not keys:
        return None
    columns = tuple(_column(key, flat) for key in keys)
    rows = tuple(
        tuple(
            float(cell) if column.kind == NUMBER and _figure_text(cell) else cell
            for column, cell in zip(columns, (record.get(key) for key in keys), strict=True)
        )
        for record in flat
    )
    return Table(
        columns,
        rows,
        dropped=max(0, len(records) - MAX_ROWS),
        hidden=tuple(_column(key, flat) for key in past if key not in keep),
    )


def _column(key: str, records: Sequence[Mapping[str, Any]]) -> Column:
    return Column(key, _heading(key), cell_kind(key, [record.get(key) for record in records]))
