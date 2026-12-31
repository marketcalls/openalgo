# Grok Build SDK: the Agent on a Grok Build plan

**Grok Build SDK** lets the Agent answer on your paid Grok Build plan, through
Grok Build's own SDK. It is one of the Agent's engines, in Agent settings,
Engines, beside Claude Code, Codex, OpenCode and Antigravity, and it runs
everywhere an engine runs, the /charts Assistant panel included.

It is not **Grok Build**, the engine that runs xAI's `grok` CLI with a
SuperGrok sign-in. The two are separate engines with separate sign-ins and
models; using one changes nothing in the other.

***

### What you need

1. **A paid Grok Build plan.** Grok Build refuses every app on a Free account,
   the one a SuperGrok subscription brings included. OpenAlgo says
   "Grok Build SDK needs a paid Grok Build plan" when the account cannot run
   it; see [grok.com/pricing](https://grok.com/pricing).
2. **Windows (x64) or Linux (x64 or arm64, glibc).** OpenAlgo's Docker image
   is Linux (glibc), so it can run there too. **Linux needs kernel 6.7 or
   newer**, also on the machine that runs Docker; Ubuntu 22.04 and Debian 12 do
   not start with it. Alpine and Windows on Arm are not
   offered: the Engines page says Grok Build SDK is not available on this
   system. **Not on macOS in this release:** see [Where it runs](#where-it-runs).
   **On Windows it does not start yet:** the boundary described there is
   stricter than Grok Build's own package can run in, so the sign-in or the
   first turn stops with a message. Use it on Linux or in Docker for now.
3. **Internet access from the machine running OpenAlgo** to
   `files.pythonhosted.org` and, on Windows, `www.python.org` (the install),
   `cursor.com`, `api.cursor.com` and `api2.cursor.sh` (the sign-in, the
   account and every turn).

***

### Install

Open Agent settings, Engines, **Grok Build SDK**, and choose **Install Grok
Build SDK 1.6.1**. OpenAlgo downloads the `cursor-sdk` package for your machine
from PyPI (about 50 to 60 MB), checks it against the sha256 it was tested
with, and keeps it in its own engines folder. On Windows the same click also
downloads a Python of the engine's own (Python 3.14's embeddable build from
python.org) and the six small packages the SDK needs from PyPI, about 13 MB
more, each checked the same way; the button shows the whole size. The
engine's turns run on that Python, inside the boundary described under
[Where it runs](#where-it-runs).

- Windows: `%LOCALAPPDATA%\OpenAlgo\engines\programs\grok_build\1.6.1`
- Linux: `~/.local/state/openalgo/engines/programs/grok_build/1.6.1`
- Docker: `~/.local/state/openalgo/engines/programs/grok_build/1.6.1` in the
  home volume, so it stays when you pull a new image. The published image does
  not contain the package, because cursor-sdk is Cursor's proprietary
  software: Install downloads it there as on any other system.

Before every sign-in and every turn OpenAlgo checks each file of the package
against the list the package was published with, and the list against the one
OpenAlgo tested. If a file was changed, added or removed, the engine does not
start and asks you to install it again.

The package is Cursor's own and not open source, so OpenAlgo never ships it in
its repository or installer. Nothing is installed into OpenAlgo's Python
environment: the package stays in that folder and only the Agent's Grok Build
SDK turns use it. It brings its own Node.js, which OpenAlgo checks again
before each use and never puts on any other program's path.

***

### Sign in

1. Choose **Sign in to Grok Build SDK**. OpenAlgo shows a link to
   `cursor.com/loginDeepControl`.
2. Open it in any browser, on any device, and sign in with your Grok Build
   account.
3. Come back. Within a few seconds the row reads Checking safety, then Ready
   once the safety test (below) has passed.

The link works for 20 minutes; **Cancel sign-in** stops it at once. One
sign-in runs at a time.

The sign-in runs the SDK's code, so it runs inside the same boundary as a turn
(see [Where it runs](#where-it-runs)), with a folder of its own and only ports
53 and 443, after the same checks. On a machine that cannot hold that
boundary, such as Linux before kernel 6.7 or a Mac, the
Engines row says so in place of Install and Sign in, before anything is
downloaded.

Signing in makes a Grok Build API key named **OpenAlgo** on your account. It
is valid for **90 days**. OpenAlgo seals it in its vault (the same one that
holds your provider keys and the ChatGPT sign-in) and never writes it to a
file, a log or an environment variable; each turn hands it to the engine once,
over its private pipe. From 7 days before it ends, the row asks you to
**Sign in again**; once it has ended, the row and the Agent say "OpenAlgo's
Grok Build sign-in has ended" and ask for a new sign-in.

***

### Sign out

**Sign out** deletes the key OpenAlgo holds. It shows whenever OpenAlgo holds
a key, also one that has ended or that Grok Build refused, and after you
remove the package. The key itself stays valid at
Grok Build until it ends: to end it now, delete the key named OpenAlgo on
[Grok Build's API keys page](https://cursor.com/dashboard?tab=integrations).

***

### Remove

Deleting a chat deletes its working folder and what Grok Build kept for it,
and on Windows its app container. When OpenAlgo starts, it deletes the app
containers of chats that are gone.

To remove Grok Build SDK itself, open its row's **Details** and choose
**Remove Grok Build SDK**. OpenAlgo deletes the package and its Python, then
the working folders, homes and sign-in folders of this install's Grok Build
chats and, on Windows, their app containers. Remove waits until no Grok Build
SDK chat is answering and no sign-in is running, and while it runs no chat,
sign-in or install of it starts.

If another OpenAlgo install under the same account still has Grok Build SDK
chats, Remove keeps the package for it and the row says so; that install's
chats are never touched. Your chats in OpenAlgo stay, and so does the
sign-in: choose **Sign out** to delete the key as well.

***

### What it may do

The same as every engine: only OpenAlgo's own tools. Each turn starts the
SDK's local agent with:

- its built-in tools off (no shell, no file reads or edits, no web), and of
  its MCP tools only the two that list and call OpenAlgo's tools (no MCP
  resources, no MCP sign-in);
- OpenAlgo's tools as its one MCP server;
- no Cursor settings, rules or MCP servers read from disk, and a home folder
  of OpenAlgo's own;
- every tool approval the SDK asks for refused, and the run ended, unless it
  is a call of one of the OpenAlgo tools that chat offers, by its exact name.

Grok Build SDK chats get **no order tools**, as with Antigravity: it can read
quotes, positions, holdings and the rest, but it cannot place, modify or cancel
an order, even with trading on. An order waits for your approval in OpenAlgo,
and the SDK does not say how long it waits on a tool call, so OpenAlgo never
offers it one. To act
on its answer, place the order yourself or use an engine that offers order
tools.

The **safety test** runs by itself once you sign in, with one short request
on your account, and the engine is ready for chats when it passes. If the SDK
ever runs a tool of its own, OpenAlgo stops the reply, and the engine answers
no chat until it passes the test again. Grok Build's model names its tools for the test; it passes only when
they are OpenAlgo's tools and the two that list and call them,
`GetDynamicTools` and `CallDynamicTool`. The SDK also always lists an MCP
sign-in tool, `mcp_auth`, under OpenAlgo's tools; the test accepts it there
because it is never run: OpenAlgo refuses it, and a call of it stops the
reply as a breach. Any other name, such as `FetchMcpResource`, or `mcp_auth`
under any other server, fails the test.

#### Where it runs

The SDK starts a local agent of its own, and that agent can read files on
the machine without asking OpenAlgo. So OpenAlgo runs Grok Build SDK, its
sign-in included, inside a boundary the operating system enforces, and never
without it:

- **Windows:** each conversation's turns run in a Windows app container of
  their own (the kind Store apps run in). It may read the engine's own
  program folder, read and write that conversation's working folder and a
  home beside it, and reach the internet. It cannot read your user folder,
  OneDrive, other drives, OpenAlgo's folder, its `.env`, database or key
  vault, another conversation's folder, or your part of the registry
  (`HKEY_CURRENT_USER`, where your environment variables and settings
  live). It is a less privileged app container, which the entries for every
  app package do not let in, and it runs under a copy of your Windows
  sign-in in which your own account is switched off, so nothing that only
  your account may open is open to it. It runs on a desktop of its own, so it
  cannot see your screen, your windows or what you type, and it may not use
  the clipboard. It cannot reach services on this computer, OpenAlgo's
  included, other than OpenAlgo's tools for that turn, and it cannot start
  any program beyond the SDK's own two.
- **Linux, and OpenAlgo's Docker image:** each turn runs under Landlock and a
  seccomp filter, set by the Linux kernel. It may read the system's programs
  and libraries, OpenAlgo's Python and the engine's own program folder, read
  and write that conversation's working folder and a home beside it, and
  connect over TCP to port 443 on the internet, to the name server on port
  53 (name lookups go by TCP) and to OpenAlgo's tools for that turn.
  It cannot read your home folder, OpenAlgo's folder, `.env`, database or key
  vault, another conversation's folder or `/proc` (so not OpenAlgo's
  environment either), connect to any unix socket (Docker's, an SSH agent's,
  or any other), send UDP or open any socket other than TCP (TCP Fast Open
  included, which would connect past Landlock), connect to
  another port on this computer (443 and 53 excepted, see the limits
  below), or start any
  program but OpenAlgo's Python and the SDK's Node.js, not even a shell. It
  cannot change any file's permissions, owner, extended attributes or dates,
  nor the limits or priority of another process, and it holds no
  administrator right, even where OpenAlgo runs as root (in Docker, for
  one). This needs **Linux kernel 6.7 or newer** with Landlock switched on; on an older
  kernel the turn is refused in a plain sentence, and the other engines
  still work.
- **macOS: not in this release.** OpenAlgo built the same boundary with
  macOS's own sandbox (`sandbox-exec`). It keeps the engine away from your
  files, your keychain, the clipboard and other apps, but a program inside it
  can still read how your other programs were started: their command lines
  and environment, where keys often sit. No rule of that sandbox closes it,
  so OpenAlgo does not run Grok Build SDK on a Mac, and the Engines row says
  "Grok Build SDK is not available on a Mac yet" with that reason. The other
  engines still work.

Before each turn, from inside the boundary, the engine checks that it cannot
read OpenAlgo's `.env`, database, key vault and folder, your user folder, and
another conversation's folder; on Windows also that it cannot open your
part of the registry (`HKEY_CURRENT_USER\Environment` and
`HKEY_CURRENT_USER\Software`) and that it can still connect to itself on
this computer, which it needs to reach Grok; on Linux also that it cannot connect
to a unix socket or a port on this computer outside its own, send UDP, or
read OpenAlgo's process under `/proc`. If any one of them is readable, or a check
cannot run, the turn does not start and the Agent says which one in a plain
sentence. There is no setting to skip the boundary or the check.

- If OpenAlgo itself is installed under a folder that every app may read,
  such as `C:\Program Files`, the check finds OpenAlgo's files readable and
  refuses. Move OpenAlgo to a folder of your own, such as one under your
  user folder or `D:\OpenAlgo`.
- If the conversation's working folder is inside a git repository, the turn
  is refused, because the engine would send that repository's file names and
  branch to Grok Build.
- **Windows:** OpenAlgo must run under a Windows sign-in of its own, as it
  does when you start it from your desktop. Run as a service, a scheduled
  task or under another account, it may have none to give the engine, and
  the turn is refused in a plain sentence.

Systems the boundary was checked on. A row says "checked" only where OpenAlgo's
own tests ran there; the others follow from the kernel version alone.

| System | Grok Build SDK | How we know |
| --- | --- | --- |
| Ubuntu 24.04, x64 and arm64 (Landlock ABI 8) | Runs inside the boundary; signals stay inside | Checked on GitHub's runners |
| OpenAlgo's Docker image on that host, arm64 | Runs inside the boundary | Checked in the image |
| Windows 11 | Runs inside its app container | Checked with the real engine |
| macOS | Not in this release: inside macOS's sandbox a program can still read your other programs' command lines and environment | Checked on GitHub's runners |
| Linux kernel 6.7 to 6.11 (Landlock ABI 4 or 5) | Runs inside the boundary; it could still signal your other programs | Kernel version |
| Linux kernel before 6.7, for example Ubuntu 22.04 (5.15), Debian 12 (6.1), RHEL 9 (5.14) | Refused in a plain sentence; the other engines still work | Kernel version |

Known limits of the boundary, written down rather than hidden:

- The engine can reach the internet, so whatever is in the conversation and
  in its own working folder can leave this computer. It cannot read other
  files, OpenAlgo's data or keys, or reach other programs on this computer or
  your network, with the exceptions below.
- **Windows:** it may also send UDP to the internet. It cannot reach this
  computer, other than OpenAlgo's tools for the turn. Windows keeps it off
  your local network only where that network is marked **Private**: on a
  network Windows marks **Public** (often the default for a new Wi-Fi), it
  can reach other devices on that network, such as a router's page or a
  printer, on any port. Mark your home or office network Private in Windows
  Settings, Network and internet.
- **Windows:** its desktop of its own sits on the window station Windows
  gives your sign-in session for sandboxes, which browsers use too. That
  station keeps two entries until you sign out of Windows, one for the
  engine's own capability and one for your sign-in session; they let in only
  to connect, not to read the screen or the clipboard, list desktops or make
  one.
- **Windows:** Windows starts Python and its network library in a less
  privileged app container only with the `registryRead` capability, so the
  engine holds it. It lets the engine read the machine-wide part of the
  registry that every app package may read (`HKEY_LOCAL_MACHINE`: for
  example the list of installed programs and the sign-in settings), but not
  your own part, which the switched-off account keeps closed.
- **Windows:** the engine's program folders (its Python, the SDK and
  OpenAlgo's adapter) can be read by every account on this computer: they
  hold public program code only, nothing of a conversation, and the engine
  itself may not change them.
- **Linux:** the kernel's rules name ports, not addresses, so it can
  reach port 443 at any address, this computer and your local network
  included: for example OpenAlgo itself where nginx serves it on 443, or a
  router's page. It meets them as any visitor would, outside any login, so it
  cannot sign in to OpenAlgo or use its keys; a service on 443 that answers
  without a login answers it too. The same holds for TCP port 53, where it
  looks names up.
- On a Linux kernel before 6.12 it could still send a signal, such as one
  that ends a program, to your other programs that run as the same user;
  from 6.12 the kernel keeps signals inside the boundary.
- On Linux it may see whether a path exists, its size and its dates,
  though not its contents or a folder's listing.

Every engine tells its provider the folder it works in. On Windows that
folder is under `%LOCALAPPDATA%\OpenAlgo\engines`, so the path the provider
sees includes your Windows account name; the folder's own name is a random
looking code that says nothing about the conversation.

#### If cursor-sdk 1.6.1 leaves PyPI

This release of OpenAlgo installs cursor-sdk 1.6.1 and no other version. If
Cursor removes that version from PyPI:

- a new install fails, saying the download failed (usually with HTTP 404);
  nothing is half installed, and nothing else in OpenAlgo changes;
- an install that is already on your machine keeps working, in Docker too,
  where it is in the home volume;
- a later OpenAlgo release that pins a new version installs that one instead.

OpenAlgo never falls back to another version or another source.

***

### Telemetry

The SDK reports usage to Cursor, Grok Build's provider, under your key: when a
run is created and completes, how long it took to send, when its local agent
starts, and errors. It also fetches Cursor's feature settings. OpenAlgo cannot
switch this off. Your messages go to Grok Build to be answered, as with any
engine.

***

### Troubleshooting

| What you see | What to do |
|---|---|
| Grok Build SDK needs a paid Grok Build plan | Upgrade at grok.com/pricing, or sign in with another account. |
| Grok Build refused OpenAlgo's sign-in | The key was deleted or has ended: sign in again. |
| The sign-in link expired | Start sign-in again for a new link. |
| A sign-in link that is not on its vendor's own site | Cancel and try again; OpenAlgo shows only `cursor.com/loginDeepControl` links. |
| The Grok Build sign-in is saved but does not open | The vault key on this machine changed; sign in again. |
