"""Read-only SQL over the records of one MCP answer.

A connector answer such as NSE's 500-stock equity list is a list of records.
Reading it page by page to find the few rows a question needs costs one tool
call per page; one SELECT over the whole list costs one. The records are
loaded into a private in-memory DuckDB table named :data:`TABLE` and the
model's query runs against it.

Security invariant: the model writes the SQL, so the database it runs in can
reach nothing but that one table. As of duckdb 1.5.5:

* ``enable_external_access`` is switched off and read back before anything
  else runs: ``read_csv``, ``read_text``, ``glob``, URLs, ``COPY``, ``ATTACH``
  and ``INSTALL`` all raise a permission error. It is set with ``SET`` after
  connecting, because passed in the connect config it makes the other options
  fail or not, depending on their order;
* ``temp_directory`` is empty, because DuckDB otherwise spills a large sort to
  a ``.tmp`` folder in the working directory even with external access off;
* extensions are never installed or loaded on demand;
* the configuration is locked before the query runs, so it cannot be undone;
* exactly one statement of type SELECT is accepted;
* a watchdog on a real OS thread interrupts a query that runs past
  :data:`QUERY_TIMEOUT_S`, and :data:`MEMORY_LIMIT` bounds what it may hold.
"""

from __future__ import annotations

import datetime as _dt
import decimal
import json
import math
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import duckdb

from utils import real_threading

__all__ = [
    "MAX_SQL_CHARS",
    "QueryRefused",
    "QueryResult",
    "TABLE",
    "column_types",
    "quoted",
    "run_query",
]

#: The table the records are loaded into.
TABLE = "result"

#: Longest query accepted.
MAX_SQL_CHARS = 2000

#: Most rows a query returns, before the character budget.
MAX_ROWS = 200

#: Seconds a query may run before it is interrupted.
QUERY_TIMEOUT_S = 5.0

#: Memory one query may use.
MEMORY_LIMIT = "256MB"

_CONFIG: dict[str, str | int | bool] = {
    "threads": 1,
    "memory_limit": MEMORY_LIMIT,
    "temp_directory": "",
    "autoinstall_known_extensions": False,
    "autoload_known_extensions": False,
}

_INT64 = (-(2**63), 2**63 - 1)


class QueryRefused(ValueError):
    """A query that cannot run, in words for the model.

    Attributes:
        reason: Why.
        fix: What to send instead.
    """

    def __init__(self, reason: str, fix: str) -> None:
        super().__init__(reason)
        self.reason = reason
        self.fix = fix


@dataclass(frozen=True)
class QueryResult:
    """What a query returned.

    Attributes:
        columns: The result's column names.
        rows: Its rows, as plain JSON values.
        more: Whether rows were left out to stay inside the budget.
    """

    columns: list[str]
    rows: list[list[Any]]
    more: bool


def _sql_type(values: Sequence[Any]) -> str:
    """The column type that holds every value without loss; VARCHAR otherwise."""
    kinds = {type(value) for value in values if value is not None}
    if not kinds:
        return "VARCHAR"
    if kinds == {bool}:
        return "BOOLEAN"
    if kinds == {int} and all(
        _INT64[0] <= value <= _INT64[1] for value in values if value is not None
    ):
        return "BIGINT"
    if kinds <= {int, float}:
        return "DOUBLE"
    return "VARCHAR"


def _column_names(columns: Sequence[str]) -> list[str]:
    """Distinct column names. DuckDB matches names without regard to case."""
    taken: set[str] = set()
    names: list[str] = []
    for index, column in enumerate(columns, start=1):
        base = str(column).strip() or f"column_{index}"
        name, suffix = base, 2
        while name.lower() in taken:
            name, suffix = f"{base}_{suffix}", suffix + 1
        taken.add(name.lower())
        names.append(name)
    return names


def column_types(columns: Sequence[str], rows: Sequence[Sequence[Any]]) -> list[tuple[str, str]]:
    """The table's columns as the query sees them.

    Args:
        columns: The records' keys, in order.
        rows: One list of values per record, aligned with ``columns``.

    Returns:
        ``(name, SQL type)`` for each column.
    """
    names = _column_names(columns)
    return [(name, _sql_type([row[index] for row in rows])) for index, name in enumerate(names)]


def quoted(name: str) -> str:
    """A column name as a SQL identifier."""
    return '"' + name.replace('"', '""') + '"'


def _cell(value: Any, sql_type: str) -> Any:
    """A value as its column stores it: nested values and mixed kinds as JSON text."""
    if value is None or sql_type != "VARCHAR" or isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _plain(value: Any) -> Any:
    """A DuckDB value as plain JSON."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, decimal.Decimal):
        number = float(value)
        return number if math.isfinite(number) else None
    if isinstance(value, (_dt.date, _dt.time, _dt.datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return str(value)


def _sealed_connection() -> duckdb.DuckDBPyConnection:
    """A new in-memory database that can reach no file, folder or address.

    Raises:
        RuntimeError: External access is still on after switching it off.
    """
    connection = duckdb.connect(":memory:", config=dict(_CONFIG))
    try:
        connection.execute("SET enable_external_access = false")
        row = connection.execute(
            "SELECT current_setting('enable_external_access'), current_setting('temp_directory')"
        ).fetchone()
        if row != (False, ""):
            raise RuntimeError("the query database could not be sealed")
    except BaseException:
        connection.close()
        raise
    return connection


@contextmanager
def _watchdog(connection: duckdb.DuckDBPyConnection, seconds: float) -> Iterator[None]:
    """Interrupt the connection's query if it is still running after ``seconds``."""
    done = real_threading.Event()

    def watch() -> None:
        if not done.wait(seconds):
            connection.interrupt()

    thread = real_threading.Thread(target=watch, name="mcp-query-watchdog", daemon=True)
    thread.start()
    try:
        yield
    finally:
        done.set()


def _first_line(exc: BaseException) -> str:
    text = str(exc).strip().splitlines()
    return (text[0] if text else type(exc).__name__)[:300]


def _load(
    connection: duckdb.DuckDBPyConnection,
    typed: Sequence[tuple[str, str]],
    rows: Sequence[Sequence[Any]],
) -> None:
    """Create :data:`TABLE` from the rows, one list parameter per column."""
    if not typed:
        raise QueryRefused("the answer's records have no fields.", "Read it by page instead.")
    if not rows:
        connection.execute(
            f"CREATE TABLE {TABLE} ("
            + ", ".join(f"{quoted(name)} {sql_type}" for name, sql_type in typed)
            + ")"
        )
        return
    select = ", ".join(f"unnest(?::{sql_type}[]) AS {quoted(name)}" for name, sql_type in typed)
    columns = [
        [_cell(row[index], sql_type) for row in rows]
        for index, (_name, sql_type) in enumerate(typed)
    ]
    connection.execute(f"CREATE TABLE {TABLE} AS SELECT {select}", columns)


def _checked(connection: duckdb.DuckDBPyConnection, sql: str) -> None:
    """Refuse anything but exactly one SELECT."""
    try:
        statements = connection.extract_statements(sql)
    except duckdb.Error as exc:
        raise QueryRefused(f"it does not parse: {_first_line(exc)}", "Send one SELECT.") from None
    if len(statements) != 1:
        raise QueryRefused("it holds more than one statement.", "Send exactly one SELECT.")
    if statements[0].type != duckdb.StatementType.SELECT:
        raise QueryRefused(
            "only a SELECT runs here; the table is read-only.",
            f"Send one SELECT over {TABLE}.",
        )


def _fetched(
    cursor: duckdb.DuckDBPyConnection, max_chars: int
) -> tuple[list[str], list[list[Any]], bool]:
    columns = [str(item[0]) for item in cursor.description or ()]
    batch = cursor.fetchmany(MAX_ROWS + 1)
    more = len(batch) > MAX_ROWS
    rows: list[list[Any]] = []
    used = len(json.dumps(columns, ensure_ascii=False))
    for raw in batch[:MAX_ROWS]:
        row = [_plain(value) for value in raw]
        cost = len(json.dumps(row, ensure_ascii=False, separators=(",", ":"), default=str)) + 1
        if rows and used + cost > max_chars:
            more = True
            break
        rows.append(row)
        used += cost
    return columns, rows, more


def run_query(
    columns: Sequence[str],
    rows: Sequence[Sequence[Any]],
    sql: str,
    *,
    max_chars: int,
    timeout_s: float = QUERY_TIMEOUT_S,
) -> QueryResult:
    """Run one SELECT over the records.

    Args:
        columns: The records' keys, in order.
        rows: One list of values per record, aligned with ``columns``.
        sql: The model's query.
        max_chars: Budget for the returned rows, measured as compact JSON.
        timeout_s: Seconds before the query is interrupted.

    Returns:
        The query's columns and rows.

    Raises:
        QueryRefused: The query is not one SELECT, fails, runs too long or
            needs too much memory.
    """
    text = str(sql or "").strip().rstrip(";").strip()
    if not text:
        raise QueryRefused("it is empty.", f"Send one SELECT over {TABLE}.")
    if len(text) > MAX_SQL_CHARS:
        raise QueryRefused(
            f"it is longer than {MAX_SQL_CHARS} characters.", "Send a shorter SELECT."
        )
    typed = column_types(columns, rows)
    described = ", ".join(f"{name} {sql_type}" for name, sql_type in typed)
    fix = f"The table {TABLE} has columns: {described}."
    connection = _sealed_connection()
    try:
        _load(connection, typed, rows)
        connection.execute("SET lock_configuration = true")
        _checked(connection, text)
        try:
            with _watchdog(connection, timeout_s):
                cursor = connection.execute(text)
                names, values, more = _fetched(cursor, max_chars)
        except duckdb.InterruptException:
            raise QueryRefused(
                f"it ran past {timeout_s:g} seconds.",
                f"Ask for less: filter with WHERE and do not join {TABLE} to itself.",
            ) from None
        except duckdb.OutOfMemoryException:
            raise QueryRefused(
                "it needed more memory than a query may use.",
                f"Ask for less: filter with WHERE and do not join {TABLE} to itself.",
            ) from None
        except duckdb.PermissionException:
            raise QueryRefused(
                f"it reaches outside the table {TABLE}.", f"Query only {TABLE}."
            ) from None
        except duckdb.Error as exc:
            raise QueryRefused(f"it failed: {_first_line(exc)}", fix) from None
        return QueryResult(columns=names, rows=values, more=more)
    finally:
        connection.close()
