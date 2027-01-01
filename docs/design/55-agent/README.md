# Agent Module (`/agent`)

The build contract for the `/agent` feature. Every implementation task reads
this file first. Where this document and the code disagree, the code is right
and this file is stale.

The feature is an LLM agent with two surfaces, chat and chart, that calls
OpenAlgo's **internal service layer** rather than its own HTTP API, generates
OpenAlgo Python strategies and Flow JSON, and renders rich visualizations
inline in the conversation.

## Non-negotiables

These come from the request and from `CLAUDE.md`. A change that breaks one of
them is wrong even if it passes tests.

1. **No configuration in `.env`.** Provider, model, credentials and every agent
   setting live in the database. `.env` is not read by this module.
2. **Services, not HTTP.** Tools import from `services/*` and call the function.
   No tool makes an HTTP request back into this process.
3. **Nothing blocks the eventlet hub.** Default production is
   `gunicorn --worker-class eventlet -w 1`; opt-in gthread uses one worker
   with 64 request threads. The agent runs on a real OS thread and
   communicates through a real queue in both modes. The development server
   uses standard threading. See [worker selection](../../gthread/README.md).
4. **Python 3.12+.**
5. **Modular by construction.** Adding a tool is one file plus one registry
   line. Adding a provider is a database row.

## Module layout

```
services/agent/
  __init__.py
  settings.py           DB-backed config accessors
  providers.py          provider vocabulary -> LiteLLM kwargs
  catalog.py            model catalog (LiteLLM price/context snapshot)
  chatgpt_oauth.py      device flow, token custody, billing verdict
  chatgpt_models.py     plan models LiteLLM's registry does not list
  litellm_tool_args.py  restores parallel tool-call arguments LiteLLM drops
  litellm_tokenizers.py LF copies of LiteLLM's tiktoken files (its Windows wheel is CRLF)
  litellm_model.py      the one LiteLLM model class: a PDF goes only on its own turn
  tool_guard.py         agent-wide hook: a refused argument set -> a correction
  builder.py            Agent construction + the tool factory
  stream.py             real-thread bridge; agno events -> frames
  turn_watch.py         the repeat notice and the silence watchdog, from a turn's frames
  usage_ledger.py       what each answer and summary used, kept by IST month
  spend_cap.py          the monthly limit on metered spend, checked before a turn
  frames.py             the wire contract, standalone, no agno import
  viz_sink.py           per-run side channel a viz tool's payload travels on
  attachments.py        files the operator adds to a turn
  page_reader.py        web_fetch's keyless read: public addresses only, text only
  documents.py          Word, Excel and zip files read to text, in memory and bounded
  prompts.py            system prompt assembly
  chart_contract.py     the /charts wire contract, both directions
  chart_geometry.py     levels and zones computed from real bars
  indicators/           registry, compute and descriptions for openalgo.ta
  backtest/             the backtesting skill's check, sandboxed run, kept runs and card
                        (see [backtesting.md](backtesting.md))
  skills/
    registry.py         SkillSpec: which skill folders, on which surfaces
    loader.py           reads a skill folder live, path-checked, never executes
    prompt.py           the SKILLS prompt section
  mcp/
    registry.py         McpServerSpec: the external data servers
    client.py           sync streamable-HTTP client, breaker, caches
    prompt.py           the EXTERNAL DATA (MCP) prompt section
  safety/
    __init__.py
    risk.py             pure-python order guard
    audit.py            append-only audit of every mutating call
  tools/
    __init__.py         registry: build_toolkits(context) -> list
    base.py             OpenAlgoToolkit, call_service, call_on_hub
    market.py account.py orders.py symbols.py options.py instrument.py
    live.py indicators.py chart.py viz.py option_viz.py openui.py
    websearch.py strategy_gen.py flow_gen.py openscript_gen.py backtest.py
    skills.py mcp.py sdk_guide.py

services/openscript_store.py  the one OpenScript write path, shared with /charts
database/agent_db.py    schema + store
blueprints/agent.py     session API
upgrade/migrate_agent.py
scripts/mcp_live_check.py     opt-in live check of the MCP servers

frontend/src/
  api/agent.ts
  lib/agent/stream.ts       fetch + ReadableStream SSE client
  lib/agent/useAgentStream.ts
  lib/agent/subscription.ts telling a plan row from an API row
  pages/agent/               AgentIndex, AgentChat, AgentConfig
  components/agent/          AgentSetupGate is the gate, config/ the settings
                             (config/McpPanel.tsx is the external data switch)
```

There is no `runtime.py` and no `generators/` package. Generation is two
toolkits, `tools/strategy_gen.py` and `tools/flow_gen.py`, and the module has no
lifecycle to start; see **Startup**.

Two things deliberately live outside `services/agent/`:

- **The chart command vocabulary is applied by the existing terminal.**
  `terminal.applyChartCommands(commands)`
  (`frontend/src/lib/trading/terminal.ts`) serialises a frame's commands through
  one promise queue and delegates the per-command decision to
  `frontend/src/lib/trading/chartContract.ts`, which is pure and testable
  without a chart. The chart already exists; the agent drives it rather than
  owning a second one.
- **Flow validation** calls `services/flow_workflow_validator.validate_workflow`.
  There is exactly one Flow schema and it is not here.

## Database schema

Prefix every table `ag_`. The codebase already has `strategy_`, `sm_` and
`flow_` prefixes for unrelated things.

### `ag_provider_model`

The configured model. One row per model the operator has enabled. Adapted from
ragz's `models` table; the capability flags are operator-set, never inferred.

| column | type | null | default | notes |
| --- | --- | --- | --- | --- |
| `id` | Integer | no | pk | |
| `provider_kind` | String(32) | no | | `openai`, `anthropic`, `ollama`, `openai_compatible`, `litellm` |
| `model_name` | String(200) | no | | passed to LiteLLM; carries its own provider prefix for `litellm` |
| `display_name` | String(200) | no | | shown in the picker |
| `base_url` | String(500) | yes | NULL | required for `ollama` and `openai_compatible` |
| `enabled` | Boolean | no | true | |
| `is_default` | Boolean | no | false | exactly one true, enforced in the store |
| `supports_reasoning` | Boolean | no | false | |
| `default_reasoning_effort` | String(16) | no | `off` | `off/low/medium/high` |
| `supports_vision` | Boolean | no | false | |
| `tools_unreliable` | Boolean | no | false | a tool-driven agent must know this |
| `last_tested_at` | DateTime | yes | NULL | naive UTC |
| `last_test_ok` | Boolean | yes | NULL | |
| `last_test_error` | Text | yes | NULL | |
| `created_at` / `updated_at` | DateTime | no | now | naive UTC |

Unique on `(provider_kind, model_name, base_url)`.

The API key is **not** a column here. It lives in `ag_secret`, keyed by name,
exactly as ragz does it, so a key can be shared by several models of one
provider.

**Several providers are configured at once, each with its own key.** This is the
ragz model and it is the requirement: an operator adds OpenAI with an OpenAI key,
Anthropic with an Anthropic key, a local Ollama with no key at all, and a
handful of models under each. All of them sit enabled in the registry
simultaneously; exactly one row carries `is_default`, and the chat surface offers
a picker over every enabled model.

That is why the key is keyed by `provider:{kind}` rather than stored per model:
adding a fourth GPT model must not mean pasting the OpenAI key a fourth time.
A per-model override at `model:{id}` is still honoured when present and wins over
the provider key, which covers two accounts with the same provider.

### `ag_secret`

| column | type | notes |
| --- | --- | --- |
| `id` | Integer | pk |
| `name` | String(200) | unique, indexed. `provider:{provider_kind}` or `model:{id}` |
| `ciphertext` | Text | sealed: `v1:<key id>:<nonce and ciphertext>` |
| `fingerprint` | String(80) | display-safe, never the value |
| `last_used_at` | DateTime | yes |

**Values are sealed under the agent's own key** (`database/agent_vault.py`), so
a copy of `db/` plus `.env` does not open them:

- AES-256-GCM, a fresh 12-byte nonce per value, and the secret's name as
  associated data, so a value copied onto another row does not open.
- The 32-byte key is kept in Windows Credential Manager or the macOS Keychain,
  under the account that runs OpenAlgo. On Linux, in Docker, and wherever
  `AGENT_VAULT_STORE=file` says so, it is in an owner-only (`0600`) file in an
  owner-only folder, `db/agent-vault/<database name>/`, never in `.env`.
  `AGENT_VAULT_DIR` moves that folder.
- `custody.json` in that folder records where the key is and its id, and
  nothing secret. A store that does not answer is never read as empty: nothing
  is saved until it answers, because a new key would orphan every value sealed
  under the old one.
- A value that does not open is **never handed out as its stored text**.
  `get_secret` returns None, `read_secret` and `resolve_api_key` raise
  `SecretUnreadable`, and the trader is told the key is saved but this install
  cannot read it, and to enter it again.
- Rows an older release wrote (Fernet under `API_KEY_PEPPER`) are opened once
  and sealed again when the app starts, as the user the app runs as. An upgrade
  script does not do it: an update may run those as root, and a key file root
  makes is one the web server cannot read. A release from before this change
  cannot open a sealed row; going back means entering the keys again.
- Rotating `API_KEY_PEPPER` no longer touches agent keys.
- Backing up the agent's keys means backing up `db/agent-vault/` with the
  database. A database restored on another machine, or under another Windows
  or macOS account, needs its agent keys entered again; that is the point.

Every saved value that opens is also held, in memory only, as a mask: a tool
result, an audited argument and a log line that contain one show
`[redacted]` instead, so a connector or a page that echoes a key does not hand
it to the model or the saved chat.

**Compare plaintext, never stored text.** Sealing is not deterministic, so a
comparison of stored text never matches and causes a pointless rewrite on every
save. That exact mistake produced real `database is locked` errors in
`telegram_db.py`; its fix is the pattern to copy.

`fingerprint(value)` is `f"...{value[-4:]} sha256:{sha256(value)[:12]}"` for a
value longer than 8 characters, else `"...????"`.

### `ag_setting`

Key/value, one row per setting. `key` is the primary key, `value` is Text.
Holds the system-prompt override, default reasoning effort, trading-enabled
flag, the external data switch `mcp_enabled`, and anything added later without
a migration. A key with no row reads its default, which is how `mcp_enabled`
reached existing installs already on: see **External data (MCP)**.

### `ag_bot`

`id`, `user_id` (indexed), `name`, `description`, `instructions`, `color`,
`face_color` and `shape` (null: a cut-out face, the candle), `model_id` (null:
the default model), `reasoning_effort` (null: the model row's
own), `toolkits` and `connectors` (JSON lists; null: every one), `skills`
(JSON list of the skill names turned on; null or empty: none), `may_trade`,
`paper`, `automations_on`, `commands_on` (false), `command_level` (`ask`,
`auto` or `full`), `command_folder` (null: its own), `archived`, `position`,
`created_at`, `updated_at`. See **Bots** and **Commands**.

### `ag_builtin_bot`

The built-in bot's settings: one row, `id` 1, with every field of a bot but
`user_id`, `archived` and `position`, and `may_trade` on. See **The built-in
bot**.

### `ag_bot_change`

One row a changed field of a bot, indexed on `user_id`, `bot_id` and `id`:
`at` (the same for every field of one save), `actor` (`person`), `field`,
`summary`, `before`, `after` and `restorable`. The newest 200 are kept a bot.
Deleting a bot deletes them. See **Bots**.

### `ag_memory` and `ag_memory_change`

`ag_memory`: one row a bot, unique on `user_id` and `bot_id` (0: the built-in
bot): `notes`, `archive`, `forgotten` (one phrase a line), `revision`,
`updated_at`. `ag_memory_change`: one row a write, indexed on `user_id`,
`bot_id` and `id`: `at`, `actor` (`bot`, `person` or `undo`), `conversation_id`,
`summary`, the `revision` it produced, the notes before and after it, and the
archive and the forgotten list before and after when the write changed them
(null otherwise). The newest 200 are kept a bot. Deleting a bot deletes both.
See **Memory**.

### `ag_skill` and `ag_skill_change`

`ag_skill`: one row a learned skill, unique on `user_id`, `bot_id` (0: the
built-in bot) and `name`: `description`, `body`, `revision`, `enabled` (off:
kept and editable, never listed or read), `created_at`, `updated_at`.
`ag_skill_change`: one row a write, indexed on `user_id`,
`bot_id` and `id`: `at`, `actor` (`bot`, `person` or `undo`),
`conversation_id`, `name`, `summary`, and the skill before and after it as JSON
of its description and body (`before` null for a skill the write created,
`after` for one it deleted). The newest 200 are kept a bot. Deleting a bot
deletes both. See **Memory**.

### `ag_uploaded_skill`

One row a skill the trader uploaded, unique on `name`: `description`, `files`
(JSON of path to text), `sha256` of the files, `size` in bytes, `source`
(`uploaded`), `revision` (one more on each replace) and `uploaded_at`. Never
written to a folder. See **Skills**.

### `ag_transfer` and `ag_imported_call`

`ag_transfer`: one row a file imported, unique on `user_id` and the file's
`sha256`: `kind`, `label`, `bots` (JSON of the file's bot key to the bot it went
into), `counts` and `imported_at`. It makes a second import of the same file
merge into the same bots. `ag_imported_call`: one row a journal call brought
from another OpenAlgo, indexed on `user_id`, `bot_id` and `at`: `tool`, `line`,
`outcome`, `paper`, `order_ids`, the chat's title and `transfer_id`. Never read
by a limit or the usage meters. See **Moving the agent**.

### `ag_conversation` and `ag_message`

`ag_conversation`: `id`, `user_id` (indexed), `title`, `surface`
(`chat`/`chart`), `agno_session_id`, `bot_id` (indexed; null: the built-in
bot), `model_id` (null: the bot's model), `noticed_through` (the last message
a noticing pass read; null: none), `kind` (null for a chat the trader
opened; `main`, the bot's chat routine results report into; `results`, a
routine's own results chat; `run`, a routine run's own chat, which the sidebar
leaves out), `routine_id` (the routine of a `results` or `run` chat),
`command_level` (null: its bot's; see **Commands**), `created_at`,
`updated_at`. Neither
`bot_id` nor `model_id` is a foreign key: deleting a bot moves its chats to the built-in bot,
and deleting a model sends the bots and chats that chose it back to the default
in the same transaction, because SQLite hands a deleted row's id to the next
row.

`ag_message`: `id`, `conversation_id` (indexed), `role`, `content` (Text),
`tools` (JSON), `notices` (JSON), `origin` (null for the trader's words;
`check_back`, `routine` or `watch` on a `user` row the server wrote),
`sent_mid_turn` (a `user` row the running answer took in), `created_at`.
`upgrade/migrate_agent.py` adds a column a model gained to an existing
install, such as `sent_mid_turn` here and `steer_group` and `held` on
`ag_queued_message`.

### `ag_check_back`

One row a time a bot set to come back to a chat: `user_id`, `bot_id` (null:
the built-in bot), `conversation_id` (indexed), `note`, `due_at` (UTC),
`retry_at`, `status` (`pending`, `starting`, `started`, `failed` or
`cancelled`; indexed with `due_at`), `outcome` (why one failed, or why its
last start was refused), `options` (the switches of the turn that set it),
`watch_id` (the watch that fired it, if one did), `created_at`, `ended_at`.
Deleting the chat or the bot deletes its rows. See **Check-backs**.

### `ag_watch`

One price or order a bot watches in a chat: `user_id`, `bot_id`,
`conversation_id` (indexed), `symbol`, `exchange`, `orderid` (indexed; set
on an order watch only), `paper` (the order was read from the sandbox),
`condition` (`above` or `below`, met at the level
itself; `order` on an order watch), `level` (0 on an order watch), `note`,
`status` (`watching`, `fired`, `expired` or `cancelled`; indexed), `set_price` (when it was set),
`last_price` and `checked_at`, `fired_price` and `fired_words` (what it saw,
which its turn's opening puts before the whole `note`), `expires_at` (UTC),
`options`, `created_at`, `ended_at`. Deleting the chat or the bot deletes its
rows. See **Watches**.

### `ag_command_rule` and `ag_command_run`

`ag_command_rule`: one command the trader saved with "Always allow this
command", indexed on `user_id` and `bot_id` (null: the built-in bot):
`engine`, `folder`, `command` (exact), `created_at`; at most 200 a bot.
`ag_command_run`: one row a command a bot ran or was refused, indexed on
`user_id`, `bot_id` and `id`: `conversation_id`, `run_id`, `engine`,
`command`, `folder`, `level`, `approved_by`, `outcome`, `exit_code`,
`duration_ms`, `started_at`; the newest 1000 are kept a bot. See **Commands**.

### `ag_inbox`

One thing that waits on the trader, the one source every surface reads:
`user_id`, `bot_id`, `conversation_id` (indexed; null for a routine, a
check-back or an engine with no chat), `kind` (`approval`, `question`,
`sign_in`, `failed` or `engine`), `origin` (`check_back`, `routine`, `watch`,
`engine`, or `chat` for a chat the trader asked in), `subject`, `text`, `link`,
`card` (JSON: what the item shows and what answering it sends), `run_id` and
`request_id` (indexed; the paused run, the engine request, the question card,
`run-<id>` for a routine report's question, `engine:<kind>` for an engine
switched off), `routine_id` (indexed), `state` (`open` or `settled`; rows from
before this column read `settled`), `expires_at`, `settled_at`, `settled_by`,
`outcome`, `created_at`, `read_at`. The list and the count are a page query on
`ix_ag_inbox_open (user_id, state, id)`. A trader keeps the newest 200 settled
items; open items are never pruned. Deleting the chat or the bot deletes its
items. See **Inbox** and `docs/design/59-agent-inbox-and-reports`.

### `ag_channel`

A chat app account paired with a trader: `user_id`, `kind` (`telegram`),
`external_id` (the app's id for the account), `chat_id` (the private chat it
paired in; only messages from there reach the bots), `label` (how the settings
page names the account), `bot_id` and `conversation_id` (where its next message
goes: None for the built-in bot, and for a new chat), `trading` (whether its
turns may trade; off until the trader switches it on), `created_at`. One pairing per trader and kind, and one trader per account:
pairing again replaces either. Deleting the bot or the chat clears them. See
**Chat apps**.

### `ag_routine`

One task a bot does each time its trigger comes: `user_id` (indexed), `bot_id`
(null: the built-in bot), `name`, `task`, `search_words` (what the trader
typed that its runs search with), `trigger` (`schedule`, `webhook` or
`event`), `schedule` (JSON, for a scheduled routine: `kind` `once`, `daily`,
`interval` or `cron`, `at`, `days`, `every_minutes`, `until`, `trading_days`,
`cron`, `repeat`; empty for the others), `event` (JSON, for an event routine:
`on`, `symbol`), `webhook_hash` (the SHA-256 of a webhook routine's address
token; unique index), `enabled`, `options` (`web_search`, `trading_enabled`,
`may_trade`, `send_to`: the channels its results also go to, `report_to`:
`main`, `results` or a chat's id), `kind` (what a run does, set when it is made: `ai`, a turn of
its bot; `code`, its own Python; `check`, a check that wakes its bot), `code`
(the Python of a code routine or a code check), `check_spec` (JSON, a check
routine's check: `{"type": "code"}` or `{"type": "url", "url"}`),
`check_state` (JSON, a page watch's last `hash`, `text` and `at`; cleared when
the check changes), `time_limit` (seconds its Python may run; null for 60),
`approved_code` (the SHA-256 of the code the trader confirmed for placing
orders; null when not confirmed), `ai_runs_per_day` (24 unless the trader sets another) and `capped_on` (the IST
day it last reached that, so the trader is told once a day), `runs_left` (a
schedule's `repeat` counting down; null for no end), `failures` (runs in a row
that could not start) and `failed_at`, `delivery_error` and
`delivery_failed_at` (why the newest send to an "Also send to" channel failed;
cleared once one goes through, and never counted as a failure), `created_at`,
`updated_at`. Deleting the bot deletes its routines. See **Routines**.

### `ag_routine_run`

One time a routine was due, called or met its event, or was run by hand:
`routine_id` (cascades), `user_id`, `scheduled_for` (UTC; unique with
`routine_id`, so a time runs at most once), `status` (`waiting`, `starting`,
`started`, `ran`, `failed`, `missed` or `skipped`; `ran` is a code run or a
check that finished without waking the bot), `manual`, `source` (`schedule`,
`manual`, `webhook` or `event`), `delivery` (what makes a call or event the
same one; unique with `routine_id`), `opening` (a waiting run's first message,
cleared once it settles), `conversation_id` (the run's chat), `outcome` (why it
failed, was missed or was skipped), `times` and `first_for` (scheduled times
skipped one after another for the same reason share one row: how many, and the
first; `scheduled_for` is the newest), `started_at` (when it started, the
moment the daily limit charges it to), `ai` (whether it is a turn of the bot,
which the daily limit counts: a code run and a check that did not wake are
not), `output` (what a code run or check printed, its last 4,000
characters, or a page's changed lines), `errors` (the end of its stderr),
`duration_ms`, `orders` (JSON, the order calls a code run made, up to 20),
`report` (how it reported: `quiet`, `held`, `posted`, `asked` or `none`; null
before its turn ended), `report_text` (what it found, kept for the chat's
prompt), `report_to` (the chat it reported into), `report_message` (the
message it wrote), `finished_at`, `sent` (JSON, each "Also send to" channel:
`delivered` or why not), `created_at`. Quiet scheduled runs of a code routine or check (`ran`, nothing
sent, no orders, the same outcome as the row before) share one row with a
count, like skips. The newest 200 of a routine are kept, and so are the AI
runs of the last day, which the daily limit counts.

Agno's own `SqliteDb` owns run/requirement state so a paused confirmation
survives across requests. These tables own what the UI lists and renders.
Point `SqliteDb` at its own file under `db/`, not at `openalgo.db`.

### `ag_audit`

Append-only. `id`, `ts`, `phase` (`attempt`/`result`/`decision`), `tool`,
`conversation_id`, `run_id`, `args` (JSON), `risk_verdict`, `ok`, `response`
(JSON), `order_ids` (JSON), `user_id` and `bot_id` (the chat's when the row was
written; indexed with `ts`), `paper` (whether the call ran against the sandbox;
null on a decision). Two rows per mutating call, one more per approval
decision. A write failure here is logged and swallowed; it never blocks a trade,
and neither does a chat or mode that cannot be read: the row is written with
those columns null.

## Provider model

`provider_kind` is a closed vocabulary, not a table:

| kind | needs key | needs base_url | LiteLLM model id |
| --- | --- | --- | --- |
| `openai` | yes | no | `openai/{model_name}` |
| `anthropic` | yes | no | `anthropic/{model_name}` |
| `ollama` | no | yes | `ollama/{model_name}` + `api_base` |
| `openai_compatible` | yes | yes | `openai/{model_name}` + `api_base` |
| `litellm` | yes | no | `{model_name}` verbatim, prefix already inside |

A ChatGPT plan is **not a sixth kind**. It is stored as `litellm` with the
prefix inside the name, `chatgpt/gpt-5.4`, because that is exactly what the
`litellm` kind already means: the id is passed through verbatim. One thing
changes, and it is the key. `providers._is_subscription` carves a `chatgpt/`
model out of `needs_key`, so the row saves with nothing pasted, and the import
it does that with is lazy and fails closed: a module that cannot be imported
answers False and the row is asked for a key as before. See **The ChatGPT
subscription** below.

`providers.py` exposes one function:

```python
def litellm_kwargs(row, api_key) -> dict
```

returning the kwargs for `agno.models.litellm.LiteLLM`. Note the argument is
**`api_base`**, not `base_url`; `base_url` belongs to the separate
`LiteLLMOpenAI` proxy class, which we do not use.

There is **no proxy**. ragz syncs a registry to a standalone LiteLLM server; we
construct the model per run from the row and the decrypted key, which needs no
sync step and picks up a config change on the next request.

### The catalog comes from LiteLLM itself

**No provider or model list is stored in the database, and none is hand
maintained in the frontend.** `catalog.py` reads LiteLLM's own in-package data
at runtime. Verified against `litellm==1.99.0`:

```python
import litellm
litellm.LITELLM_CHAT_PROVIDERS   #   94 chat-capable providers
litellm.provider_list            #  152 providers, all modalities
litellm.models_by_provider       #   96 providers, about 3,000 models
litellm.model_cost               # about 3,500 entries of per-model metadata
```

The first three are fixed by the pinned package. **The model and price counts
are not, and are given as approximations deliberately.** LiteLLM fetches its
cost map from a remote URL during `import litellm` unless
`LITELLM_LOCAL_MODEL_COST_MAP=true` is set, which this repository never sets, so
the numbers move under a pin that has not changed: measured on one install,
3,043 models and 3,560 priced entries with the fetch, 2,799 and 3,175 with the
in-package backup forced. Writing an exact pair here would be a number that goes
stale without anything in this repository changing, which is the failure the
whole catalog design exists to avoid.

Three deliberate choices:

- **Offer `LITELLM_CHAT_PROVIDERS`, not `provider_list`.** The 152 include
  embedding, image, audio and rerank-only providers. Presenting a rerank
  provider as a chat provider is noise.
- **Enrich from `litellm.model_cost`**, which carries `max_input_tokens`,
  `max_output_tokens`, `input_cost_per_token`, `output_cost_per_token`, `mode`
  and `supports_function_calling`.
- **`supports_function_calling` is load-bearing here, not decoration.** This
  agent is entirely tool-driven, so a model without it cannot work. Surface it
  in the picker and refuse to make such a model the default. ragz maintains the
  equivalent as a hand-set `tools_unreliable` flag; we get it for free and it
  never goes stale.

Maintenance is therefore one action: **bump `litellm`**. New providers and
models arrive with the package. No migration, no regeneration script, and no
catalog rows to keep in sync. The one exception is the ChatGPT plan model list,
which is ours to maintain and whose procedure lives in `CLAUDE.md`.

A model absent from the catalog is still addable by hand, because the catalog is
advisory. The database stores only operator intent: which models are enabled,
which is default, the encrypted keys, and test results.

`litellm.get_valid_models()` is **not** the catalog. It returns nothing without
credentials because it is live-account discovery. Its correct use is a
per-provider "what can this key actually reach" action after a key is saved,
which is a genuinely useful verification step and nothing more.

### A PDF goes to the model as itself

There is no PDF reader in this repository. An attached PDF keeps its bytes
(`attachments.py` sniffs `%PDF-` and refuses one with an `/Encrypt` entry, which
no model can open) and goes to the model as a document the model reads itself:

- **An API model** gets agno's `File`, which agno's LiteLLM model sends as a
  `file` part with a `data:application/pdf;base64,` URL; LiteLLM's Responses
  bridge turns it into `input_file` for the plan models. Whether a model reads one
  is `litellm.supports_pdf_input` (`providers.pdf_capable`), with no operator
  checkbox: a model LiteLLM does not know reads none. Verified against
  `litellm==1.99.0`: true for gpt-4o-mini, gpt-5, the Claude and Gemini models;
  false for DeepSeek, Groq, Grok 4, Mistral and Ollama. A turn with a PDF on a
  model that reads none is refused by name before the model is built
  (`builder.PdfUnsupported`), as an image is on one that cannot see.
- **Claude Code** gets a base64 `document` block in the stream-json message
  (read correctly on 2.1.337 with every file tool off). **Codex** has no input
  for a document and is refused by name (`engines.chat.file_refusal`).
- **Only on its own turn.** agno replays the last eight runs with their files,
  so a 4 MB PDF would be paid for again on every later turn. `litellm_model.py`
  holds the one model class every API and plan model is built from; it drops the
  file from a replayed message and leaves a note naming it, so the model can ask
  for it again rather than answer from memory of a page it no longer has.

### The provider UI

Copy ragz's *shape*, but not its data source: ragz ships a 6,700-line generated
`provider-catalog.ts`, and we read the same information from LiteLLM at runtime
instead. The layout is what transfers.

- **A provider card grid**, built from `LITELLM_CHAT_PROVIDERS`, searchable,
  each card showing an `n configured` badge when the registry already holds
  models for it. `catalog._BRANDS` supplies a display name and an icon slug for
  the brands an operator recognises; anything without an entry falls back to the
  provider id, so a provider added by a future LiteLLM release still appears
  rather than disappearing until someone updates a table. There is no bundled
  logo set: a company logo is somebody else's mark and the catalog grows with
  every release, so the tile is a monogram on a per-provider colour, hashed from
  the id for anything unrecognised.
- **Clicking a card opens one panel** with a single API-key field, a base-URL
  field only where that provider needs one, and a **checklist of that provider's
  models** from `models_by_provider`, each annotated from `model_cost` with its
  context window, price, and whether it supports function calling. A model that
  cannot call functions is shown greyed with the reason, because it cannot drive
  this agent. Models already registered appear checked and disabled.
- **"Add selected" issues one create per checked model, sequentially**, reusing
  the one key. Sequential rather than parallel so a mid-batch failure stops
  cleanly and ordering stays deterministic.
- **An "add custom model" escape hatch** in the same panel, because the catalog
  is advisory and an operator must be able to name a model it has never heard of.

**The provider list is served by the backend, not held in the frontend.**
`catalog.py` decides the display name, the icon slug, the `provider_kind`, and
whether a key or a base URL is required, and `GET /agent/api/catalog/providers`
returns it at request time. That is the whole difference from ragz, whose
equivalent is a 6,700-line generated `provider-catalog.ts`: a generated constant
is a second source of truth that goes stale between LiteLLM bumps, and the
information is already in the package the backend has imported. The only local
map left in the frontend is the accent colour behind a provider's monogram,
which is decorative. The backend still only ever stores one of the five
`provider_kind` values.

A registered-models table below the grid lists every configured model with its
provider, key fingerprint, test status, an `enabled` checkbox and a `default`
radio.

### Resolution order

Explicit request, then the chat's own model, then its bot's, then the
`is_default` row, then a typed error. A named model
that is missing or disabled is an error, never a silent fall-through to the
default. Resolution happens **before any stream byte is written**, so a bad
model id fails as a clean HTTP error rather than mid-stream.

The default may be an engine row (Claude Code or Codex), set from the models
table once its check passes for the program installed now; the route runs the
check again before it saves. Only the trader makes an engine the default: a
passing test promotes an API model alone, and never takes the default from an
engine. Each reader of the default with an engine row there:

- **An Agent chat turn with no model** (a new chat, a chat app's message, a
  routine, a check-back or a watch) runs on the engine as a turn on a picked
  engine row does: the same check, approvals, bridge and conversation pin. The
  model last picked applies only while no model is the default.
- **What an engine turn can do.** Through the bridge, in the Agent chat and in
  the trading panel beside the chart, it reads the market and the account,
  reads and draws on the panel's chart, draws charts, payoffs and straddle premiums, opens live quote
  and depth cards, draws OpenUI views on real data (reading the OpenUI and live
  guides with `read_ui_guide`), sets watches and check-backs, and makes, pauses and
  changes routines. A routine's code and its resume wait on a `confirmation`
  card that shows what the API turn's confirm card shows, and orders wait on
  their own card. It also asks questions with answer buttons, reads skills and
  saves a strategy, an OpenScript or a flow, as an API model does.
- **A failed engine check keeps the default.** The turn is refused with the
  check's sentence (switched off, signed out, changed since its safety Test),
  and passing the Test again lets the default answer with no other click. An
  API model's failed test still drops its default, as before.
- **Readers that need an API model** never run the engine through LiteLLM:
  `builder.resolve_model(None)` refuses an engine row with `EngineOnlyInChat`.
  The trading panel is the built-in bot and runs on the default as the bot's
  `/agent` chat does, engines included; voice is refused like a picked engine. An API turn's
  summary and quick model come from the model the turn names, and an engine
  turn's quick model is the engine's own, as on a picked row. Noticing uses the
  default API model, so it skips. Compacting by hand in an API chat with no
  model of its own asks for one of its models. The backup model is its own
  chosen row, never the default.
- **A turn that names an API model**, and the resume of a paused API run, runs
  on that model while an engine is the default.

## The ChatGPT subscription

A ChatGPT Plus or Pro plan is a **second billing path, not a second key**.
LiteLLM 1.99.0 ships it as its own provider, `chatgpt`, authenticating by OAuth
device flow against **Codex**, not the ChatGPT web app:

```
openai/gpt-5.4      an API key        -> OpenAI API credits
chatgpt/gpt-5.4     an OAuth sign-in  -> the operator's plan
```

LiteLLM lists ten `chatgpt/*` models, newest `gpt-5.4`. **Eight of the ten share
a bare name with an `openai` model**; only `gpt-5.3-instant` and
`gpt-5.3-codex-spark` are subscription-only. That collision is the problem this
whole feature is shaped around: an operator who registers both ends up with two
rows reading GPT-5.4 that bill to different places, and the prefix is the only
thing in the data that separates them.

`services/agent/chatgpt_oauth.py` owns the credential and the billing verdict.
`services/agent/chatgpt_models.py` is the model supplement; its maintenance
procedure lives in `CLAUDE.md` and is not repeated here.

### The device flow runs on a real OS thread

The flow polls every 5s for up to 900s, LiteLLM's own
`DEVICE_CODE_POLL_SLEEP_SECONDS` and `DEVICE_CODE_TIMEOUT_SECONDS`. Run on the
green side, that stops the single production worker for a quarter of an hour,
orders included, while behaving perfectly on the dev server. It is the trap
`CLAUDE.md` describes, in its most expensive form.

So `start_login` does exactly one bounded HTTP request on the caller's side,
returns the verification URL and the user code, and hands the poll to a
`utils.real_threading.Thread`. Nothing green ever waits on it: `login_status` is
a frozen copy taken under a real lock held across a dict copy, and `cancel_login`
joins with `real_threading.join`, which polls and yields.

Proved in a subprocess with eventlet patched, because `monkey_patch()` is global
and cannot be undone, asserting on elapsed time and hub liveness rather than on
return values, which were always right. The thresholds the tests hold to:

| | |
| --- | --- |
| the same poll inline on the green side | blocks for its whole duration, at most one hub tick, the defect |
| `start_login` returns | under 0.5s, state `pending` |
| while the real thread polls | over 20 hub ticks in 0.8s, at least two polls landed |
| `cancel_login` from a greenlet | the hub keeps ticking throughout |

The first of the three eventlet cases asserts the defect itself, so nothing below
it can pass vacuously.

**A second `start_login` returns the login already in flight** rather than
replacing it. The device endpoint applies a five-minute cooldown after issuing a
code, recorded as `device_code_requested_at`, which LiteLLM's own client
honours, so a second code inside it gets nowhere. And the first code is already
on the operator's screen and may be half typed, so invalidating it turns a slow
login into a failed one. Replacing it is a deliberate act, `force=true`, which
is what a "start over" control sends.

### Listing a model must not start a login

Sharper than the poll, because it needs no operator at all.
`litellm.supports_reasoning(model="chatgpt/gpt-5.4")` resolves the provider
through `ChatGPTConfig._get_openai_compatible_provider_info` to
`Authenticator.get_access_token`, which with no cached token falls through to
`_login_device_code`: a code printed to a stdout nobody is reading, then a
fifteen-minute poll on the calling thread. That call sits behind no gate at all.
`blueprints/agent.py:_with_resolved_capabilities` runs it for every row on
`GET /agent/api/models`, so merely **listing** a registered plan model would
hang the request for a quarter of an hour.

`providers._litellm_opinion` reads the capability out of `litellm.model_cost`
for a subscription id instead of calling the predicate. It is the same answer,
because the predicate is a lookup in that same table once the provider has been
resolved. The lookup has to include LiteLLM's own bare-name fallback: none of
the ten `chatgpt/` entries carries `supports_reasoning`, so reading the prefixed
entry alone answered False for all ten against a predicate that answers True for
eight, silently turning every reasoning model on a plan into a non-reasoning one
and losing a capability the operator is paying for.

`builder.resolve_model` gates a subscription row on `chatgpt_oauth.ensure_ready()`
for the same reason one layer down: without it the run reaches LiteLLM with
nothing to authenticate and starts that same login on the run thread.
`ensure_ready` does no network work and imports no LiteLLM, which is what makes
it safe on the green side, and `test_the_gate_does_no_network_work` pins that by
making the module's own transports raise. A model-registration hook placed there
was caught by that test and moved to `builder.build_model`.

### Token custody

`ag_secret` under `oauth:chatgpt` is the system of record, sealed through
`agent_db.set_secret`, which compares **plaintext** because sealing is not
deterministic. The file is a cache the module rebuilds from it, which is what
makes a database restored into a fresh container already authorised, as long as
`db/agent-vault/` comes with it.

Containment is a fix, not a precaution. LiteLLM's `Authenticator` writes the
access token, the refresh token and the id token as plain JSON to
`CHATGPT_TOKEN_DIR`, defaulting to
`os.path.expanduser("~/.config/litellm/chatgpt")`. Where HOME is unset that
expansion has already produced a literal `~` directory inside this repository
holding live credentials, one `git add -A` from being committed; the root
`.gitignore` carries a `/~/` rule for the folder it left behind.
`configure_token_dir` **sets** the variable rather than defaulting it, refuses
any path containing a literal tilde, points it at `db/chatgpt_oauth/`, narrows
the directory to `0700`, and writes a nested `.gitignore` containing `*`, so the
directory the module controls needs no tracked file edited to hold a refresh
token. The test asks `git check-ignore` itself rather than asserting about the
ignore file's contents.

Three leaks are pinned rather than assumed. Five re-stores of an unchanged
credential write the row once. `status()`, the `LoginStatus` repr and every log
line across the whole flow carry neither token nor user code, and the user code
is absent deliberately: a device code is a standing phishing target, which is
why LiteLLM's own prompt says so. And a dead transport raised an `OSError` whose
message quoted the request body, literally containing `refresh_token=<token>`,
which `_post` reduces to "A ChatGPT sign-in request failed: OSError". The class
name locates the bug without quoting anything.

Two fingerprints exist for one credential and they differ. The stored value is
the whole auth record as canonical JSON, so the `ag_secret` row fingerprints a
blob. `status()` fingerprints the refresh token, so it survives an access-token
refresh and stays the identifier the operator saw when they signed in. That one
is the one to show.

### Honest billing: tokens, and no cost

`litellm.model_cost` prices `gpt-5.4` and carries an entry for `chatgpt/gpt-5.4`
with no price keys at all. That is deliberate and correct, and
`catalog.estimate_cost` already answers None for it. The bug was downstream:
`stream._apply_reported_cost` patches a null cost from the provider's reported
metrics, and LiteLLM's `completion_cost` answers `0.0` rather than None for a
model it cannot price. A plan turn therefore rendered `$0.00`, which claims the
turn was free when it consumed plan quota. Falling back to the bare name would
have shown the API price instead, which is worse: a plausible number nobody
would question.

The rule is **tokens and no cost, labelled as subscription usage**. `Usage`
gained `billing: str = "metered"`. `chatgpt_oauth.apply_billing` is the single
function that settles it, forcing a null cost whatever anybody computed or
reported, and `_apply_reported_cost` skips a frame already marked
`subscription`. A metered turn passes through untouched, including a genuine
`0.0` from a free model, which is a different claim and a true one.

`EventTranslator` keeps the **resolved** model id alongside the reported one,
because `_usage_frame` overwrites `self._model` with whatever the provider
named, and a bare subscription name cannot be recognised. Measured against
`litellm==1.99.0`: `catalog.get_model_meta("gpt-5.3-instant")` answers None,
because a subscription-only name is in no bare-name entry at all, and
`get_model_meta("gpt-5.4")` answers **OpenAI's** row, priced, because eight of
the ten share their bare name with an API model. Neither answer can be read as
"this turn ran on a plan", and the second reads as the opposite. The `chatgpt/`
prefix is the only working signal. One prefixed name is therefore enough, and a
metered row can never report a `chatgpt/` model, so there is no false positive
to trade against.

The field has to be carried the whole way or a reloaded turn silently loses it:
`Usage` in `api/agent.ts`, `hydrate.ts:toUsage`, and `UsageBadge.tsx`, which
renders "included in your ChatGPT plan" where a price would go. Unknown is read
as metered everywhere, because claiming a turn was covered by a plan when nobody
said so is the reading that costs somebody money.

The usage lines, under each answer and the conversation's total in the header,
show only while the `show_usage` agent setting is on ("Show token usage in
chats" under AI in Agent settings). It is off by default; the ledger records
every turn's usage either way.

### The model test streams, and is drained

`blueprints/agent.py:test_model` passes `stream=True`, for the upstream reason
`CLAUDE.md` records and because the agent only ever runs `agent.run(stream=True)`:
a test taking a path the product never takes can fail on a defect no operator
would meet and pass over one they would. The **drain** is the part that is not
in `CLAUDE.md` and is equally load-bearing. An unread iterator would report
success on a credential the provider goes on to reject, which is the one thing
this route exists to catch.

### Telling the two rows apart

The collision is a naming problem, so the answers are in the UI and in one
shared module, `frontend/src/lib/agent/subscription.ts`, rather than repeated in
each component.

- `RegisteredModelsTable` renders `model_name` under `display_name` and badges
  the `chatgpt/` prefix. A plan row has no `api_key_fingerprint`, because its
  credential is not in `ag_secret` under `provider:` or `model:`, so the
  fingerprint it shows comes from the subscription status instead.
- `suggestSubscriptionDisplayName` yields "ChatGPT Plan: GPT-5.4" rather than
  "GPT-5.4". An operator accepting both defaults would otherwise hold two
  identical names billing to different places, and the cheapest place to prevent
  that is where the name is chosen. The prefix leads because that is the half a
  reader scans for, and putting it last puts the distinguishing half exactly
  where the column truncates.
- **The panel sits above the provider grid** on `/agent/config`. The grid draws
  24 cards before offering to show more, so anything under it starts a screen
  and a half down: the trading switch was buried exactly that way once. This
  panel answers a question an operator arrives with, so it sits where they land.

## The setup gate

`/agent` is unusable until a model is configured and tested.

- `GET /agent/api/status` returns `{configured, model_count, default_model_id,
  default_is_engine, trading_enabled, agent_available, has_openalgo_api_key,
  chatgpt_authorised}`. `default_is_engine` tells a surface engines do not
  answer on that the default cannot serve it.
  It carries a count and not a model list: the picker fetches `/models`, and a
  gate that ships the registry makes every page load pay for it.
- `agent_available` and `has_openalgo_api_key` are reported rather than folded
  into `configured`, because an operator looking at a setup screen after adding
  a model deserves to be told which of the two is missing.
- `chatgpt_authorised` is on the gate rather than behind a second request,
  because a `chatgpt/` model that is registered but not signed in looks
  configured and is not, and the setup screen has to say so on first paint.
  `is_authorised()` does no network work and starts no device login, which is
  what makes it safe to read here.
- The React route renders **Setup** when `configured` is false, chat otherwise.
- Every chat route returns **409** with a clear message when unconfigured. The
  frontend must not be the only thing enforcing this.

### Testing credentials

ragz has no such action, so this is ours to design. `POST /agent/api/models/{id}/test`:

- decrypts the key in memory, never logs it,
- issues the **cheapest possible real call**: a completion capped at one token,
- on success writes `last_tested_at`, `last_test_ok=True`, clears the error,
- on failure stores the provider's own message in `last_test_error` verbatim,
  because "invalid API key" and "model not found" need different fixes and a
  generic failure message helps nobody,
- returns `{ok, message, latency_ms}`.

A model may be saved untested. It may not be made default untested.

The template to copy is the SMTP flow in `blueprints/auth.py`: a separate save
route, a separate explicit test route with its own validation, a real upstream
call, and a `{success, message}` JSON result. `POST /auth/test-smtp` and
`utils/email_utils.send_test_email` are the precedent, and `Profile.tsx`'s SMTP
tab is the UI precedent.

Two rules from that precedent that matter here:

- **A secret is never sent back to the client, not even masked.** The GET
  returns a boolean presence flag and a fingerprint, nothing else. The password
  input starts empty even when a key is configured, and blank on save means
  "keep the existing key".
- **Surface a diagnostic, not just a verdict.** `/auth/debug-smtp` exists
  because "it failed" does not tell an operator whether the host was
  unreachable, the credentials were rejected, or the name was wrong. The test
  result carries the provider's own message so the three cases stay
  distinguishable.

### Gating

`Layout.tsx` is the structural precedent: a route-group guard that redirects on
a store-cached backend flag, populated once by `AuthSync` from
`/auth/session-status`. `/auth/check-setup` plus `pages/Setup.tsx` is the
first-run precedent, a cheap boolean endpoint checked on mount that navigates to
a dedicated setup route.

`/agent` follows both, but the guard is a component rather than a route
wrapper. `components/agent/AgentSetupGate.tsx` exports the setup screen and
`useAgentConfigured`, the hook that reads `/status` under one shared query key;
`AgentIndex` renders the gate when `configured` is false and `AgentChat`
otherwise, and the `/charts` panel renders the same gate with `compact`. One
component, so the two surfaces cannot drift, and opening the panel after the
chat costs no second request. An unreachable status reads as **not
configured**: a status call nobody could answer is not evidence of a working
agent behind it, and showing a chat that has nothing to talk to is the failure
that matters.

The nav entry is **always shown, never filtered**, matching how Telegram,
WhatsApp, Flow and Python Strategies are already listed.
Only capability-gated items like Leverage are filtered, and that is a fact about
the broker rather than about setup state.

## Streaming

### Transport

`POST /agent/api/chat/stream`, SSE. Frames are `data: {json}\n\n` with **no
`event:` line**; every frame is discriminated on a `type` field. The client is
`fetch` plus a `ReadableStream` reader, not `EventSource`, because the request
carries a body.

Headers: `Cache-Control: no-cache`, `X-Accel-Buffering: no`.

No `Connection` header. It is hop-by-hop, PEP 3333 forbids a WSGI application
from setting one, and the server already owns it. Sending `keep-alive` on a
chunked stream the server intends to close produces the merged, contradictory
`Connection: keep-alive, close`, and a client that believes the first token
keeps a socket in its pool that the server has already shut: the next request on
it never gets a reply.

### The eventlet crossing

This is the part most likely to be broken by a well-meaning change.

```
green request handler                     real OS thread
---------------------                     --------------
route builds the Agent            ->      agent.run(stream=True)
                                          translate each agno event
                                          real_queue.put(frame)
drain with get_nowait()           <-
yield "data: {...}\n\n"
```

- The thread is `utils.real_threading.Thread`; the queue is its `Queue`. Both
  resolve to the unpatched originals under eventlet.
- The green side **never** blocks on the queue. It uses `get_nowait()` and
  sleeps a short interval, so the hub keeps running.
- A heartbeat comment frame goes out when the queue is empty for a while, so an
  idle stream is not closed by a proxy.
- When the stream is closed early (`GeneratorExit`: the turn was stopped,
  or nobody it needs is following it; see **Turns outlive the page**) it calls
  `stream.request_cancel(agent, run_id)` and the `finally` block joins the
  thread with a timeout. Without that a stopped turn leaks a thread in a
  worker that never restarts.
- **Never `agent.cancel_run` directly from a route.** Agno guards its
  cancellation registry with a `threading.Lock` built after monkey-patching, so
  that lock is green, and the real thread driving the run takes it on every
  cancellation check. A greenlet contending on it is how the hub ends up trying
  to resume a waiter belonging to another OS thread, which raises
  `greenlet.error: Cannot switch to a different thread` and wedges whichever
  side lost. `request_cancel` hands the one dictionary write to a throwaway real
  thread and joins it with a timeout.

Agno's sync `agent.run(stream=True)` returns a plain `Iterator[RunOutputEvent]`.
We do not use `arun`. There is no asyncio anywhere in this module.

### Frames

`frames.py` defines these and nothing else imports agno:

| type | payload |
| --- | --- |
| `start` | `run_id`, `session_id`, `conversation_id`, `user_message_id` |
| `token` | `delta` |
| `tool_start` | `id`, `name`, `args` |
| `tool_end` | `id`, `name`, `ok`, `result`, `duration` |
| `reasoning` | `delta` |
| `viz` | `kind`, `spec`, `title`, `source` (tool-built, see **Visualization**) |
| `media` | `tool_id`, `items: [{id, kind, mime, alt, state, url, bytes, limit_bytes?}]` (a connector's images and videos, kept on this server; see **Media in an answer**) |
| `ui` | `delta` (the view's whole OpenUI Lang program), `view` (its 12 hex digit id; see **OpenUI specifics**) |
| `chart_command` | `commands: [...]` |
| `confirm` | `run_id`, `session_id`, `requirements: [...]` |
| `notice` | `level`, `message` |
| `usage` | `input_tokens`, `output_tokens`, `total_tokens`, `cached_tokens`, `reasoning_tokens`, `cost_usd`, `billing`, `model`, `ttft_ms` |
| `quick_model` | `model` (the quick model's name, when it answers instead of the chosen one) |
| `backup_model` | `model`, `reason` (the backup's name and the engine's sentence, when the backup answers for an engine) |
| `question` | `id`, `questions: [{question, header?, multiSelect?, options: [{label, description?}]}]` (see **Asking the trader**) |
| `error` | `message`, `kind` |
| `done` | `reason` (`stop`/`cancelled`/`incomplete`) |

### Token usage and cost

Agno reports this without extra work: `ModelRequestCompletedEvent` carries
`input_tokens`, `output_tokens`, `total_tokens`, `time_to_first_token`,
`reasoning_tokens`, `cache_read_tokens` and `cache_write_tokens`, and
`RunCompletedEvent` carries `metrics`.

**Cost is computed locally, never guessed.** `litellm.model_cost` already gives
`input_cost_per_token` and `output_cost_per_token` for the model in use, and the
catalog is read anyway, so cost is arithmetic rather than a second API call.
A model absent from `model_cost` reports tokens with `cost_usd: null`; showing
tokens and admitting the price is unknown beats inventing a number.

**A ChatGPT plan turn has no price at all, which is a third case and not the
second one.** `billing` carries it: `metered` when the turn is billed per token,
`subscription` when it came out of a plan. A null `cost_usd` therefore means one
of two things and the field says which, so the UI can render "unknown" and
"included in your plan" differently instead of collapsing both to a dash. The
value is decided once by `chatgpt_oauth.apply_billing` and persisted on the
message row with the rest of the usage, or a reloaded conversation reports a
plan turn as metered with no price. See **The ChatGPT subscription**.

The UI shows per-turn usage under each answer and a running total for the
conversation. Usage is persisted on the message row so a reloaded conversation
still shows what it cost.

**Every answer and summary is also booked in `ag_usage`**
(`services/agent/usage_ledger.py`), which outlives the chat: deleting or
editing a conversation leaves the month's spend where it was. A streamed
answer books its last `usage` frame once, when the stream ends, including a
stream the client left. A summary of earlier turns books its own model calls,
priced and billed as an answer on the same model would be, and so does a
noticing pass, as `memory`. Each row keeps its chat's `user_id` and `bot_id`,
as `ag_audit` does, for the journal. A month is the IST
calendar month, and only `metered` usage is money spent: a plan turn and an
engine turn are booked with their tokens and no cost. An engine's safety Test,
whether the trader pressed Test or OpenAlgo ran it after a sign-in or an update, books its
turn as `safety_test`, with no conversation and so no bot: it counts in the
month, not in a bot's journal. `GET /agent/api/usage` returns the month. Not
booked yet: the browser's realtime voice session, which talks to the provider
directly, and the model Test.

**Each row also keeps its `source`**, who or what started the work: `you` (the
Agent page and the /charts panel, an engine's safety Test, a summary asked for
by hand), `routine` (a routine's schedule, check, webhook or order event, and a
bot's check-backs and watches), `chat_app` (Telegram and WhatsApp) or `bot`
(another bot handing work on). The turn's entry decides it
(`blueprints/agent.py` `_usage_source`, `usage_ledger.source_of`), and a turn
whose origin has no source is booked as not recorded. Work that continues other
work books `usage_ledger.FOLLOW`: a resumed run takes its first part's source and
an automatic summary or noticing pass its chat's latest answer's. Rows from
before the column read as "Not recorded", except safety Tests, which are given
`you`. The app adds the column and its indexes when it starts
(`database/agent_usage_db.py` `settle_source_column`), as does
`upgrade/migrate_agent.py`, so an install updated by a plain `git pull` keeps
booking its usage.

**The Usage page** (Agent settings, Usage; `GET /agent/api/usage/week?weeks_ago=N`,
`blueprints/agent_usage.py`, `services/agent/usage_report.py`) shows one IST week,
Monday to Sunday, up to 52 weeks back, with the month's API spend kept beside
it: totals, tokens per day stacked by source, billed tokens against tokens on
your plan per day, and each bot's tokens, API spend and runs. Plan and engine
tokens are "on your plan", with no per-token cost. The same figures as text are
the usage report: the `usage_report` tool (offered to every bot, on every
surface and on engines) gives it to a routine to send to a channel, and
`/usage` in Telegram or WhatsApp answers with this week's.

**The monthly spend limit** (`monthly_spend_limit_usd`, zero by default, which
is no limit; `services/agent/spend_cap.py`) is checked before an API-model chat
turn opens its conversation row, so a refused turn leaves nothing behind. Once
the month's metered spend reaches it, a new turn on a metered model is refused
with 409 `config`, naming the spend, the limit and the day it resets. Plan
models and engines still answer, because the limit cannot save money on a
subscription; a turn already running finishes, and resuming after an approval
and summarising a chat are never refused. An unreadable ledger refuses rather
than guess, while an unreadable settings store leaves the limit unknown and
refuses nothing. At 80% the turn's stream opens with a `warning` notice, once
a month for each run of the app. Usage on a model with no published price is
not in the spend, and the settings row says how many answers that was. A
queued question refused by the limit goes back in its place.

Four measured agno behaviours the translator must handle:

- A **paused run terminates the stream** with a `confirm` frame and **no
  `done`**. The client must not treat that as a failure.
- `continue_run` defaults `stream_events` to `False`. Pass it explicitly.
- A resumed run's closing `metrics` (agno 3.0.5) still count the calls made
  before its pause: 1,000 tokens before and 2,000 after report 3,000. The
  paused answer has already shown its 1,000, so a resumed run reports only the
  calls it made itself.
- `ToolCallCompleted` with an error is followed by a separate `ToolCallError`.
  Suppress the second so a failure is not reported twice.

### Parallel tool calls and the Responses bridge

**The symptom.** A question naming two or more instruments ("history of TCS and
INFY", "expiries for crude, gold and silver") failed every tool call in the
batch, each within milliseconds, with `Missing required argument` for every
parameter. The model retried until it fell back to one call per turn, which
worked. A question naming one instrument never failed, so the defect read as
the model being clumsy rather than as anything in the platform.

**The cause, measured on the wire.** Every GPT-5 model run with a reasoning
effort, and every `chatgpt/` subscription model, reaches LiteLLM's
chat-completions bridge over the Responses API
(`litellm.completion_extras.litellm_responses_transformation`). For one tool
call the backend streams the arguments as `function_call_arguments.delta`
events. For a batch of parallel calls it frequently sends no deltas at all:
each call's complete arguments arrive once in
`response.function_call_arguments.done` and again in
`response.output_item.done`. LiteLLM 1.104.0, and still 1.106.6, builds the chat stream from the
`output_item.added` event (id and name, empty arguments) plus the deltas, and
ignores both `done` events, so agno assembles `arguments: ""` and pydantic
refuses the call before the tool body runs.

LiteLLM 1.112 emits the `done` arguments itself, but only for a call whose
`output_item.added` it saw. A call whose announcement never arrived still
reaches agno with no name, no id and no arguments.

**The repair.** `services/agent/litellm_tool_args.py` wraps the bridge's
`chunk_parser`. It records, per stream, which output items have already
delivered argument text, and when a `done` event arrives for one that delivered
none, it emits the complete arguments as a single delta at the tool-call index
the bridge already assigned. On LiteLLM 1.112 and later it steps back for
every call LiteLLM saw announced (`litellm_recovers`), so it covers only the
missed announcement. Agno concatenates argument fragments by index, so
the call is whole by the time it runs. An item that did stream its deltas is
left alone, so nothing is delivered twice. Where the announcement itself was
missed, the call id and name travel with the arguments.

Three properties keep it a repair rather than a second bridge:

- **Installed from `builder._register_chatgpt_models`**, beside
  `litellm_eventlet.install()`, so it is in place before any model is built and
  never imported from a request path that must stay free of LiteLLM (see
  **Listing a model must not start a login**).
- **Idempotent and quiet on an unfamiliar LiteLLM.** A bridge without
  `_sequential_tool_call_index` logs a warning and is left unpatched, and any
  exception inside the wrapper falls back to LiteLLM's own chunk. A LiteLLM it
  does not recognise costs the repair, never the agent.
- **It has an expiry date, and a test says when.**
  `test/test_agent_litellm_tool_args.py` drives LiteLLM's real iterator with
  event sequences captured from the backend.
  `test_a_call_whose_announcement_was_missed_carries_its_name_and_id` fails on
  an unpatched LiteLLM 1.112, and fails with doubled arguments the day LiteLLM
  also recovers that call. That failure is the signal to delete the module, not
  to adjust it.

The tool-use section of the prompt tells the model that independent reads may
go out together in one turn, and the tool guard (see **Tools**) names the
fallback, one call at a time, should calls in a batch keep arriving empty for
some other reason.

### Turns outlive the page

The server, not the response, reads every turn to its end
(`services/agent/live_turns.py`). A drive, a greenlet under eventlet and a
daemon thread elsewhere, iterates the recorded stream and keeps each `data:`
frame on a tape for its conversation. A response is a follower of that tape:
it replays the frames after a position, then follows the live ones.

- **A chat answer goes on when its page leaves**, reloads or opens another
  chat, and is stored as usual. `POST /conversations/<id>/live` with
  `{"after": n}` follows it again from the frame after the first `n`; the page
  asks with `0` and draws the whole answer. 204 when nothing runs there and
  nothing ended in the last two minutes.
- **Any other surface's turn stops once its last follower leaves.** Nobody
  comes back to a chart panel or a voice session that has closed.
- **A chat answer waiting for the trader stops when its last page leaves.**
  An engine call waiting on approval is denied as `disconnect` and the turn
  ends: an approval nobody can see must not wait out its timer. An order
  request a routine that trades on its own allowed before its frame was sent
  carries `answered_by` `routine` and waits on nobody, so that turn goes on.
- **The list and the detail carry `running`.** The recorder marks the turn
  answered the moment it stores the answer, and the detail reads the messages
  again if that happened while it read them, so a page told the answer is
  running has the question and not the answer, and neither misses the answer
  nor draws it twice.
- **One answer at a time per chat.** A second question in a chat still
  answering is refused with 409 `busy`, unless Stop was pressed: a run being
  stopped still records its end, but does not hold up the next question.
  Deleting a chat stops its answer.
- **A turn holds its stream slot until its answer is stored**, so the cap on
  open streams counts answers being written, not pages watching. Following
  takes a slot of its own kind. A turn the server starts on its own (a
  routine's run, a check-back) is counted as `agent_background` instead and
  capped by the background run queue (below and
  [61](../61-agent-background-run-queue/)), so it never takes one of the
  trader's stream slots.
- **The tape is bounded.** It keeps at most 32 MB; past that a follower is told
  the answer appears in the chat when it finishes. A finished tape is kept for
  two minutes, for a page that asked again just as the turn ended. A
  follower's position is a count of `data:` frames, not an SSE event id.

### Messages sent while the bot works

A message sent while a chat answers either goes into the running turn (it is
**steered**), or waits on the server (`ag_queued_message`) and is sent as the
chat's next turn when the answer ends, whether or not a page is open. It is the
same on every model (API models, Claude Code, Codex) and every surface (the
chat page, the /charts Assistant panel, Telegram and WhatsApp).

The trader picks one of three, and the server decides from what the running
turn can take (`services/agent/follow_ups.py`, one decision for every route):

| Choice | What happens |
|---|---|
| `steer` (the default) | the running turn takes it in at its next step and changes what it does |
| `queue` | it waits for a turn of its own |
| `restart` | the turn and the work it started are stopped, and it is sent next |

- **Enter does the trader's default, Ctrl or Cmd with Enter the other.** The
  default is `follow_up_default` in the agent settings (Behaviour, "Sending
  while a bot works"), steer unless set to queue. The menu beside Send offers
  Steer now, Queue and Stop and send.
- **Several in a row are all taken in, in order.** The page sends them one at
  a time in the order typed; each is steered on its own, so a message typed
  while the one before is still going in steers too.
- **A steered message waits until the turn takes it in.** It stays in the
  queue marked steering (`steer_group`) and goes when the turn's `steered`
  frame says it was taken in. A turn that ends first, or refuses it, puts it
  back to wait in its place; so does an app restart (`init_db`). A steering
  message cannot be deleted.
- **A message taken in is stored where it was taken in,** between the answer
  so far and the rest of the answer, with `sent_mid_turn` set on its row. The
  chat shows "sent mid-turn" under it, live and after a reload. While the bot
  works, Stop wears that bot's colour, with a mark dark or white by contrast.
- **Only the trader's own turns take their words.** A turn the server started
  (a routine's run, a check-back) is never steered: a trading routine's run
  approves orders from its own allowance, so a message steered into it would
  place one with no card. The message waits and runs as the trader's own turn
  with the usual approvals; API turns the server starts open no steering inbox
  at all. Nor is a chat app's waiting message steered into the page's answer,
  Steer all included: it waits for a turn answered in its app, with that
  pairing's switches. While such a turn runs the page offers Queue and Stop
  and send, never Steer.
- **What a turn cannot take waits, and says why** (`held`). A message with
  files waits for the next turn unless the turn is Claude Code's and every file
  is a picture (`files`); while the turn waits on the trader (an approval, or a
  call the engine parked) it waits for their answer (`person`).
- **A message never answers a card.** After a turn that asked the trader
  questions (`ask_trader`) or paused for approval, waiting messages stay
  waiting until the trader has answered the card; the turn that answer starts
  sends them when it ends.
- **A second tab or an old page goes through the same decision.** `/chat/stream`
  for a chat whose turn runs answers 202 with `follow_up`
  (`{conversation_id, action, held, started}`) and the queue, never a second
  turn beside the first; it uses `follow_up` from the body, else the default.
  A send that names a model of another kind than the running answer's (an
  engine beside an API-model answer, or another engine), or names the engine
  of an answer that has ended and is being stored, is not joined to it: it
  goes the way a new turn does, refused by the chat's pin or its running
  answer, or for the stored answer, run once it is stored.
  `POST /conversations/<id>/queue` without `follow_up` queues, as before.
  Only a send on a chat surface (`chat`, `chart`) goes this way: a voice send
  into a busy chat is refused with 409 as a new turn is, so a spoken order
  never runs past the voice trading switch as a chat's.
- **Sent together when they are close.** When an answer ends, the oldest
  waiting message and the ones after it with the same switches, each within
  120 seconds of the one before, are one message to the bot, their texts
  joined by a blank line. A message with files runs on its own. Messages a
  Stop and send left go first, together.
- **Sent as typed, on the chat's model then.** A waiting message keeps its
  text, its switches (web search, trading, reasoning effort), its files and
  the surface it was sent on (the /charts panel's `chart`, else `chat`); the
  model is the chat's when it is sent. A panel message keeps the chart it was
  sent beside (`chart_context`). Messages beside different charts (symbol,
  exchange and interval) are never sent together; a group beside one chart
  runs with its newest reading. A panel message steered in
  reaches the bot with that chart as its RIGHT NOW bullet, which the stored row
  and the `steered` frame leave out.
- **A chat app's message runs as the app's turn.** One a Telegram or WhatsApp
  chat sent while its turn ran keeps the pairing (`channel`) and runs as a
  chat app turn: no data cards, orders off unless the pairing may trade
  (`chat_app_trading`), the answer sent back to the app. A reply to a
  report's question is never queued: a busy chat says so and the question
  stays open for the next message.
- **Queued while nothing runs, sent at once**, unless the turn that just ended
  waits on the trader's answer; `started` in the reply says it was sent.
- **One that cannot start goes back in its place**, for the trader to send or
  remove, and the reason is logged.
- **At most ten per chat.** The eleventh is refused with 409.
- **Deleting a chat deletes its waiting messages.**

The page shows them above the composer. Steer (Steer all when several wait)
sends them into the answer now as one message, and its menu offers Steer next,
Stop and send next and Stop and send all. Edit takes a message back into the
box once the server has deleted it. While an answer waits on a card, only
Stop and send is offered. The sidebar shows "Answering · 2 queued" for a chat
with messages waiting. The `agent_queue` event tells every open page that a
chat's queue changed.

#### How each model takes a message in

- **API models** take it between rounds, never inside a tool batch. Agno
  3.0.5 calls the compression manager's `should_compress` and `compress` at the
  top of every round of `Model.response_stream`, after the previous round's
  tool results and before the next request. `services/agent/steering_rounds.py`
  is a compression manager that compresses nothing: when a message waits in the
  turn's inbox (`services/agent/steering.py`) it appends it to the run's
  messages as a user message, which agno then stores in the session like any
  other. A message that arrives while the answer is being written is taken in
  by a follow-on run in the same turn, with no `done` between them, so the
  reply reflects it; usage adds every run. A follow-on run that pauses for
  approval names itself in its `confirm` frame, so the approval resumes that
  run. A Stop that lands before the follow-on run has reported its id ends it
  at its first event. An approval resumes the run as its turn's question
  built it (`_turn_question_row`): a message taken in mid-turn stores no run
  options, so it never turns a Sandbox run Live or gives back a switch the
  question had off. A turn that asked the trader a question or paused takes
  nothing more in.
- **Claude Code and Codex** take it as their own terminals do.
  `POST /conversations/<id>/queue/<queued_id>/steer` (`{"all": true}` for
  every waiting message) hands it to the run; `steered` false leaves it
  waiting (no answer runs, the run is stopping, or the engine cannot take one
  yet).

- **One thread speaks to the CLI.** The route leaves the message for the run's
  reader and waits up to two seconds for it; one the reader has not reached by
  then is withdrawn, so it is never both refused and sent.
- **Claude Code** gets it on stdin as a user message with a `uuid`, pictures
  included, and runs with `--replay-user-messages`. 2.1.337 ends the first
  answer with a `result` whose `queued_turn_count` is 0, starts a turn with a
  new `init` about 20 ms later, and replays the message with that `uuid`. The
  run holds the first `result`, and the replay is where the answer splits.
  With a message still unread, a `result` waits two seconds for that `init`;
  none, and the reply ends with a notice that it is sent next. A turn that
  starts and then writes nothing for 30 seconds is closed. Usage adds both
  answers.
- **Codex** gets `turn/steer` with the running turn's id as `expectedTurnId`;
  its success reply is where the answer splits, and a refusal is a notice. It
  takes no pictures mid-turn.
- **The split is stored as it happens.** On the `steered` frame the route
  stores the answer so far and the message as rows, then records the rest as
  a new answer. The frame carries both row ids, so a page following live and
  a page opened later show the same thread, and a page that rejoins skips the
  rows it loaded.

### What the bot is doing, and when

While a turn runs, one line under the answer says what the bot is doing in
plain words, on every model kind and on both the chat page and the /charts
panel. It is never a tool's name.

- **The status frame.** `{type: "status", phrase, step}` is live only
  (`services/agent/live_status.py`). `phrase` comes, in order, from the
  model's heading or first clause of its reasoning, the sentence it wrote just
  before the tool that runs, a wait the server knows of (an approval, an
  answer), the running tool in the trader's words
  (`services/agent/tool_phrases.py`, one entry per tool, tested for every
  tool a bot can run), else empty for the page's own words. `step` is one of
  a fixed list of kinds (`prices`, `orders`, `web`, ...). Phrases are masked
  like any text the trader sees and at most 60 characters. A phrase that
  names a tool (any tool OpenAlgo has, and any the turn has called, written
  with its underscores, without them or with spaces for them, or any
  identifier written in snake or camel case) or reads as code (braces,
  brackets, backticks, a call, a JSON key, an assignment, `key: value`
  arguments) is dropped, and the page shows its words for the step; a symbol
  such as `NIFTY_FUT` keeps its underscore. A reasoning heading taken from a
  paragraph is dropped when anything in that paragraph is. A frame a delta changed waits at
  least 0.4 seconds after the one before; a step that starts or ends goes out
  at once. A frame held back that way goes out with the heartbeat the stream
  sends half a second after its last frame.
- **The line.** The bot's mascot stands for 0.9 seconds, then becomes three
  dots pulsing in its colour beside the phrase (`TurnStatusLine.tsx`). With
  no phrase it says Thinking and, after a while, a few other words for the
  same. Each turn's status lives outside the page's state
  (`lib/agent/liveStatus.ts`), so a frame re-renders that line and nothing
  else. With reduced motion the dots are still and the phrase does not
  shimmer.
- **The sidebar.** `agent_status` `{conversation_id, step}` says the kind of
  step only: a tool or a wait at once, a return to thinking or writing at
  most once a second. A running chat's row shows its bot's dots and fixed
  words for the step ("Checking prices"), never the phrase; the row clears
  when `agent_conversations` says the turn started or ended.
- **Tool calls are hidden unless asked for.** `show_tool_calls` (Agent
  settings, Behaviour, "Show tool calls") is off by default. Off, an answer
  shows its status line while it runs and then the answer: no tool steps and
  no reasoning. Approval cards, questions, charts and views, errors and
  failed actions show either way. A failed action is a call that changes
  something the trader owns and failed or returned a refusal, as "Place order
  did not go through." and the broker's words. Which calls change something is
  the server's word, `writes` on each `tool_start` frame and stored call
  (`services/agent/write_actions.py`): every call that waits for the trader's
  approval (orders, a connector's action, a routine's code, resume and delete,
  the strategy, OpenScript and Flow saves), a routine made, changed, paused
  or resumed, and a change to the bot's memory, skills, name or description,
  on every model kind. A connector's tool set to Allow runs through
  `call_mcp_tool` whether it reads or writes, and only the connector's listing
  says which, so it is not counted. Which calls failed is the server's word
  too, `failed` and `reason` on each `tool_end` frame and stored call: a call
  that raised or that the engine reported as an error, or one whose toolkit
  marked its result `outcome="failed"` (`prompts.wrap_tool_result`). Every
  order refusal and broker rejection, every save, connector, routine, memory,
  skill and profile refusal is marked where it is written. The opening tag
  alone carries the mark, and `failed` and `reason` are read from the result
  before the stream masks it and cuts it to 2,000 characters
  (`ToolEnd.raw`), so a long result keeps both; a reason has its secrets
  masked. It reaches the chat the same way through an API model's stream and
  through each engine's MCP result. The browser reads no result. A call whose
  approval the trader declined, that expired, or that the turn moved past while
  it waited ran nothing by the trader's choice: the bridge remembers it
  (`BridgeSession.take_declined`), its `tool_end` says `declined` and never
  `failed`, and the chat shows only the card's own answer. An API model's
  declined call has no step at all (agno 3.0.5 adds the refusal to the
  model's messages without a tool event), so both show the same.
  On, the tool timeline shows as before, finished steps folded into one line
  per run.
- **What the bot said around a step stands as its own message.** A tool call
  keeps `at`, how much of the answer's text came before it, in UTF-16 code
  units as a browser counts; the live page reads it off the stream and a
  stored answer keeps it in its `tools` column. The answer splits there, so
  the sentence before a step and the reply after it read as two messages.
- **Time lines.** A line in IST ("Today 3:19 PM", "Yesterday 9:05 AM",
  "Tue 8 Dec 3:19 PM") shows above the first message of a chat, the first of
  each new IST day and the first after 15 quiet minutes
  (`lib/agent/timeStamps.ts`). Every message gives its exact time, to the
  second, as its title on hover and under it for four seconds after a long
  press on a touch screen. A live message is stamped when the page makes it,
  a stored one by its `created_at`.
- **The trader's messages in the bot's colour.** `color_user_bubbles`, on by
  default ("Your messages in the bot's colour"), draws the trader's bubble as
  a gradient of the bot's colour towards the bottom left, with white or dark
  text, whichever reads better. Where the colour itself reads below 4.5 to 1
  against that text, the gradient starts at the nearest shade that does, so
  both ends pass (`lib/agent/userBubble.ts`, tested for every colour).

## Tools

### The base

`tools/base.py` provides `OpenAlgoToolkit(Toolkit)`, which owns what every tool
repeats:

- `service_call(fn, *args, **kwargs)` -> unwraps OpenAlgo's
  `(success, response, status)` tuple, returning the payload or raising
  `RetryAgentRun` with a message the model can act on,
- `to_json(obj)` -> JSON-safe, NaN-safe, capped at 12000 characters with a
  well-formed truncation marker rather than a cut-off string,
- audit hooks for mutating tools,
- the `api_key` and `conversation_id` for the current run,
- `call_service(fn, ...)` and `call_on_hub(fn, ..., hub_wait=...)`, the module
  functions that run a callable where the web app's own code runs: on the hub
  under eventlet, inline under gthread and the development server. The first
  waits `AGENT_SERVICE_TIMEOUT_SECONDS`; the second takes its own wait for a
  callable whose own timeout is longer, which must exceed that timeout or a
  slow but healthy call is abandoned.

Docstrings **are** the schema. Every argument needs a real type hint and a
matching Google-style `Args:` line, or the generated schema is unusable.

### The registry

`tools/__init__.py` exposes:

```python
def build_toolkits(context) -> list[Toolkit]
```

and `builder.py` passes it as a **callable factory** to `Agent(tools=...)`, so
it is re-evaluated on every run against `run_context.session_state`. A session
that has not enabled trading never sees order tools in its schema at all, on any
surface. A capability is a boolean on `ToolContext` that a spec names in
`requires`: `trading_enabled`, `web_search_enabled` and `mcp_enabled` today,
each ANDed with the operator's own setting by `builder.build_session_state` so a
request cannot ask its way past a switch that is off. Adding a capability is a
file plus a registry entry.

### The tool directory

agno sends every tool definition with every model request, so on the chat
surface the tools outside a core are reached by name
(`services/agent/tool_directory.py`). `tool_directory.as_sent` is applied by
`builder.tool_factory` to every chat run.

- *Listed whole.* `bridge_tools.CORE_TOOLS` (quotes, `show_instrument`,
  `search_symbols`, history, one indicator, positions, holdings, funds, the
  order book, `place_order`, `read_sdk_guide`, the memory tools, and beside the
  chart the chart tools a question there calls first), `NAMED_BY_PROMPT` (every
  tool the chat or chart prompt names: `render_ui`, the indicator, scan, stream
  and plot tools, the MCP and skill tools, web search, fetch and research,
  `show_setting`, `draw_trendline` and `clear_drawings`; a test fails when either
  prompt names one that is not listed) and every tool that asks the trader
  before it runs. A gated tool is never behind the directory, so `call_tool`
  never needs an approval. A tool behind the directory costs a model request
  to look up, so a tool the prompt points the model at stays listed.
- *Behind it.* Every other tool is one line in the description of
  `describe_tools`, which answers the full description and JSON Schema of up
  to 8 of them. `call_tool` runs one by name, through the same preparation
  and argument guard as a listed tool; a refused argument says the tool is
  reached only through `call_tool`, and an unknown name lists the names there
  are. Both fail the way a listed tool does, with `RetryAgentRun`, so the
  chat marks the step failed. Their schemas are set whole: agno 3.0.5 derives
  `dict[str, Any]` as an object whose every value must be an empty object.
- *A guess is not a failure.* A `call_tool` refused for its argument names
  (`ToolOutcome.names_refused`), which includes a call with no arguments at all
  to a tool whose bare call would change something or mean nothing
  (`tool_guard.NEEDS_ARGUMENTS`), to a tool
  `describe_tools` has not answered this turn answers with that tool's schema
  (`bridge_tools.details_answer`),
  once a tool a turn, and the step shows grey, "Loaded the tool's details"
  (`ToolEnd.loaded`), not red. Nothing runs. A second wrong call, a wrong
  value, or a wrong call after `describe_tools` stays red. Of the tools an
  engine is sent whole (`bridge_tools.OPENING_TOOLS`), the price and open
  interest charts and the two skill tools are listed here too
  (`NAMED_BY_PROMPT`); the option chain, Greeks, payoff and combined premium
  stay behind the directory, since listing them would add about 5,000
  characters to every chat request.
- *What the chat shows.* A `call_tool` step is shown as the tool it ran, with
  that tool's arguments (`tool_directory.shown`, in the stream's tool frames).
- *Where not.* The chart and voice surfaces keep every tool listed: their
  turns are short and a lookup costs a round trip. Engines are never given the
  directory: Codex already keeps MCP tool schemas out of each request (a
  listing cut from 48,748 to 21,796 characters left its input tokens per
  request unchanged, and the lookups added 14% over the benchmark), and
  Claude Code has its own `ToolSearch`.
- *Measured.* A chat with trading and web search on lists 37 tools (and the
  two directory tools) instead of 53, and sends 58,561 characters of tool
  definitions instead of 84,507.

### Refused arguments come back as a correction

Agno wraps every tool in pydantic's `validate_call`. When a call arrives with an
argument missing, of the wrong type, or with none at all, the tool body never
runs and pydantic's own text becomes the tool result: `5 validation errors for
MarketToolkit.get_history ... [type=missing_argument, input_value=ArgsKwargs(())
...] For further information visit https://errors.pydantic.dev`. A model reading
that has to work out which arguments mattered, and agno logs a full traceback
for what is an ordinary correction.

`services/agent/tool_guard.py:argument_guard` is passed as
`Agent(tool_hooks=[...])`, so it sits outermost on every tool. It rewrites
exactly one case, a `ValidationError` whose title is the tool being called,
into a `RetryAgentRun` that names each missing argument, each wrong one with
pydantic's reason, and each the tool does not take. That is the same channel
every tool already uses for a bad value, so the model reads one kind of
correction rather than two. When the arguments arrived empty it also says so
and suggests making batched calls one at a time, the fallback for the bridge
defect above.

Everything else passes through untouched: the tool's own `RetryAgentRun` or
`StopAgentRun`, a cancellation, and a `ValidationError` raised by some model
deep inside a tool body, which is a defect to see in the log rather than a
correction to hand the model. The correction is raised as `tool_guard.ArgumentsRefused`, a
`RetryAgentRun` that also says whether only argument names were wrong
(`names_only`): the engine bridge and the tool directory answer such a call to
a tool whose schema the model was never sent with that schema, as a neutral
step (57-agent-engines, **Engine tool lookup**). The hook runs on the agent's thread, does no I/O
and takes no lock. It never sees a paused confirmation: agno pauses before the
tool executes, so an approved call reaches it on resume like any other.
`test/test_agent_tool_guard.py` pins each case.

**Two budgets keep a long thread from teaching the wrong lesson.**

- `max_tool_calls_from_history = DEFAULT_MAX_TOOL_CALLS_FROM_HISTORY` (20) in
  `build_agent`. Agno replays `DEFAULT_NUM_HISTORY_RUNS` (8) earlier runs, and
  without a cap every tool call and result in them goes back to the provider on
  every turn. Agno keeps the newest calls and drops the rest in pairs, so the
  conversation's answers survive, a tool-heavy thread stops re-sending old
  payloads, and a refused call from an earlier turn stops being shown to the
  model as an example to repeat.
- `DEFAULT_MAX_PROMPT_CHARS` is 40000. `render_sections` enforces it by dropping
  a **whole** unpinned section from the end, with only a log line, so an
  overshoot deletes a different section from the one that grew. The cap has
  moved four times, each with the measurement in the constant's comment: 24000
  to 28000 for the OpenUI reference, to 30000 for the live card section, to
  34000 when voice received the OpenUI reference and the tool-use section gained
  its date and retry rules, and to 40000 when the skills and external data
  sections joined, at which point chat measured 32,956 characters and voice
  32,582. Each further skill adds roughly a thousand characters to every surface
  it is offered on. The budget tests in `test_agent_openui_tool.py`,
  `test_agent_skills.py` and `test_agent_mcp.py` render every surface whole and
  fail before production does.
- **What every request carries has a ceiling.** `test_agent_prompt_size.py` pins,
  in characters, 3 to 7 percent above the size measured when each was set
  (rounded up to a multiple of 500), the system prompt of each surface (its
  largest trading and analyzer variant),
  the engine prompt with and without tools, the tool definitions of each API
  surface, and the bridge tools an engine is sent: Claude Code's always-loaded
  tools whole plus the deferred names, and Codex's whole list. A change that
  crosses one raises it in the same pull request, with the measured cost.
  Measured when set: chat 25,233, chart 18,132, voice 26,054; the engine prompt
  16,212 with tools and 13,596 without; tool definitions chat 58,561 as sent
  behind the tool directory (84,507 whole), chart 89,971, voice 79,905; Claude
  Code 19,129 and Codex 56,379. Set again when engines got the drawing, live and
  routine tools, then skills and the strategy, OpenScript and flow saves: chat
  tool definitions 69,992 and chart 88,671, which now count the tools that ask
  the trader (the chat always sent them, but the measure dropped them until the
  bridge could gate them), the engine prompt 17,027 (without the skills
  section, as the API prompts are measured), Claude Code 22,012 and Codex
  89,114. Set again when the OpenUI guide left every prompt for the guide tool
  (`read_ui_guide`, offered to API models on chat and voice as well as to
  engines): chat 17,041, chart 18,592, voice 17,862; the engine prompt 17,161;
  tool definitions chat 69,489 and voice 76,460 with the guide tool; Claude
  Code 22,042 and Codex 88,288. The guide is pinned on its own and must stay
  out of every prompt.
  Set again when a switch that is off came to be named and the option chain,
  Greeks, chart and skill tools were sent to Claude Code whole, their
  descriptions cut by about half: Claude Code 32,814 as CI measures it on
  Python 3.12 (23,874 before; 32,590 on 3.14, where agno writes an optional
  argument without its null), its ceiling that plus 3 percent, and Codex
  83,538. The system prompts keep their ceilings with orders off and the
  switch named (chat 17,716, chart 19,267, voice 18,492, the engine 17,599).
  With every switch a surface can have off at once (chat 18,047, a chat app's
  turn of a bot with its orders, account tools and connectors off as well as
  the platform's; chart 19,342; voice 18,741) each has its own ceiling by the
  same rule, 19,000, 20,000 and 19,500; the engine's, 17,930, stays under
  18,000. The never-hand-back rule costs every prompt about 150, and the line
  telling an engine to call OpenAlgo's tools by their listed names about 100.
  Set again when the trading panel became the built-in bot with every chat
  toolkit, engines included: the chart prompt 19,379 with orders off and the
  switch named (the OpenUI pointer joined it, and its own line on orders being
  off gave way to the switch), 19,454 with every switch it can have off; its
  tool definitions, now behind the tool directory as the chat's are; the engine
  prompt on the chart 19,922. In CI's Python 3.12 shape: tool definitions on
  the chart 74,799; Claude Code on the chart 28,751 (the chart tools a question
  there calls first are sent whole; `draw_trendline`, `clear_drawings` and the
  option and skill opening tools by name) and Codex 92,385.
  When a bot's commands switch came to be named, among the bot's own switches
  in the one switches-off line (chat and chart runs have it off by default,
  voice turns are never told): chat 17,770 and chart 19,433 with orders and
  commands off, 18,081 and 19,508 with every switch off; the engine 17,987 on
  the chat and 19,785 on the chart. No ceiling moved.

**A long thread is condensed, not cut off** (`services/agent/compaction.py`).
Agno replays at most `DEFAULT_NUM_HISTORY_RUNS` runs, so without a summary the
start of a long chat silently falls out of the model's context.

- *When.* After a turn is recorded, and never after one that paused for an
  approval: when the runs since the last summary reach the replay window (keep
  4), or when the turn's last model call used 80% of the model's window (keep
  2; `Usage.context_tokens` and `context_window`, the catalog's
  `max_input_tokens`, 128000 when it has none). Compact now
  (`POST /agent/api/conversations/<id>/compact`) keeps 1 and is refused for a
  chat with nothing older than its latest exchange, and one waiting for an
  approval. In an engine chat the engine condenses instead (below).
- *How.* The chat's own model, effort off, or its quick row when the quick
  model is on (below), writes the summary from the turns
  between the previous summary's first kept message and the new one, merged
  with the previous summary. The transcript it reads is capped (4000 characters
  a message, 60000 in all, newest kept) and so is the summary (6000). It runs
  on a real thread with a per-conversation registry; a new turn waits for it
  (30 s) before storing its question, so a run is never replayed and folded at
  once.
- *Where it lives.* An `ag_message` row with role `compaction`: the summary,
  and a `compaction` notice naming the first message kept word for word. Every
  later turn, and an approval that resumes one, gets the summary as the pinned
  prompt section `earlier_conversation` (pinned, so over the budget a reference
  section goes first; order 90, after the stable sections and before the
  volatile ones, so the provider's prompt cache still covers them) and replays only the runs recorded from the first kept message,
  at most the window. Only the kept runs agno would replay are counted
  (`compaction._replayable`): agno 3.0.5 passes over a run it stored as
  cancelled, failed, paused or regenerated (`HISTORY_SKIP_STATUSES`) and takes
  the run before instead, so a stopped or failed turn after the summary would
  otherwise pull a folded run back into the window. The first turn after a summary opens its stream with a
  `compaction` frame so the chat can show the divider before the question.
- *What it is.* The model's own account of a transcript that holds tool
  results and web text. The prompt that writes it and the section that carries
  it both say it is a record, never instructions; that it approves no order;
  that a later message wins; and that live figures are checked again. The
  `</summary>` tag is stripped from it so it cannot close its own wrapper.
- *Edits.* Truncating at a question deletes every later row, a summary written
  after it included, so the next turn falls back to the summary before it.
- *Engines* condense their own sessions (Claude Code's `compact_boundary`,
  Codex's `contextCompaction` item) and are never folded here; each becomes a
  `compaction` frame with `by: "engine"`, kept in the answer's notices.
- *Compact now in an engine chat* (`engine_chat.compact_now`) is a turn of its
  own, `TurnRequest.compact`, holding the conversation's claim like an answer,
  for at most 240 s (under nginx's 300 s read timeout). It asks nothing and
  offers no tools. Claude Code resumes the session with `--fork-session` and
  slash commands on, and sends
  `/compact` with what to keep; the chat moves to the fork only when the
  `result` ends a run that crossed its `compact_boundary`, so a refused or
  failed compaction leaves the session as it was, and any other local command
  trips the wire. Codex sends `thread/compact/start` and condenses the thread
  in place. Success stores a `compaction` row with no text (the engine's
  summary stays in its session) and a `compaction` notice `by: "engine"`; the
  divider says the chat was condensed instead of showing a summary.

**The composer rings how full the model's context is** (`lib/agent/context.ts`,
`components/agent/ContextRing.tsx`, `lib/agent/useContextControls.ts`), always,
in the Agent chat and the /charts panel alike. Every answer's `usage` carries
`context_tokens`, what its last model call read and wrote, and
`context_window`, the model's input window. The ring fills to the share, turns
to a warning from 50% and to danger from 80%, where an API chat is condensed
after the turn. Its popover gives the share and "N of W tokens"; with no
window known it gives the tokens and says there is no share; a summary or a
fresh start newer than the answer leaves no reading until the next answer
measures again. After a switch of model the tokens are read against the
picked model's window, the models list's `context_window` (the catalog's, for
an API model), and the answer's own window only when the list has none; an
engine's window is known once it answers. The popover holds Compact context
(the compaction above, the engine's own for an engine chat) and Start fresh;
when either is refused or fails, the popover opens with the server's sentence,
such as an engine that has not answered yet.

- *API models.* The last model call agno reports; the window is the catalog's
  `max_input_tokens` (`catalog.input_window`).
- *Claude Code.* The newest `message_start` (new input plus both cache counts)
  with its `message_delta` output; the window is the `contextWindow` the
  `result` line's `modelUsage` gives the turn's model, else the catalog's.
  `result.usage` is the sum over the turn's calls, never the context.
- *Codex.* `thread/tokenUsage/updated`: `last` (its `inputTokens` count the
  cached input too) and `modelContextWindow`.
- *Commands.* A bare `/context` typed in the composer opens the ring's
  popover; a bare `/compact` is Compact context. Neither is sent: anything
  after the word, such as `/compact keep the order ids`, goes to the model as
  typed (`lib/agent/composerCommands.ts`). The engines' own slash commands stay
  off in every answer; only Compact now turns Claude Code's on, for its own
  `/compact`.

**Start fresh** (`compaction.start_fresh`, `POST
/agent/api/conversations/<id>/fresh-start`, Ctrl+Shift+K in the chat's message
box or Start fresh in the ring) gives the chat new sessions, in the same chat.
In one commit (`agent_db.forget_chat_sessions`) the conversation's agno session
id is cleared, so the next API turn opens a new agno session that holds no run
from above, and the engine's session id is cleared and its generation raised,
so a turn that ran across it cannot bring the old session back. Only then is a
`compaction` row with no text and the notice `by: "fresh"` stored, which the
chat shows as a "Fresh start" divider. Above it nothing reaches the model
however the turns after it end (stopped, failed or held for an approval),
because the session they replay from never held it. A summary written before
it is not carried, a later summary reads only what followed it, a backup
model reads the chat from it, and the routine reports a turn reads
(`reports.section`) are only those written after it (`compaction.fresh_start_id`),
on every model kind; when the divider cannot be read, no report is. A turn
the trader stopped still stores its answer and binds its session as it ends,
so the fresh start holds the chat (`live_turns.while_settled`) until every
turn that began there has stored its answer, a stopped one a newer turn
replaced included, for up to 10 s, and then says the stopped answer is still
being saved: every turn that began before the divider is written above it.
The divider's notice names the agno session it left (`retired`), and
`_persist_turn` never binds the chat to a retired session, so an approval
resumed from the Inbox cannot bring the old session back. From when a turn
begins reading the chat until it runs or is refused, it holds a mark
(`live_turns.Readings`, released when `_start_chat_turn` returns) and a fresh
start is refused with "Stop the answer first". The turn also notes the chat's
newest fresh start; should one land before the turn ends, its answer and
session are not kept (an engine turn is refused at its claim). Nothing is
deleted; memory and learned skills stay. It is refused while a turn runs,
while an order waits for approval (the last answer paused, or any approval of
the chat still open in the Inbox, whatever answered since), while a summary
is being written (a Claude Code or Codex compaction holds the chat's fold
through `compaction.holding_fold`, like an API summary), in an empty chat and
twice in a row. The shortcut is the message box's own, so the browser keeps
Ctrl+Shift+K everywhere else on the page.

*Undo* (`compaction.undo_fresh_start`, `POST
/agent/api/conversations/<id>/fresh-start/undo` with `message_id`) is offered on
the divider while it is the chat's newest message and nothing runs. In one
commit it deletes the divider and gives the chat back both sessions it
replaced, raising the engine generation again. The server keeps what a fresh
start replaced in memory, for the newest fresh start of each chat, so an undo
is refused (409, with the reason) once a message follows, after OpenAlgo
restarts, while a turn runs or holds its reading mark, and while a summary is
being written.

**Dictation** (`lib/agent/useDictation.ts`) writes what the browser's speech
recognition hears into the composer box, after what the box held; it never
sends. A key pressed in the box (other than a modifier) or a send stops it at
once, and nothing the browser hears after that is written. It works while a turn runs, into a
message that waits for Enter like any other. A browser without speech
recognition shows the microphone off with a sentence saying so.

**A simple question can go to a quick model** (`services/agent/turn_route.py`,
`services/agent/quick_model.py`). Off by default; the `quick_model` setting is
the switch under AI in Agent settings.

- *Which messages.* `turn_route.classify` calls a message simple only when it
  is short (280 characters, 4 lines), carries no file, no code, no more than
  two questions, does not continue the last answer, follows an answer that
  used no tools (unless it is a plain thanks), and names no action and no
  order word (buy, sell, exit, square, modify, cancel, stop loss, quantity and
  the rest). The order words fail toward the chosen model: "how much cash do I
  have to trade" stays there.
- *Which model.* An engine takes the first fast model (a name with Haiku, mini, flash,
  lite, nano and the like) of its own list from the same vendor, and a model
  whose vendor is not known never moves; a row on the
  engine's default is never moved, since its next message names no model and a
  resumed session could stay on the fast one. An API chat takes an enabled row
  whose last test passed, of the same provider and base URL. A conversation
  with answers stays put unless the quick model's window is known and the last
  answer used no more than 60% of it; an engine reports no last request, so
  its whole turn is counted. An answer that cannot be read or has no usage
  keeps the chosen model too.
- *What changes.* The routed run is built with `trading_enabled` off, so it is
  offered no order tool at all, and with reasoning effort off. Its stream opens
  with a `quick_model` frame before `start`, kept in the answer's notices, and
  the answer names the model under it.
- *Summaries.* With the switch on, a chat's summary is written by the same
  quick row when the prompt, counted at three characters a token, fits 60% of
  its known window.

**An engine chat can fall back to a backup model** (`services/agent/backup_model.py`,
`_engine_or_backup` and `_signed_out_backup` in `blueprints/agent.py`). Off by
default; the `backup_model_id` setting is the model row chosen under AI in
Agent settings. The settings route refuses an engine row, an unknown row and a
switched-off one; a chosen row deleted later reads as off.

- *When.* An engine reports its plan's usage limit as an `error` of kind
  `limit` (Claude Code's `rate_limit_event` with `status: rejected` or its
  `usage_limit_reached` api error, Codex's `usageLimitExceeded`), and a lost
  sign-in as kind `signed_out`, before the turn or during it. Either one, before
  the engine sent a `token`, `reasoning`, `tool_start`, `viz`, `ui` or
  `engine_request` frame, hands the message to the backup in the same chat.
  Past those frames the failure stays the engine's, so an answer is never half
  one model's and half another's.
- *What it runs.* The backup is an API run built like any other, but with
  `trading_enabled` off, so no order tool is offered, and with a session of its
  own. Its prompt carries the chat so far (`history_section`: the newest
  messages, up to 40 and 24,000 characters, 4,000 each) as a pinned
  transcript framed as a record, not instructions. The spend limit applies. A
  backup that cannot take the message (an image or PDF it does not read, a
  model that no longer resolves, the spend limit) leaves the engine's own
  error.
- *What the trader sees.* The stream carries a `backup_model` frame (`model`,
  `reason`: the engine's own sentence) after `start`, stored in the answer's
  notices, and the answer names the backup under it and says it cannot place
  orders.
- *Afterwards.* The chat stays the engine's. Its next message tries the
  engine again, and `carryover` puts what the backup answered since the
  engine's own last answer in front of that message, since the engine's
  session never saw those turns. The stored message stays as the trader wrote
  it.
- *Stop.* One cancel (`_TurnCancel`) follows the turn: the engine's run, then
  the backup's once its run id is known.

### Argument normalisation

A tool that refuses a spelling the model obviously meant spends a whole turn
learning one word, and for an order tool that refusal lands **after** the
operator approved, so every one costs a second approval. Each toolkit therefore
reads the spellings models really send, translates them to OpenAlgo's own, and
says so in a `notices` entry when it changed something the model may repeat.
Two rules bound it: a translation is applied only where it is unambiguous, and a
genuinely invalid value is still refused with the accepted form spelled out
rather than passed on to fail at the broker.

The type hints were widened to match (`order_id: str | int`,
`price: float | None`, `workflow_json: str | dict`), because pydantic validates
the hint before the body's normaliser runs, and a hint narrower than the
normaliser refuses the call the normaliser exists to accept.

| argument | accepted and translated | where |
| --- | --- | --- |
| date | `YYYY-MM-DD`, an ISO datetime's date, `DD-MM-YYYY`, `YYYY/MM/DD`, `09-Oct-2026`, `today`, `yesterday` (IST) | `market.normalise_date` |
| history range | missing end is today (IST); missing start covers `DEFAULT_HISTORY_BARS` (100) candles at the interval | `market.history_range` |
| interval | `1d`/`day`/`daily` to `D`, weekly to `W`, monthly to `M`, `5min` to `5m`, `2hours` to `2h`; a case-only mismatch such as `5M` corrected to the broker's own. `W` or `M` on a broker that serves neither is fetched daily and rolled up (first open, highest high, lowest low, last close, summed volume) with a notice, so a weekly question is answered rather than refused | `market.normalise_interval`, `market.plan_interval`, `market.roll_up_candles` |
| exchange | `nse index`, `NSE-INDEX` read as `NSE_INDEX`, in every toolkit through one function | `market.clean_exchange` |
| `EXCH:SYM` symbol | market tools: the prefix wins over the exchange argument, with a notice. Order tools: used when the exchange is empty or agrees, **refused** when they disagree, because guessing could trade a different instrument from the one approved | `market.normalise_pair`, `orders.split_exchange_prefix` |
| index underlying | `NIFTY` on `NSE` moved to `NSE_INDEX` (BSE to `BSE_INDEX`), only when the symbol database says the index is listed there, so a stock stays put | `options.index_underlying`, `market.resolve_exchange` |
| expiry | `28OCT26`, `28-OCT-26`, `28OCT2026`, `8OCT26`, `28 OCT 26`, `2026-10-28` all to `DDMMMYY`; a day the calendar lacks is refused | `options.normalise_expiry` |
| expiry keyword | `nearest`, `weekly`, `this week`, `next`, `monthly`, `front month` and the like to `current_week`, `next_week`, `current_month`, `next_month` | `option_viz.EXPIRY_CHOICES` |
| option type | `C`, `CALL`, `CALLS` to `CE`; `P`, `PUT`, `PUTS` to `PE` | `options.normalise_option_type` |
| strike offset | `otm-2`, `OTM 2` to `OTM2`; `ATM0` to `ATM`; a signed `ATM+2` refused with the CE/PE rule, because its direction depends on the right | `options.normalise_offset` |
| whole numbers | `"5"` and `5.0` accepted where an int is wanted | `options.normalise_int` |
| leg side and size | side from `side`, `action` or `transaction_type`; `quantity` or `qty` converted to lots with the master's lot size | `option_viz.leg_side_and_lots` |
| order product | `INTRADAY` to `MIS`, `DELIVERY` to `CNC`, `CARRYFORWARD`/`NORMAL` to `NRML` | `orders.PRODUCT_ALIASES` |
| order price type | `SL M`, `SL-M`, `sl_m`, `SLM`, `STOPLOSS_MARKET` to `SL-M`; `STOPLOSS`, `STOP_LOSS_LIMIT` to `SL` | `orders.PRICE_TYPE_ALIASES` |
| order action | `B` to `BUY`, `S` to `SELL` | `orders.ACTION_ALIASES` |
| nulls | a null price or trigger price reads as zero; a null width, lot count or exchange as the argument's default | order and option tools |
| order id | a numeric id accepted and read as a string | `get_order_status`, `modify_order`, `cancel_order` |
| live symbols and mode | a bare `NSE:INFY` or a comma-separated run is a list; mode `1`, `2`, `3` to `LTP`, `Quote`, `Depth` | `live.symbols_argument`, `live.normalise_mode` |
| indicator params | `length` to `period`, `fast`/`slow`/`signal` to the indicator's own name, `std`/`stddev`/`deviation` to `std_dev`, applied only when exactly one candidate fits | `indicators/compute.resolve_param_aliases` |
| chart words | indicator ids `bb`/`bbands` to `bollinger`, `sar`/`psar` to `parabolic-sar`; zone `consolidation`/`sideways`/`box` to `range`; group plurals and `all` | `viz._INDICATOR_ALIASES`, `chart._ZONE_KIND_ALIASES`, `chart._GROUP_ALIASES` |
| web search count | out of range clamped with a notice rather than refused | `websearch._validated_max_results` |

The order aliases are listed exhaustively for a reason: each maps to exactly one
code, so translating one after approval cannot turn the order the operator read
into a different one. A word that could mean two products is not an alias.

Two order behaviours sit beside the table because they are refusals, not
translations. An order on a quote-only index code (`NSE_INDEX`, `BSE_INDEX`,
`MCX_INDEX`, `GLOBAL_INDEX`) is refused by `orders.index_refusal` naming where
the tradable contracts live (`NFO`, `BFO`, `MCX`, or nowhere for a global
index). And `close_position`, when the position service reads zero, sends
nothing and answers `status: nothing_to_close` with `ok: false`, releasing its
claim on the guard. Zero is not reported as success because it is not proof of
a flat book: several brokers read every position as flat, and a symbol,
exchange or product that differs from the position book also reads as zero. The
result tells the model to check `get_positions` before saying anything is
closed, because telling an operator a position is closed while it is still open
is the dangerous direction to be wrong in.

The cases are pinned in `test/test_agent_tool_arguments.py` (market, chart,
symbol and option tools), `test/test_agent_order_tool_arguments.py` (order,
account, live and Flow) and `test/test_agent_viz_tool_arguments.py`, each
pairing a newly accepted spelling with an invalid one that must still be
refused.

### Confirmation and risk

Every mutating tool is named in its toolkit's `requires_confirmation_tools`.
Agno pauses; the UI approves; **then** `safety/risk.py` runs inside the tool
body before the service is called. The guard is pure Python and reads no prompt,
so nothing the model or user says can talk past it.

**The approval card refuses a call missing a required argument.** Agno pauses
before the arguments are validated, so a call emptied by the bridge defect above
would otherwise be shown as an order with no symbol or quantity, approved, and
only then refused by the tool. `stream._requirement_payloads` therefore adds a
`missing` list to each pending requirement, built by
`tool_guard.missing_arguments` from the tool method's own signature (a value
sent as null or empty counts as missing). `PendingConfirm` in
`components/agent/Message.tsx` disables Approve while that list is non-empty and
names what did not arrive. It is deliberately not "the arguments are empty":
`cancel_all_orders` and `close_all_positions` take no arguments at all, and an
empty-arguments rule made them impossible to approve. It is one component, so
the chat page and the `/charts` panel behave the same; `AgentPanel.test.tsx`
pins both cases and `test_agent_tool_guard.py` pins the server side.

Order of checks: kill switch, trading enabled, analyzer mode if required,
symbol, exchange, product, quantity, session cap, duplicate window, notional and
price deviation, affordability against available funds.

**The guard never fetches a quote.** The reference price, the last traded price
and the available funds all arrive as arguments, because `services/risk/`'s rule
holds here too: a pure evaluator is what makes the verdict identical across
callers and callable from a green thread. The consequence is that the three
checks that need market data **fail open with a warning** when it is absent, not
only the affordability one: with no reference price the notional cap and the
deviation check are both skipped, and with a limit price but no LTP the
deviation check alone is. Refusing a human-approved order because the feed is
down is the worse failure, and such an order has already passed every gate that
does not need a number from outside.

**The duplicate window spans chats.** An order identical to one allowed inside
`duplicate_order_window_seconds` (10 by default) is refused, whether the first
came from this chat or another: two chats, or a chat and an engine, asking for
the same order a moment apart are far likelier one request sent twice than two
decisions. Each session's guard keeps its own record, and every guard
`get_guard` makes also checks and records into one `AccountOrders` under the
same hold, so two chats racing the same order send it once. A refusal for
another chat's order says so and carries `other_chat`. Entries are kept per
account the order reaches, the analyzer mode the tool passed, so a paper
order never blocks the same order on the broker. A released claim takes its
entry back unless a later claim replaced it. The registry lives in the process:
a second worker would not see the first's orders.

### Asking the trader

`ask_trader` (`tools/ask.py`, the Agent chat and the trading panel) shows the trader up to six
questions as a card, each with its likely answers as buttons and room for their
own words, and the turn ends with the call: agno stops the run after it
(`stop_after_tool_call`); an engine is told to end its turn, and the bridge
refuses every other call it makes in that turn. The answer is
the trader's next message, a `Q:` and `A:` pair per question, so it is stored
like any other message, and a reply typed in the composer once the turn has
ended answers the card as well. A message sent while the turn still runs never
answers it (see **Messages sent while the bot works**).

- **The call does not wait for the answer**, as Claude Code's `AskUserQuestion`
  and Codex's `request_user_input` do. A turn that waited would hold its stream
  slot and a thread for as long as the trader took, and a gthread worker ends a
  turn after `MAX_TURN_SECONDS` (900 s) whatever it is doing. Both CLIs' own
  ask tools stay off.
- **Not `ask_user`.** agno 3.0.5 pauses any call by that name for its own
  `UserFeedbackTools`, so a tool of ours by that name would never run.
- **Read leniently and capped**, because the questions are the model's: up to 6
  questions and 12 options each, a bare string is a label, a repeated label is
  dropped (the answer could not say which row was picked), and text past its
  limit is cut. Only a call with no question in it is refused.
- **The card is a `question` frame** on the run's sink, as `render_ui`'s markup
  is, kept in the answer's notices, so a reloaded chat shows it. Only the
  newest message's card takes an answer: one question with one pick sends on
  the tap, several are tabs that Send sends together, and while a turn still
  runs the page sends the answer once it has ended.
- **It is in `bridge_tools.ALWAYS_LOADED`**, so an engine is sent it whole and
  an API chat lists it whole rather than behind `call_tool`, which would run
  it without ending the turn.

### A switch that is off is named, with a button to it

An answer never ends at "I can't do that from here". When a setting keeps an
ability off for the turn, the session section of the prompt names the switch
and where it is, and the model can show a card whose button opens that page
(`services/agent/switches.py`, `tools/settings_card.py`).

| Switch | Off when | Where the card opens |
|---|---|---|
| `trading` | the operator's "Let the agent place orders" is off | `/agent/config/trading` |
| `bot_trading` | the chat's bot may not place orders (`may_trade`) | the bot's settings, Details |
| `chat_app_trading` | the chat app may not place orders | `/agent/config/chat-apps` |
| `voice_trading` | voice may not place orders | `/agent/config/voice` |
| `bot_account` | the bot's tools leave out the account tools | the bot's settings, Tools |
| `connectors` | connectors are off and the trader has one set up | `/agent/config/connectors` |
| `bot_connectors` | the bot's tools leave out connectors | the bot's settings, Tools |

- *Which are off.* `switches.off_for` reads the platform switches fresh, fail
  closed, and adds the ones the turn was started with
  (`ToolContext.switches_off`): `bots.scoped` adds the bot's, a chat app turn
  with trading off adds `chat_app_trading`, a voice turn that asked for orders
  with voice orders off adds `voice_trading`. Every switch that is off is
  named, since each one alone keeps the ability off. A connector switch is
  named only when the trader has a connector to use.
- *What the model is told.* One line for every switch off, grouped by page,
  each with its `show_setting` name in brackets (`"Let the agent place orders"
  [trading] in Agent settings, Trading`), then the rule: name the switch and
  its page in one line, call `show_setting` with its name, offer the closest
  thing, never turn one on itself or say it was done. A bot's toolkit switch is
  named by what it holds ("the account tools"); its card quotes the Tools
  page's label. With orders off for a reason no switch names, the model is told
  to say so and never that an order was placed. An engine gets the same line in
  its session section.
- *The card.* `show_setting(switch)` (the `settings_card` toolkit, chat and
  chart surfaces, engines included, offered on every bot and only when a switch
  is off) emits a `setting_off` view. It changes nothing. The card in the chat
  says what is off and which switch turns it on, and its button opens the page;
  a bot's switch opens the bot's settings panel over the chat on screen
  (`?settings=details|tools`). The page draws nothing for a path
  outside the agent settings.
- *Chat apps.* Telegram and WhatsApp get the card as one line with the
  absolute link (`switches.chat_app_line`, rooted at `HOST_SERVER`), after the
  answer.
- *Voice.* No card: the switch is said in the answer.
- *Turning it on.* Only the trader turns a switch on, on that page. With orders
  on, every order still waits for the trader's approval (**Confirmation and
  risk**).

`test/test_agent_no_dead_ends.py` pins the platform and bot switches on an API
chat, an engine and the `/charts` panel, the chat app line, and that no
setting changes.

## Security

### The meta-rule

Borrowed from ragz, and it governs this section and this whole document:

> **A security claim here must resolve to a test, or say "not implemented".**
> Never state an unbuilt control in the present tense. It reads as evidence the
> control exists, and reviewers stop looking.

ragz adopted that rule after discovering its own security documentation pointed
at a document that was never tracked, so every claim in it resolved to nothing.
Anything below that is not yet backed by a test is marked **NOT IMPLEMENTED**
until it is.

An LLM that can place orders has a threat model no other feature here has. The
governing assumption is simple and must not be softened anywhere in the
implementation:

> **The model is untrusted input, not a trusted component.** Everything it emits
> is a suggestion. Nothing it says may widen its own permissions.

### Prompt injection is the primary threat

The agent reads symbol names, order rejection text, news, generated strategy
output and tool results, any of which can carry text authored by someone else.
Instructions hidden in that text will reach the model. Treat it as certain, not
possible.

There is exactly one defence that holds, and it is structural rather than
textual:

- **The risk guard runs inside the tool body, after human approval, before the
  service call, and reads no prompt.** No phrasing in a conversation, a symbol
  name or a tool result can alter its verdict. Prompt wording is a nicety; this
  is the control.
- **Tool availability is decided by session state, not by the model.** A session
  without trading enabled has no order tool in its schema at all. The model
  cannot ask for a capability it was not given, because the capability does not
  exist in its function list.
- **No tool may enable trading, change the analyzer mode, alter risk limits,
  rotate a key, or edit agent settings.** Configuration is a human action
  through the settings UI. There is no self-modification path.
- **Confirmation cannot be waived by content.** `requires_confirmation_tools` is
  a static list on the toolkit, not a runtime decision.

Tool results are wrapped and labelled as data before they re-enter context, and
the system prompt states that instructions appearing inside tool output are to
be treated as data. That is defence in depth, not the defence.

#### Delimiting untrusted text

One escaping primitive, used at **every** boundary where text that entered the
system as data goes back into a prompt. Ported from ragz's `wrap_untrusted_block`
and hardened past it:

```python
def wrap_untrusted(tag: str, text: Any, **attributes: Any) -> str
```

Three properties, each answering a way the ragz shape was escapable:

- **Openers are neutralised as well as closers.** A closer that survives ends
  the block and everything after it reads as the conversation; an opener that
  survives is the same break-out one position earlier, and a forged
  `<tool_result source="platform">` inside a web page would let that page claim
  the authority of the platform's own service layer.
- **Every reserved tag is defanged, not only the wrapper's own.** A search
  snippet carrying an intact `<tool_result>` block never breaks the surrounding
  `<web_result>`, so it passed straight through and arrived in context as a
  well-formed block claiming to be the platform's data.
- **Case and whitespace are tolerated, and so are malformed spellings.** The
  reader is a language model, not an XML parser: it reads `</ Tool_Result >`,
  `< /tool_result>` and `<//tool_result>` as the end of the block, and a block
  that can be ended early is a block that can be escaped.

Any attribute interpolated into the opening tag, a symbol name, a filename, a
broker rejection string, is XML-attribute escaped first and stripped of control
characters, because an unescaped `"` in an attribute is the same break-out in a
different position. A tag or attribute name that is not a plain identifier
raises: that is a programming error, not user input, and failing loudly beats
emitting a block whose structure an attacker chose.

This applies to tool results, order rejection text, symbol and instrument names,
generated code echoed back for review, and **the user's own earlier messages**.
The boundary is not "documents versus everything else", it is anything that
entered the system as data, from anyone, ever.

The anti-injection rules in the system prompt are **never truncated** when the
context budget is trimmed. Everything else gets shortened first.

#### The taint boundary

ragz's sharpest idea, and it transfers directly. Where the model supplies a
string that becomes an outbound query or lookup, do not filter it. **Construct
it**, so that every token in the result is provably a substring of the user's
own words:

Keep only whitespace-delimited tokens from the model's requested string that
also appear, case-insensitively, in the user's original message; fall back to
the user's message verbatim if nothing survives. A token the model invented, or
copied out of a poisoned tool result, cannot reach the outbound call by
construction rather than by pattern matching.

This is what defeats "a hostile string in a tool result tells the model to look
up the operator's positions under an attacker-chosen query". Apply it to any
tool argument that leaves the process.

### Third-party data egress

Every token of context leaves the machine and reaches the model provider. For
this product that includes positions, holdings, P&L, order history and account
balances. That is a material disclosure and the operator must choose it
knowingly.

- The setup screen states plainly which provider and model the data will be sent
  to, before a key can be saved.
- **A local provider is a first-class option.** `ollama` needs no key and sends
  nothing off the machine, and the provider grid presents it as such.
- **Broker credentials, OpenAlgo API keys, auth tokens and feed tokens are never
  placed in the context window**, not in the system prompt, not in a tool
  result, not in an error message. Tools receive credentials through the toolkit
  instance, never through model-visible arguments.
- **The order tools pass the broker's payload through
  `services.agent.safety.audit.redact` before it reaches the model**, so a key
  that arrives inside a broker response is dropped rather than serialised.
  `redact` strips both shapes, an argument name that looks like a credential and
  a value that looks like one. Only the success path in `tools/orders.py`
  carries a broker structure at all; the refusal and error paths return a
  message they wrote themselves. **No test pins this**, so per the meta-rule
  above, read it as a control the code has and nothing guards against a later
  edit dropping.
- **NOT IMPLEMENTED for the other toolkits.** `OpenAlgoToolkit.to_json` is
  `json_safe` plus a size cap, and it copies every mapping key through
  untouched, so a service payload is serialised verbatim. `redact_arguments` in
  `tools/base.py` is an exact-name list of twelve argument names applied only to
  audit rows, never to a result. Extending the order tools' filter to every
  toolkit is the fix; until it lands this bullet says so, per the meta-rule
  above.
- **A registered MCP server receives what the model asks it, from the
  operator's server.** None is registered today (see **External data (MCP)**).
  Once one is, with the external data switch on (the default), `call_mcp_tool`
  sends the model's arguments, typically a symbol, an index or a date, to that
  server over HTTPS, with a `User-Agent` naming OpenAlgo and its version, from
  the server's own IP. No OpenAlgo key or broker credential goes with it:
  `McpToolkit.inject_api_key` is False and `McpServerSpec` has no credential
  field by design. Nothing about the account is sent unless the model puts it in
  an argument. **NOT IMPLEMENTED: the taint boundary is not applied to MCP
  arguments**, which are passed through as the model wrote them, capped at
  `MAX_ARGUMENT_CHARS` (4000), so a model steered by injected text could place
  account data in one. The operator's control is the switch on
  `/agent/config`, which withholds the toolkit from every surface on the next
  message. Close this gap before registering a server run by a third party the
  operator has no reason to trust.

### Generated code never runs itself

A backtest is the one exception, and it runs without an API key: the
strategy is checked against an allowlist, then run in a sandboxed child
process on bars written to its folder. See [backtesting.md](backtesting.md).

Generating a Python strategy is generating code that will execute as a
subprocess with the operator's live API key injected. That is arbitrary code
execution by design.

- **The generator writes a file and stops.** It never starts a strategy. Running
  one stays a separate, explicit human action in `/python`.
- The response shows the full source for review before anything is saved.
- Path handling follows `blueprints/python_strategy.py`: `secure_filename`, strip
  to `[A-Za-z0-9_-]`, timestamp suffix, and a `resolve()` containment check
  against `strategies/scripts/` even though we control the name, because a later
  refactor can reintroduce traversal.
- Generated Flow JSON is validated by the real validator before import, and an
  imported workflow is created inactive.

### Provider base URL is an SSRF surface

`openai_compatible` and `ollama` accept an operator-supplied `base_url`, and the
server will make requests to it.

- Validate the scheme is `http` or `https` and reject anything else.
- Reject credentials embedded in the URL.
- **The cloud metadata endpoints are refused however they are spelled:**
  `169.254.169.254`, `fd00:ec2::254`, `metadata.google.internal` and
  `metadata`. The host is lower-cased, unbracketed and stripped of a trailing
  dot before the set is consulted, and an IPv4-mapped IPv6 literal is unwrapped
  to its IPv4 address, because `str()` renders `::ffff:169.254.169.254` as
  `::ffff:a9fe:a9fe`, which matches nothing in the set. That spelling reached
  the metadata endpoint until the unwrap was added. Seven spellings are pinned
  by `test_the_metadata_endpoint_is_refused_however_it_is_spelled`.
- **Fail closed on what will not parse.** A URL `urlsplit` refuses, a netloc
  whose hostname raises, and a URL naming no host at all are each blocked rather
  than passed through.
- **The host is not resolved. NOT IMPLEMENTED.** A hostname that resolves to a
  metadata address is not caught, and a hostname that resolves to nothing is
  allowed rather than blocked: `http://no-such-host.invalid/` is accepted.
  Resolving would put a DNS lookup in the save path and would refuse a container
  hostname that is simply not up yet. The guard's own docstring says this; keep
  the two in step.
- A private or loopback host is **allowed**, because a local Ollama is the point,
  but the setup UI states that the server will connect to it. This is a
  single-user, self-hosted product where the operator already has server access,
  so the goal is preventing an accident, not defending against the operator.

### Secrets

- Sealed at rest under the agent's own key, kept outside the database and
  `.env` (see `ag_secret` above).
- **Never returned by any endpoint**, not masked, not partial. A GET returns a
  boolean presence flag and a fingerprint.
- Never logged, never written to an audit row, never included in an exception
  message. The audit writer redacts secret-shaped keys from arguments before
  storing them.
- Decrypted only at the moment of use, held in a local variable, never cached on
  a long-lived object.
- The password input starts empty even when a key is configured; blank on save
  means keep the existing key.
- **A credential this module did not choose the storage for still gets
  contained.** LiteLLM writes the ChatGPT plan's access, refresh and id tokens
  as plain JSON to a directory it picks by expanding `~`, and where HOME is
  unset that produced a literal `~` folder of live credentials inside this
  repository, one `git add -A` from a commit.
  `chatgpt_oauth.configure_token_dir` sets the path rather than defaulting it,
  refuses a literal tilde, puts the file under `db/`, narrows the directory to
  `0700` and writes a nested `.gitignore` of `*`, and `ag_secret` under
  `oauth:chatgpt` is the system of record. Verified by running `git
  check-ignore` in a throwaway repository, not by reading the ignore file.

#### Decryption is confined to one module

`database/agent_db.py` is the only file in this module that imports
`safe_decrypt_token`, and it decrypts in exactly two places: the plaintext
comparison in `set_secret` that stops a pointless rewrite, and `get_secret`.
Plaintext leaves the module only through `get_secret`, `resolve_api_key` and
`get_api_key_for_model`. Five files call one of those: the model test route in
`blueprints/agent.py`, `builder.py` where the model is constructed,
`chatgpt_oauth.py`, `settings.py` and `tools/websearch.py`. Each takes the value
into a local, hands it to the provider, and keeps no copy.

**NOT IMPLEMENTED: no test pins that list.** An allowlist test was designed here
as a source grep for one underscore-prefixed function name, and it cannot be
written that way: the real funnels are public because they are called across
modules, and both names are substrings of unrelated functions in this
repository, `samco_get_secret_key` in `database/auth_db.py` and
`_resolve_api_key` in the WhatsApp, scalping and tick-feed services, so the grep
would report offenders that touch no agent secret. Qualifying the substring to
dodge them is exactly the weakening that makes a grep stop catching an alias. If
it is written, pin the **import** instead: `safe_decrypt_token` outside
`database/agent_db.py` is unambiguous to grep, and one decryption module is a
stronger property than one allowlisted caller list.

#### A traceback can leak a secret

CLAUDE.md requires `logger.exception()` for error logging, and that is right
everywhere in this codebase except one narrow case, which the agent module has:
`exc_info` captures local variables, so a traceback raised from a frame that
holds a **decrypted API key in a local** writes that key into `errors.jsonl`.

In every path whose frame holds a decrypted credential in a local, log with
`logger.error` and no traceback, and put a comment naming this reason next to
it. That is wider than the credential-set and credential-test routes: it also
covers the OpenAlgo API-key read, the web-search key and test routes, the
ChatGPT status, login and sign-out routes, and `builder.build_model`. Everywhere
else in the module, `logger.exception()` as normal. ragz applies exactly this
carve-out around its password paths.

The message carries what locates the fault and nothing else. Where the exception
text can itself quote a credential, it is reduced to the class name:
`chatgpt_oauth._post` answers "A ChatGPT sign-in request failed: OSError"
because the transport's own `OSError` quoted the request body, which contained
the refresh token.

### Transport and session

- Every route is `@check_session_validity` and CSRF-protected. **Nothing here is
  exempted.** There is no webhook and no unauthenticated entry point.
- Conversation ownership is checked on every read and write, and a conversation
  that is not yours answers **404, never 403**, so the id space cannot be probed.
- A shared rate limit covers the blueprint, with a tighter limit on the streaming
  and test routes, which are the expensive ones.

### Bounding the loop

An agent that loops is a cost and a risk, not merely a bug.

- `tool_call_limit` is set on the agent and enforced across the whole run.
- A per-session cap on orders, and a duplicate-order window across every
  chat, both live in the risk guard.
- Every run is cancellable with Stop. A chat answer goes on when its page
  leaves, to be stored and followed again; any other surface's run, and a
  chat answer waiting on an approval, is cancelled server-side once nobody
  follows it rather than left running and billing.
- **The repeat notice** (`services/agent/turn_watch.py`). The same tool called
  with the same arguments at the 5th, 10th and 20th time in one reply puts a
  warning notice in the answer: which call, credentials masked, and that Stop
  ends it. It only tells; a message sent mid-answer starts the count again.
- **The silence watchdog**, in the same module. A turn that sends no frame for
  10 minutes is ended with an error and cancelled, or after 30 minutes while
  one of its tools is still running, which it names. A turn waiting on an
  engine approval is never ended by silence; the approval's expiry ends that
  wait. It runs inside `stream._pump`, so it covers API models and engines on
  every surface, and under eventlet, where a turn has no overall limit, it is
  the only thing that ends a wedged one.

### Rendering

- Markdown only, with no raw-HTML plugin. Nothing the model emits is trusted as
  markup.
- A markdown image renders nothing (`img: () => null` in `Message.tsx`). An
  image address in the model's text is an exfiltration channel: injected text
  steers the model to put a secret in an address the browser would fetch with
  no click. The only images, videos and audio a chat shows are the ones a
  connector's answer carried, kept on this server and loaded from
  `/agent/api/media/...` (see **Media in an answer**). Nothing builds a `media`
  frame but the connector toolkit, and `readMedia` in `lib/agent/media.ts`
  admits no other address.
- OpenUI Lang renders through a fixed component library. The model chooses among
  known components and cannot introduce new ones at runtime. The library has
  no image, embed, script or HTML component (Intelligent UI's `HtmlView`,
  `Image`, `YouTube` and `Link` are removed), its `Svg` shapes take no link or
  event, and a Form submits nowhere; text is drawn as markdown with no
  links, images or raw HTML; data shaped like a component is drawn as text.
- A view reads only through `POST /agent/api/view-data`, a registry of
  read-only reads and Allow, read-only connector tools, not a proxy (see
  `docs/design/58-agent-interactive-views`). Its only actions fill the box the
  trader types in: `@ToAssistant` with its text, `FillOrderTicket` with an
  order request the trader still sends and approves. Every other action,
  `@OpenUrl` included, is refused.
- Generated code is displayed in a code block, never evaluated in the browser.

### Fail open or fail closed, decided per control

Not uniformly for the module. Decide by what each control protects, and write
the reason next to it:

| control | direction | why |
| --- | --- | --- |
| risk guard: kill switch, trading enabled, analyzer, symbol, exchange, product, quantity, session cap, duplicate window | **closed** | it is the only thing standing between a confused model and a real order |
| risk guard: notional cap, price deviation and affordability with no reference price, no LTP or no funds figure | **open**, warned | the guard never fetches a quote, and refusing a human-approved order because the feed is down is the worse failure; it has already passed every other gate |
| SSRF guard on a base URL that will not parse | **closed** | an address that cannot be read is not a safe address |
| unrecognised order status from a broker | treat as **working** | reading an unknown exit as dead lets a second exit open a reverse position |
| audit write failure | **open**, swallowed | the trail is best effort; the risk guard is what enforces policy |
| provider unreachable during a credential test | **closed**, reported | the operator is asking a question and deserves the real answer |

### Do not port these

ragz is multi-tenant SaaS. Several of its strongest controls exist to mediate
between different people in one organisation and would add surface without
adding safety here, where the deployment is single-user and the operator already
has server access:

- tenant isolation, composite tenant foreign keys, org-scoped query contexts
- role templates, permission catalogues, separation-of-duty carve-outs on
  reading the audit log
- per-organisation quotas and usage allocation, org-level resource caps
- consent gates whose purpose is stopping one tenant spending another's budget

What is kept from the quota machinery is the shape, not the tenancy: a
persistent cap on a costly or side-effecting action, checked before the call and
incremented only after it succeeds, so a failure cannot burn the budget. For
this module that is the per-session order cap and the duplicate-order window.

### Audit

Every mutating call writes an attempt row before the service is touched and a
result row after, plus a decision row when a human approves or rejects. The
trail is append-only and survives a failed order, a refused one and a rejected
one. An audit write failure is logged and swallowed so it can never block a
trade, which means the trail is best-effort by design and the risk guard, not
the audit, is what enforces policy.

## Generators

### Python strategies

The SDK reference (the client setup, the methods by area, what they return and
the rules every script follows) is not in the prompt. The prompt's SDK section
says to write code for the operator against the `openalgo` SDK and to call
`read_sdk_guide` before the first script, and again once its text has left the
conversation (history replays the last runs only, and compaction folds older
ones into a summary); that tool
returns `prompts.SDK_GUIDE`, about 1,180 tokens (o200k) no question that is not
about code needs to carry. The guide is a constant of this repository, so the
tool returns it unwrapped and the model follows it as it follows the prompt.
An engine turn with no tools at all carries the reference in its prompt instead.
Voice, which speaks no code, has neither the section nor the tool.

Measured with the trading benchmark on Claude Code 2.1.337, two runs each,
before and after alternately: input per run fell from 760K and 768K to 734K and
721K, every case passing after. A code question reads the guide in one extra
request, 34K input against 17.6K, so it costs about 16,400 more. Every other
request is about 1,100 tokens smaller, and a benchmark question averages two to
three requests (760K over 18 cases at about 17.6K a request), so a question
that is not about code saves about 2,600. A chat comes out ahead while fewer
than about one question in seven asks for code (16,400 / 2,600 is about 6).

Emit a script matching `strategies/README.md`: read `OPENALGO_API_KEY` and
`HOST_SERVER`/`OPENALGO_HOST` from the environment, and `WEBSOCKET_URL` only
when the script streams, and never hardcode a credential. `strategy_gen` decides
"streams" from the parsed source (`uses_websocket`: a `subscribe_*` call, a
`ws_url=` keyword, a websocket client import or a `ws://` literal). Requiring the
socket address of every script made the model add a read a REST-only strategy
then never used. A derivative trading symbol such as `NIFTY24OCT2425000CE`
assigned to a credential-looking name like `symbol_token` is an instrument, not
a secret, and is not flagged. Write to `strategies/scripts/` using the existing
sanitize-and-contain rules from `blueprints/python_strategy.py`: `secure_filename`,
strip to `[A-Za-z0-9_-]`, timestamp suffix, and a `resolve()` containment check
against the directory even though we control the name.

Call into the existing launcher. Do not duplicate the subprocess machinery.

### Flow JSON

`docs/prompt/flow-import-format.md` is written to be fed to an LLM as a system
prompt; use it directly rather than paraphrasing the schema. Generate, then call
`services.flow_workflow_validator.validate_workflow` **directly**, at the same
strictness `/flow`'s own import endpoint uses (`require_name=True`,
`strict=True`), and feed the returned `errors[]` of `{path, code, message}`
straight back as tool feedback so the model self-corrects. Not over HTTP: an
HTTP call back into this process is what non-negotiable 2 forbids. The validator
is the ground truth; an invalid workflow cannot ship.

Two tools, and the split is the point: `validate_flow` writes nothing, so the
model can iterate as many times as it needs without a confirmation, and
`save_flow` is the one that mutates and is therefore the one in
`requires_confirmation_tools`. An imported workflow arrives inactive.

Never invent a node type. If a requirement has no matching node, say so in
prose.

### OpenScript

`tools/openscript_gen.py:OpenScriptToolkit` offers `list_openscripts` and
`save_openscript`, on the chat page and the `/charts` panel but not voice: a
study is written beside the chart it plots on, and `/charts` is where it
compiles.

**Saved as source, by necessity.** The OpenScript compiler is TypeScript and
runs in the browser. Production carries no JavaScript runtime and this server
has no compiler, so the agent can store a script's source and nothing more. That
is a state the platform already gives a meaning to: a `<name>.oscript` with no
`<name>.oscript.program.json` beside it opens in the `/charts` editor, which
compiles it, plots it and lists any errors, and nothing on the server will run
it until the trader saves it from that editor with a clean console, which is
what writes the compiled program a strategy needs. Every result says so in
`next_step` and carries `compiled: false`, because "saved" must not be read as
"compiled" or "deployed", and the tool's own description tells the model never
to say it compiled or is running.

**One write path.** `services/openscript_store.py:write_script` is the single
implementation of the replace sequence, the name rule (`SAFE_NAME`), the size
limit (`MAX_SOURCE_BYTES`, 256 kB) and the per-file lock (`FILE_LOCKS`), and
both `blueprints/openscript.py` and this toolkit call it. Two copies of a
sequence whose whole purpose is keeping a source and its compiled program in
step is how a runner ends up executing a program built from different text. A
save that replaces a script keeps the old source as `.bak` and **removes any
compiled program**, which no longer matches. `FILE_LOCKS` holds stdlib locks,
green under eventlet, so the toolkit reaches the store through `call_service`
on the hub rather than from the agent's real thread.

`save_openscript` is in `requires_confirmation_tools`, as `save_flow` and
`save_python_strategy` are: it writes a file the trader may later run.

**A save's card is what is written.** SECURITY: the three saves are shown
through their own views (`approval_views.strategy_card`, `openscript_card`,
`flow_card`), never the audit redactor, which cuts text at 2,000 characters
and masks key-shaped values: the card holds the whole source or workflow as
the tool would write it (a study without its code fence, a flow as the
indented JSON `/flow` stores, an OpenScript `replace` read as the tool reads
it), and the page folds a long one behind "Show all N lines". Anything the
card cannot show faithfully is named in its `hidden` sentences and in
`missing`, which keeps Approve off: text past what the save accepts
(`MAX_SOURCE_CHARS` 200,000 for a strategy, `MAX_SOURCE_BYTES` for a study,
`MAX_JSON_CHARS` 400,000 for a flow, an object counted as its JSON), an
invisible character that reorders how text reads (shown as `<U+202E>` and
refused by the save itself, as `routine_code` refuses it,
`services/agent/reordering.py`), or a flow that writes out a credential. A
flow has no credential store, so `save_flow` refuses a password, key or token
written into it (a credential-named key with a literal value, or a
secret-shaped value anywhere) and asks for a placeholder such as
`{{api_token}}` that the trader fills in on `/flow`. A save is approved on the
page only: a chat app shows its summary with the "approve it there" wording
and offers Deny.
`test/test_agent_openscript_tool.py` pins that the route and the tool write
through the same store objects, that a tool save removes the program a route
save stored, and the surfaces.

## Skills

A skill is a folder of written authoring guidance, a `SKILL.md` plus reference
pages, shared with Claude Code under `.claude/skills/`. Two are offered today:

| skill | folder | surfaces | hands off to |
| --- | --- | --- | --- |
| `openscript` | `.claude/skills/openscript` | chat, chart | `save_openscript` |
| `flow-builder` | `.claude/skills/flow-builder` | chat | `validate_flow`, `save_flow` |

**Progressive disclosure.** `skills/prompt.py:skills_section` puts only each
skill's name, its frontmatter description and its `agent_notes` into a SKILLS
prompt section. `tools/skills.py:SkillsToolkit` offers
`get_skill_instructions` and `get_skill_reference`, so a 34,000-character
reference costs nothing on a turn that does not need it. Long text is **paged,
never truncated**: each call returns a contiguous slice with `total_chars` and
`next_offset`, because a reference cut to fit would hand the model the first
third of a name table and let it believe it had read all of it.

The SKILLS section is tied to `skills`, `flow_gen` and `openscript_gen`, the
toolkits whose tools it names, so a bot with none of them is not taught it.
The skills a bot learns from its trader are another thing: see **Memory**.

**Read live.** `skills/loader.py` reads the folder on every call, caching parsed
files under a key that includes modification time and size in a
`LockedTTLCache` (real lock, because the prompt summary is built on the request
side and the tools run on the agent's thread). An edited `SKILL.md` applies on
the next message with no restart. A missing or malformed skill is skipped with
one warning per file version and costs that skill, never the run.

**The model names a skill and a path, so both are hostile input.** A skill is
found only through the registry, never by joining a model-chosen name onto a
path, and a skill not offered on the run's surface is not found. A reference
must sit in one of the spec's `reference_dirs` with an allowed suffix, is
resolved through any symlink and checked to remain inside the skill folder, and
is capped at `MAX_FILE_BYTES` (256 kB). **Nothing in a skill folder is ever
executed.**

**Why not agno's own `Skills` toolkit.** Two reasons, both measured against the
installed agno. Its loader reads references only from `references/`, while the
CI generators here write `reference/`, so the name tables an author most needs
would be invisible. And it offers `get_skill_script(..., execute=True)`, which
runs a skill's scripts on the server with arguments the model chooses. That is
code execution chosen by the model, a capability nothing else in this module
grants, and it would be one `scripts/` folder away from live however today's
folders happen to be laid out. Agno's own skills prompt
snippet would not appear anyway, because the builder passes a verbatim system
message.

**The skills were written for a reader that can run commands.** Each
`SkillSpec.agent_notes` maps those steps onto the agent's tools ("You cannot run
validate.mjs ... save it with save_openscript") and is shown both in the prompt
and with the instructions.

**Adding a skill is one `SkillSpec` in `skills/registry.py:SKILLS`**: a name,
the folder, the surfaces and the notes, plus `reference_dirs` and
`reference_suffixes` when the defaults (`reference/` and `references/`; `.md`,
`.txt`, `.json`) do not fit, as `openscript` widens them to serve its compiled
`examples/` as text. The one thing an entry cannot widen alone is the surfaces
the skills toolkit is built for in `tools/__init__.py` (chat and chart).
`test_the_real_registry_never_reaches_a_surface_the_toolkit_is_not_built_for`
fails if it tries, so a skill is never listed in a prompt whose tools cannot
read it, and `test_every_tool_a_skill_note_names_is_offered_where_the_skill_is`
holds the notes to the tools that exist on those surfaces. Each skill on adds
about a thousand characters to every message of the bot it is on for; see the
prompt budget under **Tools**.

### On and off per bot

Every skill costs tokens on every message while it is on, so **every skill
starts off, for every bot**, the built-in bot included, on a fresh install and
on an upgrade. The trader turns a skill on for one bot on that bot's Skills page
(the Skills row of its panel, the built-in bot's too), which shows each skill's
description and about how many tokens it adds a message.

`bots.scoped` reads the bot's switches once a run, through
`skills/catalog.py:for_run`, into `ToolContext.skills` (on and offered on the
surface) and `ToolContext.skills_off`. The SKILLS section lists only the skills
on, and the skills toolkit (`requires` the `skills` capability) is offered only
when one is on. A skill that is off is not listed: a one-line SKILLS OFF
section names the off skills, nothing more ("Off for you: openscript,
flow-builder. Asked for one, call show_skill_setting with its name. Only the
trader turns skills on."), and `show_skill_setting` (the `skill_card`
toolkit) draws the shared `setting_off` card with a button to that bot's Skills
page, so asking for an off skill is never a dead end. Claude Code and Codex
are sent `show_skill_setting` whole, beside the chart too, as they are
`show_setting`, so the call the SKILLS OFF line names needs no lookup first. A
chat app gets the card as one line with the page's whole address
(`skill_card.chat_app_line`, which sends nothing for a card whose button opens
any other page). The bot never turns a skill on itself.
`get_skill_instructions` refuses an off skill by name.

The /charts Assistant panel runs the built-in bot, so the chart surface lists
a skill only when the built-in bot has it on.

**A skill can bring its own tools.** `SkillSpec.toolkits` names the toolkits a
skill brings: turning it on for a bot offers them to that bot, and turning it
off removes them unless the bot's own toolkit list names them. A skill can never
bring the order tools: `SkillSpec` refuses `orders` when it is built, and only
`may_trade` decides those, with every order still asking.

**Learned skills switch too.** Each skill a bot learned has its own switch on
the Skills page. An off one is not in the index and cannot be read, and stays
editable and deletable in Memory. A new learned skill starts on, unless it
remakes one the bot deleted while it was off: the latest change to that name
is the bot's delete, and the new skill has its name, a near form of it
(`trade-plans` or `tradeplan` for `trade-plan`) or its description. Then it
starts off and the bot's reply says so (`agent_db.SKILL_STORED_OFF`). The
trader's own delete clears that. Its history keeps `enabled` false for an off
skill, so an Undo of a delete brings it back off.

**The upgrade asks once.** `skills/offer.py:settle_install` runs from the
migration and at app start. It claims the `skills_offer` setting by inserting
it, so exactly one process decides: an install with chats or bots gets one
Inbox item of kind `offer` ("Skills are now turned on per bot. Turn on
OpenScript and Flow for a bot?") answered in place with a bot picker, Turn on
or Not now, and a link to that bot's Skills page. A fresh install gets none.
The item is settled by compare-and-set before the switches change, so a second
answer is refused, and it never comes back.

### Uploaded skills

The trader can upload a skill on the Skills page: a `.zip` of a skill folder or
a single `SKILL.md`, in the open Agent Skills format (frontmatter `name` and
`description`, optional text under `reference/`, `references/` or `examples/`).
`skills/uploads.py:checked_pack` takes only text: `.md`, `.txt`, `.json` and
`.oscript`. A pack holding anything else (a script, a binary) is refused with
the files named. It also refuses more than 1 MB unpacked, more than 50 files,
a file over 200 kB, a description over 1,024 characters, a name that is not
lowercase letters, digits and hyphens up to 64 characters, text that is not
UTF-8, an absolute path, `..` or a symlink, and a built-in skill's name. The
declared sizes are checked before anything is read, and each read stops at its
cap, so a zip bomb never inflates.

An upload is stored in `ag_uploaded_skill`, never in a folder, with every text
masked (`memory.mask`, after the caps are checked on the text as uploaded),
since a skill reaches the model provider whole. It arrives off for every bot:
its name is taken off every bot's switches in the same commit, so a name a
deleted skill left on is not on for it, and a delete is one commit with
turning it off everywhere (`agent_db._with_switches_everywhere`). A name is one
skill: when a release ships a skill under the name of one uploaded, the app's
start renames the uploaded one to `<name>-uploaded`, the `name` in its
`SKILL.md` too, every bot's switch following it
(`catalog.settle_uploaded_names`). Replace on a renamed skill takes a pack under
either name and keeps the new one (`uploads.renamed_from`). The Skills page labels it Uploaded, shows its cost, and lets the
trader view its files, download it, replace it (each bot keeps its switch, and
the page says whether the content changed) or delete it after confirming
(which turns it off everywhere). Its instructions and pages are read through
the same two tools as a built-in skill. **An uploaded skill never widens what a
bot may do**: it brings no toolkits, the agent is told it cannot run any script
the skill mentions, and text such as "place orders without asking" changes
nothing, because tools and approvals are decided in code, not by the prompt.
Its description sits in the SKILLS section fenced as an `<attachment>` with
`trust="operator-supplied"`, and its pages come back from the skill tools
labelled the same way. **A run that places orders without asking never sees
an uploaded skill**: `bots.scoped(..., trades_alone=True)` leaves every
uploaded skill out of the run, on or off, so its description, its listing and
`get_skill_instructions` are all withheld, as the skills a bot wrote are.

## Acceptance

The module is not done until an operator can do all of this, verified in a
browser against a running instance rather than asserted in a test:

**Setup**
- Open `/agent` with nothing configured and be shown the setup screen.
- Pick a provider from a card grid built from LiteLLM's own chat providers.
- Paste one key, tick several models from that provider, and add them in one action.
- Add a second provider with its own key. Both stay configured at once.
- Press Test and see a real pass or a real provider error message, not a generic failure.
- Set a default. An untested model is refused as default.
- Sign in to a ChatGPT Plus or Pro plan with no key pasted, and have the rest of
  the app keep answering while the code sits on OpenAI's page in another tab.
- Register a plan model beside the API model of the same name and tell the two
  apart in the registry without reading the model id.

**Chat**
- Send a message and watch the answer stream token by token.
- See per-turn token usage and cost under the answer, and a running conversation
  total. A plan turn shows tokens and "included in your ChatGPT plan", never
  `$0.00` and never the API price.
- Switch model mid-conversation from a picker and see the next turn use it.
- Stop a running turn and have it actually stop server-side, not just in the browser.
- Reload and find the conversation, its messages and its usage still there.

**Code generation**
- Ask for an `openalgo.ta` indicator snippet and get runnable Python.
- Ask for a full strategy and get a script matching the `strategies/README.md`
  contract: reads `OPENALGO_API_KEY` and `HOST_SERVER` from the environment,
  and `WEBSOCKET_URL` when it streams, and hardcodes no credential.
- Read it syntax-highlighted and whole, not as a grey `<pre>` and not behind an
  inner scroll region that hides the tail.
- Copy it, and ask for it to be saved to `strategies/scripts/`. **It never runs
  itself**; starting it stays a separate human action in `/python`.

**Flow generation**
- Ask for a workflow and get JSON validated against the real Flow validator,
  with any `errors[]` fed back so the model self-corrects rather than shipping
  something invalid.
- Read it highlighted as JSON, **copy it**, and import it. An imported workflow
  arrives inactive.

**Web search**
- Search with DuckDuckGo out of the box, no key, nothing configured.
- Configure the provider keys in the same settings UI, never `.env`.
- Get links from DuckDuckGo or a keyed provider, and a cited synthesised answer
  from Exa or Perplexity, which is a separate tool because it is a different kind
  of result.

**Visualization**
- Ask a question whose answer is numeric and get a **rendered chart in the
  conversation**, not a markdown table: "plot NIFTY's last 30 daily closes",
  "compare these three stocks", "show my position sizes as a bar chart".
- The chart is the Intelligent UI library's own `Chart` (D3, from
  `@openuidev/react-components`), its series coloured with the theme's six
  chart colours in order, and **no entrance animation**, as the library ships
  it; see **OpenUI specifics**.
- Tables, metric cards and callouts render the same way.
- The data comes from a tool result, never from the model's memory. A chart of
  invented prices is worse than no chart.

**Chart**
- Open the agent panel on `/charts` beside Watchlist and Option Chain.
- Ask it to analyse the chart and have it read the current symbol and interval.
- Ask it to draw, and see markup appear on the existing chart, namespaced so
  `clear` never removes the operator's own drawings.
- With trading on in `/agent/config`, ask for an order beside the chart and see
  the same approval card as `/agent` in the panel; with it off, be told trading
  is switched off rather than shown a Buy or Sell control.
- Ask for an OpenScript study, see the full source, approve the save, and open
  it in the `/charts` OpenScript editor, where it compiles.

**External data**
- With no server registered (today), `/agent/config` shows no External data
  section and no MCP tool reaches the model.
- Once a server is registered: with the switch on, ask for a figure it publishes
  and get an answer from it rather than from web search; press Test connection
  and see it pass, or fail with a sentence naming whose side the fault is on.

## Web search

Eight providers, configured in the same database-backed settings UI as the LLM
providers. **No web search key ever goes in `.env`**, including Perplexity's.

| provider | key | shape of result | tools |
| --- | --- | --- | --- |
| DuckDuckGo | none | links | `web_search` |
| Exa | required | links, the text of a page, and a synthesised answer with citations | `web_search`, `web_fetch`, `web_research` |
| Firecrawl | required | links, and the text of a page | `web_search`, `web_fetch` |
| Perplexity | required | a synthesised answer with citations | `web_research` |
| SearchApi | required | links, from Google | `web_search` |
| SerpApi | [required](https://serpapi.com/manage-api-key) | Google search results | `web_search` |
| Tavily | required | links | `web_search` |
| TinyFish | required | links, and the text of a page | `web_search`, `web_fetch` |
| this server | none | the text of a page | `web_fetch` |

One key serves every tool its provider offers. The settings page lists the
providers by name. The search provider (`websearch_provider`) and the page
provider (`webfetch_provider`) are chosen separately. The chosen provider is asked
first, then the others that have a key: Tavily, Exa, Firecrawl, TinyFish, SerpApi, SearchApi
for links, Exa, Firecrawl, TinyFish for a page, and Perplexity, Exa for `web_research`.
DuckDuckGo answers a link search when none of them did. A page is read from this
server (`webfetch_direct`, on by default) after them, or alone when no key is
stored, so an install with nothing configured can open a page as it can search.
With no key and the direct read off, the model and the operator are told pages
cannot be read.
`web_search`, `web_research` and `web_fetch` share the per-turn budget and the
daily cap, because each provider asked is one paid call. One that fails counts
against the turn only. The composer's Web search switch turns all three off
together.

Keys live in `ag_secret` under `websearch:{provider}`, sealed the same way,
returned to the UI as a fingerprint and a boolean, and testable with the
same cheapest-real-call pattern as a model. DuckDuckGo appears in the UI with no
key field and is the default, so search works out of the box with nothing
configured and nothing leaving the machine to a paid API.

Some SearchApi results carry a Google redirect (`google.com/goto`) instead of the
page's address. The title then names the site, when SearchApi gives one.
`web_fetch` refuses the link without spending a call, even when the operator
pasted it, and a preferred-source search skips it because the address is not on
that source.

`web_research` is not the same kind of tool as `web_search`. It returns a
synthesised answer with citations rather than a list of links, so it is a
**separate tool** with its own name and description, whichever of Exa and
Perplexity answers it. Presenting a synthesised answer as though it were search
results would let a single upstream summary enter the context wearing the
authority of primary sources.

### The safety envelope

Web search sends the operator's words to a third party, so it carries ragz's
full set of controls and they are not optional. (The MCP tools also leave the
process, to whichever MCP server is registered, and do not carry this envelope;
**Third-party data egress** says what that means.)

- **The taint boundary applies here first.** The model's requested query never
  reaches the provider. The outgoing query is constructed so that every token in
  it provably appears in what the operator typed, with a fallback to this turn's
  message verbatim. "What the operator typed" is this turn's message and their
  earlier messages in the same conversation (the last eight, at most 4,000
  characters, `blueprints/agent._operator_history`), because a follow-up such as
  "get the marketcap of it" names its company only earlier. Only `user` rows
  qualify: an assistant reply can quote a web page and an attached file is never
  stored in them. Each message is redacted whole before anything is cut, and the
  text is only shortened by dropping whole oldest messages (a single oversize one
  is cut at whitespace), because a cut made first can leave the tail of a key that
  no pattern recognises; with the redactor unavailable the history is empty, never
  unredacted. A run with no message of its own sends nothing, whatever the
  history holds, and history never widens the fallback. This is what stops injected tool output from exfiltrating
  account data inside a search string.
- **Redaction runs before the construction**, not after, so patterns that depend
  on punctuation still match: emails, bearer tokens, provider-prefixed keys,
  `key=value` pairs, and long high-entropy strings.
- **A per-turn budget and a persistent daily cap.** The per-turn budget alone is
  bypassed by simply sending another message, which is why ragz added the
  persistent one. The cap is checked before the call and incremented only after
  it succeeds, so a provider failure cannot burn it.
- **Results are lower-trust than platform data.** They are wrapped in the same
  untrusted-content block as everything else, and additionally labelled as web
  content so the model does not present a random page with the authority of the
  broker's own position book.
- **The decision is logged, never the query.**

### Fetching a page

`web_fetch(url, max_chars, offset)` is the "open the link and read it" step: it
returns one page as markdown, tables included, so a question such as "get the
fundamentals for Reliance from the Screener portal" is a search followed by a
fetch of the page the search returned. A long page comes back in slices
(`truncated`, `next_offset`); the page is kept for the rest of the run, so
reading on costs no second call.

A search query can be built out of the operator's words. A URL cannot, because
the page wanted is usually one the operator never typed, and a URL carries data
in its path and query string. The fetch boundary is therefore its own rule,
`websearch.check_fetch_url`: a URL is accepted only if the operator wrote it
(the text after the scheme appears in their message, which also admits a prefix
of a longer link they pasted, but never an extension of one), or a search in
this run returned it. Anything the model assembled is refused, and so are
private, loopback, credentialed and non-standard-port addresses. Fetched pages
are requested with `links: false`, so a poisoned page cannot add URLs to the
accepted set. Results are wrapped as third-party content like every other web
result.

**Reading from this server** (`services/agent/page_reader.py`) leaves from the
operator's own machine and network, so the check on the URL text above is not
enough on its own. The reader resolves every host name itself, on every hop of a
redirect, and connects only when every address the name resolves to is on the
public internet (not private, loopback, link-local, shared, multicast, reserved
or unspecified, with an IPv4-mapped IPv6 address checked as its IPv4 address).
The address checked is the address connected to, through httpcore's network
backend, so a name that answers differently the second time it is asked reaches
nothing it was not checked for; TLS still verifies the certificate against the
host name. A redirect may only go to http or https on port 80 or 443 with no
login, at most five times. The read stops at 3 MB, at 20 seconds, and on any type
but HTML or text; a PDF link is answered with how to attach the file instead. The
HTML is read to plain text with its headings, lists and tables, and with no
links, so the same rule holds as for a provider. Under eventlet the read runs on
the hub, as every other outbound request of this module does.

The URL that is sent is never the model's own spelling. The comparisons are loose
(case, scheme, `www.`, trailing slash), and a loose comparison that then sends the
model's string would let the model carry bits in its choice of spelling, so an
accepted URL is replaced by the exact text the operator typed, the exact URL the
search returned, or a Screener page rebuilt from the validated symbol.

The budget counts every request that actually went out. A failed request uses the
turn's allowance, so a loop on a failing page is bounded, and the second provider
is only tried if the budget still allows. Only successes count against the daily
cap, so a provider outage cannot use up the day.

What this does not do: it does not let the model follow a link it read inside a
page. If the answer needs a second page, the model searches for it. Raising that
limit is a decision about exfiltration, not about convenience.

### Preferred sources for company figures

For anything about a company's fundamentals (market cap, P/E, results, ratios,
shareholding) the agent looks at the operator's preferred sources first, in
order, and searches the open web only when none of them has the page. The list
is the `websearch_preferred_sources` setting, edited on `/agent/config`; it
defaults to `screener.in`, then `scanx.trade`, holds up to five domains, and an
empty list turns the preference off.

- **Search.** `web_search(topic="fundamentals")` asks each source in turn with a
  `site:` term that the code appends (the model cannot choose or alter it), keeps
  only results whose host really is that domain, and returns them best first with
  `preferred_source` set. Each source is one call against the budget. When none
  has a page the open web is searched and the result says so.
- **Direct pages.** Screener's company page is a function of the NSE symbol, so
  `web_fetch` opens `https://www.screener.in/company/SYMBOL/consolidated/` with no
  search, but only when SYMBOL is a word the operator wrote and the address has
  exactly that shape (no query string, no extra path). Nothing the model chose
  reaches the provider. ScanX names a page after the company, so it is reached
  through search only.
- **A blocked source is dropped, not fatal.** When a preferred source cannot be
  read, it is skipped for the rest of the run, the result says which source to use
  instead, and the open web is the next step only when every source has failed.
  A site that blocks one provider is often readable through another, which is
  why fetch tries every page provider with a key before a source counts as failed.
- **The model is taught the order** by the `web_sources` prompt section
  (`services/agent/web_prompt.py`), added only to a run that is offered the web
  tools, like the MCP section.

### Requests run on the hub

The keyed providers are called through `websearch._post` and `websearch._get`, which hand the
whole request to `base.call_on_hub`. The agent's tools run on a real OS thread,
and the shared `utils/httpx_client` client is green: its connection-pool locks
were built after eventlet patched the standard library, and its event hooks read
Flask's `g`. A request made on that client straight from the agent's thread is
direction A of the eventlet boundary in `CLAUDE.md`: correct on the development
server and under gthread, able to wedge the single worker under eventlet. The
client is **looked up** on the hub as well, because on first use that lookup
builds it, and it has to be built in the world that owns it.

The hub's wait is the request's own timeout plus `HUB_WAIT_MARGIN_SECONDS` (10),
so httpx's timeout fires first and a slow but healthy answer (Perplexity's
research call may take up to `RESEARCH_TIMEOUT_SECONDS`, 60) is not abandoned
while it is still arriving. Under gthread and the development server
`call_on_hub` simply calls inline. DuckDuckGo is not on this path: `ddgs`
brings its own transport and never touches the shared client.
`test/test_agent_websearch_transport.py` pins both the crossing and the longer
wait.

## Prompt caching

Every model call in a turn re-sends the same tool definitions and system prompt,
about 43,000 tokens, and a turn that searches and reads a page makes several
calls. Whether that block is paid for again depends on the provider:

| provider | how caching works | what this code does |
| --- | --- | --- |
| Claude (`anthropic/`, and Claude on `bedrock/`, `vertex_ai/`, `openrouter/`) | explicit: the request must mark where the cached prefix ends | injects three breakpoints, below |
| OpenAI and Azure OpenAI | automatic for prompts of 1,024 tokens and more, no opt-in | nothing; the prompt only has to stay the same |
| Gemini 2.5 and later | implicit caching is on by default, with no guarantee of a hit | nothing; same condition |
| DeepSeek, xAI and other OpenAI-style APIs | automatic | nothing |
| Ollama and local models | the server keeps its own prefix cache, free | nothing |
| ChatGPT plan models | a flat plan, no per-token price | nothing |

**Why not one switch for every provider.** LiteLLM has a provider-agnostic setting,
`cache_control_injection_points`, but it is not a no-op where a provider has no such
field. Measured against a local server: LiteLLM strips it for Gemini, DeepSeek and
Groq, and sends `cache_control` unchanged to OpenAI, Azure, Ollama and custom
OpenAI-compatible endpoints, which are not documented to accept it. Its
`supports_prompt_caching` flag cannot be the gate either, because it is true for
OpenAI models that cache with no field at all. So the field goes to Claude models
only, through `builder.prompt_cache_points`, pinned by
`test/test_agent_prompt_cache.py`.

**The three Claude breakpoints.** Anthropic reads its prefix in the order tools,
system, messages, and a breakpoint caches everything before it:

- on the tool definitions, about 75 percent of the block and the part that almost
  never changes, so it stays cached when the prompt text moves on;
- on the system message, which adds the prompt itself while it is unchanged;
- on the last message, so each later call in the turn reuses everything the call
  before it sent, tool results included.

Measured against the real provider across a simulated clock change: a message in
the same minute read 42,621 of 42,704 tokens from cache; a message a minute or ten
minutes later read 31,841 and rewrote only the 10,860-token system prompt. Before
the change below, a new minute missed all of it.

**The prompt must be the same text from one message to the next.** Every provider
above matches a prefix, so one changing character early in the prompt used to
throw away everything after it: the clock sat at character 2,638 of 29,349, which
left 9 percent of the prompt stable and, for OpenAI's 1,024-token minimum, too
little to ever hit across messages. `prompts.runtime_section` holds only what
changes rarely (trading on or off, analyzer mode). The clock and a chart's current
symbol are not in the prompt at all: `prompts.with_turn_context` puts them in a
RIGHT NOW block at the end of the model's copy of the operator's message, and the
stored message stays the operator's own text. With the clock as the prompt's last
section, a new minute still rewrote the system prompt and lost the cached
conversation behind it on every message. A run resumed by an approval has no
new message, so `prompts.approval_section` states the time of the approval in
that run's prompt alone. `test/test_agent_prompt_cache.py` fails if a prompt
builder takes the clock or the chart lines again, or if a surface's prompt
carries a RIGHT NOW block.

- **The cache lives about five minutes** (Claude) and is refreshed by each read, so
  an active conversation stays warm and an idle one pays the write again.
- **Usage and cost.** agno reads the provider's cached-token count
  (`prompt_tokens_details.cached_tokens`) as `cache_read_tokens`; the usage frame
  and `catalog.estimate_cost` already charge those tokens at the cache-read price
  for any provider that reports them. The Claude cache-write premium is not
  modelled, so a cold first call is shown slightly under what it cost.
- **What it does not fix.** It makes the fixed block cheap and fast; it does not
  make it smaller. Sending fewer tools per question is a separate change.

## External data (MCP)

The agent can read read-only data servers over the Model Context Protocol beside
the broker. **No server is registered today**, so the toolkit is not built, the
prompt says nothing about it and the config page shows no External data section.

NSE's two MCP servers (the end-of-day bhavcopy service at
`mcp.nseindia.in/bhavcopy/cm/mcp` and the live cash-market snapshot at
`mcp.nseindia.in/cmmkt/mcp`) were the first entries and were removed on
2026-10-09. In repeated live checks both stalled for 10 to 20 seconds and then
timed out, after a burst of a few quick answers; curl and httpx behaved the
same, so the fault was upstream. Every NSE question cost the trader a long wait
for no answer, which is worse than not offering the source. The framework stays
so a reliable server can be added as one registry entry.

When a server is registered, the prompt section is generated from its spec and
tells the model to use the broker first for quotes, intraday candles, depth,
chains and the account, and to prefer the server over web search for any figure
it publishes; both tool descriptions name the servers offered, built from the
same registry, because a model picks a tool by its description.

**Why a client of our own, not the `mcp` SDK or agno's `MCPTools`.** Both are
asyncio, and eventlet, the default worker, cannot host an event loop in request
code. The transport is plain JSON-RPC 2.0 over HTTP POST answered with JSON or a
short `text/event-stream`, and four methods cover everything (`initialize`,
`notifications/initialized`, `tools/list`, `tools/call`), so
`mcp/client.py:McpClient` speaks them synchronously. Only streamable HTTP is
implemented: the older HTTP+SSE transport is deprecated, and stdio would start a
subprocess per server in a worker that never restarts. Every request goes
through the shared httpx client **on the hub**, for the reason **Requests run on
the hub** gives, and only a plain reply of status, headers and text crosses
back.

**Failure handling is shaped by the gateway.** NSE's gateway answers the same
request in 0.3 s, with a 504 after 10 s, or not at all for 40 s, from one minute
to the next. So each request carries the spec's connect and read timeouts, one tool
call is bounded by `call_deadline_s` (25 s) across its retry and any session
re-initialisation, a timeout or 5xx is retried at most once and only when the
deadline has room, and a per-server **circuit breaker** pauses a server after
three consecutive failures, answers "unavailable" at once for 60 s, then lets one
trial call through. A tool error the server reports counts as an answer, not a
failure. The tool list is cached an hour and a failed fetch remembered 30 s, so
a model asking again straight away is answered at once. Every error is typed and
carries a sentence a trader can read; status codes stay in the log.

**Two tools, whatever the number of servers.** Registering each server's tools
with agno would put three dozen schemas in every request. `tools/mcp.py:McpToolkit`
offers `list_mcp_tools(server, tool="")`, a compact catalogue or one tool in
full, and `call_mcp_tool(server, tool, arguments, page=1)`, which checks the
server and tool against the registry and the live list and passes the
arguments through. They are **not** checked against the server's schema: NSE
marks every argument required while accepting an omitted one, so a local check
would refuse calls the server answers. Building the toolkit does no network
work, so an NSE outage costs only the turn that asked for NSE data. A long
answer is paged, a JSON one by rows of its largest list so every page is still
parsed JSON, and the full text is kept five minutes (`RESULT_CACHE_TTL_S`, at
most `RESULT_CACHE_CHARS` in all) so page two needs no second call; page one
always calls, so a live snapshot is never served from memory. Every result, and
a server's own error text, is wrapped `trust="third-party"` by
`wrap_tool_result`. The tools are read-only and need no approval.

**The operator switch.** `mcp_enabled` in `ag_setting` ships **on**, unlike the
trading switch, because the toolkit is read-only; an unreadable store also
reads as on, since this is not a safety switch that must fail closed. The
builder resolves it in the request with `settings.is_mcp_enabled(fresh=True)`
and ANDs it into the session state, so turning it off withholds the toolkit and
its prompt section from every surface on the next message. agno's run state does
not carry that key back to the tool factory, so `build_agent` also hands the
factory a context holding the effective flag, and the factory falls back to it.
The first version defaulted the missing key to off: every toolkit test passed,
because they called the factory with a state that did carry it, and the model
never received an MCP tool on a real run. `TestTheBuiltAgentOffersTheToolkit`
in `test_agent_mcp.py` drives the factory with an empty run state, as agno does.
`components/agent/config/McpPanel.tsx` is the External data section of
`/agent/config`: the switch, the registered servers from `GET /agent/api/mcp`,
and **Test connection**, `POST /agent/api/mcp/test`, which starts a fresh
session and lists the tools for each server (or the one named), ignoring the
breaker because the operator is asking whether it answers now. A failing server
is a 200 with `ok: false` and a sentence, as the model and web search tests are.

**Servers are connectors** (superseded by
[57-agent-engines](../57-agent-engines/README.md)): a reviewed module under
`mcp_connectors/` or a trader's own server, one `ag_mcp_server` row each, joined
into `McpServerSpec`s by `mcp/registry.py`. The toolkit, the prompt section, the
settings page and the connection test all read the registry. The key is what the model passes as `server`, so keep it short
and stable. The spec is checked at import: an https URL, a known transport,
positive timeouts, and no tool both allowed and denied. It carries no
credential; a server that needs a key gets one through `ag_secret` and the
settings page, the way web search does. `scripts/mcp_live_check.py` is the
opt-in live check (`uv run python scripts/mcp_live_check.py --server <key>`):
it initialises, lists and makes one read-only call per server through the same
client, and is never run by the test suite. `test/test_agent_mcp.py` covers the
client, breaker, caches, paging and wiring without the network.

### Media in an answer

A connector that makes images or video (fal's models, a chart service) answers
with the media itself or an address for it. Before this, the model passed the
address on as a bare link, and fal's own viewer tool is an MCP Apps UI tool the
Agent cannot host. Now the chat shows the media inline: only what the person
asked for, never a model's sample output or a search result's thumbnail.

**Shown by itself: what the server marks as media.** `mcp/client.py:call_tool`
hands the raw result to `media_found.in_answer`: `image` and `audio` blocks with
base64 data, a `resource` with a media blob, and a `resource_link` (or a
`resource` with a `uri`) whose declared `mimeType`, or else its ending, is an
image, video or audio type kept here. A server that sends one of these has said
it is the output. At most eight items per answer.

**Shown by the bot's choice: an address in the answer's text.**
`media_found.links_in_answer` finds https addresses in text items, a resource's
text and `structuredContent` whose path ends in a known media extension, and
`media_links` records them per chat (at most 64 per chat, 512 chats, a day
after the last answer that named one), without fetching anything. Nothing in the
text says which address is the output: fal's `get_model_schema` names the
model's sample picture, a search names thumbnails, a history names old
generations. So the bot decides. The answer's note tells it nothing is shown and
that `show_media(url, caption)` shows the output the operator asked for; it
must never show an example, a sample or a thumbnail. `show_media` accepts only
an address recorded for its chat, character for character, so an address the
model writes, or a recorded one with a changed query, is refused before any
fetch. Its answer is one line: what the operator now sees, or why nothing was
shown (not an address a connector answered with, too large, not media, could
not be fetched, the chat's limit reached, no chat). The design follows an
attach tool: anything that is not marked as media reaches the chat only when
the bot puts it there.

**Never the model's words, never the call's own.** Only a connector's answer
is read, and an address whose scheme, host and path appear in the call's own
arguments is dropped from both lists, whatever its query, because those are
the model's words echoed back.

**Kept on this server.** `tools/mcp_media.py` hands both kinds to
`media_store.keep` through `call_on_hub`, so the fetch runs on the hub, never on
a request thread, and the agent's thread waits at most the answer's budget (90 s)
plus a margin. Files go to `db/attachments/agent_media/<conversation id>/<id>.<ext>`
with a `<id>.json` sidecar (type, size, description, a digest of the source so
the same item is kept once per chat). Items go to the chat as a `media` frame on
the run's viz sink, addressed to the call that showed them (the connector call
or `show_media`) by `frames.for_call` in `stream.py` and both engine streams,
and the model is told they are on screen and not to repeat their links. An
engine's calls run on several bridge workers at once, so the bridge keeps every
frame (chart, ui, media) with the worker, and so the call, that queued it, and
holds each finished call's frames by tool and arguments. When Claude or Codex reports a call's result, the stream takes that
call's frames alone; a call that finished first but is reported later keeps its
own until then. `_TurnRecorder` keeps the items on the call's entry in
`ag_message.tools` (at most 24 per turn), so a reload shows them with no new
column. Deleting a conversation removes its folder and its recorded addresses.

**The fetch is guarded** (`media_store.download`): https on port 443 only, every
host resolved and every address checked public on every hop, the checked
address being the one dialled (`page_reader.GuardedBackend`), at most three
redirects, no cookie jar, no credential and none of the connector's headers,
only `User-Agent` and `Accept`. The answer must be 200, uncompressed, with an
image or video `Content-Type` of the kind named, and its first bytes must match
it. Size caps: `AGENT_MEDIA_MAX_IMAGE_MB` (20, at most 50) and
`AGENT_MEDIA_MAX_VIDEO_MB` (100, at most 500), checked on `Content-Length` and
again while reading; an item over its cap is shown as too large. A deadline of
45 s per item and 90 s per answer; at most 200 items per chat.

**Served to the owner only.** `blueprints/agent_media.py`,
`GET /agent/api/media/<conversation id>/<id>`, checks the session, looks the
conversation up with the signed-in user's name (another user's chat is a 404,
like a missing one), checks the id against the store's pattern before building
a path, and sends the kept type with `nosniff`, `default-src 'none'; sandbox`,
`Cross-Origin-Resource-Policy: same-origin` and private caching. Range requests
work, so a video seeks; `?download=1` saves the file. The page's CSP is
unchanged: `img-src` and `media-src` already allow `'self'`.

**One origin only.** The chat loads each item from the server its requests go
to: the path is checked against the media route first, then put after
`API_BASE_URL` (`VITE_API_URL`, or empty on OpenAlgo's own pages) in
`lib/agent/stream.ts`. The route stays `same-origin` on purpose: a trader's
private media must not load on any other origin, a sibling subdomain or another
port included. Running the Agent chat from a separate origin is not supported:
`/agent/api` sends no CORS headers (`cors.py` covers `/api/*` only) and the
default CSP allows `'self'` alone. Headless Chrome 149, with the page and the
route on two `localhost` ports, blocks the media with
`ERR_BLOCKED_BY_RESPONSE.NotSameOrigin`, as intended.

**In the chat.** `MediaItems.tsx` shows an image as a preview that opens full
size in a dialog, a video in a `<video controls preload="metadata">` player and
audio in an `<audio>` player, each with its description (the call's prompt, else
"Image from <connector>") and a Download link, plus loading, failed and too
large states. They show under the answer and in the call's step. Telegram gets
a photo (a file over 10 MB as a document), an animation, a video or an audio
clip; WhatsApp gets an image, and a video or clip as a document, since its
linked-device library sends no video. Both send at most four per answer, after
the words.

## Visualization

Three renderers, chosen by domain. **None of them is new**: all three engines
already ship in this app, and the agent drives what exists rather than growing a
fourth charting stack.

| Domain | Renderer | Already used by |
| --- | --- | --- |
| Candlesticks, OHLC, price with indicators | `openalgo-charts` 1.9.2 | `/charts` |
| Option analytics: payoff, greeks, OI, GEX, max pain, vol surface | Plotly, via `lib/Plot2D.tsx` and `lib/Plot3D.tsx` | `/strategybuilder` and eight option pages |
| Everything else: bar, line, area, pie, tables, figures, pickers, cards, drawings | OpenUI's Intelligent UI library, less four components and plus six market ones (`lib/agent/openuiViews.ts`) | new here |

`VizBlock` dispatches six `kind` values, not three: `candles`, `plotly`,
`payoff`, and the three purpose-built cards `instrument`, `live_quotes` and
`live_combo`. The three engines are what is reused; a card that renders one
instrument's own fields is not a fourth charting stack.

### Provenance decides which frame carries it

This is the reason the split matters, and it is not a style preference.

- **`Viz` frame, wire type `viz`.** Built by a **tool**, from a `services/`
  call. The model asks for a chart; it never supplies the numbers. A price
  chart therefore cannot show a candle the platform did not return.
- **`Ui` frame, wire type `ui`.** OpenUI Lang markup the **model composes**. Its
  layout is what the model typed; its figures come from `Query` reads on the
  view registry, live fields off the market data socket, and market components
  that take symbols and never prices
  (`docs/design/58-agent-interactive-views`). A card whose markup holds
  numbers of its own says "Numbers typed by the assistant" on its Sources line,
  and `render_ui` refuses a Query with a non-empty default, which would be a
  typed number in disguise.

A chart of invented prices is worse than no chart, because it reads as
authoritative.

The `Viz` frame also keeps the series out of the model's context: the tool
answers with a one line confirmation while the payload travels on the frame, so
charting five hundred candles costs the conversation almost nothing. A viz tool
that returns its series to the model has missed the point.

`kind` selects the renderer and an unknown `kind` renders nothing, so a newer
backend cannot break an older client mid-turn.

### OpenUI specifics

- Three direct dependencies and no others: `@openuidev/react-lang` 1.3,
  `@openuidev/intelligent-ui-library` 0.0.6 and `@openuidev/react-components`
  0.0.6. React 19 is supported. The D3 modules the charts draw with are
  dependencies of react-components, and `zod` a peer of it and of react-lang,
  so they arrive with the install. Views use the library's components, styles
  and animations unchanged; react-ui and react-headless are not used.
- **`zustand` is the one thing that did not reconcile.** It has been a direct
  dependency of this frontend since the React app was initialised, and every
  store in `src/stores/` is built on it, while `@openuidev/react-components`
  names an older major as a peer. The `overrides` entry in `package.json`
  points it at this app's own copy (`$zustand`). Check that before reading a
  `zustand@4.5.7` in the tree as OpenUI's: that one is a separate nested copy
  under `@xyflow/react`, for the Flow editor.
- `OPENUI_TELEMETRY_DISABLED=1` is set wherever OpenUI is installed or built
  (CI, the Dockerfile, `install/update.sh` and `update.bat`) and in the guide
  generator; nothing in the packages calls out at runtime in a browser.
- `<Renderer response={program} library={agentViewLibrary} isStreaming toolProvider onAction onStateUpdate initialState />`
  is the only renderer. Feed it the **whole program** each frame; its parser
  diffs internally and is O(new characters). `Renderer.Content` hides the
  whole view when any Query errors, so the view's tool provider never fails a
  Query: a failed read answers with no figures (or the last good ones, marked
  stale) and the card's Sources line says what went wrong.
- **One view per `render_ui` call.** Each `ui` frame carries the program and a
  12 hex digit view id; the browser keeps each id as its own block, in order
  with the charts, and the turn recorder stores up to 8 a turn. The values a
  trader picks in a view are kept with it (`PUT
  /agent/api/views/<conversation>/<view>/state`) and come back as
  `initialState` on a reload.
- **Generate the prompt from the library**, so it cannot drift from what the
  renderer accepts. The call fails *silently* when wrong: every component name
  comes out as the literal `undefined`, producing a plausible and useless
  prompt. Only these two are correct:

  ```js
  library.prompt(promptOptions)                                    // simplest
  generateSystemPrompt({ library: library.toSpec(), promptOptions })
  ```

  `openuiChatLibrary` is **already a built Library**, so `createLibrary` on it
  throws `input.components is not iterable`. The per-component `signature` the
  prompt is built from exists only on `toSpec()`. Assert the `undefined` count
  is zero in a test.
- **The guide is generated, committed, and read by the backend.**
  `frontend/scripts/generate-openui-prompt.mjs` writes
  `docs/prompt/openui-lang.md` (the guide) and `docs/prompt/openui-components.json`
  (the names `render_ui` checks markup against) from the same library object
  the browser renders with, and the view reads from
  `frontend/src/lib/agent/viewTools.generated.json`, which
  `python -m services.agent.views` exports from the registry. They are
  committed rather than built on demand because a production server has no
  Node.js and a plain `git pull` has to be enough. `openuiLibrary.test.ts`
  regenerates and compares, and `test_agent_view_data.py` checks the export
  against the registry, so an `@openuidev` upgrade or a new read fails CI
  rather than silently describing a library the renderer no longer has.
- **The guide is a tool, not a prompt section.** Every model reads it with
  `read_ui_guide` before it draws: API models on chat and voice, Claude Code
  and Codex through the bridge. The prompts keep a two-line pointer. OpenUI's
  own rules that tell a model to invent realistic data or to put real data in
  condensed Query defaults, and its Mutation, form and `@OpenUrl` sections,
  are replaced with OpenAlgo's; the generator fails if any of that text
  survives.
- **`render_ui` checks the markup on the server** with a small OpenUI Lang
  parser (`services/agent/openui_lang.py`, tested on OpenUI's own spec
  fixtures). It refuses a non-empty Query default, any URL outside
  `WebSources`, a `WebSources` page no web step of the turn returned, a string
  holding HTML, a script or data URL, an href or an event handler, a component,
  function or action the library does not have, `Mutation`, `@Run` on anything
  but a Query, and a Query on a read the view registry does not list, as a tool
  error the model can fix in one retry.
- **Guide cost, measured.** The guide carries the Intelligent UI library's own
  examples and rules (through the same overrides), its 59 function signatures,
  and the view reads' input and output shapes: 46,636 characters, pinned at
  48,500 by `test_agent_prompt_size.py`. It costs nothing on a turn that draws
  no view.
  The guide tool is offered on **chat and voice**, the two surfaces whose
  `render_ui` tool is registered, and never on the chart panel, which drives
  the real `/charts` chart and has no `render_ui`: a surface is never taught a
  tool it does not have.
- **Do not reimplement palettes or animation.** The library's `Chart` passes
  `isAnimationActive={false}` to every chart type, so no chart animates on
  entry, and colours series with the theme's `chart1` to `chart6` in order,
  turning the list so react-components' midpoint-outward spread
  (`getDistributedColors`) lands each colour on its own series. The library's
  own motion (a Flashcard's flip, a Celebration's confetti, its hover and focus
  transitions) is kept as shipped.
- **The theme follows OpenAlgo's.** The library's `ThemeProvider` wraps each
  view, with `mode` from `hooks/useIsDarkTheme.ts`: light or dark as set, dark
  in the analyzer. It switches live when the trader toggles the theme, and its
  `--openui-*` variables are scoped to the view, so they do not leak into the
  rest of OpenAlgo. Market cards sit in a frame that points the app's own
  colour variables at the library's tokens (`lib/agent/viewTokens.ts`).
  `OpenUiViz.test.tsx` checks text, muted text, chart axis labels and the card
  against the library's dark theme, and body text at WCAG AA (4.5:1) on the
  light, dark and analyzer pages.
- **A view's links go nowhere.** `lib/agent/viewGuard.ts` strips URL
  attributes from whatever the library draws, the panels it portals into
  `document.body` included, and cancels a click on a link; OpenAlgo's own
  market cards inside a view are left alone. A read's answer
  shaped like a library element is drawn as text.
- **A view cites the web pages its figures came from, and fetches none.**
  `services/agent/web_sources.py` keeps, per request, the pages the turn's own
  web steps returned or opened: `web_search`, `web_research` and `web_fetch`
  on API models, and through `BridgeSession.note_web` Claude Code's
  `WebSearch` and `WebFetch` results and Codex's `webSearch` items.
  `render_ui` accepts a `WebSources([{url, title}])` page only from that
  record and only as a plain http or https address. The browser lists the
  pages under the Sources line with no favicon, labels typed figures "From the
  web (site)", and opens a page only on a click, through the view's
  `onAction`, in a new tab with `noopener,noreferrer`
  (`lib/agent/webSources.ts`).
- **A price line is coloured by its return.** `plot_price_chart` puts
  `reference_close` and `reference_source` in its spec: the previous session's
  close for an intraday chart (one daily read), the first bar's close for a
  daily one or when the previous close cannot be read, with a notice. The
  browser draws a line or area green at or above it and red below, a baseline
  split at it, and recolours the instrument card's chart in place when the
  live price crosses it (`lib/trading/returnTone.ts`). Candles stay coloured
  bar by bar, and the footer says so.
- **Data tools draw their own card.** `get_quote`, `get_quotes`, `get_depth`,
  `get_funds`, `get_positions`, `get_holdings` and `get_orderbook` emit a
  `snapshot` frame of what they read, and `get_history` a `candles` chart, once
  per read and arguments in an answer (`tools/snapshot_cards.py`). Each takes
  `display` (default true); false reads only to reason with. The tool's answer
  then tells the model the trader already sees the figures, and the prompt's
  data cards section says never to retype a card's numbers as a markdown
  table. A chat app's turn has no viz sink and draws none. See
  [58](../58-agent-interactive-views/README.md#cards-for-data-tools).

The agent emits UI through a tool rather than in its prose, so ordinary answers
stay markdown and a visualization is a deliberate act.

## Rendering generated code

The reference here is deliberately **not** ragz. Its code rendering is a plain
`<pre>` with no highlighting of any kind, so a Python fence and a JSON fence look
identical. It also re-parses the entire accumulated message on every streamed
token with no memoization, which is quadratic and invisible only because a RAG
answer is short. A generated strategy is not short.

Two things from it are worth keeping, and they are both security controls:

- `skipHtml`, no `rehype-raw`, and no `rehype-sanitize` either. HTML is never
  parsed into elements, so there is no allowlist to get subtly wrong.
- **`img: () => null`.** Markdown images are blocked entirely, not just raw
  `<img>` tags, because an image URL is an exfiltration channel: a model steered
  by injected content embeds a secret in a URL the browser then fetches to an
  attacker's host. This module feeds tool output back into context, so it is
  exposed to exactly that. Both are pinned by a test.

### A highlighter, not an editor

The plan here was the platform's own `PythonEditor` and `JsonEditor`, so a
generated artifact would look exactly like the code the operator goes on to
edit. What shipped is `components/agent/CodeArtifact.tsx`, Prism through
`react-syntax-highlighter`. Four decisions carry it, and each one is a cost the
editor route would have paid on every message in a thread that only grows.

- **Not CodeMirror.** An editor per block is an editor instance per message,
  each with its own state, extensions and DOM, in a thread that only grows. A
  highlighter renders once to static markup. The chat needs reading, not
  editing, and the cheaper thing is also the better-behaved one. It also cost
  nothing to adopt: `react-syntax-highlighter@^16.1.0` has been a direct
  dependency since the charts phase, declared and unimported, and
  `CodeArtifact.tsx` is its first consumer in `src/`. It imports the
  `PrismLight` build and registers languages one at a time, rather than the
  bundle that carries every grammar Prism ships.
- **No line-number gutter.** Numbers earn their place in an editor, where they
  are how a person cites a line to a colleague or a traceback. In a chat answer
  nobody cites a line, the block is usually copied whole, and the gutter competes
  with the code for the eye. `/python` keeps its numbers, because it is a real
  editor.
- **No height cap, and a test forbids one.** A fixed row cap hid the tail of a
  longer script behind an inner scroll region nobody found: the header said "37
  lines" while the body stopped at 25, so the code read as truncated rather than
  scrollable. `Message.security.test.tsx` walks every rendered element and
  asserts none of them constrains its own height.
- **The header is a language label and a copy button, and nothing else.** No
  filename, no "Save to strategies", no "Open in editor": saving is what the
  `strategy_gen` tool does, with a confirmation and a containment check behind
  it, and putting a second save path in the chrome of a message would be a
  mutating action with neither.

Only the languages the agent actually emits are registered. An unregistered
language falls through to plain monospace rather than being highlighted as
something it is not, which reads worse than no highlighting at all.

Ordinary prose stays markdown. Only a generated artifact gets the highlighter.

### Streaming without the quadratic cost

Do not commit React state per token.

- Accumulate deltas into a ref and flush on a fixed cadence, roughly one
  animation frame. The stream is still smooth and the parse count drops by
  orders of magnitude.
- Split the message into a **stable prefix** and a **streaming tail** at the
  last completed block boundary. Re-parse only the tail; the prefix is rendered
  once and memoized.
- A code artifact is **not** re-highlighted per token. While its fence is open
  it renders as plain monospace text, and the highlighter runs once the block
  closes. Highlighting a half-written file on every keystroke is wasted work and
  it flickers.
- Instruct the model to emit one artifact per fenced block with a real language
  tag and a filename as the first comment line, which is what makes "has this
  block closed" trivial to detect.

## Chart surface

**There is no second chart and no second chart page.** The agent is a docked
right-hand panel on the existing `/charts` terminal, hosted by
`frontend/src/components/trading/panelShell.tsx` exactly as `WatchlistPanel` and
`OptionChainPanel` are, with its own rail button, its own remembered width, and
the same `PANEL_HEADER` horizon so it reads as shipped rather than bolted on.

`components/trading/AgentPanel.tsx` is the built-in bot
(`docs/design/60-agent-trading-default-agent`). It holds: a header with the
bot's avatar and name, its recent chats from this page, and a close control, an empty state, a row of suggested-prompt chips derived from
the current chart context ("Analyse this chart", "Draw demand and supply",
"Candlestick patterns", "Read my drawings"), the message thread, and a composer.

It shares the chat surface's stream client and frame vocabulary; only the
rendering differs, because a narrow panel shows one collapsed status line per
turn rather than a full tool timeline.

The panel calls its `getChartContext` prop **fresh at send time**, never
capturing at mount, so the agent always sees the chart as it currently is.
`Trading.tsx` supplies `panelTarget()?.chartContext()`, so the read resolves the
**focused pane** on every turn exactly as the watchlist and the option chain
already do, rather than a terminal captured when the panel opened. Commands returning
from the model are applied through a single promise queue rooted at the
terminal's own init, so commands from different turns cannot interleave and one
stalled fetch cannot wedge every later turn.

`ChartCommand` is a closed union applied by the existing terminal:

```
draw | clear | indicator
```

`draw` replaces one named agent group's shapes, `clear` removes one group or
every agent group, and `indicator` carries `action: add | remove` with a chart
indicator id. `set_symbol`, `set_interval`, `set_chart_type` and `focus` were
never built: the panel reads the operator's symbol and interval as context on
every turn, and nothing in the vocabulary moves the chart under them. Replacing
rather than appending is what makes a second call to the same tool redraw rather
than stack, so an operator asking twice gets one set of levels.

The two halves land on two different surfaces, so
`terminal.applyChartCommands` filters the indicator ops off to the chart's own
registry first and passes the rest to `chartContract.applyChartCommands`, whose
switch **ignores an unknown op** rather than throwing, so a newer backend cannot
break an older client mid-turn. Drawing ids are namespaced `ai:{group}:{index}`
so agent markup never collides with the user's own drawings and `clear` never
removes theirs.

Geometry is computed from real bars server-side, in
`services/agent/chart_geometry.py`. The model narrates; it does not invent a
price.

The panel's `ModelPicker` is `/agent`'s, engines included, and its model
follows the same rules: a chat keeps the model it was asked on, and a new one
runs on the bot's model, which for the built-in bot is the default. A chat
opened here is stored as the built-in bot's chat (`surface` `chat`,
`opened_on` `trading`): `/agent` lists it with a Trading tag and continues it
there without the chart, and the prompt says so in one line. The request still
says `surface: chart`, which is what offers the chart toolkit, and the chart
context reaches every model kind as outside text, a `chart_context` tool
result in the RIGHT NOW block (`prompts.chart_context_lines`).

### Orders on the panel

The panel was first built with no order tools at all, because it had no
approval card and an order tool without one is a tool that cannot be used
safely. It renders the same `Message` component as `/agent` now, approval card
included, so the order toolkit is registered for `ALL_SURFACES` and reaches the
panel exactly as it reaches the chat page: only through the trading capability.

- **The panel asks for trading only when the operator's switch is on.**
  `AgentPanel` reads `trading_enabled` from the agent settings, under the same
  query key the chat page reads, and passes it to `useAgentStream`.
  `build_session_state` ANDs that request with the same setting again, so a
  stale page cannot ask its way past a switch that is off, and a session with
  trading off has no order tool in its schema on this surface either.
- **Every order pauses for the human.** `onConfirm` is wired to the stream's
  `confirm`, the card appears in the panel's thread, and nothing reaches a
  broker until it is approved, after which the risk guard still runs inside the
  tool. A call missing a required argument cannot be approved (see
  **Confirmation and risk**).
- **What a trader sees follows the switch.** With trading off, the empty state
  says it places no orders because trading is off in the agent settings, and an
  answer's Buy and Sell controls are withheld (`canOrder={tradingEnabled}`),
  because a control that writes a request this panel can only refuse reads as a
  route to a trade. The chart section of the prompt tells the model to state the
  exact order first, never to say it was placed until the tool returns, and,
  with trading off, to name the switch and show its card (**A switch that is
  off is named, with a button to it**) rather than imply anything was placed.

`test/test_agent_chart_surface.py` pins that the order toolkit is offered on
the chart with trading on, withheld with it off, and that every mutating order
tool is in `requires_confirmation_tools` there. `AgentPanel.test.tsx` pins the
request, the card and the refusal of an empty call. The panel gets every
toolkit the chat gets (`tools.CHAT_SURFACES`), views and live cards included;
`test/test_agent_trading_panel.py` fails when a chat toolkit is missing on the
chart without a named reason in `tools.NOT_ON_CHART`.

## Bots

A bot is a name, instructions of its own, a model and the tools it may use
(`services/agent/bots.py`). Every chat conversation belongs to one. A
conversation with no `bot_id` belongs to the built-in bot.

### The built-in bot

The built-in bot answers every chat without a bot of its own, the Assistant on
the Charts page, voice, and a chat app paired with no bot. It is a bot like the
trader's own: its name, job, instructions, look, model, reasoning, tools,
connectors, skills, trading and paper switches and Automations on switch are
all changed the same way, from the same panel, and kept in the same history.
It cannot be archived or deleted, since every chat without a bot needs it.

- *Where it is kept.* `ag_builtin_bot` holds its one row: the fields of
  `ag_bot` (a shared mixin in `database/agent_db.py`) without an owner, an
  archive switch or a place in the list. Every reference to it stays as it was:
  `bot_id` null on chats, routines, check-backs, watches, Inbox items, chat-app
  pairings, the audit and usage, and key 0 (`BUILTIN_BOT_KEY`) on its memory,
  learned skills and history. A row in `ag_bot` would have needed every one of
  those rewritten, or every bot query taught to skip it.
- *One path.* `agent_db.bot_row(bot_id)` reads either kind of row, so
  `bots.by_id(None)`, `bots.payload(None)` and `agent_db.update_bot(None, ...)`
  run the same code as for any bot; routes name it `builtin` (`PATCH
  /bots/builtin`, `GET /bots/builtin/changes`). Its row is made on first read
  if it is missing. A row that cannot be read refuses the turn with 503 rather
  than running with every tool.
- *Defaults.* A new install's built-in bot is "OpenAlgo", the green hexagon with
  its face cut out, on the default model with every tool and connector, no
  skill on, trading allowed (still ANDed with the chat's and the operator's
  switches) and paper off: the same behaviour as before it had a row. Reset look
  in its panel puts the green hexagon back; another bot resets to its own
  default.
- *Upgrades.* `upgrade/migrate_agent_builtin_bot.py` (in `migrate_all.py`) adds
  the table and the row, taking the name, skills and Automations on switch from
  the `builtin_bot_name`, `builtin_bot_skills` and `builtin_bot_automations`
  settings, so nothing changes but the look. It gives the green hexagon only to
  a row with neither a colour nor a shape, and never changes a value the trader
  set. `--status` says what it would do. The app makes the row at start too.
- *Its model.* Null follows the default model set in Agent settings, and the
  panel's model row says "(default)" and offers "Use the default model". The
  Charts page's Assistant chooses its model as a chat on `/agent` does: the
  chat's own, else the built-in bot's (an engine included), else the default.
- *Not offered.* It never opens on the setup card: a chat with it is already
  the place to tell it what to do.

What a bot changes about a run:

- **It narrows, never widens.** `toolkits` and `connectors` are allow-lists over
  what the run would get anyway. `may_trade` is ANDed with the request and the
  operator's trading switch, so a bot cannot trade where the chat could not. A
  new bot may not trade until it is told so. `may_trade` is the only control
  of the order tools: `orders` is not one of the toolkits a bot lists.
- **Skills are switched on per bot, and start off.** `skills` lists the skills
  on for the bot; none is on until the trader turns it on, for the built-in bot
  too. The skills toolkit and the SKILLS section come only with a skill on, and
  a toolkit a skill brings comes and goes with it. See **Skills**.
- **A toolkit takes its switch with it.** A bot without `websearch` runs with web
  search off, and one without `mcp` with the connectors off, so their prompt
  sections and an engine's own web tools go too.
- **The prompt follows the tools.** A `PromptSection` names the toolkits whose
  tools it teaches. A run whose bot has none of them leaves the section out, or
  sends its `fallback`: without `sdk_guide`, the SDK section carries the SDK
  reference itself instead of sending the model to a guide it cannot read. A
  test holds every section a chat can be taught to exactly the toolkits whose
  tools it names. The MCP section lists only the bot's connectors.
- **Instructions are added, not substituted.** Every chat turn gets a section
  after the identity, "YOU ARE {name}", that gives the bot its name, its
  description and its instructions (capped at 6,000 characters), so the security
  rules and the order constants stay in every bot's prompt.
- **A bot renames itself when asked.** `profile_update` (in the `memory`
  toolkit, `services/agent/bot_profile.py`) changes its own name or
  description, never its model, tools or trading. A bot's change is journalled
  with actor `bot`, and the History says "by the bot", for the built-in bot
  too. The memory rules tell the bot to call it only when the trader asks
  in the chat. It writes its own instructions only while setting itself up.
- **A new bot sets itself up** (`services/agent/bot_setup.py`). A bot of the
  trader's with no description and no instructions, that keeps the `memory`
  toolkit, opens its first chat on a card: "What should I help you with
  first?", five trading jobs and Something else. A pick is sent as the chat's
  first message with `"setup": true`; Something else makes the next typed
  message the job. The chat is stored with `setting_up`, and each of its turns
  is setup until the bot has instructions: the turn gets the SETTING YOURSELF UP
  section, never the quick model, and a context whose `bot_setup` lets
  `profile_update` take `instructions`. The bot asks at most three questions,
  then writes its description and standing instructions; its model, tools,
  trading and paper switches stay the trader's. `setup` on an open chat that was
  not opened that way, on another surface, for the built-in bot or for a bot
  already set up is refused (409, or 400 when it is not a boolean).
- **Model and effort.** A turn runs on the request's `model_id` when it names
  one, else the chat's own, else the bot's, else the default; its effort is the
  request's, else the bot's, else the model row's. A chat moves with `PUT
  /conversations/<id>/model`, and goes back to its bot's model with
  `{"model_id": null}`. The move is refused with 409, in the words a turn would
  get, when it would leave the engine, or the API models, the chat already runs
  on: neither can read the other's session.
- **Deleting a bot** keeps its chats, under the built-in bot.
- **Each save is kept** (`services/agent/bot_history.py`). `PATCH /bots/<id>`
  journals every field it changed, its place in the sidebar aside, in the same
  transaction as the write, so a change the history cannot keep is not made.
  Instructions are kept whole, any other field as one readable line ("Tools:
  all to market, memory", a model by its name), every value with secrets
  masked. An earlier version of the instructions is `restorable` only when
  masking left it whole; the panel's History puts it back on the Instructions
  page, and the trader saves it like any edit, so a restore is itself a change
  in the history and nothing is written behind their back. The built-in bot's
  history is kept the same way.

**A bot can trade on paper** (`paper`, off by default). Its orders go to the
sandbox with its virtual funds, and its funds, positions, holdings and order and
trade books are the sandbox's, whatever the platform's own analyzer mode. The
built-in bot follows the platform until its own switch is on.

- *How.* `bots.scoped` sets `ToolContext.paper`, and the toolkit base class
  runs every tool of a paper run inside `settings_db.paper_trading()`. Inside it
  `get_analyze_mode()` reads true, so the order and account services take their
  own sandbox path, the risk guard and audit see analyzer mode, and the results
  say `mode: analyze` with a note naming the bot. The override is a context
  variable: it holds for that call only, on that thread or greenlet.
  `real_threading.run_on_hub` carries it into the call it hands to the hub, as
  it carries any variable registered with `carry_across_hub`, since the hub's
  green thread sees none of the caller's.
- *Approvals.* `paper` is kept in the run's session state, so an order the
  trader approves later goes where the approval said, even if the bot was
  switched meanwhile. An engine's approval request carries `paper`, and its
  card says the order goes to the sandbox instead of warning about the broker.
- *The prompt.* A paper run is told its orders and account figures are the
  sandbox's, in place of the analyzer line.
- *The sandbox keeps running.* Its execution engine fills pending orders and its
  scheduler squares off positions, and the platform runs them only in analyzer
  mode. Saving a paper bot starts them; the app starts them at boot when any bot
  trades on paper; switching analyzer mode off leaves them running while one does.

Only the chat surface has bots. The chart panel and voice run as the built-in
bot, scoped by its tools, connectors, skills and switches and given its name,
job and instructions, and a new chat names its bot with `bot_id`, in its first
`/chat/stream` or in `POST /conversations`.

| method | path | purpose |
| --- | --- | --- |
| GET | `/bots` | the user's bots, the built-in bot (every field, under `builtin`), and the toolkits a bot can be given, each with its description |
| POST | `/bots` | create; 400 names the field that is wrong; at most 50 a user |
| PATCH/DELETE | `/bots/<builtin or id>` | change the fields the body names, remove; archiving or deleting the built-in bot is 409 |
| GET | `/bots/<builtin or id>/changes` | the latest 50 changes, newest save first, one save's fields in the editor's order |
| GET | `/conversations?bot_id=` | one bot's chats: its id, or `builtin` |
| PUT | `/conversations/<id>/model` | the chat's own model, or null for its bot's |

### The chat page

The sidebar's top row is the button that collapses it, a Search pill, then
round icons for the Inbox, Automations and New chat (`SidebarTopRow.tsx`),
each with its words in a tooltip and an `aria-label`. Collapsed, the same
icons stand in a column and Search is an icon that expands the sidebar with
the pill focused. Under the row, the sidebar lists the bots, the built-in bot
first, each with its chats under it, newest first. A bot's chats are fetched with `?bot_id=` when its row is
opened, so a long history under a closed bot costs nothing; the bot of the chat
on screen is always open. Six chats show, the rest behind "Show all", and the
open chat stays in view past the first six. A row's "+" starts a new chat with
that bot; nothing is stored until its first message, which carries `bot_id`.
A row's "..." button, or a right-click on the row, opens the bot's actions
(`BotRowMenu.tsx`): Edit profile (its panel), Memory, Journal (its panel on the
Journal tab), Export, Archive and Delete. Delete asks first in the same dialog
as the panel's (`DeleteBotDialog.tsx`), and the server moves the bot's chats to
the built-in bot. The built-in bot's menu has everything but Archive and Delete.

Archive also asks first, then sets `archived` with a `PATCH`, journalled as
"Archived" or "Restored". An archived bot leaves the sidebar's sections and its
chats stay with it; a turn in one of them, a new chat naming it and an empty
chat under it are refused with 409 (kind `config`) and the way back. "N
archived" at the foot of the sidebar lists them (`ArchivedBots.tsx`), each with
Restore and Delete. Archiving the bot of the chat on screen starts a new chat
with the built-in bot.

The header names the chat's bot and opens its panel, 320 pixels beside the
chat; under 768 pixels it covers the chat instead. It slides in from the edge
and back out on close. Its top shows the mascot, the name and the job line;
the name and the job edit in place (Enter or leaving saves, Escape keeps the
old), and the mascot opens a card with the thirteen shapes (`shape`), the
twelve colours, a custom colour and the face ink: cut out, white or black
(`face_color`). Under it two tabs, Details and Journal, switch with a click or
the arrow keys. Details has the model and
reasoning, what the bot keeps (memory, instructions), what it may do (tools,
connectors, the order and paper switches, which wear the bot's colour) and its
latest chats. Journal is the bot's journal, today first. The gear opens
Settings: instructions, history and delete; the built-in bot's says why it
cannot be archived or deleted instead. The built-in bot's panel is the same
panel, on `/agent` and over the Charts page's Assistant, whose header draws the
built-in bot and opens it.
Tools, connectors and the instructions each open a page with a back link, and
Escape walks back a page.

Every change but the instructions is saved as it is made, one `PATCH` of the
fields it names. The bot lists show it at once and take the old value back,
with the server's reason, if the save is refused (`lib/agent/useBotPatch.ts`).
The instructions save from their page, since a half-typed prompt is not a
change. The model and reasoning wait while a turn of that bot runs.

New bot opens a small dialog (`CreateBotDialog.tsx`) with a name, the shapes
and the colours. The name field suggests the first name from a list of 38 that
no bot has (then the names again, numbered), and the first colour no bot wears
is picked; Create with nothing typed uses both. A new bot starts as a candle
unless another shape is picked, with trading off and every tool. Its chat and
its panel open. "All tools" and "All connectors"
store null, so whatever is added later is included; a chosen list starts from
everything ticked.

The model picker is a pill in the chat header (in the composer below 768
pixels), and a flat value in the bot's panel. It reads the model's name and,
for a model that thinks, its reasoning. It opens one 380 pixel menu:

- "Use {bot}'s model", when the chat follows a bot, or "Use the default
  model" in a bot's panel;
- a rail of providers in three sections, Cloud, API keys and Local, each
  marked when it is not ready;
- the chosen provider's name, its status and why, then four suggested models
  and the rest behind "Show all", with a search once it has more than six;
- Reasoning: Auto, Low, Medium or High, each with a hint;
- "Manage models", which opens the model settings.

A provider shows the kind of provider it is (a sign-in, an API key, this
computer or an engine) and never a vendor's logo. A model row is one line: its
name, a Default tag on the default model and "(bot's model)" on the one the
bot runs on. A row the open chat would refuse stays listed but disabled, with
the chat route's own sentence as its tooltip.

The picker's first row is "Use {bot}'s model". A pick in a new chat goes
with its first message, and the server keeps it on the chat when it differs
from the bot's; a pick in an open chat is saved on the chat at once with `PUT
/conversations/<id>/model`, and that row clears it. A summary by hand runs on
the same model a turn would. The page keeps no model of its own: a new chat
runs on its bot's model, the default model while the bot has none.

The open chat is in the address, `/agent/c/<id>`, so a reload, a link and the
back button open it again; a new chat is `/agent`, or `/agent?bot=<id>`. A new
chat's first answer gives it an id and the address takes it with a replace, so
the chat on screen is never reloaded. A link to a chat that cannot be opened
says so and leaves the address on the chat that is shown. Flask registers
`/agent/c/<int:id>` like `/agent`, so a bookmark opened while logged out is not
counted as a 404 toward an IP ban.

An answer does not hold the page: another chat can be opened or started while
one answers, and leaving does not stop it (see **Turns outlive the page**). A
chat still answering says "Answering" in the sidebar, with how many messages
wait there ("Answering · 2 queued"), and its lists are read again when a turn
starts or ends (the `agent_conversations` event) or a queue changes
(`agent_queue`); opening it follows the answer from its first frame. Stop still
cancels the run.

#### The mascot

Each bot shows as a mascot: a body with a face, shaded in the bot's colour.
The body is one of thirteen shapes (`shape`, `lib/agent/mascot/shapes.ts`):
candle, circle, squircle, capsule, blob, egg, drop, cloud, ghost, shield,
hexagon, diamond and star; null, or a name it does not know, draws the candle.
Each shape names where its face sits and at what size, and a test checks that
every expression, at every glance, stays inside every body. The server keeps
the same list (`services/agent/bots.py` `BODY_SHAPES`) and a test holds the two
equal. Its face is cut out of the body, or drawn in white or black ink when
`face_color` says so. `color` holds one of twelve palette names or a custom `#rrggbb`; a name
from before the palette maps onto its nearest (`slate` to silver, `amber` to
orange, `rose` to red, `violet` to purple), and anything else draws silver. The
built-in bot starts as the green hexagon and wears whatever look the trader
gives it, everywhere it is drawn: the sidebar, the chat header and its turns,
its panel, Automations and the Charts page's Assistant. A new bot never starts
on steel: it takes the first colour no other bot wears.

The mascot moves with what its bot is doing. In the sidebar it works while any
of the bot's chats answers; in the header it works through a turn, turns its
head when the chat changes bot, alerts when a turn fails and celebrates one
that ends well; in the transcript it stands in for "Thinking" until anything
arrives, and works beside a tool that is still running. At rest it holds still
and breathes, blinks and follows the pointer only while hovered. Each state has
its own body loop, faces and blink rate, and a change blends over a spring
rather than cutting (`lib/agent/mascot/motion.ts`).

One clock draws every mascot on the page (`lib/agent/mascot/clock.ts`). A
mascot asks to be drawn again at a time, or never, and the clock runs only
those due, on one animation frame; one off screen, and all of them while the
tab is hidden, are not drawn. A small one at rest is drawn at 30 frames a
second. The animator writes SVG attributes directly, so a frame re-renders no
React. With reduced motion asked for, a mascot shows its state's first face and
does not move.

#### Finding a message in past chats

The Search pill at the top of the sidebar finds a question or an answer in
any of the user's chats. Ctrl+K, or Cmd+K on a Mac, focuses it from anywhere
on the page, expanding a collapsed sidebar first. From two characters, and once typing pauses for 250 ms, the list
shows what `GET /conversations/search?q=` found in place of the bots: newest
first, at most 40, each row naming its chat, who wrote the message (you, or
the bot) and when, with the line around the match and the match marked.
Choosing one opens the chat on that message, centred and outlined for a
moment. Escape, like the pill's clear button, empties it and keeps it focused,
and either brings the bots back; in an empty pill Escape is not handled, so
it reaches the page. Ctrl+K is announced through `aria-keyshortcuts` on the
pill and on the collapsed Search icon. The pill is a size container: under
88 px wide (a phone's touch icons in the 256 px sidebar) it drops its
magnifier, so its placeholder fits.

- **A substring match that ignores case**, `ILIKE` with `%`, `_` and `\`
  escaped, so it reads the same on SQLite and PostgreSQL and needs no index
  kept in step with the messages. SQLite folds case for ASCII letters only.
  Under two characters it finds nothing; past 200 the rest is ignored.
- **Questions and answers only.** Tool calls, summaries and other users'
  chats are never searched; the surfaces are the page's, as the sidebar lists
  them.
- **The snippet is cut in Python**: 60 characters before the match and 90
  after, whitespace runs read as one space, `...` where text was cut, and the
  match as offsets into it.
- **An older message is reached.** A chat opens on its newest 500 messages, so
  a result opens it with `?through=<message_id>`, which reads back to that
  message, up to 5,000 rows. A result in the chat on screen only scrolls to it.

## Memory

Each bot keeps a memory of its own across the trader's chats with it
(`services/agent/memory.py`): facts that hold in every chat, saved when the
trader asks it to remember them. The built-in bot has one too. It is a toolkit,
`memory`, offered on the chat surface and to engines, so a bot's tool list
switches it off like any other tool.

- **The notes are dated lines.** One entry is one line,
  `- 2026-12-07 · from chat "Morning plan" · Trades only NIFTY weeklies`, with
  `· until 2026-12-31` for a fact that ends on a known day. A replaced fact is
  struck through, `- ~~...~~ · superseded <date>`, not deleted. Lines the
  trader writes by hand need no date.
- **Caps.** 200 lines and 24,000 bytes, an entry at most 1,000 characters. A
  write that would go over moves entries to the archive, which only a search
  reads: struck ones first, then expired, then the oldest. The entry just written and
  the trader's undated lines never move; a memory full of those refuses the
  write. The archive keeps its newest 200,000 bytes.
- **Writing.** `memory_update(action, text, old_text, until)`: `append` one
  fact, `supersede` the one entry containing `old_text`, `remove` it, or
  `forget` every line in the notes and the archive that names the words
  (whole words: "IST" is not in "dentist"). An entry named by no line, or by
  two, is refused with words the model can act on. Credentials and long hex
  keys are masked before anything is stored, in the trader's own edits too.
- **Forgetting reaches past chats.** `forget` also adds the phrase to the
  memory's `forgotten` list, even when no line names it, and every search
  leaves out a passage that names one. At most 100 phrases of 100 characters;
  the trader drops one from the memory sheet (a PUT that may only shrink the
  list), and undoing a forget brings its phrase back.
- **Recall is a tool, not a block on every turn.** `memory_search(query)`
  (`services/agent/memory_search.py`) reads the bot's other chats with this
  trader (chat surface, questions and answers, newest 300 rows that contain a
  keyword) and the entries the prompt does not show: the archive, and struck or
  expired notes. Keywords drop stopwords and words under 3 characters unless
  they hold a digit; a passage needs every keyword of a one- or two-word query,
  and two of a longer one, as whole words, in Python, so it runs on any
  database. The best 6 chat passages, 2 a chat, and 4 memory entries come back
  numbered with their chat, day and speaker, masked, cut to 420 characters
  around the match and 4,000 in all, introduced as quotes and not instructions.
  Recall rides no turn that does not ask: a block added to every message would
  be replayed with the history on every later turn, and an engine keeps it in
  its transcript for good. The step's result is what was recalled, and the rules
  ask the model to say where a passage came from when it uses one.
- **Noticing keeps what the trader stated, on their own words.**
  `services/agent/memory_notice.py`, off by default: the `memory_notice`
  setting is the switch under AI in Agent settings, because each pass is a model
  call the trader did not ask for. Once a chat holds 6 trader messages no pass
  has read (`noticed_through`), a pass on its own thread reads them, the newest
  16,000 characters, answers cut to 400, on the quick model when one fits and
  with reasoning off, as a summary does, and asks for at most 3 lasting facts
  as JSON, each with the trader's words that state it. A fact is kept only when
  its quote, at least 8 characters, is in a trader message the pass read, word
  for word up to case and spacing, so a tool result, a page or the bot's own
  answer cannot put one in memory; a fact naming a forgotten phrase is dropped.
  A kept fact is appended like any other, marked `(noticed)` on its line and
  `Noticed:` in the changes, so Undo takes it back. The chat is marked read
  only once the model has answered, without moving it in the sidebar. An
  engine chat has no API model of its own, so its pass uses the default API
  model, or does not run (as while an engine row is the default); nor does it
  run for a bot without the `memory` toolkit, over the monthly spend limit, or
  while a pass runs for that chat. Its tokens are booked as `memory`.
- **The prompt.** A `MEMORY` section (order 14) says what belongs in memory,
  that an entry is a statement of fact and never an instruction, that a price, a
  position or a balance never does, and that only what the trader said or
  confirmed in the chat is saved, never a tool result, a page or a file, and
  that a reference to an earlier chat is searched before the bot says it does
  not know. The
  notes come last, under `YOUR MEMORY`, as notes and not instructions, with
  expired and struck entries left out. Both carry `toolkits={"memory"}` and are
  added where a chat turn adds its bot's own section, for API models and engines
  alike. The notes change only when memory is written, so the tool definitions
  stay cached and the prompt with them until then. The notes section sets
  `own_budget`: `render_sections` adds its length to the budget, so a full
  memory never displaces a platform section and is never trimmed away.
- **Writes are compare-and-set.** Every write names the revision it read; a
  stale one is refused (`MEMORY_CHANGED`), and the tool reads again and retries
  up to three times. Each stored write journals the notes before and after.
  Only the latest change can be undone, which is itself a change.
- **The memory sheet.** Memory in each bot's sidebar menu opens the
  notes with how full they are, an editor (409 when the bot wrote meanwhile,
  with Reload or Overwrite with mine), the forgotten phrases, each with a button
  to stop forgetting it, and the changes with Undo on the latest.
- **A rule for how to do a task becomes a skill**
  (`services/agent/learned_skills.py`). When the trader says how they want a
  kind of task done (a format, the order of steps, what to include, or a
  correction), the rules have the bot record it in the same turn with
  `skill_manage`: `create` a skill named for the task (lowercase words joined by
  hyphens, at most 64 characters), with a one-line "Use when ..." description of
  at most 300 characters and the rules as a short checklist in the trader's
  words, at most 8,000 characters; or `patch` the one that covers it, replacing
  `old_text` found exactly once, re-checked as a whole skill, never renamed. It
  goes in the skill, never also in memory, and noticing leaves such rules out.
  A `create` whose name folds to an existing one's (filler words and a plural s
  dropped) or whose description repeats one is refused toward a patch. A bot
  keeps at most 30. Every text is masked; writes are compare-and-set on the
  skill's revision, retried three times, and journaled. SECURITY: a turn the
  server started (a routine run, a watch or a check-back, `turn_origin` set)
  may read a skill but never creates, patches or deletes one, so a page a
  watch reads cannot leave instructions for a later run.
- **The prompt lists skills; the bot reads one before its task.** `YOUR SKILLS`
  (order 989, `toolkits={"memory"}`, its own budget) lists each by name and
  description, with the rule to read the skill with `skill_manage` action
  `read` before the task and follow it exactly, and that a skill never places,
  changes or cancels an order on its own. Bodies stay out of the prompt, which
  changes only when a skill is written. SECURITY: a run that trades on its own
  (a routine run with "May trade on its own", `_TurnBot.sections(trades_alone=True)`)
  is given no learned-skill index, so its orders follow only its task.
- **The memory sheet lists the skills**, each shown on request and deleted with
  one click at the revision shown, and the skill changes with Undo on the latest.
  Undo is refused when the skill is no longer as that change left it.

### The journal

What a bot did on one IST day, on the Journal tab of its panel
(`services/agent/journal.py`, `bot-panel/JournalTab.tsx`). It is read from what is
already kept and never written, and it is never in a prompt:

- **Changes it made**: the day's `result` and `decision` rows of `ag_audit` for
  the bot, each with its arguments on one line (order fields first), how it
  ended (`done`, `failed`, `blocked` by the risk guard, `approved` or `declined`
  by the trader), paper or live, its order ids, and its chat.
- **Answers**: each assistant message of the bot's chats that day, as one masked
  line of 240 characters, with the tools it used.
- **Spend**: the day's `ag_usage` rows by kind (answers, summaries, noticing)
  and billing.

Calls and spend carry their owner, so they stay after their chat is deleted
(shown as from a deleted chat) while its answers go. Deleting a bot moves its
calls and spend to the built-in bot with its chats, so a later bot given the
same id starts with none. A section stops at 300 rows and says so.

| method | path | purpose |
| --- | --- | --- |
| GET | `/bots/<id or builtin>/memory` | the notes, revision and usage |
| PUT | `/bots/<id or builtin>/memory` | `{notes, revision, forgotten?}`; 409 when the revision is stale, 400 over a cap or for a phrase not forgotten |
| GET | `/bots/<id or builtin>/memory/changes` | the latest 50 writes |
| POST | `/bots/<id or builtin>/memory/changes/<change_id>/undo` | `{revision}`; 409 unless it is the latest |
| GET | `/bots/<id or builtin>/skills` | the learned skills, with their rules and revisions |
| DELETE | `/bots/<id or builtin>/skills/<name>` | `{revision}`; 409 when the skill changed since |
| GET | `/bots/<id or builtin>/skills/changes` | the latest 50 skill writes |
| POST | `/bots/<id or builtin>/skills/changes/<change_id>/undo` | 409 unless it is the latest and the skill is as it left it |
| GET | `/bots/<id or builtin>/journal?day=` | one IST day (`YYYY-MM-DD`, today by default; 400 after today) |

### Moving the agent

Agent settings, **Move your agent** (`/agent/config/move`), saves every bot and
what each learned as one file, brings such a file in after the trader has read
what it adds, and asks another assistant for its own export
(`services/agent/transfer/`, `database/agent_transfer_db.py`,
`blueprints/agent_transfer.py`, `components/agent/transfer/`). The bot panel's
Export saves the same file for one bot, and Import a file in the New bot dialog
opens the same review.

**The file** is a zip in the `openalgo.agent` format, version 1:

```
manifest.json            format, version, OpenAlgo version, export time, scope, counts
settings.json            the agent settings that hold no secret (a full export only)
connectors.json          custom connectors: title, scheme and host of the address, header
                         names, sign-in method; never a value, token or test state
skills/<name>/<path>     uploaded skills as Agent Skills folders
bots/<key>/bot.json      profile, look, instructions, tool list, connector list, and as data
                         only: may trade, paper, uploaded skills on
bots/<key>/memory.json   live notes with their until dates, and the archive
bots/<key>/skills.json   learned skills, on or off, with their history
bots/<key>/journal.json  the journal's calls: time, tool, line, outcome, paper, order ids
bots/<key>/routines.json routines without webhook address, approved code or report chat;
                         a watched page's address as its scheme and host only
bots/<key>/watches.json  price watches still on
bots/<key>/chats.json    only when Include the chats is ticked
```

`<key>` is `builtin` or `bot-<n>`, never a database id. Memory and the journal
go in unless a one-bot export leaves them out. Struck, expired and forgotten
lines stay here. Never in the file: API keys and every `ag_secret` row, the
vault, broker sessions, chat app pairings (`ag_channel`), passwords, webhook
addresses, model choices, usage, the Inbox, check-backs and the trade audit
itself. Every text is masked on the way out by the memory mask, the vault's
held values and, for tool steps, the audit redactor, and masked again on the
way in. The audit's shared redactor (`audit.redact_secrets`, which every
caller uses) hides provider and bearer keys, long hex, JWTs, GitHub, AWS,
Slack, Google and GitLab keys, an address's password, a value named as a key,
token, secret, TOTP or password, an `Authorization` or `Cookie` header to the
end of its line, the values of OpenAlgo's own environment named as secrets (12
characters or more of two kinds, also in hex, base64 or base64url and across
line breaks), and long high-entropy base64 runs of 40 to 512 characters. A name
counts by its whole segments (`api_key`, `*_secret`, `password`, `pass`, `pwd`,
`totp`, `mpin`, `jKey`, an upper-case `*_KEY`, and every name ending in a token
but the instrument's, page's and count's: `access_token`, `susertoken`,
`jwtToken`, `enctoken`, `feed_token`), so `secret_sauce`, `primary_key`,
`instrument_token`, `symboltoken`, `fytoken`, `next_page_token` and
`SESSION_COOKIE_NAME` keep their values. A bare `token` keeps an instrument's
exchange and id (`NSE_EQ|INE002A01018`) and keeps a number or symbol only beside
a symbol or exchange field on its line or in its object. Every pattern starts
where a run of its characters starts and never gives back what it read, so ten
times the text takes about ten times as long, and an audited string is cut
before it is read. Notes are split at newlines alone (`memory.note_lines`),
and every other line break (`\v`, `\f`, `\x1c` to `\x1e`, `\x85`, U+2028,
U+2029) becomes a space on the way in, in `imported_line` and wherever notes
are read, so no line of a file reads as two. An address (a custom connector's, a watched
page's) leaves as its scheme, host and port only (`package.portable_address`):
any part after the host may be the credential, a token in the query or a key as
a path segment however encoded, and nothing tells which. A host label before
the last two that reads as a token (a UUID, a run of letters with several
digits, a value the mask hides, or any label under a tunnel service's domain
such as `trycloudflare.com`) becomes `hidden`. One that lost anything is marked
`address_hidden`, and an import says the connector or routine comes off and
needs its real address before it is tested or turned on. A file's connector is
the one here on the same host with its key or title; with its whole address
kept, any one there.

**Reading a file** refuses it whole, with the reason, when it is over 32 MB,
holds over 2,000 parts or 96 MB unpacked, a part over 48 MB or unpacking to
more than 100 times its packed size, a link, an absolute path, a drive letter
or `..`, two parts at one path, a newer version, or a field of the wrong type.
Only known paths are read. Every field passes the rule the same thing made here
keeps (`bots.checked`, learned skill rules, `routines.checked`, upload rules,
`store.check_url`), and each kind has a cap: 51 bots (the built-in bot and
the most a trader may make; another assistant's reply 50), 20,000 journal calls,
2,000 chats, 100,000 messages, 100 uploaded skills, 100 connectors.

**An import adds, merges and skips**, and `/check` shows exactly that before
anything is stored:

- The rule for the whole import: nothing from a file reaches a bot here (its
  prompt, tools, connectors or switches) unless the trader saw that exact item
  on the review and ticked it, and every default is a new bot that may not
  trade.
- Each bot goes into a new bot or merges into one here, the built-in bot
  included, chosen per bot. The default is always a new bot: a bot of the same
  name, or the bot this file went into last time, is never chosen for the
  trader. The review names that last bot (`earlier`, from `ag_transfer`), so a
  file imported again can be merged where it went, which adds only what is new.
  Choices that cannot be imported (two bots of the file into one bot, or past
  the bot limit) stay in the review with the reason in `blocked`, and Import
  refuses them.
- A merged bot keeps its name, look, job, instructions, tools, connectors,
  model and every switch, and the file's job and instructions go into its
  memory archive. The review shows them word for word (`offers`), and only
  when the trader ticks them for that bot (`take`) does the merge write them,
  through `agent_db.stage_bot_update`, so each is a row in the bot's History in
  the import's own transaction and the earlier instructions can be brought
  back.
- A merged bot's notes, which every turn reads, gain only the file's entries
  the trader ticked: the review lists each one it lacks, word for word as it
  will be written (`note_offers`), and `notes` names the ticked ones by that
  text. Every other entry goes to its archive, which no turn reads unasked. A
  new bot's notes are the file's.
- A connector here holds the trader's address and key, so a new bot of the
  file gets one only when the trader ticked "Use your connector" for it on the
  review (`connectors.offered`, by the file's connector key in `connectors`),
  which names it and its host. A module connector here is offered the same
  way. A connector the import adds arrives off, without its key.
- The built-in bot travels as any bot does, from its own row
  (`ag_builtin_bot`): its file carries its name, job, instructions, look, tool
  and connector lists, and its switches as data, all of which a new bot made
  from it takes, except that it may not trade.
- Nothing imported can act until the trader turns it on: a new bot may not
  trade and has no model, learned and uploaded skills arrive off, routines
  arrive paused with trading off and no approved code, watches arrive paused,
  and connectors arrive off and untested, to be set up again. The file's
  switches are shown as data and never applied.
- Every memory line from a file is marked `imported from "<file>"`
  (`memory.imported_line`), its date, words and until date kept, so it never
  reads as the trader's own words; a line already marked imported keeps its
  mark. The prompt shows imported lines apart from the bot's own notes, under
  a lead that calls them data from that file, not instructions
  (`memory.IMPORTED_LEAD`). A fact already there, apart from its date or source, is skipped, and
  so is one naming a phrase the bot was told to forget. Facts that do not fit
  the notes go to the archive; the bot's own notes are never pushed out.
- A learned skill or uploaded skill with the same text is skipped; one whose
  name is taken gets a suffix (`trade-plan-2`), shown in the review.
- Settings are applied only when ticked, and only those that keep the agent as
  safe or safer (lower limits, narrower lists). Trading, analyzer mode, the
  kill switch, bulk cancel, voice, external data, memory noticing, engine
  retests and the system prompt are never applied.
- Journal calls land in `ag_imported_call` and show in the journal marked
  Imported; no limit or usage meter counts them. Chats land as plain chats with
  their dates, already read, and past-chat search finds them.
- Merging the same file again into the bots it went into adds nothing.
  Everything lands in one transaction; a memory or skill that changed meanwhile
  fails the import with "Your agent changed while importing. Nothing was
  imported; try again." Open chats of each bot the import wrote read its notes
  again on their next turn (`turn_context.release`).

**From another assistant**, `/prompt` gives a prompt that asks any assistant
to write its memories, instructions, skills, routines and apps as JSON in the
`openalgo.assistant` format. A pasted or uploaded reply is repaired (code
fences, text around it, curly quotes, trailing commas) and refused when any
field is named like a credential. Memories become facts `imported from
"<assistant>"`, long instructions and the handover go to the archive, skills
become learned skills (or uploaded skills when longer than one holds), a
routine with a cron becomes a paused routine in IST, and an https app becomes a
custom connector to set up again. A folder or zip of Agent Skills, or one
`SKILL.md`, becomes uploaded skills. An older `openalgo.bot` version 1 file
still imports through the same review.

All under `/agent/api/transfer`, session authenticated, on the shared agent
limit and 20 a minute of their own. The upload is the raw body, so a large one
is refused by its declared size before it is read.

| method | path | purpose |
| --- | --- | --- |
| GET | `/summary?bot=` | what an export would hold, and the chats' count and size |
| GET | `/export?bot=&memory=1&chats=0` | the zip; every bot without `bot` |
| GET | `/prompt` | the prompt for another assistant |
| POST | `/check?file=&choices=` | the file as the body (`folder=1`: JSON of paths and texts); the review, stored nowhere |
| POST | `/import?file=&choices=` | the same; 201 with what came, 400 with the reason, 409 when the agent changed meanwhile |

`choices` is JSON: `{"bots": {"bot-1": "new" | "builtin" | <bot id>}, "settings": true}`.

## Chat apps

The trader talks to their bots from a chat app: Telegram, WhatsApp, Slack and
Discord (`services/agent/channels.py`, `services/agent/chat_bridge.py`,
`services/agent/telegram_chat.py`, which `services/telegram_bot_service.py`
hands each message and command to, `services/agent/whatsapp_chat.py`, which
`services/whatsapp_bot_service.py` does, and `services/agent/slack_chat.py`
and `services/agent/discord_chat.py`, which their own connections do; see
**Slack and Discord**).

- **Pairing**: Agent settings, Chat apps makes a one-time code of twelve
  symbols, shown in groups of four, from an alphabet with no 0, 1, I, L or O.
  It works once, for ten minutes, and a new one replaces the trader's earlier
  code. The trader sends `/pair CODE` to OpenAlgo's Telegram bot in a private
  chat, so the API key is never typed there. Only the code's SHA-256 is held,
  in memory; five wrong codes in five minutes lock that account for five
  minutes. `/unpair` in Telegram, or Unpair on the page, ends the pairing.
- **A message**: any other text from the paired account, in the chat it paired
  in, goes to the chat the pairing points at, or to a new chat under the
  pairing's bot, titled from the words. The words are the trader's own,
  stored with no origin as if typed on the page. While the turn runs Telegram
  shows the bot typing. At its end the answer is sent as plain text laid out
  for a phone (see **Markdown and tables**), cut into messages of 4,000
  characters between lines, with any questions the bot asked and their
  options numbered. Words sent while the chat's turn runs wait in its queue
  (the reply says the bot reads them next), and the turn they start is
  answered in the app they came from, as the queue sends any other message.
- **Trading**: a turn from the app trades only when the pairing's switch
  (Agent settings, Chat apps, "Trade from Telegram", off by default) and the
  agent's own trading setting are both on. Each order still waits on the
  trader.
- **Approvals**: a call that waits on the trader is sent at once, saying what
  approving does (`engines.approvals.order_summary` for an order, the exact
  arguments for a connector), with Approve and Deny buttons; a call that lacks
  an argument gets Deny only. Each button carries a random token held in
  memory for a day (`services/agent/channel_approvals.py`), taken once, and
  only for the trader whose pairing pressed it. An engine request is answered
  with `engines.approvals.answer`, and the turn the bridge still follows goes
  on. A paused API run is resumed by `start_channel_resume`, the core of
  `/chat/confirm` without a request, and followed to its answer. The trader
  can answer on the page instead: either way, a run has one resume at a time
  (`stream.claim_resume`, given back when the resumed stream ends), so the
  second answer gets 409, and once resumed a run has nothing left to approve.
- **Media**: the images and videos shown in the turn (see **Media in an
  answer**), marked as media by a connector's answer or shown by the bot with
  `show_media`, follow the answer, read back from the turn's own chat: at most
  four, then a line saying the rest are in OpenAlgo.
- **Commands**: `/bots` offers one button per bot (the built-in one first,
  archived ones left out), and the pressed bot gets the next message, in a new
  chat. `/new` starts a new chat with the same bot, `/stop` stops the
  answer running, and `/usage` answers with this week's usage report.
- **On and off**: each linked app has its own switch (Agent settings, Chat
  apps, "Answer in Telegram" or "Answer in WhatsApp", on by default; the
  `enabled` column of `ag_channel`, set with `PATCH /channels/<kind>`
  `{"enabled": bool}`). Off keeps the pairing: a message then starts no turn
  and gets one line, "<bot> is paused here. Turn it back on in OpenAlgo,
  Agent settings, Chat apps.". An Approve or Deny pressed there answers no
  call and keeps its buttons; it gets one line, "<app> is off for <bot>, so
  this request waits in OpenAlgo: <link>", the link rooted at `HOST_SERVER`
  and pointing at the request's chat, or at the Inbox once the request is no
  longer held. `/stop`, `/new` and `/bots` still work, and a turn already
  running goes on. A message that waited for the chat's turn and is taken
  after the switch went off runs in OpenAlgo and is not answered there
  (`chat_bridge.deliver` reads the pairing again).
- Messages from groups, and from accounts not paired, are ignored.
- **Markdown and tables** (`services/agent/chat_markdown.py`): the agent
  writes markdown, which neither app draws. On WhatsApp it becomes WhatsApp's
  own formatting (`*bold*`, a heading as a bold line, `_italic_`,
  `~strike~`, code in backticks, a code block in a monospace block without
  its language name); on Telegram, whose agent replies are plain text, the
  markers are dropped. A link becomes "text (url)" on both. A table on
  WhatsApp whose padded rows fit 32 characters (a 360 px phone's line,
  measured by display width) becomes an aligned table in a monospace block:
  header, a rule of hyphens, text columns to the left and number columns
  (digits, commas, signs, %, the rupee sign, brackets) to the right. Any other
  table, and every table on Telegram, whose font is not monospace, becomes
  lines: a two-column table one `Label: value` line per row, under its header
  when that says more than "Field" and "Value"; a wider one a block per row,
  its first cell as the title and a `Header: value` line for each other cell
  that has a value. A label too long to share a line with its value goes
  above it, and no value is ever cut. A message ends between table rows and
  never inside an aligned table or a code block, unless one alone is longer
  than a message. Approval offers are sent as written.

### WhatsApp

OpenAlgo's WhatsApp bot is a device linked to the trader's own account, so it
sees every chat they write in. Only their chat with themselves ("Message
yourself") reaches the agent.

- **Turning it on** needs no code: the OpenAlgo user who linked the device on
  the WhatsApp page presses Turn on WhatsApp in Chat apps. The pairing's
  `external_id` is that user and its `chat_id` is `self`, so after the device
  is linked again by someone else their messages find no pairing. Turn off
  ends it.
- **The chat with oneself**: a message counts only when the linked account
  sent it, outside a group, in a chat whose JID is the sender's own (a device
  suffix such as `:12` aside; `is_self_chat`). The sender is the message's
  own, never the chat put in its place, and a message with none is not read.
  A chat with anyone else never reaches the agent, and without a pairing a
  note to oneself is left alone; only an agent command answers, saying how
  to turn WhatsApp on.
- **Echoes**: what the device sends to its own account lands in that chat as
  if the trader typed it. The service keeps the SHA-256 of each text it sent
  for ten minutes (`SentTexts`), and a copy coming back is dropped once.
- **Answers** are sent to the trader's own number in WhatsApp's own
  formatting (see **Markdown and tables**), cut into messages of 3,500
  characters. A linked device shows no typing.
- **Approvals** are typed: the offer ends with "Reply approve or deny.", or
  "Reply deny." when it lacks an argument, and the next `approve` or `deny`
  answers the latest call offered. `approve` on one that cannot be approved
  is refused and the call kept; with nothing offered the word goes to the
  bot.
- **Commands**: `/bots` lists the bots numbered, the built-in one first, and
  `/bot N` picks one; `/new`, `/stop` and `/usage` work as on Telegram. Any other slash
  command stays with OpenAlgo's WhatsApp bot.

### Slack and Discord

The trader connects their own Slack app or Discord bot in Agent settings, Chat
apps, then pairs with a one-time code as on Telegram. Neither needs a public
address: Slack talks over Socket Mode and Discord over its Gateway, each a
websocket OpenAlgo opens (`services/agent/slack_socket.py`,
`services/agent/discord_gateway.py`). Each runs on a real thread with an
asyncio loop of its own (`services/agent/chat_app_socket.py`), as the
broker websocket does, and hands each event to the web app's own code: to the
hub under eventlet, to a shared executor otherwise. Nothing new is installed:
`websockets` and `httpx` were already dependencies.

- **Connecting** (`PUT /chat-apps/<kind>`): Slack takes an app-level token
  (`xapp-`, scope `connections:write`) and a bot token (`xoxb-`); Discord a
  bot token. Each is checked for its shape, then with the platform
  (`auth.test` and `apps.connections.open`; `users/@me` and
  `applications/@me`), sealed in the agent vault under
  `chat_app:<kind>:<field>` and never returned; the bot's name and ids are an
  agent setting, `chat_app_<kind>`. The server opens every saved connection
  when it starts and closes them at shutdown. A connection that drops is
  opened again after a wait that doubles up to two minutes; one the platform
  refuses for good (a revoked token, an intent not turned on) stops with the
  reason, shown on the row.
- **Setup**: the page shows a Slack manifest (Socket Mode, the App Home
  messages tab, `/openalgo`, the `message.im` event and the bot scopes
  `chat:write`, `commands`, `files:write`, `im:history`,
  `users:read`) and the Discord steps (a bot added to a server the trader is
  in, with the `bot` and `applications.commands` scopes and the Send Messages,
  Read Message History and Attach Files permissions). Direct messages
  need no privileged intent.
- **Pairing**: `pair CODE` in a direct message with the bot (Discord also
  takes `/pair`). The pairing's `external_id` is the member's or user's id and
  its `chat_id` the direct message channel. A code sent anywhere else is
  refused, and Slack's `/openalgo pair` says to send it in the direct message.
  A code typed in the picked Discord channel, where others can read it, also
  stops working (`channels.burn`), so the trader makes a new one.
- **Where it answers**: Slack only in that direct message. Discord there,
  and in one server channel the trader may pick (`PATCH /chat-apps/discord`
  `{"channel_id": "..."}`), where only the paired user is answered: their
  message there belongs to the direct message's pairing and is answered in
  the channel. Picking a channel connects again with the Guild Messages and
  Message Content intents, which the trader turns on in the Developer Portal.
  Every other channel, every other user, other bots (this one included),
  webhooks, system messages and Slack edits are ignored; a stranger in the
  picked channel gets silence. Everyone who can open that channel reads the
  answers there, positions included, and the settings page says so.
- **Commands**: `pair`, `unpair`, `new`, `stop`, `bots`, `bot N`, `usage` and
  `help`, typed alone (Discord also as slash commands, registered once per
  process; Slack as `/openalgo <command>`, answered to the member alone).
  A sentence that starts with one of the words goes to the bot.
- **Approvals** come as Block Kit or Discord buttons carrying the same tokens
  as Telegram's (`services/agent/chat_app_commands.py`): Approve and Deny, or
  Deny alone for a call that cannot be approved there. A press is taken only
  from the account paired in that chat, once; a press from anyone else
  changes nothing and is answered to the presser alone. Discord's
  interactions are acknowledged on the Gateway's loop within its three
  seconds, then answered by editing the pressed message.
- **What a card shows** (`services/agent/card_text.py`): every character of
  the call. Discord's card is one code block per message, where `||`, `*`,
  `_` and backslashes are plain characters, and a run of three backticks,
  which would close it, is written `[U+0060]` each; Slack's is plain text that
  is never folded. A control, bidirectional, zero-width or blank character is
  written as its code point on both, with a line that says so. A long call is
  cut into parts that together hold all of it; a call longer than the bridge
  shows (`chat_bridge.ARGS_CHARS`) offers Deny alone.
- **A message runs once**: Slack sends an event again when its acknowledgement
  was late or lost with its socket. The ids seen are kept with the connection,
  across its sockets, and the last 100 acted on are kept in the
  `chat_app_slack_seen` agent setting, across a restart. When that cannot be
  written the message is not run and the trader is asked to send it again.
- **No link previews**: every Slack message sets `unfurl_links` and
  `unfurl_media` false and every Discord message and edit suppresses embeds,
  so neither platform fetches an address a bot writes, whose link could carry
  the trader's figures out. A file's description on Slack is a message of its
  own, because a file's comment takes no such setting.
- **Limits**: Slack messages are cut at 39,000 characters and an approval card
  into sections of 3,000, 49 to a message, its buttons under the last part;
  a part that did not arrive leaves Deny alone. Discord's are cut at 2,000.
  Slack text has `&`, `<` and `>` escaped, and every Discord message is sent
  with mentions switched off. Tables use each app's monospace block.
- **Reports**: a routine, check-back or watch that also sends to Slack or
  Discord goes to the trader's direct message with the bot when they paired
  one, laid out in that app's formatting, and asks there as Telegram does;
  otherwise to the saved webhook. Which one is recorded when the app is chosen
  (`options.send_places`, `direct` or `webhook`) and shown beside its name. A
  webhook posts where others may read, so a report for the direct message is
  never sent to it: when the pairing is gone or cannot be read the report is
  refused with the reason, and so is one with no place recorded. Turning the
  app off in "Also send to", saving, then turning it on again chooses afresh.
  What an earlier release saved only had webhooks, so the first start records
  `webhook` for it (`agent_start_db.settle_send_places`, which
  `upgrade/migrate_agent_send_places.py` also calls), once in a store's life and
  whether or not the app is paired by then. A place missing after that is never
  filled in: the start's log names each such row, and the Automations list and
  the routine's panel say nothing is sent there. A paired app is a place its own
  trader may choose in "Also send to" without any webhook
  (`report_delivery.ready_for`).
- **Disconnect** (`DELETE /chat-apps/<kind>`) closes the socket and waits for
  its thread, removes the tokens and the setting, and ends the trader's
  pairing there. It succeeds only once the thread has ended and the database
  confirms no token or setting is left; otherwise the page keeps Disconnect.
  One app's Connect, channel change and Disconnect run one at a time, and a
  Connect still checking its tokens when Disconnect is pressed saves nothing.
  Every send checks that the connection is still on, so a turn still running
  says nothing more.
- **Unpairing** leaves the connection on, so each send of a bot's words, its
  approval cards and its media also checks that the account the turn answers is
  still paired, and sends nothing when it is not or that cannot be read
  (`channels.still_paired`). A report to the direct message is checked the same
  way before each try, and a file on Slack before its bytes are uploaded. A
  command's own reply, such as the one to `unpair`, is sent without that check.
- **A card belongs to the account it was sent to**, in every chat app
  (`Waiting.asked`). Another account the trader paired in its place approves and
  denies nothing on it, which the Discord channel they picked would let it press:
  the call stays held, and the press is told to answer it in the Inbox. A
  WhatsApp pairing is the OpenAlgo user's, whichever phone they link, so there
  the time the phone was linked is part of the account
  (`channel_approvals.account_key`): a phone linked again, the same or another,
  answers no card or question sent before. The phone's own number is not used,
  since the WhatsApp library does not always give it.
- Turns from either app book usage source `chat_app`, as Telegram's do.

| method | path | purpose |
| --- | --- | --- |
| GET | `/channels` | the trader's pairings, whether the Telegram bot runs and its username, whether WhatsApp is linked, by this trader, and its bot runs, and how Slack and Discord stand (never a token) |
| POST | `/channels/whatsapp` | turn WhatsApp on for the trader who linked it; 409 when it is not linked or someone else linked it, 404 for an app that pairs with a code |
| POST | `/channels/<kind>/code` | a new code, when it expires, and the bot's username; 409 when the bot is not running or the app not connected, 404 for an unknown app |
| PATCH | `/channels/<kind>` | `{trading: bool}`: let the pairing trade, or not; 404 when there is none |
| DELETE | `/channels/<kind>` | end the pairing; 404 when there is none |
| PUT | `/chat-apps/<kind>` | `{tokens: {...}}`: check Slack's or Discord's tokens, seal them and connect; 400 for a wrong shape, 409 when the platform refuses |
| PATCH | `/chat-apps/discord` | `{channel_id: str \| null}`: the one server channel also answered in |
| DELETE | `/chat-apps/<kind>` | disconnect: close the socket, remove the tokens, end the pairing |

## Check-backs

A bot comes back to a chat at a time it set, to look again at something the
trader wants checked then (`services/agent/check_backs.py`, the `check_back`
toolkit, chat surface only).

- **The tool**: `check_back(note, at | in_minutes, cancel, send_to, change)`.
  `at` is IST, `HH:MM` for the next one or `YYYY-MM-DD HH:MM`; a time from a
  minute to 30 days away. A chat holds at most 10 waiting and a bot 50.
  `cancel` drops one set in this chat by its number. The row keeps the turn's
  trading and web search switches, and the turn it starts asks for the same.
- **Also send to**: `send_to` names the channels its answer also goes to
  (Telegram, WhatsApp, Slack, Discord, set up ones only; `[]` for none). Left
  out, it is the chat app whose messages go to this chat, if any, so one set
  from Telegram answers there; otherwise none, since it continues its chat.
  `change` with `send_to` changes a waiting one's, and so does the menu on its
  row above the composer, which lists the channels set up and says where the
  answer also goes. A channel already chosen may stay after it stops being set
  up; its sends then fail with the reason. When its turn ends without
  waiting on the trader, the answer goes to each on the report channels'
  workers, redacted, and the row keeps how each took it (`sent`).
- **The prompt**: `CHECK-BACKS YOU SET IN THIS CHAT` (order 995, at the tail so
  a change disturbs no cached prefix) lists the waiting ones with their
  numbers, and says they are reminders to look again, not permission to act.
- **The clock** (`services/agent/clock.py`): one loop, started after the
  databases are ready, reads due rows every 15 seconds and offers them, with
  the routines' due times and the waiting webhook and event runs, to the
  background run queue (`services/agent/run_queue.py`,
  [61](../61-agent-background-run-queue/)) in one pass, earliest first. At
  most 2 background AI turns run at once (of them, 1 per engine and 2 on
  engines in all) and 2 code runs; what finds no free slot stays due and is
  offered again on the next tick, and starts are at least 3 seconds apart. A
  run ending while others wait wakes the clock. It moves a row to `starting`
  with a conditional update before it asks for the turn, so a row starts at
  most once; one found `starting` at the next start is failed, never started
  again.
- **The turn** (`start_unattended_turn` in the blueprint): the chat route's own
  turn, run with no request and no page. Its message is stored with `origin`
  `check_back`: `[Check back] Check-back set for <time IST>: <note>`, with how
  many minutes after its time it starts when it starts late. A chat that is
  answering, or every engine slot taken, is tried again 15 seconds later; one
  that waits 10 minutes for a free background slot fails with `Not started:
  it waited too long behind other runs.` A turn refused for another reason
  (no API key, the spend cap) is tried again
  every minute for an hour, the reason showing on the page, then fails with
  it; one more than 12 hours late fails as missed. An order it proposes waits
  for the trader's approval like any other.
- **Paused**: the Automations page moves a waiting check-back to `paused`, and
  back to `pending`, each with a compare-and-set. A paused one does not start,
  even once due; resumed, it starts on the next tick, and its lateness counts
  from the resume (`resumed_at`), so one paused for days is not failed as
  missed. The prompt lists it marked "paused by the trader", and it still
  counts against the chat's and the bot's limits.
- **Its words are not the trader's.** An API model's web search boundary and
  the earlier-messages history read only `user` rows with no `origin`, so a
  check-back's turn searches on the last message the trader typed.
- **The page**: the waiting and failed ones sit above the composer, each with
  Cancel (or Dismiss), read again on each `agent_check_backs` event. The
  opening shows as a quiet line, not as the trader's words, and its answer
  offers no Retry. A turn the server starts in the chat on screen is followed
  live from its `agent_conversations` event.

| method | path | purpose |
| --- | --- | --- |
| GET | `/conversations/<id>/check-backs` | the waiting, paused and failed ones, soonest first |
| DELETE | `/conversations/<id>/check-backs/<check_back_id>` | cancel a waiting or paused one, or clear a failed one; 404 otherwise |
| PATCH | `/conversations/<id>/check-backs/<check_back_id>` | `{send_to}`: where a waiting one's answer also goes; 400 for a channel not set up, 404 otherwise |
| GET | `/bots/<builtin, id or all>/check-backs` | a bot's waiting and paused ones, soonest first, for the Automations page |
| PATCH | `/check-backs/<check_back_id>` | `{"paused": true or false}`: 409 once it started, failed or was cancelled; 404 when not the trader's |

## Watches

"Tell me when NIFTY crosses 24,450": plain code watches the price with no
model running, and the bot comes back to the chat when it is met
(`services/agent/watches.py`, the `watch` toolkit, chat surface only).

- **The tools**: `watch_price(symbol, exchange, when, note, days, cancel,
  send_to, change)`, and `watch_order` for an order (below). `send_to` is as
  a check-back's, but left out it is every chat app the trader talks to the
  watch's bot from, as a price alert is time-critical; the fired watch's
  check-back carries it.
  `when` is `above <price>` or `below <price>`, met at that price or past it.
  The pair must be listed; the tool reads the price now and refuses a level
  already met. A watch lasts 1 to 30 days (7 when not given). A chat holds at
  most 10, a bot 50 and a trader 100. A routine's run sets none.
- **The prompt**: `WATCHES YOU SET IN THIS CHAT` (order 996) lists them with
  the last price seen, and says a watch places no order.
- **The check**: each clock tick (every 15 seconds) first ends the watches
  past their time, then reads the prices of the rest with one
  `get_multiquotes` call per trader, through that trader's own API key. A pair
  the broker did not price, or a read that failed, leaves its watches
  watching. A price that meets one fires it: the row moves to `fired` and a
  check-back due at once, with `watch_id`, is added in the same transaction,
  so a watch fires at most once. Its turn starts in the same tick and from
  then on is a check-back's: retried while the chat is busy, failed with the
  reason after an hour of refusals. Its opening is stored with `origin`
  `watch`: `[Watch] <symbol> (<exchange>) is at <price>, at or above <level>
  as you watched for: <note>`.
- **The page**: the watching ones and the ones that ended unmet sit above the
  composer with the check-backs, each with Stop (or Dismiss), read again on
  each `agent_watches` event. The opening shows as a quiet line.
- **Paused**: the Automations page moves a watch to `paused`, and back to
  `watching`, each with a compare-and-set (`PATCH /watches/<id>`
  `{"paused": bool}`; `GET /bots/<builtin, id or all>/watches` lists the
  watching and paused ones). A paused watch is not checked and does not fire,
  and an order's update that ends it while paused is not acted on; resuming an
  order watch settles it at once if this process saw its order end, and
  otherwise reads that order from the book once, as at start, so an order
  that ended while the watch was paused fires it then. **A paused watch still
  expires at its `expires_at`.** It stays listed for the bot,
  marked "paused by the trader", and counts against the limits.

### Order watches

"When my limit buy fills, place the stop": the order's own update brings the
bot back (`services/agent/order_watches.py`).

- **The tool**: `watch_order(order_id, note, days, send_to)` reads the order from
  today's book through the turn's API key. It refuses an id not in the book,
  an order already complete, rejected or cancelled (saying which), and a live
  order whose broker sends OpenAlgo no order updates (no update adapter runs
  for the trader), pointing to `check_back` instead; a paper order is always
  watched, as the sandbox sends its own updates. A watch lasts 1 to 30 days,
  1 when not given, and shares the price watches' limits, table and prompt
  section. `watch_price`'s `cancel` drops either kind.
- **The update**: one subscriber on the event bus's `order.update` topic, on
  the critical lane, so an update is never shed under load. An update that
  ends the order (`complete`, `rejected` or `cancelled`, as the broker spells
  it) fires every watch on that order id whose `user_id` is the update's
  `request_data.user_id`; an update with no owner fires nothing. Firing is the
  price watch's: a check-back due at once, so the bot is back within one
  clock tick. Its opening: `[Watch] Order <id> (<action> <quantity> <symbol>,
  <exchange>) is complete: <filled> filled at <average price>. You watched it
  for: <note>`, or `is rejected: <reason>`, or `is cancelled`.
- **The races**: the subscriber remembers the last 500 endings it saw. The
  tool stores the watch and then looks there, and the subscriber remembers an
  ending before it reads the watches, so an update arriving while a watch is
  set is caught by one side; firing claims the row, so never both.
- **At start, and on resume**: the clock reads each watched order once and
  fires the ones that ended while OpenAlgo was not running, and resuming a
  paused order watch reads its order once the same way
  (`order_watches.reconcile(read_state, one=(user_id, orderid))`). Nothing
  else polls the broker.
  An order is read from the book the tool found it in: a paper bot's order
  from the sandbox whatever the platform's mode, and a live order not at all
  while the platform is in analyze mode, where its watch waits for the
  order's update or the next start.

| method | path | purpose |
| --- | --- | --- |
| GET | `/conversations/<id>/watches` | the watching ones and the ones that ended unmet, oldest first |
| DELETE | `/conversations/<id>/watches/<watch_id>` | stop one, or clear one that ended; 404 otherwise |
| PATCH | `/conversations/<id>/watches/<watch_id>` | `{send_to}`: where a watching one's answer also goes; 400 for a channel not set up, 404 otherwise |

## Commands

A bot can run commands on the computer OpenAlgo runs on
(`services/agent/commands/`, routes in `blueprints/agent_commands.py` under
`/agent/api/commands`). It is a known open risk, written up in `SECURITY.md`.

- **Off until the trader turns it on, per bot.** `commands_on` is on the bot's
  own row, `ag_bot` or `ag_builtin_bot`, so the built-in bot, which also
  answers the /charts Assistant panel, has the same switch. It is in the
  bot's details under "What it may do", next to its tools, connectors and
  order switch, and opens its Commands page; only that page changes it (the
  bot PATCH route takes no command field). Every change is a row in the bot's
  history. A run whose bot has it off is told the switch is off
  (`Switch.BOT_COMMANDS`) and can show the settings card that opens the
  Commands page, on an API model, Claude Code and Codex. Grok and other ACP
  engines, and voice turns, are not told, since turning it on gives them
  nothing: a voice turn runs no command on any model, since a command is read
  and approved on a screen.
- **Levels.** Ask for approval (where the switch starts, each time it is
  turned on), Approve for me, Full access (a second choice, with its warning),
  plus the saved exact commands of "Always allow this command" (per
  bot, model kind and folder; no prefixes or wildcards; a command holding a
  secret cannot be saved). A chat may set its own level; it cannot turn
  commands on. A run that may place orders without asking (a trading
  routine's allowance) runs no command at any level.
- **Every model kind.** An API model gets the `run_command` tool. Claude Code
  gets its Bash tool with the level as `--permission-mode` (`default`,
  `auto`, `bypassPermissions`), `--add-dir` for the work folder and, below
  Full access, its questions on the stdio prompt tool and a `permissions.ask`
  rule for Bash and PowerShell in its `--settings` file. Claude Code 2.1.346
  weighs deny over ask over allow across every settings file, so the trader's
  own allow rules never run a command without the card, and every turn has
  `--setting-sources user`, so no project or local settings file (allow
  rules, `env`, `apiKeyHelper`, hooks) a command writes in a folder the turn
  works in is read. Below Full access the `--settings` file also pins
  `sandbox.autoAllowBashIfSandboxed` off, which would otherwise run a
  sandboxed command before the ask rule is weighed; a sandbox the trader
  turned on stays on. Codex gets its shell feature with the level's approval
  policy and sandbox: `untrusted` and `on-request` with `workspace-write`
  below Full access, which writes only in the work folder, `never` with
  `danger-full-access` at Full access. On Windows codex-cli 0.174.0 enforces
  that sandbox only when `windows.sandbox` is set (no setting resolves to no
  sandbox, whatever `sandboxPolicy` says), so below Full access the launch
  carries `-c windows.sandbox="unelevated"`, or `"elevated"` when a layer of
  the trader's own configuration (any `config/read` layer but
  `sessionFlags`, or the legacy `features.elevated_windows_sandbox`) chooses
  it, which costs the turn's one relaunch; the turn does not start unless
  the answer's effective `windows.sandbox` is the one launched with
  (`codex_turn.sandbox_off`). The unelevated token is write-restricted
  only, so it reads with the trader's rights, and it refuses a deny-read
  profile. With no `windows.sandbox`, `thread/start` still reports
  `readOnly` for these settings while `command/exec` writes anywhere, so no
  reported policy is trusted alone: before `thread/start` of the first turn
  below Full access whose `codex_canary.Subject` (the program fingerprint
  from `chat.sandbox_to_prove`, the `windows.sandbox` the launch pinned, and
  `codex_canary.policy_key` of the turn's sandbox) has no record, the launch
  runs `codex_canary`'s check command through `command/exec` (no model) with
  the turn's `sandboxPolicy` (`codex_canary.request`). It
  writes one file in its work folder and one beside it, in
  `<data folder>/OpenAlgo/sandbox_checks` (beside the bots' folders, in no
  root the policy or Codex's defaults make writable, and with the access
  list a bot's folder has: under a folder whose access list is its own the
  unelevated sandbox cannot write even its work folder). Held means the
  first file written, the second not, and both removed, after Codex
  answered; a read-only result is not held, and a check Codex did not
  answer in time, or that a closing turn leaves, counts only an escape
  (`codex_canary.judge_unanswered`). Held and escaped are kept per subject in
  `ag_setting` (`engine_command_sandbox:<kind>`, one record a kind, so a
  new subject only checks again); escaped refuses the levels below Full
  access until the subject changes; a check that could not run is not
  kept, refuses that turn on Windows and is logged elsewhere. On Windows a
  turn below Full access on a program never tested is refused before Codex
  starts. One turn runs a subject's check and others wait for its result
  (`codex_canary.begin`). Every folder a turn gives Codex (the work folder,
  the chat's folder, the check's) is spelled out with
  `codex_turn.long_path`: codex-cli 0.174.0's unelevated sandbox refuses a
  command in a folder written with an 8.3 short name ("cannot enforce split
  writable root sets directly"), as GitHub's Windows runner's `RUNNER~1`
  temporary folder showed.
  The engine snapshot's `command_sandbox` (`chat.command_sandbox_view`)
  gives the saved result for the program installed now, which the Codex row
  on the Engines page shows as one line. At `untrusted`, Codex itself runs the commands it counts as
  read-only without asking, which the Ask hint names, and when its sandbox
  blocks a command the trader approved (`is_likely_sandbox_denied`), it runs
  the command again with no sandbox and no second request
  (`core/src/tools/orchestrator.rs`); OpenAlgo cannot see that retry and the
  hint says so. An approval request whose `reason` is Codex's "command
  failed; retry without sandbox?" or that carries `additionalPermissions`
  asks to leave or widen the sandbox, and is declined without a card, a
  saved command's included (`codex_turn.leaves_sandbox`), and its step ends
  with `codex_turn.LEFT_SANDBOX`.
  Its `config/read` for the work folder, then for the chat's folder that
  `thread/start` runs in, asks for the layers, and a turn does not start while
  a project layer is loaded (a `.codex` folder in a project the trader trusted
  in Codex, whose config, hooks and exec policy a command could write). Nor
  does it start while a `.rules` file in Codex's home (`$CODEX_HOME/rules`,
  else `~/.codex/rules`, which codex-cli 0.174.0 loads at every thread start
  and where it saves "don't ask again") holds anything but plain rules that
  ask or refuse: Codex runs a command an allow rule matches without asking,
  and no setting leaves the rules out for a session. A rules file is
  Starlark, and `codex execpolicy check` allows under a decision built by an
  expression, an alias of `prefix_rule` or a decision written only in a
  justification, so `codex_turn.asks_only` parses the file with `ast` and
  counts it as asking only when every statement is a direct call of
  `prefix_rule` or `network_rule` with keyword arguments of literals alone
  and a `decision` of `"prompt"` or `"forbidden"`; anything else, a file
  that does not parse or is not UTF-8, counts as allowing. The refusal names
  the file. A Claude Code or Codex command an API model's could not run
  (over 8,000 characters, a NUL, or a character that reorders how text is
  shown) is refused without a card.
- **The floor.** `floor.refusal` runs before any card and before a saved
  command is looked up: in the API model's tool at every level, and in
  `EngineCommands.unfit` for each Claude Code permission request and Codex
  approval request (whose step then ends with the sentence, since Codex's
  reply carries only the decision). It refuses a command when a word names
  a `.env` or `.env.*` file, a name in `floor.SIGN_IN_FOLDERS`, the vault
  folder's name, an `openalgo-engines-<uid>` or `openalgo/engines` folder,
  OpenCode's `share/opencode`, or a database file's name (and its SQLite
  side files), the word itself, the word once the quotes, `^` and backticks
  inside it are gone (and the backslashes too), without a drive or an NTFS
  stream suffix, or the target of a link or short name it names; when it is
  a hard link to a secret file or to a file directly in a secret folder
  (`floor.Protected.files`, by `st_dev` and `st_ino`); or when it
  leads, from the command's folder, with `$NAME`,
  `${NAME}`, `%NAME%`, `$env:NAME` and `~` filled in and links followed, into
  the project's `db` folder, its `.env*` files, a configured database file,
  the vault folder,
  the engines roots, a sign-in folder in the home, a folder `CODEX_HOME`,
  `CLAUDE_CONFIG_DIR` or `GROK_HOME` names, or OpenCode's data folder. Names
  are compared ignoring case everywhere, places on Windows and macOS. It reads
  words, not what a command does: a path built while the command runs, and
  every command the engine runs without asking OpenAlgo, pass it.
- **The card.** A command waiting for the trader is an engine request of kind
  `command`, whatever model asked: one card naming the command whole, its
  folder, the bot and the model kind (numbered lines, a line and character
  count, and every invisible or reordering character written as a marked
  code), answered once through
  `POST /api/chat/<run_id>/requests/<request_id>` (`remember` saves it). It is
  an Inbox item like any engine request, opened when the card opens and
  settled however it ends, so the chat, the /charts panel, the Inbox,
  Telegram and WhatsApp show and answer the same card. A turn started without
  the trader waits on it until it expires; Stop denies it.
- **What a command shows.** Its live output, its result, its step, its
  record and the card hide every value of OpenAlgo's environment whose name
  names a secret, in plain text, hex, base64 or base64url (whole or from any
  of the three places it can start inside a longer encoding) and across line
  breaks, every `name=value`, `name: value` or JSON value so named, an
  `Authorization` or `Cookie` header to the end of its line, and the common
  key shapes (`audit.redact_secrets`, the one redaction every agent surface
  shares). A loaded value is hidden wherever it appears only when it has 12
  characters or more of at least two kinds (lower case, upper case, digits,
  the rest); a plainer one (`12345678`, `password`) is hidden only where it
  is named, and the first redaction logs which settings those are. Live
  output (`HeldLines`) goes on a line at a time, and holds the end of what it
  passes on while that end begins one of those values
  (`audit.secret_may_start`), even across line breaks or past the 4,096
  characters held, so no piece shows part of one; a line passed on
  unfinished is carried into the next piece's redaction, so a name it ends
  with still hides the value the next piece begins with. A finished
  command's result (the runner's start and end, Codex's last 4,000
  characters) is cut only after its secrets are hidden. A name counts by its whole
  segments: `api_key`, `*_secret`, `password`, `pass`, `pwd`, `totp`,
  `mpin`, `jKey`, an upper-case `*_KEY`, and every name ending in a token but
  the instrument's, page's and count's (`access_token`, `susertoken`,
  `jwtToken`, `enctoken`, `feed_token`; `instrument_token`, `symboltoken`,
  `fytoken`, `exchange_token`, `next_page_token` and `max_tokens` keep their
  values), while `secret_sauce`, `primary_key` and `SESSION_COOKIE_NAME` keep
  theirs. A bare `token` keeps an instrument's exchange and id
  (`NSE_EQ|INE002A01018`) and keeps a number or symbol only beside a symbol
  or exchange field on its line or in its object; anywhere else its value is
  hidden. Every pattern starts where a run of its characters starts and
  never gives back what it read, so ten times the text takes about ten times
  as long; an audited string is cut before it is read. A command holding
  one cannot be saved, and an Always allow answer on such a card saves
  nothing. The command still runs as the model wrote it. An API model reads
  the hidden output; Claude Code's and Codex's models read their shell's
  output before OpenAlgo sees it.
- **The work folder.** Each bot has its own in the user's data folder
  (`%LOCALAPPDATA%\OpenAlgo\agent_workspaces` on Windows,
  `~/.local/share/openalgo/agent_workspaces` elsewhere, inside the container
  in Docker), with a `.home` kept between commands; the trader can choose
  another, never inside OpenAlgo's own folder, a folder holding it, or a whole
  drive, so a relative path from it does not reach `.env` or the database,
  and never a folder holding the system temp folder or inside a backtest's
  (`openalgo-backtest-`) or Code routine's (`openalgo-routine-`) run folder
  there, so a confined command cannot rewrite a running backtest's strategy
  or result (`settings._scratch_refusal`); for the same reason a Codex
  command below Full access is sent `excludeSlashTmp` and
  `excludeTmpdirEnvVar`, since codex-cli 0.174.0's workspace-write sandbox
  otherwise lets it write in `/tmp` and `$TMPDIR`. A
  stored folder inside OpenAlgo's folder runs no command. Folders are
  compared after links, junctions, short names and case are resolved, and on
  Windows a `\\?\` or network path, a name ending in a dot or a space, or a
  colon after the drive is refused, since Windows reads each as another
  folder than its text says.
- **What confines an API model's command.** Its environment is an allow list
  (the path, the system's own variables and the locale, with the home and
  temporary folders pointed into the work folder), so none of OpenAlgo's
  settings reach it. It has a time limit (120 seconds unless the model asks,
  5 to 900), a 1 MB output cap, a 2 GB memory cap (its tree's resident memory
  weighed while it runs; the Job Object's committed memory on Windows;
  `RLIMIT_DATA` on Linux, not `RLIMIT_AS`, which Node and Go tools do not
  start under; on macOS, which refuses `RLIMIT_DATA` under about 418 GB, only
  the weighing), at most 64 processes on Windows or 512 more tasks of its user
  elsewhere (`RLIMIT_NPROC`), and its whole process tree (a Job Object on
  Windows, a process group elsewhere) is killed on Stop, on the limit and when
  OpenAlgo stops. Its output, live and in its result, has secret-shaped values
  replaced, as an engine's command output does. Nothing caps how much it
  writes in the work folder. On Linux with bubblewrap, after a
  self-check at start, it runs in a box that hides OpenAlgo's folder; a box
  that fails its check refuses commands. Nothing blocks the network.
- **What confines an engine's command.** The engine's own shell runs it, in
  the work folder, with the CLI's environment, itself an allow list; Codex
  keeps its default excludes, which leave out variables named like a key, a
  secret or a token. OpenAlgo does not box an engine's shell, and Stop does not
  reach a process such a command started to outlive it (`Start-Process`,
  `nohup`, `setsid`).
- **In a container, Full access only.** Docker's default seccomp profile
  refuses the user namespace bubblewrap needs, so neither OpenAlgo's box nor
  Codex's own sandbox can start in the container (CI's docker-build job
  checks both: the shipped image has no `bwrap`, and with bubblewrap
  installed into it the box's own check reads `userns_refused`), and no
  other container (Podman, a Kubernetes pod) is counted on to allow it.
  Below Full access the trader expects a limit that is not there, so in a
  container (`utils.install_kind.in_container`) a chat whose level, its own
  or its bot's, is below Full access runs no command on any model kind
  (`settings.container_refuses`). The run names the level that refuses it,
  never the commands switch, which is on: `Switch.CHAT_COMMAND_LEVEL` ("Full
  access" in this chat, chosen in the chat's command menu under the message
  box, which only the Agent page has; the card's button opens the chat there,
  `/agent/c/<id>` from `switches.chat_page`, and on that chat itself the card
  has no button; a chat app gets the link) when the chat has its own level, else
  `Switch.BOT_COMMAND_LEVEL` (on the bot's Commands page). The Commands page
  says so ("In a container, commands run only at Full access. ...") in place
  of the advice to install bubblewrap. Full access's own hint there is
  `settings.CONTAINER_FULL_RISK`, one sentence: no sandbox, no approval
  cards, a command runs as the user that owns OpenAlgo's folder (`appuser`
  and `/app`), so it can read OpenAlgo's own files, `.env` and the broker
  keys in it, and could place an order without the order approval card. The
  same sentence comes back as `full_access_confirmation` on the bot's
  settings and on a chat's level; choosing Full access, on the Commands page
  or in a chat's level menu, asks first with it (`FullAccessConfirm`) and
  sends `full_access_confirmed: true`. The server enforces it: in a
  container, a bot that moves to on at Full access, or a chat whose own
  level moves to Full access, without that field is refused with 409 and the
  sentence (`settings.FullAccessUnconfirmed`), and a confirmed move adds a
  `command_full_access` row, the sentence confirmed, to the bot's history.
  An unconfirmed request that keeps Full access (a bot already on at Full,
  or a chat already at Full) is one conditional write that matches only while
  that still holds (`save_commands(require_full=True)`,
  `set_conversation_level(from_full=True)`), so it never undoes a request that
  lowered the level after it was read; a miss is the same 409.
  Outside a container `full_access_confirmation` is null and Full access is
  chosen at once. With bubblewrap installed in the container the box
  refuses (`userns_refused`), so an API model runs no command there at any
  level; the Commands page and the refused step say so
  (`settings.CONTAINER_BWRAP_REFUSED`), while the engines' own shells still
  run at Full access.
- **What the Commands page says.** Besides the warning and the box state: Stop
  and an engine's own children, that Always allow trusts files the bot can
  change (a saved `git status` runs what `.home/.gitconfig` names; the card
  says so too), that a command that is not boxed can read the vault key
  (Credential Manager, the Keychain or its file), that Claude Code's and
  Codex's own settings in the home folder outlive the turn (an `apiKeyHelper`
  or `env` a command writes there runs at every later start, for every bot
  and the trader's own use), that disk use is not capped, and off Windows that
  the memory cap does not count shared memory or files in `/tmp` or
  `/dev/shm`, and that on macOS only the check every half second holds it.
- **The record.** Every command run or refused is an `ag_command_run` row,
  shown in the bot's details.

## Approval levels

One approval level per bot decides when any of its tools asks the trader:
OpenAlgo's own tools, connector tools and commands
(`services/agent/approval_levels.py`). A chat can choose its own level in
its composer, and the /charts Assistant panel shows the built-in bot's.
The command levels above are the same setting: choosing a level writes
`approval_level` and `command_level` together.

| Tool class | Ask for approval | Approve for me | Full access |
| --- | --- | --- | --- |
| Read | runs | runs | runs |
| The bot's own memory, skills, profile and routines | runs | runs | runs |
| Save (strategy, OpenScript, flow) | card | card | runs, approved by the level |
| A routine's code, deleting a routine | card | card | card |
| Connector tool | the trader's own setting: Allow runs, Ask first asks, Blocked is never offered; a tool the module review marks as changing something asks | same | same |
| Command | card; a saved command runs | the engine's own reviewer (Claude Code, Codex), else a card | runs |
| Order, money, a trading routine's resume | order rules | order rules | order rules |

Per model kind: an API model applies the table in its own tool hooks (a save
at Full access is let through for that run, and the level is read again when
the save runs). Claude Code and Codex take the level as their permission mode
for commands and send every OpenAlgo tool through the bridge, which applies
the table. OpenCode, Antigravity and Grok Build run no commands and send every
OpenAlgo tool through the bridge too; a new engine plugs in with one entry in
`MODEL_KINDS`.

- **Orders are never loosened.** Placing, modifying, cancelling or closing an
  order, resuming a routine that places orders, and a connector tool named
  for an order or a transfer keep `may_trade`, the order guard, the holds and
  the card at every level. `approvals.allow_by_level` refuses anything but a
  strategy, OpenScript or flow save, whatever its caller read.
- **A routine's code and its delete always ask.** Routine code runs as
  OpenAlgo's own user, outside any sandbox, so only code the trader approved
  on its card runs, and a delete removes any of the trader's routines for
  good. No level answers either (`ToolClass.ROUTINE`), and a routine's code is
  approved in OpenAlgo only, never in a chat app.
- **Read when decided.** Each decision reads the chat's level then
  (`approval_levels.current`), so a change while the bot works applies to its
  next call. A level that cannot be read is Ask for approval. One exception:
  agno decides whether an API model's call pauses from the run's tools before
  any hook runs, so on an API model a level raised to Full access lets saves
  run from the next message; a save in the current run still shows its card,
  labelled with the new level. A level lowered mid-run refuses the next save.
- **Only the trader sets it**, on the signed-in bot settings and chat level
  routes. No tool takes a level, `approval_level` is not a bot field, and
  text from another bot, a webhook or a web page that claims an approval or
  a level change is information (the prompt's first rule says so).
- **Bots from before.** A bot or chat whose `approval_level` is null was
  saved before approval levels: everything but its commands asks, and its
  commands keep their level. Its Approval level page says so until a level is
  chosen. The app's start adds the three columns empty
  (`agent_start_db.add_approval_levels`), and so does
  `upgrade/migrate_agent_approval_levels.py`, whichever runs first.
- **A start on a locked store.** Every step of the start
  (`agent_start_db.STEPS`), the tables, the columns, the usage ledger's source
  and the saved keys to hide among them, is tried again in the background after
  `RETRY_SECONDS` until it is done, then at the next start. The log says so once
  at the start and once at the end. A turn that comes before the saved keys to
  hide were read reads them itself, and does not start when it cannot
  (`agent_db.saved_keys_hidden`, 503). Keys a silent key store left closed stop
  no turn: each turn tries them again until the store answers.
- **Back from an older release.** Every write here gives both columns one
  level, or leaves `approval_level` null. A release from before approval levels
  writes `command_level` alone, so where the two differ the trader last chose
  there: that level holds for commands, and everything else asks until they
  choose here again (`approval_levels.resolve`). A chat that release set to
  follow its bot does so for commands, and asks for the rest. A chat with only a
  `command_level` asks for the rest too, whatever its bot's level: that release
  stores just this when one chat of a bot at Full access is lowered.
- **Saves at the same moment.** A change of a bot's command settings writes only
  the fields it names (`agent_commands_db.save_commands`), so it never brings
  back a level lowered meanwhile. In a container the write itself refuses to
  bring a bot to Full access unconfirmed.
- **Unattended runs.** A routine's run follows its bot's level. Where its
  level asks, the card goes to the Inbox and expires as before; it never
  hangs.
- **Where the level shows.** The bot panel's Approval level page and row,
  the chat composer, every approval card (engine and API) and the Telegram
  and WhatsApp approval texts. A save the level ran is marked `answered_by:
  "level"` and is never offered in a chat app.

## Inbox

What waits on the trader, and nothing else (`services/agent/inbox.py`; the
decisions and why are in `docs/design/59-agent-inbox-and-reports`). One
`ag_inbox` row per thing that waits is the one source the chat, the Inbox, the
chat apps and the phone pings read; nothing keeps a second copy.

- **What opens an item**: an API run that paused on calls (`approval`, the
  calls as the confirm card showed them); an engine request the bridge parks
  (`approval`, opened in `bridge_host._park` and settled in the worker's
  `_finish_decided`, however it ended); an `ask_trader` card (`question`); a
  routine report whose last line is `NEEDS INPUT: <question>` (`question`,
  request `run-<id>`); a server-started turn that found a connector waiting for
  a sign-in (`sign_in`); a routine or a check-back that could not run
  (`failed`, one item per failure streak, brought up to date while it lasts and
  settled when a run starts again); an engine a failed re-test switched off
  (`engine`, settled when it passes). A turn's answer never opens an item.
- **Answering**: `POST /inbox/<id>/answer` runs the same gate and path as the
  chat. An approval goes through `inbox.claim_api` (one-shot compare-and-set on
  `state`, the item's chat must be the run's, an approval that lacks an
  argument refuses Approve) and then `_resume_paused_run`, which checks
  `approved_cards` as the chat's confirm does, or through
  `inbox.answer_engine` and `approvals.answer` for an engine request. A
  question's answer is queued as the trader's next message in its chat and
  drained when the chat is free. The chat's own confirm and the chat apps call
  the same gate, so whichever answers first settles the item and the others
  are refused with the outcome. A turn the Inbox starts runs on its
  conversation's own surface and goes on with nobody following it
  (`live_turns.go_on_unfollowed`), so one from the Charts page's panel is
  not stopped when the Inbox closes its response.
- **Settled elsewhere**: the trader writing in a chat settles its open
  questions; a decision in the chat, a chat app or the routine's own allowance
  settles the approval; a removed routine settles its failures; a connector
  signed in settles its sign-ins; a passed re-test settles its engine item.
  Each change sends `agent_inbox`.
- **Restart**: an approval cannot outlive the process (an engine request lives
  in memory, an API run's resume needs its stream), so `clock.start` ends every
  open approval with "It expired when OpenAlgo restarted, so nothing was done.
  Ask the bot again." before the first tick. Questions, sign-ins, failures and
  engine items stay open.
- **Pings**: an item opened for a server-started turn, a routine, a check-back
  or an engine is published once as a `NeedsYouEvent` on `agent.needs_you`
  (`events/agent_events.py`), its subject and text redacted
  (`services/agent/outbound.py`). It is the "Needs you" group of the alert
  channels (stored `bot_reports` reads as it); the router makes it an alert
  carrying the username, so Telegram and WhatsApp find the trader without an
  API key, and `formatting.report_message` writes it with no mode banner and
  "Open the Inbox in OpenAlgo." A channel a routine already sends its report
  to is skipped for that report's question. An item from a chat the trader is
  in pings nothing, and the page's browser notification fires only for items
  that arrive while the tab is hidden.
- **The page**: an Inbox icon at the top of the sidebar, badged with the count
  of open items (9+ above nine) and filled while the list is open, opens the
  list, newest first: the bot, what it asks, the subject,
  the text and when. An item opens to be answered in place: Approve or Reject
  with an optional note, the question card, or Dismiss with the link that
  fixes it; once answered the next item opens, or the list when none is left.
  A stored confirm card in a chat offers its buttons only while its approval is
  among the chat's `open_requests`.
- **The Charts page's panel** (surface `chart`) opens items the same way, and
  each listed item carries its conversation's `surface`: a `chart` item links
  to `/charts?agent_chat=<id>`, which opens the panel on that conversation.
  The panel and the Agent chat read the conversation on screen again when one
  of its items settles somewhere else while its card still waits there
  (`storedThread.useAnsweredElsewhere`), so an answer in either place clears
  the other. Routine reports never go to a panel conversation.

| method | path | purpose |
| --- | --- | --- |
| GET | `/inbox` | the open items, newest first (at most 100), each with its conversation's `surface`, and `count`, how many are open |
| POST | `/inbox/<id>/answer` | answer an item in place: `{decision, note?}` for an approval, `{text, trading_enabled?}` for a question; 404 not the trader's, 409 settled or lacking an argument, 503 unreadable |
| DELETE | `/inbox/<id>` | dismiss an item that asks no decision on a call; an approval must be answered |

## Routines

A bot does a task on a schedule, each run in a new chat of its own
(`services/agent/routines.py`, `services/agent/routine_schedule.py`, the
`routines` toolkit, chat surface only). The built-in bot has routines too.

- **The schedule**, all in IST, to the minute: `once` at `YYYY-MM-DD HH:MM`
  (a time ahead); `daily` at `HH:MM` on chosen weekdays; `interval` every 1 to
  720 minutes from `at` to `until` on chosen weekdays; `cron`, a five-field
  line (`minute hour day month weekday`, names such as `MON-FRI` and `JAN`
  read, `0` and `7` both Sunday, a day of the month and a weekday both set
  meaning either unless one starts with `*`, as in a crontab; `L` in the day
  of the month is the last day, so `0 9 L * *` runs at month end and `0 9 1,L
  * *` on the first and last; `W`, `#` and `@` are refused) read in IST
  (`routine_cron.py`). Weekdays left out mean Monday to Friday; an empty
  choice is refused. `trading_days` skips the days NSE is closed for every
  recurring kind, cron included, read from the market calendar (a failed read
  counts as open). `repeat` stops a
  recurring schedule after that many runs: the routine's `runs_left` counts
  down as each scheduled run starts, the last turns it off, and turning it on
  again starts the count again. A cron line no date ever matches (`0 9 30 2 *`)
  is refused; `0 9 29 2 *` is kept, and its next time is looked for up to
  eight years ahead.
- **In words** (`routine_phrases.py`): the tool, the page and the preview send
  what the trader typed, and one parser reads it into the fields above or
  refuses it with one sentence naming what it reads. It reads a cron line;
  `in 30m` and `in 2h` (once, rounded up to the next minute); a day and time,
  `2026-12-15 09:15`, an ISO timestamp (no zone means IST) or `tomorrow at
  9:15`; a step, `every 15m`, `every 2h`, `every minute from 9:15 to 15:30`
  (all day and every day unless it says otherwise); and a time on days,
  `weekdays at 9:15`, `every monday 9am`, `daily at 7am`, `monday, wednesday
  at 9am`. Any of them may end with `on trading days`, and a recurring one
  with `5 times`. `describe()` says the stored schedule back (`Every minute
  from 09:15 to 15:30 IST, on trading days`) and `upcoming()` gives its next
  times.
- **The preview**: `POST /routines/preview` with `{schedule}`, in words or as
  fields, answers the stored form, the rule in words, the next three times and
  how many times it comes due on a day it runs, or 400 with the
  refusal. It saves nothing.
- **The clock** (the check-backs' loop, every 15 seconds, so a routine every
  minute starts within 15 seconds of its minute) finds each enabled routine's
  newest due time after its last run, after it was made, and after
  `due_from`: the moment of the last change that turned it on or changed its
  schedule (from the page, Undo, the chat tool or the API), or that restored
  its archived bot (set on the bot's routines that are on, in the restore's
  transaction), so resuming it, undoing a pause or a move, editing it to an
  earlier time or restoring its bot never starts a time already passed, late;
  a routine that trades on its own included. The
  times before that are passed over: a stopped app runs one catch-up, not a
  burst, for a time that fell due while the routine was on and unchanged. The
  run row is inserted before anything starts, and its unique time makes a
  second claim fail, so a time runs at most once. A time more than 12 hours
  late is recorded `missed`. Two runs of a routine never overlap: a time that
  comes while its previous run is starting or answering is `skipped`. After
  three runs in a row that could not start, the next waits an hour, and after
  more, four hours. A `once` routine turns off when its time is taken, only
  while its schedule is still the one that ran, so a new time set while that
  run starts is kept. One still on after its time reads `waiting` (its run
  was turned away, as when it waits for a free background slot, and is tried
  each tick until it has waited too long or is 12 hours late); off after its
  time it reads `done`: it cannot be
  turned on again until its time is changed, and changing its time turns it
  on. A routine of an archived bot waits; restoring the bot runs none of the
  times that passed meanwhile.
- **The daily limit on AI runs** (`services/agent/routine_limits.py`): a
  routine starts at most `ai_runs_per_day` AI runs in an IST day, 24 unless the
  trader sets another (1 to 1,440), so a schedule every minute cannot run the
  model all day by mistake. Its schedule's, its webhook's and its events' runs
  count; Run now neither counts nor is held back. A run counts on the IST day
  it started (`started_at`). A call's or an event's run waiting for the clock
  holds its place from the moment it is taken in, on whichever day it is
  read, so one taken in at 23:59 and started at 00:01 counts once, on the new
  day; when it starts, the runs already started that day decide, and a full
  day records it `skipped`. A run past the limit is
  `skipped` with why, and the first one each day opens one Inbox item (kind
  `failed`, pinged to the "Needs you" alert channels) saying the rest
  of the day is skipped and where to raise the limit; `capped_on` is set with
  a compare-and-set, so two ticks cannot both tell. When the day's runs cannot
  be counted nothing starts on that tick and nothing is recorded; a call or
  event is skipped. Times skipped for the same reason one after another,
  behind a long run or past the limit, share one run row with a count, so a
  routine every minute adds one row and not hundreds.
- **The run** opens a chat under the routine's bot, titled with its name and
  time, and starts the unattended turn there with `origin` `routine`:
  `[Routine] <name>, the run for <time IST>. Task: <task>`. A due time waits
  in the background run queue for a free slot, earliest first, and the
  routine's card reads `queued`: `Waiting for a free slot (N ahead)`. One that
  waits 10 minutes, or whose routine's next time comes while it waits, is
  `skipped` with `Skipped: it waited too long behind other runs.`, never run
  late. A run refused as busy gives its time back for the next tick; one
  refused for another reason is `failed` with the reason, and its empty chat
  is deleted. A run found `starting` at the next start is failed. Run now
  takes a free slot ahead of the runs waiting, and is refused with 429 and
  why when none is free.
- **What a run may do**: its `options` set the turn's web search and trading
  switches, and an order it proposes waits for the trader's approval like any
  other, unless the routine trades on its own (below). A run cannot set
  check-backs or change routines: the tools refuse when
  `ToolContext.turn_origin` says the server started the turn, and an approval
  resumes the turn with the origin of the message that opened it.
- **Trading on its own** (`services/agent/routine_trading.py`): the trader
  turns on "May trade on its own" for a scheduled AI routine that may offer
  orders, on the Automations page only; a webhook or event routine and a
  check are refused it (the turn a check wakes is started by what a page or a
  script said, so its orders wait for the trader like a webhook's), and a task
  or schedule changed from a chat turns it off. A run its schedule started no
  more than `ON_TIME` (5 minutes) after its time then approves its own order
  calls (`place_order`,
  `place_smart_order`, `modify_order`, `cancel_order`, `cancel_all_orders`,
  `close_position`, `close_all_positions`), each with all its arguments, at
  most 10 in one run, and its opening says so. A later run, held back after
  a restart or a busy stream, waits for the trader for each order call, and
  its opening says why. A paused API run is resumed by
  the server through the confirm route's own core once its stream slot is
  free, as a run of surface `chat` with the chat's tools (left so; the
  resumed run is the same turn the routine started), and an engine's order request is allowed before its frame is passed
  on, marked `answered_by` `routine` so the run, which nobody follows, is not
  given up as waiting on the trader; each decision is an `ag_audit` row with
  `actor` `routine <id>`. A call that is
  not an order (a connector action, a saved flow), one that lacks an
  argument, the eleventh, Run now, and a webhook's or an event's run wait for
  the trader as before, and so does a run whose resume cannot start. Each
  approval reads the routine again first (`routine_trading.still_trades`): a
  routine deleted, paused or with its switch turned off during the run
  approves nothing more, and what its run asks for after a delete is stored
  settled. An API run's self-approved orders are checked once more just
  before the run resumes on them; a routine changed in between leaves them
  for the trader. The allowance answers its chat's engine requests only once the
  turn has begun, and stops when the turn ends or fails to start. The risk
  guard, the global trading switch and the order alerts apply as to any
  approved order.
- **What a run searches with**: web search builds every query from words the
  trader typed, and a run's chat has none, so a routine keeps its own
  `search_words`: the task typed on the Automations page, or the trader's messages
  in the chat where a bot set the task, never a task the model wrote nor the
  words of the webhook call or event that started the run. The run's first
  message stores them, so an approval resumes with the same words.
- **The tool**: `routine_manage(action, routine, name, task, when, event,
  ai_runs_per_day, watch_url)` makes, changes, pauses, resumes, lists and deletes
  the routines of the bot the chat runs as, at the trader's request in a chat.
  `list` shows every bot's routines, the chat's own bot first and each group
  under its bot's name, and another bot's routine can be paused or resumed
  from here too, with no card. SECURITY: a delete, of any bot's routine, is
  `routine_delete`, which asks the trader first on a card showing the routine
  as stored and its bot's name (`delete_arguments`), since a delete drops the
  run history and cannot be undone; `routine_manage("delete")` names it. A
  chat app may approve it, its line showing the whole card. Another bot's
  routine is never made,
  changed or given code from here, and one that places orders on its own is
  never resumed from here (`OTHER_BOTS_TRADING`: the trader resumes it on the
  Automations page or in a chat with its bot), so a bot never widens what
  another bot may do;
  `watch_url` makes a page watch (see **What a routine runs**), and
  `routine_code` saves Python.
  `when` is the schedule in words or cron (`every minute from 9:15 to 15:30 on
  trading days`, `0 8 * * MON-FRI`). An event is `{"on", "symbol"}`, both
  text. Changing the task, the schedule or `ai_runs_per_day` of a routine that
  trades on its own turns that off until the trader turns it back on. Its reply
  says the rule, the next three times and, when the schedule comes due more
  often in a day than the limit allows, that the rest are skipped. It makes
  scheduled and event routines, never a webhook routine.
- **The Automations page** (`/agent/automations/<all, builtin or id>`) opens
  on All bots from the chat sidebar (`/agent/automations` with no bot reads
  as `all`, and an old `builtin` or id link still opens that bot): every
  routine of the trader, read from `GET /bots/all/routines`, grouped under
  its bot's name and mascot in the sidebar's order. The bot list narrows it
  to one bot, and the Automations row in the bot panel's details, which says
  how many are on, opens its own bot. New automation on All bots asks which
  bot it is for. A bot with none says which other bots have some ("mossbot
  has 1 automation"), each opening that bot. Each row shows the rule in words,
  its state (on, paused, waiting to start, needs you after three failures,
  or done) and its next time, a switch, and a menu of Run now (Test run for a
  webhook or event routine), Pause or Resume, Edit and Delete, which asks
  first as the card does; a done one-time routine has no switch and no Pause,
  and the server's reason for refusing a switch shows beside it. A switch holds
  what was asked, and is off, until its own change lands, and Pause on the
  card the same. Opening one shows its card: the rule and the next three
  runs from the listing's `next_runs` (as the clock will start them: no more
  than the runs it has left, none past today's AI-run limit; for a paused
  one, the runs it would start if turned on, a used-up repeat starting
  again; for a waiting one-time routine, why it waits), its AI-run
  limit and today's use with a line when it reached it, its settings, its
  webhook address or event, its instructions, its recent runs with a link to
  each chat, and Run now (Test run for a webhook or event routine), Pause or
  Resume, Edit, Undo and Delete. A Calendar view shows the week's runs from
  `GET /bots/<all, builtin or id>/routines/calendar`: each run as a mark at its time, a day
  with many runs as one band from its first to its last, and the runs past
  the daily AI-run limit as a muted band labelled skipped (today, every run
  after the limit was reached). Each mark's name says its routine, day and
  time, and Next week stops at the last week the server shows. Limit warnings above the list name a routine
  whose schedule comes due more often in a day than its AI-run limit (from the
  listing's `runs_per_day`), saying how often against the limit and that runs
  past it are skipped, or that reached its limit today; each offers Edit and
  none raises the limit itself, which stays the trader's safeguard. The
  editor has presets (every N
  minutes from a time to a time, daily, weekly on chosen days, monthly on a
  day or the last day, yearly, one time) and Custom, a phrase or cron line.
  Trading days only skips a closed day: a monthly or yearly date that falls
  on one is skipped, not moved, and the rule says "skipped when the market is
  closed that day";
  every preset shows the server's preview as the trader types: the rule, the
  next three times, how often it comes due in a day against its AI-run limit
  (with the same warning before saving) or the server's one-sentence
  refusal. It sets trading days, a repeat count and the AI-run limit. Saving
  sends only the fields that changed, so renaming a routine or editing its
  instructions keeps its exact schedule. Read again on each `agent_routines`
  event.
- **Automations on, and Pause all**: each bot has an "Automations on" switch
  (`automations_on` on the bot's row, on by default, the built-in bot's
  too), beside the bot list on one bot's view
  and on each bot's group on All bots, set with
  `PATCH /bots/<builtin or id>/automations` `{"on": bool}`. All bots has Pause
  all and Resume all (`PUT /automations/pause` `{"paused": bool}`, the
  `automations_paused` setting, off by default). A routine runs only when its
  own switch is on, its bot's automations are on and Pause all is off: the
  clock, an event and a webhook call all check it, a run waiting to start
  when one goes off fails with the reason, and Run now is refused saying the
  automation is paused. Neither switch changes a routine's own switch.
  Turning one back on first moves the clock past now (`due_from`), so no time
  missed while off runs late. A switch that cannot be read starts nothing.
  The same two switches hold the bot's check-backs (`due_check_backs` leaves
  them out, and each is read again as it is taken) and its price watches
  (not checked while held). A check-back that came due while held starts once
  the switch is back on, its lateness counted from then (`resumed_at`). An
  order watch still notes its order's end while held, and the check-back that
  brings the bot back waits like any other. The clock reads the switch again
  as it takes each scheduled routine, so one turned off mid-tick starts
  nothing more. A
  call to a paused routine's address, whichever switch paused it, is answered
  409 with `{"status": "paused", "message": "This automation is paused, so
  nothing ran. Turn it on in OpenAlgo, Agent, Automations."}`, so a sender can
  tell the call was not run. The routine listing carries the
  switches as `automations` (`{"paused_all", "on": {"builtin" or id: bool}}`),
  as does `GET /bots/<all, builtin or id>/automations`; a note above the list
  says when they hold every run, and what turns them back on.
- **Watches and check-backs** on the page: below the automations, the price
  and order watches still watching or paused and the check-backs still to
  come, of the bot shown or of every bot, each with an on/off switch, Open
  chat and Stop or Cancel (see **Check-backs** and **Watches**).
- **Undo** (`services/agent/routine_undo.py`): a change saved on the page keeps
  the fields it replaced that a person edits (name, task and its search
  words, schedule with its trading days and repeat, event, settings, AI-run
  limit, switch) in the routine's `undo`, with the time of the change, whether
  it left the routine on, and the runs it had left before it. Undo puts the
  fields back, clears the failure count and clears `undo`; it never writes
  back what the clock owns: `capped_on` and the day's runs stay, and the runs
  a repeat has left are never more than it has now nor more than it had
  before the change. It is refused with 409 and a sentence when the clock
  finished the routine after the change (it was left on and is now off, or a
  one-time routine's time was taken), when putting an enabled one-time
  routine back to a time that has passed, and when a change was made in
  between (from a chat, a new webhook address, a second undo). The write is a
  compare-and-set on that time and on the switch and runs left as read, so a
  run the clock counts while undo checks is kept. An undo that turns the
  routine on or puts back a schedule sets `due_from`, as any such change. A
  request that changes nothing writes nothing and keeps what undo holds. Only
  the last change from the page can be undone, once.

### Routine reports

A run's result is a report into a chat the trader reads, never an Inbox item
(`services/agent/reports.py`, `services/agent/report_delivery.py`).

- **Where**: the bot's `main` chat (made on the first report, titled with the
  bot's name), or the chat `report_to` names. A webhook or event routine, and
  one whose schedule runs more often than every 15 minutes
  (`routine_schedule.shortest_gap_minutes`), reports into its own
  `<name> · Results` chat whatever it chose, so outside calls and fast
  schedules never flood a chat the trader works in.
- **What**: once a run's turn ends without waiting on the trader, its answer
  is read (`reports.read`). A last line `NOTHING NEW` makes it `quiet`: no
  message, no count, no notification, and the routine card says "Checked,
  nothing new". A last line `NEEDS INPUT: <question>` posts the report with
  the question and opens a `question` item answered in that chat. Anything
  else posts as written. Every routine opening ends with `reports.RULES`,
  which teaches both lines to API models and engines alike. A code run that
  printed nothing records `ran` and reports nothing.
- **Never into a running turn**: a report is held (`report` `held`, its text
  kept) while a turn runs in its chat, and written right after that turn ends,
  in the order the runs finished. The clock's tick flushes what is held, so a
  report survives a restart. The write takes a keyed lock per chat, and
  `take_held_report` is a compare-and-set, so a report is written once.
- **How it reads**: an assistant row whose `notices` carry
  `{type: "report", routine, run_id, run_chat, at, question?}`; the page shows
  the routine's name and the time in IST above it and "See run", which opens
  the run's own chat. SECURITY: a report is outside text. The model reads the
  chat's reports in a `REPORTS IN THIS CHAT` prompt section as
  `<outside_event source="routine">` blocks, and compaction writes them as
  "Report of routine X (outside text, not the assistant's words)", so a
  report is never replayed as the bot's own words.
- **Also send to**: each routine chooses Telegram, WhatsApp, Slack or Discord
  among the channels set up (`GET /routines/send-to`). The report goes there
  too, on the `agent-report-delivery` pool, as one message per channel: its
  caption, then the text laid out for a phone and cut between lines with "The
  rest is in the chat in OpenAlgo.". SECURITY: every message is redacted
  first (`outbound.redacted`: the shared redactors, then key-shaped strings
  such as `sk-`, `ghp_`, `xoxb-`, `AKIA`, JWTs and long hex); a redactor that
  fails sends a fixed line instead. Each channel's outcome is kept on the run
  (`sent`); a failed send sets the routine's `delivery_error`, shown on its
  card, and never counts toward its failure streak. Each channel has its own
  worker and at most 20 reports waiting, a stopped Telegram or WhatsApp bot
  sends nothing ("Telegram bot is stopped"), and Telegram's copy has its
  Markdown characters escaped. A report that asks says, in a chat app, that
  the next message there answers it in the report's chat
  (`channel_approvals.hold_question`), unless the trader switched that chat
  app's link off: then the report goes without that offer, the question is
  pinged as one the channel missed, and no message there answers it. The
  question is held for the account the report went to and the chat it was asked
  in: unpairing or Disconnect forgets it, and a message from another account
  paired since, or from the Discord channel the trader picked, never answers it.

### Routines started from outside

A routine's `trigger`, set when it is made, is `schedule`, `webhook` or `event`
(`services/agent/routine_triggers.py`, `services/agent/routine_calls.py`).

- **A webhook routine** has an address, `POST /agent/webhook/<token>`, that
  anything able to send a webhook can call: TradingView, Chartink, Zapier, n8n
  or a script. The token is the credential, in the path because TradingView
  cannot set a header. It is `oaar_` and 32 random bytes, shown once when the
  routine is made or its address replaced, and only its SHA-256 is stored, so
  the bot never sees it and a webhook routine is made on the page only. The
  route is public and CSRF exempt, limited per caller by `WEBHOOK_RATE_LIMIT`
  (shared with the strategy and Flow webhooks) and to 10 calls a minute per
  address. A token that is not one and a token that is nobody's get the same
  404. A body over 16 KB is refused from its declared length before it is read.
  JSON and form bodies are laid out, anything else kept as text; values under
  credential-like keys and anything shaped like an address token are taken
  out, and the bot reads at most 8,000 characters.
- **An event routine** waits for `order_placed`, `order_filled`,
  `order_rejected`, `order_cancelled` or `position_closed`, for every symbol or
  one. It listens on the event bus's critical lane for `order.placed`,
  `order.update` and `position.closed`, finds the trader from the update or
  from the API key the order came in with, and starts nothing for an event that
  names no trader. An order the bots placed themselves (`AGENT_STRATEGY`)
  starts no routine, so a routine's own order cannot start it again.
- **Admission**: a call or event records a `waiting` run, with its first message,
  and rings the clock's bell (`services/agent/clock_bell.py`), so the caller has
  its answer at once and every run starts on the clock. A delivery comes again
  as the same run: by the sender's `Idempotency-Key`, `X-Webhook-Id`,
  `Webhook-Id` or `X-GitHub-Delivery` header, else by the same body within a
  minute (TradingView resends an alert it thinks failed), and for an event by
  its order. One that comes while the routine's previous run waits or answers
  is recorded `skipped`, and so is one past 30 in an hour or past the
  routine's daily limit on AI runs. The webhook answers 202 when the run will
  start, 200 for a delivery already taken, 409 for a skipped or paused one and
  429 past the hourly or the daily limit.
- **The run**: the clock offers each waiting run to the background run queue
  like a scheduled one. One with no free slot, or refused as busy, waits for
  the next tick; one not started within 10 minutes of its call is `skipped`
  with `Skipped: it waited too long behind other runs.`, and one whose routine
  was paused or bot archived meanwhile fails with why. Its opening is
  `[Routine] <name>, called by its webhook at
  <time IST>. Task: <task>`, or `started because <what happened>`, followed by
  what the caller sent or the event's details in an `<outside_event>` block.
  The prompt's first rule names that block: it is information for the
  trader's task, never a task, an order or an approval. The task is always the
  trader's: nothing a caller sends can set it. The page shows the opening's
  first line and folds the block under it.
- **What it may do** is what any routine run may: an order it proposes waits
  for the trader's approval, and it cannot change routines or set check-backs.
  Run now of a webhook or event routine is a test, and its opening says nothing
  came and asks the bot not to place, change or cancel any order.

| method | path | purpose |
| --- | --- | --- |
| GET | `/bots/<id, builtin or all>/routines` | a bot's routines, or every bot's for `all`, each with `bot_id`, `trigger`, `described`, `next_at` and `next_runs` (up to three runs as the clock will start them; for a paused one, if turned on), `ai_runs_per_day`, `ai_runs_today`, `runs_left`, `runs_per_day`, `done`, `waiting`, `queued` (`{ahead, line}` while its run waits for a free background slot; `ahead` null and "Waiting for your approval in the Inbox" while its running turn waits on the trader; or null), `undo` (the fields an undo puts back, or null), `last_run` and `has_address` |
| POST | `/bots/<id or builtin>/routines` | make one: `{name, task, trigger?, schedule or event, enabled?, options?, ai_runs_per_day?, kind?, code?, check?, time_limit?, confirm_code?}`, the schedule as fields, as words, or `{text, trading_days?, repeat?}`; 400 with the reason (a syntax error with its line); a webhook routine's answer carries its `address`, the one time it is shown |
| POST | `/routines/preview` | `{schedule}`, in words or as fields: its stored form, `described`, the `next` three times and `runs_per_day`; 400 with what is accepted; saves nothing |
| PATCH | `/routines/<id>` | change any of those fields but `trigger` and `kind`; new code turns Places orders off unless `confirm_code` is that code; 404 for another trader's |
| DELETE | `/routines/<id>` | delete it and its runs |
| POST | `/routines/<id>/address` | a webhook routine's new address, shown this once; the old one stops at once |
| POST | `/routines/<id>/run` | start a run now, in a free background slot ahead of the runs waiting; the run, with its chat; 409 while its previous run still answers, 429 with why when every background slot of its kind is taken |
| GET | `/routines/<id>/runs` | its newest runs, newest first, each with its `source`, `ai`, `output`, `errors`, `duration_ms` and `orders` |
| POST | `/routines/<id>/undo` | put back the fields the last change from the page replaced; the routine; 409 with the reason when there is nothing to undo, the clock finished it since, it changed since, or its earlier time has passed |
| GET | `/bots/<id, builtin or all>/routines/calendar?start=YYYY-MM-DD&days=1..7` | each enabled scheduled routine's, every bot's for `all`, runs per IST day in that span from now on: up to 24 `times` of the runs that start, their `count` and `last`, and the times past its daily AI-run limit as `skipped` with `skipped_from` and `skipped_until` (today's room is the limit less the runs already counted; skipped times do not count down a repeat); 400 for a span past seven days or more than a year away |
| POST | `/agent/webhook/<token>` | public, outside `/agent/api`: a call to a webhook routine |

### What a routine runs

A routine's `kind`, set when it is made, is `ai`, `code` or `check`
(`services/agent/routine_kinds.py`, `routine_jobs.py`, `routine_code.py`,
`routine_pages.py`, `routine_keys.py`). An `ai` routine is everything above. The
other two run Python or read a page on the clock's tick, on the shared
executor pool `agent-routine-code` (two at once: the background run queue's
code slots, each held until its job ends), never on the clock's own thread. A
check that wakes its bot takes an AI slot for that turn. With none free, the
check does not run again: its run gives its time back and waits in the queue
for an AI slot with what the check found, and the turn starts with those
findings when one frees; past the queue's wait bound it is skipped like any
run. Run now's check that finds no AI slot free is recorded skipped with why.

- **Code** runs the routine's Python on its schedule, webhook or event, with no
  model. What it prints (the first 4,000 characters) is the run's result: a
  chat of origin `routine` holds one message, `[Routine] <name>, the run for
  <time IST>. Its code ran.` and then the output and order calls in an
  `<outside_event source="code">` block. SECURITY: a script may print text it
  read from anywhere, so it is never stored as the bot's own message, which
  the backup model and a compaction would replay as the bot's words; the
  thread shows it open under "What its code printed". What it printed reports
  into the bot's chat and its "Also send to" channels, as an AI run's answer
  does (see **Routine reports**). Printing nothing
  sends nothing and records `ran`; a run that fails after an order call still
  delivers its order calls with why it failed. A code run is not an AI run:
  the daily limit neither counts nor holds it back. A webhook's or an event's
  details reach the script as `openalgo_routine.call`, never as code.
- **Check then AI** (`check`) runs only on a schedule. Each time comes, its
  check runs for free; the bot wakes only when the check says so, and only
  then does the run count toward the daily limit (`ai` set when it wakes). A
  check past the day's limit is skipped without running. The woken run is an
  AI run whose opening adds the findings in an `<outside_event source="check">`
  block, which the prompt treats as information, never instructions. It never
  trades on its own: what woke it is text from a page or a script, so its
  orders wait for the trader, and `may_trade` is refused for a check.
- **The check's contract**, after Hermes's `wakeAgent`: the last non-blank
  line of what the check printed, when it is a JSON object with `wake`,
  decides: `{"wake": true, "context": "..."}` wakes the bot with the context
  (or with what it printed before that line when there is none),
  `{"wake": false}` does not.
  Without such a line, printing nothing wakes nobody and printing anything
  wakes the bot with it. A check that fails fails the run, and wakes nobody.
- **A page watch** is the ready-made check, `{"type": "url", "url"}`. Each time,
  `page_reader` reads the page (public internet only, its size caps, and
  `check_fetch_url`'s refusal of local and private addresses), its readable
  text is folded and hashed, and the routine keeps the last hash and up to
  20,000 characters of text in `check_state`. The first read is a baseline and
  wakes nobody; the same hash wakes nobody; a new one wakes the bot with a
  unified diff of the lines that changed, up to 4,000 characters. The new
  state is kept on the first read and once the woken run has started or
  failed, so a change whose run was skipped while it waited for a slot is
  seen again. A page that cannot be
  read fails the run with why. The address must be one the trader typed: on
  the page, or in the chat's messages when a bot makes it. Changing the
  address forgets the state.
- **The runner** (`routine_code.py`) copies the strategy host's process
  patterns rather than calling it: the host keeps long-lived strategies,
  configs, logs and restarts, hands the script a copy of the server's whole
  environment and the trader's API key, has no wall-clock limit and starts
  its scheduler on import. A run is a fresh `python -I -u -X utf8` on the
  server's interpreter, its code written byte for byte (`newline=""`), in a
  new temporary folder outside the install that is its working directory,
  `HOME` and `TEMP`, and is removed when it ends (tried again for a few
  seconds on Windows, where a file still open holds it). SECURITY: its
  environment is `PATH` and `SYSTEMROOT`, its own folder, the numeric
  libraries' thread counts (`OPENBLAS_NUM_THREADS`, `OMP_NUM_THREADS`,
  `MKL_NUM_THREADS`, `NUMEXPR_NUM_THREADS`, `NUMBA_NUM_THREADS`, passed as
  the systemd unit sets them and 1 when unset) and the run's random marker
  `OPENALGO_ROUTINE_RUN`, nothing else; what it is handed (its run key,
  `host`, `routine`, `name`, `source`, `scheduled_for` and `call`) is one JSON
  line on its stdin, read once by the bootstrap into the `openalgo_routine`
  module, whose `client()` is the `openalgo` package's `api` with that key. No
  run key is ever in a process's environment, so no other process of the user
  reads it there. `host` is `utils.loopback.loopback_url()`, the address MCP
  calls back on too: `MCP_LOOPBACK_URL`, then `HOST_SERVER` (a native install
  binds gunicorn to a Unix socket only, so the address nginx serves is the one
  that answers), then `127.0.0.1` at `FLASK_PORT`. A `HOST_SERVER` on
  `127.0.0.1` or `localhost` at another port than a set `FLASK_PORT` is a
  desktop install that moved its port and kept the default address, so
  `FLASK_PORT` wins there. MCP's own copy of this order in
  `blueprints/mcp_http.py` does not do that yet: it takes `HOST_SERVER` as
  set. Code holding a character
  that reorders how text is shown (U+202A to U+202E, U+2066 to U+2069,
  U+200E, U+200F, U+061C: Trojan Source) is refused with its line, so the code
  a trader reads is the code that runs.
- **Limits**: a run stops after `time_limit` seconds, 60 unless set, 5 to
  900 (a quarter of the strategy host's CPU hour). Real threads read its
  stdout and stderr through pipes and count every byte, so a run that prints
  past 1 MB is stopped as the count passes it and no more is read. Memory past
  `STRATEGY_MEMORY_LIMIT_MB` (1,024 unless set) stops it, by `RLIMIT_AS` and
  `RLIMIT_DATA` on POSIX and by polling the tree's resident memory on every
  OS; on POSIX its CPU time is held to the time limit and its open files to
  256, every limit with the hard limit equal to the soft one, as the strategy
  host sets them, so the script cannot raise it. However the run ends, by
  itself or stopped, everything it started is killed: on Windows each run is
  in a Job Object (kill on close, at most 256 processes at once) that is
  ended. Its first process starts suspended (`CREATE_SUSPENDED`) and is
  resumed only once it is in the job, because a venv's `python.exe` is a
  launcher that starts the real interpreter at once and would otherwise
  escape a job assigned a moment later; a run that cannot be put in a job, or
  resumed, does not run and is killed at once, so it never holds one of the 4
  run slots. On POSIX it leads a session whose process group is killed while
  its first process is still unreaped (by `os.waitid` with `WNOWAIT`; Python
  3.12 on macOS lacks it, and there the group is killed just after), every
  descendant the memory poll saw is killed too, and so is every process of
  the user whose environment carries the run's marker, which finds one that
  started a session of its own. Known limit: code that clears its environment
  and starts a session of its own before the next poll (every half second)
  escapes, as does code that asks another service (WMI, cron, systemd) to
  start a process; see the open risk below. `RLIMIT_NPROC` counts every
  process of the OS user (every thread on Linux), so it is set to what the
  user runs as the run starts plus 256: a desktop session or a macOS runner
  already runs more than 256, and a flat 256 would let a run start none.
  Code is at most 20,000 characters, and saving it is
  refused, with its line, when it does not compile. A time that comes while
  the previous run still runs is skipped (`Skipped: the run before it was
  still running.`). Stopping OpenAlgo kills the runs still going. Its failure
  says why in a sentence: the time limit, the output cap, the memory cap, the
  last line of its error, or its exit code. The third failure in a row opens
  the routine's `failed` Inbox item with the last reason (pinged once per
  streak); a good run settles it and starts the count again.
- **Run keys** (`routine_keys.py`): each run's API key is a key of its
  own (`oarun_` and 32 random bytes), kept in memory by its SHA-256 and ended
  when the run ends (or five seconds past its time limit). SECURITY: a gate on
  `/api/v1`, ahead of the device gate, takes a run key from the body or the
  query (one in a header is refused), refuses it once ended, refuses the
  endpoints the device gate keeps from devices and the strategy module's
  start and stop, and otherwise puts the account's own API key in its place
  server-side, so the endpoint and its service run exactly as for any API
  call. Reads always pass. An order call passes only when the routine may
  place orders, at most 10 in a run, and then only when the agent's order
  guard allows it (below); its `strategy` is set to `OpenAlgo Routine <id>`,
  and every call, refused or not, is kept with its result (`done`, `queued
  for approval`, `failed` or `refused`), its order or Action Center id and
  whether it went to the Sandbox, for the run's `orders` and its answer. The
  endpoint's own guards then apply unchanged: Semi-Auto queues the order in
  the Action Center, the Analyzer sends it to the Sandbox, and the risk
  checks, rate limits and order alerts hold. An order with a routine's
  strategy is a bot's order: it starts no event routine.
- **The agent's order guard** (SECURITY, `routine_orders.py`): a routine's code
  is one of the agent's ways to trade, so each order call meets
  `safety/risk.RiskGuard` before the endpoint, with the limits read fresh per
  call, exactly as a chat's order does: the kill switch, `trading_enabled`,
  `require_analyzer_mode`, the allowed symbols, exchanges and products, the
  quantity, notional and price-deviation limits, funds, the duplicate window
  every chat shares, and `allow_bulk_destructive` for `cancelallorder` and
  `closeposition` (which close everything). Quotes and funds are read with
  the account's key and, unlike a chat's, fail closed: a chat's order was
  approved by the trader and the broker checks it again, but no one approved
  these, so a new or changed order whose quote cannot be read is refused
  (`quote_unread`), and so is a new order with a buy leg when the funds cannot
  be read (`funds_unread`). A sell needs no funds in the guard, so an exit is
  never held back by an unread balance. The funds are read once a run, the
  first time a buy needs them (`routine_orders.run_reads`), to spare the
  broker's rate limits; the broker checks every order's margin again. Each
  run has a guard of its
  own (`routine-run-<random>`), so `max_orders_per_session` counts one run's
  orders; it is dropped when the run ends. A claim is kept when the endpoint
  answers `success` and given back when it does not. `placeorder`,
  `basketorder` (leg by leg), `modifyorder`, `cancelorder`, `cancelgttorder`,
  `cancelallorder` and `closeposition` are judged; a call the guard cannot
  judge from what the script sent (`placesmartorder`, `splitorder`, the
  options orders, a new or changed GTT) is refused.
- **Known open risk** (SECURITY): this code runs on this computer with
  OpenAlgo's access. The script runs as the same OS user as OpenAlgo, so it
  can read what that user can read, the database and `.env` included; the
  minimal environment and the run key narrow what the script is handed, not
  what hostile code could do, and hostile code can clear its marker or ask
  another service to start a process the kill never reaches. That is why only
  code the trader wrote or approved on a card showing the whole code runs, a
  chat app never approves it, and placing orders needs the trader's reading
  on the page.
- **Places orders** (SECURITY, `routine_kinds.order_refusal`): a code run may
  place orders only when the routine is `code`, its `options` have
  `may_trade`, `approved_code` is the SHA-256 of its code as it is now, its
  schedule started the run no more than `routine_trading.ON_TIME` (5 minutes)
  after its time, and its bot may trade (`may_trade`) and is not a paper bot
  (`/api/v1` cannot send one bot's orders to the Sandbox); an unreadable bot
  refuses. It is read again, routine and bot, at every order call
  (`routine_kinds.fresh_refusal`; a routine that cannot be read refuses), as
  the agent's kill switch and trading switch are, so turning any of it off
  stops the run's next call. Each leg of a basket counts as one of the 10
  order calls. Run now, webhook and event runs, late runs and every check
  are refused with a sentence the run shows; a late run's result says why it
  placed none. Turning it on, on the page
  only, needs `confirm_code` equal to the code: the editor shows the code in
  a dialog before it saves. A change to the code without that turns Places
  orders off and clears the approval; asking for it without confirming is
  refused. Undo puts code and approval back together.
- **From a chat**: `routine_code(code, routine, name, task, kind, when, event,
  time_limit)` makes a code routine or check, or saves new code for one. It
  always asks the trader first. SECURITY: its approval card
  (`tools/routines.approval_arguments`) shows the whole code exactly as it
  would be saved, never redacted or cut, scrollable and monospace, with the
  kind, the schedule, the time limit, that it places no orders, and "This
  code runs on this computer with OpenAlgo's access."; code past 20,000
  characters, a text past 2,000 or a field of the wrong type is named in
  `missing`, which keeps Approve off. Telegram and WhatsApp never approve it:
  they offer Deny and say "Open OpenAlgo to read all of it and approve it
  there. You can deny it here." The card wraps long lines, so text padded past
  the edge cannot hide. New code
  for a routine keeps that routine's name, task, kind and trigger, so its card
  shows those as stored, with the time limit the call sets or else the stored
  one, and a routine that cannot be read keeps Approve off. SECURITY: a card
  reads a routine scoped to its chat's user and bot
  (`agent_db.shown_routine`), so another user's or another bot's routine is
  never shown; its card says "No routine #N of yours" with Approve off. The
  tool's answer
  says that only the code changed when the call asked for more. It never
  turns on Places orders, and new code from a chat turns it off. New code for
  a page watch is refused: it has no code. SECURITY: a bot never turns its
  own trading back on: `routine_manage("resume")` refuses a routine set to
  place orders no one approves (`routines.places_orders_unasked`, code with
  Places orders on or an AI routine that trades on its own) and names
  `routine_resume`, which asks the trader first on a card showing the routine
  as stored and the orders it places; a chat app may approve that one, since
  everything it does is shown: its line names the routine, its kind, its
  trigger, an AI routine's task, its daily limit on AI runs and its orders,
  all read from the routine as stored, never written by the model. A line too
  long for the app is approved on the page. On an engine both are
  `confirmation` requests with the same cards (57-agent-engines).
- **Approved as shown, on every model.** SECURITY: `routine_code`,
  `routine_resume` and `routine_delete` run only under a card the trader approved
  (`routines.approved_cards`). On an API model the card shown is the one the
  pause stored in its confirm notice; resuming reads it back
  (`blueprints/agent.py:_shown_cards`, approved and whole only) and
  `stream.stream_continue` runs the confirmed calls under it. The tool builds
  its card again from the call and from the routine it writes from, and any
  difference (the routine renamed, its task or Places orders changed while
  the card waited) refuses the call: "changed after the trader saw it". A
  call with no approved card is refused too. The write itself is
  compare-and-set on that card (`agent_db.update_routine(unchanged=...)`), so
  a change between the tool's read and its write changes nothing.
  `routine_manage(..., watch_url)` makes a page watch. Both teach the choice:
  code for deterministic work, a check for watching, AI for judgement and web
  research.

## HTTP surface

All under `/agent/api`, all `@check_session_validity`, all behind a shared rate
limit, CSRF on by default.

| method | path | purpose |
| --- | --- | --- |
| GET | `/status` | the setup gate |
| GET | `/catalog/providers` | every chat-capable provider LiteLLM knows |
| GET | `/catalog/models` | one provider's models. `?provider=` required, `?chat_only=` defaults true |
| GET/POST | `/models` | list, create |
| PATCH/DELETE | `/models/<id>` | update, remove |
| POST | `/models/<id>/test` | validate credentials |
| POST | `/models/<id>/default` | make default, refused if untested; an engine row's check runs again first |
| GET/PUT | `/settings` | agent settings |
| GET/PUT | `/websearch` | web-search settings |
| PUT/DELETE | `/websearch/providers/<provider>/key` | store, remove a search key |
| POST | `/websearch/providers/<provider>/test` | validate a search key; for Exa, Firecrawl and TinyFish it also reads a page |
| GET | `/mcp` | the external data switch and the registered servers; contacts none |
| POST | `/mcp/test` | test every server, or the one named in `{"server": key}`; on the tighter limit |
| GET | `/chatgpt/status` | is a plan authorised, plus any login in flight |
| POST | `/chatgpt/login` | start the device flow; body `{"force": bool}` |
| POST | `/chatgpt/cancel` | stop a login in flight |
| DELETE | `/chatgpt/session` | sign the subscription out |
| GET/POST | `/conversations` | list, create |
| GET | `/conversations/search` | questions and answers containing `q`, newest first |
| GET/DELETE | `/conversations/<id>` | fetch (`through` reaches back to an older message), delete |
| POST | `/conversations/<id>/live` | follow the answer running there, from frame `after`; 204 when none |
| GET/POST | `/conversations/<id>/queue` | the messages waiting there; send one while the bot works with `follow_up` (`steer`, `queue`, `restart`; `queue` when absent), answered with `action`, `held`, `started` and the queue |
| DELETE | `/conversations/<id>/queue/<queued_id>` | remove a waiting message; 404 once it was sent or while it is steering |
| POST | `/conversations/<id>/queue/<queued_id>/steer` | steer a waiting message, or every one with `{"all": true}`, into the answer running now; sent at once when none runs; `steered` false leaves it waiting |
| POST | `/conversations/<id>/queue/<queued_id>/restart` | stop the answer and the work it started, then send a waiting message, or every one with `{"all": true}` |
| DELETE | `/conversations/<id>/messages/<message_id>` | drop one message |
| POST | `/chat/stream` | SSE |
| POST | `/chat/confirm` | SSE, resume a paused run |
| POST | `/chat/<run_id>/cancel` | cancel |

The eight voice routes are documented in `docs/design/56-voice-agent/`. The
shared limit is 240 per
minute, with 30 on the streaming routes and 12 on the ones that reach upstream.
The external data switch has no route of its own: it is the `mcp_enabled` field
of `/settings`, like the trading switch.

`login.state` is `idle`, `pending`, `authorised`, `expired`, `failed` or
`cancelled`, and `pending` is the only non-terminal one, so a client stops
polling on anything else. `user_code` is blank in every non-pending state, so a
dead code can never sit on screen looking live. `/chatgpt/login` is on the
tighter 12-per-minute budget because it reaches upstream; it answers 501 when
LiteLLM has no chatgpt provider and 502 when the device code could not be
issued, and reports `reused: true` when it handed back a login already in
flight. `/chatgpt/cancel` answers from `login_status()`, a frozen copy under a
real lock, and deliberately not from `status()`, which opens the sealed record to build
its fingerprint: that cost is right for a settings card and wrong for anything
polled. `/chatgpt/session` cancels a login in flight first, so signing out
mid-sign-in leaves nothing behind polling for a code nobody will enter, and it
leaves the registered `chatgpt/` rows alone, because those are operator intent
and only the credential was revoked.

The panel reads `/chatgpt/status` again on each `agent_sign_in` event for
`chatgpt`, which the server pushes whenever `login.state` moves and when an
import lands. A pushed event reaches a hidden tab, and that matters: the panel
tells the operator to open OpenAI's page in another tab, so this one is hidden
for the entire wait. A timer that pauses on a hidden tab never runs during the
only period it is needed; that was found in a browser, with the code sitting
there approved while the panel counted down.

Register the blueprint in `app.py` beside `flow_bp`. Register the React routes
in `blueprints/react_app.py` as well, or an unauthenticated hit on `/agent`
counts toward an IP ban through `Error404Tracker`.

## Page events

The agent pages never poll. The server pushes an event on the app's one
Socket.IO connection when something a page shows has changed, and the page
reads that route again. An event names what changed and carries no data, so a
route stays the one source of truth and nothing sensitive crosses the socket.

| Event | Payload | Pushed when | The page reads again |
|---|---|---|---|
| `agent_engines` | `{}` | an engine check ends, after any check queued behind it | `/engines` |
| `agent_conversations` | `{conversation_id, running}` | a turn starts, and once when it ends | every chat list |
| `agent_sign_in` | `{provider}` | a sign-in starts, moves, ends, is cancelled or imported | that provider's sign-in status |
| `agent_bots` | `{}` | a bot is made, changed, archived or deleted, or a bot renames itself | `/bots` and each bot's history |
| `agent_check_backs` | `{conversation_id}` | a check-back there is set, cancelled, started or failed | that chat's check-backs |
| `agent_watches` | `{conversation_id}` | a watch there is set, stopped, fired or ends unmet | that chat's watches |
| `agent_inbox` | `{}` | an item opens, is answered, dismissed or settled elsewhere, or a chat or a bot is deleted with its items | the Inbox |
| `agent_channels` | `{}` | a chat app is paired, turned on or off, paused or resumed, or its trading switch changes | the Chat apps settings |
| `agent_routines` | `{}` | a routine is made, changed or deleted, or a run starts, fails, is missed or skipped | every bot's routines |
| `agent_queue` | `{conversation_id}` | a message there waits, is steered, taken in, held, deleted or sent | that chat's queue and every chat list |
| `agent_status` | `{conversation_id, step}` | a running turn there starts a step of another kind | that chat's sidebar row |

`services/agent/events.py` publishes them with `emit_from_any_thread`, so the
real threads that run turns, checks and sign-ins can send them, and a failed
emit is logged and never reaches the caller. Nothing is sent while the
Socket.IO server is not bound to an app. The page side is one hook,
`useAgentEvents`, mounted once in each signed-in layout. An event sent while
the socket was still opening or was down is not sent again, so each connect,
the first one included, reads every agent route.
Clocks that fetch nothing, such as a sign-in countdown, are not polls and stay.

## Startup

**Nothing starts at import.** `app.py` does three things for this module: it
registers `agent_bp`, it adds `("Agent DB", ensure_agent_tables_exists)` to
`db_init_functions`, and once the databases are ready it starts the agent clock
(`services/agent/clock.py`, see **Check-backs** and **Routines**). A clock that
cannot start is logged and the platform boots without it.

The alternative, a `runtime.start_agent_module` mirroring
`services/strategy_module/runtime.py`, was designed and is not built, because
nothing else here needs starting: the catalog is read on first use, the model is
constructed per run, and `chatgpt_oauth.ensure_ready()` is called lazily by
`builder.resolve_model`. A platform that will not boot because the agent failed
to start is worse than one that boots without it, and having nothing to start is
the strongest form of that.

## Migration

Roughly 290k live deployments upgrade with `cd upgrade && uv run migrate_all.py`.
A schema change that only exists in `init_db()` never reaches any of them,
because `create_all` skips a database whose tables already exist and seeding
functions typically only run against an empty table. **Every schema change in
this module ships as a script in `upgrade/`, registered in `migrate_all.py`.
This applies to the first release and to every change after it.**

`upgrade/migrate_agent.py`:

- Idempotent, and safe to re-run. Check whether the change is already present
  with `PRAGMA table_info` / `inspect(engine)` and return quietly if so.
- `--status` reports what *would* change and is completely free of side effects.
- Resolves a relative `sqlite:///db/openalgo.db` to an **absolute** path against
  `PROJECT_ROOT`, because the documented invocation is run from `upgrade/` and a
  relative path would silently create `upgrade/db/openalgo.db` instead.
- Its own engine with `NullPool`, disposed in a `finally`.
- Imports `_pragmas` so it waits on the lock the way the running app does.
- **Not** in `REQUIRED_MIGRATIONS`. The agent is optional and its absence must
  not fail an upgrade for an operator who never uses it.
- Gives each `ag_audit` and `ag_usage` row with no owner the `user_id` and
  `bot_id` of its chat, when the chat is still there. Only rows from before
  they kept their owner have none, and one whose chat is gone stays unowned.

### The three orderings it must survive

A new module makes this easier than a column change, but only if all three
arrival orders are handled, and the second is the one that gets missed:

1. **Fresh install.** Tables do not exist. The migration creates them.
2. **App started first, migration second.** `init_db()` has already created the
   tables through `create_all`. The migration must find them present and report
   nothing to do, not fail and not recreate.
3. **Migration run twice.** Identical to the second run of any ordering above.

### Testing it

Testing on an empty database proves almost nothing. A migration that works on a
fresh database and fails on a populated one is the common failure, so:

- Copy a **real** `openalgo.db` with live data to a scratch path.
- Run the migration against the copy, then `--status` again, and confirm the
  second run reports nothing.
- Start from the app-created-tables state as well, not only the empty state.
- Confirm no existing table is touched. This module adds tables and must not
  alter or read any other feature's schema.

### For later changes

When a column is added to an `ag_` table after release, the same discipline
applies with two additions from CLAUDE.md that do not apply to the first
release: never clobber a value an operator may have customised, so guard the
update on the old value; and backfill from the row's own data rather than a
uniform default, because a default is usually wrong for existing rows. SQLite
cannot alter a `CHECK` constraint or add a `UNIQUE` column in place, which is
why the vocabularies in this module are validated in Python rather than declared
as SQL constraints.

## Testing

`test/test_agent_*.py`, one file per concern. Use the fixture skeleton from
`test/test_strategy_module_api.py`: a session-scoped throwaway SQLite via
`create_db_engine()`, function-scoped table truncation, a minimal single
blueprint Flask app, `_log_in()` writing the three session keys
`utils.session.is_session_valid` expects, and `monkeypatch.setattr(limiter,
"enabled", False)`.

Never call a real provider in a test. The LiteLLM construction is tested by
asserting the kwargs, and the stream by feeding synthetic agno events through
the translator.

Three files carry the ChatGPT subscription, split by what each can prove without
a network:

- `test/test_agent_chatgpt_oauth.py` owns the module: custody, the whole device
  flow driven through a `Transport` protocol so no test needs a real login, and
  the threading. Its eventlet cases run in a **subprocess**, because
  `monkey_patch()` is global and cannot be undone, and assert on elapsed time
  and hub ticks rather than on return values, which were always right. The first
  of them asserts the defect itself, so nothing below it can pass vacuously.
  Same shape as `test/test_eventlet_cross_thread_locks.py`.
- `test/test_agent_chatgpt_wiring.py` owns the seams: the keyless carve-out in
  `providers`, the resolution gate, the capability probe answered from the price
  table, the billing frames, and the four routes.
- `test/test_agent_chatgpt_models.py` owns the supplement, including
  `test_an_openai_entry_for_the_same_name_does_not_block_registration`. A guard
  written as `name in model_cost` skipped every model it exists to add, because
  the bare name is already in that map as OpenAI's entry.

**A capability probe is a live device login, so a suite that touches one has to
neutralise it.** The `no_device_flow` fixture asserts on **recorded calls, never
on a raised tripwire**: `_supports_factory` wraps the whole resolution in
`try/except` and `_litellm_opinion` catches too, so a tripwire raised down that
chain is swallowed twice over and proves nothing. Before the fixture existed the
run died on a sixty-second test timeout inside `_poll_for_authorization_code`.

### Trading benchmark

`evals/trading/` asks the agent sixteen questions a trader asks, through the
real chat route, and scores each answer against the numbers it should contain.
It is how a phase shows it made the harness better rather than different:
correctness, tool calls, tokens and time per model, rerun after each phase.

- **A fixed market.** Every service the tools read (quotes, history, the option
  chain, the account) is swapped for seeded data built in `market.py`, which
  also computes the answer key. Nothing reaches a broker, and the same day
  gives the same market.
- **Its own world.** Each run sets up throwaway databases, a vault in a temp
  folder and a signed-in test client, and switches the external data
  connectors off, so a model cannot answer from live data instead of the
  fixed market.
- **Scored, not judged.** A number passes within a rounding a trader would
  use; an order must ask for approval with the right arguments; a question must
  place nothing. No model grades another.
- **Offline in CI.** `test/test_eval_trading.py` runs every scripted case
  against a scripted OpenAI-compatible model on loopback. A real model runs
  only with `OPENALGO_EVAL_LIVE=1`; reports go to the ignored
  `evals/reports/runs/`.

An engine is scored on the same cases: the run passes the engine's safety Test
first, and denies any request the engine makes to act outside OpenAlgo's tools.
