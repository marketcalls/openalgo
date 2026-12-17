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
  command below Full access writes in its work folder only, not in `/tmp`
  or `$TMPDIR`, which Codex's own sandbox would otherwise allow.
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
