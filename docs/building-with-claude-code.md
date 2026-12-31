# Building OpenAlgo with Claude Code

OpenAlgo is built by a small team of maintainers working with Claude Code. A
maintainer decides what to build and whether it ships; Claude Code sessions
write most of the code, the tests and the pull requests. This page explains how
that work is set up today, what keeps it safe and correct when no one watches
every step, and where it is heading.

It is written for contributors and for anyone who wants to know how a platform
that places real orders can be built this way.

## The principle

The practices that keep this work safe live in the repository, not in a
prompt. A prompt can be forgotten in a long session; a deny rule, a hook, a
test and a CI check cannot. So every rule that matters is made into one of:

| What must hold | Where it lives |
| --- | --- |
| Something Claude cannot undo (lost work, a leaked key, a push to main) | A deny rule in `.claude/settings.json` |
| The change works before Claude stops | `scripts/check.sh`, run by the Stop hook |
| The change works for a trader | The `verify` skill: run the app and use the change |
| The code is right | Tests first, then the review bots and an independent review, guided by `REVIEW.md` |
| Nothing regresses | CI on every pull request, and the evals |
| A decision only a person can make | The maintainer, who approves, tests fixes on a live install and cuts each release |

## Who does what

- **The maintainer** sets the roadmap, decides each trade-off, tests every fix
  on a live install before it merges, and cuts the release. Anything that
  places an order, touches a broker session or holds a key is reviewed by a
  person.
- **Claude Code sessions** write the change, its tests and its docs, run the
  checks, open the pull request and answer the review. Several sessions can
  work at once, each on its own branch and git worktree.
- **Reviewers with no stake in the change.** The review bots on GitHub (the
  Codex connector and cubic) comment on every pull request, and each comment is
  fixed or answered with its reason before merge (the `review-bots` skill). A
  feature or an eval change also gets an independent review in a fresh Claude
  Code session that did not write it.
- **CI** runs the same checks on every pull request, however the change was
  written.

## What a session reads

- **`CLAUDE.md`**: only what the code cannot show. The exact commands to test
  and lint, the invariants (order safety, broker sessions, IST timings, symbol
  formats, the gthread runtime), and each rule with the reason it exists.
  Descriptions of the code are left out, because Claude reads the code and a
  description goes stale.
- **Skills** in `.claude/skills/`: procedures, loaded when the task needs them.
  Among them `verify` (prove a claim, run the app), `production-grade` (the bar
  for agent-written code), `broker-integration`, `gthread`, `evals-loop`,
  `security-audit` and `version-bump`. A few skills (openscript, flow-builder,
  backtesting) are also offered to traders' bots, from an explicit list in
  `services/agent/skills/registry.py`; adding a skill here does not add it to
  the product.
- **`REVIEW.md`**: what a reviewer must treat as Important. An order sent that
  the trader did not intend, or a secret that reaches a log, a model provider,
  a chat app or the browser, always is.

## What a session cannot do

`.claude/settings.json` denies, before any other check sees the call:

- reading `.env`, the agent vault and the strategy encryption key;
- discarding work: `git reset --hard`, `git clean`, `git restore`,
  `git checkout --`, dropping a stash, deleting a branch;
- force pushes and pushes to main;
- publishing a package or an image;
- editing its own hooks, its settings or `scripts/check.sh`.

A deny rule matches the command's text, so it is a floor, not a wall: a script
can still read a file. That is why secrets stay out of the repository, why the
evals and tests run against throwaway instances with fake brokers, and why long
unattended work belongs in a cloud session, on a machine that holds no secrets.

Claude Code sessions never handle a trader's broker credentials, API keys, the
sign-ins of the AI engines (Claude Code, Codex, Grok Build, OpenCode,
Antigravity) or two-factor codes. Signing in is always done by a person.

## How work is checked

1. **Tests first.** A fix starts with a test that fails for the reported reason;
   a feature starts with tests written from the outside, as a trader would use
   it. The test is shown red before the fix and green after.
2. **`scripts/check.sh`.** The checks a change must pass before a pull request,
   in about two minutes: undefined names, the CI test-file list, the strict lint
   of changed and new Python files with the gthread gates, the changed test
   files and, when the frontend changed, its lint. Run it yourself with
   `bash scripts/check.sh`. It runs on Linux, on macOS with its built-in bash,
   and on Windows in Git Bash, which Claude Code requires there.
3. **The Stop hook.** `.claude/hooks/on-stop.sh` runs `check.sh` whenever Claude
   tries to end its turn. A failure sends Claude back with the output, up to
   three times. It runs in cloud sessions by default; on your own machine set
   `OPENALGO_CHECK_ON_STOP=1` before you start Claude Code to turn it on
   (in PowerShell, `$env:OPENALGO_CHECK_ON_STOP = "1"`).
   These are for people building OpenAlgo. OpenAlgo's own agent never runs
   them, in Docker or not: its Claude Code engine reads only the operator's
   settings, never the repository's `.claude/`.
4. **Run the app.** The `verify` skill starts OpenAlgo in an instance of its own
   (a fresh worktree, its own `.env`, database and ports, never a trader's
   install), exercises the change, tries something that should be refused, and
   shows the output. Orders there go to analyzer (sandbox) mode.
5. **The evals.** `uv run python -m evals` drives the real routes in throwaway
   worlds: login, the agent, security, caches, the math of every financial
   formula. A known failure names an open bug, and one that starts passing fails
   the run until it leaves the list. No eval may be weakened to make a change
   pass: no loosened assertion, no removed case, no raised limit.
   How the Agent works on a real model (its prompts, tool descriptions,
   skills, model and effort) is tuned against the live suites one change at a
   time, on a train set, and a change is kept only if a held-out test set
   improves too, so the Agent is never fitted to the cases.
6. **CI** runs the backend suites on every supported Python, the gthread
   platforms (Windows, macOS, Linux ARM), the frontend build, tests and React
   checks, and the eval gates.

## How a change merges

| Change | Merges when |
| --- | --- |
| Docs, chores, test-only changes | CI is green and the reviewer's threads are closed |
| A feature | CI is green, no open review threads, and an independent review finds it safe |
| A bug fix | The maintainer has tested it on a live install |
| An eval | An independent review confirms no eval got weaker |
| A release | Its own pull request's CI passes on main with every change in |

Every pull request says what changes for a trader and has an "Upgrade from"
section: a migration is additive and idempotent, and an existing user's data,
ids and settings are left as they were.

## Where this is heading

- **Main cannot be rewritten.** A ruleset blocks deleting `main` and
  force-pushing to it. `CODEOWNERS` names the maintainer as the owner of the
  files that guard the process (`.github/`, `.claude/`, `scripts/check.sh`,
  the eval thresholds and baselines, `CLAUDE.md`, `REVIEW.md`, dependencies
  and migrations), so GitHub asks the maintainer to review any pull request
  that touches them.
- **Long tasks run in the cloud.** A session gets its own machine with a fresh
  copy of the repository and no secrets, works for hours with the Stop hook
  holding it to `check.sh`, and ends in a pull request.
- **One session coordinates the others.** A coordinator splits a roadmap item
  into tasks with their done checks, runs at most three at once and never two
  on the same files, and sends back any report without its check output.
- **Scheduled work.** Nightly evals, a weekly sweep of new issues to validate
  and reproduce, and a check of new versions of the AI engines OpenAlgo drives.
- **Review findings become rules.** Every few weeks the review comments and
  reverts on the last fifty merged pull requests are read for problems that
  recur, and each becomes a test, a lint rule or a line in `REVIEW.md`.
- **A sandbox for commands** wherever Claude Code offers one, so a dependency a
  test runs cannot read beyond the project.

What does not change: a person decides what OpenAlgo does with a trader's
money, tests every fix that touches orders, and cuts every release.

## Contributing with Claude Code

1. Clone the repository and start Claude Code from its root, so the settings,
   hooks and skills load.
2. Set `OPENALGO_CHECK_ON_STOP=1` (PowerShell: `$env:OPENALGO_CHECK_ON_STOP = "1"`)
   before starting Claude Code if you want the Stop hook on your machine.
3. Describe the change and what "done" means. Ask for the tests first, and read
   them before the code.
4. Before opening a pull request, run `bash scripts/check.sh` and follow the
   `verify` skill. After it opens, answer every review bot comment.
5. In the pull request, say what changes for a trader, how you tested it, and
   the "Upgrade from" section.
