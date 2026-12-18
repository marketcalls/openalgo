---
name: review-bots
description: Answer the cubic and ChatGPT Codex connector review threads on an OpenAlgo pull request before it merges. Use after opening or pushing to a pull request, before every merge, and when asked whether a pull request is ready. Lists the open threads with scripts/review_threads.py, checks each finding against the code, fixes the valid ones with a test, answers and resolves every thread, and turns a recurring kind of finding into a rule.
---

# Review bots answer before the merge

Two bots review every pull request in this repository: **cubic**
(`cubic-dev-ai`) and the **ChatGPT Codex connector** (`chatgpt-codex-connector`).
Their comments arrive as review threads, often minutes after CI has started, and
they keep coming after each push. A pull request merges only when CI is green
**and** no thread either bot started is open.

Their findings are worth the time. On the 500 pull requests merged between
February and December 2026 the two bots left 1,417 inline findings, and 744 of
those threads were never resolved. When the 182 unresolved P0 and P1 findings
were checked against main in December 2026, 56 were still real bugs. Most of
the rest had been fixed later without anyone closing the thread, which is how a
real one hides among them.

## The loop

1. **List the open threads** after the last push:

   ```bash
   uv run python scripts/review_threads.py <pr>
   ```

   It prints each open thread's id, bot, file and line, and the finding without
   its markup, and exits 1 while any is open. Run it again just before merging:
   a bot may have answered the last push after CI went green.

2. **Check each finding against the code**, not against the bot's summary of
   it. Read the lines it names and follow the failure path it describes to the
   end: who calls this, with what, and what the trader sees. A bot is often
   right about the symptom and wrong about the fix, and sometimes wrong about
   both (it misses a guard two calls up, or assumes several users on a
   single-user install). Apply **`verify`** before calling one fixed or not a
   bug.

3. **A valid finding** is fixed on the same branch with a test that fails
   without the fix (break it, watch it go red, restore). Keep the fix to the
   finding; an unrelated cleanup is its own pull request.

4. **Answer every thread**, then resolve it:

   ```bash
   uv run python scripts/review_threads.py --answer <thread id> \
     --reply "Fixed in 1a2b3c4: <what now happens>; a test covers <case>."
   ```

   For a finding that is wrong, the reply names the line that already handles
   it or the fact the bot missed: `Not a bug: services/x.py:120 refuses a
   non-object body before this line runs.` For one that is real but belongs in
   another change, say where it goes and open that change; do not leave it
   only in the thread.

5. **Push, wait for CI and the bots, and repeat** until the script prints
   `0 open review-bot thread(s)`. Then merge.

6. **Close the loop on the kind of mistake.** When a finding is of a kind seen
   before, add the rule where the next author will meet it: a lint rule or a
   test first, otherwise a line in `CLAUDE.md` or in the skill for that area
   (`broker-integration`, `react-audit`, `fd-audit`, `security-audit`,
   `verify`). The aim is for the bots to find less, not for us to answer more.

## What the bots found most, and where the rule now lives

| Kind of finding | Where it is prevented |
| --- | --- |
| A description that no longer matches the code (docs, changelog, skill, docstring, message) | `CLAUDE.md` Definition of done 6 |
| A test that cannot fail, or a missing one | `CLAUDE.md` Tests; `verify` rule 2 |
| An error turned into success, an empty list or a zero; a bulk action reporting success after a failure | `CLAUDE.md` Errors; `broker-integration` hardening checklist |
| A request field coerced (`bool("false")`), a non-object body, an unknown value mapped to a default | `CLAUDE.md` Errors; rule 15 |
| A missing or unreadable value replaced by a permissive default | `CLAUDE.md` rule 6 (fail closed) |
| A broker mapping that differs from the broker's API or from place_order | `broker-integration` |
| A race between a check and a write; a reconnect that leaves the old client running | `CLAUDE.md` Runtime Constraints race tests; `fd-audit` |
| Stale server state in a page, a save that can land out of order | `react-audit` |
| Streaming subscription bookkeeping | `broker-integration` references/streaming.md |
| A master contract or table deleted before its replacement was complete | `CLAUDE.md` Errors and rule 11 |
| A secret in a committed file or a log | `security-audit` |
| An order path that can change Live or Sandbox, or skip the limits on a modify | `CLAUDE.md` Invariants, the order path section |

## When a bot is wrong

Answer it anyway, with the reason, and resolve the thread: an open thread is
indistinguishable from an unread one. If the same false finding comes back on
every pull request in an area (for example eventlet rules applied to
`broker/*/streaming`, which `CLAUDE.md` exempts), add the exemption's sentence
where the bot reads it, the module docstring of that area.
