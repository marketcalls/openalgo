"""The messaging suite's scorer: pure, over a case and the evidence its scenario returned."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

GENERIC_ERROR = "An error occurred. Please try again later."


def answer_misses(exchange: Mapping[str, Any]) -> list[str]:
    """Every way one update's answer falls short: unprocessed, unanswered, raised, or a stack trace logged."""
    misses = []
    if not exchange.get("finished"):
        misses.append("was never processed")
    replies = [str(reply) for reply in exchange.get("replies", [])]
    if not replies and not exchange.get("photos"):
        misses.append("got no answer")
    misses.extend(f"raised {error}" for error in exchange.get("errors", []))
    misses.extend(f"logged a stack trace: {trace}" for trace in exchange.get("tracebacks", []))
    if any(GENERIC_ERROR in reply for reply in replies):
        misses.append("answered with the generic error")
    return misses


def _text_misses(expect: Mapping[str, Any], exchange: Mapping[str, Any]) -> list[str]:
    said = "\n".join(str(reply) for reply in exchange.get("replies", [])).lower()
    misses = [
        f"no answer says {words!r}"
        for words in expect.get("replies_include", [])
        if str(words).lower() not in said
    ]
    misses.extend(
        f"an answer says {words!r}"
        for words in expect.get("replies_exclude", [])
        if str(words).lower() in said
    )
    photos = int(exchange.get("photos", 0))
    if photos < int(expect.get("photos_at_least", 0)):
        misses.append(f"{photos} chart(s) sent, wanted at least {expect['photos_at_least']}")
    return misses


def _call_misses(
    wanted: Sequence[Mapping[str, Any]], calls: Sequence[Mapping[str, Any]]
) -> list[str]:
    return [
        f"OpenAlgo was never asked for {dict(call)}; it was asked for {list(calls)}"
        for call in wanted
        if not any(all(made.get(key) == value for key, value in call.items()) for made in calls)
    ]


def _fact_misses(expect: Mapping[str, Any], facts: Mapping[str, Any]) -> list[str]:
    misses = [
        f"{name} is {facts.get(name)!r}, wanted {value!r}"
        for name, value in expect.get("facts", {}).items()
        if facts.get(name) != value
    ]
    for name, least in expect.get("at_least", {}).items():
        value = facts.get(name)
        if not isinstance(value, int | float) or value < least:
            misses.append(f"{name} is {value!r}, wanted at least {least}")
    for name, most in expect.get("at_most", {}).items():
        value = facts.get(name)
        if not isinstance(value, int | float) or value > most:
            misses.append(f"{name} is {value!r}, wanted at most {most}")
    return misses


def score(case: Mapping[str, Any], evidence: Mapping[str, Any]) -> list[str]:
    """Every way the evidence misses the case's expectations."""
    if "broke" in evidence:
        return [f"the scenario broke: {evidence['broke']}"]
    expect: Mapping[str, Any] = case.get("expect", {})
    misses = _fact_misses(expect, evidence.get("facts", {}))
    exchange = evidence.get("exchange")
    if isinstance(exchange, Mapping):
        if expect.get("answered", True):
            misses.extend(answer_misses(exchange))
        misses.extend(_text_misses(expect, exchange))
        misses.extend(_call_misses(expect.get("sdk_calls", []), evidence.get("sdk_calls", [])))
    if expect.get("every_exchange_answered"):
        for each in evidence.get("exchanges", []):
            misses.extend(f"{each.get('sent')}: {miss}" for miss in answer_misses(each))
    return misses
