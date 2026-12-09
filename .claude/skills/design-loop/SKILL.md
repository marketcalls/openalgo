---
name: design-loop
description: Measure OpenAlgo's pages against DESIGN.md with the design eval suite and fix what it finds, worst rule first, in tokens and shared components before pages. Use after any UI change, before a release, when a page looks off in one theme or width, when a ratchet in evals/thresholds/design.json rose, or when asked to make the frontend follow the design system. Never weakens a rule, a gate or a budget to make a page pass, and runs the judged review only with the user's OK.
---

# The design loop

`DESIGN.md` is the standard and names every rule in brackets, such as
`[layout.scroll]`. The `design` eval suite measures those rules in a real
browser against a fake backend; `evals/evals.md` (Area: design) says how it is
scored. This skill is the loop that uses it.

## 1. Run it

```bash
uv run python -m evals --suite design --profile local      # everything, about ten minutes
uv run python -m evals --suite design --only layout.scroll  # one rule's case
uv run python -m evals --issue 2532                         # the cases linked to an issue
```

From `frontend/`, the same measurement without the scorecard, for a quick
look at a few pages:

```bash
npm run design:build                                   # when src changed
DESIGN_EVAL_ONLY=positions,orderbook npm run design:eval
npm run design:test                                     # the rules' own unit tests
npm run design:audit                                    # source-level counts only
```

`DESIGN_EVAL_OUT` moves the output folder (default `design-eval/reports/run`),
`DESIGN_EVAL_SCOPE=key` renders the key pages only, `DESIGN_EVAL_SHOTS=all`
draws outlined screenshots for every page instead of the key pages only.

## 2. Read the results

- The scorecard: each rule is one case. A gate case fails at its first
  violation; a ratchet case carries its count and fails only when the count
  rose above the committed baseline.
- `evidence/design/results.json`: per rule, the count, the pages and up to 25
  examples (route, theme, state, widths, selector, detail).
- `evidence/design/violations.jsonl`: every violation, one per line.
- `evidence/design/shots/`: the key pages with each violation outlined and
  labelled by rule, and `shots/gallery/` with clean full-page pictures of the
  key pages in both themes for the release review.

## 3. Fix, worst first

1. Gates: no sideways scroll, nothing cut, clipped or overlapping, contrast,
   visible focus, target sizes, tabular figures, P&L sign and token, designed
   states on the key pages, reduced motion, axe on the key pages.
2. Then the ratchets with the largest counts.

Fix in this order, so one change lands everywhere: the tokens in
`frontend/src/index.css`, then the shared components in
`frontend/src/components/ui/` and `components/layout/`, then the page. Never
hard-code a colour, a size or a spacing value to silence a rule.

A rule that is wrong is fixed in `frontend/design-eval/measure/` with a unit
test that reproduces the false finding (`npm run design:test`), never by
loosening `standard.json` without a matching change to DESIGN.md.

## 4. Lock it in

- A gate case that now passes: remove it from `known_failures` in
  `evals/thresholds/design.json` in the same change.
- A ratchet that fell: record the new counts with
  `uv run python -m evals --suite design --update-baseline --reason "<what fell and why>"`.
- A page that changed on purpose: approve its new screenshot with
  `DESIGN_EVAL_ONLY=<route> DESIGN_EVAL_UPDATE_BASELINES=1 npm run design:eval`
  from `frontend/`, look at the picture, and commit it with the reason.
- Never raise a ratchet, a budget or a date without a written reason in the
  threshold entry.

## 5. The judged review

`design-review` asks a model to score the key pages' gallery against the
pinned rubric in `evals/design/rubric.md`. It is live and costs money: run it
only when the user asks.

```bash
OPENALGO_EVAL_LIVE=1 uv run python -m evals --suite design-review \
  --option api=<provider>/<model> --option key_env=<VARIABLE_WITH_THE_KEY>
```

Changing the rubric or its prompt changes its hash: update `PINNED_SHA256` in
`evals/design/judge.py` in the same commit, deliberately.
