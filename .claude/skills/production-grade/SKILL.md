---
name: production-grade
description: Self-review an OpenAlgo change before it becomes a pull request, so agent-written code is production grade and not slop. Use before opening or updating any pull request, after a reviewer, a review bot or the operator corrects a mistake, and when asked to clean up or harden code. Reads the whole diff as its reviewer, removes slop, turns each correction into an API change, a type, a lint rule or a test, and puts the verification evidence in the pull request.
---

# Production grade, not slop

Agents write what they find. Every workaround, duplicate or defensive fallback
that reaches main becomes the example the next change copies, so the cheapest
place to stop slop is the diff in front of you. Trust comes in layers, strongest
first: the code and its API, types and lint rules, tests and evals, verification
evidence, and prose last, because nothing enforces prose.

## Step 1: read the whole diff as its reviewer

Run `git diff origin/main...HEAD` and read every hunk, not a summary of it. For
each signal below, fix it, or say in the pull request why it stays.

| Signal | What to do |
|---|---|
| Code nothing uses: a function, parameter, flag, import or branch no caller reaches, a debug log left behind | Delete it. |
| A second copy of something that exists: a helper, constant, parser, hook or component | Use the existing one. Search `utils/`, `services/`, `frontend/src/lib/` and `frontend/src/components/ui` first. |
| Defensive code for a state that cannot happen: a `try` around code that cannot raise, `or {}` or `?? []` on a value that is never empty, a type check after validation | Remove it. Validate once at the boundary and trust the validated type. |
| A fallback that hides a failure: a default lot size, `0` for a failed read, "enabled" while loading | Fail closed with a reason (CLAUDE.md, Errors). |
| A sleep, timer, retry or poll added to make a symptom go away | Find the cause (an ordering, a missing event, a race) and fix it. A wait is on a condition, never a fixed time. |
| Speculative generality: an option nobody passes, a base class with one subclass, a setting for a value that never changes | Remove it. Add it when the second caller arrives. |
| A boolean parameter that switches what a function does | Two functions, or an enum. |
| A comment that narrates the next line, restates a name, records history or explains why the right fix was skipped | Delete it, or change the code so it is not needed (CLAUDE.md, Comments). |
| Names such as `data2`, `tmp`, `helper`, `mgr` | Name it in the trader's terms. |
| Unrelated edits: a reformat of an old file, a drive-by rename, a refactor inside a fix | Revert it, and give it its own commit or pull request. |
| A test that cannot fail: a fake that returns the asserted value, an expected value computed by the code under test, `all()` over a list that may be empty, a fixed sleep | Rewrite it, then break the fix and watch it fail (the `verify` skill). |
| A message a trader reads that names a status code or a protocol term | Name the cause and the next action. |
| A raw colour, spacing or font size, or a new component that duplicates one in `frontend/src/components/ui` | Use the tokens and components in `DESIGN.md`. |
| A React effect that computes derived state or loads data | Follow the `react-audit` skill. |

## Step 2: turn each correction into a check

For every correction this change received (from a reviewer, cubic, Codex, the
operator or a failed CI job), and every slop item from Step 1 that could come
back, prevent the kind of mistake, in this order:

1. **The API or a type.** One shared helper, a narrower signature, a dataclass or
   `TypedDict` instead of a dict, an enum instead of a string, so the wrong call
   cannot be written.
2. **A lint rule whose message names the right fix.** For Python, an entry in
   `[lint.flake8-tidy-imports.banned-api]` in `ruff-strict.toml`, as the
   `traceback` entries there point to `logger.exception()`. For the frontend, a
   Biome rule in `frontend/biome.json`. For a rule across files, a check in a
   gate script such as `scripts/gthread_gates.py`.
3. **A test or an eval case** that fails on the mistake.
4. **Prose last:** one line in `CLAUDE.md` or in the skill for the area, for what
   needs judgment.

A new ban forbids new uses first. Removing the old uses is its own commit or
pull request, so the rule never lands as a reformat of unrelated files.

Do not overcorrect: one comment about one place is not a rule for unrelated
code, and working code is not rewritten to match a preference.

## Step 3: put the evidence in the pull request

The description shows how the change was verified, not that it was:

- the commands run and their results (`scripts/lint_changed.py`, the tests by
  name, the gthread gates, and `npm run lint`, `npm run test:run` and
  `npm run build` when `frontend/` changed);
- for a fix, the test and its failure on the old code;
- for a screen, screenshots in Live light, Live dark and Analyzer, at desktop
  and narrow widths;
- for server behaviour, a run against an isolated fixture app, never the
  operator's live app, broker account or databases;
- for anything that moves money (orders, quantities, lots, P&L, charges, risk
  rules), the boundary cases written out (empty, at the limit, one past it) and
  the eval suites for the area;
- what is not covered, said plainly.

## Step 4: before saying done

Run this review again on the final diff, after the last review fix, and check
the definition of done in `CLAUDE.md`.
