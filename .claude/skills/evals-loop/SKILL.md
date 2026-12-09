---
name: evals-loop
description: Run OpenAlgo's evals, read the scorecard, and fix what they find in the product until the platform is production grade. Use before a release, after a phase of work in any area (agent, math, security, login, cache, websockets, orders, db, ui, design), when asked to make the platform or the Agent more trustworthy, or when a trader reports a bug that an eval should have caught. Hard gates first (security, login, math correctness, containment, order correctness), then correctness, then performance regressions. Never weakens an eval to make it pass, never moves a baseline without a reason, and runs live tiers only with the user's OK.
---

# The evals loop

`evals/evals.md` defines what production grade means for OpenAlgo, every area,
every threshold kind and the cadence. Read it first. This skill is the loop
that uses it.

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

## Live tiers spend real money

Live suites (`--tier live`) call a real model or service on the user's account.
Run them only when the user says so, with credentials named by environment
variable (`--key-env`), never pasted or written down:

```bash
OPENALGO_EVAL_LIVE=1 uv run python -m evals --tier live --suite trading-live --api openai/gpt-6.2-sol --key-env OPENAI_API_KEY
```

## Rules

- Never touch the user's live app, its port, its databases, its `.env`, a
  broker, or a CLI sign-in. The suites run in scratch worlds; keep it so.
- Never name other projects in OpenAlgo code, docs, cases or commits.
- No emoji and no em or en dashes in anything written.
