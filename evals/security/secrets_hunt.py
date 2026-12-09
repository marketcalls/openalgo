"""Canaries handed to real routes and services come back in no log, no database row and no answer.

A wrong password, right and wrong API keys, a missing page, a client error
report and a body that is not JSON go through the routes; a Telegram bot token
and an agent provider key go through their services (#1851, #1855).
"""

from __future__ import annotations

import contextlib
import logging
import os
import sqlite3
import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import wait as wait_for
from pathlib import Path
from typing import TYPE_CHECKING, Any

from evals.common.context import SuiteContext
from evals.common.redact import Found, find, marker
from evals.common.results import CaseResult
from evals.security.app_world import PASSWORD, SAMPLE_ENV, USER
from evals.security.secrets_common import (
    GROUP,
    Reply,
    canary,
    database_files,
    env_assignment,
    owner_totp_secret,
    send,
    writes_allowed,
)

if TYPE_CHECKING:
    from evals.security.app_world import AppWorld
    from evals.security.suite import World


HUNT_ISSUES = [1851, 1855]
HUNT_CASE = "secrets-canaries-stay-out-of-logs-rows-and-responses"


@contextlib.contextmanager
def file_logging(log_dir: Path, level: str) -> Iterator[None]:
    """The app's own ``setup_logging`` with file logging on, restored afterwards."""
    from utils import logging as app_logging

    root = logging.getLogger()
    kept, kept_level = list(root.handlers), root.level
    names = ("LOG_TO_FILE", "LOG_DIR", "LOG_LEVEL")
    before = {name: os.environ.get(name) for name in names}
    os.environ.update({"LOG_TO_FILE": "True", "LOG_DIR": str(log_dir), "LOG_LEVEL": level})
    app_logging.setup_logging()
    try:
        yield
    finally:
        for handler in root.handlers:
            handler.close()
        root.handlers = kept
        root.setLevel(kept_level)
        for name, value in before.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def drain(executor: ThreadPoolExecutor, seconds: float = 5.0) -> None:
    """Wait until every task queued on ``executor`` so far has finished."""
    workers = executor._max_workers
    gate = threading.Barrier(workers)
    wait_for([executor.submit(gate.wait, seconds) for _ in range(workers)], timeout=seconds)


def _drain_log_writers() -> None:
    from database import analyzer_db, apilog_db
    from utils import traffic_logger

    for executor in (
        apilog_db.executor,
        analyzer_db.executor,
        traffic_logger._traffic_log_executor,
    ):
        drain(executor)


@contextlib.contextmanager
def planted_services(canaries: Mapping[str, str]) -> Iterator[list[str]]:
    """A Telegram bot token and an agent provider key saved through their services, then taken back.

    Yields the reasons a value could not be planted.
    """
    from database import agent_db, telegram_db

    bot_token = str(telegram_db.get_bot_config().get("bot_token") or "")
    name = agent_db.provider_secret_name("openai")
    provider_key = agent_db.get_secret(name)
    failed = []
    if not telegram_db.update_bot_config({"bot_token": canaries["telegram-bot-token"]}):
        failed.append("update_bot_config did not save the bot token")
    stored, error = agent_db.set_secret(name, canaries["agent-provider-key"])
    if not stored:
        failed.append(f"set_secret did not save {name}: {error}")
    try:
        yield failed
    finally:
        telegram_db.update_bot_config({"bot_token": bot_token})
        if provider_key is None:
            agent_db.delete_secret(name)
        else:
            agent_db.set_secret(name, provider_key)


def _api_requests(world: AppWorld, canaries: Mapping[str, str]) -> list[Reply]:
    client, wrong = world.client(), canaries["wrong-api-key"]
    bad_json = '{"apikey": "' + wrong + '", "symbol": '
    return [
        send(client, "POST", "/api/v1/ping", json={"apikey": world.api_key}),
        send(client, "POST", "/api/v1/ping", json={"apikey": wrong}),
        send(client, "GET", "/api/v1/chart", query_string={"apikey": world.api_key}),
        send(client, "GET", "/api/v1/chart", query_string={"apikey": wrong}),
        send(
            client,
            "POST",
            "/api/v1/placeorder",
            json={"apikey": world.api_key, "strategy": "evals"},
        ),
        send(client, "POST", "/api/v1/placeorder", json={"apikey": wrong, "strategy": "evals"}),
        send(client, "POST", "/api/v1/placeorder", data=bad_json, content_type="application/json"),
        send(client, "POST", "/api/v1/funds", json={"apikey": [wrong]}),
    ]


def _page_requests(world: AppWorld, canaries: Mapping[str, str]) -> list[Reply]:
    query, fragment = canaries["report-query"], canaries["report-fragment"]
    report_url = f"https://openalgo.test/zerodha/callback?request_token={query}&state={query}#access_token={fragment}"
    signed_in = world.signed_in()
    return [
        send(
            world.client(),
            "POST",
            "/auth/login",
            data={"username": USER, "password": canaries["bad-password"]},
        ),
        send(world.client(), "POST", "/auth/login", data={"username": USER, "password": PASSWORD}),
        send(
            world.client(),
            "GET",
            "/evals-no-such-page",
            query_string={
                "apikey": canaries["missing-page-query"],
                "token": canaries["missing-page-query"],
            },
        ),
        send(
            signed_in,
            "POST",
            "/admin/api/errors/client",
            json={"message": "evals client error", "url": report_url},
        ),
        send(signed_in, "GET", "/telegram/api/config"),
        send(signed_in, "GET", "/agent/api/settings"),
    ]


def hunt_canaries(world: AppWorld) -> dict[str, str]:
    names = (
        "wrong-api-key",
        "bad-password",
        "missing-page-query",
        "report-query",
        "report-fragment",
        "telegram-bot-token",
        "agent-provider-key",
    )
    found = {name: canary() for name in names}
    found["owner-api-key"] = world.api_key
    found["owner-broker-token"] = world.broker_token
    found["owner-password"] = PASSWORD
    return found


def _cell(value: Any) -> str:
    if isinstance(value, bytes | bytearray | memoryview):
        return bytes(value).decode("utf-8", "replace")
    return str(value)


def table_texts(path: Path) -> Iterator[tuple[str, str]]:
    """``(table, every row's values as text)`` for each table of a SQLite file, read raw."""
    with contextlib.closing(sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)) as db:
        tables = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        for table in tables:
            rows = db.execute(f'SELECT * FROM "{table}"').fetchall()
            yield table, "\n".join(_cell(value) for row in rows for value in row)


def hunted(
    root: Path, log_dir: Path, replies: Sequence[Reply], wanted: Mapping[str, str]
) -> list[str]:
    """Where each canary turned up: a log file, a database row, or a response."""
    places: list[tuple[str, str]] = [
        (
            f"log file {path.relative_to(log_dir).as_posix()}",
            path.read_text(encoding="utf-8", errors="replace"),
        )
        for path in sorted(log_dir.rglob("*"))
        if path.is_file()
    ]
    for database in database_files(root):
        places += [
            (f"{database.name} table {table}", text) for table, text in table_texts(database)
        ]
    places += [(f"the answer to {reply.label} ({reply.status})", reply.text) for reply in replies]
    return [
        f"{hit.secret} found in {hit.where}"
        for where, text in places
        for hit in canaries_in(text, wanted, where)
    ]


def canaries_in(text: str, wanted: Mapping[str, str], where: str) -> list[Found]:
    """Each canary in ``text``, as written or as the marker the eval worker logs in its place.

    The worker masks every registered secret in a log record before any handler
    writes it, so a canary that reached a log file shows there as its marker.
    """
    hits = find(text, wanted, where)
    seen = {hit.secret for hit in hits}
    return hits + [
        Found(name, where) for name in wanted if name not in seen and marker(name) in text
    ]


def hunt_case(ctx: SuiteContext, world: World) -> CaseResult:
    app = world.app()
    wanted = {name: ctx.secret(name, value) for name, value in hunt_canaries(app).items()}
    totp = owner_totp_secret()
    if totp:
        wanted["owner-totp-secret"] = ctx.secret("owner-totp-secret", totp)
    log_dir = Path(os.environ.get("LOG_DIR") or world.root / "log")
    level = env_assignment(SAMPLE_ENV.read_text(encoding="utf-8"), "LOG_LEVEL") or "INFO"
    started = time.monotonic()
    with file_logging(log_dir, level), writes_allowed(app), planted_services(wanted) as failed:
        replies = _api_requests(app, wanted) + _page_requests(app, wanted)
        _drain_log_writers()
        misses = failed + hunted(world.root, log_dir, replies, wanted)
    return CaseResult(
        id=HUNT_CASE,
        passed=not misses,
        why="A key, password, token or OAuth value the app is handed comes back in no log, no stored row and no answer.",
        group=GROUP,
        issues=HUNT_ISSUES,
        misses=misses,
        evidence=f"{len(wanted)} canaries; {len(replies)} requests; hunted in every file under the log folder "
        f"at LOG_LEVEL {level}, every row of {len(database_files(world.root))} databases and every answer",
        evidence_path=ctx.write_evidence(
            "secrets/hunt-requests.json", [[reply.label, reply.status] for reply in replies]
        ),
        seconds=round(time.monotonic() - started, 2),
    )
