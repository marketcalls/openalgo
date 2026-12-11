# The Inbox shows what needs you, and routine results report into the bot's chat

The build contract for the third phase of the agent's routines work. Read
[`../55-agent/README.md`](../55-agent/README.md) first: its non-negotiables
still apply, and its **Inbox** and **Routines** sections describe the result
of this work. Where this document and the code disagree, the code is right
and this file is stale.

## The problem

Before this change the Inbox (`services/agent/inbox.py`, `ag_inbox`) kept one
line for every turn the server started: each routine run, each fired watch,
each check-back, with the answer cut to 600 characters. Beside those it kept
"Waits on you" lines for approvals, "Could not start" lines, and engine
re-test failures, and every line also went out as a bot report to the alert
channels ticked for the global "Bot reports" group.

So the Inbox was a feed. A routine that runs every five minutes buried the one
order that waited on the trader under a hundred results, the unread count
counted results nobody needed to act on, and a phone that received Bot reports
buzzed for every run. Approvals had no state of their own either: whether a
card could still be answered was worked out separately by the chat page (the
last stored `confirm` frame), by the engine registry (in memory), and by the
chat apps (a token table in memory), so the three could disagree.

What traders and investors need from a bot is the reverse: results where they
read the bot's work (its chat), and a short list of what waits on them, each
answerable where it is listed.

## Decisions

Agreed with the user before this was built. Each says why.

1. **The Inbox is "Needs you" only.** It lists order approvals; code, save and
   routine-resume confirmations; connector approvals; bot questions; a routine
   that could not start or failed (one item per failure streak, saying what to
   fix); an engine switched off by a failed re-test; a sign-in or connection a
   run waits on. Nothing else. *Why:* the count must mean "something waits on
   you now", or traders stop looking at it.
2. **Each item is answered in place.** Approve and Reject, or a question's
   choices plus a note, from the Inbox itself, through the same server path and
   checks the chat uses. After an answer the next item opens, or the list when
   none is left. *Why:* opening a chat, scrolling to a card and coming back is
   three steps a trader on a phone will not take for every approval.
3. **One needs-you model.** Approvals, confirmations, questions, sign-ins,
   failures and engine notices are rows of one table, `ag_inbox`. The chat,
   the Inbox and the chat apps all read it, and every answer settles the row
   with a compare-and-set. *Why:* three copies of "is this still open" is how
   a card gets answered twice or shows Approve after it expired.
4. **Results go to the bot's chat.** A routine run reports its final answer
   once into the chat it belongs to (the bot's main chat unless the routine
   chose another), as a normal bot message with a caption (routine name and
   time IST) and See run, which opens the run's own conversation. A fired
   watch and a check-back already answer in the chat they were set in, so they
   only stop leaving Inbox lines. *Why:* the chat is where a trader reads their
   bot; a results feed beside it duplicates every answer.
5. **Outside events and frequent routines get a results chat of their own.**
   A webhook or event routine, and a routine that runs more often than every
   15 minutes, reports into "<routine> · Results". *Why:* a chat a trader works
   in must not fill with machine traffic.
6. **Nothing is written into a chat while a turn runs there.** A report is
   held and written right after that turn, in the order the runs finished,
   before anything queued behind the turn, and it survives a restart. *Why:* a
   report landing between a question and its answer breaks both.
7. **Quiet runs stay silent.** A run whose answer's last line is `NOTHING NEW`
   posts nothing, counts nothing and notifies nothing; its card records
   "checked, nothing new". The run's opening teaches this, so an API model and
   an engine read the same words. *Why:* most monitoring runs find nothing, and
   a message saying so is noise.
8. **`NEEDS INPUT: <question>` asks the trader.** A run's last line in that
   form becomes a question item in the Inbox and a question in the results
   message, answerable in either. The answer reaches the bot in that chat,
   with the report as context. *Why:* a routine that needs a decision must be
   able to ask for it without a second tool.
9. **Per-routine "Also send to".** None, or any of Telegram, WhatsApp, Slack
   and Discord that are set up, replacing the global "Bot reports" group for
   results. The group itself becomes **Needs you** on the Alerts page: the
   phone pings for needs-you items. *Why:* a trader wants the 09:15 summary on
   Telegram and the every-minute check nowhere; one global switch could not say
   that. Pings stay for what needs the trader, and only for that.
10. **Delivery failure is its own status.** A send that fails is recorded on
    the run and on the routine (its reason, shown on the card), separate from
    run failure, and never counts toward the failure streak. *Why:* the bot did
    its job; a stopped Telegram bot is a different fix.
11. **Every delivered text is secret-redacted on the way out.** *Why:* a run's
    answer can quote anything it read, and a chat app is outside OpenAlgo.
12. **Run history lives on the routine's card** on the Automations page:
    status, time, nothing new / reported / delivered / delivery failed, See
    run. Never in the Inbox.
13. **Engines can ask.** `ask_trader` is offered to engines: when it is called
    the engine's turn ends normally on that result, the session is kept, and
    the trader's answer arrives as the next message. See **Engines ask**.

### Pending requests and a restart: ended, not restored

A pending approval or confirmation (`kind` `approval`) is **ended at restart**
with the line "It expired when OpenAlgo restarted, so nothing was done. Ask the
bot again." Every other item (a question, a sign-in, a failure, an engine
notice) stays open across a restart.

Why ended:

- An engine's call is parked inside the engine's process, and the process is
  gone after a restart. It cannot be restored on any engine.
- Every model kind gets the same behaviour (a foundation rule, held by the
  parity test). An API model's paused run could technically be resumed from
  agno's session store, but restoring it there and not on an engine would make
  the same card mean two things.
- An order approved hours after the bot proposed it, across a restart, is the
  riskier failure. Asking again costs one message.

Why the rest stay: a question is answered by the trader's next message, which
works the same after a restart; a failure, an engine notice and a sign-in
describe the state of something outside the turn, which a restart does not
change.

The chat reads the same rows: a stored `confirm` card offers Approve only while
its item is open, so after a restart it shows the same "expired" line.

## Data model

All columns are added by `upgrade/migrate_agent.py` (schema drift from the
models); the data steps are `upgrade/migrate_agent_needs_you.py`.

### `ag_inbox`: one item that needs the trader

Existing columns keep their meaning: `user_id`, `bot_id`, `conversation_id`
(cascade), `kind`, `origin`, `subject`, `text`, `link`, `created_at`.
`read_at` is no longer written: an item counts until it is settled.

| column | notes |
| --- | --- |
| `kind` | `approval`, `question`, `sign_in`, `failed` or `engine` |
| `state` | `open` or `settled`. The model's default is `open`; the database default is `settled`, so the rows from before this change (results, old approvals) never show as open |
| `card` | JSON: what the item shows and what answering it sends (below) |
| `run_id` | the API run or engine turn a request belongs to |
| `request_id` | an engine request's id, or a question set's id |
| `routine_id` | the routine an item came from, for a failure streak and the routine card |
| `expires_at` | an engine request's deadline (UTC) |
| `settled_at`, `settled_by`, `outcome` | when and how it ended: `trader`, `routine`, `timeout`, `turn_end`, `restart`, `resolved` (fixed elsewhere), `dismissed`; `outcome` is the sentence shown for it |

Indexes: `ix_ag_inbox_open (user_id, state, id)` serves the list and the
count; `ix_ag_inbox_run (run_id)` and `ix_ag_inbox_routine (routine_id)` serve
the lookups by run and by routine. A trader keeps the newest 200 settled items;
open items are never pruned.

`card` by kind:

- `approval`: `{"source": "api" | "engine", "session_id", "requirements": [...]}`
  for an API run (each requirement as the `confirm` frame carried it:
  `tool_call_id`, `tool_name`, `args`, `missing`, `summary`), or `{"source":
  "engine", "kind", "tool", "server", "args", "summary", "missing", "paper"}`
  for an engine request.
- `question`: `{"questions": [...]}` in the `ask_trader` card's shape, and
  for a routine's `NEEDS INPUT` the report it came with (`report`, `run`).
- `failed`, `engine`, `sign_in`: `{"fix": "<page>"}` where there is a page to
  open.

### `ag_routine_run`: how a run reported

| column | notes |
| --- | --- |
| `report` | `quiet` (NOTHING NEW), `held` (waiting for its chat), `posted`, `asked` (posted with a question), `none` (nothing to post) |
| `report_text` | what the run found; kept after it is posted, as the chat's prompt reads the newest reports from it |
| `report_to` | the chat it reports into |
| `report_message` | the message it posted |
| `finished_at` | when its turn ended: held reports are written in this order |
| `sent` | JSON, one entry per "Also send to" channel: `delivered` or the reason it failed |

Index `ix_ag_routine_run_report (report, finished_at)` serves the held queue.

### `ag_routine`

- `options.send_to`: the channels a routine's results also go to, a list of
  `telegram`, `whatsapp`, `slack`, `discord`; empty for none. Only a channel
  that is set up may be chosen.
- `options.report_to`: `main` (the default), `results`, or a chat id.
- `delivery_error`, `delivery_failed_at`: the newest send failure and when;
  cleared by the next send that goes through.

### `ag_conversation`

- `kind`: null for a chat a person works in; `main` (one per bot: where its
  routines report); `results` (one per routine that reports apart); `run` (a
  routine run's own chat). Run chats are left out of the sidebar list; See run
  and the routine card open them.
- `routine_id`: the routine of a `results` or `run` chat.

## How it works

### Opening an item

- **An API approval**: a turn whose stream ends on a `confirm` frame opens one
  `approval` item for the paused run, from the stream's own end and before the
  turn reads as answered, unless a routine that trades on its own approved the
  calls itself.
- **An engine approval**: the bridge opens one item per request as it parks
  the call (`bridge_host._park`), without a ping; the turn pings it once its
  stream shows it still waiting, so a call a trading routine allows itself
  pings nobody. Every end of the request (answer, routine, timeout, turn end)
  settles it in the bridge worker (`_finish_decided`), and an answer from the
  Inbox settles it before it returns. A turn the server started waits for an
  answer from the Inbox until the request expires (`live_turns`
  `waits_unwatched`), where a chat turn nobody follows is given up.
- **A question**: a turn that showed an `ask_trader` card opens a `question`
  item for it; a routine run whose last line is `NEEDS INPUT:` opens one for
  its report.
- **A sign-in**: a server-started turn that showed a connector's sign-in card
  opens a `sign_in` item linking to the connector's page; the connector's
  sign-in settles it.
- **A failure**: a routine run that could not start or failed opens one
  `failed` item for the routine, or refreshes the open one (one per streak); a
  run that goes well settles it. A check-back that failed opens its own.
- **An engine**: a failed re-test opens an `engine` item; a Test that passes
  settles it.

Each opening emits `agent_inbox` and publishes a `NeedsYouEvent` for the
alert channels ticked for **Needs you**; a refreshed failure item does not ping
again.

### Answering an item

`services/agent/inbox.py` holds the gate. Every answer, from the chat page, the
Inbox or a chat app, goes through it:

1. The item is read for the trader; another trader's item is 404.
2. It must be open: a settled one is 409 with its outcome ("It was answered
   in the chat", "It expired when OpenAlgo restarted").
3. Approve is refused (409) while the call lacks an argument, as the chat's
   card refuses it.
4. The answer is dispatched:
   - API approval: `_resume_paused_run`, the core of `/chat/confirm`, which
     settles the item with a compare-and-set before it resumes (a second
     resume gets 409) and passes only the cards that were shown whole
     (`approved_cards`).
   - Engine approval: `engines.approvals.answer`, whose lock is the one-shot
     gate for the parked call; its end settles the row.
   - Question: the `Q:` and `A:` message is sent into the item's chat as the
     trader's own words, through the chat's own path (a new turn, or the queue
     when the chat is answering). Any message the trader sends in that chat
     settles its open questions.

A turn the Inbox starts (an approved run resumed, an answer sent as the next
message) runs on its conversation's own surface, read from the stored row, and
goes on with nobody following it (`live_turns.go_on_unfollowed`): a chart
panel's turn would otherwise stop the moment the Inbox closes its response.

### The Trading page's panel

The panel beside the chart (`components/trading/AgentPanel.tsx`, surface
`chart`) is one more place a turn is asked, not a second model:

- Its turns go through the same `_stream_response`, so a paused order, a
  confirmation and a question open the same items, in the same table, through
  the same gate as a chat's.
- Each listed item carries its conversation's `surface`. The Inbox links a
  `chart` item to `/trading?agent_chat=<id>`, which opens the panel on that
  conversation (`storedThread.useOpenStored`); every other item opens in the
  Agent chat.
- An item answered in the Inbox clears in the panel, and one answered in the
  panel clears in the Inbox: the panel and the Agent chat both watch the
  Inbox's list (`storedThread.useAnsweredElsewhere`), and when an item of the
  conversation on screen settles while its card still waits there, they read
  the conversation again and follow the turn the answer started.
- Routine results never go to the panel: a report's target is always an Agent
  chat (`reports.target` passes over a chosen conversation of another
  surface).
- The engine step that ends a turn on `ask_trader` is the bridge's, whatever
  the surface; the panel turns `ask` on once engines answer there.

### Reporting a run

`services/agent/reports.py`:

1. When a routine run's turn ends without waiting on the trader (the first
   such end; later turns in the run's chat report nothing), the answer is
   read: its last line `NOTHING NEW` makes it quiet; a last line
   `NEEDS INPUT: <question>` makes it a question. A code run's printed output
   is read the same way; a code run that printed nothing stays `ran` as
   before.
2. Quiet: the run records `quiet`. No message, no item, no ping, no send.
3. Otherwise the run's target chat is resolved (results chat for a webhook,
   event or frequent routine; else `report_to`; else the bot's main chat), the
   report is held on the run row, and the "Also send to" channels are sent the
   report (redacted) on a worker.
4. Held reports are written by `flush(chat)`: right after a turn ends in that
   chat (before its queue is drained), on each clock tick, and at start. A
   chat with a turn running is skipped. The write is a compare-and-set from
   `held`, oldest `finished_at` first.

The posted message is `role` `assistant` with a `report` notice: routine id
and name, run id, the run's chat, its time, and the question when it asks.

**The report reaches the bot as outside text.** The message is not in the
model's session (agno replays its own store; an engine resumes its own
session). The chat's next turns carry a `REPORTS IN THIS CHAT` prompt section
with the newest three reports, each in an `<outside_event>` block, so an
answer to `NEEDS INPUT` reaches the bot with the report in hand and the bot
never reads a run's words as its own.

### Delivery

`services/agent/report_delivery.py` sends a report to each channel in
`send_to` and records the outcome on the run and, for a failure, on the
routine. Telegram goes to the linked accounts with alerts on, WhatsApp to the
paired number, Slack and Discord to their saved webhook, waiting for the
answer. A channel switched off on the Alerts page, or not set up, is a
delivery failure with that reason. Text is laid out for a phone
(`chat_markdown`) and passed through `outbound.redacted` first.

### Engines ask

`ask_trader` is offered to engines (`ToolkitSpec.engines` is `True`). Its
result tells the engine its turn ends with the questions, and from that result
on the bridge refuses every other call of the turn (`bridge_host.ASKED_TEXT`),
gated or not, so the engine cannot act before the trader picks. The engine
then ends its turn itself, as a finished turn and not a stop, so its session
is whole and kept for the next turn. The question card is shown and the
`question` item opened exactly as on an API model, and the trader's answer is
the next message, which resumes the session.

Why not close the CLI as soon as the result is delivered: a CLI killed right
after a tool result may not have stored that result in its session yet, and
neither Claude Code nor Codex promises to repair a session with a tool call
and no result when it is resumed. Refusing every further call keeps the safety
property (nothing runs on the trader's behalf) without that risk; the cost is
that an engine that ignores the result may write a few more words, which the
chat shows as it shows any reply. A call the engine sent in the same message
as the questions, before their result, is not refused: it is handled as any
call is, so a read runs and a gated call waits for the trader.

`ask_trader` stays in `bridge_tools.ALWAYS_LOADED`, so Claude Code is sent it
whole, as an API chat is: behind a lookup an engine may ask in plain words instead,
and a run nobody follows then opens no question item. Its listing was trimmed
from 1,360 to 1,066 characters (the field descriptions a name already says, and
the `Q:` and `A:` answer format, which its result now gives), which every API
chat request saves too. The tools Claude Code is sent whole measure 23,079
characters with it, against 22,013 without it, so their ceiling in
`test_agent_prompt_size.py` rises from 23,000 to 24,000, the measure plus 4
percent as that file's rule sets.

## Migration

`upgrade/migrate_agent.py` adds every column and index from the models.
`upgrade/migrate_agent_needs_you.py`, run after it and after
`migrate_alert_channels.py`, is idempotent:

1. Old lines need nothing: the new `state` column's database default is
   `settled`, so every row from before reads as settled. Nothing is deleted.
2. Bot reports: for each alert channel whose stored groups include
   `bot_reports`, the group is renamed `needs_you` (kept ticked), and when the
   channel is on, every routine gets that channel in `options.send_to`, so
   nobody silently loses the routine results they received before. A channel
   nobody changed (no stored row) receives every group by default, so its
   routines get it too.
3. Run chats: each `ag_routine_run.conversation_id` marks its chat `kind`
   `run` with the routine's id.

Running it twice changes nothing the second time.

What is not carried over: check-back and watch results no longer reach a phone.
Their answers are in the chat they were set in, and a question or approval in
them still pings through Needs you.

## Security

- **A run's output is outside text.** It reaches another chat as a report,
  never as the bot's own words replayed into a session; the model reads it only
  inside `<outside_event>`. A code run's output keeps its existing
  `<outside_event>` wrapping in the run's own chat.
- **The Inbox refuses what the chat refuses.** One gate: ownership, open state,
  missing arguments, one-shot settle, expiry, `approved_cards`.
- **Chat apps approve only what they show in full** (the rules of the chat
  apps' approvals are kept): a call whose arguments do not fit, a routine's
  code and every save are approved in OpenAlgo only.
- **Outbound redaction.** Every text sent to Telegram, WhatsApp, Slack or
  Discord for a report or a needs-you ping passes `outbound.redacted`: the log
  redactor's `KEY=value`, bearer and URL credential rules, the audit
  redactor's key shapes, and long hex strings. A redactor that fails sends a
  fixed line instead of the unscanned text.
- **Fail closed.** An approval whose item could not be stored cannot be
  approved; a gate that cannot read the item refuses.

## Tests

- `test/test_agent_inbox.py`: one source (chat, Inbox and chat apps read the
  same rows), the gate refuses settled, foreign, missing-argument and expired
  items, a second answer is 409, items settled elsewhere leave the list, the
  list and count read on the index (`EXPLAIN QUERY PLAN`), restart ends
  approvals and keeps the rest.
- `test/test_agent_reports.py`: quiet runs post nothing, notify nothing and
  record nothing new; a report is held while the chat answers and written
  after it, in finishing order, across a restart; webhook, event and frequent
  routines report into their results chat; `NEEDS INPUT` opens a question
  whose answer reaches the chat; no result ever opens an item; the reports
  section wraps reports as outside text.
- `test/test_agent_report_delivery.py`: "Also send to" sends only to the
  routine's channels, redacted; a failed send is recorded on the run and the
  routine and does not count toward failures.
- `test/test_migrate_agent_needs_you.py`: the migration's three steps, run
  twice.
- `test/test_agent_flagship_parity.py`: an engine is offered `ask_trader`, and
  the same answer path and report rules hold for every model kind.
- Frontend: the Inbox answers in place and opens the next item; a report shows
  its caption and See run; the routine card shows report and delivery states;
  a chart item links to the Trading page, whose panel opens the conversation
  and reads it again when its item is answered in the Inbox.
- The chart surface is in the needs-you tests where it applies: a panel turn
  that pauses or asks opens its item, the Inbox resumes it on the chart and it
  goes on unfollowed, reports never reach a panel or voice conversation, and
  the bridge's ask step holds on the chart surface too.
