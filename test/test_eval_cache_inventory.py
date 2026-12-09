"""The cache inventory's scan and checks, over small synthetic sources."""

from __future__ import annotations

import ast
import math
import textwrap
from pathlib import Path

import pytest

from evals.cache import inventory, scan


def _write(root: Path, relative: str, source: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(source), encoding="utf-8")
    return path


def _found(root: Path, *paths: Path) -> dict[str, scan.FoundCache]:
    return {item.id: item for item in scan.scan(root, list(paths))}


def _cache_entry(found_id: str, **fields: object) -> inventory.Entry:
    raw = {
        "id": found_id,
        "role": "cache",
        "owner": "test",
        "holds": "derived",
        "ttl_s": None,
        "maxsize": None,
        "lock": None,
        "invalidated_by": [],
        "crosses_processes": False,
        **fields,
    }
    return inventory.Entry(found_id, "cache", raw)


def _pair(root: Path, path: Path, name: str, **fields: object) -> inventory.Classified:
    found = _found(root, path)[f"{path.relative_to(root).as_posix()}:{name}"]
    return inventory.Classified(found, _cache_entry(found.id, **fields))


def test_module_level_ttlcache_is_found_with_its_bound(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "pkg/quotes.py",
        """
        from cachetools import TTLCache

        PRICE_TTL = 60
        prices = TTLCache(maxsize=128, ttl=PRICE_TTL)
        positional = TTLCache(256, 30)
        """,
    )

    found = _found(tmp_path, path)

    prices = found["pkg/quotes.py:prices"]
    assert (prices.scope, prices.kind) == ("module", "TTLCache")
    assert (prices.maxsize_value, prices.ttl_value) == (128.0, 60.0)
    assert (
        found["pkg/quotes.py:positional"].maxsize_value,
        found["pkg/quotes.py:positional"].ttl_value,
    ) == (256.0, 30.0)


def test_a_cache_class_constructor_is_read_against_its_defaults(tmp_path: Path) -> None:
    guard = _write(
        tmp_path,
        "utils/guard.py",
        """
        BOOK_TTL = 1.0

        class BookCache:
            def __init__(self, ttl=BOOK_TTL, maxsize=64):
                self._cache = {}
        """,
    )
    orders = _write(
        tmp_path,
        "broker/orders.py",
        """
        from utils.guard import BookCache

        _book = BookCache()
        _wide = BookCache(5, 512)
        """,
    )

    found = _found(tmp_path, guard, orders)

    assert (
        found["broker/orders.py:_book"].ttl_value,
        found["broker/orders.py:_book"].maxsize_value,
    ) == (1.0, 64.0)
    assert (
        found["broker/orders.py:_wide"].ttl_value,
        found["broker/orders.py:_wide"].maxsize_value,
    ) == (5.0, 512.0)


def test_evaluate_follows_constants_arithmetic_and_environment_defaults() -> None:
    module = ast.parse(
        textwrap.dedent(
            """
            import os
            BASE = 60
            FROM_ENV = int(os.getenv("CACHE_TTL", "300"))
            NESTED = float(os.environ.get("OTHER_TTL", BASE * 10))
            """
        )
    )
    constants = scan._module_constants(module)

    def value(expression: str) -> float | None:
        return scan.evaluate(ast.parse(expression, mode="eval").body, constants)

    assert value("BASE * 2 + 1") == 121.0
    assert value("FROM_ENV") == 300.0
    assert value("NESTED") == 600.0
    assert value("max(16, BASE)") == 60.0
    assert value("float('inf')") == math.inf
    assert value("UNKNOWN") is None
    assert value("os.getenv('NO_DEFAULT')") is None


def test_an_unclassified_cache_and_a_stale_entry_are_reported(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "pkg/store.py",
        """
        from cachetools import TTLCache

        kept = TTLCache(maxsize=8, ttl=5)
        added = TTLCache(maxsize=8, ttl=5)
        """,
    )
    found = scan.scan(tmp_path, [path])
    entries = [
        _cache_entry("pkg/store.py:kept"),
        _cache_entry("pkg/store.py:removed"),
        _cache_entry("pkg/*.py:gone_everywhere"),
    ]

    paired = inventory.classify(found, entries)

    assert inventory.unclassified(paired) == ["pkg/store.py:added"]
    assert inventory.stale_entries(found, entries) == [
        "pkg/store.py:removed",
        "pkg/*.py:gone_everywhere",
    ]


def test_a_glob_entry_classifies_the_same_shape_in_every_plugin(tmp_path: Path) -> None:
    paths = [
        _write(
            tmp_path,
            f"broker/{name}/api/order_api.py",
            "from cachetools import TTLCache\n_book = TTLCache(maxsize=64, ttl=1)\n",
        )
        for name in ("one", "two")
    ]
    found = scan.scan(tmp_path, paths)

    paired = inventory.classify(found, [_cache_entry("broker/*/api/order_api.py:_book")])

    assert inventory.unclassified(paired) == []
    assert {pair.entry.id for pair in paired if pair.entry} == {"broker/*/api/order_api.py:_book"}


def test_an_entry_missing_its_facts_is_reported() -> None:
    entry = inventory.Entry(
        "m.py:c", "cache", {"id": "m.py:c", "role": "cache", "holds": "secrets"}
    )
    problems = inventory.shape_problems(entry)

    assert any("states owner" in problem for problem in problems)
    assert any("'secrets' is not one of" in problem for problem in problems)
    assert inventory.shape_problems(inventory.Entry("m.py:r", "registry", {"id": "m.py:r"})) == [
        "m.py:r: a registry entry says why it is not a cache"
    ]


def test_a_stated_bound_that_differs_from_the_source_is_reported(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "pkg/c.py",
        "from cachetools import TTLCache\nc = TTLCache(maxsize=10, ttl=30)\n",
    )
    tree = inventory.SourceTree(tmp_path)

    right = _pair(tmp_path, path, "c", maxsize=10, ttl_s=30, lock="_lock")
    wrong = _pair(tmp_path, path, "c", maxsize=100, ttl_s=60, lock="intrinsic")

    assert inventory.fact_problems(right, tree) == []
    assert inventory.fact_problems(wrong, tree) == [
        "pkg/c.py:c: the inventory says maxsize 100, the source 10",
        "pkg/c.py:c: the inventory says ttl 60, the source 30",
        "pkg/c.py:c: a TTLCache has no lock of its own",
    ]


LOCKED_SOURCE = """
import threading

_lock = threading.Lock()
_cache = {}


def put(key, value):
    with _lock:
        _cache[key] = value


def size():
    return len(_cache)


def _drop_locked(key):
    _cache.pop(key, None)


def get(key):
    return _cache.get(key)
"""


def test_a_lock_that_does_not_cover_a_use_is_reported(tmp_path: Path) -> None:
    path = _write(tmp_path, "pkg/locked.py", LOCKED_SOURCE)
    tree = inventory.SourceTree(tmp_path)
    line = LOCKED_SOURCE.splitlines().index("    return _cache.get(key)") + 1

    problems = inventory.lock_problems(_pair(tmp_path, path, "_cache", lock="_lock"), tree)
    allowed = inventory.lock_problems(
        _pair(tmp_path, path, "_cache", lock="_lock", lock_free_gets="a miss is read again"),
        tree,
    )

    assert problems == [f"pkg/locked.py:_cache: used outside `with _lock` on lines [{line}]"]
    assert allowed == []


INVALIDATED_SOURCE = """
from cachetools import TTLCache

_cache = TTLCache(maxsize=10, ttl=5)
_other = {}


def clear():
    _cache.clear()


def forget():
    _other.clear()


def on_change():
    clear()


def rebinds_a_local():
    _cache = {}
    return _cache
"""


def test_a_named_invalidator_that_does_not_touch_the_cache_is_reported(tmp_path: Path) -> None:
    path = _write(tmp_path, "pkg/inv.py", INVALIDATED_SOURCE)
    tree = inventory.SourceTree(tmp_path)

    def problems(*invalidators: str) -> list[str]:
        pair = _pair(tmp_path, path, "_cache", invalidated_by=list(invalidators))
        return inventory.invalidator_problems(pair, tree)

    assert problems("pkg/inv.py:clear", "pkg/inv.py:on_change", ":module") == []
    assert problems("pkg/inv.py:forget") == [
        "pkg/inv.py:_cache: invalidator pkg/inv.py:forget does not invalidate _cache"
    ]
    assert problems("pkg/inv.py:rebinds_a_local") == [
        "pkg/inv.py:_cache: invalidator pkg/inv.py:rebinds_a_local does not invalidate _cache"
    ]
    assert problems("pkg/inv.py:missing") == [
        "pkg/inv.py:_cache: invalidator pkg/inv.py:missing does not exist"
    ]


def test_an_invalidator_reached_through_an_import_counts(tmp_path: Path) -> None:
    path = _write(tmp_path, "pkg/inv.py", INVALIDATED_SOURCE)
    _write(
        tmp_path,
        "service/writer.py",
        """
        from pkg.inv import on_change


        def save():
            on_change()


        def save_without():
            return None
        """,
    )
    tree = inventory.SourceTree(tmp_path)
    pair = _pair(
        tmp_path,
        path,
        "_cache",
        writers=["service/writer.py:save", "service/writer.py:save_without"],
    )

    assert inventory.writer_problems(pair, tree) == [
        "pkg/inv.py:_cache: writer service/writer.py:save_without does not invalidate _cache"
    ]


def test_a_writer_that_never_publishes_to_the_other_process_is_reported(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "db/auth.py",
        """
        from cachetools import TTLCache

        keys = TTLCache(maxsize=8, ttl=60)


        def publish(user):
            return user


        def drop():
            keys.clear()


        def login(user):
            drop()
            publish(user)


        def rotate(user):
            drop()
        """,
    )
    _write(
        tmp_path,
        "proxy/server.py",
        """
        from db.auth import drop


        def on_message(message):
            drop()
        """,
    )
    tree = inventory.SourceTree(tmp_path)
    pair = _pair(
        tmp_path,
        path,
        "keys",
        crosses_processes=True,
        reached_by=[{"by": "proxy/server.py:on_message", "publisher": "db/auth.py:publish"}],
        writers=["db/auth.py:login", "db/auth.py:rotate"],
    )

    assert inventory.cross_process_problems(pair, tree) == [
        "db/auth.py:keys: writer db/auth.py:rotate never publishes (db/auth.py:publish), "
        "so the other process keeps its copy"
    ]


@pytest.mark.parametrize(
    ("text", "seconds"),
    [
        ("5-minute TTL", [300.0]),
        ("Cache for 24 hours", [86400.0]),
        ("ttl 30s", [30.0]),
        ("Valid keys cached for 1hr", [3600.0]),
        ("10 hr, then 2 days", [36000.0, 172800.0]),
        ("1024 entries", []),
    ],
)
def test_durations_are_parsed_in_seconds(text: str, seconds: list[float]) -> None:
    assert inventory.durations(text) == seconds


def test_a_comment_that_states_another_ttl_is_drift(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "db/keys.py",
        """
        from cachetools import TTLCache

        # Keep broker names for 5 minutes
        broker_names = TTLCache(maxsize=16, ttl=3000)
        # 50 minutes
        right = TTLCache(maxsize=16, ttl=3000)
        """,
    )

    drifted = inventory.documented_ttl_drift(_pair(tmp_path, path, "broker_names"))
    claimed = inventory.documented_ttl_drift(
        _pair(tmp_path, path, "right", documented=[{"where": "db/keys.py", "says": "for 1hr"}])
    )

    assert drifted == ["db/keys.py:broker_names: the comment says 300 s, the TTL is 3000 s"]
    assert claimed == ["db/keys.py:right: db/keys.py says 'for 1hr', the TTL is 3000 s"]


def test_an_account_cache_no_order_clears_is_reported(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "broker/x/api/funds.py",
        "_cache = {}\n_held = {}\n",
    )
    funds = _pair(tmp_path, path, "_cache", holds="account")
    exempt = _pair(tmp_path, path, "_held", holds="account", order_invalidation_exempt="fixed")

    assert inventory.account_without_order_invalidation([funds, exempt]) == [
        "broker/x/api/funds.py:_cache"
    ]


def test_counts_of_unbounded_and_unlocked_caches(tmp_path: Path) -> None:
    path = _write(tmp_path, "pkg/m.py", "a = {}\nb = {}\nc = {}\n")
    pairs = [
        _pair(tmp_path, path, "a", maxsize=None, lock=None),
        _pair(tmp_path, path, "b", maxsize="one entry per exchange", lock="_lock"),
        _pair(tmp_path, path, "c", maxsize=8, lock="intrinsic"),
    ]

    assert inventory.unbounded(pairs) == ["pkg/m.py:a"]
    assert inventory.bounded_by_key_space(pairs) == ["pkg/m.py:b"]
    assert inventory.unlocked(pairs) == ["pkg/m.py:a"]
