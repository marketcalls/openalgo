"""The reliability suite's scorer: pure, over a case and its evidence."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from evals.common import agent_expect


def score(case: Mapping[str, Any], evidence: Mapping[str, Any]) -> list[str]:
    """Every way the evidence misses the case's expectations."""
    return agent_expect.check(case.get("expect", {}), evidence)
