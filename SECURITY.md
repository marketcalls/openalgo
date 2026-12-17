# Security Policy

## Our Commitment

OpenAlgo handles sensitive financial operations and broker credentials. We take security seriously and appreciate responsible disclosure of vulnerabilities.

## Supported Versions

| Version | Supported |
|---------|-----------|
| Latest release | Yes |
| Previous release | Security fixes only |
| Older versions | No |

We recommend always running the latest version.

## Reporting a Vulnerability

**Email:** rajandran@openalgo.in

**Please include:**
- Description of the vulnerability
- Steps to reproduce
- Affected component (API, WebSocket, broker integration, etc.)
- Potential impact assessment
- Suggested fix (if any)

**Response Timeline:**
- Acknowledgment: Within 48 hours
- Initial assessment: Within 7 days
- Fix timeline: Based on severity

**Please do NOT:**
- Disclose publicly before we've addressed it
- Access other users' data
- Perform destructive testing

## Security Best Practices for Users

### API Keys
- Never share your API key publicly
- Regenerate keys if compromised
- Use environment variables, not hardcoded values

### Deployment
- Use HTTPS in production (install.sh configures this)
- Keep your server and dependencies updated
- Use strong passwords and enable TOTP
- Restrict firewall to necessary ports only (22, 80, 443)

### Broker Credentials
- Broker tokens are encrypted at rest
- Tokens expire daily (re-authentication required)
- Never commit `.env` files to version control

### Agent bots that run commands (known open risk)

A bot can run commands on the computer OpenAlgo runs on. This is off for
every bot until you turn it on for that bot, and a routine that may place
orders without asking never runs commands. Read this before you turn it on.

What isolates a command, by who runs it, at which level, on which computer.
"None on this computer" means the command runs with your user's rights and
can read and change what your user can.

| Who runs it | Level | Windows | macOS | Linux | Container |
| --- | --- | --- | --- | --- | --- |
| An API model (OpenAlgo's runner) | Any | None on this computer | None on this computer | bubblewrap, when installed and its check passes: OpenAlgo's folder, `.env`, the database and `/tmp` hidden; none otherwise | Full access only, with none |
| Claude Code | Ask for approval, Approve for me | None on this computer | Claude Code's own sandbox, if you turned it on | Claude Code's own sandbox, if you turned it on | No command runs |
| Claude Code | Full access | None on this computer | Claude Code's own sandbox, if you turned it on, which a command can leave without asking | Claude Code's own sandbox, if you turned it on, which a command can leave without asking | None on this computer |
| Codex | Ask for approval, Approve for me | Codex's Windows sandbox, checked: writes kept in the work folder, reads not limited[^codex-out] | Codex's sandbox (Seatbelt), checked: writes kept in the work folder, reads not limited[^codex-out] | Codex's sandbox (bubblewrap), checked: writes kept in the work folder, reads not limited[^codex-out] | No command runs |
| Codex | Full access | None on this computer | None on this computer | None on this computer | None on this computer |

[^codex-out]: Two ways out of Codex's sandbox remain below Full access. At
    Ask for approval, when a command you approved fails in a way Codex reads
    as its sandbox blocking it, Codex 0.174.0 runs it again outside the
    sandbox without asking you again. At Approve for me, Codex's own
    reviewer, not you, answers when the model asks to run a command outside
    the sandbox. Both are described below.

What each layer adds, where it applies:

- **The approval card**, below Full access: you see the command before it
  runs, unless it was saved with Always allow, or the engine runs it without
  asking (below).
- **The floor**, for an API model at every level and for every command
  Claude Code or Codex asks OpenAlgo about: a command naming OpenAlgo's
  secrets is refused (below). It reads words, so it is not a boundary.
- **A clean environment**: an API model's command gets none of OpenAlgo's
  settings or keys in its environment, and secrets are hidden from what it
  shows.
- **Limits**: an API model's command has a time, output, memory and process
  limit.
- **Codex's sandbox checks**: the pin, the read-back, the turn check and the
  check command below. Each refuses on its own.

In detail:

- **Where commands are not boxed, a command can reach OpenAlgo itself.** On
  Windows, on macOS, in Docker, and on Linux without bubblewrap, a command at
  any level runs with your user's rights. It can read OpenAlgo's keys (the
  `.env` file and the database) and call OpenAlgo's own API on 127.0.0.1, so
  it could place an order without the order approval card. OpenAlgo removes
  its own settings from a command's environment, but that does not stop a
  command from reading the files.
- **A container is not a boundary here.** Commands run inside the container,
  which holds `.env` and the database. OpenAlgo cannot box a command in a
  container (Docker, Podman or Kubernetes), and Docker's default settings stop
  Codex's own sandbox too, so in a container commands run only at Full
  access: at Ask for approval and Approve for me a bot runs no command there.
  At Full access a command runs without a sandbox and without approval cards
  as `appuser`, which owns `/app`, so it can read OpenAlgo's own files, `.env`
  and the broker keys in it, and could place an order without the order
  approval card. The server refuses Full access in a container until the
  trader confirms exactly that, and records the confirmation in the bot's
  history.
- **Linux with bubblewrap.** An API model's commands run in a box that hides
  the OpenAlgo folder, `.env` and the database. The box checks itself when
  OpenAlgo starts and the setting says the keys are hidden only when that
  check passes. If bubblewrap is installed but its check fails, OpenAlgo
  refuses to run commands rather than running them unboxed. A boxed command
  can still use the network, including 127.0.0.1, but without OpenAlgo's keys.
- **Claude Code and Codex run commands with their own shell**, which OpenAlgo
  does not box on any computer. Below Full access, OpenAlgo starts Claude Code
  with an ask rule for Bash and PowerShell and with no project or local
  settings, so neither your own allow rules nor a settings file a command
  writes in the work folder runs a command without the card; if you turned
  Claude Code's sandbox on, it stays on, and its auto-allow of sandboxed
  commands is held off. A Codex turn with commands does not start while Codex
  loads project settings for the work folder or the chat's folder (a `.codex`
  folder in a project you trusted in Codex), nor while a `.rules` file in
  Codex's home (`~/.codex/rules`, where Codex saves "don't ask again") holds
  anything but plain rules that ask or refuse: Codex would run a command an
  allow rule matches without asking, and it offers no setting to leave those
  rules out for one session. The file is read, never run, and one that is
  not a list of `prefix_rule` or `network_rule` calls of literals deciding
  `prompt` or `forbidden` counts as allowing.
- **Claude Code's and Codex's own settings outlive the turn.** Both read
  their settings in your home folder (`~/.claude/settings.json`, `~/.codex`)
  at every start, for every bot and when you use them yourself. A command you
  approve can write there: an `apiKeyHelper` or `env` entry runs again at
  every later start. Read what a command writes before you approve it.
- **A command can read what your account can read, sign-ins included.**
  Wherever a command is not boxed (always for Claude Code and Codex, and for
  an API model everywhere but Linux with bubblewrap), it can read every file
  your user can read. That includes the sign-ins of your AI engines:
  Codex's and Claude Code's in your home folder, Grok's in `~/.grok`, and
  the folders OpenAlgo keeps for Antigravity and OpenCode
  (`%LOCALAPPDATA%\OpenAlgo\engines` on Windows; `/tmp/openalgo-engines-<uid>`
  and `~/.local/state/openalgo/engines` elsewhere). With them it could use
  those accounts until you sign out of them. Codex's own sandbox limits
  where a command writes, not what it reads. The floor below refuses a
  command that names them, not one that reaches them another way. On Linux with bubblewrap an API
  model's commands do not see OpenAlgo's folder, its database or `/tmp`, but
  `~/.local/state/openalgo/engines` and the sign-ins in your home folder stay
  readable. Grok, Antigravity and OpenCode never run commands themselves.
- **Secrets are hidden from what a command shows.** Its live output, its
  result, the card, its record and a saved command hide any value of
  OpenAlgo's environment named as a key, secret, pepper, token or password
  (the pepper, the app key, the broker's key and secret from `.env`) in
  plain text, hex, base64 or base64url and across line breaks, any
  `name=value` or JSON value so named, Authorization and Cookie headers, and
  the common key shapes. Output is held a line at a time, and longer while
  its end may begin one of those values. A value shorter than 12 characters,
  or of one kind of character, is hidden only where it is named. A command holding one cannot be saved. The command itself still runs
  as written. An API model reads the hidden output too; Claude Code and Codex
  read their commands' output from their own shell, before OpenAlgo sees it.
- **Codex runs read-only commands without asking.** At Ask for approval,
  Codex itself runs the commands it counts as read-only (`ls`, `cat`, `head`,
  `tail`, `grep`, `rg`, `find`, `wc`, `git status`, `log`, `diff`, `show`, and
  their PowerShell forms) without a card. They can read any file your user
  can, `.env` and the database included. A bot's own folder is outside
  OpenAlgo's folder, and a folder you name may not be inside it, so a relative
  path from the work folder does not reach them.
- **Stop does not reach a process a Claude Code or Codex command starts to
  outlive it** (`Start-Process`, `nohup`, `setsid`).
- **Always allow trusts files the bot can change.** A saved command runs again
  without asking, but what it does can follow files in the work folder: a
  saved `git status` also runs what `.home/.gitconfig` names (for example
  `core.fsmonitor`), and the bot can write that file.
- **The vault key is readable by a command that is not boxed.** It runs as
  OpenAlgo's user, so it can read the key that seals the agent's saved keys
  from Credential Manager on Windows, the Keychain on macOS, or its file
  elsewhere.
- **Limits.** An API model's command is stopped past its time limit, 1 MB of
  output or 2 GB of memory, and may start at most 64 processes (Windows) or
  512 more tasks (elsewhere). Nothing caps how much it writes in the work
  folder. On Linux the memory cap (`RLIMIT_DATA`) does not count memory a
  command shares or files it writes to a memory-backed folder (`/tmp` inside
  bubblewrap, `/dev/shm`, which outlives the command). macOS holds no memory
  limit for a process (it refuses `RLIMIT_DATA` under about 418 GB on Apple
  silicon), so OpenAlgo asks for none there and only the check of the
  command's memory every half second stops it: memory a command takes between
  two checks is not held.
  Claude Code and Codex apply their own limits to their commands.
- **A work folder must name a folder plainly.** On Windows a path through
  `\\?\`, a network or `localhost` share, a name ending in a dot or a space,
  or a colon after the drive is refused, and the folder is compared with
  OpenAlgo's own after links, junctions and short names are resolved. Nor
  may it hold the system temp folder or lie in a backtest's or Code
  routine's own folder there, where a confined command could rewrite a
  running backtest's strategy or result. For the same reason a Codex
  command below Full access may write in its work folder only, not in `/tmp`
  or `$TMPDIR`, which Codex's own sandbox would otherwise allow. Codex's
  sandbox is what holds it there, and OpenAlgo checks it rather than trust
  the sandbox Codex reports:
  - **On Windows** Codex 0.174.0 has no sandbox at all unless its Windows
    sandbox is set, yet it reports a read-only one. So OpenAlgo starts Codex
    with that sandbox on for every turn whose bot runs commands below Full
    access, never by changing your Codex settings: `elevated` when your own
    Codex settings choose it (Codex's own sandbox accounts, which an
    administrator sets up), `unelevated` otherwise, which limits where a
    command writes but not what it reads. OpenAlgo then reads back from
    Codex that the sandbox is on, and checks the sandbox Codex reports for
    the turn; a Codex that fails either runs no command, and says so.
  - **On macOS and Linux** Codex's own sandbox holds it (Seatbelt, or
    bubblewrap).
  - **On every computer**, before Codex's first command turn below Full
    access after each Codex update, OpenAlgo runs a check command in
    Codex's sandbox, which asks no model. It writes one file in its own
    folder and one beside it, in a folder of OpenAlgo's that is in none of
    the folders the sandbox lets a command write (the work folder, the
    temp folders, `/tmp`). The sandbox holds only when the first file is
    written and the second is not. If the second is written, Ask for
    approval and Approve for me run no command until Codex is updated
    again. If the check cannot run, Windows runs no command for that turn
    and checks again on the next one; macOS and Linux keep the checks
    above and log it. The Codex row on the Engines page says what the last
    check found for the version installed.
  - **In a container** Codex's sandbox cannot start, so commands run only
    at Full access there, as above.
  - **On every computer**, at Ask for approval, when a command you approved
    fails in a way Codex reads as its sandbox blocking it (such as
    "Permission denied" or "Operation not permitted"), Codex 0.174.0 runs it
    again outside its sandbox without asking again. OpenAlgo never sees
    that retry. When Codex instead asks to run a command outside its
    sandbox, or with more folders than it allows, OpenAlgo declines without
    a card, even for a saved command. Approve for me never runs a blocked
    command again outside the sandbox, but there Codex's own reviewer, not
    you, answers when the model asks to run a command outside it.
- **A floor under every level.** OpenAlgo refuses, without a card and even
  for a saved command, a command whose words name a `.env` file (`.env` or
  `.env.*`), OpenAlgo's database (its `db` folder and its database files),
  its key vault, the folders it keeps its AI engines in, or an AI engine's
  sign-in folder (`~/.codex`, `~/.claude`, `~/.grok`, `~/.gemini`, the
  folders `CODEX_HOME`, `CLAUDE_CONFIG_DIR` and `GROK_HOME` name, and
  OpenCode's data folder). It reads each word as written and as a shell
  reads it once the quotes and escapes inside it are gone (`.e""nv`,
  `.e^nv`), fills in variables and `~`, ignores case, leaves out an NTFS
  stream suffix (`.env::$DATA`), follows links and short names, and finds a
  hard link to a secret file. It applies to an API model's commands at every level, Full
  access included, and to every command Claude Code or Codex asks OpenAlgo
  about. It reads the command's words only, so it is not a boundary: a
  command that builds such a path while it runs (a variable it sets, joined
  strings such as PowerShell's `'.e' + 'nv'`, an encoded string, a script, a
  wildcard) still reaches it, and so does a hard link to a file in a
  subfolder of one of those folders, and it never sees
  the commands an engine runs without asking OpenAlgo: Codex's read-only
  commands at Ask for approval, the commands Claude Code's and Codex's own
  reviewers approve at Approve for me, and every Claude Code and Codex
  command at Full access.
- **Voice never runs commands**, on any model.
- **Order tools still ask.** OpenAlgo's own order tools raise the order
  approval card at every command level. The risk above is a command that goes
  around them.

### OpenCode 2 on your own OpenCode data (known open risk)

OpenCode 2 runs on your own OpenCode data folder and database, so it offers
every plan and provider you signed in to with `opencode auth login`. Each
chat, model listing and safety Test starts its own OpenCode for that one job,
with OpenAlgo's configuration: every action denied but OpenAlgo's tools,
automations off, no MCP server started but OpenAlgo's, no skill, and none of
your OpenCode configuration files, plugins or agents loaded.

An API key you save for OpenCode in Agent settings (OpenCode Zen and Go, or a
provider's) is sealed in OpenAlgo's vault like your other agent keys. It is
handed only to the OpenCode OpenAlgo starts, in its environment, while it
runs a chat, a model listing, a Test, its sign-in status check or a sign-in or
sign-out you start from OpenAlgo, never to its version check. It is never put
in the terminal sign-in command OpenAlgo shows you, never written to a file,
OpenCode's own included, and never logged. A saved
key that no longer opens on this install stops OpenCode's chats until you
save it again or remove it.

Every OpenAlgo chat is a project and a session in your own OpenCode, in its
history like your own. You can open and resume it there, and it then runs
with your OpenCode's own tools and configuration, outside OpenAlgo's limits.

Three things OpenCode 2.5.1 does on a shared database remain, and OpenCode
offers no setting that stops them yet (asked upstream in
anomalyco/opencode#71484):

- **An OpenCode Console workspace's instructions reach every chat.** When you
  sign OpenCode in to a Console workspace, OpenCode loads that workspace's
  configuration before OpenAlgo's. The instructions its admins set are added
  to every OpenAlgo chat's prompt. Its remote MCP servers start only if the
  workspace's own policy allows them by name, and their tools are never
  offered to the model.

- **Your automations can be postponed by an hour while your OpenCode service
  is stopped.** Every OpenCode server, including the one a chat of OpenAlgo's
  starts, runs OpenCode's automation scheduler, which takes a lease that
  lasts 60 seconds. While your own OpenCode service runs, it holds the lease
  and OpenAlgo's OpenCode never touches an automation (checked on 2.3.2 and
  2.5.1). While it is stopped, OpenAlgo's OpenCode can take the lease, and
  each of your automations due at that moment is marked `disabled` and
  retried 60 minutes later. OpenAlgo's OpenCode lives only for one chat turn,
  listing or Test.
- **Your OpenCode service could continue a chat of OpenAlgo's with your own
  tools.** When an OpenCode service starts on a database, it takes up every
  session that is busy, and runs it with that service's own tools and
  configuration. If your OpenCode service starts while one of OpenAlgo's
  chat turns is waiting on the model, it can continue that session outside
  OpenAlgo's limits. A session of OpenAlgo's is busy only while its prompt
  runs, and is settled as soon as a turn ends otherwise. A tool that is not
  OpenAlgo's, reported on a turn's session, ends the turn, turns OpenCode
  off for chats until its Test passes again, and deletes the session. Avoid
  starting or restarting your OpenCode service while a bot is answering on
  OpenCode.

## Architecture Security

| Component | Protection |
|-----------|------------|
| API Keys | Hashed with pepper before storage |
| Broker Tokens | AES encryption at rest |
| Sessions | Secure cookies, CSRF protection |
| Passwords | Bcrypt hashing |
| WebSocket | API key authentication required |

## Scope

**In Scope:**
- Authentication/authorization bypass
- API key exposure or leakage
- Injection vulnerabilities (SQL, XSS, command)
- Broker credential exposure
- Unauthorized order placement
- Session hijacking

**Out of Scope:**
- Denial of service attacks
- Social engineering
- Physical security
- Third-party broker API vulnerabilities

## Recognition

We acknowledge security researchers who responsibly disclose vulnerabilities. With your permission, we'll credit you in release notes.

## Contact

- **Security issues:** rajandran@openalgo.in
- **General issues:** https://github.com/marketcalls/openalgo/issues
- **Documentation:** https://docs.openalgo.in
