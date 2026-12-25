"""What a stored result can be drawn as: the table it reads as, the shape it fits, the view."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Any

import pytest

from services.agent import data_shapes as shapes
from services.agent import data_table, data_text
from services.agent.data_shapes import AUTO, choose, detect
from services.agent.data_table import Named, read_table

DAY = 86_400


def named(payload: Any, name: str = "r1") -> Named:
    table = read_table(payload)
    assert table is not None
    return Named(name, table)


def candles(closes: list[float], start: int = 1_735_689_600) -> dict[str, Any]:
    return {
        "status": "success",
        "data": [
            {"timestamp": start + i * DAY, "open": c, "high": c, "low": c, "close": c, "volume": 10}
            for i, c in enumerate(closes)
        ],
    }


GAINERS = {
    "status": "success",
    "data": [
        {"symbol": "SBIN", "ltp": 812.5, "change_pct": 2.4},
        {"symbol": "TCS", "ltp": 4100.0, "change_pct": -1.1},
        {"symbol": "INFY", "ltp": 1890.0, "change_pct": 0.6},
        {"symbol": "ITC", "ltp": 455.2, "change_pct": -0.3},
        {"symbol": "LT", "ltp": 3600.0, "change_pct": 1.8},
    ],
}
HOLDERS = {
    "data": [
        {"category": "Promoters", "share_pct": 50.3},
        {"category": "FII", "share_pct": 22.1},
        {"category": "DII", "share_pct": 16.9},
        {"category": "Public", "share_pct": 10.7},
    ]
}
QUOTE = {"status": "success", "data": {"ltp": 812.5, "low": 800.0, "high": 830.0, "open": 805.0}}


class TestReadingAResult:
    def test_the_longest_list_of_records_is_the_rows(self) -> None:
        table = read_table({"status": "success", "meta": [{"a": 1}], "data": GAINERS["data"]})

        assert table is not None
        assert [column.key for column in table.columns] == ["symbol", "ltp", "change_pct"]
        assert [column.kind for column in table.columns] == ["text", "number", "number"]
        assert len(table.rows) == 5

    def test_one_nested_record_is_read_beside_its_row(self) -> None:
        table = read_table({"data": [{"symbol": "SBIN", "quote": {"ltp": 812.5, "volume": 9}}]})

        assert table is not None
        assert table.values("symbol") == ["SBIN"] and table.values("ltp") == [812.5]

    def test_a_record_with_no_list_is_one_row(self) -> None:
        table = read_table(QUOTE)

        assert table is not None and len(table.rows) == 1
        assert table.values("ltp") == [812.5]

    def test_a_bare_number_is_one_figure_and_text_is_nothing(self) -> None:
        table = read_table(42.5)

        assert table is not None and table.values("value") == [42.5]
        assert read_table("no figures here") is None
        assert read_table([]) is None

    def test_times_are_read_as_epochs_or_iso_dates(self) -> None:
        table = read_table(
            [{"date": "2026-01-02", "close": 1.0}, {"date": "2026-01-05", "close": 2.0}]
        )
        epochs = read_table(candles([1.0, 2.0]))

        assert table is not None and table.kind_of("date") == "time"
        assert epochs is not None and epochs.kind_of("timestamp") == "time"

    @pytest.mark.parametrize(
        "stamp", ["17-Dec-2025 10:54:03", "10:54:03 17-12-2025", "17-12-2025 10:54:03"]
    )
    def test_a_broker_s_book_clock_is_a_time_in_ist(self, stamp: str) -> None:
        table = read_table([{"timestamp": stamp, "price": 1.0}, {"timestamp": stamp, "price": 2.0}])

        assert table is not None and table.kind_of("timestamp") == "time"
        assert data_table.time_value(stamp) == 1765949043.0

    def test_headings_read_as_a_trader_says_them(self) -> None:
        table = read_table(
            [{"ltp": 1.0, "change_pct": 2.0, "pnl": 3.0, "fii": 4.0, "pe": 5.0, "low_52w": 6.0}]
        )

        assert table is not None
        assert [column.label for column in table.columns] == [
            "LTP",
            "Change %",
            "P&L",
            "FII",
            "PE",
            "Low 52 week",
        ]

    def test_funds_and_order_keys_read_as_words(self) -> None:
        table = read_table(
            {"availablecash": 1.0, "utiliseddebits": 2.0, "m2mrealized": 3.0, "orderid": "7"}
        )

        assert table is not None
        assert [column.label for column in table.columns] == [
            "Available cash",
            "Utilised debits",
            "Realised M2M",
            "Order ID",
        ]

    @pytest.mark.parametrize(
        ("key", "expected"),
        [
            ("pchange", "percent"),
            ("change_pct", "percent"),
            ("promoter_share", "percent"),
            ("shares", "count"),
            ("shares_held", "count"),
            ("availablecash", "money"),
            ("ltp", "number"),
        ],
    )
    def test_a_figure_is_formatted_by_its_key(self, key: str, expected: str) -> None:
        drawn = choose(
            "ranking",
            [named({"data": [{"symbol": "SBIN", key: 2.0}, {"symbol": "TCS", key: 1.0}]})],
        )

        assert drawn.spec["chart"]["format"] == expected

    def test_rows_past_the_cap_are_counted_not_kept(self) -> None:
        rows = [{"symbol": f"S{i}", "ltp": float(i)} for i in range(data_table.MAX_ROWS + 7)]

        table = read_table(rows)

        assert table is not None
        assert len(table.rows) == data_table.MAX_ROWS and table.dropped == 7


class TestDetecting:
    @pytest.mark.parametrize(
        ("payload", "shape"),
        [
            ({"data": {"total_pnl": 1250.5}}, "headline"),
            (QUOTE, "meter"),
            (candles([100.0, 101.0, 99.0]), "series"),
            ({"data": GAINERS["data"][:3]}, "compare"),
            (HOLDERS, "composition"),
            (
                [
                    {"strategy": "A", "pnl": 120.0},
                    {"strategy": "B", "pnl": -40.0},
                    {"strategy": "C", "pnl": 10.0},
                    {"strategy": "D", "pnl": 5.0},
                    {"strategy": "E", "pnl": -1.0},
                ],
                "change",
            ),
            (
                [{"symbol": f"S{i}", "volume": float(100 - i)} for i in range(6)],
                "ranking",
            ),
        ],
    )
    def test_a_result_that_plainly_fits_one_shape_is_that_shape(
        self, payload: Any, shape: str
    ) -> None:
        assert detect([named(payload)]) == (shape, None)

    def test_several_figures_with_none_named_is_a_table_with_why(self) -> None:
        found, why = detect([named(GAINERS)])

        assert found == "table" and why

    def test_an_order_book_is_a_table_not_a_comparison(self) -> None:
        stamp = "14-Dec-2026 09:32:00"
        orders = [
            {"symbol": "SBIN", "orderid": "1", "quantity": "50", "price": 0.0, "timestamp": stamp},
            {
                "symbol": "RELIANCE",
                "orderid": "2",
                "quantity": "5",
                "price": 4520.0,
                "timestamp": stamp,
            },
        ]

        found, why = detect([named({"orders": orders})])

        assert (found, why) == ("table", "each row names its own Symbol, so the rows are entries")

    def test_rows_with_no_name_are_a_table(self) -> None:
        found, why = detect([named([{"a": 1.0}, {"a": 2.0}, {"a": 3.0}, {"a": 4.0}, {"a": 5.0}])])

        assert (found, why) == ("table", "no column names each row")

    def test_shares_that_do_not_add_up_to_100_are_a_ranking_not_parts(self) -> None:
        payload = [
            {"category": "A", "share_pct": 30.0},
            {"category": "B", "share_pct": 30.0},
            {"category": "C", "share_pct": 5.0},
            {"category": "D", "share_pct": 5.0},
            {"category": "E", "share_pct": 5.0},
        ]

        assert detect([named(payload)]) == ("ranking", None)


class TestChoosing:
    def test_each_shape_is_drawn_by_its_own_view(self) -> None:
        assert set(shapes.VIEW_OF) == set(shapes.SHAPES)
        assert shapes.VIEW_OF["composition"] == "donut"
        assert shapes.VIEW_OF["series"] == "lines"

    def test_a_ranking_carries_the_stored_figures_sorted(self) -> None:
        drawn = choose("ranking", [named(GAINERS)], {"value": "ltp"})

        assert drawn.view == "rank_bars" and drawn.reason is None
        chart = drawn.spec["chart"]
        assert chart["labels"] == ["TCS", "LT", "INFY", "SBIN", "ITC"]
        assert chart["values"] == [4100.0, 3600.0, 1890.0, 812.5, 455.2]
        assert drawn.spec["table"]["rows"][0] == ["SBIN", 812.5, 2.4]

    def test_a_ranking_with_several_figures_and_none_named_is_a_table(self) -> None:
        drawn = choose("ranking", [named(GAINERS)])

        assert drawn.view == "table"
        assert drawn.reason == (
            "it does not fit a ranking: it has no single figure to rank by: "
            "name one with options.value"
        )

    def test_a_change_reads_the_figure_that_moves_and_keeps_its_sign(self) -> None:
        drawn = choose("change", [named(GAINERS)])

        chart = drawn.spec["chart"]
        assert drawn.view == "diverging_bars"
        assert chart["value_key"] == "change_pct" and chart["format"] == "percent"
        assert chart["values"] == [2.4, 1.8, 0.6, -0.3, -1.1]

    def test_quotes_move_from_their_previous_close_and_the_table_shows_the_move(self) -> None:
        quotes = [
            {"symbol": "SBIN", "data": {"ltp": 856.86, "prev_close": 860.49, "volume": 10}},
            {"symbol": "TCS", "data": {"ltp": 4100.0, "prev_close": 4000.0, "volume": 20}},
            {"symbol": "INFY", "data": {"ltp": 1600.0, "prev_close": 0.0, "volume": 30}},
        ]

        drawn = choose("change", [named({"results": quotes})])

        chart, table = drawn.spec["chart"], drawn.spec["table"]
        assert drawn.view == "diverging_bars"
        assert (chart["labels"], chart["values"]) == (["TCS", "SBIN"], [2.5, -0.42])
        assert (chart["value_label"], chart["format"]) == ("Change %", "percent")
        assert table["columns"][-1]["key"] == "change_pct"
        assert [row[-1] for row in table["rows"]] == [-0.42, 2.5, None]

    def test_a_named_figure_is_drawn_rather_than_the_move(self) -> None:
        quotes = [
            {"symbol": "SBIN", "ltp": 856.86, "prev_close": 860.49, "pnl": 120.0},
            {"symbol": "TCS", "ltp": 4100.0, "prev_close": 4000.0, "pnl": -40.0},
        ]

        drawn = choose("change", [named(quotes)], {"value": "pnl"})

        assert drawn.spec["chart"]["values"] == [120.0, -40.0]
        assert [column["key"] for column in drawn.spec["table"]["columns"]][-1] == "pnl"

    def test_parts_of_a_whole_are_a_donut_and_shares_off_100_say_so(self) -> None:
        drawn = choose("composition", [named(HOLDERS)])
        off = choose("composition", [named({"data": HOLDERS["data"][:3]})])

        assert drawn.view == "donut" and drawn.spec["chart"]["values"] == [50.3, 22.1, 16.9, 10.7]
        assert drawn.spec["chart"]["notes"] == []
        assert off.view == "donut"
        assert off.spec["chart"]["notes"] == ["The shares add up to 89.30 percent, not 100."]

    def test_two_instruments_over_time_are_lines_rebased_to_100_with_their_own_closes(self) -> None:
        sbin = named(candles([800.0, 820.0, 840.0]), "SBIN")
        hdfc = named(candles([1600.0, 1560.0, 1680.0]), "HDFCBANK")

        drawn = choose("series", [sbin, hdfc])

        chart = drawn.spec["chart"]
        assert drawn.view == "lines" and chart["rebased"] is True
        assert [line["name"] for line in chart["series"]] == ["SBIN", "HDFCBANK"]
        assert chart["series"][0]["raw"] == [800.0, 820.0, 840.0]
        assert chart["series"][0]["values"] == [100.0, 102.5, 105.0]
        assert chart["series"][1]["values"] == [100.0, 97.5, 105.0]
        assert chart["labels"] == ["2025-01-01", "2025-01-02", "2025-01-03"]

    def test_one_series_keeps_its_own_values(self) -> None:
        chart = choose("series", [named(candles([5.0, 6.0]))], {"value": "close"}).spec["chart"]

        assert chart["rebased"] is False and chart["series"][0]["values"] == [5.0, 6.0]

    def test_more_series_than_small_multiples_take_are_a_table(self) -> None:
        sources = [named(candles([1.0, 2.0]), f"S{i}") for i in range(shapes.MAX_PANELS + 1)]

        drawn = choose("series", sources)

        assert drawn.view == "table"
        assert "one to 24 series, and this has 25" in (drawn.reason or "")

    def test_parts_over_time_are_stacked_bars_and_too_many_parts_are_a_table(self) -> None:
        def rows(parts: int) -> dict[str, Any]:
            return {
                "data": [
                    {"date": f"2026-0{month}-01", **{f"part{i}": 10.0 + i for i in range(parts)}}
                    for month in (1, 2, 3)
                ]
            }

        drawn = choose("composition_over_time", [named(rows(3))])
        crowded = choose("composition_over_time", [named(rows(shapes.MAX_PANELS + 1))])

        assert drawn.view == "stacked_bars"
        assert [part["values"] for part in drawn.spec["chart"]["series"]] == [
            [10.0, 10.0, 10.0],
            [11.0, 11.0, 11.0],
            [12.0, 12.0, 12.0],
        ]
        assert crowded.view == "table"
        assert "two to 24 figures for each time, and this has 25" in (crowded.reason or "")

    def test_a_low_and_high_are_a_dumbbell(self) -> None:
        rows = [
            {"symbol": "SBIN", "low": 790.0, "high": 830.0},
            {"symbol": "TCS", "low": 4000.0, "high": 4150.0},
        ]

        drawn = choose("range", [named(rows)])

        assert drawn.view == "dumbbell"
        assert drawn.spec["chart"]["before"] == [790.0, 4000.0]
        assert drawn.spec["chart"]["after"] == [830.0, 4150.0]

    def test_a_low_and_high_too_close_to_tell_apart_are_a_table(self) -> None:
        rows = [
            {"symbol": "SBIN", "low": 852.0, "high": 864.9},
            {"symbol": "RELIANCE", "low": 4572.0, "high": 4691.9},
            {"symbol": "TCS", "low": 3802.0, "high": 3840.4},
        ]

        drawn = choose("range", [named(rows)])

        assert drawn.view == "table"
        assert drawn.reason == (
            "it does not fit a before and after: each row's Low and High sit too close "
            "together, on an axis that holds every row, to tell apart"
        )

    def test_a_value_in_its_range_is_a_meter_and_outside_it_a_table(self) -> None:
        inside = choose("meter", [named(QUOTE)])
        outside = choose("meter", [named({"data": {"ltp": 900.0, "low": 800.0, "high": 830.0}})])

        assert inside.view == "meter" and inside.spec["chart"]["value"] == 812.5
        assert outside.view == "table" and "outside its range" in (outside.reason or "")

    def test_two_to_four_rows_side_by_side_are_a_compare_card(self) -> None:
        drawn = choose("compare", [named({"data": GAINERS["data"][:2]})])

        assert drawn.view == "compare"
        assert drawn.spec["chart"]["labels"] == ["SBIN", "TCS"]
        assert [metric["key"] for metric in drawn.spec["chart"]["metrics"]] == ["ltp", "change_pct"]

    def test_one_figure_is_a_hero_number(self) -> None:
        drawn = choose("headline", [named({"data": {"total_pnl": 1250.5}})])

        assert drawn.view == "hero"
        assert drawn.spec["chart"] == {
            "value": 1250.5,
            "value_label": "Total P&L",
            "format": "money",
            "currency": None,
            "notes": [],
        }

    def test_an_unknown_shape_is_a_table_that_says_so(self) -> None:
        drawn = choose("sankey", [named(GAINERS)])

        assert (drawn.view, drawn.reason) == ("table", "there is no sankey view")

    def test_auto_draws_the_shape_detect_finds(self) -> None:
        assert choose(AUTO, [named(HOLDERS)]).view == "donut"
        assert choose(AUTO, [named(GAINERS)]).view == "table"

    def test_auto_draws_the_shape_a_connector_names_when_the_result_fits_it(self) -> None:
        drawn = choose(AUTO, [named(HOLDERS)], hint="ranking")

        assert (drawn.shape, drawn.view, drawn.reason) == ("ranking", "rank_bars", None)
        assert drawn.spec["chart"]["values"] == [50.3, 22.1, 16.9, 10.7]

    def test_auto_detects_when_the_result_does_not_fit_the_named_shape(self) -> None:
        drawn = choose(AUTO, [named(HOLDERS)], hint="series")

        assert (drawn.shape, drawn.view) == ("composition", "donut")

    def test_a_connector_that_names_a_table_gets_the_table_without_a_why(self) -> None:
        drawn = choose(AUTO, [named(HOLDERS)], hint="table")

        assert (drawn.view, drawn.reason, drawn.spec["chart"]) == ("table", None, None)

    def test_a_shape_the_model_names_outranks_the_connector_s(self) -> None:
        assert choose("composition", [named(HOLDERS)], hint="ranking").view == "donut"

    def test_the_table_side_carries_the_rows_up_to_its_cap(self) -> None:
        rows = [{"symbol": f"S{i}", "ltp": float(i)} for i in range(shapes.MAX_TABLE_ROWS + 3)]

        table = choose("table", [named(rows)]).spec["table"]

        assert len(table["rows"]) == shapes.MAX_TABLE_ROWS and table["dropped"] == 3
        assert table["columns"][1] == {
            "key": "ltp",
            "label": "LTP",
            "kind": "number",
            "format": "number",
        }

    @pytest.mark.parametrize("shape", [*shapes.SHAPES, AUTO])
    def test_every_figure_drawn_is_one_the_result_holds_or_a_rebase_of_one(
        self, shape: str
    ) -> None:
        sources = [named(GAINERS), named({"data": GAINERS["data"][:2]}, "r2")]
        held = {
            float(cell)
            for source in sources
            for row in source.table.rows
            for cell in row
            if isinstance(cell, (int, float))
        }

        chart = choose(shape, sources, {"value": "ltp"}).spec["chart"] or {}

        for key in ("values", "before", "after"):
            assert set(chart.get(key, [])) <= held
        for metric in chart.get("metrics", []):
            assert {value for value in metric["values"] if value is not None} <= held


class TestAsMarkdown:
    def test_a_view_s_table_is_a_markdown_table_grouped_the_indian_way(self) -> None:
        spec = choose("ranking", [named(GAINERS)], {"value": "ltp"}).spec

        text = data_text.as_markdown(spec, "By | price")

        assert text.splitlines()[:5] == [
            "**By \\| price**",
            "",
            "| Symbol | LTP | Change % |",
            "|---|---|---|",
            "| SBIN | 812.5 | 2.4 |",
        ]
        assert "| TCS | 4,100 | -1.1 |" in text

    def test_a_table_view_says_why_and_counts_what_it_left_out(self) -> None:
        rows = [{"symbol": f"S{i}", "note": "a\nb"} for i in range(data_text.TEXT_ROWS + 2)]
        spec = {**choose("ranking", [named(rows)]).spec, "reason": "it holds no figure"}

        text = data_text.as_markdown(spec)

        assert "| S0 | a b |" in text
        assert text.endswith("and 2 more rows\n\nShown as a table: it holds no figure.")

    def test_only_data_views_among_a_turn_s_frames_are_tabled(self) -> None:
        view = {"kind": "data_view", "title": "T", "spec": choose("table", [named(GAINERS)]).spec}

        tables = data_text.tables_drawn(
            [{"kind": "candles", "spec": {}}, view, {"kind": "data_view"}]
        )

        assert len(tables) == 1 and tables[0].startswith("**T**")


def bars(prices: list[tuple[float, float, float, float]], start: int = 1_767_205_800) -> Any:
    """Daily candles whose open, high, low and close differ, as a broker's history sends them."""
    return {
        "data": [
            {
                "timestamp": start + i * DAY,
                "open": first,
                "high": top,
                "low": bottom,
                "close": last,
                "volume": 1_000 + i,
            }
            for i, (first, top, bottom, last) in enumerate(prices)
        ]
    }


ORDER_BOOK = [
    {"orderid": "1", "symbol": "SBIN", "price": 812.5, "timestamp": "14-Dec-2026 09:15:01"},
    {"orderid": "2", "symbol": "RELIANCE", "price": 4537.0, "timestamp": "14-Dec-2026 09:20:01"},
    {"orderid": "3", "symbol": "INFY", "price": 1612.4, "timestamp": "14-Dec-2026 09:25:01"},
]
POSITIONS_WITH_EXPIRY = [
    {"symbol": "NIFTY30DEC26FUT", "expiry": "2026-12-30", "pnl": 1200.0},
    {"symbol": "BANKNIFTY27JAN27FUT", "expiry": "2027-01-27", "pnl": -300.0},
]
RESULTS_CALENDAR = [
    {"company": "TCS", "date": "2027-01-09", "eps": 34.2},
    {"company": "INFY", "date": "2027-01-15", "eps": 17.8},
    {"company": "WIPRO", "date": "2027-01-17", "eps": 5.6},
]


class TestEntriesAreNotPointsOnALine:
    @pytest.mark.parametrize("rows", [ORDER_BOOK, POSITIONS_WITH_EXPIRY, RESULTS_CALENDAR])
    def test_rows_that_each_name_a_thing_are_entries_whatever_their_times(
        self, rows: list[dict[str, Any]]
    ) -> None:
        found, why = detect([named({"data": rows})])
        asked = choose("series", [named({"data": rows})])

        assert found == "table" and "entries" in (why or "")
        assert asked.view == "table" and "entries" in (asked.reason or "")

    def test_one_instrument_s_rows_over_time_are_still_a_line(self) -> None:
        rows = [
            {"symbol": "SBIN", "date": "2026-12-01", "close": 800.0},
            {"symbol": "SBIN", "date": "2026-12-02", "close": 812.5},
        ]

        assert detect([named({"data": rows})]) == ("series", None)


class TestOneInstrumentOverTime:
    PRICES = [
        (100.0, 110.0, 95.0, 105.0),
        (105.0, 112.0, 101.0, 108.0),
        (108.0, 109.0, 99.0, 100.0),
    ]

    @pytest.mark.parametrize("shape", ["series", AUTO])
    def test_one_history_is_its_close_in_price_units(self, shape: str) -> None:
        chart = choose(shape, [named(bars(self.PRICES))]).spec["chart"]

        assert [line["name"] for line in chart["series"]] == ["Close"]
        assert chart["series"][0]["values"] == [105.0, 108.0, 100.0]
        assert (chart["rebased"], chart["indexed_at"]) == (False, None)

    def test_several_instruments_are_indexed_to_100_at_their_first_shared_date(self) -> None:
        sbin = named(bars([(1, 1, 1, 800.0), (1, 1, 1, 840.0)]), "SBIN")
        tcs = named(bars([(1, 1, 1, 4000.0), (1, 1, 1, 3800.0)]), "TCS")

        chart = choose("series", [sbin, tcs]).spec["chart"]

        assert chart["rebased"] is True and chart["indexed_at"] == "2026-01-01"
        assert [line["values"] for line in chart["series"]] == [[100.0, 105.0], [100.0, 95.0]]
        assert [line["raw"] for line in chart["series"]] == [[800.0, 840.0], [4000.0, 3800.0]]

    def test_figures_in_different_units_are_not_drawn_on_one_axis(self) -> None:
        drawn = choose("series", [named(bars(self.PRICES))], {"values": ["close", "volume"]})

        assert drawn.view == "table" and "units" in (drawn.reason or "")


class TestRowsLeftOut:
    ROWS = [
        {"symbol": f"S{i:03}", "volume": i + 1, "change_pct": (i % 7) - 3.0}
        for i in range(data_table.MAX_ROWS + 100)
    ]

    @pytest.mark.parametrize(
        ("shape", "value"),
        [("ranking", "volume"), ("composition", "volume"), ("change", "change_pct")],
    )
    def test_a_result_past_the_reader_s_cap_is_not_ranked_or_totalled(
        self, shape: str, value: str
    ) -> None:
        drawn = choose(shape, [named({"data": self.ROWS})], {"value": value})

        assert drawn.view == "table"
        assert f"the view reads its first {data_table.MAX_ROWS}" in (drawn.reason or "")


class TestWhatTheTextSays:
    @pytest.mark.parametrize(
        ("reason", "lines"),
        [
            (None, ["The read left 2 rows out."]),
            (
                "the read left 2 rows out, so it is not drawn as a ranking",
                ["Shown as a table: the read left 2 rows out, so it is not drawn as a ranking."],
            ),
            (
                "no column names each row",
                ["The read left 2 rows out.", "Shown as a table: no column names each row."],
            ),
        ],
    )
    def test_a_cut_read_says_so_once_and_beside_any_other_reason(
        self, reason: str | None, lines: list[str]
    ) -> None:
        spec = {
            "reason": reason,
            "table": {"columns": [], "rows": [], "dropped": 0, "cut": "the read left 2 rows out"},
        }

        assert data_text.as_text(spec).splitlines() == lines


class TestRowsOfSeveralResults:
    def test_each_row_says_which_result_it_came_from(self) -> None:
        sbin = named({"data": {"ltp": 812.5, "open": 800.0}}, "SBIN")
        tcs = named({"data": {"ltp": 4100.0, "open": 4000.0}}, "TCS")

        drawn = choose("compare", [sbin, tcs])

        assert drawn.view == "compare" and drawn.spec["chart"]["labels"] == ["SBIN", "TCS"]
        table = drawn.spec["table"]
        assert table["columns"][0]["label"] == "Source"
        assert [row[0] for row in table["rows"]] == ["SBIN", "TCS"]

    def test_the_table_side_keeps_rows_of_every_result(self) -> None:
        held = shapes.MAX_TABLE_ROWS // 2 + 10
        sources = [
            named(candles([100.0 + i for i in range(held)]), name)
            for name in ("SBIN", "TCS", "INFY")
        ]

        table = choose("series", sources).spec["table"]

        assert [row[0] for row in table["rows"]].count("INFY") == held
        assert table["dropped"] == 0

    def test_a_result_s_own_source_column_is_kept_beside_the_result_it_came_from(self) -> None:
        first = named({"data": [{"source": "NSE", "headline": "Results today"}]}, "news_a")
        second = named({"data": [{"source": "BSE", "headline": "Board meeting"}]}, "news_b")

        table = choose("table", [first, second]).spec["table"]

        assert [column["key"] for column in table["columns"]] == [
            "result_source",
            "source",
            "headline",
        ]
        assert [row[:2] for row in table["rows"]] == [["news_a", "NSE"], ["news_b", "BSE"]]

    def test_a_chat_app_s_text_keeps_rows_of_every_result(self) -> None:
        sbin = named(candles([800.0 + i for i in range(20)]), "SBIN")
        tcs = named(candles([4000.0 + i for i in range(20)]), "TCS")

        text = data_text.as_text(choose("series", [sbin, tcs]).spec)

        assert "SBIN" in text and "TCS" in text
        assert len(text.splitlines()) <= data_text.TEXT_ROWS + 3

    def test_results_with_their_own_columns_are_tables_named_by_result(self) -> None:
        quote = named({"data": {"ltp": 812.5, "open": 800.0}}, "SBIN")
        funds = named({"data": {"availablecash": 245310.75}}, "get_funds")

        spec = choose("table", [quote, funds]).spec
        text = data_text.as_text(spec)
        markdown = data_text.as_markdown(spec)

        assert [part["name"] for part in spec["table"]["parts"]] == ["SBIN", "get_funds"]
        assert "SBIN" in text and "812.5" in text and "2,45,310.75" in text
        assert "**get\\_funds**" in markdown and "| 2,45,310.75 |" in markdown


class TestNestedRecords:
    def test_an_option_chain_keeps_both_sides_named_by_side(self) -> None:
        chain = {
            "chain": [
                {
                    "strike": 24000,
                    "ce": {"ltp": 120.5, "oi": 1000},
                    "pe": {"ltp": 80.25, "oi": 900},
                },
                {"strike": 24100, "ce": {"ltp": 70.0, "oi": 1200}, "pe": {"ltp": 130.0, "oi": 700}},
            ]
        }

        table = read_table(chain)

        assert table is not None
        labels = {column.key: column.label for column in table.columns}
        assert labels == {
            "strike": "Strike",
            "ce_ltp": "CE LTP",
            "ce_oi": "CE OI",
            "pe_ltp": "PE LTP",
            "pe_oi": "PE OI",
        }
        assert table.values("pe_ltp") == [80.25, 130.0]

    def test_a_record_nested_once_without_a_clash_keeps_its_own_names(self) -> None:
        table = read_table({"data": [{"symbol": "SBIN", "data": {"ltp": 812.5}}]})

        assert table is not None and [column.key for column in table.columns] == ["symbol", "ltp"]


class TestWhatAKeySays:
    @pytest.mark.parametrize(
        ("key", "expected"),
        [
            ("pivot_point", "number"),
            ("share_qty", "count"),
            ("promoter_share", "percent"),
            ("pChange", "percent"),
            ("totalTradedVolume", "count"),
            ("m2mrealized", "money"),
        ],
    )
    def test_a_figure_s_format_reads_whole_words_of_its_key(self, key: str, expected: str) -> None:
        drawn = choose(
            "ranking",
            [named({"data": [{"symbol": "SBIN", key: 2.0}, {"symbol": "TCS", key: 1.0}]})],
        )

        assert drawn.spec["chart"]["format"] == expected

    def test_percent_changes_that_add_up_to_100_are_not_parts_of_a_whole(self) -> None:
        rows = [{"symbol": "SBIN", "pchange": 60.0}, {"symbol": "TCS", "pchange": 40.0}]

        assert detect([named({"data": rows})]) == ("ranking", None)
        assert choose("composition", [named({"data": rows})]).view == "table"

    def test_a_ranking_with_a_figure_below_zero_is_drawn_either_side_of_zero(self) -> None:
        rows = [{"symbol": "SBIN", "pnl": 340.0}, {"symbol": "TCS", "pnl": -185.0}]

        drawn = choose("ranking", [named({"data": rows})])

        assert (drawn.shape, drawn.view) == ("ranking", "diverging_bars")
        assert drawn.spec["chart"]["values"] == [340.0, -185.0]


class TestTextOfAView:
    def test_a_label_from_a_connector_cannot_become_a_link_or_emphasis(self) -> None:
        rows = [
            {"name": "[click](https://evil.example)", "volume": 2.0},
            {"name": "*loud* _x_ `code` <b>", "volume": 1.0},
        ]

        text = data_text.as_markdown(choose("table", [named({"data": rows})]).spec)

        assert "[click](" not in text and "](https" not in text
        assert "*loud*" not in text and "_x_" not in text and "`code`" not in text
        assert "<b>" not in text and "https://" not in text

    def test_a_time_column_prints_as_dates_not_grouped_digits(self) -> None:
        spec = choose("table", [named(candles([800.0, 812.5]))]).spec

        text = data_text.as_text(spec)

        assert "2025-01-01" in text and "1,73,56" not in text


#: The fields option_chain_service gives every leg, in its order.
LEG_FIELDS = (
    "symbol",
    "label",
    "ltp",
    "bid",
    "ask",
    "bid_qty",
    "ask_qty",
    "open",
    "high",
    "low",
    "prev_close",
    "volume",
    "oi",
    "lotsize",
    "tick_size",
)
#: The fields the chain's Greeks add to a leg.
GREEK_FIELDS = ("implied_volatility", "delta", "gamma", "theta", "vega")


def leg(side: str, strike: float, ltp: float, oi: int, greeks: bool) -> dict[str, Any]:
    """One leg as option_chain_service builds it, with the Greeks when asked."""
    out: dict[str, Any] = {
        "symbol": f"NIFTY30DEC26{int(strike)}{side}",
        "label": "ATM"
        if strike == 24000.0
        else ("ITM1" if (strike < 24000) == (side == "CE") else "OTM1"),
        "ltp": ltp,
        "bid": ltp - 0.5,
        "ask": ltp + 0.5,
        "bid_qty": 75,
        "ask_qty": 150,
        "open": ltp + 3.0,
        "high": ltp + 8.0,
        "low": ltp - 6.0,
        "prev_close": ltp + 2.0,
        "volume": 10 * oi,
        "oi": oi,
        "lotsize": 75,
        "tick_size": 0.05,
    }
    if greeks:
        out |= {
            "implied_volatility": 13.2,
            "delta": 0.5,
            "gamma": 0.001,
            "theta": -9.1,
            "vega": 12.3,
        }
    return out


def option_chain(greeks: bool = False) -> dict[str, Any]:
    """A NIFTY chain as get_option_chain answers it: three strikes, both sides."""
    ladder = (
        (23900.0, 180.0, 41_000, 60.0, 98_000),
        (24000.0, 120.0, 87_000, 95.0, 120_000),
        (24100.0, 75.0, 133_000, 150.0, 52_000),
    )
    return {
        "status": "success",
        "underlying": "NIFTY",
        "underlying_ltp": 24012.5,
        "expiry_date": "30DEC26",
        "atm_strike": 24000.0,
        "chain": [
            {
                "strike": strike,
                "ce": leg("CE", strike, ce_ltp, ce_oi, greeks),
                "pe": leg("PE", strike, pe_ltp, pe_oi, greeks),
            }
            for strike, ce_ltp, ce_oi, pe_ltp, pe_oi in ladder
        ],
    }


class TestTheOptionChain:
    @pytest.mark.parametrize("greeks", [False, True])
    def test_both_sides_of_the_service_s_chain_are_read_whole(self, greeks: bool) -> None:
        fields = LEG_FIELDS + (GREEK_FIELDS if greeks else ())

        table = read_table(option_chain(greeks))

        assert table is not None
        assert [column.key for column in table.columns] == [
            "strike",
            *(f"ce_{field}" for field in fields),
            *(f"pe_{field}" for field in fields),
        ]
        assert table.hidden == ()
        assert table.values("pe_tick_size") == [0.05, 0.05, 0.05]

    @pytest.mark.parametrize("greeks", [False, True])
    def test_puts_open_interest_is_ranked_by_strike(self, greeks: bool) -> None:
        drawn = choose("ranking", [named(option_chain(greeks))], {"value": "pe_oi"})

        assert drawn.view == "rank_bars"
        assert drawn.spec["chart"]["labels"] == ["24000", "23900", "24100"]
        assert drawn.spec["chart"]["values"] == [120_000, 98_000, 52_000]
        assert drawn.spec["chart"]["value_label"] == "PE OI"


class TestColumnsPastTheCap:
    WIDE = {
        "data": [
            {"symbol": name, **{f"m{i:02}": float(i + row) for i in range(60)}}
            for row, name in enumerate(("SBIN", "TCS", "INFY"))
        ]
    }

    def test_columns_past_the_cap_are_named_not_dropped_silently(self) -> None:
        table = read_table(self.WIDE)

        assert table is not None
        assert len(table.columns) == data_table.MAX_COLUMNS
        assert len(table.hidden) == 61 - data_table.MAX_COLUMNS
        spec = choose("table", [Named("r1", table)]).spec
        assert spec["table"]["hidden"].startswith(f"{61 - data_table.MAX_COLUMNS} more columns")
        assert "M47, M48" in spec["table"]["hidden"] and spec["table"]["hidden"].endswith(
            "and 1 more"
        )
        assert "more columns" in data_text.as_text(spec)

    def test_a_column_a_view_names_is_read_past_the_cap(self) -> None:
        table = read_table(self.WIDE, keep=("m59",))

        assert table is not None and table.index("m59") is not None
        drawn = choose("ranking", [Named("r1", table)], {"value": "m59"})
        assert drawn.view == "rank_bars" and drawn.spec["chart"]["values"] == [61.0, 60.0, 59.0]


class TestTheFigureALineIsDrawnFrom:
    def test_an_exchange_history_s_closing_price_is_the_line(self) -> None:
        rows = [
            {
                "CH_TIMESTAMP": f"2026-09-0{day}",
                "CH_OPENING_PRICE": 1500.0 + day,
                "CH_TRADE_HIGH_PRICE": 1520.0 + day,
                "CH_TRADE_LOW_PRICE": 1490.0 + day,
                "CH_PREVIOUS_CLS_PRICE": 1505.0 + day,
                "CH_CLOSING_PRICE": 1510.0 + day,
                "CH_TOT_TRADED_QTY": 1000 * day,
            }
            for day in (1, 2, 3)
        ]

        chart = choose("series", [named({"data": rows})]).spec["chart"]

        assert [line["key"] for line in chart["series"]] == ["CH_CLOSING_PRICE"]
        assert chart["series"][0]["values"] == [1511.0, 1512.0, 1513.0]


class TestNotesOfEachResult:
    WIDE = {"data": [{"symbol": "SBIN", **{f"w{i:02}": float(i) for i in range(57)}}]}
    NARROW = {"data": [{"availablecash": 245310.75}]}

    def test_a_wide_result_beside_a_narrow_one_keeps_its_note_named_by_result(self) -> None:
        spec = choose("table", [named(self.WIDE, "wide"), named(self.NARROW, "funds")]).spec

        text = data_text.as_text(spec)
        markdown = data_text.as_markdown(spec)

        hidden = f"wide: {58 - data_table.MAX_COLUMNS} more columns are not shown: W47"
        assert hidden in text and hidden in markdown.replace("\\", "")
        assert "funds:" not in text

    def test_a_cut_result_beside_another_says_which_one_was_cut(self) -> None:
        cut = named({"data": [{"symbol": "SBIN", "ltp": 812.5}]}, "quotes")
        cut = Named(cut.name, replace(cut.table, cut="the read left 3 results out"))

        spec = choose("table", [cut, named(self.NARROW, "funds")]).spec

        assert "quotes: The read left 3 results out." in data_text.as_text(spec).splitlines()


class TestFiguresPastTheCap:
    def test_a_wide_result_with_one_figure_in_view_still_has_several(self) -> None:
        rows = [
            {
                "symbol": name,
                **{f"t{i:02}": f"note {i}" for i in range(46)},
                **{f"m{i:02}": float(i + row) for i in range(6)},
            }
            for row, name in enumerate(("SBIN", "TCS", "INFY", "WIPRO", "ITC"))
        ]

        table = read_table({"data": rows})

        assert table is not None and [c.key for c in table.numbers()] == ["m00"]
        assert detect([Named("r1", table)]) == (
            "table",
            "it has several figures and none was named to show",
        )


def parts(count: int, key: str = "value") -> list[dict[str, Any]]:
    """Parts of a whole in the order a result lists them, none in size order."""
    return [{"name": f"P{i}", key: float((i * 7) % 11 + 1)} for i in range(count)]


def days(key: str, values: list[float], start: str = "2026-12-01") -> dict[str, Any]:
    first = data_table.time_value(start) or 0.0
    return {"data": [{"date": first + i * DAY, key: value} for i, value in enumerate(values)]}


IST_NOON = 1_797_489_000.0
HOUR = 3600.0


def weeks(key: str, values: list[float], start: str = "2026-11-23") -> dict[str, Any]:
    first = data_table.time_value(start) or 0.0
    return {"data": [{"date": first + i * 7 * DAY, key: value} for i, value in enumerate(values)]}


def five_minutes(last: float, count: int = 6) -> dict[str, Any]:
    """Five-minute closes whose last bar starts at ``last``."""
    return {
        "data": [
            {"timestamp": last - (count - 1 - i) * 300, "close": 800.0 + i} for i in range(count)
        ]
    }


CALENDAR_WINDOW = getattr(shapes, "_session_window", None)

#: Each exchange's default hours in IST, as OpenAlgo's market calendar holds them.
CALENDAR_HOURS = {
    "NSE": (9.25, 15.5),
    "BSE": (9.25, 15.5),
    "NFO": (9.25, 15.5),
    "MCX": (9.0, 23 + 55 / 60),
    "CDS": (9.0, 17.0),
    "BCD": (9.0, 17.0),
    "CRYPTO": (0.0, 24.0),
}


@dataclass
class Calendar:
    """The market calendar's answer to which window an exchange trades in on a day."""

    holidays: set[date] = field(default_factory=set)
    special: dict[tuple[date, str], tuple[float, float]] = field(default_factory=dict)

    def __call__(self, day: date, exchange: str) -> tuple[datetime, datetime] | None:
        hours = self.special.get((day, exchange))
        if hours is None and exchange != "CRYPTO":
            if day in self.holidays or day.weekday() >= 5:
                return None
        hours = hours or CALENDAR_HOURS.get(exchange)
        if hours is None:
            return None
        midnight = datetime(day.year, day.month, day.day, tzinfo=data_table.IST)
        return midnight + timedelta(hours=hours[0]), midnight + timedelta(hours=hours[1])


@pytest.fixture(autouse=True)
def calendar(monkeypatch: pytest.MonkeyPatch) -> Calendar:
    """Every test reads the default calendar, not the database's."""
    days = Calendar()
    monkeypatch.setattr(shapes, "_session_window", days, raising=False)
    return days


def on(exchange: str, payload: Any) -> Named:
    table = read_table(payload)
    assert table is not None
    return Named("r1", table, exchange=exchange)


class TestPeriodsStillInProgress:
    """IST_NOON is Thursday 17 December 2026, 12:00 IST."""

    TODAY = "2026-12-15"

    def test_an_mcx_day_runs_to_the_close_in_the_market_calendar(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(shapes, "_now", lambda: IST_NOON + 8 * HOUR)
        payload = days("volume", [10.0, 12.0, 4.0], start=self.TODAY)

        mcx = choose("series", [on("MCX", payload)]).spec["chart"]
        equity = choose("series", [on("NSE", payload)]).spec["chart"]

        assert mcx["forecast_from"] == "2026-12-17"
        assert mcx["notes"] == ["Today's session is still in progress, so it is drawn dashed."]
        assert equity["forecast_from"] is None and equity["notes"] == []

    def test_an_mcx_day_is_in_progress_to_its_winter_close(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(shapes, "_now", lambda: IST_NOON + 11.8 * HOUR)
        payload = days("volume", [10.0, 12.0, 4.0], start=self.TODAY)

        chart = choose("series", [on("MCX", payload)]).spec["chart"]

        assert chart["forecast_from"] == "2026-12-17"

    def test_an_mcx_day_after_its_close_is_whole(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(shapes, "_now", lambda: IST_NOON + 11.95 * HOUR)
        payload = days("volume", [10.0, 12.0, 4.0], start=self.TODAY)

        chart = choose("series", [on("MCX", payload)]).spec["chart"]

        assert chart["forecast_from"] is None

    @pytest.mark.parametrize(
        ("exchange", "hours", "running"),
        [("CDS", 4.0, True), ("CDS", 5.5, False), ("BCD", 4.0, True)],
    )
    def test_a_currency_day_runs_to_five(
        self, monkeypatch: pytest.MonkeyPatch, exchange: str, hours: float, running: bool
    ) -> None:
        monkeypatch.setattr(shapes, "_now", lambda: IST_NOON + hours * HOUR)
        payload = days("volume", [10.0, 12.0, 4.0], start=self.TODAY)

        chart = choose("series", [on(exchange, payload)]).spec["chart"]

        assert (chart["forecast_from"] == "2026-12-17") is running

    def test_nothing_is_in_progress_before_the_open(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(shapes, "_now", lambda: IST_NOON - 4 * HOUR)
        payload = days("volume", [10.0, 12.0, 4.0], start=self.TODAY)

        chart = choose("series", [named(payload)]).spec["chart"]

        assert chart["forecast_from"] is None and chart["notes"] == []

    def test_this_week_is_drawn_as_in_progress(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(shapes, "_now", lambda: IST_NOON)

        chart = choose("series", [named(weeks("volume", [9.0, 8.0, 7.0, 3.0]))]).spec["chart"]

        assert chart["forecast_from"] == "2026-12-14"
        assert chart["notes"] == ["This week is still in progress, so it is drawn dashed."]

    def test_a_week_is_whole_once_friday_closes(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(shapes, "_now", lambda: IST_NOON + 2 * DAY)

        chart = choose("series", [named(weeks("volume", [9.0, 8.0, 7.0, 3.0]))]).spec["chart"]

        assert chart["forecast_from"] is None and chart["notes"] == []

    def test_the_bar_still_forming_is_drawn_as_in_progress(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(shapes, "_now", lambda: IST_NOON - 3 * 60)

        chart = choose("series", [named(five_minutes(IST_NOON - 5 * 60))]).spec["chart"]

        assert chart["forecast_from"] == "2026-12-17T11:55:00+05:30"
        assert chart["notes"] == ["The last bar is still forming, so it is drawn dashed."]

    def test_a_bar_whose_time_is_up_is_whole(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(shapes, "_now", lambda: IST_NOON + 10 * 60)

        chart = choose("series", [named(five_minutes(IST_NOON - 5 * 60))]).spec["chart"]

        assert chart["forecast_from"] is None and chart["notes"] == []

    def test_a_month_is_not_in_progress_before_its_first_open(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(shapes, "_now", lambda: IST_NOON - 16 * DAY - 4 * HOUR)
        rows = {"data": [{"month": f"2026-{month:02}", "turnover": 5.0} for month in (10, 11, 12)]}

        chart = choose("series", [named(rows)]).spec["chart"]

        assert chart["forecast_from"] is None and chart["notes"] == []

    def test_a_special_session_on_a_sunday_is_in_progress(
        self, monkeypatch: pytest.MonkeyPatch, calendar: Calendar
    ) -> None:
        sunday = date(2026, 12, 20)
        calendar.special[(sunday, "NSE")] = (18.0, 19.25)
        monkeypatch.setattr(shapes, "_now", lambda: IST_NOON + 3 * DAY + 6.5 * HOUR)
        payload = days("volume", [10.0, 12.0, 4.0], start="2026-12-18")

        chart = choose("series", [on("NSE", payload)]).spec["chart"]

        assert chart["forecast_from"] == "2026-12-20"

    def test_a_week_whose_friday_is_a_holiday_is_whole_after_thursday_s_close(
        self, monkeypatch: pytest.MonkeyPatch, calendar: Calendar
    ) -> None:
        calendar.holidays.add(date(2026, 12, 18))
        monkeypatch.setattr(shapes, "_now", lambda: IST_NOON + 4 * HOUR)

        chart = choose("series", [named(weeks("volume", [9.0, 8.0, 7.0, 3.0]))]).spec["chart"]

        assert chart["forecast_from"] is None and chart["notes"] == []

    def test_a_month_whose_last_weekday_is_a_holiday_is_whole_after_the_day_before(
        self, monkeypatch: pytest.MonkeyPatch, calendar: Calendar
    ) -> None:
        calendar.holidays.add(date(2026, 12, 31))
        monkeypatch.setattr(shapes, "_now", lambda: IST_NOON + 13 * DAY + 4 * HOUR)
        rows = {"data": [{"month": f"2026-{month:02}", "turnover": 5.0} for month in (10, 11, 12)]}

        chart = choose("series", [named(rows)]).spec["chart"]

        assert chart["forecast_from"] is None and chart["notes"] == []

    def test_a_broker_s_monthly_bars_on_each_first_trading_day_are_months(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(shapes, "_now", lambda: IST_NOON)
        rows = [{"date": day, "volume": 5.0} for day in ("2026-10-01", "2026-11-02", "2026-12-01")]

        chart = choose("series", [named(rows)]).spec["chart"]

        assert chart["labels"] == ["2026-10", "2026-11", "2026-12"]
        assert chart["forecast_from"] == "2026-12"
        assert chart["notes"] == ["Dec 2026 to date, so it is drawn dashed."]

    def test_two_days_a_week_apart_are_days_not_weeks(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(shapes, "_now", lambda: IST_NOON)
        rows = [{"date": "2026-12-10", "volume": 5.0}, {"date": "2026-12-17", "volume": 2.0}]

        chart = choose("series", [named(rows)]).spec["chart"]

        assert chart["forecast_from"] == "2026-12-17"
        assert chart["notes"] == ["Today's session is still in progress, so it is drawn dashed."]

    def test_sessions_come_from_openalgo_s_market_calendar(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        asked: list[tuple[date, str]] = []

        def window(day: date, exchange: str) -> dict[str, Any]:
            asked.append((day, exchange))
            midnight = datetime(day.year, day.month, day.day, tzinfo=data_table.IST).timestamp()
            return {
                "start_ms": (midnight + 9 * HOUR) * 1000,
                "end_ms": (midnight + 20 * HOUR) * 1000,
            }

        monkeypatch.setattr("database.market_calendar_db.get_effective_session_window", window)
        monkeypatch.setattr(shapes, "_session_window", CALENDAR_WINDOW)
        monkeypatch.setattr(shapes, "_now", lambda: IST_NOON + 6 * HOUR)
        payload = days("volume", [10.0, 12.0, 4.0], start=self.TODAY)

        chart = choose("series", [on("NSE_INDEX", payload)]).spec["chart"]

        assert chart["forecast_from"] == "2026-12-17"
        assert set(asked) == {(date(2026, 12, 17), "NSE")}

    def test_small_multiples_carry_no_dashed_period(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(shapes, "_now", lambda: IST_NOON)
        first = data_table.time_value(self.TODAY) or 0.0
        rows = {
            "data": [
                {
                    "date": first + day * DAY,
                    **{f"sector{i}_close": 100.0 + i + day for i in range(10)},
                }
                for day in range(3)
            ]
        }

        drawn = choose("series", [named(rows)])

        assert drawn.view == "small_multiples"
        assert drawn.spec["chart"]["forecast_from"] is None
        assert drawn.spec["chart"]["notes"] == []


class TestTheLibrarysCompositionRules:
    def test_eight_parts_are_kept_in_the_order_they_were_read(self) -> None:
        rows = parts(8)

        chart = choose("composition", [named(rows)]).spec["chart"]

        assert chart["labels"] == [row["name"] for row in rows]
        assert chart["values"] == [row["value"] for row in rows]

    def test_more_than_eight_parts_pass_whole_for_the_library_to_fold(self) -> None:
        rows = parts(12)

        drawn = choose("composition", [named(rows)])

        chart = drawn.spec["chart"]
        assert drawn.view == "donut"
        assert chart["labels"] == [row["name"] for row in rows]
        assert "Other" not in chart["labels"]
        assert chart["total"] == sum(row["value"] for row in rows)

    def test_a_part_below_zero_is_left_for_the_library_to_name_not_turned_into_a_table(
        self,
    ) -> None:
        rows = [
            {"segment": "Equity", "value": 60.0},
            {"segment": "Hedge", "value": -5.0},
            {"segment": "Cash", "value": 40.0},
        ]

        drawn = choose("composition", [named(rows)])

        assert (drawn.view, drawn.reason) == ("donut", None)
        chart = drawn.spec["chart"]
        assert chart["labels"] == ["Equity", "Hedge", "Cash"]
        assert chart["values"] == [60.0, -5.0, 40.0]
        assert chart["total"] == 100.0
        assert chart["notes"] == []

    def test_shares_off_100_are_drawn_as_given_with_a_note(self) -> None:
        rows = [
            {"category": "Promoters", "share_pct": 50.0},
            {"category": "FII", "share_pct": 30.0},
            {"category": "Public", "share_pct": 17.0},
        ]

        drawn = choose("composition", [named(rows)])

        assert drawn.view == "donut" and drawn.reason is None
        assert drawn.spec["chart"]["values"] == [50.0, 30.0, 17.0]
        assert drawn.spec["chart"]["notes"] == ["The shares add up to 97.00 percent, not 100."]

    def test_amounts_are_parts_of_a_whole_only_when_asked(self) -> None:
        rows = [
            {"sector": "Banks", "value": 420000.0},
            {"sector": "IT", "value": 310000.0},
            {"sector": "Energy", "value": 90000.0},
        ]

        assert detect([named(rows)]) == ("ranking", None)
        assert choose("composition", [named(rows)]).view == "donut"
        assert choose(AUTO, [named(rows)], hint="composition").view == "donut"


class TestTheLibrarysTimeSeriesRules:
    def test_a_volume_is_an_area(self) -> None:
        chart = choose("series", [named(days("volume", [10.0, 12.0, 9.0]))]).spec["chart"]

        assert chart["type"] == "area"

    def test_a_count_per_day_is_bars(self) -> None:
        chart = choose("series", [named(days("trades", [4.0, 7.0, 2.0]))]).spec["chart"]

        assert chart["type"] == "bar"

    def test_a_price_is_a_line(self) -> None:
        chart = choose("series", [named(days("close", [800.0, 812.5, 806.0]))]).spec["chart"]

        assert chart["type"] == "line"

    def test_shares_over_time_stack_to_percent(self) -> None:
        rows = {
            "data": [
                {"date": f"2026-0{month}-01", "fii_pct": 40.0, "dii_pct": 35.0, "public_pct": 25.0}
                for month in (1, 2, 3)
            ]
        }

        drawn = choose("composition_over_time", [named(rows)])

        assert drawn.view == "stacked_bars"
        assert drawn.spec["chart"]["stacked"] == "percent"

    def test_amounts_over_time_stack_as_they_are(self) -> None:
        rows = {
            "data": [
                {"date": f"2026-0{month}-01", "equity": 10.0, "fno": 4.0} for month in (1, 2, 3)
            ]
        }

        chart = choose("composition_over_time", [named(rows)]).spec["chart"]

        assert (chart["type"], chart["stacked"]) == ("bar", True)

    def test_today_s_session_still_in_progress_is_drawn_as_to_date(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(shapes, "_now", lambda: IST_NOON)
        payload = days("volume", [10.0, 12.0, 4.0], start="2026-12-15")

        chart = choose("series", [named(payload)]).spec["chart"]

        assert chart["forecast_from"] == "2026-12-17"
        assert chart["notes"] == ["Today's session is still in progress, so it is drawn dashed."]

    def test_a_finished_day_is_drawn_whole(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(shapes, "_now", lambda: IST_NOON + 6 * 3600)
        payload = days("volume", [10.0, 12.0, 4.0], start="2026-12-15")

        chart = choose("series", [named(payload)]).spec["chart"]

        assert chart["forecast_from"] is None and chart["notes"] == []

    def test_this_month_is_drawn_as_to_date(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(shapes, "_now", lambda: IST_NOON)
        rows = {"data": [{"month": f"2026-{month:02}", "turnover": 5.0} for month in (10, 11, 12)]}

        chart = choose("series", [named(rows)]).spec["chart"]

        assert chart["labels"] == ["2026-10", "2026-11", "2026-12"]
        assert chart["forecast_from"] == "2026-12"
        assert chart["notes"] == ["Dec 2026 to date, so it is drawn dashed."]

    def test_up_to_eight_series_share_one_chart(self) -> None:
        sources = [named(candles([1.0, 2.0]), f"S{i}") for i in range(6)]

        drawn = choose("series", sources)

        assert drawn.view == "lines" and len(drawn.spec["chart"]["series"]) == 6

    def test_more_than_eight_series_of_one_measure_are_small_multiples(self) -> None:
        rows = {
            "data": [
                {
                    "date": f"2026-12-0{day}",
                    **{f"sector{i}_close": 100.0 + i + day for i in range(10)},
                }
                for day in (1, 2, 3)
            ]
        }

        drawn = choose("series", [named(rows)])

        chart = drawn.spec["chart"]
        assert drawn.view == "small_multiples"
        assert len(chart["series"]) == 10 and chart["type"] == "line"

    def test_more_than_eight_parts_over_time_are_small_multiples(self) -> None:
        rows = {
            "data": [
                {"date": f"2026-0{month}-01", **{f"part{i}": 10.0 + i for i in range(9)}}
                for month in (1, 2, 3)
            ]
        }

        drawn = choose("composition_over_time", [named(rows)])

        assert drawn.view == "small_multiples"
        assert drawn.spec["chart"]["type"] == "area"


class TestTheLibrarysRankingRules:
    ROWS = [{"symbol": f"S{i:02}", "volume": float((i * 13) % 40 + 1)} for i in range(40)]

    def test_a_ranking_passes_every_row(self) -> None:
        chart = choose("ranking", [named(self.ROWS)], {"value": "volume"}).spec["chart"]

        assert len(chart["labels"]) == 40 and chart["limit"] is None

    def test_a_top_n_passes_every_row_and_the_library_s_limit(self) -> None:
        chart = choose("ranking", [named(self.ROWS)], {"value": "volume", "limit": 5}).spec["chart"]

        assert len(chart["labels"]) == 40 and chart["limit"] == 5
        assert chart["notes"] == []

    def test_a_bottom_n_passes_the_lowest_and_says_in_which_order_they_read(self) -> None:
        chart = choose(
            "ranking", [named(self.ROWS)], {"value": "volume", "limit": 3, "sort": "asc"}
        ).spec["chart"]

        assert chart["values"] == [1.0, 2.0, 3.0] and chart["limit"] is None
        assert chart["notes"] == [
            "The 3 lowest by Volume, highest first: the arrow turns them lowest first."
        ]

    def test_values_across_categories_are_plain_bars_in_their_order(self) -> None:
        rows = [{"sector": "Banks", "pe": 14.2}, {"sector": "IT", "pe": 27.9}]

        drawn = choose("values", [named(rows)])

        assert (drawn.shape, drawn.view) == ("values", "bars")
        assert drawn.spec["chart"]["labels"] == ["Banks", "IT"]
        assert drawn.spec["chart"]["values"] == [14.2, 27.9]


class TestDatesTheLibraryReads:
    def test_monthly_labels_are_year_and_month(self) -> None:
        seconds = [data_table.time_value(f"2025-{month}-01") or 0.0 for month in ("10", "11")]

        assert data_table.axis_labels(seconds) == ["2025-10", "2025-11"]

    def test_daily_labels_are_iso_dates(self) -> None:
        seconds = [data_table.time_value(day) or 0.0 for day in ("2026-12-07", "2026-12-08")]

        assert data_table.axis_labels(seconds) == ["2026-12-07", "2026-12-08"]

    def test_intraday_labels_are_iso_moments_in_ist(self) -> None:
        first = data_table.time_value("2026-12-17 09:15") or 0.0

        labels = data_table.axis_labels([first, first + 300])

        assert labels == ["2026-12-17T09:15:00+05:30", "2026-12-17T09:20:00+05:30"]

    def test_a_chart_s_axis_reads_iso_and_its_text_reads_as_before(self) -> None:
        rows = {"data": [{"month": f"Nov {year}", "close": 5.0 + year} for year in (2024, 2025)]}

        spec = choose("series", [named(rows)]).spec

        assert spec["chart"]["labels"] == ["2024-11", "2025-11"]
        assert "Nov 2025" in data_text.as_text(spec)


class TestMoneyCarriesItsCurrency:
    ROWS = [{"symbol": "SBIN", "pnl": 120.0}, {"symbol": "TCS", "pnl": 80.0}]

    def test_an_indian_read_s_money_is_in_rupees(self) -> None:
        source = Named("r1", named(self.ROWS).table, currency="INR")

        drawn = choose("ranking", [source])

        assert drawn.spec["chart"]["currency"] == "INR"
        assert drawn.spec["table"]["columns"][1]["currency"] == "INR"

    def test_money_of_an_unknown_currency_carries_none(self) -> None:
        drawn = choose("ranking", [named(self.ROWS)])

        assert drawn.spec["chart"]["currency"] is None
        assert "currency" not in drawn.spec["table"]["columns"][1]

    def test_results_in_different_currencies_carry_none(self) -> None:
        rupees = Named("a", named(self.ROWS).table, currency="INR")
        other = [{"symbol": "AAPL", "pnl": 40.0}, {"symbol": "MSFT", "pnl": 20.0}]
        dollars = Named("b", named(other).table, currency="USD")

        assert choose("ranking", [rupees, dollars]).spec["chart"]["currency"] is None

    def test_a_figure_that_is_not_money_has_no_currency(self) -> None:
        rows = [{"symbol": "SBIN", "ltp": 812.5}, {"symbol": "TCS", "ltp": 4100.0}]
        source = Named("r1", named(rows).table, currency="INR")

        assert choose("ranking", [source]).spec["chart"]["currency"] is None

    @pytest.mark.parametrize(
        ("tool", "answer", "rows", "expected"),
        [
            ("get_holdings", {"data": []}, [{"symbol": "SBIN", "pnl": 1.0}], "INR"),
            ("get_funds", {"data": []}, [{"symbol": "SBIN", "pnl": 1.0}], "INR"),
            ("scan_symbols", {"data": []}, [{"symbol": "SBIN", "pnl": 1.0}], "INR"),
            ("compute_indicator", {"data": []}, [{"symbol": "SBIN", "pnl": 1.0}], "INR"),
            ("compute_indicators_batch", {"data": []}, [{"symbol": "SBIN", "pnl": 1.0}], "INR"),
            ("run_backtest", {"data": []}, [{"symbol": "SBIN", "pnl": 1.0}], "INR"),
            (
                "get_positions",
                {"data": []},
                [{"symbol": "BTCUSD", "exchange": "CRYPTO", "pnl": 1.0}],
                None,
            ),
            (
                "get_history",
                {"exchange": "CRYPTO", "data": []},
                [{"timestamp": 1765000000, "close": 91000.0}],
                None,
            ),
            ("call_mcp_tool", {"rows": []}, [{"symbol": "AAPL", "pnl": 1.0}], None),
            ("web_fetch", {"data": []}, [{"symbol": "AAPL", "pnl": 1.0}], None),
            ("top_movers", {"data": []}, [{"symbol": "AAPL", "pnl": 1.0}], None),
            ("call_mcp_tool", {"currency": "usd"}, [{"symbol": "AAPL", "pnl": 1.0}], "USD"),
            ("web_fetch", {}, [{"symbol": "AAPL", "pnl": 1.0, "currency": "EUR"}], "EUR"),
            ("get_holdings", {"currency": "rupees"}, [{"symbol": "SBIN", "pnl": 1.0}], None),
        ],
    )
    def test_a_read_s_currency_is_what_it_states_else_rupees_for_a_broker_read(
        self, tool: str, answer: Any, rows: Any, expected: str | None
    ) -> None:
        table = read_table(rows)
        assert table is not None

        assert data_table.currency_of(table, answer, tool) == expected

    def test_a_read_asked_of_the_crypto_exchange_has_no_currency(self) -> None:
        table = read_table([{"timestamp": 1765000000, "close": 91000.0}])
        assert table is not None

        assert (
            data_table.currency_of(table, {"data": []}, "get_history", {"exchange": "crypto"})
            is None
        )
