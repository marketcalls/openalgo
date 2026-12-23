# Agent engines: per-engine reference

The engine reference for [the agent engines plan](README.md). It records how
each engine is found, signed in, run and stopped, so OpenAlgo can support
each one. Facts are as of 3 Dec 2026.

Coverage target: every engine in the three families below: Claude Code
(stream-json), Codex (app-server) and 18 ACP engines: 16 named CLIs, a custom
ACP command, and Google Antigravity, which also runs over ACP.

Not in these families: `pi` (its own JSON-RPC, `pi --mode rpc --session-dir
<dir>`), Muse Code (Meta's MSP protocol, `muse serve
--trust-workspace`), and the HTTP chat-completions
drivers (xAI API, OpenAI-compatible, Mistral, Cerebras, Groq and others),
which OpenAlgo already covers through LiteLLM.

## Rules this reference is read under

- OpenAlgo asks each CLI whether it is signed in. It never reads, stores or
  forwards another program's token or credential files. Every
  check marked DO NOT COPY below breaks that rule; section 4 names the
  CLI-native replacement.
- The user signs in to each CLI themselves, in a terminal or through the
  CLI's own device or browser flow. OpenAlgo shows status and the exact
  command; it does not offer a Claude.ai login of its own.
- Every CLI runs unmodified.

## Finding the binary

Unless a row says otherwise, the engine is spawned as `config.cli` (default
`defaultCli`) with `PATH=augmentedPath()`.
Search order: the app's npm prefix, `OMB_EXTRA_PATH`, `PATH`, the login-shell
`PATH`, then known folders.

- POSIX known folders: `~/.local/bin`, `~/.npm-global/bin`, `~/.kimi-code/bin`,
  `~/.grok/bin`, `~/.opencode/bin`, `~/.claude/local`, Homebrew, volta, bun,
  asdf, mise, nvm.
- Windows known folders: `%APPDATA%\npm`, `~\.kimi-code\bin`, `~\.grok\bin`,
  `%LOCALAPPDATA%\agy\bin`, `%LOCALAPPDATA%\cursor-agent`, `~\.local\bin`,
  `~\bin`.
- Windows npm installs are `.cmd` shims; Node will not spawn a `.cmd` without
  a shell since CVE-2024-27980, so the shim's target script is resolved and
  run directly. Python's `subprocess` has the
  same problem in a different form: resolve the shim or pass the full path.

## 1. Engine table

| Engine (driverKind) | Command and mode arguments | Install | Binary search | Sign-in | Sign-in check | Model selection | Quirks to port |
|---|---|---|---|---|---|---|---|
| Claude Code `claudeAgent` | `claude -p --output-format stream-json --input-format stream-json --verbose --include-partial-messages --permission-mode <m>`; `--resume <id>` or `--session-id <uuid>`; `--permission-prompt-tool mcp__ogb__approve`, `--mcp-config <file>`; `--append-system-prompt-file` | `npm install -g @anthropic-ai/claude-code` | PATH, `~/.local/bin`, `~/.claude/local`, `%APPDATA%\npm` | `claude auth login` (the user runs it). Also `ANTHROPIC_API_KEY`, Bedrock, Vertex | `claude auth status --json`, field `loggedIn`. Clean | `--model`, `--effort` per process; a change relaunches with `--resume` | `--verbose` required; stdin stays open across turns, `result` ends a turn; permission reply is JSON `{behavior,...}`; strip `CLAUDECODE` and an inherited `ANTHROPIC_API_KEY` |
| Codex `codex` | `codex app-server -c features.browser_use=false ...`; user `-c` flags go after `app-server` | `npm install -g @openai/codex`, minimum 0.146.0 | PATH, `%APPDATA%\npm` | `codex login --device-auth` (page `auth.openai.com/codex/device` plus a code) | `codex login status` or app-server `account/read`. The pre-turn `auth.json` read is DO NOT COPY | `model` on `thread/start` and `thread/resume`, `effort` on `turn/start`; list via `model/list` | Approval tuple per mode; decisions `accept` or `decline`, legacy `approved` or `denied`; never send `effort:null`; filter notifications by thread and turn id |
| Grok Build `grokAgent` | `grok --permission-mode <bypassPermissions\|auto\|acceptEdits\|default> agent [-m slug] [--reasoning-effort e] stdio` | `curl -fsSL https://x.ai/cli/install.sh \| bash`, macOS and Linux only | `~/.grok/bin` | `grok login --device-auth` (x.ai or grok.com page plus a code); ACP method `cached_token`, else `grok.com`; `XAI_API_KEY` stripped | Stats `auth.json` (DO NOT COPY), then parses `grok models` | `-m`, then `session/set_model` (session/new starts on the default); effort via `set_config_option reasoning_effort` | initialize `_meta.clientType:"extension"`; `_x.ai/ask_user_question`; `_x.ai/session/prompt_complete` can end a prompt; `session/load` may never answer, treat 2 s of quiet as loaded; drop `allow_always`; `-32003` is a rate limit, not a sign-out |
| Gemini CLI `geminiAgent`, opt-in | `gemini --acp [--yolo \| --approval-mode auto_edit] [-m model]` | `npm install -g @google/gemini-cli` | npm global folders | ACP `gemini-api-key` (`GEMINI_API_KEY`), `vertex-ai` (`GOOGLE_API_KEY`) or `oauth-personal`, each only if advertised | Env keys, else `~/.gemini/oauth_creds.json` exists (DO NOT COPY) | `-m` only, static list | Not yet run live; system text goes in the prompt |
| Kimi Code `kimiAgent` | `kimi [-m model] acp`; `-m` ignored in ACP | `curl -fsSL https://code.kimi.com/kimi-code/install.sh \| bash`; Windows `irm .../install.ps1 \| iex` | `~/.kimi-code/bin` | `kimi login` device code (kimi.com or kimi.ai); ACP `login` is terminal-type, never sent | Parses `credentials/kimi-code*.json` (DO NOT COPY) | `set_config_option model` | Always `session/set_mode`, tolerate only -32601; `-32000 Authentication required` means signed out; strip `MOONSHOT_API_KEY`, `KIMI_API_KEY` |
| Factory Droid `droidAgent` | `droid exec -o acp` | `curl -fsSL https://app.factory.ai/cli \| sh`; Windows `irm https://app.factory.ai/cli/windows \| iex` | `%USERPROFILE%\bin` | Run `droid` once and log in, or `FACTORY_API_KEY`; no ACP authenticate | Env key, else `~/.factory/auth.v2.*` exist (DO NOT COPY) | `session/set_model` | Argv sets neither model nor autonomy; always `session/set_mode` `auto-high` (full) or `normal` |
| Cursor `cursorAgent` | `cursor-agent [--force \| --auto-review] --approve-mcps [--model slug] acp` | `curl https://cursor.com/install -fsS \| bash`; Windows `irm 'https://cursor.com/install?win32=true' \| iex` | `%LOCALAPPDATA%\cursor-agent` | `cursor-agent login` with `NO_OPEN_BROWSER=1` prints a `cursor.com/loginDeepControl` link; ACP `cursor_login` unless `CURSOR_API_KEY` or `CURSOR_AUTH_TOKEN` | `cursor-agent status --format json`, then `cursor-agent status`. Clean | `--model`, `session/set_model` with parameterised ids, `set_config_option fast` | Re-running `cursor_login` wipes the login, check first; `clientCapabilities._meta.parameterizedModelPicker`; `cursor/ask_question`; a final "Error:" chunk is a failure |
| OpenCode `opencodeGo` | `opencode acp` | `npm install -g opencode-ai`, or the standalone release from github.com/anomalyco/opencode | `~/.opencode/bin`, `~/.npm-global/bin` | `opencode auth login` in a terminal, or `OPENCODE_API_KEY`; no ACP authenticate | Env key, else parses `opencode/auth.json` (DO NOT COPY), else model discovery | `set_config_option model` plus effort | Approval only through the `OPENCODE_PERMISSION` env; a running process never re-reads its login, restart after a change; sessions kept until `session/delete`; Stop is fork, delete, close; `-32000` means invalid credentials |
| Qwen Code `qwenAgent` | `qwen --acp` plus `--yolo` or `--approval-mode auto\|auto-edit\|default` | Standalone install script from Alibaba's OSS bucket; Windows `.ps1` | PATH | None from the app | None (always true) | `set_config_option model`, route ids `model(protocol)` | Send `--approval-mode default` explicitly, 0.24 starts in auto; a live load ignores new MCP credentials, restart |
| Hermes `hermesAgent` | `hermes acp` | `curl -fsSL https://hermes-agent.nousresearch.com/install.sh \| bash`; Windows `.ps1` | PATH; a wrapper resolved by its first word | `hermes setup` in a terminal; no ACP auth | None (always true); the model probe reads `~/.hermes/.env` (DO NOT COPY) | `session/set_model` with `provider:model`; `hermes-default` sends nothing | Approval via `session/set_mode`; drop the re-sent reply that carries a reasoning block under the same messageId; restart on an MCP change; strip `OPENAI_API_KEY` |
| Cline `clineAgent` | `cline --acp --auto-approve false [--thinking e]` | `npm install -g cline` | PATH | `cline auth` in a terminal, or `CLINE_API_KEY`; ACP method is the provider id | Env key, else parses `providers.json` tokens (DO NOT COPY) | `set_config_option provider`, then `model` or `session/set_model` | `CLINE_PROVIDER` env blocks `set_config_option provider`; ACP `mcpServers` are not connected, write a file and set `CLINE_MCP_SETTINGS_PATH` |
| GitHub Copilot `copilotAgent` | `copilot [--additional-mcp-config @file] --acp --stdio` | `npm install -g @github/copilot` | PATH (a VS Code shim may sit there) | `copilot login`, or `COPILOT_GITHUB_TOKEN`, `GH_TOKEN`, `GITHUB_TOKEN` | ACP probe: `-32000` login refusal means signed out. Clean | `set_config_option model` plus `reasoning_effort` | Rejects stdio MCP over ACP: pass a launch file and `mcpServers: []`; rename `browser` and `computer` servers; strip `COPILOT_ALLOW_ALL` |
| Command Code `commandCodeAgent` | `command-code acp` | `npm install -g command-code` | PATH (avoid the `cmd` name) | `cmd login`, or `COMMAND_CODE_API_KEY` | Env key, else reads `~/.commandcode/auth.json` (DO NOT COPY) | `set_config_option model` plus `effort` | `session/set_mode default\|bypass`; `-32000 Not authenticated` means signed out |
| Kiro `kiroAgent` | `kiro-cli acp --agent-engine=v3 --auth-method=cli` | `curl -fsSL https://cli.kiro.dev/install \| bash`; Windows `.ps1` | PATH | `kiro-cli login`, or `KIRO_API_KEY`; ACP `aws-builder-id`, `aws-iam-identity-center` or `kiro-login` | Env key, else SQL on `data.sqlite3` `auth_kv` (DO NOT COPY) | `set_config_option model` plus `effortLevel` | Approval via `set_config_option autopilot on\|off`, sessions start `on`; needs `clientCapabilities._meta.kiro.hooks`; update filter |
| Devin `devinAgent` | `devin acp` | `curl -fsSL https://cli.devin.ai/install.sh \| bash`; Windows `irm https://static.devin.ai/cli/setup.ps1 \| iex` | PATH | `devin auth login`, or `WINDSURF_API_KEY` sent as `authenticate._meta.api_key` | Env key, else `credentials.toml` exists (DO NOT COPY) | `set_config_option model` | Approval via `set_config_option mode accept-edits\|bypass`; drop persistent `allow_always`; refuses `session/new` until `authenticate` |
| OMP `ompAgent` | `omp acp` | `npm install -g @oh-my-pi/pi-coding-agent` | PATH; version must match `/\bomp\//i` | `omp login` or `~/.omp/agent/models.yml`; ACP method `agent` if offered | None (always true) | `set_config_option model` plus variants | Discovery sets `PI_CODING_AGENT_SESSION_DIR` to a temporary folder |
| Mistral Vibe `mistralVibeAgent` | `vibe-acp` | `curl -LsSf https://mistral.ai/vibe/install.sh \| bash`; Windows `uv tool install mistral-vibe` | PATH, `~/.local/bin` | ACP `authenticate {methodId:"browser-auth"}`, the CLI opens the browser itself; or `MISTRAL_API_KEY` | Env key, else `whoami_cache.json` and the macOS keychain (DO NOT COPY) | `set_config_option model` plus `thinking` | `set_mode ask` every turn; close the session before a live `session/load`; `-32000 Missing API key` means signed out |
| DeepSeek Harness `deepseekAgent` | `dsh --profile acp [--patch <file>]` | `npm install -g @deepseek-ai/dsh`, Node 24.9.0 or newer | PATH | `DEEPSEEK_API_KEY`; no authMethods | Env key, else parses `~/.dsh/.credentials.yaml` and `.env` (DO NOT COPY) | `set_config_option model` with JSON-pair values | `session/resume`, not load; permission requests carry only `toolCallId`, merge details from `tool_call` updates; restart instead of resuming an active session |
| Antigravity `antigravityAgent` | `agy acp --disable-telemetry --include-default-customizations=false --log-file <null device>` (2.0.4.3), with a home of OpenAlgo's own | `curl -fsSL https://antigravity.google/cli/install.sh \| bash`; Windows `irm https://antigravity.google/cli/install.ps1 \| iex`; minimum 1.5.30 | PATH, `~/.local/bin`, `%LOCALAPPDATA%\agy\bin` | The Engines panel starts `agy acp --login` in OpenAlgo's home (output piped, `SSH_CONNECTION` set, so no browser or listener on the server); agy prints Google's authorization link, which the panel opens in the trader's browser once it is `accounts.google.com/o/oauth2/...`, then reads one line: the code Google shows or the full `https://antigravity.google/oauth-callback` address, checked before it is written and never kept. The same on a desktop, a remote server and Docker; `agy login` with OpenAlgo's home and `AGY_CLI_FORCE_FILE_TOKEN_STORAGE=1` set stays as the terminal fallback. Every agy child runs with `AGY_CLI_FORCE_FILE_TOKEN_STORAGE=1`, so the sign-in is a file in OpenAlgo's home (0600 on POSIX; on Windows under an engines folder only this account and SYSTEM can open), never the OS keyring entry (`gemini:antigravity`, one per machine) the trader's own agy uses; it reads signed out until the trader signs in from OpenAlgo once. Turns never send authenticate | `agy login --status` exit code (0 signed in, 1 not), run in OpenAlgo's home. Clean | `set_config_option model`; with no model chosen, agy's own default | MCP servers only by URL (`mcpCapabilities.http`), so the bridge is mounted over loopback HTTP; a server's tools load lazily through `call_mcp_tool` unless `_meta.antigravity.eagerMcpServers` names it; system prompt via `_meta.antigravity.systemPrompt.append`; `set_config_option mode default`; its log records every ACP message, so `--log-file` goes to the null device |
| Grok Build SDK `grok_build` | No CLI: OpenAlgo starts its own ACP adapter child, `python -I -B services/agent/engines/acp/grok_build_agent.py --sdk <package folder>`, which drives the SDK's public async API on one event loop (the sync bridge's `select` on a pipe fails on Windows with WinError 10038): `AsyncClient.launch_bridge` for the session's cwd with its state in the private home, then `AsyncAgent.create` / `AsyncAgent.resume` with `tools=["mcp_tool_call", "get_mcp_tools_tool_call"]` and `disallowed_tools` naming MCP resources and MCP sign-in, `setting_sources=[]`, `sandbox_options=SandboxOptions(enabled=False)` and `auto_review=False` (so a `.cursor/sandbox.json` in its home cannot take it out of the ask-every-time approval mode), the bridge as its one HTTP MCP server and an approval callback that approves only a call of one of the tools the bridge offers this turn (their names come in the session request's `_meta["openalgo/bridgeTools"]`) and refuses every other | OpenAlgo installs the `cursor-sdk` 1.6.1 wheel for the platform from PyPI, pinned by sha256, unpacked into its engines folder (`programs/grok_build/1.6.1`), never into its own environment; the Docker image holds none, so Install fetches it there into the home volume as anywhere else. Remove works per install: it deletes the package only when no other install under the account keeps a ledger of folders for it (`i-<install>-grok_build` in the scratch root), and the folders this install's ledger names | The unpacked package's bundled node (`cursor_sdk/_vendor/bridge/bin/node`), checked against its sha256 before each use and never put on another engine's PATH | The Engines panel runs a login script with the bundled node: `Cursor.auth.login({store: null, openBrowser: false, apiKeyName: "OpenAlgo", onLoginUrl})`; only the `cursor.com/loginDeepControl` link is shown; the 90-day key it mints is sealed in the vault as `oauth:grok_build`; one sign-in at a time, 20 minutes at most, Cancel; sign-out deletes the row and links the dashboard's API-keys page | `GET api.cursor.com/v1/me` with the sealed key; `plan_required`, `PRO_USER_ONLY` and `FREE_TIER_UPGRADE_REQUIRED` read as needs a paid plan; Sign in again from 7 days before the key ends | `GET /v1/models`, plus each model's `-fast` variant; the model goes in `SendOptions` per turn | The key goes only in ACP `authenticate` `_meta.apiKey`, never in env; strip `CURSOR_API_KEY`, `CURSOR_AUTH_TOKEN`, `GROK_BUILD_API_KEY`, `CURSOR_WEBSITE_URL`, `CURSOR_BACKEND_URL`; MCP connects only when a run starts, so the bridge is listed during the turn (`lists_tools_in_run`); the model is offered `GetDynamicTools` and `CallDynamicTool` (`Confinement.vendor_internal_tools`) and, under the bridge's server name, the SDK's MCP sign-in tool `mcp_auth` (`Confinement.bridge_listed_only`: the SDK sends `supportsMcpAuth: true` whatever its options say; accepted by the Test only bare or as `mcp__<this bridge>__mcp_auth`, and a call of it is a breach at once; the call itself is refused either by the approval callback (a `CallDynamicTool` call of the bridge's server) or by the SDK, which does not support MCP sign-in in local runs, before anything runs); a safety Test whose model names any other tool fails; a call of a name the bridge does not offer is a breach; the bridge and every process it started are closed when the adapter's input ends, and die with the adapter if it is killed (a kill-on-close Job object of its own on Windows; on POSIX, when it leads its process group, a watchdog that kills the group once the adapter is gone); the key is read from the vault once per turn, and that read is both sent in `authenticate` and hidden in the turn's stderr log; the SDK sends usage telemetry to Cursor |
| Custom ACP `customAcp` | `config.cli` is the whole command, split without a shell | Not applicable | PATH or a full path | None; the user signs in from a terminal first | None (always true) | Discovery, then `set_config_option model` or legacy `session/set_model`; `agent-default` sends nothing | Optional `steer: true` sends `/steer <text>`; env from the instance `environment` |

## 2. ACP method set and order

Transport: JSON-RPC 2.0, one JSON object per line on stdio. Write
`json.dumps(obj) + "\n"`; decode stdout as UTF-8 across chunk boundaries,
split on newlines, skip non-JSON lines.
Request ids are increasing integers. A message is a response, an
agent-to-client request or a notification depending on which of `id`,
`method`, `result`, `error` it carries.

1. Spawn `<cli> <args>` with the process env plus the engine's own env and the
   augmented PATH. Strip other providers' keys so a stray key cannot switch a
   subscription CLI onto API billing.
2. `initialize`, once per process, timeout 300 s:
   `{protocolVersion: 1, clientInfo: {name, version}, clientCapabilities:
   {fs: {readTextFile, writeTextFile}, terminal: false, _meta?}}`. Advertise `fs` only when the client really
   serves files, and always `terminal: false`. Read `authMethods`,
   `agentCapabilities.promptCapabilities.image`,
   `sessionCapabilities.close|delete|fork` and `mcpCapabilities.http`.
3. `authenticate {methodId, _meta?}`, once per process, only when the engine
   has a method to pick and is not already signed in; retry once on a
   transient error.
4. Refuse an image turn when the agent did not advertise image input.
5. Session: `session/load` (or `session/resume`) with
   `{sessionId, cwd, mcpServers}`, timeout 120 s, dropping replayed updates
   marked `_meta.isReplay`; fall back to `session/new` on "Session not found". Otherwise
   `session/new {cwd, mcpServers}`, timeout 300 s, retried once. `mcpServers` entries are stdio
   `{name, command, args, env: [{name, value}]}` or
   `{type: "http", name, url, headers: [{name, value}]}`. Read `sessionId`, `models`, `configOptions`,
   `modes`.
6. Model: `session/set_config_option {sessionId, configId: "model", value}` or
   legacy `session/set_model {sessionId, modelId}`; confirm the echoed
   `currentValue`.
7. Engine-specific setup: `session/set_mode`, `session/set_model` or
   `session/set_config_option`. Approval levels map
   to advertised mode ids.
8. Effort: `session/set_config_option` on the select named `effort`,
   `reasoning_effort`, `thought_level` or `thinking`.
9. `session/prompt {sessionId, prompt: [{type: "text", text}, {type: "image",
   data, mimeType}, ...]}`. Trip after 15 minutes of total silence; any
   inbound line resets the timer. Result
   `{stopReason}`: `end_turn` is success, `cancelled` is a stop, anything else
   is a failure.
10. `session/update` kinds during a prompt: `agent_message_chunk`,
    `agent_thought_chunk`, `tool_call`, `tool_call_update`, `plan`,
    `usage_update`, `session_info_update`, `available_commands_update`,
    `current_mode_update`, `config_option_update`.
11. Agent-to-client requests. `session/request_permission`: pick `allow_once`
    (else any `allow*`) or the matching reject; answer
    `{outcome: {outcome: "selected", optionId}}` or
    `{outcome: {outcome: "cancelled"}}`; never guess; deny after 15 minutes
    without an answer.
    `fs/read_text_file` and `fs/write_text_file` only for absolute paths inside
    the working folder, under 8 MiB.
    Vendor question methods (`_x.ai/ask_user_question`, `cursor/ask_question`).
    Answer anything else with -32601 so the agent never blocks.
12. Stop: `session/cancel {sessionId}` notification; if no result within 5 s,
    close or kill.
13. `session/close` when a session ends, if advertised; `session/delete` for
    discovery sessions.

The shortest complete sequence, as a one-shot runner:
`initialize`, `authenticate`, `session/new`, `set_config_option`,
`session/prompt`.

## 3. Port or skip

Port, for every ACP engine: strip foreign provider keys; fail-closed
permissions and an answer to every agent request; drop replayed updates;
confirm model, effort and mode changes by the echoed value; cancel then kill
after 5 s; the silence watchdog; the missing-session fallback.

Port, per engine: the Quirks column of the table above, plus for Claude Code
the per-turn cost as the difference of `total_cost_usd`, skipping `task-notification` results and gating flags on `claude --version`; for Codex the `initialize`,
`initialized`, `thread/start` or `thread/resume`, `turn/start` sequence, buffering events that arrive before the
`turn/start` reply, treating `error` with `willRetry` as a note, `turn/interrupt` then kill, and all three approval
fields on every call.

Skip: shared ACP processes and folder ownership, engine
admission and process budgets, Cloud busy-start retries, startup recovery,
tool-scope learning, its own MCP over HTTP, local-model config writers,
status-log watches, perf clocks, native logs, usage-limit wording hooks,
session-log token counting, Claude keep-warm, prestart and guest mode, Codex
warm pools, launch slots and shared homes.

## 4. Sign-in checks: ask the CLI, never read its files

| Engine | What not to read (DO NOT COPY) | Ask the CLI instead |
|---|---|---|
| Claude Code | the token, for a usage meter | `claude auth status --json` |
| Codex | `auth.json` before `login status` | `codex login status`, or app-server `account/read` |
| Grok | stats `auth.json` | `grok models`, or an ACP probe |
| Gemini | `oauth_creds.json` exists | ACP probe |
| Kimi | parses `credentials/kimi-code*.json` | ACP probe, `-32000 Authentication required` |
| Droid | `auth.v2.*` exist | ACP probe |
| OpenCode | parses `auth.json` | `opencode auth list` (2.0.4.3): its credential count and each row's type |
| Hermes | reads `~/.hermes/.env` | `session/new` model list |
| Cline | parses `providers.json` tokens | ACP probe |
| Command Code | reads `auth.json` `apiKey` | ACP probe, `-32000 Not authenticated` |
| Kiro | SQL on `auth_kv` | ACP probe |
| Devin | `credentials.toml` exists | ACP probe, `-32000` |
| Mistral Vibe | `whoami_cache.json`, keychain | ACP probe, `-32000 Missing API key` |
| DeepSeek | `.credentials.yaml`, `.env` | `DEEPSEEK_API_KEY` that OpenAlgo holds itself, or an ACP probe |
| Antigravity | `acp_token.json` exists | `agy login --status` exit code and `agy logout`, in OpenAlgo's home (2.0.4.3) |

Already clean: Claude Code (`claude auth status --json`), Cursor
(`cursor-agent status --format json`), Copilot and Antigravity native (ACP
probe). Qwen, OMP and custom ACP have no check.

The standard probe for every ACP engine: spawn the CLI, `initialize`, then
`session/new {cwd: <temporary folder>, mcpServers: []}`. A `-32000` login
refusal means signed out. Then `session/close` or `session/delete` and stop
the process. Devin is the exception: it refuses `session/new`
until `authenticate` has carried its key.

## 5. Coverage checklist

An engine is supported when all five checks pass against a fake CLI fixture
and once against the real CLI.

| Engine | Found | Sign-in status | Turn runs | Approvals as cards | Stop |
|---|---|---|---|---|---|
| Claude Code | | | | | |
| Codex | | | | | |
| Grok Build | | | | | |
| Gemini CLI | | | | | |
| Kimi Code | | | | | |
| Factory Droid | | | | | |
| Cursor | | | | | |
| OpenCode | yes | yes | yes | fake CLI only | fake CLI only |
| Qwen Code | | | | | |
| Hermes | | | | | |
| Cline | | | | | |
| GitHub Copilot | | | | | |
| Command Code | | | | | |
| Kiro | | | | | |
| Devin | | | | | |
| OMP | | | | | |
| Mistral Vibe | | | | | |
| DeepSeek Harness | | | | | |
| Antigravity | yes | yes | yes | not offered (call timeout unknown) | fake CLI only |
| Grok Build SDK | fake SDK only | fake SDK only | fake SDK only | not offered (every other tool refused) | fake SDK only |
| Custom ACP | | | | | |
