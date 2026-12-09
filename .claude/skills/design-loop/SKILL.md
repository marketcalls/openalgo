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

- The scorecard: each DESIGN.md rule is one gate case. Its failure says how
  many violations on how many pages, quotes the rule from DESIGN.md, and names
  the worst places: the page, the component that broke the rule there, its
  file and the page component it sits in, for example
  `Change /positions: Badge (src/components/ui/badge.tsx) in Positions
  (src/pages/Positions.tsx), 65 times (...): "NFO" 2.62:1, needs 4.5:1`.
- Gates that fail on main are listed under `known_failures` in
  `evals/thresholds/design.json`, so they do not fail the run; their counts
  are held by the `*.gaps` ratchets (each rule's count of components
  breaking it on a page), which may only fall.
- `new-gaps`: the case a pull request trips. It fails when a component breaks
  a rule on a page where `evals/design/gaps.json` does not already list it,
  and names the component, its file and the rule.
- `evidence/design/results.json`: per rule, the count, the pages and up to 25
  examples; `evidence/design/violations.jsonl`: every violation, one per line,
  with its owners and their files.
- `evidence/design/shots/`: the key pages with each violation outlined and
  labelled by rule, and `shots/gallery/` with clean full-page pictures of the
  key pages in both themes for the release review.

## 3. Fix, worst first

1. `new-gaps` and any gate that is not a known failure: these fail the pull
   request.
2. Known failures, accessibility and trading data first: sideways scroll,
   clipped or overlapping text, contrast, visible focus, target sizes,
   tabular figures, P&L sign and token, designed states on the key pages,
   reduced motion, axe.
3. Then the rules with the largest counts.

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
- Counts that fell: record them with
  `uv run python -m evals --suite design --update-baseline --reason "<what fell and why>"`,
  and record the gaps from the same run, so a closed gap cannot come back:
  `uv run python -m evals.design.gaps <report>/evidence/design/violations.jsonl --results <report>/evidence/design/results.json --reason "<what closed>"`.
- A page that changed on purpose: approve its new baselines with
  `DESIGN_EVAL_ONLY=<route> DESIGN_EVAL_UPDATE_BASELINES=1 npm run design:eval`
  from `frontend/`. Each baseline is the viewport at 1440, 768 and 390px in
  both themes, shrunk to 4px blocks so font smoothing on another system does
  not count; look at every picture, then commit them with the reason.
- Never raise a ratchet, a budget or a date, or add a gap to `gaps.json`,
  without a written reason.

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
