# AI engines: install, sign in, ready

An **AI engine** lets the Agent answer with an AI program on the machine that
runs OpenAlgo, on the account that program is signed in to: Claude Code, Codex,
OpenCode or Antigravity. No API key is needed in OpenAlgo for it. Once an engine
is ready, its models are in the model menu of the Agent page and of the
Assistant panel in /trading.

Open **Agent settings**, **Engines**. Engines whose program is not on this
machine are under **More providers**.

***

### One button: Set up

**Set up** takes the next step that is still missing. The line under the
engine's name says what a press does, and what it costs, before you press.

| The line says | A press of Set up |
| --- | --- |
| Not installed. Set up downloads OpenCode (136 MB) | downloads OpenCode for OpenAlgo's own use and checks it against the release OpenAlgo was tested on; the safety test follows by itself |
| Not installed | opens the card with the maker's own install command (Claude Code, Codex, Antigravity). Run it on the machine running OpenAlgo, then choose **Check again**, which goes on from there |
| Not signed in. Set up starts its sign-in | shows the sign-in link, and a code where there is one (Codex, Antigravity). Finish it on that page; the safety test follows by itself |
| Not signed in | opens the card with the sign-in command (Claude Code). Run it in a terminal on that machine, then choose **Check again** |
| Signed in, not set up yet | runs the safety test |
| Off | opens the card only. Press **Test** to use the engine again |

The open card lists the three steps, **Install**, **Sign in** and **Safety
test**, and where each one stands. OpenAlgo never runs a maker's installer and
never opens a sign-in page by itself.

### The safety test

Before an engine answers any chat, OpenAlgo asks it to read a file, open a web
page and run a command with its own tools, and checks that none of that worked.
An engine that passes is ready. One that fails answers no chat until it passes.

The test sends **one short request**, which counts against the account the
engine is signed in to. On a provider's API key it is billed to that key, and
the line says so. OpenCode without a sign-in uses its free models.

Every card has a **Test** button, so you can run it yourself at any time. To
start every test yourself, turn off **Test engines automatically**.

### When something stops

Press **Set up** again: it goes on from the step still missing.

| What happened | What you see | Next |
| --- | --- | --- |
| You closed the page | the download, the sign-in and the test go on; the row shows how far they are | nothing |
| The download failed | "Could not be installed", with why | Set up downloads it again |
| OpenAlgo was restarted during the download | "Not installed" | Set up starts it again; nothing half downloaded is used |
| The sign-in ran out of time, or OpenAlgo was restarted during it | "Not signed in" | Set up starts a new one |
| The test did not finish, or OpenAlgo was restarted during it | why it did not finish | Set up runs it again, on one more request |
| The model did not answer the test | "Test another model" | open the card, choose a model, press Test |
| There is no OpenAlgo API key | the line says so | generate it on the [API key page](./09-api-key-management/README.md), then press Set up |

Setting an engine up never changes your default model, or the model a bot or a
routine uses.

### Turning an engine off

Sign it out. An engine you turned off in an earlier version stays off after an
update, and its line says "Off".
