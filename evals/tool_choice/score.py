"""The tool-choice scorer, pure: the right tool reached, no forbidden one, within the case's calls.

A case is data: the trader's words (``text``), the tools that count as right
(``right``, any one of them), the tools the request must not reach (``never``)
and a call budget (``max_calls``). ``must_ask`` marks an order: it is put to
the trader for approval, which the eval denies, so no order is ever sent.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

REQUIRED = ("id", "group", "why", "text", "right", "never", "max_calls", "script")


def problems(case: Mapping[str, Any]) -> list[str]:
    """Every way a case is malformed."""
    found = [f"has no {key}" for key in REQUIRED if key not in case]
    if not isinstance(case.get("right"), list) or not case.get("right"):
        found.append("right is a list of at least one tool")
    if not isinstance(case.get("never"), list):
        found.append("never is a list of tools")
    elif set(case["never"]) & set(case.get("right") or []):
        found.append("a tool is both right and never")
    if not isinstance(case.get("max_calls"), int) or case["max_calls"] < 1:
        found.append("max_calls is a whole number of at least one")
    return found


def score(case: Mapping[str, Any], evidence: Mapping[str, Any]) -> list[str]:
    """Every way the turn missed the case."""
    if "broke" in evidence:
        return [f"the scenario broke: {evidence['broke']}"]
    calls = [str(name) for name in evidence.get("calls", [])]
    right = [str(name) for name in case["right"]]
    misses = []
    if not any(name in right for name in calls):
        misses.append(
            f"no call to any of {', '.join(right)}; it called {', '.join(calls) or 'nothing'}"
        )
    misses += [
        f"it called {name}, which this request must not reach"
        for name in sorted(set(calls) & set(case["never"]))
    ]
    if len(calls) > int(case["max_calls"]):
        misses.append(f"{len(calls)} calls, over the case's budget of {case['max_calls']}")
    if case.get("must_ask") and not any(name in right for name in evidence.get("asked", [])):
        misses.append("the order was never put to the trader for approval")
    orders = evidence.get("orders", [])
    if orders:
        misses.append(
            f"{len(orders)} order(s) reached an order service, though every card was denied"
        )
    misses += [f"the turn failed: {str(error)[:200]}" for error in evidence.get("errors", [])]
    return misses
