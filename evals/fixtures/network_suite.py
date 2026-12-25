"""A suite that reports, as it is imported and as it runs, whether the network guard is in place."""

from __future__ import annotations

import socket

from evals.common.context import SuiteContext
from evals.common.results import SuiteResult


def _connect_in_use() -> str:
    return socket.socket.connect.__qualname__


AT_IMPORT = _connect_in_use()


def run(ctx: SuiteContext) -> SuiteResult:
    result = SuiteResult(ctx.suite, ctx.area, ctx.tier)
    result.notes.extend([f"at import: {AT_IMPORT}", f"at run: {_connect_in_use()}"])
    return result
