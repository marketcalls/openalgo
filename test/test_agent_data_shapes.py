"""What a stored result can be drawn as: the table it reads as, the shape it fits, the view."""

from __future__ import annotations

from typing import Any

import pytest

from services.agent import data_shapes as shapes
from services.agent.data_shapes import AUTO, Named, choose, detect, read_table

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
        assert shapes._time_value(stamp) == 1765949043.0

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
        rows = [{"symbol": f"S{i}", "ltp": float(i)} for i in range(shapes.MAX_ROWS + 7)]

        table = read_table(rows)

        assert table is not None
        assert len(table.rows) == shapes.MAX_ROWS and table.dropped == 7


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

        assert (found, why) == (
            "table",
            "Timestamp repeats a time or misses one, so its rows are entries, not points on a line",
        )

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

    def test_parts_of_a_whole_are_a_donut_and_shares_off_100_are_a_table(self) -> None:
        drawn = choose("composition", [named(HOLDERS)])
        off = choose("composition", [named({"data": HOLDERS["data"][:3]})])

        assert drawn.view == "donut" and drawn.spec["chart"]["values"] == [50.3, 22.1, 16.9, 10.7]
        assert off.view == "table"
        assert (
            off.reason
            == "it does not fit parts of a whole: the shares add up to 89.30 percent, not 100"
        )

    def test_more_parts_than_slices_fold_into_other(self) -> None:
        rows = [{"name": f"P{i}", "value": float(20 - i)} for i in range(15)]

        chart = choose("composition", [named(rows)]).spec["chart"]

        assert len(chart["labels"]) == shapes.MAX_PARTS + 1 and chart["labels"][-1] == "Other"
        assert chart["values"][-1] == sum(float(20 - i) for i in range(shapes.MAX_PARTS, 15))
        assert chart["total"] == sum(float(20 - i) for i in range(15))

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

    def test_six_series_are_more_than_lines_take(self) -> None:
        sources = [named(candles([1.0, 2.0]), f"S{i}") for i in range(6)]

        drawn = choose("series", sources)

        assert drawn.view == "table"
        assert "one to five series, and this has 6" in (drawn.reason or "")

    def test_parts_over_time_are_stacked_bars_and_six_parts_are_a_table(self) -> None:
        def rows(parts: int) -> dict[str, Any]:
            return {
                "data": [
                    {"date": f"2026-0{month}-01", **{f"part{i}": 10.0 + i for i in range(parts)}}
                    for month in (1, 2, 3)
                ]
            }

        drawn = choose("composition_over_time", [named(rows(3))])
        crowded = choose("composition_over_time", [named(rows(6))])

        assert drawn.view == "stacked_bars"
        assert [part["values"] for part in drawn.spec["chart"]["series"]] == [
            [10.0, 10.0, 10.0],
            [11.0, 11.0, 11.0],
            [12.0, 12.0, 12.0],
        ]
        assert crowded.view == "table"
        assert "two to 5 figures for each time, and this has 6" in (crowded.reason or "")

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

        text = shapes.as_markdown(spec, "By | price")

        assert text.splitlines()[:5] == [
            "**By \\| price**",
            "",
            "| Symbol | LTP | Change % |",
            "|---|---|---|",
            "| SBIN | 812.5 | 2.4 |",
        ]
        assert "| TCS | 4,100 | -1.1 |" in text

    def test_a_table_view_says_why_and_counts_what_it_left_out(self) -> None:
        rows = [{"symbol": f"S{i}", "note": "a\nb"} for i in range(shapes.TEXT_ROWS + 2)]
        spec = {**choose("ranking", [named(rows)]).spec, "reason": "it holds no figure"}

        text = shapes.as_markdown(spec)

        assert "| S0 | a b |" in text
        assert text.endswith("and 2 more rows\n\nShown as a table: it holds no figure.")

    def test_only_data_views_among_a_turn_s_frames_are_tabled(self) -> None:
        view = {"kind": "data_view", "title": "T", "spec": choose("table", [named(GAINERS)]).spec}

        tables = shapes.tables_drawn([{"kind": "candles", "spec": {}}, view, {"kind": "data_view"}])

        assert len(tables) == 1 and tables[0].startswith("**T**")
