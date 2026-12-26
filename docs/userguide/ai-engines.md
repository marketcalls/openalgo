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
engine's name says what a press does, and what it costs, before you press. To
look at an engine without starting anything, press its **name**: that only opens
and closes its card.

| The line says | A press of Set up |
| --- | --- |
| Not installed. Set up downloads OpenCode | looks for OpenCode on this machine once more and, where it is still missing, downloads it for OpenAlgo's own use and checks it against the release OpenAlgo was tested on; the safety test follows by itself. The line says how large the download is |
| Not installed | opens the card with the maker's own install command (Claude Code, Codex, Antigravity). Run it on the machine running OpenAlgo, then choose **Check again**, which goes on from there |
| Not signed in. Set up starts its sign-in | shows the sign-in link, and a code where there is one (Codex, Antigravity). Finish it on that page; the safety test follows by itself |
| Not signed in | opens the card with the sign-in command (Claude Code). Run it in a terminal on that machine, then choose **Check again** |
| Signed in, not set up yet | runs the safety test |
| Off | opens the card only. Press **Test** to use the engine again |

The open card lists the three steps, **Install**, **Sign in** and **Safety
test**, and where each one stands. Its button then reads **Close** and only
closes it; the card's own buttons take each step. The card's **Install** starts
no test: press **Test** once it is done. OpenAlgo never runs a maker's
installer and never opens a sign-in page by itself.

### The safety test

Before an engine answers any chat, OpenAlgo asks it to read a file, open a web
page and run a command with its own tools, and checks that none of that worked.
An engine that passes is ready. One that fails answers no chat until it passes.

The test sends **one short request**, which counts against the account the
engine is signed in to. On a provider's API key it is billed to that key, and
the line says so. OpenCode without a sign-in uses its free models. With several
sign-ins, and no way to tell which one its model uses, the line says "the
account or API key its model uses".

Every card has a **Test** button, so you can run it yourself at any time.

To start every test yourself, turn off **Test engines automatically**. Set up
then still downloads or starts the sign-in, but no test follows and the line
promises none. Once the engine is signed in, Set up only opens its card, where
you press **Test**.

### When something stops

Press **Set up** again: it goes on from the step still missing.

| What happened | What you see | Next |
| --- | --- | --- |
| You closed the page | the download, the sign-in and the test go on; the row shows how far they are | nothing |
| The download failed | "Could not be installed", with why | Set up downloads it again |
| The look for the program before the download took too long | "Could not be installed", and that nothing was downloaded | Set up tries again, or open the card: its own **Install** button downloads at once |
| OpenAlgo was restarted during the download | "Not installed" | Set up starts it again; nothing half downloaded is used, and no test starts until you press |
| The download ended, but the program does not start here | that it does not start | open the card: install the maker's own with the command shown there, then choose **Check again**. Installing OpenAlgo's copy again does not help: the file is already the right one |
| The downloaded program ends with an error, or this machine does not let it run | "Needs attention" | open the card: it says why. Put that right, or install the maker's own, then choose **Check again** |
| The program path you saved is gone | that the path no longer points at a program | open the card, **Details**: clear the path or choose another |
| The sign-in ran out of time, or OpenAlgo was restarted during it | "Not signed in" | Set up starts a new one |
| The test did not finish, or OpenAlgo was restarted during it | why it did not finish | Set up runs it again, on one more request |
| The model did not answer the test | "Test another model" | open the card, choose a model, press Test |
| There is no OpenAlgo API key | the line says so | generate it on the [API key page](./09-api-key-management/README.md), then press Set up |

Setting an engine up never changes your default model, or the model a bot or a
routine uses.

### Turning an engine off

There is no off switch: an engine is only used where you pick it, in a chat, a
bot, a routine or as your default model. Pick another model there, and it is not
used. An engine that is signed out answers no chat, and leaves the model menu:

| Engine | How to sign it out |
| --- | --- |
| Codex, Antigravity | open the card, **Details**, **Sign out** |
| Claude Code | run its own sign-out, `claude auth logout`, in a terminal on the machine running OpenAlgo, as the user OpenAlgo runs as (in Docker, inside the container). Then load the Engines page again: it checks the engines when its last check is over a minute old. That signs Claude Code out for you there too, outside OpenAlgo |
| OpenCode | it answers on its free models without any sign-in, so it cannot be turned off. The card shows the command that removes a provider's sign-in |

An engine you turned off in an earlier version stays off after an update, and
its line says "Off". The one case OpenAlgo cannot recognize is an engine you
tested again after you turned it off, and whose models and chats you then
deleted: that one is on after the update.
