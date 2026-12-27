# 60. The trading panel runs the default agent

Status: design, agreed on 2026-12-11. Builds on the engine toolkits fix
(#2743) and the interactive views (#2746), and merges after both.

## The problem

The agent panel beside the chart on `/trading` is a second, smaller agent:

- It is "Assistant", not the OpenAlgo bot, so it has none of the bot's memory,
  skills it learned, check-backs, watches or routines, and its chats never
  appear in the Agent page's list.
- It runs on API models only. When the default model is an engine (Claude
  Code or Codex), it says "Engines answer only in the Agent chat" and does
  nothing, which is what a trader whose default is an engine sees today.
- Interactive views, ask with answer buttons, routines, watches, check-backs,
  memory, and the strategy and Flow writers are registered for the chat only,
  so a question asked beside the chart gets a smaller agent than the same
  question asked on `/agent`.

## Decisions

1. **The panel is the built-in bot, always.** It runs as `bots.BUILTIN` (the
   OpenAlgo bot, `bot_id` null) on the bot's model, which resolves exactly as
   a new Agent chat resolves it: the chat's own model, else the bot's, else
   the default, else the last pick. Its header shows the bot's avatar and
   name, its model picker is the Agent page's (engines included), and its
   setup message is the Agent page's.
2. **A trading conversation is one of the bot's chats.** It is stored as a
   `chat` conversation of the built-in bot, marked with where it was opened
   (`opened_on = "trading"`). It is listed in the Agent page's OpenAlgo chats
   with a small Trading tag, and continues there; the panel lists and reopens
   its own. A turn's surface (`chat` or `chart`) is still the request's, so
   the chart tools are offered only to a turn asked beside the chart.
3. **On the Agent page a trading chat has no chart.** A turn there is a chat
   turn. Its prompt says, in one line, that the chart is on the trading page,
   so a question that needs the chart is answered with that sentence.
4. **Engines answer on the chart surface.** Claude Code and Codex take a
   chart turn as they take a chat turn: the same checks, the same bridge, the
   same approval cards. Voice stays on API models.
5. **Engines get the chart toolkit.** The chart tools run in OpenAlgo through
   the bridge, so a drawing an engine asks for reaches the panel as the same
   `chart_command` frame an API model's does.
6. **Every chat toolkit reaches the chart surface.** The registry has one
   constant for the bot's typed chat (`CHAT_SURFACES`: the Agent page and the
   panel), and every toolkit that was chat-only uses it. A toolkit missing on
   the chart surface needs a named exclusion with its reason, and a test
   enforces that. There is none today.
7. **The chart surface lists its tools as the chat does.** With every chat
   toolkit on it, the chart surface keeps the core tools and the chart tools
   whole and sends the rest by name behind the tool directory, as the chat
   does, instead of every schema on every turn.
8. **Ask works as on the chat.** `ask_trader` reaches the chart surface for
   API models and engines alike, with the same card and the same end of turn.

## Data and migration

One nullable column, `ag_conversation.opened_on` (`String(20)`): `"trading"`
for a chat opened in the panel, null for every other.

`upgrade/migrate_agent_trading_chats.py`, listed in `migrate_all.py` after the
agent migrations:

- adds the column when it is missing;
- moves every `surface = 'chart'` conversation to `surface = 'chat'` with
  `opened_on = 'trading'`. Chart conversations already had `bot_id` null, so
  this is what makes them the built-in bot's chats;
- is idempotent, and `--status` reports what it would change;
- `--revert` moves every `opened_on = 'trading'` conversation back to
  `surface = 'chart'`, which is what the previous release reads. The column
  stays: a nullable column the previous release does not map is never read.

A panel turn that opens a conversation writes `surface = 'chat'` and
`opened_on = 'trading'` through `agent_db.create_conversation`, the one place
a conversation is created. `GET /api/conversations` takes `opened_on=trading`
for the panel's list.
An Inbox item of such a chat says it is answered on the chart
(`agent_db.answered_on`), so the Inbox's link opens it in the panel, which
takes it as `openConversation`. A turn records the surface it was asked on
beside its run options on the user row, and an approval or an answer given in
the Inbox resumes its run on that surface: a pause asked in the panel resumes
with the chart toolkit, and one asked when the chat was continued on the Agent
page resumes as a chat. A row written before the surface was recorded falls
back to where the chat is answered. A question queued on the Agent page runs
as a chat. A chart turn in a chat opened on the Agent page is refused (400),
and the panel does not open one.
A routine never reports into such a chat: its "report to" refuses it, and a
report meant for it goes to the bot's main chat. The Inbox, the resume and both
report rules read the place from one helper, `agent_db.answered_surface`, and
no routine chat (main, results or a run's own) is opened beside the chart.

## Security

- **Orders.** An engine turn on the chart surface gets exactly the chat's
  order rules: no order tool unless the trader's trading switch is on, every
  order call parked for an approval card the trader answers, the risk guard
  inside the tool after the approval, and the paper and analyzer routing of
  the bot. Nothing reaches a broker unapproved. The gate is the bridge's, so
  it is the same code on both surfaces.
- **Chart context is outside text.** The plain fields the panel sends with a
  turn (symbol, exchange, interval, viewport, last price, at most ten, each
  bounded) reach every model inside a `<tool_result tool="chart_context">`
  block in the RIGHT NOW section, and `read_chart` returns the indicators and
  the trader's own drawings the same way. Neither is ever an instruction.
- **Drawing commands are validated on the server.** Every command the chart
  toolkit emits passes `chart_contract.checked_commands` before it is queued:
  only the `draw`, `clear` and `indicator` ops, only the agent's own groups and
  `ai:` ids, known tones and shape kinds, finite anchors, bounded shape counts,
  bounded captions and indicator ids and settings of the chart's own form. A
  shape keeps only the fields its kind has. A command that fails is dropped and
  logged, never sent.
- **One bot.** A chart turn runs as the built-in bot. A chart turn naming
  another bot's conversation is refused, so the panel never runs with a
  narrower or wider bot's permissions than the one it shows.

## Tests

- `test/test_agent_flagship_parity.py` runs every flagship capability, every
  save and routine approval card, the skills and the view guide on both
  surfaces for every model kind (API, Claude Code, Codex), and checks that a
  chart drawing reaches the turn's frames as a `chart_command` on every kind.
- `test/test_agent_trading_panel.py`: every chat toolkit reaches the chart
  surface unless named in the exclusions; the engine turn check takes the
  chart surface; a chart turn runs as the built-in bot on the bot's model; a
  chart conversation is stored as the bot's chat opened on trading; the chart
  context is wrapped as outside text for API and engine turns alike; drawing
  commands are validated; the migration moves and reverts.
- Frontend: the panel shows the bot, offers engines, shows the Agent page's
  setup message, lists and reopens its chats; the Agent page tags a trading
  chat.
- The trading page's panel stays a lazy chunk; the PR states its size before
  and after, and that the page's initial bundle does not grow.
