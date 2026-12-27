---
name: verify
description: Verify a claim before stating it, and verify a test before trusting it. Use before asserting that a security control holds, that a pattern is safe, that a bug is fixed, or that a test guards a fix. Also use when reporting audit or scanner findings, when a grep "found nothing", when a lint or test count looks clean, and before telling a user that something is or is not a vulnerability. Also use before calling a change done: run the app in an instance of its own and exercise the change.
---

# Verify before claiming

Every high-severity finding this repo has produced came from executing
something. Every wrong claim came from reading something and reasoning about it.

The rules below are cheap. Skipping them is what produces a confident, wrong
answer that a maintainer then acts on.

## Rule 1 - execute the pattern, never read it

A regex, a redaction filter, a permission mask or a capability gate is code.
Run it against a realistic value and look at the output.

**What happens when you don't.** `utils/logging.py` redacts key-value shapes.
Reading the pattern suggested `"Feed Token: {t}"` leaked, so nine call sites
were reported as leaks. Executing it showed the alternation contains a bare
`token`, which matches `Token:` and redacts the value. The finding was wrong in
the direction that wastes a maintainer's time.

The same run showed `"Access Token obtained: {t}"` genuinely leaks, because a
word sits between the keyword and the colon. Neither result was predictable by
inspection.

```bash
uv run python .claude/skills/verify/redaction_check.py \
  "Access Token obtained: {t}" "eyJhbGciOiJIUzI1NiJ9.SEKRET.sig"
```

Prints `LEAKS` or `redact` and exits non-zero when the secret survives, so it
drops into a loop or a test.

**Corollary: whether a log line leaks depends on data you have not read yet.**
`?susertoken=` and `?token=` redact; `?Value1=` and `?jKey=` do not. You cannot
judge a logged URL without opening the code that builds it and learning the real
parameter name.

## Rule 2 - break the code to validate the test

A test that passes proves nothing until you have seen it fail. Revert the fix,
or neuter the guard it depends on, and confirm the test goes red. Then restore.

**What happens when you don't.** A `StrategyBuilder` test asserted a tile was
absent after an identity reset. It passed. It also passed against the exact bug
it was written to catch, because the assertion raced a 400ms debounce that
legitimately re-rendered the tile.

Two ways this goes wrong, both seen here:

- **Tautological assertion.** The test re-implements the predicate inline
  (`is_stale = qty != 0 and updated_at < boundary`) instead of calling the
  function under test. It is then testing Python's `<` operator.
- **Vacuous pass.** The assertion is true for a reason unrelated to the fix, so
  it holds whether or not the fix is present.

When disabling a guard to prove a test, target the exact line. A blind
`replace(..., 1)` hits the first match, which may be a different, pre-existing
guard, and then the "proof" proves nothing.

**A surviving mutation is a question, not a verdict.** When a test stays green
with its guard removed, either the test misses the case or another check backs
the guard up. Find out which: mutate back to the exact earlier behaviour (the
separate reads, the permissive comparison, the plain lock), not merely remove
one line. In the broker-keys work, four "survivors" were each backed up by a
second check, and only mutations restoring the old code showed the tests
were real; one more was a genuinely missing test (the resume case).

**Before trusting a new test**, check that:

- its fake applies the call it receives; it never returns the end state the
  test then asserts;
- each positive assertion has its negative twin, so the refused case is pinned
  too;
- an `all()` or `every()` runs over a list already asserted non-empty;
- the expected value is written out, never computed by the code under test;
- it waits on a condition or an event, never a fixed sleep or an elapsed-time
  bound;
- a page test finds an element by its accessible name, not its position;
- a patch goes through `monkeypatch` or is restored in `afterEach`;
- a checker or probe reports "nothing checked" when its sample set is empty,
  and has been run once against a seeded failure before its "no defects" line
  is believed.

## Rule 3 - grep for the sink, not the variable name

A grep that returns nothing is not evidence of absence. It is evidence about
your pattern.

**What happens when you don't.** Searching `broker/` for credential variable
names inside f-strings found and fixed the direct cases. It was structurally
incapable of seeing the larger class, where the secret rides inside something
else that gets logged:

- a URL assembled with the token in the query string
- an auth request or response body
- a headers dict
- an exception message (`httpx.HTTPStatusError` embeds the full URL, so a
  credential in the URL *path* leaked on every 4xx, exactly the wrong-credential
  case)

Before concluding a class is clear, ask what a leak would look like if the
secret were never named in the log statement, then search for that.

## Rule 4 - baseline before and after

A tool's output is meaningless without its prior value. Capture the count on
`HEAD`, apply the change, capture it again.

```bash
uv run python scripts/lint_changed.py        # what the blocking CI job enforces
uv run ruff check <paths> | grep -oE "Found [0-9]+ errors"
git stash -q && uv run ruff check <paths> | grep -oE "Found [0-9]+ errors"; git stash pop -q
```

Two traps specific to this repo:

- **`F401` is ignored by the base rules only** (`pyproject.toml`). Plain
  `ruff check` will not flag an orphaned `import logging` in a file you
  modify; verify unused imports there by grep. A file the branch adds is held
  to `ruff-strict.toml`, which re-enables `F401`, by `scripts/lint_changed.py`:
  the `backend-lint-changed` CI job and the pre-commit check in root
  `CLAUDE.md`. Use `lint_changed.py` for the before and after, because plain
  `ruff check` passes new files that job refuses.
- **Lint again before every push, not only before the first commit.** The job
  lints the branch as it is when pushed, so a follow-up edit (a review fix, a
  test tidied after the run) can fail it after an earlier run passed. One such
  edit replaced `kit._open_position_quantity = ...` in a new test with
  `setattr(kit, "_open_position_quantity", ...)`, which `ruff-strict.toml`
  refuses as B010. Assign the attribute, or use `monkeypatch.setattr`; never
  call `setattr` with a constant name.
- **Windows checkouts fail Biome on CRLF.** Every `.tsx` reports a format error,
  including files you never touched. Run the check on an untouched file first to
  establish that the error is environmental.

## Rule 5 - distinguish "already safe" from "fixed"

Reporting a safe site as fixed inflates the apparent severity of your work and
teaches the reader that the report cannot be trusted.

Of seven sites reported as leaking WebSocket URLs, two leaked and five were
already redacted. The fix touched the two. The other five were left alone and
named as false positives in the review. Churning them would have produced a
diff that looked like a fix and taught nobody anything.

State plainly which of the reported items were real. When a scanner is the
source, expect false positives and triage each one:

- A substring check can match the documentation that warns against the defect.
  The `NullPool` check failed on `engine_factory.py`'s own docstring.
- A decorator check misses an inline guard. Routes calling `is_session_valid()`
  in the function body read as unprotected.
- POSIX permission bits are synthesized on Windows. Every file reports `0o666`.

## Rule 6 - an unrun check is not a pass

If a tool times out, is not installed, or is skipped, say so and treat the area
as unverified. `detect-secrets` timing out means secret scanning did not happen,
regardless of the exit code of the run that contained it.

## Rule 7 - run the app before you call a change done

A change a trader can see or reach (a page, an API route, the agent, a broker
call, a background job) is checked in a running OpenAlgo, not only in tests.
Run it in an instance of its own, never in a trader's install or data.

1. Work in a fresh clone or git worktree in a temporary folder, so its `db/`
   and `.env` are its own.
2. `cp .sample.env .env`, then pick ports nothing else uses: `FLASK_PORT`,
   `HOST_SERVER`, `WEBSOCKET_PORT` and `ZMQ_PORT`. Port 5000 is usually a
   trader's own install. The app fills in its placeholder keys on first start.
3. `uv sync`, then `uv run app.py`. Wait until the page answers HTTP 200 and the
   log has no traceback.
4. Create the admin at `/setup` with test credentials. No broker is logged in,
   so an order goes to analyzer (sandbox) mode, never to a broker.
5. For each change: exercise the part that changed, try one thing that should
   fail and see it refused, and show the output, the log lines or a
   screenshot.
6. Stop the instance and remove the temporary folder.

Use the evals' throwaway worlds (`evals/common/agent_world.py`) for the agent:
they run the real chat route with a scripted model and fake brokers,
connectors and chat apps.

## When you are wrong

Correct it in one plain sentence with the evidence, and carry on. A wrong claim
that gets quietly dropped is worse than one that gets corrected, because the
maintainer may already have acted on it.
