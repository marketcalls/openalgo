# Agent engines: per-engine reference

The engine reference for [the agent engines plan](README.md). It records how
OpenMausBot (TypeScript, the reference implementation) finds, signs in, runs
and stops every engine it supports, so OpenAlgo can port each one. Paths are
in the OpenMausBot repository: `acp/` is `server/drivers/acp/`, `drv/` is
`server/drivers/`, everything else is from the repository root. Line numbers
are as of OpenMausBot `cc8a59eb7` (3 Dec 2026).

Coverage target: every engine in the three families below. `BUILT_IN_DRIVERS`
(`drv/builtIn.ts:34-66`) has Claude Code (stream-json), Codex (app-server) and
18 ACP drivers built by `createAcpDriver` (`acp/core.ts:307`): 16 per-CLI
files, `customAcp`, and Google Antigravity, which also runs through the shared
core (`drv/antigravity.ts:340`).

Not in these families: `pi` (its own JSON-RPC, `pi --mode rpc --session-dir
<dir>`, `drv/pi.ts:1-5`), Muse Code (Meta's MSP protocol, `muse serve
--trust-workspace`, `drv/muse-code.ts:1-6`), and the HTTP chat-completions
drivers (xAI API, OpenAI-compatible, Mistral, Cerebras, Groq and others),
which OpenAlgo already covers through LiteLLM.

## Rules this reference is read under

- OpenAlgo asks each CLI whether it is signed in. It never reads, stores or
  forwards another program's token or credential files. Every OpenMausBot
  check marked DO NOT COPY below breaks that rule; section 4 names the
  CLI-native replacement.
- The user signs in to each CLI themselves, in a terminal or through the
  CLI's own device or browser flow. OpenAlgo shows status and the exact
  command; it does not offer a Claude.ai login of its own.
- Every CLI runs unmodified.

## Finding the binary

Unless a row says otherwise, the engine is spawned as `config.cli` (default
`defaultCli`) with `PATH=augmentedPath()` (`acp/core.ts:333-338, 899-901`).
Search order: the app's npm prefix, `OMB_EXTRA_PATH`, `PATH`, the login-shell
`PATH`, then known folders (`server/env-path.ts:128-138`).

- POSIX known folders: `~/.local/bin`, `~/.npm-global/bin`, `~/.kimi-code/bin`,
  `~/.grok/bin`, `~/.opencode/bin`, `~/.claude/local`, Homebrew, volta, bun,
  asdf, mise, nvm (`server/env-path.ts:27-52`).
- Windows known folders: `%APPDATA%\npm`, `~\.kimi-code\bin`, `~\.grok\bin`,
  `%LOCALAPPDATA%\agy\bin`, `%LOCALAPPDATA%\cursor-agent`, `~\.local\bin`,
  `~\bin` (`server/env-path.ts:55-76`).
- Windows npm installs are `.cmd` shims; Node will not spawn a `.cmd` without
  a shell since CVE-2024-27980, so the shim's target script is resolved and
  run directly (`server/env-path.ts:240, 380`). Python's `subprocess` has the
  same problem in a different form: resolve the shim or pass the full path.

## 1. Engine table

| Engine (driverKind) | Command and mode arguments | Install | Binary search | Sign-in | Sign-in check in OpenMausBot | Model selection | Quirks to port |
|---|---|---|---|---|---|---|---|
| Claude Code `claudeAgent` (`drv/claude.ts:207`) | `claude -p --output-format stream-json --input-format stream-json --verbose --include-partial-messages --permission-mode <m>` (`drv/claude.ts:891-898`); `--resume <id>` or `--session-id <uuid>` (`:1212-1213`); `--permission-prompt-tool mcp__ogb__approve`, `--mcp-config <file>` (`:1029-1044`); `--append-system-prompt-file` (`:954`) | `npm install -g @anthropic-ai/claude-code` (`drv/claude.ts:609-618`) | PATH, `~/.local/bin`, `~/.claude/local`, `%APPDATA%\npm` | `claude auth login` (the user runs it). Also `ANTHROPIC_API_KEY`, Bedrock, Vertex (`drv/claude.ts:76-89`) | `claude auth status --json`, field `loggedIn` (`drv/claude-auth-status.ts:15-20`). Clean | `--model`, `--effort` per process (`drv/claude.ts:951-952`); a change relaunches with `--resume` (`:1077-1093`) | `--verbose` required (`:895`); stdin stays open across turns, `result` ends a turn (`:679-681`); permission reply is JSON `{behavior,...}` (`server/permission-proxy.ts:215-240`); strip `CLAUDECODE` and an inherited `ANTHROPIC_API_KEY` (`drv/claude.ts:130-135`) |
| Codex `codex` (`drv/codex.ts:75`) | `codex app-server -c features.browser_use=false ...` (`drv/codex.ts:437-441`); user `-c` flags go after `app-server` (`drv/codex-process.ts:254-291`) | `npm install -g @openai/codex`, minimum 0.146.0 (`drv/codex.ts:200-209`; `server/engine-versions.ts:27`) | PATH, `%APPDATA%\npm` | `codex login --device-auth` (page `auth.openai.com/codex/device` plus a code) (`drv/codex-device-auth.ts:38`) | `codex login status` (`drv/codex-login.ts:24-51`) or app-server `account/read` (`drv/codex-identity.ts:33-104`). The pre-turn `auth.json` read is DO NOT COPY (`drv/codex-login.ts:60-75`) | `model` on `thread/start` and `thread/resume`, `effort` on `turn/start` (`drv/codex.ts:1260-1261, 1297-1298, 1342-1344`); list via `model/list` (`drv/codex-catalog.ts:119-232`) | Approval tuple per mode (`drv/codex-approval-config.ts:61-82`); decisions `accept` or `decline`, legacy `approved` or `denied` (`drv/codex.ts:790-797`); never send `effort:null`; filter notifications by thread and turn id (`:917-943`) |
| Grok Build `grokAgent` (`acp/grok.ts:502`) | `grok --permission-mode <bypassPermissions\|auto\|acceptEdits\|default> agent [-m slug] [--reasoning-effort e] stdio` (`acp/grok.ts:544-555`) | `curl -fsSL https://x.ai/cli/install.sh \| bash`, macOS and Linux only (`acp/grok.ts:520-528`) | `~/.grok/bin` | `grok login --device-auth` (x.ai or grok.com page plus a code) (`acp/grok.ts:72-84`); ACP method `cached_token`, else `grok.com` (`acp/grok.ts:651-652`); `XAI_API_KEY` stripped (`:631-634`) | Stats `auth.json` (DO NOT COPY), then parses `grok models` (`acp/grok-sign-in.ts:14-47`) | `-m`, then `session/set_model` (session/new starts on the default); effort via `set_config_option reasoning_effort` (`acp/grok.ts:607-628, 464-484`) | initialize `_meta.clientType:"extension"` (`acp/grok-signals.ts:6-9`); `_x.ai/ask_user_question` (`acp/grok.ts:416-451`); `_x.ai/session/prompt_complete` can end a prompt (`acp/grok-signals.ts:18-35`); `session/load` may never answer, treat 2 s of quiet as loaded (`acp/grok.ts:460-462`); drop `allow_always` (`:486-499`); `-32003` is a rate limit, not a sign-out (`acp/grok-signals.ts:59-69`) |
| Gemini CLI `geminiAgent` (`acp/gemini.ts:38`), opt-in | `gemini --acp [--yolo \| --approval-mode auto_edit] [-m model]` (`acp/gemini.ts:31-35, 62`) | `npm install -g @google/gemini-cli` (`acp/gemini.ts:51-59`) | npm global folders | ACP `gemini-api-key` (`GEMINI_API_KEY`), `vertex-ai` (`GOOGLE_API_KEY`) or `oauth-personal`, each only if advertised (`acp/gemini.ts:24-28`) | Env keys, else `~/.gemini/oauth_creds.json` exists (DO NOT COPY) (`acp/gemini.ts:16-20`) | `-m` only, static list (`acp/gemini.ts:40-46`) | Untested live in OpenMausBot (`acp/gemini.ts:4-5`); system text goes in the prompt (`:70`) |
| Kimi Code `kimiAgent` (`acp/kimi.ts:564`) | `kimi [-m model] acp`; `-m` ignored in ACP (`acp/kimi.ts:1-2, 585-591`) | `curl -fsSL https://code.kimi.com/kimi-code/install.sh \| bash`; Windows `irm .../install.ps1 \| iex` (`acp/kimi.ts:573-582`) | `~/.kimi-code/bin` | `kimi login` device code (kimi.com or kimi.ai) (`acp/kimi.ts:106-120`); ACP `login` is terminal-type, never sent (`:603-604`) | Parses `credentials/kimi-code*.json` (DO NOT COPY) (`acp/kimi.ts:28-74`) | `set_config_option model` (`acp/kimi.ts:587`) | Always `session/set_mode`, tolerate only -32601 (`acp/kimi.ts:615-629`); `-32000 Authentication required` means signed out (`acp/kimi-expired.ts:8-16`); strip `MOONSHOT_API_KEY`, `KIMI_API_KEY` (`acp/kimi.ts:593-598`) |
| Factory Droid `droidAgent` (`acp/droid.ts:183`) | `droid exec -o acp` (`acp/droid.ts:200`) | `curl -fsSL https://app.factory.ai/cli \| sh`; Windows `irm https://app.factory.ai/cli/windows \| iex` (`acp/droid.ts:190-198`) | `%USERPROFILE%\bin` | Run `droid` once and log in, or `FACTORY_API_KEY`; no ACP authenticate (`acp/droid.ts:188, 201-204`) | Env key, else `~/.factory/auth.v2.*` exist (DO NOT COPY) (`acp/droid.ts:13-21`) | `session/set_model` (`acp/droid.ts:143-158`) | Argv sets neither model nor autonomy (`acp/droid.ts:1-5`); always `session/set_mode` `auto-high` (full) or `normal` (`:160-163`) |
| Cursor `cursorAgent` (`acp/cursor.ts:479`) | `cursor-agent [--force \| --auto-review] --approve-mcps [--model slug] acp` (`acp/cursor.ts:505-510`) | `curl https://cursor.com/install -fsS \| bash`; Windows `irm 'https://cursor.com/install?win32=true' \| iex` (`acp/cursor.ts:491-501`) | `%LOCALAPPDATA%\cursor-agent` | `cursor-agent login` with `NO_OPEN_BROWSER=1` prints a `cursor.com/loginDeepControl` link (`acp/cursor.ts:329-343`); ACP `cursor_login` unless `CURSOR_API_KEY` or `CURSOR_AUTH_TOKEN` (`:519-523`) | `cursor-agent status --format json`, then `cursor-agent status` (`acp/cursor.ts:244-311`). Clean | `--model`, `session/set_model` with parameterised ids, `set_config_option fast` (`acp/cursor.ts:20-95, 533-568`) | Re-running `cursor_login` wipes the login, check first (`acp/cursor.ts:526-527`); `clientCapabilities._meta.parameterizedModelPicker` (`:100-102`); `cursor/ask_question` (`:409-453`); a final "Error:" chunk is a failure (`:401-407`) |
| OpenCode `opencodeGo` (`acp/opencode-go.ts:719`) | `opencode acp` (`acp/opencode-go.ts:736`) | `npm install -g @opencode/cli`, or the standalone release from github.com/anomalyco/opencode (`acp/opencode-go.ts:725-735`; `acp/opencode-release.ts:14-47`) | `~/.opencode/bin`, `~/.npm-global/bin` | `opencode auth login` in a terminal, or `OPENCODE_API_KEY`; no ACP authenticate (`acp/opencode-go.ts:732, 744, 779-780`) | Env key, else parses `opencode/auth.json` (DO NOT COPY), else model discovery (`acp/opencode-go.ts:333-350, 472-508`) | `set_config_option model` plus effort (`acp/opencode-go.ts:745, 751`) | Approval only through the `OPENCODE_PERMISSION` env (`acp/opencode-go.ts:768-777`); a running process never re-reads its login, restart after a change (`:692`); sessions kept until `session/delete` (`acp/session-delete.ts:1-3`); Stop is fork, delete, close (`acp/opencode-background.ts:1-52`); `-32000` means invalid credentials (`acp/opencode-go.ts:854-871`) |
| Qwen Code `qwenAgent` (`acp/qwen.ts:211`) | `qwen --acp` plus `--yolo` or `--approval-mode auto\|auto-edit\|default` (`acp/qwen.ts:203-208, 229`) | Standalone install script from Alibaba's OSS bucket; Windows `.ps1` (`acp/qwen.ts:220-227`) | PATH | None from the app (`acp/qwen.ts:233-234`) | None (always true) (`acp/qwen.ts:235`) | `set_config_option model`, route ids `model(protocol)` (`acp/qwen.ts:51, 232`) | Send `--approval-mode default` explicitly, 0.24 starts in auto (`acp/qwen.ts:199-202`); a live load ignores new MCP credentials, restart (`:230-231`) |
| Hermes `hermesAgent` (`acp/hermes.ts:423`) | `hermes acp` (`acp/hermes.ts:447`) | `curl -fsSL https://hermes-agent.nousresearch.com/install.sh \| bash`; Windows `.ps1` (`acp/hermes.ts:438-446`) | PATH; a wrapper resolved by its first word (`acp/hermes.ts:216-232`) | `hermes setup` in a terminal; no ACP auth (`acp/hermes.ts:438-446, 459-460`) | None (always true) (`acp/hermes.ts:461`); the model probe reads `~/.hermes/.env` (DO NOT COPY) (`:186-195`) | `session/set_model` with `provider:model`; `hermes-default` sends nothing (`acp/hermes.ts:97-108, 475-482`) | Approval via `session/set_mode` (`acp/hermes.ts:462-473`); drop the re-sent reply that carries a reasoning block under the same messageId (`acp/hermes-replay.ts:28-33`); restart on an MCP change (`acp/hermes.ts:448-449`); strip `OPENAI_API_KEY` (`:454-458`) |
| Cline `clineAgent` (`acp/cline.ts:103`) | `cline --acp --auto-approve false [--thinking e]` (`acp/cline.ts:118-119`) | `npm install -g cline` (`acp/cline.ts:110-115`) | PATH | `cline auth` in a terminal, or `CLINE_API_KEY`; ACP method is the provider id (`acp/cline.ts:55, 132-136`) | Env key, else parses `providers.json` tokens (DO NOT COPY) (`acp/cline.ts:22-60`) | `set_config_option provider`, then `model` or `session/set_model` (`acp/cline.ts:153-181`) | `CLINE_PROVIDER` env blocks `set_config_option provider` (`acp/cline.ts:17-18`); ACP `mcpServers` are not connected, write a file and set `CLINE_MCP_SETTINGS_PATH` (`:193-216`) |
| GitHub Copilot `copilotAgent` (`acp/copilot.ts:186`) | `copilot [--additional-mcp-config @file] --acp --stdio` (`acp/copilot.ts:20, 199, 266-270`) | `npm install -g @github/copilot` (`acp/copilot.ts:193-198`) | PATH (a VS Code shim may sit there) (`acp/copilot.ts:29-31`) | `copilot login`, or `COPILOT_GITHUB_TOKEN`, `GH_TOKEN`, `GITHUB_TOKEN` (`acp/copilot.ts:21-24`) | ACP probe: `-32000` login refusal means signed out (`acp/copilot.ts:133-173`). Clean | `set_config_option model` plus `reasoning_effort` (`acp/copilot.ts:211-217`) | Rejects stdio MCP over ACP: pass a launch file and `mcpServers: []` (`acp/copilot.ts:219, 249-264`); rename `browser` and `computer` servers (`:229-243`); strip `COPILOT_ALLOW_ALL` (`:200-206`) |
| Command Code `commandCodeAgent` (`acp/command-code.ts:82`) | `command-code acp` (`acp/command-code.ts:22, 95`) | `npm install -g command-code` (`acp/command-code.ts:89-94`) | PATH (avoid the `cmd` name) (`acp/command-code.ts:2-3`) | `cmd login`, or `COMMAND_CODE_API_KEY` (`acp/command-code.ts:23-24, 105-107`) | Env key, else reads `~/.commandcode/auth.json` (DO NOT COPY) (`acp/command-code.ts:30-46`) | `set_config_option model` plus `effort` (`acp/command-code.ts:103-104`) | `session/set_mode default\|bypass` (`acp/command-code.ts:112-119`); `-32000 Not authenticated` means signed out (`:70-74`) |
| Kiro `kiroAgent` (`acp/kiro.ts:91`) | `kiro-cli acp --agent-engine=v3 --auth-method=cli` (`acp/kiro.ts:22, 102`) | `curl -fsSL https://cli.kiro.dev/install \| bash`; Windows `.ps1` (`acp/kiro.ts:97-101`) | PATH | `kiro-cli login`, or `KIRO_API_KEY`; ACP `aws-builder-id`, `aws-iam-identity-center` or `kiro-login` (`acp/kiro.ts:23-26, 110`) | Env key, else SQL on `data.sqlite3` `auth_kv` (DO NOT COPY) (`acp/kiro.ts:36-56`) | `set_config_option model` plus `effortLevel` (`acp/kiro.ts:108-109`) | Approval via `set_config_option autopilot on\|off`, sessions start `on` (`acp/kiro.ts:7, 116-125`); needs `clientCapabilities._meta.kiro.hooks` (`:27-28`); update filter (`:65-83`) |
| Devin `devinAgent` (`acp/devin.ts:111`) | `devin acp` (`acp/devin.ts:23, 127`) | `curl -fsSL https://cli.devin.ai/install.sh \| bash`; Windows `irm https://static.devin.ai/cli/setup.ps1 \| iex` (`acp/devin.ts:118-126`) | PATH | `devin auth login`, or `WINDSURF_API_KEY` sent as `authenticate._meta.api_key` (`acp/devin.ts:48-58`) | Env key, else `credentials.toml` exists (DO NOT COPY) (`acp/devin.ts:35-46`) | `set_config_option model` (`acp/devin.ts:132-133`) | Approval via `set_config_option mode accept-edits\|bypass` (`acp/devin.ts:144-154`); drop persistent `allow_always` (`:81-91`); refuses `session/new` until `authenticate` (`:26`) |
| OMP `ompAgent` (`acp/omp.ts:40`) | `omp acp` (`acp/omp.ts:59`) | `npm install -g @oh-my-pi/pi-coding-agent` (`acp/omp.ts:49-58`) | PATH; version must match `/\bomp\//i` (`acp/omp.ts:45`) | `omp login` or `~/.omp/agent/models.yml`; ACP method `agent` if offered (`acp/omp.ts:48, 66`) | None (always true) (`acp/omp.ts:68`) | `set_config_option model` plus variants (`acp/omp.ts:63-64`) | Discovery sets `PI_CODING_AGENT_SESSION_DIR` to a temporary folder (`acp/omp.ts:27-37`) |
| Mistral Vibe `mistralVibeAgent` (`acp/mistral-vibe.ts:138`) | `vibe-acp` (`acp/mistral-vibe.ts:160`) | `curl -LsSf https://mistral.ai/vibe/install.sh \| bash`; Windows `uv tool install mistral-vibe` (`acp/mistral-vibe.ts:149-156`) | PATH, `~/.local/bin` | ACP `authenticate {methodId:"browser-auth"}`, the CLI opens the browser itself (`acp/mistral-vibe.ts:7-11, 164-184`); or `MISTRAL_API_KEY` | Env key, else `whoami_cache.json` and the macOS keychain (DO NOT COPY) (`acp/mistral-vibe.ts:53-79`) | `set_config_option model` plus `thinking` (`acp/mistral-vibe.ts:186-188`) | `set_mode ask` every turn (`acp/mistral-vibe.ts:205-224`); close the session before a live `session/load` (`:190`); `-32000 Missing API key` means signed out (`:7-8`) |
| DeepSeek Harness `deepseekAgent` (`acp/deepseek.ts:340`) | `dsh --profile acp [--patch <file>]` (`acp/deepseek.ts:375-379`) | `npm install -g @deepseek-ai/dsh`, Node 24.9.0 or newer (`acp/deepseek.ts:343, 349-359`) | PATH | `DEEPSEEK_API_KEY`; no authMethods (`acp/deepseek.ts:6-8, 414`) | Env key, else parses `~/.dsh/.credentials.yaml` and `.env` (DO NOT COPY) (`acp/deepseek.ts:86-128`) | `set_config_option model` with JSON-pair values (`acp/deepseek.ts:57-75`) | `session/resume`, not load (`acp/deepseek.ts:9-10, 404`); permission requests carry only `toolCallId`, merge details from `tool_call` updates (`:380-399`); restart instead of resuming an active session (`:405-407`) |
| Antigravity `antigravityAgent` (`drv/antigravity.ts:172`) | `<antigravity\|agy.exe> acp --gemini-dir <profile> --app-data-dir antigravity-acp` (`drv/antigravity-acp.ts:789-790`) | App-managed download with sha512 check, minimum 1.5.1 (`drv/antigravity-cli-release.ts:13-30`); also `%LOCALAPPDATA%\agy\bin` | App data folder or a custom path (`drv/antigravity-runtime.ts:104-105, 264-273`) | `<exe> acp --login ...` prints a Google OAuth URL, the user pastes the code (`drv/antigravity-native-login.ts:35-37, 136-170`); turns never send authenticate (`drv/antigravity.ts:258`) | ACP probe: `-32000 Authentication required` means signed out (`drv/antigravity-native-status.ts:68-91`). Clean | `set_config_option model` plus variants; `AGY_ACP_DEFAULT_MODEL` (`drv/antigravity.ts:189-194`) | `session/resume` (`drv/antigravity.ts:196`); advertises `fs/*` (`:212`); system prompt via `_meta.antigravity.systemPrompt.append` (`drv/antigravity-acp.ts:753-771`); strips HTML-escaped ampersand tokens from text (`drv/antigravity.ts:84-106`) |
| Custom ACP `customAcp` (`acp/custom.ts:19`) | `config.cli` is the whole command, split without a shell (`acp/custom.ts:6, 41-47`) | Not applicable | PATH or a full path | None; the user signs in from a terminal first | None (always true) (`acp/custom.ts:31-33`) | Discovery, then `set_config_option model` or legacy `session/set_model`; `agent-default` sends nothing (`acp/session-model-controls.ts:93-114`) | Optional `steer: true` sends `/steer <text>` (`acp/custom.ts:44, 50`); env from the instance `environment` |

## 2. ACP method set and order

Transport: JSON-RPC 2.0, one JSON object per line on stdio. Write
`json.dumps(obj) + "\n"`; decode stdout as UTF-8 across chunk boundaries,
split on newlines, skip non-JSON lines (`acp/host.ts:163-181, 252-257`).
Request ids are increasing integers. A message is a response, an
agent-to-client request or a notification depending on which of `id`,
`method`, `result`, `error` it carries (`acp/host.ts:369-386`).

1. Spawn `<cli> <args>` with the process env plus the engine's own env and the
   augmented PATH. Strip other providers' keys so a stray key cannot switch a
   subscription CLI onto API billing (`acp/core.ts:333-343`;
   `server/credential-env.ts:91-113`).
2. `initialize`, once per process, timeout 300 s:
   `{protocolVersion: 1, clientInfo: {name, version}, clientCapabilities:
   {fs: {readTextFile, writeTextFile}, terminal: false, _meta?}}`
   (`acp/core.ts:1077-1094`). Advertise `fs` only when the client really
   serves files, and always `terminal: false`. Read `authMethods`,
   `agentCapabilities.promptCapabilities.image`,
   `sessionCapabilities.close|delete|fork` and `mcpCapabilities.http`.
3. `authenticate {methodId, _meta?}`, once per process, only when the engine
   has a method to pick and is not already signed in; retry once on a
   transient error (`acp/core.ts:1095-1110`; `acp/rpc-error.ts:43-55`).
4. Refuse an image turn when the agent did not advertise image input
   (`acp/core.ts:1111-1119`).
5. Session: `session/load` (or `session/resume`) with
   `{sessionId, cwd, mcpServers}`, timeout 120 s, dropping replayed updates
   marked `_meta.isReplay`; fall back to `session/new` on "Session not found"
   (`acp/core.ts:686, 1136-1161`; `acp/rpc-error.ts:57-69`). Otherwise
   `session/new {cwd, mcpServers}`, timeout 300 s, retried once
   (`acp/core.ts:1185-1189`). `mcpServers` entries are stdio
   `{name, command, args, env: [{name, value}]}` or
   `{type: "http", name, url, headers: [{name, value}]}`
   (`drv/turn-mcp.ts:90-92`). Read `sessionId`, `models`, `configOptions`,
   `modes`.
6. Model: `session/set_config_option {sessionId, configId: "model", value}` or
   legacy `session/set_model {sessionId, modelId}`; confirm the echoed
   `currentValue` (`acp/session-model-controls.ts:93-120`).
7. Engine-specific setup: `session/set_mode`, `session/set_model` or
   `session/set_config_option` (`acp/core.ts:1224-1252`). Approval levels map
   to advertised mode ids (`acp/session-modes.ts:13-21`).
8. Effort: `session/set_config_option` on the select named `effort`,
   `reasoning_effort`, `thought_level` or `thinking` (`acp/config-options.ts:41-52`).
9. `session/prompt {sessionId, prompt: [{type: "text", text}, {type: "image",
   data, mimeType}, ...]}`. Trip after 15 minutes of total silence; any
   inbound line resets the timer (`acp/quiet-status.ts:17-23`). Result
   `{stopReason}`: `end_turn` is success, `cancelled` is a stop, anything else
   is a failure (`acp/core.ts:1318-1330`).
10. `session/update` kinds during a prompt: `agent_message_chunk`,
    `agent_thought_chunk`, `tool_call`, `tool_call_update`, `plan`,
    `usage_update`, `session_info_update`, `available_commands_update`,
    `current_mode_update`, `config_option_update` (`acp/core.ts:687-780`).
11. Agent-to-client requests. `session/request_permission`: pick `allow_once`
    (else any `allow*`) or the matching reject; answer
    `{outcome: {outcome: "selected", optionId}}` or
    `{outcome: {outcome: "cancelled"}}`; never guess; deny after 15 minutes
    without an answer (`acp/core.ts:565-583, 640-661`).
    `fs/read_text_file` and `fs/write_text_file` only for absolute paths inside
    the working folder, under 8 MiB (`acp/client-file-request.ts:9-55`).
    Vendor question methods (`_x.ai/ask_user_question`, `cursor/ask_question`).
    Answer anything else with -32601 so the agent never blocks
    (`acp/core.ts:558-561`).
12. Stop: `session/cancel {sessionId}` notification; if no result within 5 s,
    close or kill (`acp/core.ts:420-438, 1033-1046`).
13. `session/close` when a session ends, if advertised; `session/delete` for
    discovery sessions (`acp/core.ts:408-410`; `acp/session-delete.ts:6-18`).

The shortest complete sequence to copy is OpenMausBot's one-shot runner:
`initialize`, `authenticate`, `session/new`, `set_config_option`,
`session/prompt` (`acp/background-text.ts:206-252`).

## 3. Port or skip

Port, for every ACP engine: strip foreign provider keys; fail-closed
permissions and an answer to every agent request; drop replayed updates;
confirm model, effort and mode changes by the echoed value; cancel then kill
after 5 s; the silence watchdog; the missing-session fallback.

Port, per engine: the Quirks column of the table above, plus for Claude Code
the per-turn cost as the difference of `total_cost_usd`
(`drv/claude.ts:1491-1495`), skipping `task-notification` results
(`:1475-1476`) and gating flags on `claude --version`
(`drv/claude-cli-version.ts:8-20`); for Codex the `initialize`,
`initialized`, `thread/start` or `thread/resume`, `turn/start` sequence
(`drv/codex.ts:1173-1178, 1256-1345`), buffering events that arrive before the
`turn/start` reply (`:614-626`), treating `error` with `willRetry` as a note
(`:1100-1104`), `turn/interrupt` then kill (`:646-666`), and all three approval
fields on every call (`drv/codex-approval-config.ts:56-57`).

Skip (OpenMausBot-only): shared ACP processes and folder ownership, engine
admission and process budgets, Cloud busy-start retries, startup recovery,
tool-scope learning, its own MCP over HTTP, local-model config writers,
status-log watches, perf clocks, native logs, usage-limit wording hooks,
session-log token counting, Claude keep-warm, prestart and guest mode, Codex
warm pools, launch slots and shared homes.

## 4. Sign-in checks: ask the CLI, never read its files

| Engine | OpenMausBot reads (DO NOT COPY) | Ask the CLI instead |
|---|---|---|
| Claude Code | `plan-usage.ts` reads the token for a usage meter (`server/plan-usage.ts:687-772`) | `claude auth status --json` |
| Codex | `auth.json` before `login status` (`drv/codex-login.ts:60-75`) | `codex login status`, or app-server `account/read` |
| Grok | stats `auth.json` (`acp/grok-sign-in.ts:41-47`) | `grok models`, or an ACP probe |
| Gemini | `oauth_creds.json` exists (`acp/gemini.ts:20, 26`) | ACP probe |
| Kimi | parses `credentials/kimi-code*.json` (`acp/kimi.ts:28-96`) | ACP probe, `-32000 Authentication required` |
| Droid | `auth.v2.*` exist (`acp/droid.ts:13-21`) | ACP probe |
| OpenCode | parses `auth.json` (`acp/opencode-go.ts:472-508`) | model discovery or ACP probe |
| Hermes | reads `~/.hermes/.env` (`acp/hermes.ts:186-195`) | `session/new` model list |
| Cline | parses `providers.json` tokens (`acp/cline.ts:22-60`) | ACP probe |
| Command Code | reads `auth.json` `apiKey` (`acp/command-code.ts:30-46`) | ACP probe, `-32000 Not authenticated` |
| Kiro | SQL on `auth_kv` (`acp/kiro.ts:36-56`) | ACP probe |
| Devin | `credentials.toml` exists (`acp/devin.ts:35-46`) | ACP probe, `-32000` |
| Mistral Vibe | `whoami_cache.json`, keychain (`acp/mistral-vibe.ts:53-79`) | ACP probe, `-32000 Missing API key` |
| DeepSeek | `.credentials.yaml`, `.env` (`acp/deepseek.ts:86-128`) | `DEEPSEEK_API_KEY` that OpenAlgo holds itself, or an ACP probe |
| Antigravity | `acp_token.json` exists (`drv/antigravity-acp.ts:333-345`) | ACP probe, ACP `logout` |

Already clean: Claude Code (`claude auth status --json`), Cursor
(`cursor-agent status --format json`), Copilot and Antigravity native (ACP
probe). Qwen, OMP and custom ACP have no check.

The standard probe for every ACP engine: spawn the CLI, `initialize`, then
`session/new {cwd: <temporary folder>, mcpServers: []}`. A `-32000` login
refusal means signed out. Then `session/close` or `session/delete` and stop
the process (`drv/antigravity-native-status.ts:68-91`;
`acp/copilot.ts:148-173`). Devin is the exception: it refuses `session/new`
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
| OpenCode | | | | | |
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
| Antigravity | | | | | |
| Custom ACP | | | | | |
