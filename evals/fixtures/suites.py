"""Suite entry points for the framework's own tests: ``evals.fixtures.suites:<name>``.

They live in the ``evals`` package rather than under ``test/``, because the
worker imports an entry by its module name, and on a Python that ships its
own ``test`` package ``test.<module>`` names the standard library's.
"""

from __future__ import annotations

from evals.common.context import SuiteContext
from evals.common.results import SuiteResult


def raising_suite(ctx: SuiteContext) -> SuiteResult:
    raise RuntimeError("the fixture broke")
