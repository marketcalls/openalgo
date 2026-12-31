"""Read-only SQL over one MCP answer's records: what it answers and what it refuses."""

from __future__ import annotations

import time

import pytest

from services.agent.tools import mcp_query
from services.agent.tools.mcp_query import QueryRefused, column_types, run_query

COLUMNS = ["symbol", "lastTradedPrice", "fiftyTwoWeekHigh", "volume", "isFno"]
ROWS = [
    ["SBIN", 812.5, 812.5, 1200, True],
    ["INFY", 1500.0, 1720.0, 900, True],
    ["WELINV", 2145.0, 2145.0, 354, False],
    ["TCS", 3400.0, 4100.0, 700, True],
]
BUDGET = 9000


def query(sql: str, **kwargs) -> mcp_query.QueryResult:
    return run_query(COLUMNS, ROWS, sql, max_chars=BUDGET, **kwargs)


class TestAnswers:
    def test_a_filter_over_every_row(self):
        result = query(
            "SELECT symbol FROM result WHERE lastTradedPrice >= fiftyTwoWeekHigh ORDER BY symbol"
        )
        assert result.columns == ["symbol"]
        assert result.rows == [["SBIN"], ["WELINV"]]
        assert result.more is False

    def test_types_follow_the_values(self):
        assert column_types(COLUMNS, ROWS) == [
            ("symbol", "VARCHAR"),
            ("lastTradedPrice", "DOUBLE"),
            ("fiftyTwoWeekHigh", "DOUBLE"),
            ("volume", "BIGINT"),
            ("isFno", "BOOLEAN"),
        ]

    def test_names_that_differ_only_in_case_stay_distinct(self):
        typed = column_types(["High", "high", ""], [[1, 2, "x"]])
        assert [name for name, _type in typed] == ["High", "high_2", "column_3"]
        result = run_query(
            ["High", "high"], [[1, 2]], "SELECT high_2 FROM result", max_chars=BUDGET
        )
        assert result.rows == [[2]]

    def test_nested_and_mixed_values_are_json_text(self):
        result = run_query(
            ["symbol", "meta"],
            [["SBIN", {"sector": "Banks"}], ["INFY", 5]],
            "SELECT meta FROM result ORDER BY symbol",
            max_chars=BUDGET,
        )
        assert result.rows == [["5"], ['{"sector":"Banks"}']]

    def test_an_empty_list_is_an_empty_table(self):
        result = run_query(["symbol"], [], "SELECT count(*) AS n FROM result", max_chars=BUDGET)
        assert result.rows == [[0]]

    def test_the_rows_stay_inside_the_budget(self):
        rows = [[f"SYM{index:04d}", float(index)] for index in range(5000)]
        result = run_query(["symbol", "ltp"], rows, "SELECT * FROM result", max_chars=2000)
        assert result.more is True
        assert 0 < len(result.rows) <= mcp_query.MAX_ROWS
        assert sum(len(str(row)) for row in result.rows) < 2500

    def test_a_trailing_semicolon_is_fine(self):
        assert query("SELECT count(*) FROM result;").rows == [[4]]


class TestRefusals:
    @pytest.mark.parametrize(
        "sql",
        [
            "DELETE FROM result",
            "UPDATE result SET volume = 0",
            "CREATE TABLE x AS SELECT 1",
            "SELECT 1; SELECT 2",
            "SET threads = 8",
            "PRAGMA threads = 8",
            "INSTALL httpfs",
            "LOAD json",
            "CALL pragma_version()",
            "EXPLAIN SELECT 1",
        ],
    )
    def test_anything_but_one_select(self, sql):
        with pytest.raises(QueryRefused):
            query(sql)

    def test_a_file_cannot_be_read(self, tmp_path):
        secret = tmp_path / "secret.csv"
        secret.write_text("canary\nOPENALGO_FILE_CANARY\n", encoding="utf-8")
        path = secret.as_posix()
        for sql in (
            f"SELECT * FROM read_csv('{path}')",
            f"SELECT * FROM read_text('{path}')",
            f"SELECT * FROM '{path}'",
            f"SELECT * FROM glob('{tmp_path.as_posix()}/*')",
        ):
            with pytest.raises(QueryRefused) as caught:
                query(sql)
            assert "OPENALGO_FILE_CANARY" not in caught.value.reason + caught.value.fix

    def test_a_file_cannot_be_written(self, tmp_path):
        target = tmp_path / "out.csv"
        with pytest.raises(QueryRefused):
            query(f"COPY result TO '{target.as_posix()}'")
        with pytest.raises(QueryRefused):
            query(f"ATTACH '{(tmp_path / 'x.db').as_posix()}'")
        assert list(tmp_path.iterdir()) == []

    def test_a_url_cannot_be_read(self):
        with pytest.raises(QueryRefused):
            query("SELECT * FROM read_json_auto('http://127.0.0.1:9/x.json')")

    def test_the_configuration_cannot_be_reopened(self):
        result = query("SELECT current_setting('enable_external_access') AS on_")
        assert result.rows == [[False]]

    def test_a_runaway_query_is_interrupted(self):
        rows = [[index] for index in range(3000)]
        started = time.monotonic()
        with pytest.raises(QueryRefused) as caught:
            run_query(
                ["n"],
                rows,
                "SELECT count(*) FROM result a, result b, result c",
                max_chars=BUDGET,
                timeout_s=0.5,
            )
        assert "ran past" in caught.value.reason
        assert time.monotonic() - started < 5

    def test_a_large_sort_never_spills_to_disk(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        monkeypatch.setitem(mcp_query._CONFIG, "memory_limit", "32MB")
        try:
            run_query(
                ["n"],
                [[1]],
                "SELECT * FROM range(5000000) t(i) ORDER BY hash(i)",
                max_chars=BUDGET,
            )
        except QueryRefused:
            pass
        assert list(tmp_path.iterdir()) == []

    def test_an_unknown_column_names_the_real_ones(self):
        with pytest.raises(QueryRefused) as caught:
            query("SELECT price FROM result")
        assert "symbol VARCHAR" in caught.value.fix
        assert "fiftyTwoWeekHigh DOUBLE" in caught.value.fix

    def test_empty_and_overlong_queries(self):
        with pytest.raises(QueryRefused):
            query("   ")
        with pytest.raises(QueryRefused):
            query("SELECT " + "1 + " * mcp_query.MAX_SQL_CHARS + "1")
