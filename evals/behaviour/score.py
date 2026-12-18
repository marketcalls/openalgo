"""The behaviour suite's scorer: pure, over a case and its evidence.

Besides the shared ``expect`` keys of :mod:`evals.common.agent_expect`, a case
may check what the chat app showed the trader: ``app_says`` (texts some
message must hold) and ``app_excludes`` (texts none may), over ``app_texts``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from evals.common import agent_expect

APP_KEYS = ("app_says", "app_excludes")


def _app_misses(key: str, texts: Any, evidence: Mapping[str, Any]) -> list[str]:
    shown = " ".join(str(text) for text in evidence.get("app_texts", [])).lower()
    if key == "app_says":
        return [f"no chat app message says {text!r}" for text in texts if text.lower() not in shown]
    return [f"a chat app message says {text!r}" for text in texts if text.lower() in shown]


def score(case: Mapping[str, Any], evidence: Mapping[str, Any]) -> list[str]:
    """Every way the evidence misses the case's expectations."""
    expect = dict(case.get("expect", {}))
    misses: list[str] = []
    for key in APP_KEYS:
        if key in expect:
            misses.extend(_app_misses(key, expect.pop(key), evidence))
    return agent_expect.check(expect, evidence) + misses
