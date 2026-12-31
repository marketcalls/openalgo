# Alerts

OpenAlgo can tell you what your orders and your agent bots did on Telegram,
WhatsApp, Slack and Discord. The **Alerts** page (`/alerts`, under Automate in the side rail,
or in the profile menu with the Top bar style) shows every
channel in one place:

- a card per channel with how it stands, an on/off switch, a test button and a
  link to the channel's own setup page;
- a grid choosing which events each channel hears about.

## Event groups

| Group | Covers |
|-------|--------|
| Orders placed | New orders, and smart orders that found nothing to change |
| Orders modified | A change to the price or quantity of an open order |
| Orders cancelled | One order, or every open order at once |
| Positions closed | One position, or every open position |
| Basket, split and options orders | Orders sent together, with how many went through |
| GTT orders | GTT orders placed, modified, cancelled, triggered or expired |
| Needs you | What waits on you in the Agent's Inbox: an order or call to approve, a bot's question, a sign-in a run waits on, a routine that could not run, and an engine its safety test switched off |
| OpenAlgo updates | A newer OpenAlgo release, once per version, with the steps to update this install |

An order that fails on its own is never sent as an alert, on any channel: a
script retrying a bad order would otherwise fill every chat with rejections.
A basket, split or options alert does list any of its orders that were
rejected, since that is part of what the batch did.

The one exception is a stop set on `/scalping` that fired and did not close its
position. Nobody chose that order at that moment, so OpenAlgo says so on every
channel that is switched on and hears of anything but OpenAlgo updates: after 10
seconds when the broker has not answered yet, and then how it ended, whatever you
do meanwhile; at once when it gave no clear answer, again after 5 and 15 minutes
while the position still shows as open, and after a restart; and after about a
minute and a half when the broker keeps refusing the order. A second message
follows when the position is closed after all. When something is left open
without a stop after the exit, or after your own Close has taken the stop with it,
you are told how much, also when the position could not be read. After a restart
such a message waits up to two minutes for WhatsApp to connect. It is not an event
group, so there is nothing to tick.

In a basket, split or options alert, an order without a clear answer from the
broker is listed as that, not as rejected: it may have been placed. A split alert
with such an order is titled "Split Order Needs You".

A GTT alert names the symbol, the trigger prices and the trigger id, and when
a GTT fires, the order it placed. (Telegram's GTT alerts still show only the
title and the time; WhatsApp, Slack and Discord show the details.)

Alerts in analyze (sandbox) mode are sent too, marked
`ANALYZE MODE - No Real Order`.

A Needs you alert is the same item the Agent's Inbox opens, sent once when
it opens: the bot's name, whether it came from a routine, a watch, a
check-back or an engine, what it is about, and what it asks or why it could
not run, ending with "Open the Inbox in OpenAlgo." A routine that cannot run
sends one alert for each streak of failures, not one per run. Secrets such as
API keys and tokens are masked before it leaves OpenAlgo. It has no mode
banner, as it is not an order. Telegram sends it to the trader's own linked
account, and WhatsApp to the paired device when the trader is its owner. A
channel that had Bot reports ticked has Needs you ticked in its place.

An OpenAlgo updates alert names the new version and the one this install
runs, the first few points of the release notes, the steps to update this
install (Docker, Termux, an Ubuntu server, a git checkout or a downloaded copy),
and links to the release notes and the upgrade guide. It is sent once per
release, even across restarts, to the admin account: Telegram to its linked
account, WhatsApp to the paired device when the admin is its owner. It waits a
couple of minutes after OpenAlgo starts, so the chat apps are connected first.
A channel nobody has changed at `/alerts` receives it. On a channel whose
groups were saved before this group existed, `upgrade/migrate_alert_openalgo_updates.py`
(part of `migrate_all.py`) ticks it once when the channel is on; a channel that
is off is left alone, and a group you untick afterwards stays unticked.
`OPENALGO_UPDATE_CHECK = 'False'` in `.env` stops the check itself, and with it
the alert and the header badge (see
[the upgrade procedure](design/30-upgrade-procedure/README.md)).

When WhatsApp logs out the linked device OpenAlgo sends from, WhatsApp alerts
stop, so OpenAlgo says so unasked: an item in the Agent's Inbox, and one alert
on every other channel that is switched on (Telegram while its bot runs, to the
trader's linked account; Slack; Discord), with the address of the `/whatsapp`
page where the device is paired again. It is not an event group and cannot be
unticked, since nobody would choose not to hear that their alerts stopped, and
WhatsApp itself is never asked to carry it. It is sent once per logout: pairing
the device again, or unlinking it, closes the Inbox item, and only a logout
after that is announced again. It goes to the trader who paired the device, or
to the admin when the pairing names nobody.

What a routine found is not an alert: it reports into the bot's chat, and to
the channels the routine chose under "Also send to" on the Automations page.
When the global Bot reports group was ticked, the upgrade gave every routine
the channels it reached.

## Channels

| Channel | Set up on | How it sends | On by default |
|---------|-----------|--------------|---------------|
| Telegram | `/telegram` | The OpenAlgo Telegram bot, to linked accounts with notifications on, while the bot is running | Yes |
| WhatsApp | `/whatsapp` | The paired WhatsApp device, to its own number | Yes |
| Slack | `/slack` | A Slack incoming webhook | When its webhook is saved |
| Discord | `/discord` | A Discord channel webhook | When its webhook is saved |

An install that has never opened `/alerts` keeps exactly the Telegram and
WhatsApp alerts it had: both start on, with every event group.

### Slack

1. Open api.slack.com/apps and create an app for your workspace ("From scratch").
2. Open **Incoming Webhooks**, switch them on, and choose **Add New Webhook to Workspace**.
3. Pick the channel, allow it, and copy the webhook URL.
4. Paste it on the `/slack` page and save. Slack alerts switch on.

### Discord

1. Open the settings of the channel the alerts should go to (**Edit Channel**).
2. Open **Integrations**, then **Webhooks**, and choose **New Webhook**. You need the Manage Webhooks permission.
3. Choose **Copy Webhook URL**.
4. Paste it on the `/discord` page and save. Discord alerts switch on.

### Keeping a webhook safe

Anybody holding a webhook URL can post into that channel. OpenAlgo:

- accepts only the provider's own webhook URLs (`https://hooks.slack.com/services/...`,
  `https://discord.com/api/webhooks/...`), so a send can only ever reach Slack or Discord;
- stores the URL encrypted and never shows it again, on the page or through the API;
- keeps it out of its logs;
- never lets an alert ping a whole channel: Slack's `<!channel>` and Discord's
  `@everyone`, `@here`, user and role mentions are shown as text.

If you think a webhook URL has leaked, delete the webhook in Slack or Discord,
create a new one and save it on the channel's page.

## Sending from your own code

Each channel has one REST endpoint that posts a message. It needs your OpenAlgo
API key and the channel switched on at `/alerts`:

| Channel | Endpoint | Docs |
|---------|----------|------|
| Telegram | `POST /api/v1/telegram/notify` | [Telegram](api/telegram-services/README.md) |
| WhatsApp | `POST /api/v1/whatsapp/notify` | [WhatsApp](api/whatsapp-services/notify.md) |
| Slack | `POST /api/v1/slack/notify` | [Slack](api/slack-services/notify.md) |
| Discord | `POST /api/v1/discord/notify` | [Discord](api/discord-services/notify.md) |

All four are listed in the API Playground (`/playground`) for stock brokers.
The crypto broker collection does not list the messaging endpoints yet, but
they work the same way from any broker.

## Chart alerts on /charts

A price or indicator alert on the chart can also be sent to Telegram,
WhatsApp, Slack or Discord, chosen per alert under **When it fires**. These
are separate from the order alerts above: the chart posts to the channel's
notify endpoint itself, so the `/alerts` grid does not route them, but a
channel switched off on `/alerts` refuses them too. Every outward option is
off for a new alert, and alerts saved before Slack and Discord existed read
them as off.

## Flow nodes

The Flow editor (`/flow`) has a **Slack** and a **Discord** node next to
Telegram and WhatsApp, under Utility. Each takes one field, `message`, which
can use workflow variables such as `{{orderResult.orderid}}`, and posts it to
the webhook saved on that channel's page. The rules are the notify
endpoint's: the channel must be switched on at `/alerts` with a webhook saved,
or the node fails and the run log says which step is missing.

Two differences from the endpoint, both because nobody is watching a running
workflow:

- the post is queued, so a slow provider never holds the workflow;
- a message longer than the channel allows (Slack 4000 characters, Discord
  2000, counted as you wrote them) is shortened to fit and ends in `...`,
  instead of being refused. Slack then escapes `&`, `<` and `>`, which can
  make the posted text a little longer; Slack accepts it.

## MCP tools

The MCP server (`mcp/mcpserver.py`, local or remote) has `send_slack_alert`
and `send_discord_alert`, beside `send_telegram_alert`. Each calls the
channel's notify endpoint with the server's API key, so the endpoint's rules
apply unchanged, including its limit of 30 messages a minute. Both take
`message` and an optional `wait_for_delivery`, and both are dropped when the
server runs read-only (`OPENALGO_MCP_READ_ONLY`).

On the remote MCP server all three alert tools need the `read:account` scope,
not `write:orders`: they place no order and deliver only to destinations you
set up. The consent screen says so. Remember that a Slack or Discord channel
can have other readers, so approve a client for `read:account` only if you
are happy for it to post there while the channel is switched on.

## How it works (for maintainers)

Alerts are event driven end to end:

1. An order service publishes an order event on the event bus (`order.placed` and so on).
2. `subscribers/alert_subscriber.py` maps it to an event group
   (`services/alerts/categories.py`) and, when at least one channel receives
   that group, publishes one `alert.raised` event (`events/alert_events.py`).
   A WhatsApp logout (`whatsapp.logged_out`, `events/channel_events.py`) maps
   to `alerts_stopped`, which is not a group: every channel that is on
   receives it, and the alert names WhatsApp as a channel to skip.
3. One delivery callback on `alert.raised` asks `services/alerts/router.py`
   which channels in `services/alerts/registry.py` are on and receive the
   group (`services/alerts/settings.py`, stored in the `alert_channels`
   table), and hands the alert to each in its own `try`, so a failing channel
   never stops another. An order event costs the bus two alert callbacks,
   however many channels there are.
4. The channel queues the send and returns at once, so a slow provider never
   holds a bus worker. Telegram and WhatsApp go through their existing alert
   services and pools, whose own rules (bot running, device paired) still
   apply. Slack and Discord each post on their own bounded lane
   (`services/alerts/channels/webhook.py`), so one provider that stops
   answering never delays or drops the other's alerts. A queued post reads
   the saved webhook when it runs, so a webhook removed meanwhile is never
   posted to.

WhatsApp, Slack and Discord share one formatter (`services/alerts/formatting.py`);
Telegram keeps its own, so the messages its users receive are unchanged.

Settings changes to one channel are serialised, and each reads the stored row
rather than the cache, so two changes made at once both land and a failed
read never resets a channel to its defaults.

**Adding a channel** is a subclass of `AlertChannel` (or `WebhookChannel` for
one that posts to a URL) under `services/alerts/channels/`, plus one line in
`services/alerts/registry.py`. The subscriber, the `/alerts` API and the page
all read the registry. A webhook channel's encrypted column is already in the
key rotation lists (`utils/env_check._migrate_fernet_db`, `upgrade/rotate_pepper.py`).
