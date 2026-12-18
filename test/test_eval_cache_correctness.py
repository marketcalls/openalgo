"""The cache-correctness and cache-performance checks can fail, and their fixtures say what they claim."""

from __future__ import annotations

import ast
import dataclasses
import inspect
from collections import Counter

from evals.cache import composite_keys, performance, quotes, symbols
from evals.cache.symbols import Row


class TestFixtures:
    def test_the_collision_fixture_shares_six_tokens_over_twelve_rows(self):
        rows = symbols.collisions()
        assert len(rows) == 12
        assert len({row.token for row in rows}) == 6
        assert len({row.identity for row in rows}) == 12
        assert {row.exchange for row in rows} == {
            "NSE",
            "BSE",
            "NFO",
            "BFO",
            "CDS",
            "MCX",
            "NSE_INDEX",
            "BSE_INDEX",
        }

    def test_every_nse_row_comes_before_the_row_that_shares_its_token(self):
        rows = symbols.collisions()
        first_seen: dict[str, str] = {}
        for row in rows:
            first_seen.setdefault(row.token, row.exchange)
        assert (
            first_seen["2885"] == "NSE"
            and first_seen["1594"] == "NSE"
            and first_seen["11536"] == "NSE"
        )

    def test_generated_rows_are_unique_within_an_exchange_and_collide_across(self):
        rows = symbols.generated(200, 7)
        assert rows == symbols.generated(200, 7)
        assert len(rows) == 200 * len(symbols.EXCHANGES)
        for field in ("symbol", "brsymbol", "token"):
            pairs = Counter((row.exchange, getattr(row, field)) for row in rows)
            assert max(pairs.values()) == 1, field
        tokens = Counter(row.token for row in rows)
        assert sum(1 for count in tokens.values() if count > 1) > 100


def _rows() -> tuple[Row, ...]:
    return symbols.collisions()


class TestReachability:
    def test_a_lookup_keyed_by_token_alone_loses_every_row_hidden_behind_a_later_twin(self):
        rows = _rows()
        by_token = {row.token: row for row in rows}
        paths = {"get_symbol": (lambda r: by_token[r.token].symbol, lambda r: r.symbol)}
        lost = composite_keys.unreachable(rows, paths)
        assert len(lost["get_symbol"]) == 6
        assert (
            lost["get_symbol"][0]
            == "NSE RELIANCE token 2885: got 'USDINR29DEC2685CE', want 'RELIANCE'"
        )

    def test_a_lookup_keyed_by_exchange_and_token_loses_nothing(self):
        rows = _rows()
        index = {row.identity: row for row in rows}
        paths = {"get_symbol": (lambda r: index[r.identity].symbol, lambda r: r.symbol)}
        assert composite_keys.unreachable(rows, paths) == {}

    def test_a_token_only_signature_is_named(self):
        def by_token(token: str) -> None: ...

        def by_pair(token: str, exchange: str) -> None: ...

        def search(query: str) -> None: ...

        signatures = {f.__name__: inspect.signature(f) for f in (by_token, by_pair, search)}
        assert composite_keys.token_only(signatures) == ["by_token"]


@dataclasses.dataclass(frozen=True)
class _Snapshot:
    symbols: dict
    by_pair: dict
    counts: dict
    empty: dict


class TestLoadInvariant:
    def test_only_maps_of_one_instrument_each_count_as_indexes(self):
        row = _rows()[0]
        snapshot = _Snapshot(
            symbols={row.token: row}, by_pair={row.identity: row}, counts={"NSE": 1}, empty={}
        )
        indexes = composite_keys.per_instrument_indexes(snapshot, Row)
        assert sorted(indexes) == ["by_pair", "symbols"]


def _scan(source: str) -> list[str]:
    return composite_keys.position_keys_without_product("m.py", ast.parse(source))


class TestPositionKeys:
    def test_positions_keyed_by_symbol_and_exchange_are_found(self):
        source = (
            "def f(positions, trades):\n"
            "    current_positions = {}\n"
            "    for pos in positions:\n"
            "        current_positions[f\"{pos['symbol']}_{pos['exchange']}\"] = pos\n"
            "    symbol_trades = {}\n"
            "    for t in trades:\n"
            "        key = (t['symbol'], t['exchange'])\n"
            "        symbol_trades.setdefault(key, []).append(t)\n"
        )
        assert len(_scan(source)) == 2

    def test_a_key_with_its_product_passes(self):
        source = (
            "def f(positions):\n"
            "    open_positions = {}\n"
            "    for pos in positions:\n"
            "        open_positions[(pos['symbol'], pos['exchange'], pos['product'])] = pos\n"
        )
        assert _scan(source) == []

    def test_a_quote_keyed_by_symbol_and_exchange_passes(self):
        source = (
            "def f(positions, quotes):\n"
            "    ltp_map = {}\n"
            "    for pos in positions:\n"
            "        ltp_map[f\"{pos['exchange']}:{pos['symbol']}\"] = quotes[0]\n"
        )
        assert _scan(source) == []


class TestQuotes:
    def test_a_depth_tick_carries_levels_and_a_quote_tick_carries_ohlc(self):
        depth = quotes.tick("SBIN", "NSE", 3, 150.0)
        assert depth["data"]["ltp"] == 150.0 and depth["data"]["depth"]["buy"][0]["price"] == 149.95
        assert quotes.tick("SBIN", "NSE", 2, 150.0)["data"]["open"] == 148.0
        assert "timestamp" not in quotes.tick("SBIN", "NSE", 1, 150.0)["data"]

    def test_the_service_clock_moves_time_only(self):
        clock = quotes.ServiceClock(10.0)
        assert clock.time() == 10.0
        assert clock.monotonic() > 0


class TestTiming:
    def test_one_sample_per_batch(self):
        calls: list[int] = []
        samples = performance.per_op_us(calls.append, 100, 20)
        assert len(samples) == 5 and calls == list(range(100))
        assert all(sample >= 0 for sample in samples)
