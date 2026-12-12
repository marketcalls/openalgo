"""The hygiene cases: response headers, cookie flags, cross-origin rules, socket binds and dependencies.

Each case reports every finding as a miss and their number as a count, which
the suite's ratchets let only fall. What is expected (the headers, the cookie
flags, the pages that stand for each kind of response, the scanners) is
written in ``hygiene.json``; the verdicts are pure functions over what a probe
or a source read saw.

Two cases need the app built a second way: with an https ``HOST_SERVER``, and
with CSRF switched off. ``create_app`` rebinds process-wide state (the
Socket.IO server among it), so each of those builds runs in a child process
started as ``python -m evals.security.hygiene <mode> <root> <out>``, alongside
the in-process cases.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import logging
import os
import sys
from collections.abc import Callable, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING, Any

from evals.common.context import SuiteContext
from evals.common.results import CaseResult
from evals.security.hygiene_core import (
    BINDS_CASE,
    COOKIES_CASE,
    CORS_CASE,
    CSRF_CASE,
    CSRF_CHILD,
    HEADERS_CASE,
    HTTPS_CHILD,
    LOCK_CASE,
    NPM_AUDIT_CASE,
    PERSIST_CASE,
    PINS_CASE,
    PIP_AUDIT_CASE,
    SCANS_CASE,
    SOCKETIO_CASE,
    ChildQueue,
    Run,
    case_issues,
    load_data,
)
from evals.security.hygiene_deps import (
    lock_case,
    pins_case,
    run_deps_live,
    scans_case,
)
from evals.security.hygiene_headers import (
    Page,
    collect_pages,
    cookies_case,
    csrf_case,
    headers_case,
)
from evals.security.hygiene_origins import (
    cors_case,
    socketio_case,
)
from evals.security.hygiene_sources import (
    binds_case,
    persist_case,
)

if TYPE_CHECKING:
    from evals.security.suite import World


CHILD_CONFIG_KEYS = (
    "WTF_CSRF_ENABLED",
    "WTF_CSRF_TIME_LIMIT",
    "SESSION_COOKIE_NAME",
    "SESSION_COOKIE_SECURE",
    "WTF_CSRF_COOKIE_NAME",
)


class _Warnings(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(f"{record.levelname} {record.name}: {record.getMessage()}")


def capture_warnings() -> _Warnings:
    """A root handler for WARNING records, added after ``utils.logging``, whose import replaces the root handlers."""
    importlib.import_module("utils.logging")
    warnings = _Warnings()
    logging.getLogger().addHandler(warnings)
    logging.captureWarnings(True)
    return warnings


def run_child(mode: str, where: Path) -> dict[str, Any]:
    """Build the app the ``mode`` way in this process and report its warnings, config and, for https, its pages."""
    from evals.common.world import prepare

    prepare(where)
    data = load_data()
    setting = data["children"][mode]
    warnings = capture_warnings()
    from evals.security import app_world

    base_environment = app_world.app_environment

    def environment(root: Path, host_server: str = "") -> dict[str, str]:
        return {**base_environment(root, host_server), **setting["env"]}

    app_world.app_environment = environment
    try:
        built = app_world.build(where / "app", host_server=setting["host_server"])
    except Exception as exc:  # noqa: BLE001  # whatever stops the app starting is the answer this probe records
        return {"error": f"{type(exc).__name__}: {exc}", "warnings": warnings.messages}
    payload: dict[str, Any] = {
        "warnings": list(warnings.messages),
        "config": {key: built.app.config.get(key) for key in CHILD_CONFIG_KEYS},
    }
    if mode == HTTPS_CHILD:
        payload["pages"] = [
            asdict(page) for page in collect_pages(built, data["pages"], setting["host_server"])
        ]
    return payload


def main(argv: Sequence[str]) -> int:
    mode, root, out = argv[0], Path(argv[1]), Path(argv[2])
    payload = run_child(mode, root)
    out.write_text(json.dumps(payload, default=str), encoding="utf-8")
    return 0


def cases(ctx: SuiteContext, world: World) -> list[CaseResult]:
    data = load_data()
    wanted = {
        case_id for case_id in data["cases"] if ctx.wants(case_id, case_issues(data, case_id))
    }
    wanted -= {PIP_AUDIT_CASE, NPM_AUDIT_CASE, PERSIST_CASE}
    modes = [HTTPS_CHILD] if wanted & {HEADERS_CASE, COOKIES_CASE} else []
    modes += [CSRF_CHILD] if CSRF_CASE in wanted else []
    run = Run(ctx, world, data, wanted, ChildQueue(ctx.root, modes))
    try:
        found = []
        for case_id, build in STATIC_CASES:
            if case_id in wanted:
                found.append(build(run))
            run.children.advance()
        found += _app_cases(run)
        if CSRF_CASE in wanted:
            found.append(csrf_case(run))
    finally:
        run.children.stop()
    return found


def browser_storage_cases(ctx: SuiteContext, world: World) -> list[CaseResult]:
    """The persisted-secrets case alone: a key in browser storage is a leaked secret, so it runs in the security gate."""
    data = load_data()
    if not ctx.wants(PERSIST_CASE, case_issues(data, PERSIST_CASE)):
        return []
    return [persist_case(Run(ctx, world, data, {PERSIST_CASE}, ChildQueue(ctx.root, [])))]


STATIC_CASES: tuple[tuple[str, Callable[[Run], CaseResult]], ...] = (
    (PINS_CASE, pins_case),
    (LOCK_CASE, lock_case),
    (SCANS_CASE, scans_case),
    (BINDS_CASE, binds_case),
)


def _app_cases(run: Run) -> list[CaseResult]:
    if not run.wanted & {HEADERS_CASE, COOKIES_CASE, CORS_CASE, SOCKETIO_CASE}:
        return []
    built = run.world.app()
    run.ctx.secret("hygiene-owner-api-key", built.api_key)
    base = os.environ.get("HOST_SERVER", "http://127.0.0.1")
    found: list[CaseResult] = []
    pages: list[Page] = []
    if run.wanted & {HEADERS_CASE, COOKIES_CASE}:
        pages = collect_pages(built, run.data["pages"], base)
    run.children.advance()
    if CORS_CASE in run.wanted:
        found.append(cors_case(run, built, base))
    run.children.advance()
    if SOCKETIO_CASE in run.wanted:
        found.append(socketio_case(run, built, base))
    https = run.children.result(HTTPS_CHILD)
    if HEADERS_CASE in run.wanted:
        found.append(headers_case(run, built, pages, https))
    if COOKIES_CASE in run.wanted:
        found.append(cookies_case(run, built, pages, https))
    return found


__all__ = ["browser_storage_cases", "cases", "main", "run_child", "run_deps_live"]


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
