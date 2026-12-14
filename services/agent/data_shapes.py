"""What a stored tool result can be drawn as, and the view that draws it.

A data tool answers with JSON the platform produced. This module reads that
JSON as a table, says whether it fits a shape (a ranking, a change, parts of a
whole, two to five series over time and the rest), and picks the view that
draws the shape. The choice is code: the model names the result and the shape
it wants, and never types a figure. A result that does not fit the shape asked
for, or fits more than one way, is drawn as a table, with one line saying why.

Every number in a view comes from the stored result. The only figures this
module computes are a series rebased to 100, the Other slice of a whole with
more parts than slices, and that whole's total, each from the result's own
values.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, TypeGuard
from zoneinfo import ZoneInfo

__all__ = [
    "AUTO",
    "MAX_SERIES",
    "SHAPES",
    "VIEW_KIND",
    "VIEW_OF",
    "Column",
    "Drawn",
    "Named",
    "Table",
    "as_markdown",
    "as_text",
    "choose",
    "detect",
    "indian_grouped",
    "read_table",
    "tables_drawn",
]

IST = ZoneInfo("Asia/Kolkata")

RANKING = "ranking"
CHANGE = "change"
COMPOSITION = "composition"
COMPOSITION_OVER_TIME = "composition_over_time"
RANGE = "range"
METER = "meter"
SERIES = "series"
COMPARE = "compare"
HEADLINE = "headline"
TABLE = "table"
#: The shape a model passes when it wants the code to say which shape fits.
AUTO = "auto"

SHAPES = (
    RANKING,
    CHANGE,
    COMPOSITION,
    COMPOSITION_OVER_TIME,
    RANGE,
    METER,
    SERIES,
    COMPARE,
    HEADLINE,
    TABLE,
)

#: The ``viz`` kind a chosen view travels as.
VIEW_KIND = "data_view"

#: The view each shape is drawn with. One table, decided with the user.
VIEW_OF = {
    RANKING: "rank_bars",
    CHANGE: "diverging_bars",
    COMPOSITION: "donut",
    COMPOSITION_OVER_TIME: "stacked_bars",
    RANGE: "dumbbell",
    METER: "meter",
    SERIES: "lines",
    COMPARE: "compare",
    HEADLINE: "hero",
    TABLE: "table",
}

MAX_COLUMNS = 24
MAX_ROWS = 500
#: Rows a table view carries to the browser.
MAX_TABLE_ROWS = 200
MAX_BARS = 25
#: Parts of a whole named in a view; past them the smallest fold into Other.
MAX_PARTS = 5
MIN_COMPARE = 2
MAX_COMPARE = 4
MIN_SERIES = 1
MAX_SERIES = 5
MAX_POINTS = 600
#: How far percentages may sum from 100 and still be parts of one whole.
PERCENT_SLACK = 1.5

TEXT = "text"
NUMBER = "number"
TIME = "time"

#: Columns a label is read from first, in this order.
_LABEL_KEYS = (
    "symbol",
    "tradingsymbol",
    "name",
    "label",
    "strategy",
    "category",
    "holder",
    "sector",
    "exchange",
)
_TIME_KEYS = {"time", "timestamp", "date", "datetime", "ts", "day", "month", "period", "quarter"}
_IGNORED_NUMBERS = re.compile(r"(?:^|_)(?:id|token|lotsize|lot_size|tick_size|ticksize|strike)$")
_CHANGE_WORDS = re.compile(r"chg|change|pnl|p&l|return|gain|loss|growth|diff|delta|move", re.I)
_PERCENT_WORDS = re.compile(r"pct|percent|perc|pchange|share(?!s)|weight|%", re.I)
_COUNT_WORDS = re.compile(r"qty|quantity|volume|count|lots|oi|orders|trades|shares", re.I)
_MONEY_WORDS = re.compile(
    r"pnl|value|amount|cash|margin|collateral|investment|cost|turnover|payout|charges", re.I
)
_ISO_DATE = re.compile(r"^\d{4}-\d{2}(?:-\d{2})?(?:[ T]\d{2}:\d{2}(?::\d{2})?.*)?$")
#: Order and trade books carry the broker's own clock, such as AngelOne's
#: ``17-Dec-2025 10:54:03`` or Flattrade's ``09:41:01 17-12-2025``, in IST.
_BOOK_TIMES = ("%d-%b-%Y %H:%M:%S", "%H:%M:%S %d-%m-%Y", "%d-%m-%Y %H:%M:%S")
#: A month or a quarter as filings and shareholding patterns name it: ``Mar 2026``.
_MONTHS = ("%b %Y", "%b-%Y", "%B %Y")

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
#: Brokers send many figures as text ("342.50"); such a column is read as figures.
_FIGURE_TEXT = re.compile(r"^[+-]?\d+(?:\.\d+)?$")
#: Columns whose digits name a thing rather than count one: an order id, a
#: token, a scrip code or a BSE symbol stay text.
_NAMES_A_THING = re.compile(
    r"(?:^|_)(?:id|orderid|tradeid|token|code|isin|symbol|tradingsymbol|scrip)$", re.I
)
#: A previous and a current price, by name: their move in percent is a change.
_MOVES = (("prev_close", "ltp"), ("previous_close", "ltp"), ("previous", "current"))
#: The heading and key of a move worked out from a previous and a current price.
MOVE_LABEL = "Change %"
MOVE_KEY = "change_pct"
#: Two columns that make a before and after, or a low and a high, by name.
_PAIRS = (
    ("before", "after"),
    ("previous", "current"),
    ("prev_close", "ltp"),
    ("previous_close", "ltp"),
    ("open", "close"),
    ("start", "end"),
    ("low", "high"),
    ("day_low", "day_high"),
    ("min", "max"),
    ("week52_low", "week52_high"),
    ("low_52w", "high_52w"),
)
#: The value a meter shows, read from the first of these a row has.
_METER_VALUES = ("ltp", "last", "value", "close", "price", "current")
_METER_BOUNDS = (
    ("low", "high"),
    ("day_low", "day_high"),
    ("min", "max"),
    ("week52_low", "week52_high"),
    ("low_52w", "high_52w"),
)
#: The value a series is read from, when a source holds one series.
_SERIES_VALUES = ("close", "value", "ltp", "price", "nav", "pnl")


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

    def index(self, key: str) -> int | None:
        for position, column in enumerate(self.columns):
            if column.key == key:
                return position
        return None

    def values(self, key: str) -> list[Any]:
        position = self.index(key)
        return [] if position is None else [row[position] for row in self.rows]

    def numbers(self) -> list[Column]:
        return [column for column in self.columns if column.kind == NUMBER]

    def kind_of(self, key: str) -> str | None:
        position = self.index(key)
        return None if position is None else self.columns[position].kind


@dataclass(frozen=True)
class Named:
    """One source's table and the name its series or row is shown under."""

    name: str
    table: Table


@dataclass(frozen=True)
class Drawn:
    """The view chosen for a result: what the browser draws, and why when it fell back."""

    shape: str
    view: str
    spec: dict[str, Any]
    #: One line saying why the result is shown as a table, when it was asked for something else.
    reason: str | None = None


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _rows_in(payload: Any, depth: int = 0) -> list[Mapping[str, Any]] | None:
    """The longest list of records in ``payload``, searched two levels down."""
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


def _flat(row: Mapping[str, Any]) -> dict[str, Any]:
    """A record's scalars, with one level of nested record lifted beside them."""
    out: dict[str, Any] = {}
    for key, value in row.items():
        if isinstance(value, Mapping):
            for inner, cell in value.items():
                if _scalar(cell):
                    out.setdefault(str(inner), cell)
        elif _scalar(value):
            out[str(key)] = value
    return out


def _scalar(value: Any) -> bool:
    return value is None or isinstance(value, (str, int, float, bool))


def _kind(key: str, cells: Sequence[Any]) -> str:
    present = [cell for cell in cells if cell is not None and cell != ""]
    if not present:
        return TEXT
    lowered = key.lower()
    if lowered in _TIME_KEYS and all(_time_value(cell) is not None for cell in present):
        return TIME
    if all(_is_number(cell) for cell in present):
        return NUMBER
    if not _NAMES_A_THING.search(lowered) and all(
        _is_number(cell) or _figure_text(cell) for cell in present
    ):
        return NUMBER
    if all(isinstance(cell, str) and _ISO_DATE.match(cell) for cell in present):
        return TIME
    return TEXT


def _label(key: str) -> str:
    words = [_SPOKEN.get(word.lower(), word) for word in key.replace(".", "_").split("_") if word]
    text = " ".join(words)
    return text[:1].upper() + text[1:] if text else key


def read_table(payload: Any) -> Table | None:
    """``payload`` as a table, or None when it holds no record and no figure.

    The rows are the longest list of records in the result, two levels down
    at most. A result with no such list is one row of its own scalars. Each
    record keeps its scalars, and one level of nested record is read beside
    them (``{"symbol": ..., "data": {"ltp": ...}}`` reads ``symbol`` and
    ``ltp``).
    """
    if _is_number(payload):
        column = Column("value", "Value", NUMBER)
        return Table((column,), ((payload,),))
    records = _rows_in(payload)
    if records is None:
        if not isinstance(payload, Mapping):
            return None
        records = [payload]
    flat = [_flat(record) for record in records[:MAX_ROWS]]
    keys: list[str] = []
    for record in flat:
        for key in record:
            if key not in keys:
                keys.append(key)
    keys = keys[:MAX_COLUMNS]
    if not keys:
        return None
    columns = tuple(
        Column(key, _label(key), _kind(key, [record.get(key) for record in flat])) for key in keys
    )
    rows = tuple(
        tuple(
            float(cell) if column.kind == NUMBER and _figure_text(cell) else cell
            for column, cell in zip(columns, (record.get(key) for key in keys), strict=True)
        )
        for record in flat
    )
    return Table(columns, rows, dropped=max(0, len(records) - MAX_ROWS))


def _figure_text(cell: Any) -> TypeGuard[str]:
    return isinstance(cell, str) and _FIGURE_TEXT.match(cell) is not None


def _label_column(table: Table) -> Column | None:
    texts = [column for column in table.columns if column.kind == TEXT]
    for wanted in _LABEL_KEYS:
        for column in texts:
            if column.key.lower() == wanted and _distinct(table.values(column.key)):
                return column
    for column in texts:
        if _distinct(table.values(column.key)):
            return column
    return None


def _distinct(cells: Sequence[Any]) -> bool:
    present = [str(cell) for cell in cells if cell not in (None, "")]
    return bool(present) and len(set(present)) == len(present) == len(cells)


def _time_column(table: Table) -> Column | None:
    for column in table.columns:
        if column.kind == TIME:
            return column
    return None


def _measures(table: Table) -> list[Column]:
    """The numeric columns a view may draw: every number but ids, tokens and sizes."""
    return [column for column in table.numbers() if not _IGNORED_NUMBERS.search(column.key.lower())]


def _pick(table: Table, asked: str | None, prefer: re.Pattern[str] | None) -> Column | None:
    measures = _measures(table)
    if asked:
        for column in table.columns:
            if column.key == asked:
                return column if column.kind == NUMBER else None
        return None
    if prefer is not None:
        for column in measures:
            if prefer.search(column.key):
                return column
    return measures[0] if len(measures) == 1 else None


def _pair(table: Table, pairs: Sequence[tuple[str, str]]) -> tuple[Column, Column] | None:
    by_key = {column.key.lower(): column for column in table.columns if column.kind == NUMBER}
    for first, second in pairs:
        if first in by_key and second in by_key:
            return by_key[first], by_key[second]
    return None


def _format(key: str) -> str:
    if _PERCENT_WORDS.search(key) or key.lower().endswith("pct"):
        return "percent"
    if _COUNT_WORDS.search(key):
        return "count"
    if _MONEY_WORDS.search(key):
        return "money"
    return "number"


def _floats(cells: Sequence[Any]) -> list[float | None]:
    return [float(cell) if _is_number(cell) else None for cell in cells]


def _time_value(value: Any) -> float | None:
    """A time cell as UTC epoch seconds, or None when it is not one."""
    if _is_number(value):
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


def _time_labels(seconds: Sequence[float]) -> list[str]:
    """Times as the labels a time axis reads: a date, or a date and an IST clock."""
    moments = [datetime.fromtimestamp(second, IST) for second in seconds]
    if len(moments) > 1 and all(
        (moment.day, moment.hour, moment.minute) == (1, 0, 0) for moment in moments
    ):
        return [moment.strftime("%b %Y") for moment in moments]
    daily = len({(moment.hour, moment.minute) for moment in moments}) <= 1 and (
        len(moments) < 2 or (seconds[-1] - seconds[0]) / max(1, len(moments) - 1) >= 20 * 3600
    )
    if daily:
        return [moment.strftime("%Y-%m-%d") for moment in moments]
    return [moment.strftime("%Y-%m-%d %H:%M") for moment in moments]


def _monotonic(table: Table, column: Column) -> list[tuple[float, int]] | None:
    """The rows in time order, or None when two rows share a time or one has none."""
    stamped: list[tuple[float, int]] = []
    for position, cell in enumerate(table.values(column.key)):
        second = _time_value(cell)
        if second is None:
            return None
        stamped.append((second, position))
    ordered = sorted(stamped)
    if len({second for second, _ in ordered}) != len(ordered):
        return None
    return ordered


def _thin(points: list[Any], limit: int) -> list[Any]:
    if len(points) <= limit:
        return points
    step = (len(points) - 1) / (limit - 1)
    return [points[round(index * step)] for index in range(limit)]


class Misfit(ValueError):
    """The result does not fit the shape; the message says why, for the trader."""


def _labelled(table: Table) -> tuple[Column, list[str]]:
    label = _label_column(table)
    if label is None:
        raise Misfit("it has no column that names each row")
    return label, [str(cell) for cell in table.values(label.key)]


def _ranking(table: Table, options: Mapping[str, Any]) -> dict[str, Any]:
    if len(table.rows) < 2:
        raise Misfit("a ranking needs at least two rows")
    label, labels = _labelled(table)
    value = _pick(table, options.get("value"), None)
    if value is None:
        raise Misfit("it has no single figure to rank by: name one with options.value")
    pairs = [
        (name, number)
        for name, number in zip(labels, _floats(table.values(value.key)), strict=True)
        if number is not None
    ]
    if len(pairs) < 2:
        raise Misfit(f"{value.label} has fewer than two figures")
    ascending = options.get("sort") == "asc"
    pairs.sort(key=lambda pair: pair[1], reverse=not ascending)
    pairs = pairs[: _limit(options, MAX_BARS)]
    return {
        "labels": [name for name, _ in pairs],
        "values": [number for _, number in pairs],
        "value_label": value.label,
        "value_key": value.key,
        "format": _format(value.key),
        "label_key": label.key,
    }


def _moved(table: Table) -> list[float | None] | None:
    """Each row's move in percent from its previous price to its current one, when it holds both."""
    found = _pair(table, _MOVES)
    if found is None:
        return None
    before, after = found
    return [
        round((end / start - 1) * 100, 2) if start and end is not None else None
        for start, end in zip(
            _floats(table.values(before.key)), _floats(table.values(after.key)), strict=True
        )
    ]


def _change(table: Table, options: Mapping[str, Any]) -> dict[str, Any]:
    label, labels = _labelled(table)
    value = _pick(table, options.get("value"), _CHANGE_WORDS)
    moved = None if value is not None or options.get("value") else _moved(table)
    if moved is not None:
        return _bars_of_change(labels, moved, MOVE_LABEL, MOVE_KEY, label.key, options)
    if value is None:
        raise Misfit("no figure that moves up and down: name one with options.value")
    numbers = _floats(table.values(value.key))
    present = [number for number in numbers if number is not None]
    if not present:
        raise Misfit(f"{value.label} has no figures")
    signed = any(number < 0 for number in present) and any(number > 0 for number in present)
    if not signed and not _CHANGE_WORDS.search(value.key):
        raise Misfit(f"{value.label} is not a change: no figure is below zero")
    return _bars_of_change(labels, numbers, value.label, value.key, label.key, options)


def _bars_of_change(
    labels: Sequence[str],
    numbers: Sequence[float | None],
    value_label: str,
    value_key: str,
    label_key: str,
    options: Mapping[str, Any],
) -> dict[str, Any]:
    pairs = [
        (name, number) for name, number in zip(labels, numbers, strict=True) if number is not None
    ]
    if not pairs:
        raise Misfit(f"{value_label} has no figures")
    pairs.sort(key=lambda pair: pair[1], reverse=True)
    limit = _limit(options, MAX_BARS)
    if len(pairs) > limit:
        half = limit // 2
        pairs = pairs[:half] + pairs[-(limit - half) :]
    return {
        "labels": [name for name, _ in pairs],
        "values": [number for _, number in pairs],
        "value_label": value_label,
        "value_key": value_key,
        "format": _format(value_key),
        "label_key": label_key,
    }


def _composition(table: Table, options: Mapping[str, Any]) -> dict[str, Any]:
    if len(table.rows) < 2:
        raise Misfit("parts of a whole need at least two parts")
    label, labels = _labelled(table)
    value = _pick(table, options.get("value"), _PERCENT_WORDS)
    if value is None:
        raise Misfit("no single figure for the size of each part: name one with options.value")
    numbers = _floats(table.values(value.key))
    if any(number is None for number in numbers):
        raise Misfit(f"a part has no {value.label}")
    parts = [number for number in numbers if number is not None]
    if any(number < 0 for number in parts):
        raise Misfit(f"{value.label} has a figure below zero, so it is not parts of a whole")
    total = sum(parts)
    if total <= 0:
        raise Misfit("the parts add up to nothing")
    if _format(value.key) == "percent" and abs(total - 100.0) > PERCENT_SLACK:
        raise Misfit(f"the shares add up to {total:.2f} percent, not 100")
    pairs = sorted(zip(labels, parts, strict=True), key=lambda pair: pair[1], reverse=True)
    if len(pairs) > MAX_PARTS:
        kept = pairs[:MAX_PARTS]
        pairs = [*kept, ("Other", math.fsum(number for _, number in pairs[MAX_PARTS:]))]
    return {
        "labels": [name for name, _ in pairs],
        "values": [number for _, number in pairs],
        "total": math.fsum(parts),
        "value_label": value.label,
        "value_key": value.key,
        "format": _format(value.key),
        "label_key": label.key,
    }


def _over_time(table: Table) -> tuple[Column, list[tuple[float, int]]]:
    time = _time_column(table)
    if time is None:
        raise Misfit("it has no time column")
    ordered = _monotonic(table, time)
    if ordered is None:
        raise Misfit(
            f"{time.label} repeats a time or misses one, so its rows are entries, "
            "not points on a line"
        )
    if len(ordered) < 2:
        raise Misfit("a line over time needs at least two points")
    return time, ordered


def _parts_over_time(table: Table, options: Mapping[str, Any]) -> dict[str, Any]:
    time, ordered = _over_time(table)
    asked = options.get("values")
    if isinstance(asked, list) and asked:
        parts = [column for column in table.numbers() if column.key in asked]
        if len(parts) != len(asked):
            raise Misfit("a column named in options.values is not a figure in this result")
    else:
        parts = [column for column in _measures(table) if column.key.lower() != "total"]
    if not 2 <= len(parts) <= MAX_PARTS:
        raise Misfit(
            f"parts over time take two to {MAX_PARTS} figures for each time, and this has "
            f"{len(parts)}: name them with options.values"
        )
    series = []
    for column in parts:
        numbers = _floats(table.values(column.key))
        if any(number is not None and number < 0 for number in numbers):
            raise Misfit(f"{column.label} has a figure below zero, so it is not a part")
        series.append(
            {"name": column.label, "key": column.key, "values": [numbers[i] for _, i in ordered]}
        )
    points = _thin(list(range(len(ordered))), MAX_POINTS)
    return {
        "labels": _time_labels([ordered[i][0] for i in points]),
        "series": [{**one, "values": [one["values"][i] for i in points]} for one in series],
        "format": _format(parts[0].key),
        "time_key": time.key,
    }


def _series(sources: Sequence[Named], options: Mapping[str, Any]) -> dict[str, Any]:
    found: list[tuple[str, str, dict[float, float]]] = []
    for source in sources:
        table = source.table
        time, ordered = _over_time(table)
        asked = options.get("values")
        if len(sources) == 1 and isinstance(asked, list) and asked:
            columns = [column for column in table.numbers() if column.key in asked]
            if len(columns) != len(asked):
                raise Misfit("a column named in options.values is not a figure in this result")
        elif len(sources) == 1 and len(_measures(table)) > 1 and options.get("value") is None:
            columns = [column for column in _measures(table) if not _COUNT_WORDS.search(column.key)]
        else:
            column = _pick(table, options.get("value"), re.compile("|".join(_SERIES_VALUES)))
            if column is None:
                raise Misfit(f"{source.name} has no single figure over time")
            columns = [column]
        for column in columns:
            numbers = _floats(table.values(column.key))
            points: dict[float, float] = {}
            for second, position in ordered:
                number = numbers[position]
                if number is not None:
                    points[second] = number
            name = source.name if len(columns) == 1 and len(sources) > 1 else column.label
            found.append((name, column.key, points))
    if not MIN_SERIES <= len(found) <= MAX_SERIES:
        raise Misfit(f"lines over time take one to five series, and this has {len(found)}")
    shared = sorted(set.intersection(*(set(points) for _, _, points in found)))
    if len(shared) < 2:
        raise Misfit("the series share fewer than two times")
    shared = _thin(shared, MAX_POINTS)
    first = [points[shared[0]] for _, _, points in found]
    rebased = len(found) > 1 and all(value > 0 for value in first)
    series = []
    for (name, key, points), base in zip(found, first, strict=True):
        values = [points[second] for second in shared]
        drawn = [round(value * 100.0 / base, 6) for value in values] if rebased else values
        series.append({"name": name, "key": key, "values": drawn, "raw": values})
    return {
        "labels": _time_labels(shared),
        "series": series,
        "rebased": rebased,
        "format": "number" if rebased else _format(found[0][1]),
    }


#: The share of a dumbbell's axis two marks must sit apart to read as two.
_VISIBLE_GAP = 0.03


def _gaps_show(pairs: Sequence[tuple[float, float]]) -> bool:
    """Whether a dumbbell of ``pairs`` parts at least one row's two marks.

    The dashboard library's dumbbell puts every row on one axis that starts at
    zero when no figure is below it, so rows at very different levels squeeze
    each row's two marks into one.
    """
    figures = [figure for pair in pairs for figure in pair]
    span = max(figures) - min(0.0, min(figures))
    widest = max(abs(end - start) for start, end in pairs)
    return span == 0 or widest >= span * _VISIBLE_GAP


def _range(table: Table, options: Mapping[str, Any]) -> dict[str, Any]:
    label, labels = _labelled(table)
    asked = options.get("values")
    if isinstance(asked, list) and len(asked) == 2:
        pair = tuple(column for key in asked for column in table.numbers() if column.key == key)
        if len(pair) != 2:
            raise Misfit("options.values must name two figures of this result")
        before, after = pair
    else:
        found = _pair(table, _PAIRS)
        if found is None:
            raise Misfit("no two figures that make a before and after or a low and a high")
        before, after = found
    starts = _floats(table.values(before.key))
    ends = _floats(table.values(after.key))
    rows = [
        (name, start, end)
        for name, start, end in zip(labels, starts, ends, strict=True)
        if start is not None and end is not None
    ][: _limit(options, MAX_BARS)]
    if not rows:
        raise Misfit(f"no row has both {before.label} and {after.label}")
    if not _gaps_show([(start, end) for _, start, end in rows]):
        raise Misfit(
            f"each row's {before.label} and {after.label} sit too close together, on an axis "
            "that holds every row, to tell apart"
        )
    return {
        "labels": [name for name, _, _ in rows],
        "before": [start for _, start, _ in rows],
        "after": [end for _, _, end in rows],
        "before_label": before.label,
        "after_label": after.label,
        "format": _format(before.key),
        "label_key": label.key,
    }


def _meter(table: Table, options: Mapping[str, Any]) -> dict[str, Any]:
    if len(table.rows) != 1:
        raise Misfit("a meter shows one value, and this result has several rows")
    by_key = {column.key.lower(): column for column in table.numbers()}
    asked = options.get("value")
    value = by_key.get(str(asked).lower()) if asked else None
    if value is None:
        value = next((by_key[key] for key in _METER_VALUES if key in by_key), None)
    bounds = _pair(table, _METER_BOUNDS)
    if value is None or bounds is None:
        raise Misfit("no value with a low and a high around it")
    low, high = bounds
    row = table.rows[0]
    reading = row[table.index(value.key) or 0]
    floor = row[table.index(low.key) or 0]
    ceiling = row[table.index(high.key) or 0]
    if not all(_is_number(cell) for cell in (reading, floor, ceiling)):
        raise Misfit("the value or its range is missing")
    if not floor <= reading <= ceiling or floor == ceiling:
        raise Misfit(f"{value.label} is outside its range")
    return {
        "value": float(reading),
        "low": float(floor),
        "high": float(ceiling),
        "value_label": value.label,
        "low_label": low.label,
        "high_label": high.label,
        "format": _format(value.key),
    }


def _compare(sources: Sequence[Named], options: Mapping[str, Any]) -> dict[str, Any]:
    table = _joined(sources)
    if not MIN_COMPARE <= len(table.rows) <= MAX_COMPARE:
        raise Misfit(f"a comparison takes two to four rows, and this has {len(table.rows)}")
    label, labels = _labelled(table)
    asked = options.get("values")
    measures = _measures(table)
    if isinstance(asked, list) and asked:
        measures = [column for column in measures if column.key in asked]
    if len(measures) < 2:
        raise Misfit("a comparison needs two or more figures for each row")
    measures = measures[:8]
    return {
        "labels": labels,
        "metrics": [
            {
                "key": column.key,
                "label": column.label,
                "format": _format(column.key),
                "values": _floats(table.values(column.key)),
            }
            for column in measures
        ],
        "label_key": label.key,
    }


def _headline(table: Table, options: Mapping[str, Any]) -> dict[str, Any]:
    if len(table.rows) != 1:
        raise Misfit("a headline number is one figure, and this result has several rows")
    asked = options.get("value")
    measures = _measures(table)
    if asked:
        measures = [column for column in table.numbers() if column.key == asked]
    if len(measures) != 1:
        raise Misfit("there is more than one figure: name one with options.value")
    column = measures[0]
    cell = table.rows[0][table.index(column.key) or 0]
    if not _is_number(cell):
        raise Misfit(f"{column.label} has no figure")
    return {"value": float(cell), "value_label": column.label, "format": _format(column.key)}


def _limit(options: Mapping[str, Any], ceiling: int) -> int:
    asked = options.get("limit")
    if isinstance(asked, int) and not isinstance(asked, bool) and asked > 0:
        return min(asked, ceiling)
    return ceiling


def _joined(sources: Sequence[Named]) -> Table:
    """One table of every source's rows, for sources that each hold rows of one kind."""
    if len(sources) == 1:
        return sources[0].table
    keys: list[Column] = []
    for source in sources:
        for column in source.table.columns:
            if all(known.key != column.key for known in keys):
                keys.append(column)
    rows = []
    for source in sources:
        positions = [source.table.index(column.key) for column in keys]
        for row in source.table.rows:
            rows.append(tuple(None if at is None else row[at] for at in positions))
    columns = tuple(
        Column(column.key, column.label, _kind(column.key, [row[i] for row in rows]))
        for i, column in enumerate(keys)
    )
    return Table(columns, tuple(rows))


def _drawn_for(shape: str, sources: Sequence[Named], options: Mapping[str, Any]) -> dict[str, Any]:
    if shape == SERIES:
        return _series(sources, options)
    if shape == COMPARE:
        return _compare(sources, options)
    table = _joined(sources)
    if shape == RANKING:
        return _ranking(table, options)
    if shape == CHANGE:
        return _change(table, options)
    if shape == COMPOSITION:
        return _composition(table, options)
    if shape == COMPOSITION_OVER_TIME:
        return _parts_over_time(table, options)
    if shape == RANGE:
        return _range(table, options)
    if shape == METER:
        return _meter(table, options)
    if shape == HEADLINE:
        return _headline(table, options)
    raise Misfit("it is a table")


def _shares_each_time(table: Table, measures: Sequence[Column]) -> bool:
    """Whether every row's figures are two or more shares that add up to 100."""
    if len(measures) < 2:
        return False
    columns = [_floats(table.values(column.key)) for column in measures]
    for shares in zip(*columns, strict=True):
        present = [share for share in shares if share is not None]
        if len(present) != len(shares) or abs(math.fsum(present) - 100.0) > PERCENT_SLACK:
            return False
    return True


def _over_time_shape(
    sources: Sequence[Named], table: Table, measures: Sequence[Column]
) -> tuple[str, str | None]:
    """Parts over time when every time's figures are shares of 100, else lines, else a table."""
    if _shares_each_time(table, measures):
        try:
            _parts_over_time(table, {})
        except Misfit:
            pass
        else:
            return COMPOSITION_OVER_TIME, None
    try:
        _series(sources, {})
    except Misfit as why:
        return TABLE, str(why)
    return SERIES, None


def detect(sources: Sequence[Named]) -> tuple[str, str | None]:
    """The one shape a result plainly fits, or the table and why none or several do.

    Deterministic, in this order: one figure is a headline; one row with a
    value inside its low and high is a meter; a time column whose figures are
    shares adding up to 100 at each time is parts over time, and with one to
    five series it is lines; two to four rows of two or more figures is a comparison;
    one label and one figure is a change when it has both signs, parts of a
    whole when its shares add up to 100, and a ranking otherwise.
    """
    table = _joined(sources)
    measures = _measures(table)
    if len(table.rows) == 1:
        if len(measures) == 1:
            return HEADLINE, None
        try:
            _meter(table, {})
        except Misfit:
            return TABLE, "it is one row of several figures; name the one to show"
        return METER, None
    if _time_column(table) is not None:
        return _over_time_shape(sources, table, measures)
    if MIN_COMPARE <= len(table.rows) <= MAX_COMPARE and len(measures) >= 2:
        return COMPARE, None
    if _label_column(table) is None:
        return TABLE, "no column names each row"
    if len(measures) != 1:
        return TABLE, "it has several figures and none was named to show"
    only = measures[0]
    numbers = [number for number in _floats(table.values(only.key)) if number is not None]
    if any(number < 0 for number in numbers) and any(number > 0 for number in numbers):
        return CHANGE, None
    if _format(only.key) == "percent" and abs(math.fsum(numbers) - 100.0) <= PERCENT_SLACK:
        return COMPOSITION, None
    return RANKING, None


def choose(
    shape: str,
    sources: Sequence[Named],
    options: Mapping[str, Any] | None = None,
    hint: str | None = None,
) -> Drawn:
    """The view for ``sources`` drawn as ``shape``, or a table with the reason it is one.

    Args:
        shape: One of :data:`SHAPES`, or :data:`AUTO` for the shape :func:`detect` finds.
        sources: The stored results, each read as a table, in the order given.
        options: Column names a shape reads (``value``, ``values``), ``limit``
            and ``sort``. Never a figure.
        hint: For :data:`AUTO`, the shape the results' maker names for them (a
            connector's manifest). It is drawn when the results fit it, and
            :func:`detect` decides when they do not.

    Returns:
        The chosen view and its spec. A shape the result does not fit is a
        table, and ``reason`` says why in words a trader reads.
    """
    options = options or {}
    reason: str | None = None
    if shape == AUTO and hint in SHAPES:
        hinted = _fitted(str(hint), sources, options)
        if hinted is not None:
            return hinted
    if shape == AUTO:
        shape, reason = detect(sources)
    elif shape not in SHAPES:
        shape, reason = TABLE, f"there is no {shape} view"
    if shape != TABLE:
        try:
            chart = _drawn_for(shape, sources, options)
        except Misfit as why:
            asked = shape
            shape, reason = TABLE, f"it does not fit {_spoken(asked)}: {why}"
        else:
            return _drawn(shape, chart, sources)
    return Drawn(TABLE, VIEW_OF[TABLE], {"chart": None, "table": table_spec(sources)}, reason)


def _fitted(shape: str, sources: Sequence[Named], options: Mapping[str, Any]) -> Drawn | None:
    """``sources`` drawn as ``shape``, or None when they do not fit it."""
    if shape == TABLE:
        return Drawn(TABLE, VIEW_OF[TABLE], {"chart": None, "table": table_spec(sources)})
    try:
        chart = _drawn_for(shape, sources, options)
    except Misfit:
        return None
    return _drawn(shape, chart, sources)


def _drawn(shape: str, chart: dict[str, Any], sources: Sequence[Named]) -> Drawn:
    """The view with its Table side, which carries a move worked out for the chart beside its prices."""
    table = table_spec(sources)
    if chart.get("value_key") == MOVE_KEY and "parts" not in table:
        moved = _moved(_joined(sources)) or []
        table["columns"].append(
            {"key": MOVE_KEY, "label": MOVE_LABEL, "kind": NUMBER, "format": "percent"}
        )
        for row, move in zip(table["rows"], moved, strict=False):
            row.append(move)
    return Drawn(shape, VIEW_OF[shape], {"chart": chart, "table": table})


def _spoken(shape: str) -> str:
    return {
        RANKING: "a ranking",
        CHANGE: "a change up or down",
        COMPOSITION: "parts of a whole",
        COMPOSITION_OVER_TIME: "parts of a whole over time",
        RANGE: "a before and after",
        METER: "a value within its range",
        SERIES: "lines over time",
        COMPARE: "a side by side comparison",
        HEADLINE: "one headline number",
    }.get(shape, shape)


def table_spec(sources: Sequence[Named]) -> dict[str, Any]:
    """Every source's rows as the table view and the Table side of the toggle draw them."""
    table = _joined(sources) if len(sources) == 1 or _same_columns(sources) else None
    if table is None:
        return {
            "columns": [{"key": "source", "label": "Source", "kind": TEXT}],
            "rows": [[source.name] for source in sources],
            "dropped": 0,
            "parts": [table_spec([source]) for source in sources],
        }
    rows = [list(row) for row in table.rows[:MAX_TABLE_ROWS]]
    return {
        "columns": [
            {
                "key": column.key,
                "label": column.label,
                "kind": column.kind,
                "format": _format(column.key),
            }
            for column in table.columns
        ],
        "rows": rows,
        "dropped": table.dropped + max(0, len(table.rows) - MAX_TABLE_ROWS),
    }


def _same_columns(sources: Sequence[Named]) -> bool:
    first = [column.key for column in sources[0].table.columns]
    return all([column.key for column in source.table.columns] == first for source in sources)


#: Rows a chat app's text table shows.
TEXT_ROWS = 15


@dataclass(frozen=True)
class _TextTable:
    headers: list[str]
    rows: list[list[str]]
    left: int
    reason: str


def _text_table(spec: Mapping[str, Any]) -> _TextTable:
    found = spec.get("table")
    table: Mapping[str, Any] = found if isinstance(found, Mapping) else {}
    columns = [column for column in table.get("columns") or () if isinstance(column, Mapping)]
    rows = [row for row in table.get("rows") or () if isinstance(row, list)]
    reason = spec.get("reason")
    return _TextTable(
        headers=[str(column.get("label") or column.get("key")) for column in columns],
        rows=[[_cell_text(cell) for cell in row] for row in rows[:TEXT_ROWS]],
        left=max(0, len(rows) - TEXT_ROWS) + int(table.get("dropped") or 0),
        reason=reason if isinstance(reason, str) else "",
    )


def as_text(spec: Mapping[str, Any], title: str = "") -> str:
    """A drawn view's table as lines a chat app shows, figures as stored, grouped the Indian way."""
    table = _text_table(spec)
    lines = [title] if title else []
    if table.headers:
        lines.append(" | ".join(table.headers))
    lines.extend(" | ".join(row) for row in table.rows)
    if table.left:
        lines.append(f"and {table.left} more rows")
    if table.reason:
        lines.append(f"Shown as a table: {table.reason}.")
    return "\n".join(lines)


def as_markdown(spec: Mapping[str, Any], title: str = "") -> str:
    """A drawn view's table as a Markdown table, for a report written into a chat as text."""
    table = _text_table(spec)
    if not table.headers:
        return as_text(spec, title)
    lines = [f"**{_markdown_cell(title)}**", ""] if title else []
    lines.append("| " + " | ".join(_markdown_cell(header) for header in table.headers) + " |")
    lines.append("|" + "---|" * len(table.headers))
    lines.extend(
        "| " + " | ".join(_markdown_cell(cell) for cell in row) + " |" for row in table.rows
    )
    if table.left:
        lines.extend(["", f"and {table.left} more rows"])
    if table.reason:
        lines.extend(["", f"Shown as a table: {table.reason}."])
    return "\n".join(lines)


def _markdown_cell(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")


def tables_drawn(frames: Iterable[Mapping[str, Any]]) -> list[str]:
    """The Markdown table of each view among a turn's stored ``viz`` frames, in order."""
    return [
        as_markdown(spec, str(frame.get("title") or ""))
        for frame in frames
        if frame.get("kind") == VIEW_KIND and isinstance(spec := frame.get("spec"), Mapping)
    ]


def _cell_text(cell: Any) -> str:
    if cell is None:
        return "-"
    if isinstance(cell, bool) or not _is_number(cell):
        return str(cell)
    return indian_grouped(cell)


def indian_grouped(value: float) -> str:
    """``value`` as stored, its whole part grouped in thousands, then lakhs and crores."""
    text = repr(float(value)) if isinstance(value, float) else str(value)
    if "e" in text or "E" in text:
        return text
    sign = "-" if text.startswith("-") else ""
    whole, _, fraction = text.lstrip("-").partition(".")
    if fraction == "0":
        fraction = ""
    head, tail = whole[:-3], whole[-3:]
    groups: list[str] = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    grouped = ",".join([*groups, tail]) if groups else tail
    return sign + grouped + (f".{fraction}" if fraction else "")
