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
| `routine_id` | the routine an item came from, for a failure streak and the routine card; every item opened in a run's own chat carries it, so deleting the routine settles them |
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
- `question`: `{"questions": [...], "trading": bool}` in the `ask_trader`
  card's shape, with the trading switch its turn was asked with, which an
  answer from the Inbox asks with too; for a routine's `NEEDS INPUT`, the
  report it came with (`report`, `run`) instead of `trading`.
- `failed`, `engine`, `sign_in`: `{"fix": "<page>"}` where there is a page to
  open.

### `ag_routine_run`: how a run reported

| column | notes |
| --- | --- |
| `report` | `quiet` (NOTHING NEW), `held` (waiting for its chat), `posted`, `asked` (posted with a question), `none` (nothing to post) |
| `report_text` | what the run found; kept after it is posted, as the chat's prompt reads the newest reports from it |
| `report_question` | what its `NEEDS INPUT` line asked, which the written report opens as a question item |
| `report_to` | the chat it reports into |
| `report_message` | the message it posted |
| `finished_at` | when its turn ended: held reports are written in this order |
| `sent` | JSON, one entry per "Also send to" channel: `delivered` or the reason it failed |

Index `ix_ag_routine_run_report (report, finished_at)` serves the held queue.

### `ag_routine`

- `options.send_to`: the channels a routine's results also go to, a list of
  `telegram`, `whatsapp`, `slack`, `discord`; empty for none. Only a channel
  that is set up may be chosen.
- `options.report_to`: `main` (the default), `results`, or a chat id. A new
  chat id is refused when it is saved unless it is one of the routine's bot's
  own Agent chats: a Trading page chat, another bot's chat, a run's chat or one
  that is gone each say why and what to choose instead
  (`routines.check_report_chat`).
- Deleting a routine is one statement that also checks the routine is still
  the one its delete card showed (`agent_db.delete_routine(unchanged=...)`);
  one changed after the card passed is kept. Its open items, approvals of its
  runs included, are settled.
- `delivery_error`, `delivery_failed_at`: the newest send failure and when;
  cleared by the next send that goes through.

### `ag_check_back` and `ag_watch`

- `options.send_to`: the channels a check-back's or a watch's answer also goes
  to, as a routine's. A watch defaults to the chat apps paired to its bot, since
  a price alert is time-critical; a check-back defaults to none, since it
  continues its chat. Either one set from a chat a chat app's messages go to
  also goes back to that app. The bot sets and changes it with the tools'
  `send_to` and `change`, and the trader with the menu on its row above the
  composer (`PATCH .../check-backs/<id>` or `.../watches/<id>`); a fired watch
  hands its options to its check-back. Check-backs and watches are listed
  there, not on the Automations page.
- `ag_check_back.sent`: JSON, one entry per channel: `delivered` or the reason
  it failed.

### `ag_conversation`

- `kind`: null for a chat a person works in; `main` (one per bot: where its
  routines report; a deleted bot's chats move to the built-in bot with this
  kind cleared, so its main chat never becomes the built-in bot's); `results` (one per routine that reports apart); `run` (a
  routine run's own chat). Run chats are left out of the sidebar list; See run
  and the routine card open them.
- `routine_id`: the routine of a `results` or `run` chat.

## How it works

### Opening an item

- **An API approval**: a turn whose stream ends on a `confirm` frame opens one
  `approval` item for the paused run, from the stream's own end and before the
  turn reads as answered, unless a routine that trades on its own approved the
  calls itself.
- **An engine approval**: the bridge settles a request a trading routine's
  allowance covers as it parks the call (`bridge_host._park`,
  `routine_trading.allowance_for`), and opens an item, without a ping, only for
  one that still needs the trader; the turn pings it once its stream shows it
  still waiting. A call a trading routine allows itself never shows in the
  Inbox. Every end of the request (answer, routine, timeout, turn end)
  settles it in the bridge worker (`_finish_decided`), and an answer from the
  Inbox settles it before it returns. A turn the server started waits for an
  answer from the Inbox until the request expires (`live_turns`
  `waits_unwatched`), where a chat turn nobody follows is given up.
- **A question**: a turn that showed an `ask_trader` card opens a `question`
  item for it, with the turn's trading switch; a routine run whose last line
  is `NEEDS INPUT:` opens one for its report.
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
again. An item a deleted routine's run leaves after the delete is stored
already settled ("The routine was deleted.") and pings nobody. Only items whose
origin is the routine are settled so: a turn the trader starts in that run's
chat afterwards opens its items as usual.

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
     when the chat is answering). It trades only when the turn that asked did,
     as the item's card says: the switch the client sends, which must be true
     or false (400 otherwise), may turn trading off, never on. Any message the
     trader sends in that chat settles its open questions.

A chat app shows the gate's own refusal ("This request was already answered",
"Your answers could not be read") instead of a generic line. A refusal that may
pass (a store that could not be read, a stream slot still taken, OpenAlgo still
starting) keeps the buttons, so the trader can press again; any other ends
them.

A routine report's question sent to Telegram or WhatsApp says that the next
message there answers it. That message, within 30 minutes and while the item is
open, goes through the same gate into the chat the report is in (not the chat
app's own chat), and the reply is followed back to the app as any of its turns
is; it may trade only when both the pairing and the question allow it. Only a
pairing that talks to the report's bot answers it: another bot's pairing sends
its message to its own chat and the question waits for the next one, and this
is checked first, even before the question's item opens. A reply that comes
before the item opens (the chat was still answering, or the report is being
written) is told so ("Send your answer again in a minute") and the question
stays held. A report that asks is marked `asked` only once its item is open,
and `agent_db.coming_question` reads a question as on its way while its report
is `held` or `posted`. A turn that cannot start opens the item again and keeps
the question for the next message. A question held again keeps the 30 minutes
it was first given, and never replaces a newer question held meanwhile.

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
- Each listed item carries the `surface` its conversation is answered on
  (`agent_db.answered_on`). The Inbox links a `chart` item to
  `/trading?agent_chat=<id>`, which the Trading page hands the panel as its
  `openConversation`; every other item opens in the Agent chat.
- An item answered in the Inbox clears in the panel, and one answered in the
  panel clears in the Inbox: the panel and the Agent chat both watch the
  Inbox's list (`storedThread.useAnsweredElsewhere`), and when an item of the
  conversation on screen settles while its card still waits there, they read
  the conversation again and follow the turn the answer started.
- Routine results never go to the panel: a report's target is always an Agent
  chat. A panel chat is stored as the built-in bot's chat opened on trading,
  so `reports.target` and the "report to" check both ask
  `agent_db.answered_surface`, and pass over or refuse any chat answered
  elsewhere.
- The engine step that ends a turn on `ask_trader` is the bridge's, whatever
  the surface; the panel turns `ask` on once engines answer there.
- The panel's header has an Inbox button with the open count ("Inbox, 2
  waiting on you"), which opens `/agent/inbox`: the Agent page with the Inbox
  open. Closing it goes back to `/agent`.

### The Inbox page

- **One answer per click.** An item whose answer or dismissal is on its way
  has every action off, and every item keeps its actions off for 500 ms after
  it opens, from the list or after an answer, so the second click of a
  double-click lands on nothing.
- **Focus follows the trader.** After an answer, focus moves to the next item
  and a polite line names it; back at the list, focus returns to the row the
  trader came from.
- **Reading and failing are said.** Until the first read lands the Inbox says
  it is reading; a failed read says why, with Retry. Items a first read finds
  never notify, even in a hidden tab: they were there before.
- **One card for a call.** The chat, the engine request card and the Inbox draw
  a waiting call through one component (`ApprovalParts.ParkedCall`): a
  routine's whole code, a resume, a delete, a save, a connector call, else the
  call and its arguments. What the trader approves is what they read.
- **A failed routine opens its card.** Its item links to
  `/agent/automations/<bot>?routine=<id>`, which opens that routine's card.
- **Try again** shows only under the bot's direct reply to the trader's own
  last message, and only when that reply is the newest message: a retry
  deletes what follows it, so a report or check-back after it hides the
  button. The server refuses (409) a cut that would remove a report, as when
  one was written after the page loaded, and removes nothing.

### Reporting a run

`services/agent/reports.py`:

1. When a routine run's turn ends without waiting on the trader (the first
   such end; later turns in the run's chat report nothing), the answer is
   read: its last line `NOTHING NEW` makes it quiet; a last line
   `NEEDS INPUT: <question>` makes it a question, kept on the run
   (`report_question`) so the written report opens it as asked, never by
   reading the text again. A turn that ends on an approval or an `ask_trader`
   card waits on the trader, so the run reports once, from the turn their
   answer starts, into the bot's chat and its "Also send to" channels. A code run's printed output
   is read the same way; a code run that printed nothing stays `ran` as
   before.
2. Quiet: the run records `quiet`. No message, no item, no ping, no send.
3. Otherwise the run's target chat is resolved (results chat for a webhook,
   event or frequent routine; else `report_to`; else the bot's main chat), the
   report is held on the run row, and the "Also send to" channels are sent the
   report (redacted) on a worker.
4. Held reports are written by `flush(chat)`: right after a turn ends in that
   chat (before its queue is drained), on each clock tick, and at start. A
   chat with a turn running is skipped. Checking that no turn runs and writing
   take one claim (`live_turns.while_idle`), the same one a turn takes as it
   starts (`live_turns.begin`), so a turn never starts between the check and
   the write. The write is a compare-and-set from `held`, oldest
   `finished_at` first. A held report whose chat was deleted goes to the chat
   its run reports into now (the bot's main chat, made again when needed), or
   records `none` when there is none. Each write tells a page showing the chat
   (`agent_conversations` with `written: "report"`), which reads it again.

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
delivery failure with that reason, and so is a Telegram or WhatsApp bot the
trader stopped ("Telegram bot is stopped"): stopping the bot stops what it
sends.

- **One worker per channel.** Each channel sends on its own worker, with at
  most 20 reports waiting; one more is dropped and the run records why. A
  stalled channel holds up no other.
- **Redacted whole, then cut.** The text passes `outbound.redacted` before it
  is laid out for a phone (`chat_markdown`) and cut, so a key split by the cut
  is still masked. Telegram's copy has the characters that would start a
  Markdown entity escaped, and is cut shorter when the escapes need room.
- **The newest run speaks for the routine.** Each channel's outcome is added
  to the run's `sent`; the routine's delivery error follows the run's
  failures unless a newer run has sends of its own, so an older run's late
  failure never hides a newer success. The failures are listed in the order
  the Also send to menu shows the channels (Telegram, WhatsApp, Slack,
  Discord), so the text does not depend on which channel's worker finished
  first.
- **A question that missed a channel.** A report that asks pings, as "Needs
  you", every Needs-you channel except the report's other channels; so a
  question only a stopped Telegram bot was to carry still reaches the trader's
  other paired apps.
- **Workers end with their store.** `report_delivery.forget_waiting` lets the
  send under way finish and drops the reports that had not started, so no
  worker writes to a database that is gone; the tests' store calls it as it
  closes.
- **Check-backs and watches.** A check-back's turn, or a fired watch's, sends
  its answer to the item's `send_to` the same way when it ends without waiting
  on the trader, headed with what it was about; the check-back keeps how each
  channel took it in `sent`.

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
chat shows as it shows any reply.

**A call that changes something, sent with the questions, waits for the
answer.** The trader's answer may change an order, a save or a routine change
the model sent beside `ask_trader`, so such a call is refused; a read runs.

- On an API model `tool_guard.asking_guard` reads the run's own messages
  (`run_context.messages`): a call that asks for confirmation, in the message
  that also calls `ask_trader`, returns `ASKED_ALONGSIDE` instead of running,
  including once approved. The turn's confirmation opens no approval item, and
  a trading routine's allowance never approves it.
- On an engine the bridge sees calls one at a time, not messages. A request
  still waiting when the questions are shown is declined with the source
  `asked` (`approvals.Source.ASKED`), and every later call is refused as
  before. Its card reads "Declined because the bot asked you a question
  first: your answer may change it." An engine that runs its calls one after
  another, as Claude Code does, handles a call placed before the questions in
  the same message before it reaches them: that call waits for the trader, or
  a trading routine's allowance takes it, as any call before a question
  would.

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

Running it twice changes nothing the second time, and says "Up to date.
Nothing to do." without writing.

Check-backs and watches set before this change have no `send_to`: their
answers stay in the chat they were set in, and a question or approval in them
still pings through Needs you. New ones choose as above.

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
  twice, and its place after `migrate_agent.py` and `migrate_alert_channels.py`.
- This round's fixes each have a test that failed before the fix: a routine
  run that asks with `ask_trader`, on an API model and an engine, reports once
  after the answer; a turn starting while a report is written registers after
  it; a stopped Telegram or WhatsApp bot sends nothing and the run says why; a
  key at the cut is masked whole; Telegram's Markdown is escaped; an older
  run's failure never hides a newer success; a stalled channel delays no other
  and a full queue records the report it drops; a held report whose chat was
  deleted reaches the bot's main chat; a deleted bot's main chat is not the
  built-in bot's; a question is read from the run, not the text; a written
  report tells the page; a routine changed after its delete card passed is
  kept; a deleted routine settles its runs' approvals; a question keeps its
  turn's trading switch and a switch that is not true or false is refused;
  `report_to` refuses a Trading page chat and another bot's chat; a chat app
  shows the refusal and keeps its buttons on a passing one; a report's
  question is answered from a chat app in the report's chat, and a channel it
  missed is pinged; a call that changes something beside `ask_trader` is
  refused on an API model and declined on an engine; a check-back and a watch
  choose and keep where their answer also goes, with both defaults.
- The third review round's fixes each have a test that failed before the fix:
  a double-click on a list row approves nothing; a chat app's reply before the
  report's question opens says so and answers it later, and another bot's
  pairing never answers it; a routine deleted, paused or switched off mid-run
  approves no more orders, and what its run asks for after the delete is
  settled; a turn that cannot begin leaves no allowance; Try again never
  removes a report; an Inbox answer trades only when its question's turn did;
  two quick "Also send to" ticks both stick; a question only a stopped
  Telegram bot was to carry pings the other apps; two reports at once find one
  main chat; a second migration run says nothing to do; an engine request
  denied the moment its Inbox item opens still reaches the engine, where the
  turn used to hang.
- `test/test_agent_flagship_parity.py`: an engine is offered `ask_trader`, and
  the same answer path and report rules hold for every model kind.
- Frontend: the Inbox answers in place and opens the next item; a report shows
  its caption and See run; the routine card shows report and delivery states;
  a chart item links to the Trading page, whose panel opens the conversation
  and reads it again when its item is answered in the Inbox. Each item of the
  review round has a test that failed first: a double-click answers once, the
  Try again placement, one card for a call, a written report refreshes the
  chat, a question keeps its trading switch, the reading and failed states,
  the link to a failed routine's card, focus after an answer, the panel's
  Inbox button and `/agent/inbox`, a stored chat never replaces a turn that
  started during its read, See run names its run, the chat a routine reports
  into by title, and the check-back and watch "Also send to" menu.
- The chart surface is in the needs-you tests where it applies: a panel turn
  that pauses or asks opens its item, the Inbox resumes it on the chart and it
  goes on unfollowed, reports never reach a panel or voice conversation, and
  the bridge's ask step holds on the chart surface too.
