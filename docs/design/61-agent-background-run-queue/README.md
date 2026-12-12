# 61. Agent background run queue

The agent starts work on its own: routines (AI, code and check), check-backs,
fired price and order watches, the runs a webhook call or an OpenAlgo event
asks for, and the safety Test of an engine whose program changed. This design puts every one of those starts behind one bounded queue,
so they can never start an unbounded number of threads and processes, and can
never take the place of the trader's own chats.

A trader asked it plainly: "Every routine is running as a separate thread?
this will create too many threads".

## The problem

### One clock starts everything

`services/agent/clock.py` ticks every 15 seconds (sooner when its bell rings
for a webhook call or an event). Each tick checks the price watches, then calls
`routine_calls.start_waiting`, `check_backs.run_due` and `routines.run_due`,
and each of those starts everything it finds due, one after another, in the
same tick, with no limit of its own. A started run is a turn through
`blueprints/agent.py:start_unattended_turn`, `_start_server_turn` and
`_with_stream_slot`, or a code run handed to the `agent-routine-code` pool.

### What one running run costs

Measured on the development server (every thread real) with the offline
fakes the test suite uses: a stand-in model for an API turn, the Claude Code
fake (`test/fixtures/engines/fake_claude.py`) for an engine turn, and
`routine_code.run` for a code run. Threads are named threads in the process;
processes are the server's child processes, counted with `psutil`.

| run kind | threads while it runs | processes while it runs | left after it ends |
| --- | --- | --- | --- |
| API model turn | 2: the drive (`agent-turn-<chat>`) and the producer (`agent-run`) | 0 | nothing |
| 5 API model turns at once | 10 | 0 | nothing |
| engine turn (Claude Code fake) | 4 of its own: the drive, `engine-<kind>-out`, `engine-<kind>-in`, `engine-egress`; and the first engine turn starts the bridge's 5 shared threads (`engine-bridge`, `engine-bridge-call-1` to `-4`), which stay for the life of the process | 6 on Windows (the CLI's launcher: `powershell.exe`, `conhost.exe`; the CLI; the bridge child it mounts; each Python through the venv launcher, which starts a second process); on Linux the CLI and its bridge child, 2 | the 5 shared bridge threads only |
| code run, or a check's Python | 3: the pool worker (`openalgo-agent-routine-code`) and two output readers (`openalgo-routine-output`), plus a short-lived input writer | 3 on Windows (the venv launcher, Python, `conhost.exe`); 1 on Linux | nothing |

A real Claude Code adds its own Node.js children to the engine turn's tree;
a real Codex runs one app-server process. Under eventlet the drive is a
greenlet, not an OS thread; the producer, the engine threads, the readers and
every process are real in every worker.

### What happens when many come due at once

| run kind | at once, before this change |
| --- | --- |
| API model turns | unbounded under eventlet (the default, about 4,75,000 installs) and on the development server: 20 routines due at 09:20 start 20 turns, 40 threads, in one tick. Under gthread, 6, and that cap (`MAX_CONCURRENT_STREAMS`) is shared with the trader's chats. |
| engine turns | 2 (`engines/run.py:MAX_ENGINE_PROCESSES`), shared with the trader's engine chats |
| code runs and checks | 4 (`routine_jobs.RUNNING_AT_ONCE`) |

Two failures follow:

- **Unbounded threads.** Under eventlet and the development server nothing
  caps background turns at all.
- **Background work crowds out the trader.** Under gthread, routines due
  together take every stream slot and the trader's chat is refused with
  "Several answers are already being written". On any worker, two background
  engine turns take both engine slots and the trader's engine chat is refused
  with "Two engine replies are already running". A refused background start is
  retried on the next tick, so the refusals repeat.

What already holds, and stays: a routine never overlaps itself (a time that
comes while its previous run is starting or answering is skipped with that
reason); a routine starts at most its daily limit of AI runs
(`routine_limits`, 24 by default); a schedule's floor is one minute; and every
start is a compare-and-set claim in the database, so a time or a call runs at
most once.

## Decisions

1. **One queue for every server-started run**
   (`services/agent/run_queue.py`): routines of every kind, check-backs, fired
   watches, webhook and event runs, Run now, and an engine's safety Test after
   an update. The clock collects what is due from its four sources
   (`routines.due_work`, `check_backs.due_work`, `routine_calls.due_work`,
   `engines.retest.due_work`) and offers it to the queue in one pass, ordered
   by due time.
2. **The database is the queue.** A run that finds no free slot is not claimed:
   it stays due exactly as it was (a scheduled time with no run row, a
   `waiting` call or event run, a `pending` check-back) and is offered again
   on the next tick. Only how long each run has waited and where it stands are
   kept in memory. The claims stay compare-and-set, so a restart neither loses
   a queued run nor starts one twice.
3. **Small fixed caps, in every worker mode,** as named constants in
   `run_queue.py`. They count runs, not threads, so they hold whatever a run
   costs.
4. **The trader's chats keep their own slots.** A background turn is counted
   under its own stream kind (`agent_background`), never against
   `MAX_CONCURRENT_STREAMS`, and a background engine turn is counted apart
   from the trader's engine turns in `engines/run.py`. A chat never waits on
   the queue.
5. **Waiting is bounded.** A run that waits `MAX_WAIT` for a slot, or a
   scheduled routine whose next time comes while its earlier time waits, is
   recorded skipped: "Skipped: it waited too long behind other runs." It is
   never run late against market data that moved on.
6. **Starts are spaced** `START_SPACING` apart, so ten routines due at 09:20
   do not reach the broker and the model in the same second.
7. **No new setting.** The caps protect the process, not a preference, and a
   trader cannot judge a thread budget from the page. The daily limit on AI
   runs stays the trader's own control over how often a routine runs.

## Caps

| constant | value | why |
| --- | --- | --- |
| `MAX_AI_TURNS` | 2 | background AI turns at once, API models and engines together. Two keeps the background below the trader's own 6 stream slots under gthread with room to spare, and a routine's turn takes one to three minutes, so ten routines due together all start within the wait bound |
| `MAX_ENGINE_TURNS_PER_KIND` | 1 | one background turn per engine (Claude Code, Codex): each engine's CLI runs one signed-in account, and two of its own processes at once from the background only race each other for its rate limit |
| `MAX_ENGINE_TURNS` | 2 | background engine processes in all; equal to `MAX_AI_TURNS` today, kept apart so raising one does not raise the other |
| `MAX_CODE_RUNS` | 2 | code runs and checks running their Python at once; each is a process with its own memory cap (`routine_code.MEMORY_MB`, 1 GB unless `STRATEGY_MEMORY_LIMIT_MB` says otherwise), so two bound what the background's code may take |
| `START_SPACING` | 3 seconds | the least time between two background starts |
| `MAX_WAIT` | 10 minutes | the longest a run waits for a slot; the same bound a webhook or event run already had (`routine_calls.WAIT_LIMIT`) |

At most, then, the background holds 2 AI turns and 2 code runs: under the
development server or gthread about 4 to 8 turn threads and 6 code-run
threads, and on Linux 4 engine processes (2 CLIs and their bridges) and 2 code
processes, however many routines come due.

## How a run starts and holds its slot

- **A pass.** `run_queue.offer(read_due, now)` first frees the slots of turns
  that ended (a safety net for the call below), notes how far it has seen,
  then reads what is due with `read_due` and takes it earliest first. For
  each: give it up when it has waited `MAX_WAIT`; leave it when it may not
  start yet (a call's run whose routine's previous run still answers, or
  whose day cannot be counted: it keeps its place and what it carries, and
  waits for no slot); hold it when the last start was under `START_SPACING`
  ago; otherwise take a slot of its lane and call its `start`, which claims
  it in the database and starts it. No free slot: it is held. Works of
  another lane, or an API turn behind a held engine turn of a busy engine,
  may still start, so one full lane never stalls the other. A run of the
  offered sources that the read did not find is no longer due and stops
  waiting, unless it was given back after the read began (below).
- **Engines are read before the start.** An AI work names its owner (its user
  and bot, or its chat). When the AI lane has room, the queue asks
  `blueprints.agent.background_engine` which engine that owner's turn runs on
  (the same choice `_turn_bot` makes for the turn), so it counts the engine
  caps before the start. `engines/run.py` enforces the same caps again at the
  claim of the process, so a model changed between the two, or a CLI still
  being reaped after its turn ended, can never exceed them: that start is
  refused as busy and waits.
- **A turn holds its slot until it ends.** The start calls the turn starter
  through `Slot.starter`, which, when the turn starts, makes the slot follow
  that very turn; a turn holds one slot at most. `live_turns` marks a turn
  begun with an `unattended` origin as background and calls back with the
  turn when it finishes, and its slot is freed then. A routine's run that
  approved its own order calls resumes as a new background turn in the same
  chat before the first finishes, holding no slot of its own, so the slot
  passes to it. Any other turn there holds its own slot, or none, as the
  trader's queued question sent after it does, so the first turn's slot is
  freed when the first turn ends.
- **A turn waiting on the trader keeps its slot.** An engine turn that asks
  the trader to approve an order or a connector call waits mid-turn: its CLI
  process is alive and waiting, and the one-per-engine cap exists to bound
  exactly those processes, so its slot is not freed. It holds the slot until
  the request is answered or expires (`engines.approvals`
  `ENGINE_REQUEST_TIMEOUT_S`, 300 seconds), and then until the turn ends.
  Other routines on that engine wait behind it meanwhile, and one that waits
  `MAX_WAIT` is skipped as any run is. The routine's card says "Waiting for
  your approval in the Inbox" rather than a place in line while the request
  waits.
- **A code run holds its slot until its job ends.** `routine_jobs.start` keeps
  the slot and its job frees it in a `finally`. The pool has `MAX_CODE_RUNS`
  workers. A check that finds something wakes the bot: that turn takes an AI
  slot of its own. With none free, or that turn refused as busy, the check
  does not run again: what the check found (`routine_jobs.Woken`) waits with
  the run in the queue, in the AI lane (`run_queue.handing_back`). The place
  is taken before the run gives its time back, so a pass that reads the run
  due finds the findings; it counts as noted only once the run is due again,
  so a pass whose read began before then keeps it rather than drop it as no
  longer due, whichever thread the check's job ends on. On each tick the run
  is offered as a turn, not a check, and
  when a slot frees it starts with the kept findings, its opening saying how
  late it started. Its wait counts from when the check found something; past
  `MAX_WAIT` it is skipped like any run, and a page check's new text is not
  kept, so the next run sees the change. Run now's check that finds no AI
  slot free is recorded skipped with why, as nothing offers it again.
- **An engine's safety Test after an update is an engine turn the server
  starts by itself.** `engines.retest` offers it as AI work on that engine, so
  it takes a background engine slot (its process claim is a background one,
  `TurnRequest.background`) and never one of the trader's. It waits in line
  like a routine's turn on that engine, holds its slot until the Test ends,
  and is never skipped for waiting: nothing it does depends on when it runs,
  and the engine answers no chat until it has, so it keeps its place,
  earliest first from when it came due. A chat refused for the changed
  program starts it at once when a background engine slot is free, as Run
  now does, and is told it waits otherwise.
- **A freed slot rings the clock's bell** when anything waits, so the next run
  starts at once rather than on the next tick; a pass that left a run waiting
  only for the spacing has the clock tick again when the spacing ends.
- **Run now** takes a free slot at once, ahead of what waits: the trader is
  looking at it. With none free it answers 429 with a sentence saying so.

## What waits, and for how long

- A scheduled routine's time waits as itself. When its next time comes first,
  the earlier time is recorded skipped with the waited-too-long reason, and
  the newer time waits in its place.
- A webhook or event run waits as its `waiting` row, as before; one waiting
  past `MAX_WAIT` from when it came is now recorded skipped with the same
  reason, not failed, so it does not count toward the three failures that
  space a routine out.
- A check-back or a fired watch waits as its `pending` row; past `MAX_WAIT` in
  the queue it is failed with "Not started: it waited too long behind other
  runs." and leaves its inbox line, as a check-back that could not start
  does. One put off because its chat was
  answering keeps its row with a later time, and waits afresh from it: only a
  scheduled routine's newer time replaces the one that waited.
- What was true stays true: a routine whose previous run is still going is
  skipped with "the run before it was still answering"; the daily limit on AI
  runs skips with its own reason; a time more than 12 hours late is missed.

## Visibility

- **The Automations page** reads `queued` on each routine in
  `GET /bots/<id or all>/routines`: null, or `{"ahead": N, "line": "Waiting for
  a free slot (N ahead)"}`, where N counts the runs of the same lane waiting
  for a slot before it, or `{"ahead": null, "line": "Waiting for your approval
  in the Inbox"}` while its running turn waits on the trader. A run waiting
  only for the spacing between starts has no place in line, so two routines
  due in the same minute do not flash "(0 ahead)".
  The line shows on the routine's card and under its row in every list, All
  bots included, in `muted-foreground`, which is readable in light and dark,
  and it wraps at 400 px. The queue sends `agent_routines` once per pass, and
  once per hand-back outside a pass, when a routine's run began to wait,
  moved up in line or stopped waiting, and `live_turns` sends it when a
  background turn begins or stops waiting on the trader, so the page reads it
  again then rather than on a timer.
- **Diagnostics.** `GET /admin/api/system` (the admin runtime report, beside the
  stream counts) carries `agent_background_runs`: running AI turns, running
  engine turns by engine, running code runs, queued runs by lane, and the
  caps.
- **The log** says once, when the queue first fills, how many run and how
  many wait; it says it again only after the queue has emptied.

## Restart

Nothing about the queue is stored, because nothing needs to be. A run that
waited is unclaimed in the database, so after a restart it is found due and
runs once. A run that was `starting` when OpenAlgo stopped is failed at the
next start, as before, because it may have started. A run's wait starts again
from zero after a restart: how long it had waited lived in memory, and this is
accepted, since a stop already shows in the late-run rules. A check's kept
findings are lost the same way, so its check runs again when its time is
offered after the restart. The late-run rules that apply to any run after a stop (the
opening says how late it started; a routine that trades on its own waits for
approval when more than 5 minutes late; more than 12 hours late is missed)
apply as before.

## Eventlet, gthread and the development server

- **The caps hold in all three.** They count runs in memory, so they do not
  depend on the worker.
- **Eventlet** (the default): the queue starts no thread or greenlet. Its lock
  is a real lock (`utils.real_threading`) whose critical sections are dict
  arithmetic only, so a greenlet never waits on it beyond that; the database
  and engine reads happen outside it. The finish call from `live_turns` runs
  on the turn's drive greenlet and the slot release from a code run on its
  pool greenlet. Behaviour is unchanged except the cap itself: what used to
  start at once beyond the cap now starts as slots free. This is the one
  place a trader can notice a change under eventlet, and it is the change
  asked for.
- **gthread**: every check that decides a slot and the take of that slot happen
  under the one lock (claim under the lock that checks), so threads releasing
  and claiming together neither lose nor double a slot. Background turns no
  longer count against the 6 chat streams, because a background turn holds no
  request thread: its response is closed at once and only its drive runs.
- **The development server** behaves as gthread, with every thread real.

## What changes for the trader

- Many routines due together start a few seconds apart, two AI runs and two
  code runs at a time, instead of all at once.
- A routine waiting for a slot shows "Waiting for a free slot (N ahead)" on its
  card and in the list, and the count goes down as runs ahead of it start.
- A run that waits more than 10 minutes, or past its routine's next time, is
  skipped with "it waited too long behind other runs".
- Their own chats, API or engine, are never refused because of routines.
- Run now, with every background slot taken, says so and asks to try again.

## Tests

`test/test_agent_run_queue.py`, `test/test_agent_run_queue_resources.py`,
`test/test_agent_run_queue_eventlet.py` and
`test/test_gthread_agent_run_queue.py`:

- 20 routines due in the same tick start at most the caps, the rest queued in
  due order, and start as slots free.
- The caps hold under eventlet (in a monkey-patched subprocess, with the hub
  kept alive), under gthread (many threads offering and releasing at once,
  barrier-synchronised) and on the development server.
- A trader's chat starts, API and engine, while every background slot is full.
- A check that found something runs once while its turn waits several ticks
  for an AI slot, and its turn starts with the findings; past the bound it is
  skipped, still having run once.
- An engine's safety Test waits for a background slot like a routine's turn,
  keeps its place past `MAX_WAIT`, runs while the trader's engine slots are
  all taken, and its process is a background one, so the trader's slots stay
  free while it runs.
- A restart with queued work runs each queued run once.
- Work that waits too long, or past its routine's next time, is skipped with
  its reason; a webhook run waiting past the bound too.
- Starts are spaced, and the clock wakes for the next one.
- The page is told each time a routine's place in line changes, once a tick,
  and not on a tick that changed nothing; a run waiting only for the spacing
  has no place, and a run given back takes its real place; a routine whose
  turn waits on the trader says so instead; the card and the All bots rows
  show the line (`AutomationPanel.test.tsx`, `AutomationsPage.test.tsx`).
- A check whose job ends after a tick read what is due, or as a tick reads
  while it gives its run back, keeps its findings and runs once; a call's
  check run behind its routine's previous run keeps its findings too.
- A turn's slot is freed when that turn ends, though another background turn
  runs in its chat; a turn that resumes it there inherits it.
- The engine caps (one per engine, two in all) and the code cap hold, at the
  queue and at the engine claim.
- No thread or child process is left after runs end: real threads and child
  processes are counted before, during and after an API turn, an engine turn
  and a code run.
