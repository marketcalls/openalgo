"""Caches and aggregations keyed by the whole identity of what they hold (class composite-key-incomplete).

An instrument is its exchange and its token, or its exchange and its symbol;
a position is its symbol, its exchange and its product. A key that drops a
part lets two entries overwrite each other: AliceBlue's NSE equities vanished
behind CDS contracts sharing their tokens (#1774), and the P&L tracker merged
a carried NRML position with an MIS round trip on one contract (#2180).
"""

from __future__ import annotations

import ast
import dataclasses
import inspect
from collections.abc import Callable, Iterable, Mapping, Sequence
from types import ModuleType
from typing import Any

from evals.cache import symbols
from evals.cache.runner import Verdict
from evals.cache.scan import REPO, runtime_files
from evals.cache.symbols import Row
from evals.common.context import SuiteContext

#: Parameters through which a public function looks an instrument up.
LOOKUP_PARAMETERS: frozenset[str] = frozenset(
    {"symbol", "token", "brsymbol", "query", "symbol_exchange_pairs", "token_exchange_pairs"}
)
#: Containers whose keys identify a position, a trade or a holding.
POSITION_CONTAINERS: tuple[str, ...] = ("position", "trade", "holding")
EXAMPLES_PER_PATH = 5

Lookup = Callable[[Row], Any]


def _search_hits(results: Iterable[Mapping[str, Any]]) -> set[tuple[str, str]]:
    return {(str(item["exchange"]), str(item["token"])) for item in results}


def lookup_paths(tde: ModuleType) -> dict[str, tuple[Lookup, Lookup]]:
    """Every public lookup of ``database.token_db_enhanced``: how to call it for a row, and what it must answer."""
    return {
        "get_token": (lambda r: tde.get_token(r.symbol, r.exchange), lambda r: r.token),
        "get_symbol": (lambda r: tde.get_symbol(r.token, r.exchange), lambda r: r.symbol),
        "get_br_symbol": (lambda r: tde.get_br_symbol(r.symbol, r.exchange), lambda r: r.brsymbol),
        "get_oa_symbol": (lambda r: tde.get_oa_symbol(r.brsymbol, r.exchange), lambda r: r.symbol),
        "get_brexchange": (
            lambda r: tde.get_brexchange(r.symbol, r.exchange),
            lambda r: r.brexchange,
        ),
        "get_symbol_info": (
            lambda r: _identity(tde.get_symbol_info(r.symbol, r.exchange)),
            lambda r: r.identity,
        ),
        "get_tokens_bulk": (
            lambda r: tde.get_tokens_bulk([(r.symbol, r.exchange)])[0],
            lambda r: r.token,
        ),
        "get_symbols_bulk": (
            lambda r: tde.get_symbols_bulk([(r.token, r.exchange)])[0],
            lambda r: r.symbol,
        ),
        "search_symbols": (
            lambda r: r.identity in _search_hits(tde.search_symbols(r.symbol)),
            lambda r: True,
        ),
        "search_symbols(exchange)": (
            lambda r: r.identity in _search_hits(tde.search_symbols(r.symbol, r.exchange)),
            lambda r: True,
        ),
        "fno_search_symbols": (
            lambda r: _fno_found(tde, r),
            lambda r: True,
        ),
        "get_token_dbquery": (
            lambda r: tde.get_token_dbquery(r.symbol, r.exchange),
            lambda r: r.token,
        ),
        "get_symbol_dbquery": (
            lambda r: tde.get_symbol_dbquery(r.token, r.exchange),
            lambda r: r.symbol,
        ),
        "get_br_symbol_dbquery": (
            lambda r: tde.get_br_symbol_dbquery(r.symbol, r.exchange),
            lambda r: r.brsymbol,
        ),
        "get_oa_symbol_dbquery": (
            lambda r: tde.get_oa_symbol_dbquery(r.brsymbol, r.exchange),
            lambda r: r.symbol,
        ),
        "get_brexchange_dbquery": (
            lambda r: tde.get_brexchange_dbquery(r.symbol, r.exchange),
            lambda r: r.brexchange,
        ),
        "get_symbol_info_dbquery": (
            lambda r: _identity(tde.get_symbol_info_dbquery(r.symbol, r.exchange)),
            lambda r: r.identity,
        ),
    }


def _identity(info: Any) -> tuple[str, str] | None:
    return None if info is None else (str(info.exchange), str(info.token))


def _fno_found(tde: ModuleType, row: Row) -> bool:
    from utils.constants import FNO_EXCHANGES

    if row.exchange not in FNO_EXCHANGES:
        return True
    return row.identity in _search_hits(
        tde.fno_search_symbols(query=row.symbol, exchange=row.exchange)
    )


def public_lookups(owner: Any, module_name: str) -> dict[str, inspect.Signature]:
    """Public functions (or methods) of ``owner`` defined in ``module_name`` that take an instrument."""
    found = {}
    for name, member in inspect.getmembers(owner, inspect.isfunction):
        if name.startswith("_") or getattr(member, "__module__", "") != module_name:
            continue
        signature = inspect.signature(member)
        if LOOKUP_PARAMETERS & set(signature.parameters):
            found[name] = signature
    return found


def token_only(signatures: Mapping[str, inspect.Signature]) -> list[str]:
    """Lookups that take a token without its exchange: they can answer for one row of a shared token only."""
    return sorted(
        name
        for name, signature in signatures.items()
        if "token" in signature.parameters and "exchange" not in signature.parameters
    )


def unreachable(
    rows: Sequence[Row], paths: Mapping[str, tuple[Lookup, Lookup]]
) -> dict[str, list[str]]:
    """For each lookup path, the rows it does not answer for, as readable examples."""
    lost: dict[str, list[str]] = {}
    for name, (call, expected) in paths.items():
        for row in rows:
            got, want = call(row), expected(row)
            if got != want:
                lost.setdefault(name, []).append(
                    f"{row.exchange} {row.symbol} token {row.token}: got {got!r}, want {want!r}"
                )
    return lost


def _summarise(lost: Mapping[str, list[str]], mode: str, verdict: Verdict) -> dict[str, Any]:
    for name, examples in lost.items():
        verdict.miss(f"{mode}: {name} misses {len(examples)} rows, such as {examples[0]}")
    return {name: examples[:EXAMPLES_PER_PATH] for name, examples in lost.items()}


def every_row_reachable(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """Every row of a master contract with shared tokens is found by every lookup, from the cache and from the database."""
    from database import token_db_enhanced as tde

    verdict = Verdict()
    paths = lookup_paths(tde)
    listed = public_lookups(tde, tde.__name__)
    exempt = set(case.get("exempt", {}))
    for name in sorted(set(listed) - set(paths) - exempt):
        verdict.miss(
            f"{name} looks instruments up and no row has been run through it: add it to lookup_paths"
        )
    fixtures = {
        "collisions": symbols.collisions(),
        "generated": symbols.generated(int(case["per_exchange"]), int(case["seed"])),
    }
    payload: dict[str, Any] = {}
    try:
        for label, rows in fixtures.items():
            symbols.store(rows)
            payload[f"{label}/cache"] = _summarise(
                unreachable(rows, paths), f"{label} from the cache", verdict
            )
            first = tde.search_symbols(str(case["search"]["query"]))
            want = tuple(case["search"]["first"])
            if label == "collisions":
                got = (first[0]["exchange"], first[0]["token"]) if first else None
                verdict.expect(
                    got == want,
                    f"search_symbols({case['search']['query']!r}) leads with {got}, want {want}",
                )
            sample = rows[:: max(1, len(rows) // int(case["fallback_sample"]))]
            with symbols.past_the_reset():
                payload[f"{label}/database"] = _summarise(
                    unreachable(sample, paths),
                    f"{label} from the database after the reset",
                    verdict,
                )
        verdict.measure("rows_checked", sum(len(rows) for rows in fixtures.values()), "rows")
        verdict.measure("paths_checked", len(paths), "paths")
    finally:
        symbols.unload()
    verdict.payload = payload
    verdict.evidence = (
        f"{len(paths)} lookup paths over {sum(len(r) for r in fixtures.values())} rows"
    )
    return verdict


def per_instrument_indexes(snapshot: Any, symbol_data: type) -> dict[str, dict[Any, Any]]:
    """Every field of the symbol snapshot that maps a key to one instrument's row."""
    found = {}
    for item in dataclasses.fields(snapshot):
        value = getattr(snapshot, item.name)
        if (
            isinstance(value, dict)
            and value
            and all(isinstance(v, symbol_data) for v in value.values())
        ):
            found[item.name] = value
    return found


def load_invariant(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """After a load every per-instrument index holds one entry per row read, and none is keyed by a token alone."""
    from database import token_db_enhanced as tde

    verdict = Verdict()
    rows = symbols.collisions()
    verdict.expect(
        len(rows) == int(case["rows"]),
        f"the fixture has {len(rows)} rows, the case says {case['rows']}",
    )
    try:
        symbols.store(rows)
        cache = tde.get_cache()
        indexes = per_instrument_indexes(cache._snap, tde.SymbolData)
        sizes = {name: len(index) for name, index in indexes.items()}
        for name, size in sizes.items():
            verdict.expect(
                size == len(rows), f"index {name} holds {size} entries for {len(rows)} rows read"
            )
            if any(isinstance(key, str) for key in indexes[name]):
                verdict.miss(f"index {name} is keyed by a token alone")
        verdict.expect(
            cache.stats.total_symbols == len(rows),
            f"the cache reports {cache.stats.total_symbols} symbols for {len(rows)} rows",
        )
        lookups = {
            **public_lookups(tde, tde.__name__),
            **{
                f"BrokerSymbolCache.{n}": s
                for n, s in public_lookups(tde.BrokerSymbolCache, tde.__name__).items()
            },
        }
        for name in token_only(lookups):
            verdict.miss(f"{name} looks a row up by its token alone")
        verdict.measure("entries_lost", len(rows) - min(sizes.values(), default=0), "rows")
        verdict.payload = {
            "rows": len(rows),
            "index_sizes": sizes,
            "token_only": token_only(lookups),
        }
        verdict.evidence = f"index sizes {sizes} for {len(rows)} rows"
    finally:
        symbols.unload()
    return verdict


def _words(node: ast.AST) -> set[str]:
    found = set()
    for item in ast.walk(node):
        if isinstance(item, ast.Name):
            found.add(item.id.lower())
        elif isinstance(item, ast.Attribute):
            found.add(item.attr.lower())
        elif isinstance(item, ast.Constant) and isinstance(item.value, str):
            found.add(item.value.lower())
    return found


def _mentions(words: set[str], part: str) -> bool:
    return any(part in word for word in words)


def _keyed_uses(function: ast.AST) -> Iterable[tuple[ast.expr, ast.expr]]:
    """(container, key) for every subscript and every get/setdefault/pop in a function."""
    for node in ast.walk(function):
        if isinstance(node, ast.Subscript):
            yield node.value, node.slice
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in ("get", "setdefault", "pop")
            and node.args
        ):
            yield node.func.value, node.args[0]


def position_keys_without_product(path: str, tree: ast.Module) -> list[str]:
    """Position, trade and holding containers keyed by symbol and exchange but not product, in one module."""
    found = []
    for function in ast.walk(tree):
        if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        bound = {
            target.id: node.value
            for node in ast.walk(function)
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.JoinedStr | ast.Tuple)
            for target in node.targets
            if isinstance(target, ast.Name)
        }
        for container, key in _keyed_uses(function):
            if isinstance(key, ast.Name) and key.id in bound:
                key = bound[key.id]
            if not isinstance(key, ast.JoinedStr | ast.Tuple):
                continue
            words = _words(key)
            if not (_mentions(words, "symbol") and _mentions(words, "exchange")) or _mentions(
                words, "product"
            ):
                continue
            holder = ast.unparse(container).lower()
            if any(part in holder for part in POSITION_CONTAINERS):
                found.append(
                    f"{path}:{key.lineno} {function.name}: {ast.unparse(container)}[{ast.unparse(key)}]"
                )
    return sorted(set(found))


def position_keys_carry_product(ctx: SuiteContext, case: Mapping[str, Any]) -> Verdict:
    """No position, trade or holding is keyed by symbol and exchange without its product, anywhere in the platform."""
    verdict = Verdict()
    found: list[str] = []
    files = runtime_files(REPO)
    for path in files:
        text = path.read_text(encoding="utf-8", errors="replace")
        if "exchange" not in text:
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        found.extend(position_keys_without_product(path.relative_to(REPO).as_posix(), tree))
    for site in found:
        verdict.miss(f"keyed without product: {site}")
    verdict.measure("keys_without_product", len(found), "sites")
    verdict.measure("files_scanned", len(files), "files")
    verdict.payload = {"sites": found}
    verdict.evidence = (
        "; ".join(found) or f"{len(files)} files, every position key carries its product"
    )
    return verdict
