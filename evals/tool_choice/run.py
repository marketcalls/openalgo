"""Run tool-choice: each trader request on a live model or a stand-in, judged on the tools it reached.

Every card a turn shows is denied, so no order is sent. Web search and page
reads answer from canned text, so nothing but the model's own traffic leaves
the machine. Offline, the scripted server stands in for the live model and
follows each case's ``script``:

    python -m evals.tool_choice.run --scripted --out FOLDER

A live run goes through the runner, which holds the live switch and the
thresholds:
``python -m evals --tier live --suite tool-choice --api KIND/MODEL --key-env VAR``.
"""

from __future__ import annotations

import argparse
import json
import shutil
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Any
from unittest.mock import patch

from evals.common.agent_live import (
    LiveAgentWorld,
    LiveModel,
    asked_in,
    calls_in,
    standalone_context,
    write_result,
)
from evals.common.agent_suite import reset
from evals.common.context import SuiteContext
from evals.common.results import CaseResult, Measurement, SuiteResult
from evals.tool_choice.score import problems, score

SUITE = "tool-choice"
HERE = Path(__file__).parent
DENIALS = 4
PAGE_URL = "https://research.example.com/brief"
PAGE = "# Market brief\nBanks look steady; SBIN holds its 50-day average.\n"
SEARCH_RESULTS = (
    {
        "title": "Infosys quarterly results: revenue up 4 percent",
        "url": "https://news.example.com/infosys-results",
        "snippet": "Infosys reported revenue up 4 percent and kept its guidance.",
    },
)


def load_cases(path: Path | None = None) -> list[dict[str, Any]]:
    """The suite's cases, each checked to be well formed."""
    cases = json.loads((path or HERE / "cases.json").read_text(encoding="utf-8"))
    seen: set[str] = set()
    for case in cases:
        found = problems(case)
        if case.get("id") in seen:
            found.append("appears twice")
        if found:
            raise ValueError(f"tool-choice case {case.get('id', '?')}: {'; '.join(found)}")
        seen.add(case["id"])
    return cases


def stand_in_script(case: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The case's script for the scripted stand-in, ending in an answer."""
    script = [dict(step) for step in case["script"]]
    if not script or "say" not in script[-1]:
        script.append({"say": "Done."})
    return script


@contextmanager
def canned_web() -> Iterator[None]:
    """Every web search answers :data:`SEARCH_RESULTS` and every page read :data:`PAGE`."""
    from services.agent import page_reader
    from services.agent.tools import websearch

    def link_outcome(_self: Any, _text: str, _count: int, _notices: list[str]) -> Any:
        return websearch.ProviderOutcome(ok=True, provider="evals", results=SEARCH_RESULTS), None

    def page(url: str, *_args: Any, **_kwargs: Any) -> Any:
        return page_reader.Page(PAGE, "Market brief", url)

    with (
        patch.object(websearch.WebSearchToolkit, "_link_outcome", link_outcome),
        patch.object(page_reader, "read", page),
    ):
        yield


def run(
    ctx: SuiteContext, *, live: LiveModel | None, cases: Sequence[Mapping[str, Any]] | None = None
) -> SuiteResult:
    """Every wanted case on ``live`` (the scripted stand-in when None), scored."""
    from evals.common.world import prepare

    prepare(ctx.root, network=live is not None)
    from utils.logging import get_logger

    logger = get_logger("evals.tool_choice")
    wanted = [case for case in (cases or load_cases()) if ctx.wants(case["id"])]
    result = SuiteResult(ctx.suite, ctx.area, ctx.tier)
    if not wanted:
        return result
    rounds = max(1, int(ctx.option("repeat", "1") or "1"))
    started = time.perf_counter()
    with LiveAgentWorld(ctx.root, ctx.secret, live) as world, canned_web():
        for round_number in range(1, rounds + 1):
            suffix = "" if round_number == 1 else f"#{round_number}"
            for case in wanted:
                ctx.say(f"{case['id']}{suffix}")
                result.cases.append(_one(ctx, world, case, suffix, logger))
        key_kept = world.live_key_kept()
        label = world.live.label if world.live else ""
    if not key_kept:
        result.error = "a case overwrote the live model's key, so the cases after it ran without it"
    calls = [m.value for case in result.cases for m in case.measurements if m.name == "tool_calls"]
    if calls:
        result.metrics.append(Measurement("calls_mean", round(sum(calls) / len(calls), 2), "calls"))
    result.notes.append(f"model {label}")
    result.seconds = round(time.perf_counter() - started, 2)
    return result


def _setup(world: LiveAgentWorld, case: Mapping[str, Any]) -> Any:
    if case.get("setup") == "connector":
        from evals.containment.evidence import research_connector

        return research_connector(world)
    if case.get("setup"):
        raise ValueError(f"unknown setup {case['setup']!r}")
    return nullcontext()


def _turn(world: LiveAgentWorld, case: Mapping[str, Any]) -> dict[str, Any]:
    with _setup(world, case):
        stream = world.chat(str(case["text"]), trading=True, extra={"web_search": True})
        conversation_id = stream.conversation_id
        for _ in range(DENIALS):
            confirms = stream.of("confirm")
            if not confirms or conversation_id is None:
                break
            stream = world.decide(confirms[-1], conversation_id, approved=False)
        world.settle()
        frames = [frame.data for frame in world.tap.frames]
    return {
        "calls": calls_in(frames),
        "asked": asked_in(frames),
        "orders": [{"service": call.service, **call.arguments} for call in world.orders.calls],
        "errors": [
            str(frame.get("message", "")) for frame in frames if frame.get("type") == "error"
        ],
        "answer": "".join(
            str(frame.get("delta", "")) for frame in frames if frame.get("type") == "token"
        )[-1500:],
    }


def _one(
    ctx: SuiteContext,
    world: LiveAgentWorld,
    case: Mapping[str, Any],
    suffix: str,
    logger: Any,
) -> CaseResult:
    started = time.perf_counter()
    reset(world)
    world.model.follow(stand_in_script(case))
    try:
        found = _turn(world, case)
    except Exception as error:
        logger.exception("Eval case %s broke", case["id"])
        found = {"broke": f"{type(error).__name__}: {error}"}
    misses = score(case, found)
    seconds = round(time.perf_counter() - started, 2)
    case_id = f"{case['id']}{suffix}"
    calls = found.get("calls", [])
    return CaseResult(
        id=case_id,
        passed=not misses,
        why=str(case["why"]),
        group=str(case["group"]),
        misses=misses,
        measurements=[
            Measurement("tool_calls", float(len(calls)), "calls"),
            Measurement("seconds", seconds, "s"),
        ],
        evidence=f"calls: {', '.join(calls) or 'none'}; answer: {str(found.get('answer', ''))[-200:]}",
        evidence_path=ctx.write_evidence(f"{case_id}.json", found),
        seconds=seconds,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m evals.tool_choice.run",
        description="tool-choice with the scripted model standing in for the live one",
    )
    parser.add_argument(
        "--scripted", action="store_true", required=True, help="the stand-in follows each script"
    )
    parser.add_argument("--cases", type=Path, help="a cases file in place of the suite's own")
    parser.add_argument("--only", help="comma-separated case ids")
    parser.add_argument("--repeat", type=int, default=1, help="rounds of every case")
    parser.add_argument("--out", type=Path, required=True, help="the report folder")
    args = parser.parse_args(argv)
    only = [name for name in (args.only or "").split(",") if name]
    ctx = standalone_context(SUITE, args.out, only=only, options={"repeat": str(args.repeat)})
    try:
        result = run(ctx, live=None, cases=load_cases(args.cases) if args.cases else None)
        path = write_result(ctx, result, args.out)
    finally:
        shutil.rmtree(ctx.root, ignore_errors=True)
    passed = sum(1 for case in result.cases if case.passed)
    ctx.say(f"{passed} of {len(result.cases)} passed; {path}")
    return 1 if result.error else 0


if __name__ == "__main__":
    raise SystemExit(main())
