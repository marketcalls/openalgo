"""``python -m evals``: run the suites, check their thresholds, write the scorecard.

    python -m evals                          every hermetic suite
    python -m evals --area agent             one area's hermetic suites
    python -m evals --suite containment      one suite (repeatable)
    python -m evals --issue 1591             the cases linked to one GitHub issue
    python -m evals --tier live --suite trading-live --api openai/gpt-6.2-sol --key-env OPENAI_API_KEY
    python -m evals --list
    python -m evals --compare a.json b.json
    python -m evals --suite performance --update-baseline --reason "why the numbers moved"

Each suite runs in a worker process of its own (``evals.common.worker``). The
runner reads the results, applies ``evals/thresholds/<suite>.json`` and the
committed baseline, and exits 1 on a gate miss, a budget breach, a regression,
a ratchet that rose or a known failure that now passes. It holds no scoring of
its own.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from evals.common import baseline as baselines
from evals.common import issues as issue_catalog
from evals.common import registry, scorecard, thresholds
from evals.common.redact import scrub, values_of
from evals.common.results import SuiteResult, suite_from_dict

REPO = Path(__file__).resolve().parents[2]
REPORTS = REPO / "evals" / "reports" / "runs"
LIVE_FLAGS = ("api", "key_env", "base_url", "engine", "engine_model", "quick_model")


def _say(line: str) -> None:
    sys.stdout.write(f"{line}\n")
    sys.stdout.flush()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m evals",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--list", action="store_true", help="list the registered suites")
    parser.add_argument("--suite", action="append", default=[], help="a suite to run (repeatable)")
    parser.add_argument("--area", action="append", default=[], help="an area to run (repeatable)")
    parser.add_argument("--tier", choices=("hermetic", "live", "all"), default="hermetic")
    parser.add_argument("--only", help="comma-separated case ids")
    parser.add_argument("--issue", type=int, help="run only the cases linked to this GitHub issue")
    parser.add_argument(
        "--out", type=Path, help="report folder (default evals/reports/runs/<time>)"
    )
    parser.add_argument(
        "--profile", choices=thresholds.PROFILES, help="ci or local (default: ci when CI is set)"
    )
    parser.add_argument(
        "--compare", nargs=2, metavar=("A", "B"), type=Path, help="two scorecard.json files"
    )
    parser.add_argument(
        "--update-baseline", action="store_true", help="record this run as the baseline"
    )
    parser.add_argument(
        "--raise-ratchet", action="store_true", help="let --update-baseline raise a ratchet"
    )
    parser.add_argument(
        "--drop-baseline",
        action="append",
        default=[],
        metavar="MEASUREMENT",
        help="let --update-baseline let go of this ratchet or regression measurement (repeatable)",
    )
    parser.add_argument(
        "--reason", default="", help="why the baseline moves; required with --update-baseline"
    )
    parser.add_argument(
        "--strict", action="store_true", help="fail on a known failure too, as before a release"
    )
    parser.add_argument("--keep", action="store_true", help="keep each suite's scratch folder")
    parser.add_argument(
        "--option", action="append", default=[], metavar="KEY=VALUE", help="a suite option"
    )
    parser.add_argument("--api", help="live: an API model, KIND/MODEL as Agent settings names it")
    parser.add_argument("--key-env", help="live: the environment variable that holds the API key")
    parser.add_argument("--base-url", help="live: the base URL of an OpenAI-compatible provider")
    parser.add_argument("--engine", help="live: an engine on its own sign-in, e.g. claude_code")
    parser.add_argument("--engine-model", help="live: the engine's model")
    parser.add_argument("--quick-model", help="live: the provider's fast model")
    parser.add_argument("--repeat", type=int, help="runs of each case, where a suite supports it")
    return parser


def _options(args: argparse.Namespace) -> dict[str, str]:
    options = {}
    for item in args.option:
        key, sep, value = item.partition("=")
        if not sep or not key:
            raise SystemExit(f"--option takes KEY=VALUE, not {item!r}")
        options[key] = value
    for flag in LIVE_FLAGS:
        value = getattr(args, flag)
        if value:
            options[flag] = str(value)
    if args.repeat:
        options["repeat"] = str(args.repeat)
    return options


def _commit() -> str:
    try:
        found = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=REPO,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except OSError:
        return "unknown"
    return found.stdout.strip() or "unknown"


def _list(specs: Sequence[registry.SuiteSpec]) -> int:
    _say("| suite | area | tier | why |")
    _say("|---|---|---|---|")
    for spec in specs:
        _say(f"| {spec.name} | {spec.area} | {spec.tier} | {spec.why} |")
    return 0


def _compare(paths: Sequence[Path]) -> int:
    first, second = (json.loads(path.read_text(encoding="utf-8")) for path in paths)
    _say(scorecard.compare(first, second))
    return 0


def _run_worker(
    spec: registry.SuiteSpec, run_dir: Path, args: argparse.Namespace, profile: str
) -> SuiteResult:
    """Start the suite's worker, stream its output, and read its result back.

    Only a result this worker wrote, and a worker that exited cleanly, is
    scored: a report folder reused with ``--out`` may hold an older run's.
    """
    root = Path(tempfile.mkdtemp(prefix=f"openalgo-eval-{spec.name}-"))
    out = run_dir / "suites" / f"{spec.name}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)
    options = _options(args)
    payload = {
        "suite": spec.name,
        "area": spec.area,
        "tier": spec.tier,
        "entry": spec.entry,
        "profile": profile,
        "root": str(root),
        "evidence_dir": str(run_dir / "evidence" / spec.name),
        "only": [item for item in (args.only or "").split(",") if item],
        "issue": args.issue,
        "cases": str(spec.cases) if spec.cases else None,
        "options": options,
        "credential_envs": [options["key_env"]] if options.get("key_env") else [],
        "out": str(out),
    }
    spec_file = root / "worker-spec.json"
    spec_file.write_text(json.dumps(payload), encoding="utf-8")
    try:
        finished = subprocess.run(
            [sys.executable, "-m", "evals.common.worker", str(spec_file)],
            cwd=REPO,
            timeout=spec.timeout_s,
            check=False,
        )
        if finished.returncode != 0:
            return SuiteResult(
                spec.name, spec.area, spec.tier, error=f"the worker exited {finished.returncode}"
            )
        if not out.exists():
            return SuiteResult(spec.name, spec.area, spec.tier, error="the worker wrote no result")
        return suite_from_dict(json.loads(out.read_text(encoding="utf-8")))
    except subprocess.TimeoutExpired:
        return SuiteResult(
            spec.name, spec.area, spec.tier, error=f"did not finish within {spec.timeout_s} s"
        )
    finally:
        if not args.keep:
            shutil.rmtree(root, ignore_errors=True)


def _score(spec: registry.SuiteSpec, result: SuiteResult, profile: str) -> scorecard.SuiteScore:
    rules = thresholds.load(spec.name)
    outcomes = thresholds.evaluate(
        result, rules, baselines.load(spec.name), profile=profile, machine=baselines.machine_id()
    )
    if rules.default:
        result.notes.append("no thresholds file: every case must pass")
    return scorecard.score_suite(result, rules, outcomes, spec.why)


def _profile(args: argparse.Namespace) -> str:
    return args.profile or ("ci" if os.environ.get("CI") else "local")


def _update_baselines(
    results: Sequence[SuiteResult], args: argparse.Namespace, commit: str
) -> list[dict[str, Any]]:
    """Every suite's new baseline, all checked before the first is written."""
    update = baselines.Update(
        reason=args.reason,
        commit=commit,
        profile=_profile(args),
        raise_ratchet=args.raise_ratchet,
        drop=frozenset(args.drop_baseline),
    )
    payloads = [
        baselines.updated(
            result, thresholds.load(result.suite), baselines.load(result.suite), update
        )
        for result in results
    ]
    if unused := baselines.unused_drops(payloads, args.drop_baseline):
        raise baselines.BaselineRefused(
            f"--drop-baseline {', '.join(unused)}: no suite run lets go of that measurement"
        )
    for payload in payloads:
        path = baselines.write(payload)
        _say(f"baseline written: {path.relative_to(REPO).as_posix()}")
    return payloads


def _write_reports(card: dict[str, Any], run_dir: Path, secrets: dict[str, str]) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "scorecard.json").write_text(
        scrub(json.dumps(card, indent=1), secrets), encoding="utf-8"
    )
    (run_dir / "scorecard.md").write_text(
        scrub(scorecard.markdown(card), secrets), encoding="utf-8"
    )


def _summary(card: dict[str, Any], run_dir: Path) -> None:
    for suite in card["suites"]:
        cases = suite["cases"]
        _say(
            f"{suite['verdict']:>7}  {suite['suite']}: {cases['passed']}/{cases['total']} cases, {suite['seconds']} s"
        )
    grade = {True: "met", False: "not met", None: "not judged"}[card["production_grade"]]
    _say(f"result: {card['verdict']}; production grade: {grade}")
    _say(f"scorecard: {(run_dir / 'scorecard.md').as_posix()}")


def _filtered(args: argparse.Namespace) -> bool:
    return bool(args.only) or args.issue is not None


def _complete(args: argparse.Namespace) -> bool:
    """Whether the run covers every hermetic suite and case, so production grade can be judged."""
    return not (args.suite or args.area or _filtered(args)) and args.tier != "live"


def _ran_nothing(args: argparse.Namespace, results: Sequence[SuiteResult]) -> bool:
    """Whether ``--only`` or ``--issue`` left no case to run in any suite asked for."""
    return _filtered(args) and not any(result.cases or result.error for result in results)


def run(args: argparse.Namespace) -> int:
    specs = registry.select(registry.discover(), names=args.suite, areas=args.area, tier=args.tier)
    if not specs:
        _say("no suite matches; see python -m evals --list")
        return 1
    if args.update_baseline and len(args.reason.strip()) < baselines.MIN_REASON_CHARS:
        _say("--update-baseline needs --reason with a written reason")
        return 1
    profile = _profile(args)
    started, clock = datetime.now().isoformat(timespec="seconds"), time.monotonic()
    run_dir = args.out or REPORTS / datetime.now().strftime("%Y%m%d-%H%M%S")
    results = []
    for spec in specs:
        _say(f"running {spec.name} ({spec.area}, {spec.tier})")
        results.append(_run_worker(spec, run_dir, args, profile))
    commit = _commit()
    loosened: list[str] = []
    if args.update_baseline:
        try:
            loosened = baselines.loosened_in(_update_baselines(results, args, commit))
        except baselines.BaselineRefused as refusal:
            _say(f"baseline not written: {refusal}")
            return 1
    scores = [_score(spec, result, profile) for spec, result in zip(specs, results, strict=True)]
    info = scorecard.RunInfo(
        started=started,
        seconds=round(time.monotonic() - clock, 1),
        profile=profile,
        machine=baselines.machine_id(),
        python=baselines.python_version(),
        commit=commit,
        loosened=tuple(loosened),
        complete=_complete(args),
    )
    card = scorecard.build(scores, info, strict=args.strict, catalog=issue_catalog.load_catalog())
    _write_reports(card, run_dir, values_of([args.key_env] if args.key_env else [], os.environ))
    _summary(card, run_dir)
    if _ran_nothing(args, results):
        reasons = "; ".join(f"{r.suite}: {r.skipped or 'it ran no case'}" for r in results)
        _say(f"nothing ran ({reasons})")
        return 1
    return 0 if card["verdict"] == "pass" else 1


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.compare:
        return _compare(args.compare)
    if args.list:
        return _list(registry.discover())
    return run(args)
