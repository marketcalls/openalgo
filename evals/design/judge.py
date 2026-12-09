"""The ``design-review`` suite: a model scores key-page screenshots against a pinned rubric.

Opt-in and live: it needs ``OPENALGO_EVAL_LIVE=1``, ``--option api=<provider/model>``
as LiteLLM names it, and ``--option key_env=<variable holding the key>``. Each
page is judged three times per theme; it passes when the mean of all scores
is at least 4.2 and no dimension averages under 3.5. The rubric and the
prompt are pinned by their hash, so a changed rubric is a deliberate change.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from evals.common.context import SuiteContext
from evals.common.results import CaseResult, Measurement, SuiteResult

RUBRIC = Path(__file__).with_name("rubric.md")
PROMPT = "Review this screenshot of {route} in the {theme} theme.\n\n{rubric}"
PINNED_SHA256 = "77ce8b5bde08e2e43fa57b1f71f795918e137f099b43f7300c01e9c5cfc62ea4"
DIMENSIONS: tuple[str, ...] = (
    "hierarchy",
    "consistency",
    "density",
    "legibility",
    "trading_data",
    "states",
)
RUNS = 3
MIN_MEAN = 4.2
MIN_DIMENSION = 3.5

Ask = Callable[[str, bytes], str]


def fingerprint(rubric: str | None = None) -> str:
    """The hash of the rubric and the prompt around it."""
    text = RUBRIC.read_text(encoding="utf-8") if rubric is None else rubric
    return hashlib.sha256(f"{PROMPT}\n---\n{text}".encode()).hexdigest()


def prompt_for(route: str, theme: str) -> str:
    return PROMPT.format(route=route, theme=theme, rubric=RUBRIC.read_text(encoding="utf-8"))


def parse_answer(text: str) -> dict[str, float] | None:
    """The scores in one answer, or None when it is not the JSON the rubric asks for."""
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        return None
    try:
        raw = json.loads(match.group(0))
    except ValueError:
        return None
    scores = raw.get("scores") if isinstance(raw, dict) else None
    if not isinstance(scores, dict):
        return None
    parsed: dict[str, float] = {}
    for dimension in DIMENSIONS:
        value = scores.get(dimension)
        if isinstance(value, bool) or not isinstance(value, int | float) or not 1 <= value <= 5:
            return None
        parsed[dimension] = float(value)
    return parsed


@dataclass
class Verdict:
    """One page in one theme, over its runs."""

    mean: float
    dimensions: dict[str, float]
    passed: bool
    misses: list[str] = field(default_factory=list)


def judge(answers: Sequence[str]) -> Verdict:
    """The verdict on one page and theme from its runs' answers; an unreadable answer fails it."""
    parsed = [parse_answer(answer) for answer in answers]
    readable = [scores for scores in parsed if scores is not None]
    misses = []
    if len(readable) < len(answers):
        misses.append(
            f"{len(answers) - len(readable)} of {len(answers)} answers were not the rubric's JSON"
        )
    if not readable:
        return Verdict(0.0, {}, False, misses)
    dimensions = {
        dimension: sum(scores[dimension] for scores in readable) / len(readable)
        for dimension in DIMENSIONS
    }
    mean = sum(dimensions.values()) / len(dimensions)
    if mean < MIN_MEAN:
        misses.append(f"mean {mean:.2f}, needs {MIN_MEAN}")
    low = [f"{name} {value:.2f}" for name, value in dimensions.items() if value < MIN_DIMENSION]
    if low:
        misses.append(f"under {MIN_DIMENSION}: {', '.join(low)}")
    return Verdict(round(mean, 3), dimensions, not misses, misses)


def review_case(
    case: Mapping[str, Any], pictures: Mapping[str, bytes], ask: Ask, runs: int = RUNS
) -> CaseResult:
    """Scores one page from its picture per theme, asking ``runs`` times each."""
    route = str(case["route"])
    measurements: list[Measurement] = []
    misses: list[str] = []
    lines: list[str] = []
    if not pictures:
        misses.append(f"no gallery picture of {route}")
    for theme, picture in sorted(pictures.items()):
        answers = [ask(prompt_for(route, theme), picture) for _ in range(runs)]
        verdict = judge(answers)
        measurements.append(Measurement(f"{theme}.mean", verdict.mean, "score"))
        for dimension, value in verdict.dimensions.items():
            measurements.append(Measurement(f"{theme}.{dimension}", round(value, 3), "score"))
        misses.extend(f"{theme}: {miss}" for miss in verdict.misses)
        lines.append(f"{theme}: mean {verdict.mean:.2f}")
    return CaseResult(
        id=str(case["id"]),
        passed=not misses,
        why=str(case.get("why", "")),
        misses=misses,
        measurements=measurements,
        evidence="; ".join(lines),
    )


def litellm_ask(model: str, api_key: str) -> Ask:
    """Asks a model through LiteLLM, the way the Agent reaches its providers."""
    import litellm

    def ask(prompt: str, picture: bytes) -> str:
        image = base64.b64encode(picture).decode("ascii")
        response = litellm.completion(
            model=model,
            api_key=api_key,
            max_tokens=600,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/jpeg;base64,{image}"},
                        },
                    ],
                }
            ],
        )
        return str(response.choices[0].message.content or "")

    return ask


def _gallery(ctx: SuiteContext) -> tuple[dict[str, dict[str, bytes]], str | None]:
    from evals.design.suite import run as run_design

    measured = run_design(
        SuiteContext(
            suite=ctx.suite,
            area=ctx.area,
            tier=ctx.tier,
            profile=ctx.profile,
            root=ctx.root,
            evidence_dir=ctx.evidence_dir,
            options={**ctx.options, "scope": "key", "shots": "none"},
            cases=({"id": "suite.coverage", "kind": "coverage"},),
        )
    )
    if measured.error:
        return {}, measured.error
    results = json.loads((ctx.evidence_dir / "results.json").read_text(encoding="utf-8"))
    pictures: dict[str, dict[str, bytes]] = {}
    for item in results.get("gallery", []):
        path = ctx.evidence_dir / "shots" / item["file"]
        if path.exists():
            pictures.setdefault(item["route"], {})[item["theme"]] = path.read_bytes()
    return pictures, None


def run_review(ctx: SuiteContext) -> SuiteResult:
    started = time.monotonic()
    if not ctx.live:
        return SuiteResult(
            ctx.suite, ctx.area, ctx.tier, skipped="a judged review needs OPENALGO_EVAL_LIVE=1"
        )
    if fingerprint() != PINNED_SHA256:
        return SuiteResult(
            ctx.suite,
            ctx.area,
            ctx.tier,
            error="rubric.md or the prompt changed: review the change and update PINNED_SHA256",
        )
    model, key_env = ctx.option("api"), ctx.option("key_env")
    if not model or not key_env:
        return SuiteResult(
            ctx.suite,
            ctx.area,
            ctx.tier,
            error="name the model with --option api=... and its key with --option key_env=...",
        )
    api_key = ctx.credential(key_env)
    if not api_key:
        return SuiteResult(ctx.suite, ctx.area, ctx.tier, error=f"{key_env} is not set")
    pictures, error = _gallery(ctx)
    if error:
        return SuiteResult(ctx.suite, ctx.area, ctx.tier, error=error)
    ask = litellm_ask(model, api_key)
    cases = [review_case(case, pictures.get(str(case["route"]), {}), ask) for case in ctx.cases]
    return SuiteResult(
        suite=ctx.suite,
        area=ctx.area,
        tier=ctx.tier,
        cases=cases,
        seconds=time.monotonic() - started,
        notes=[f"judged by {model}, rubric {fingerprint()[:12]}"],
    )
