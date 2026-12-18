---
name: evals-loop
description: Run OpenAlgo's evals, read the scorecard, and fix what they find in the product until the platform is production grade; design new eval cases and graders; and hillclimb the Agent's prompts, tool descriptions, skills, model or effort against a live suite with a held-out test set. Use before a release, after a phase of work in any area (agent, math, security, login, cache, websockets, orders, db, ui, design), when asked to make the platform or the Agent more trustworthy, or when a trader reports a bug that an eval should have caught. Hard gates first (security, login, math correctness, containment, order correctness), then correctness, then performance regressions. Never weakens an eval to make it pass, never moves a baseline without a reason, and runs live tiers only with the user's OK.
---

# The evals loop

`evals/evals.md` defines what production grade means for OpenAlgo, every area,
every threshold kind and the cadence. Read it first. This skill covers three
jobs:

- **The gate loop** (sections 1 to 9): hermetic suites decide pass or fail, and
  a failure is a bug to fix in the product.
- **Designing a case** (section 10): what a case and its grader must be before
  it is added.
- **The hillclimb loop** (section 11): tuning how the Agent works on a real
  model against a live suite, with a held-out test set.

Do only the job you were asked for. Asked to build or improve evals, do not fix
the product bugs they find: list them for the maintainer.

## 1. Run the hermetic suites

```bash
uv run python -m evals                    # every hermetic suite
uv run python -m evals --area agent       # one area
uv run python -m evals --suite containment --only webhook-cannot-approve
uv run python -m evals --list             # what exists
```

Use `--profile local` on the reference machine to see regressions against the
committed baselines; CI uses `--profile ci`, which checks budgets only.

## 2. Read the scorecard

Open `evals/reports/runs/<time>/scorecard.md`. Read it in this order:

1. **Hard gates**: security, login, math correctness, containment, order
   correctness. A failure here is a trader's money or account at risk.
2. **Correctness**: the other gates (agent behaviour, reliability, the
   trading benchmark, cache freshness, tick delivery).
3. **Performance**: budget breaches, then regressions against the baseline,
   then ratchets that rose.

Known failures are listed but do not fail the run. A known failure that now
passes fails it: remove it from `known_failures` in the same change.

## 3. Pick the worst failure and reproduce it

Take one failure, the highest in the order above. Run it alone:

```bash
uv run python -m evals --suite <suite> --only <case id> --keep
```

`--keep` leaves the suite's scratch folder (its databases and logs) in the
system temp folder for reading. The case's evidence file is under
`evals/reports/runs/<time>/evidence/<suite>/`.

## 4. Triage it

- **A product bug**: the eval caught what it exists to catch. Go to step 5.
- **An eval bug**: the eval is wrong. Fix the eval with a test of the eval
  (its scorer is a pure function; test it with the evidence that fooled it).
- **A changed expectation**: the product changed on purpose. Change the case
  and its `why` in the same commit as the product change, and say so in the
  pull request.

When unsure, it is a product bug. Apply the **`verify`** skill before calling
it anything else.

## 5. Fix it in the product, with a test

- The fix goes in the product, never in the eval: no looser threshold, no
  dropped case, no wider tolerance, no case moved to `known_failures` to get a
  green run.
- The fix ships with a unit or integration test that fails without it (the
  `verify` skill, rule 2), beside the eval that found it.
- One fix per pull request.
- A fix that cannot land now goes into the suite's `known_failures` with its
  reason and issue link, so the gate fails the day it starts passing and the
  list stays clean.

## 6. Add or adjust a case

Every real failure gets a case: a bug a trader reported, a chat that went
wrong, an incident. Use the trader's own words where the case has words, link
the issue in `issues`, and write the `why` sentence. Cases are data in the
suite's folder; scorers are pure functions.

## 7. Rerun and compare

```bash
uv run python -m evals --suite <suite>
uv run python -m evals --compare <before>/scorecard.json <after>/scorecard.json
```

## 8. Baselines and thresholds move only with a reason

```bash
uv run python -m evals --suite <suite> --update-baseline --reason "<why the numbers moved>"
```

- Never update a baseline to make a regression go away. Update it when the
  change was intended, with the reason in the same commit.
- A ratchet only goes down. Raising one takes `--raise-ratchet` and a reason,
  and the scorecard flags it.
- An update writes nothing while the run fails a threshold. It keeps every
  ratchet and regression measurement of the old baseline; letting one go
  takes `--drop-baseline <name>`, and the scorecard flags that too.
- A threshold changes only with its `reason` field rewritten to say why.

## 9. Open a pull request per fix

Each fix is its own pull request with the eval result before and after in its
description. Then go back to step 1.

## 10. Designing a case

Follow "What makes a case worth having" and "Grading" in `evals/evals.md`.
Before a new case lands:

1. Name its source: a trader's report or issue, a chat that went wrong (with
   the trader's data removed), a hand-written case, or, last, one generated
   from the code and anchored in a real one.
2. Write why it is hard in its `why`, in a sentence a person would agree with.
   Add a few cases where the right answer is to do nothing.
3. Make every expectation part of the case, so two readers agree on the
   verdict.
4. Pick the cheapest grader: an exact value, a fixed label, a schema, a
   recorded tool call or order. A model judges open text only against a rubric
   of checkable claims, and never judges itself.
5. Validate the grader: grade a handful of outputs and read them, and grade the
   same output twice. Show the maintainer the cases and a few graded outputs
   before the suite lands.
6. Run the baseline. A live suite runs with `--repeat 3` or more; report the
   pass rate with its spread, and separate timeouts and provider errors from
   the model's own failures. A live baseline at about 95 percent or more means
   the suite measures cost, not quality.

## 11. The hillclimb loop

For a live suite and one surface: the system prompt, a tool's description, a
skill, the model, the effort. Follow "The hillclimb loop" in
`evals/evals.md`. In short:

```bash
# baseline and noise, on the train and test lists written into the pull request
OPENALGO_EVAL_LIVE=1 uv run python -m evals --tier live --suite tool-choice --only <train ids> --repeat 3 --api <kind/model> --key-env <VAR>
OPENALGO_EVAL_LIVE=1 uv run python -m evals --tier live --suite tool-choice --only <test ids> --repeat 3 --api <kind/model> --key-env <VAR>
uv run python -m evals --compare <before>/scorecard.json <after>/scorecard.json
```

- Split at random into train and test before the first change. The session
  that edits reads only train transcripts; a separate session or script runs
  the test list and reports only scores.
- Check the noise first: if a rerun moves the pass rate more than the smallest
  gain worth having, add repeats or cases.
- One change per round, aimed at the cause of a train failure. Keep it only if
  train and test both improve beyond the noise; train up and test flat is
  overfitting, so revert.
- Never copy a case's words, symbols or answers into the Agent, and never add a
  rule that only helps a case's setup.
- After two or three flat rounds, stop editing and sort the remaining train
  failures by cause (real, ambiguous case, grader, harness, noise). Eval bugs
  go through the gate loop with a test of the eval, never a looser check.
- End at the version best on the test set. Report test results against the
  baseline with their spread; a gain within the noise is not merged. Cost at
  the same pass rate is always a fair goal.

Every live run needs the maintainer's OK first (below).

## Live tiers spend real money

Live suites (`--tier live`) call a real model or service on the user's account.
Run them only when the user says so, with credentials named by environment
variable (`--key-env`), never pasted or written down:

```bash
OPENALGO_EVAL_LIVE=1 uv run python -m evals --tier live --suite trading-live --api openai/gpt-6.2-sol --key-env OPENAI_API_KEY
```

## Rules

- Never weaken an eval to make a number move, in either loop.
- Never touch the user's live app, its port, its databases, its `.env`, a
  broker, or a CLI sign-in. The suites run in scratch worlds; keep it so.
- Never name other projects in OpenAlgo code, docs, cases or commits.
- No emoji and no em or en dashes in anything written.
