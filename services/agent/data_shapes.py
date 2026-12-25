"""What a stored tool result can be drawn as, and the view that draws it.

The result is read as a table (:mod:`services.agent.data_table`). This module
says whether that table fits a shape (a ranking, a change, parts of a whole,
lines over time and the rest) and picks the view that draws the shape. The
choice is code: the model names the result and the shape it wants, and never
types a figure. A result that does not fit the shape asked for, fits more than
one way, or lacks rows a shape needs, is drawn as a table with one line saying
why.

Every number in a view comes from the stored result. The only figures this
module computes are several instruments' lines indexed to 100, a day's move in
percent from a previous close and a price, and a whole's total, each from the
result's own values. Past eight parts the dashboard library folds the smallest
into Other itself.
"""

from __future__ import annotations

import calendar
import itertools
import math
import re
import time as clock
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from services.agent.data_table import (
    DAILY,
    IST,
    MONTHLY,
    NUMBER,
    TEXT,
    TIME,
    Column,
    Named,
    Table,
    axis_labels,
    cell_kind,
    figure_format,
    is_change,
    is_number,
    key_words,
    time_labels,
    time_step,
    time_value,
)

__all__ = [
    "AUTO",
    "MAX_SOURCES",
    "SHAPES",
    "VIEW_KIND",
    "VIEW_OF",
    "Drawn",
    "choose",
    "detect",
    "table_spec",
]

RANKING = "ranking"
VALUES = "values"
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
    VALUES,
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
    VALUES: "bars",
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
#: The view of more lines over time than one chart tells apart.
SMALL_MULTIPLES = "small_multiples"
#: Shapes that sort, total or trace every row, so a result missing rows would mislead in them.
_NEEDS_EVERY_ROW = frozenset(
    {RANKING, CHANGE, COMPOSITION, COMPOSITION_OVER_TIME, SERIES, METER, HEADLINE}
)

#: Rows of each result a table view carries to the browser.
MAX_TABLE_ROWS = 200
MAX_BARS = 25
MIN_COMPARE = 2
MAX_COMPARE = 4
MIN_SERIES = 1
#: Results one view draws together.
MAX_SOURCES = 5
#: Series one time chart draws; past them each is a small chart of its own.
MAX_LINES = 8
MAX_PANELS = 24
MAX_POINTS = 600
#: Spacing of bars, in days, that reads as one bar a week.
_WEEKLY_SPACING = (5.0, 10.0)
#: Bars it takes to tell weeks from days that happen to fall a week apart.
_MIN_WEEKS = 3
_DAY_SECONDS = 86_400.0
#: The market calendar's exchange for one that quotes its index under its own code.
_CALENDAR_EXCHANGE = {"NSE_INDEX": "NSE", "BSE_INDEX": "BSE", "MCX_INDEX": "MCX"}
_DEFAULT_EXCHANGE = "NSE"
#: How far percentages may sum from 100 and still be parts of one whole.
PERCENT_SLACK = 1.5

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
#: Columns that name the thing a row is about. Rows naming different things are
#: entries (orders, positions, results), never one thing's points over time.
_NAMING_KEYS = frozenset(
    {
        "symbol",
        "tradingsymbol",
        "name",
        "company",
        "instrument",
        "scrip",
        "underlying",
        "stock",
        "isin",
        "orderid",
        "order_id",
        "tradeid",
        "trade_id",
    }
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
#: The figure a source's line is drawn from: the first of these words its keys hold.
_SERIES_WORDS = ("close", "closing", "value", "ltp", "price", "nav", "pnl")
#: Words of a key that name an earlier figure, never the one a line is drawn from.
_EARLIER = frozenset({"prev", "previous", "pre"})
#: Words of a key that make its figure a volume, drawn as an area over time.
_VOLUME_WORDS = frozenset({"volume", "turnover"})
#: Words of a count's key that make it a level held, drawn as a line, not a count per period.
_LEVEL_WORDS = frozenset({"oi", "openinterest", "shares", "held", "holding", "holdings"})
#: Headings of hidden columns a table's note names before counting the rest.
_HIDDEN_NAMED = 12
_IGNORED_NUMBERS = re.compile(r"(?:^|_)(?:id|token|lotsize|lot_size|tick_size|ticksize|strike)$")
#: The column that says which result a row of several results came from.
SOURCE_KEY = "source"
_OWN_SOURCE_KEY = "result_source"
#: The share of a dumbbell's axis two marks must sit apart to read as two.
_VISIBLE_GAP = 0.03


@dataclass(frozen=True)
class Drawn:
    """The view chosen for a result: what the browser draws, and why when it fell back."""

    shape: str
    view: str
    spec: dict[str, Any]
    #: One line saying why the result is shown as a table, when it was asked for something else.
    reason: str | None = None


class Misfit(ValueError):
    """The result does not fit the shape; the message says why, for the trader."""


def _floats(cells: Sequence[Any]) -> list[float | None]:
    return [float(cell) if is_number(cell) else None for cell in cells]


def _distinct(cells: Sequence[Any]) -> bool:
    present = [str(cell) for cell in cells if cell not in (None, "")]
    return bool(present) and len(set(present)) == len(present) == len(cells)


def _label_column(table: Table) -> Column | None:
    """The column that names each row: a symbol or name, an option chain's strike, else any distinct text."""
    texts = [column for column in table.columns if column.kind == TEXT]
    for wanted in _LABEL_KEYS:
        for column in texts:
            if column.key.lower() == wanted and _distinct(table.values(column.key)):
                return column
    for column in table.columns:
        if column.key.lower() == "strike" and _distinct(table.values(column.key)):
            return column
    for column in texts:
        if _distinct(table.values(column.key)):
            return column
    return None


def _entries(table: Table) -> Column | None:
    """The column whose rows name different things, which makes the rows entries."""
    for column in table.columns:
        if column.kind != TEXT or column.key.lower() not in _NAMING_KEYS:
            continue
        if len({str(cell) for cell in table.values(column.key) if cell not in (None, "")}) > 1:
            return column
    return None


def _time_column(table: Table) -> Column | None:
    for column in table.columns:
        if column.kind == TIME:
            return column
    return None


def _measures(table: Table) -> list[Column]:
    """The numeric columns a view may draw: every number but ids, tokens, sizes and strikes."""
    return [column for column in table.numbers() if _is_measure(column)]


def _is_measure(column: Column) -> bool:
    return column.kind == NUMBER and not _IGNORED_NUMBERS.search(column.key.lower())


def _figure_count(table: Table, measures: Sequence[Column]) -> int:
    """The figures a result holds, those past the reader's columns included."""
    return len(measures) + sum(_is_measure(column) for column in table.hidden)


def _pick(table: Table, asked: str | None, prefer: Callable[[str], bool] | None) -> Column | None:
    measures = _measures(table)
    if asked:
        for column in table.columns:
            if column.key == asked:
                return column if column.kind == NUMBER else None
        return None
    if prefer is not None:
        for column in measures:
            if prefer(column.key):
                return column
    return measures[0] if len(measures) == 1 else None


def _pair(table: Table, pairs: Sequence[tuple[str, str]]) -> tuple[Column, Column] | None:
    by_key = {column.key.lower(): column for column in table.columns if column.kind == NUMBER}
    for first, second in pairs:
        if first in by_key and second in by_key:
            return by_key[first], by_key[second]
    return None


def _monotonic(table: Table, column: Column) -> list[tuple[float, int]] | None:
    """The rows in time order, or None when two rows share a time or one has none."""
    stamped: list[tuple[float, int]] = []
    for position, cell in enumerate(table.values(column.key)):
        second = time_value(cell)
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


def _labelled(table: Table) -> tuple[Column, list[str]]:
    label = _label_column(table)
    if label is None:
        raise Misfit("it has no column that names each row")
    return label, [_name(cell) for cell in table.values(label.key)]


def _name(cell: Any) -> str:
    """A row's name as a label: a whole-number strike without its decimal point."""
    if is_number(cell) and float(cell).is_integer():
        return str(int(cell))
    return str(cell)


def _limit(options: Mapping[str, Any], ceiling: int) -> int:
    asked = options.get("limit")
    if isinstance(asked, int) and not isinstance(asked, bool) and asked > 0:
        return min(asked, ceiling)
    return ceiling


def _asked_limit(options: Mapping[str, Any]) -> int | None:
    asked = options.get("limit")
    if isinstance(asked, int) and not isinstance(asked, bool) and asked > 0:
        return asked
    return None


def _ranking(table: Table, options: Mapping[str, Any]) -> dict[str, Any]:
    """Every row by one figure, for the library's Leaderboard, which sorts and scrolls them itself.

    A top N passes every row and the library's ``limit``. A bottom N passes the
    lowest N, which the Leaderboard lists highest first, and says so. A
    figure below zero is drawn either side of zero, so its rows are cut as a
    change's are.
    """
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
    asked = _asked_limit(options)
    limit: int | None = None
    notes: list[str] = []
    if any(number < 0 for _, number in pairs):
        pairs = pairs[: _limit(options, MAX_BARS)]
    elif ascending:
        if asked is not None:
            pairs = pairs[:asked]
        lowest = f"The {len(pairs)} lowest" if asked is not None else "Every row"
        notes.append(
            f"{lowest} by {value.label}, highest first: the arrow turns them lowest first."
        )
    else:
        limit = asked
        if len(pairs) > MAX_TABLE_ROWS:
            notes.append(f"The top {MAX_TABLE_ROWS} of {len(pairs)} by {value.label}.")
            pairs = pairs[:MAX_TABLE_ROWS]
    return {
        "labels": [name for name, _ in pairs],
        "values": [number for _, number in pairs],
        "value_label": value.label,
        "value_key": value.key,
        "format": figure_format(value.key),
        "label_key": label.key,
        "limit": limit,
        "notes": notes,
    }


def _values(table: Table, options: Mapping[str, Any]) -> dict[str, Any]:
    """One figure across the rows, in the order they were read, for the library's Bars."""
    if len(table.rows) < 2:
        raise Misfit("values across categories need at least two rows")
    label, labels = _labelled(table)
    value = _pick(table, options.get("value"), None)
    if value is None:
        raise Misfit("it has no single figure to draw: name one with options.value")
    pairs = [
        (name, number)
        for name, number in zip(labels, _floats(table.values(value.key)), strict=True)
        if number is not None
    ]
    asked = _asked_limit(options)
    if asked is not None:
        pairs = pairs[:asked]
    elif len(pairs) > MAX_BARS:
        raise Misfit(f"{len(pairs)} rows are more bars than read well: rank them, or name a limit")
    if not pairs:
        raise Misfit(f"{value.label} has no figures")
    return {
        "labels": [name for name, _ in pairs],
        "values": [number for _, number in pairs],
        "value_label": value.label,
        "value_key": value.key,
        "format": figure_format(value.key),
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
    value = _pick(table, options.get("value"), is_change)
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
    if not signed and not is_change(value.key):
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
        "format": figure_format(value_key),
        "label_key": label_key,
    }


def _is_share(key: str) -> bool:
    return figure_format(key) == "percent" and not is_change(key)


def _composition(table: Table, options: Mapping[str, Any]) -> dict[str, Any]:
    if len(table.rows) < 2:
        raise Misfit("parts of a whole need at least two parts")
    label, labels = _labelled(table)
    value = _pick(table, options.get("value"), _is_share)
    if value is None:
        raise Misfit("no single figure for the size of each part: name one with options.value")
    if is_change(value.key):
        raise Misfit(f"{value.label} is a change, not a share of a whole")
    numbers = _floats(table.values(value.key))
    if any(number is None for number in numbers):
        raise Misfit(f"a part has no {value.label}")
    parts = [number for number in numbers if number is not None]
    total = math.fsum(number for number in parts if number > 0)
    if total <= 0:
        raise Misfit("the parts add up to nothing")
    notes = []
    if figure_format(value.key) == "percent" and abs(total - 100.0) > PERCENT_SLACK:
        notes.append(f"The shares add up to {total:.2f} percent, not 100.")
    return {
        "labels": labels,
        "values": parts,
        "total": total,
        "value_label": value.label,
        "value_key": value.key,
        "format": figure_format(value.key),
        "label_key": label.key,
        "notes": notes,
    }


def _over_time(table: Table) -> tuple[Column, list[tuple[float, int]]]:
    time = _time_column(table)
    if time is None:
        raise Misfit("it has no time column")
    naming = _entries(table)
    if naming is not None:
        raise Misfit(
            f"each row names its own {naming.label}, so the rows are entries, not points on a line"
        )
    ordered = _monotonic(table, time)
    if ordered is None:
        raise Misfit(
            f"{time.label} repeats a time or misses one, so its rows are entries, "
            "not points on a line"
        )
    if len(ordered) < 2:
        raise Misfit("a line over time needs at least two points")
    return time, ordered


def _parts_over_time(
    table: Table, options: Mapping[str, Any], exchange: str = _DEFAULT_EXCHANGE
) -> dict[str, Any]:
    time, ordered = _over_time(table)
    asked = options.get("values")
    if isinstance(asked, list) and asked:
        parts = [column for column in table.numbers() if column.key in asked]
        if len(parts) != len(asked):
            raise Misfit("a column named in options.values is not a figure in this result")
    else:
        parts = [column for column in _measures(table) if column.key.lower() != "total"]
    if not 2 <= len(parts) <= MAX_PANELS:
        raise Misfit(
            f"parts over time take two to {MAX_PANELS} figures for each time, and this has "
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
    seconds = [ordered[i][0] for i in points]
    shares = all(_is_share(column.key) for column in parts)
    mark = "area" if _mark([column.key for column in parts]) == "area" else "bar"
    forecast_from, notes = _in_progress(seconds, exchange)
    return {
        "labels": axis_labels(seconds),
        "series": [{**one, "values": [one["values"][i] for i in points]} for one in series],
        "format": figure_format(parts[0].key),
        "time_key": time.key,
        "type": "area" if len(parts) > MAX_LINES else mark,
        "stacked": "percent" if shares else True,
        "forecast_from": forecast_from,
        "notes": notes,
    }


def _mark(keys: Sequence[str]) -> str:
    """How the dashboard library's TimeSeries draws figures under ``keys``.

    An area for volumes, bars for counts per period, a line for prices, rates
    and levels; a line when the keys differ.
    """
    marks = {_mark_of(key) for key in keys}
    return marks.pop() if len(marks) == 1 else "line"


def _mark_of(key: str) -> str:
    words, glued = key_words(key), re.sub(r"[^a-z0-9]", "", key.lower())
    if words & _VOLUME_WORDS or glued.endswith(("volume", "turnover")):
        return "area"
    if figure_format(key) == "count" and not words & _LEVEL_WORDS and "openinterest" not in glued:
        return "bar"
    return "line"


def _now() -> float:
    return clock.time()


def _exchange(sources: Sequence[Named]) -> str:
    """The market calendar's code for the one exchange every source is on, else NSE's."""
    exchanges = {source.exchange for source in sources}
    only = exchanges.pop() if len(exchanges) == 1 else None
    return _CALENDAR_EXCHANGE.get(only or "", only or _DEFAULT_EXCHANGE)


def _session_window(day: date, exchange: str) -> tuple[datetime, datetime] | None:
    """When ``exchange`` trades on ``day`` by OpenAlgo's market calendar, or None when it is shut.

    The calendar holds each exchange's hours as the admin page edits them,
    its holidays and its special sessions such as Muhurat trading.
    """
    from database.market_calendar_db import get_effective_session_window

    window = get_effective_session_window(day, exchange)
    if window is None:
        return None
    return (
        datetime.fromtimestamp(window["start_ms"] / 1000, IST),
        datetime.fromtimestamp(window["end_ms"] / 1000, IST),
    )


def _in_progress(seconds: Sequence[float], exchange: str) -> tuple[str | None, list[str]]:
    """The label of a last period still in progress, which the library draws dashed, and the note saying so.

    A bar, a day, a week or a month is in progress from the first open of its
    exchange's sessions in it until the last close, by the market calendar.
    """
    now = datetime.fromtimestamp(_now(), IST)
    last = datetime.fromtimestamp(seconds[-1], IST)
    today = now.date()
    step = time_step(seconds)
    if step == MONTHLY:
        current = (last.year, last.month) == (now.year, now.month)
        month_days = calendar.monthrange(now.year, now.month)[1]
        days = [date(now.year, now.month, number) for number in range(1, month_days + 1)]
        note = f"{last:%b %Y} to date, so it is drawn dashed."
    elif step == DAILY and _weekly(seconds):
        current = last.isocalendar()[:2] == now.isocalendar()[:2]
        monday = today - timedelta(days=today.weekday())
        days = [monday + timedelta(days=offset) for offset in range(7)]
        note = "This week is still in progress, so it is drawn dashed."
    elif step == DAILY:
        current, days = last.date() == today, [today]
        note = "Today's session is still in progress, so it is drawn dashed."
    else:
        bar = seconds[-1] - seconds[-2] if len(seconds) > 1 else 0.0
        current, days = seconds[-1] <= now.timestamp() < seconds[-1] + bar, [today]
        note = "The last bar is still forming, so it is drawn dashed."
    if not current or not _trading_between(days, exchange, now):
        return None, []
    return axis_labels(seconds)[-1], [note]


def _weekly(seconds: Sequence[float]) -> bool:
    gaps = [(later - earlier) / _DAY_SECONDS for earlier, later in itertools.pairwise(seconds)]
    low, high = _WEEKLY_SPACING
    return len(seconds) >= _MIN_WEEKS and all(low <= gap <= high for gap in gaps)


def _trading_between(days: Sequence[date], exchange: str, now: datetime) -> bool:
    """Whether ``now`` falls between the first open and the last close of ``exchange`` over ``days``."""
    opens = next((window for day in days if (window := _session_window(day, exchange))), None)
    closes = next(
        (window for day in reversed(days) if (window := _session_window(day, exchange))), None
    )
    return opens is not None and closes is not None and opens[0] <= now < closes[1]


def _lines_of(source: Named, several: bool, options: Mapping[str, Any]) -> list[Column]:
    """The figures one source draws as lines: those named, else its one price-like figure."""
    table = source.table
    asked = options.get("values")
    if not several and isinstance(asked, list) and asked:
        columns = [column for column in table.numbers() if column.key in asked]
        if len(columns) != len(asked):
            raise Misfit("a column named in options.values is not a figure in this result")
        return columns
    if not several and not options.get("value"):
        measures = _measures(table)
        if len(measures) > MAX_LINES and len({figure_format(c.key) for c in measures}) == 1:
            return measures
    column = _pick(table, options.get("value"), None)
    if column is None and not options.get("value"):
        column = _series_column(_measures(table))
    if column is None:
        raise Misfit(f"{source.name} has no single figure over time: name one with options.value")
    return [column]


def _series_column(measures: Sequence[Column]) -> Column | None:
    """The figure a line is drawn from: a close, else a value, a price and on, never an earlier one."""
    for word in _SERIES_WORDS:
        for column in measures:
            words = key_words(column.key)
            if word in words and not words & _EARLIER:
                return column
    return None


def _series(sources: Sequence[Named], options: Mapping[str, Any]) -> dict[str, Any]:
    """Lines over time: one instrument in its own units, several indexed to 100 at their first time."""
    several = len(sources) > 1
    found: list[tuple[str, str, dict[float, float]]] = []
    for source in sources:
        _time, ordered = _over_time(source.table)
        for column in _lines_of(source, several, options):
            numbers = _floats(source.table.values(column.key))
            points = {
                second: number
                for second, position in ordered
                if (number := numbers[position]) is not None
            }
            found.append((source.name if several else column.label, column.key, points))
    if not MIN_SERIES <= len(found) <= MAX_PANELS:
        raise Misfit(f"lines over time take one to {MAX_PANELS} series, and this has {len(found)}")
    shared = sorted(set.intersection(*(set(points) for _, _, points in found)))
    if len(shared) < 2:
        raise Misfit("the series share fewer than two times")
    shared = _thin(shared, MAX_POINTS)
    first = [points[shared[0]] for _, _, points in found]
    rebased = several and all(value > 0 for value in first)
    if not rebased and len({figure_format(key) for _, key, _ in found}) > 1:
        names = " and ".join(name for name, _, _ in found)
        raise Misfit(f"{names} are in different units, so they are not drawn on one axis")
    series = []
    for (name, key, points), base in zip(found, first, strict=True):
        values = [points[second] for second in shared]
        drawn = [round(value * 100.0 / base, 6) for value in values] if rebased else values
        series.append({"name": name, "key": key, "values": drawn, "raw": values})
    mark = "line" if rebased else _mark([key for _, key, _ in found])
    if len(found) > MAX_LINES and mark == "bar":
        mark = "area"
    forecast_from, notes = _in_progress(shared, _exchange(sources))
    return {
        "labels": axis_labels(shared),
        "series": series,
        "rebased": rebased,
        "indexed_at": time_labels(shared[:1])[0] if rebased else None,
        "format": "number" if rebased else figure_format(found[0][1]),
        "type": mark,
        "forecast_from": forecast_from,
        "notes": notes,
    }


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
        "format": figure_format(before.key),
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
    reading, floor, ceiling = (table.at(row, column) for column in (value, low, high))
    if not all(is_number(cell) for cell in (reading, floor, ceiling)):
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
        "format": figure_format(value.key),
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
                "format": figure_format(column.key),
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
    cell = table.at(table.rows[0], column)
    if not is_number(cell):
        raise Misfit(f"{column.label} has no figure")
    return {"value": float(cell), "value_label": column.label, "format": figure_format(column.key)}


def _source_key(sources: Sequence[Named]) -> str:
    """The key of the Source column, kept clear of a column the results hold themselves."""
    own = any(source.table.index(SOURCE_KEY) is not None for source in sources)
    return _OWN_SOURCE_KEY if own else SOURCE_KEY


def _joined(sources: Sequence[Named]) -> Table:
    """One table of every source's rows, led by the result each row came from when there are several."""
    if len(sources) == 1:
        return sources[0].table
    keys: list[Column] = [Column(_source_key(sources), "Source", TEXT)]
    for source in sources:
        for column in source.table.columns:
            if all(known.key != column.key for known in keys):
                keys.append(column)
    rows = []
    for source in sources:
        positions = [source.table.index(column.key) for column in keys[1:]]
        for row in source.table.rows:
            cells = (None if at is None else row[at] for at in positions)
            rows.append((source.name, *cells))
    columns = (
        keys[0],
        *(
            Column(column.key, column.label, cell_kind(column.key, [row[i] for row in rows]))
            for i, column in enumerate(keys[1:], start=1)
        ),
    )
    cuts = [source.table.cut for source in sources if source.table.cut]
    hidden = {column.key: column for source in sources for column in source.table.hidden}
    return Table(
        columns,
        tuple(rows),
        dropped=sum(source.table.dropped for source in sources),
        cut="; ".join(cuts) or None,
        hidden=tuple(hidden.values()),
    )


def _drawn_for(shape: str, sources: Sequence[Named], options: Mapping[str, Any]) -> dict[str, Any]:
    if shape == SERIES:
        return _series(sources, options)
    if shape == COMPARE:
        return _compare(sources, options)
    table = _joined(sources)
    if shape == RANKING:
        return _ranking(table, options)
    if shape == VALUES:
        return _values(table, options)
    if shape == CHANGE:
        return _change(table, options)
    if shape == COMPOSITION:
        return _composition(table, options)
    if shape == COMPOSITION_OVER_TIME:
        return _parts_over_time(table, options, _exchange(sources))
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
    for source in sources:
        naming = _entries(source.table)
        if naming is not None:
            return TABLE, f"each row names its own {naming.label}, so the rows are entries"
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
    value inside its low and high is a meter; a time column makes rows naming
    different things (orders, positions, results) entries, a table, and
    otherwise parts over time when its figures are shares adding up to 100 at
    each time, or lines; two to four rows of two or more figures is a
    comparison; one label and one figure is a change when it has both signs,
    parts of a whole when it is a share adding up to 100, and a ranking
    otherwise.
    """
    table = _joined(sources)
    measures = _measures(table)
    figures = _figure_count(table, measures)
    if len(table.rows) == 1:
        if figures == 1:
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
    if figures != 1:
        return TABLE, "it has several figures and none was named to show"
    only = measures[0]
    numbers = [number for number in _floats(table.values(only.key)) if number is not None]
    if any(number < 0 for number in numbers) and any(number > 0 for number in numbers):
        return CHANGE, None
    if _is_share(only.key) and abs(math.fsum(numbers) - 100.0) <= PERCENT_SLACK:
        return COMPOSITION, None
    return RANKING, None


def _left_out(sources: Sequence[Named]) -> str | None:
    return next((cut for source in sources if (cut := source.table.left_out())), None)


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
        The chosen view and its spec. A shape the result does not fit, or one
        that needs rows the result left out, is a table, and ``reason`` says
        why in words a trader reads.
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
    missing = _left_out(sources) if shape in _NEEDS_EVERY_ROW else None
    if missing:
        shape, reason = (
            TABLE,
            f"{missing}, so it is not drawn as {_spoken(shape)}: read fewer rows and draw that",
        )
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
    """``sources`` drawn as ``shape``, or None when they do not fit it whole."""
    if shape == TABLE:
        return Drawn(TABLE, VIEW_OF[TABLE], {"chart": None, "table": table_spec(sources)})
    if shape in _NEEDS_EVERY_ROW and _left_out(sources):
        return None
    try:
        chart = _drawn_for(shape, sources, options)
    except Misfit:
        return None
    return _drawn(shape, chart, sources)


def _drawn(shape: str, chart: dict[str, Any], sources: Sequence[Named]) -> Drawn:
    """The view with its Table side, which carries a move worked out for the chart beside its prices.

    A ranking with a figure below zero is drawn either side of zero, as a change
    is. More series over time than one chart tells apart are small multiples.
    Money carries the currency its results state.
    """
    currency = _currency(sources)
    if "format" in chart:
        chart["currency"] = currency if chart["format"] == "money" else None
    for metric in chart.get("metrics", []):
        metric["currency"] = currency if metric["format"] == "money" else None
    chart.setdefault("notes", [])
    table = table_spec(sources)
    if chart.get("value_key") == MOVE_KEY and "parts" not in table:
        moved = _moved(_joined(sources)) or []
        table["columns"].append(
            {"key": MOVE_KEY, "label": MOVE_LABEL, "kind": NUMBER, "format": "percent"}
        )
        for row, move in zip(table["rows"], moved, strict=False):
            row.append(move)
    view = VIEW_OF[shape]
    if shape == RANKING and any(value < 0 for value in chart["values"]):
        view = VIEW_OF[CHANGE]
    if shape in (SERIES, COMPOSITION_OVER_TIME) and len(chart["series"]) > MAX_LINES:
        view = SMALL_MULTIPLES
        # @openuidev/dashboard-library 1.1.1's SmallMultiples takes no forecastFrom.
        chart.update(forecast_from=None, notes=[])
    return Drawn(shape, view, {"chart": chart, "table": table})


def _currency(sources: Sequence[Named]) -> str | None:
    """The currency every source's money is in, or None when one does not say or they differ."""
    found = {source.currency for source in sources}
    return found.pop() if len(found) == 1 else None


def _spoken(shape: str) -> str:
    return {
        RANKING: "a ranking",
        VALUES: "values across categories",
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
    """Every source's rows as the table view and the Table side of the toggle draw them.

    Several sources that share their columns are one table led by a Source
    column; sources that do not are one table each, named by their source.
    """
    if len(sources) > 1 and not _same_columns(sources):
        return {
            "columns": [{"key": SOURCE_KEY, "label": "Source", "kind": TEXT, "format": "number"}],
            "rows": [[source.name] for source in sources],
            "dropped": 0,
            "cut": None,
            "hidden": None,
            "by_source": False,
            "parts": [{**table_spec([source]), "name": source.name} for source in sources],
        }
    table = _joined(sources)
    currency = _currency(sources)
    rows: list[list[Any]] = []
    start = 0
    for source in sources:
        held = len(source.table.rows)
        rows.extend(list(row) for row in table.rows[start : start + min(held, MAX_TABLE_ROWS)])
        start += held
    return {
        "columns": [_column_spec(column, currency) for column in table.columns],
        "rows": rows,
        "dropped": table.dropped + len(table.rows) - len(rows),
        "cut": table.cut,
        "hidden": _hidden([column.label for column in table.hidden]),
        "by_source": len(sources) > 1,
    }


def _column_spec(column: Column, currency: str | None) -> dict[str, Any]:
    """A column as the table side reads it; a money column names its currency when known."""
    shown = figure_format(column.key)
    spec = {"key": column.key, "label": column.label, "kind": column.kind, "format": shown}
    if column.kind == NUMBER and shown == "money" and currency is not None:
        spec["currency"] = currency
    return spec


def _hidden(headings: Sequence[str]) -> str | None:
    """The columns a table does not read, in words, or None when it reads them all."""
    if not headings:
        return None
    named = ", ".join(headings[:_HIDDEN_NAMED])
    others = len(headings) - _HIDDEN_NAMED
    rest = f", and {others} more" if others > 0 else ""
    return f"{len(headings)} more columns are not shown: {named}{rest}"


def _same_columns(sources: Sequence[Named]) -> bool:
    first = [column.key for column in sources[0].table.columns]
    return all([column.key for column in source.table.columns] == first for source in sources)
