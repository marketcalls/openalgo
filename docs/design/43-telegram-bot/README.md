# 43 - Telegram Bot

## Components

| Component | Responsibility |
|---|---|
| `blueprints/telegram.py` | Session-authenticated React UI APIs for config, lifecycle, users, analytics, explicit sends |
| `restx_api/telegram_bot.py` | API-key REST management and direct notification resources |
| `services/telegram_bot_service.py` | Bot initialization, polling, commands, lifecycle |
| `services/telegram_alert_service.py` | Synchronous HTTP delivery, async executor, retry queue, formatting |
| `database/telegram_db.py` | Encrypted config, linked users, preferences, notifications/stats |
| `services/alerts/channels/telegram.py` | Telegram alert channel (EventBus alerts reach `send_order_alert()` through it) |
| `services/agent/telegram_chat.py` | Agent chat: `/pair`, `/unpair`, `/bots`, `/new`, `/stop`, `/usage`, and plain messages to the trader's bots |

The React pages live under `frontend/src/pages/telegram/` and use `frontend/src/api/telegram.ts`.

## Lifecycle

The bot configuration persists an encrypted token, polling/webhook settings, and `is_active`. Start initializes the bot and starts polling when configured, and saves `is_active` once polling begins. Stop updates the persisted active state and stops the service.

At boot `resume_after_restart()` starts the bot again when `is_active` is set, and returns at once; a settings read that fails is logged as a warning. The bot's own thread connects. No connection, a timeout or any answer python-telegram-bot raises as `NetworkError` (a 5xx, a 400, a 429 without a named wait) is tried again after a wait that doubles from 10 seconds to five minutes; flood control (`RetryAfter`) waits exactly as long as Telegram names. This goes on for as long as the bot is started. Stop ends a wait at once. Start during a network wait tries at once on the same thread, so there is never a second poller; Start during a flood-control wait leaves it running and answers the time left, and Start while a stop is under way answers that the bot is busy. A token Telegram refuses (401 or 404) ends the attempts and leaves `is_active` as it is; any other error (403 Forbidden, 409 Conflict, a fault in our code) ends them too and is logged with its cause. The Start routes refuse only a 401 or 404 to their `getMe` token check; any other failure there stores the token and goes on to `start_bot()`. A failed save of `is_active`, on start or on stop, is logged as a warning and saved again 30 seconds later, unless a newer start or stop came first. A 409 Conflict that reaches the error handler is logged and leaves `is_running` as it is. The bot status (`/telegram/bot/status`, and `bot_status` in `/telegram/api/index`) carries `connection`: `state` (`stopped`, `stopping`, `connecting`, `running`, `retrying`, `flood_control` or `token_rejected`), `attempt` and `retry_in_seconds`; the `/telegram` page reads it again every two seconds while the state is `connecting`, `retrying`, `flood_control` or `stopping`.

`is_active` is the source of truth for automatic-alert gating. Order-event alerts and Flow Telegram nodes skip delivery when the bot is stopped. Explicit UI test/send/broadcast actions and `/api/v1/telegram/notify` intentionally bypass this gate because they are direct human/API requests.

## EventBus Alerts

Successful order-related topics raise one `alert.raised` event (`subscribers/alert_subscriber.py`), and the Telegram channel (`services/alerts/channels/telegram.py`) passes it to `send_order_alert()` when Telegram is on and the event group is routed to it on `/alerts`. Failure events and analyzer errors are deliberately not sent to chat. Batch operations produce one summary event, avoiding one notification per child order.

Alerts resolve the local username from the API key, verify that a Telegram user is linked and notifications are enabled, then enqueue delivery on the shared five-worker alert executor.

## Explicit Delivery

`send_alert_sync()` calls Telegram's HTTP API through `httpx`. It supports Markdown formatting fallback to plain text and queues failed/timeout deliveries in the notification store. The REST notify endpoint can use fire-and-forget or wait for one immediate delivery attempt.

## RESTX Surface And Limitations

The `/api/v1/telegram` namespace registers config GET/POST, start, stop, webhook, users, broadcast, notify, stats, and preferences GET/POST.

Current limitations must remain explicit:

- The REST webhook validates `X-Telegram-Bot-Api-Secret-Token` and acknowledges valid updates, but its command dispatch call is not implemented.
- The REST broadcast handler validates input/config but currently returns zero successful and zero failed deliveries.
- These limitations do not apply to the session-authenticated blueprint broadcast path, which iterates linked users and attempts delivery.

## Webhook Security

The expected secret comes from `TELEGRAM_WEBHOOK_SECRET`; if absent, the handler derives a fallback from the stored bot token. Missing and incorrect headers return 401 and 403. Payloads must be objects containing `update_id`.

## Rate Limits

REST Telegram calls normally use `TELEGRAM_RATE_LIMIT` (default 30 per minute). REST broadcast uses 5 per minute. Telegram's upstream limits and transient errors are handled separately by delivery/retry behavior.

## Commands And Charts

Bot commands query normalized order/account data, control supported automation actions, and can render charts using Plotly/Kaleido. Chart rendering requires the Chromium/Kaleido runtime verified by Docker CI. The exact command registry belongs to `telegram_bot_service.py`, not a copied static list in this architecture page.

## Agent Chat

A trader pairs their Telegram account with the agent by a one-time code
(`/pair CODE`, from Agent settings, Chat apps) and then talks to their bots in
the private chat: a message that is not a command goes to the bot, which shows
it is typing and answers there. `/bots`, `/new`, `/stop` and `/unpair` steer
it, `/usage` sends this week's agent usage report, and a call that waits on the trader comes with Approve and Deny buttons.
Every agent button's data starts with `agent:` and is handled by
`agent_button`, ahead of the older button callback. The pairing is the agent's own (`ag_channel`), apart from `/link`'s API
key link. See **Chat apps** in `docs/design/55-agent/README.md`.

## Key Files

| File | Purpose |
|---|---|
| `blueprints/telegram.py` | Authenticated web management |
| `restx_api/telegram_bot.py` | External REST resources |
| `services/telegram_bot_service.py` | Command and bot lifecycle |
| `services/telegram_alert_service.py` | Delivery and gating |
| `database/telegram_db.py` | Persistent state |
| `frontend/src/pages/telegram/TelegramConfig.tsx` | React configuration page |
