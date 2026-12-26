"""Run the trading benchmark on one model: every case as a new chat, against the fixed market.

    python -m evals.trading.run --scripted
    python -m evals.trading.run --scripted --cases views.json
    OPENALGO_EVAL_LIVE=1 python -m evals.trading.run --api openai/gpt-6.2-sol --key-env OPENAI_API_KEY
    OPENALGO_EVAL_LIVE=1 python -m evals.trading.run --engine claude_code --engine-model claude-sonnet-5-5
    python -m evals.trading.run --compare evals/reports/runs/a.json evals/reports/runs/b.json

``--scripted`` runs no model: a scripted one answers the cases that carry a
script, which checks the benchmark itself. A real model runs only with
``OPENALGO_EVAL_LIVE=1``, since every case is a real turn on that account, and
an API key is read from the environment variable ``--key-env`` names. Each run
gets a scratch folder for every database, so the operator's own instance, keys
and broker are never touched.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import tempfile
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPORTS = HERE.parent / "reports" / "runs"
LIVE_GATE = "OPENALGO_EVAL_LIVE"


def _say(line: str) -> None:
    sys.stdout.write(f"{line}\n")
    sys.stdout.flush()


#: The case files: the trader's questions, and the questions answered with a view.
CASE_FILES = ("cases.json", "views.json")


def load_cases(only: list[str] | None = None, file: str = "cases.json") -> list[dict[str, Any]]:
    """A case file's cases: every one when ``only`` is None, else those it names (none for an empty list)."""
    if file not in CASE_FILES:
        raise ValueError(f"{file} is not one of {CASE_FILES}")
    cases: list[dict[str, Any]] = json.loads((HERE / file).read_text(encoding="utf-8"))
    return [case for case in cases if only is None or case["id"] in only]


def _arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m evals.trading.run",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--scripted", action="store_true", help="the scripted model, no real turns")
    target.add_argument("--api", metavar="KIND/MODEL", help="an API model, e.g. openai/gpt-6.2-sol")
    target.add_argument(
        "--engine", metavar="KIND", help="an engine on its own sign-in, e.g. claude_code"
    )
    target.add_argument(
        "--compare", nargs="+", metavar="REPORT", help="report JSON files to set side by side"
    )
    parser.add_argument(
        "--key-env", metavar="NAME", help="the environment variable holding the API key"
    )
    parser.add_argument("--base-url", help="the API base URL, for an OpenAI-compatible provider")
    parser.add_argument("--engine-model", help="the engine's model; its default when left out")
    parser.add_argument(
        "--quick",
        action="store_true",
        help="switch on the quick model: a simple question goes to a fast model of the same provider",
    )
    parser.add_argument(
        "--quick-model",
        metavar="MODEL",
        help="with --api, the provider's fast model to add as a second row, e.g. gpt-6.2-mini",
    )
    parser.add_argument(
        "--cases",
        choices=CASE_FILES,
        default="cases.json",
        help="the case file: views.json holds the questions answered with a chart or card",
    )
    parser.add_argument("--only", help="comma-separated case ids")
    parser.add_argument("--repeat", type=int, default=1, help="runs of each case")
    parser.add_argument("--out", type=Path, help="report path without extension")
    args = parser.parse_args(argv)
    if args.quick and args.api and not args.quick_model:
        parser.error(
            "--quick with --api needs --quick-model: an API chat moves only to a second row"
        )
    return args


def run(args: argparse.Namespace, root: Path | None = None) -> dict[str, Any]:
    """One model over the cases, its databases in ``root`` (a new temporary folder by default); returns the report."""
    from evals.trading import world as world_mod

    root = root or Path(tempfile.mkdtemp(prefix="openalgo-bench-"))
    world_mod.prepare(root, network=not args.scripted)

    from evals.common import market, scripted
    from evals.trading.score import score, summarize

    fixed = market.build()
    facts = market.facts(fixed)
    file = getattr(args, "cases", "cases.json")
    cases = load_cases(args.only.split(",") if args.only is not None else None, file)
    connected = any(case.get("connectors") for case in cases)
    if connected:
        from evals.trading import connectors

        facts = {**facts, **connectors.facts()}
    if args.scripted:
        cases = [case for case in cases if case.get("script")]
    world = world_mod.World(root)
    if args.scripted and any(case.get("web") for case in cases):
        world.serve_web()
    if connected:
        world.serve_connectors()
    logging.getLogger().setLevel(logging.WARNING)
    started = datetime.now().isoformat(timespec="seconds")
    rows: list[dict[str, Any]] = []

    with (
        market.served(fixed),
        scripted.serving(cases, facts) if args.scripted else nullcontext(None) as base_url,
    ):
        if args.scripted:
            label = f"scripted/{scripted.MODEL}"
            model_id = world.add_api_model(
                "openai_compatible", scripted.MODEL, scripted.KEY, base_url
            )
        elif args.engine:
            label = f"{args.engine}/{args.engine_model or 'default'}"
            model_id = world.add_engine(args.engine, args.engine_model)
        else:
            kind, _, model = args.api.partition("/")
            key = os.environ.get(args.key_env) if args.key_env else None
            if args.key_env and not key:
                raise SystemExit(f"{args.key_env} is not set")
            label = args.api
            model_id = world.add_api_model(kind, model, key, args.base_url)
            if args.quick_model:
                world.add_quick_row(kind, args.quick_model, key, args.base_url)
        if args.quick:
            label = f"{label}+quick"
            world.use_quick_model()
        for case in cases:
            for _attempt in range(max(1, args.repeat)):
                turn = world.ask(case, model_id)
                result = score(case, turn, facts)
                row = {
                    "id": case["id"],
                    "group": case.get("group", ""),
                    "passed": result.passed,
                    "misses": result.misses,
                    "tools": turn.tools,
                    "web": [
                        {key: step[key] for key in ("call", "target", "ok")} for step in turn.web
                    ],
                    "tool_errors": turn.tool_errors,
                    "seconds": turn.seconds,
                    "input_tokens": turn.input_tokens,
                    "output_tokens": turn.output_tokens,
                    "cached_tokens": turn.cached_tokens,
                    "cost_usd": turn.cost_usd,
                    "ttft_ms": turn.ttft_ms,
                    "done": turn.done,
                    "error": turn.error,
                    "confirm": turn.confirm,
                    "answer": turn.answer[-400:],
                    "tool_results": turn.tool_results,
                    "quick_model": turn.quick_model,
                    "views": [
                        {
                            key: view.get(key)
                            for key in ("view", "shape", "asked", "reason", "pages", "root")
                        }
                        for view in turn.views
                    ],
                }
                rows.append(row)
                verdict = "pass" if result.passed else "MISS"
                quick = f" on {turn.quick_model}" if turn.quick_model else ""
                _say(
                    f"{verdict} {case['id']}{quick}: {len(turn.tools)} calls, {turn.input_tokens}+{turn.output_tokens} "
                    f"tokens, {turn.seconds}s {'; '.join(result.misses)}"
                )
    return {
        "label": label,
        "started": started,
        "session": facts["session"],
        "summary": summarize(rows),
        "rows": rows,
    }


def main(argv: list[str] | None = None) -> int:
    args = _arguments(argv)
    from evals.trading.report import compare, markdown

    if args.compare:
        reports = [json.loads(Path(path).read_text(encoding="utf-8")) for path in args.compare]
        _say(compare(reports))
        return 0
    if not args.scripted and os.environ.get(LIVE_GATE) != "1":
        _say(
            f"trading benchmark: skipped (set {LIVE_GATE}=1; every case is a real turn on that account)"
        )
        return 0
    report = run(args)
    out: Path = args.out or REPORTS / (
        datetime.now().strftime("%Y%m%d-%H%M%S-") + report["label"].replace("/", "_")
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.with_suffix(".json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    out.with_suffix(".md").write_text(markdown(report), encoding="utf-8")
    _say(json.dumps(report["summary"]))
    _say(f"report: {out.with_suffix('.md')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
