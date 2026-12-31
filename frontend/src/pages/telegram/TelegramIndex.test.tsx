import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, render, screen } from '@/test/test-utils'
import type { TelegramBotStatus, TelegramConnection } from '@/types/telegram'
import TelegramIndex from './TelegramIndex'

// A bot the trader left running comes back on its own after a restart, and may
// take a while when Telegram cannot be reached. The page shows that it is
// reconnecting and when it tries next, and reads the status again until the
// bot is running, stopped or refused, instead of saying "stopped" until reloaded.

const client = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }))
const telegram = vi.hoisted(() => ({ getBotStatus: vi.fn() }))

vi.mock('@/api/client', () => ({
  webClient: client,
  fetchCSRFToken: vi.fn(async () => 'test-csrf-token'),
}))

vi.mock('@/api/telegram', () => ({ telegramApi: telegram }))

function status(connection: TelegramConnection, isRunning = false): TelegramBotStatus {
  return {
    is_running: isRunning,
    is_configured: true,
    bot_username: 'probe_bot',
    is_active: true,
    connection,
  }
}

const RETRYING = status({ state: 'retrying', attempt: 2, retry_in_seconds: 42 })
const RUNNING = status({ state: 'running', attempt: 0, retry_in_seconds: null }, true)
const STOPPED = status({ state: 'stopped', attempt: 0, retry_in_seconds: null })
const REJECTED = status({ state: 'token_rejected', attempt: 0, retry_in_seconds: null })
const TOLD_TO_WAIT = status({ state: 'flood_control', attempt: 1, retry_in_seconds: 37 })
const STOPPING = status({ state: 'stopping', attempt: 0, retry_in_seconds: null })

function serveIndex(botStatus: TelegramBotStatus) {
  client.get.mockImplementation(async () => ({
    data: {
      status: 'success',
      data: {
        bot_status: botStatus,
        config: {
          bot_username: 'probe_bot',
          broadcast_enabled: true,
          rate_limit_per_minute: 10,
          is_active: true,
        },
        users: [],
        stats: [],
        telegram_user: null,
      },
    },
  }))
}

async function open() {
  const page = render(<TelegramIndex />)
  await act(async () => {
    await Promise.resolve()
  })
  return page
}

async function afterSeconds(seconds: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(seconds * 1000)
  })
}

describe('Telegram page while the bot reconnects', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    client.get.mockReset()
    client.post.mockReset()
    telegram.getBotStatus.mockReset()
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('shows the next attempt and reads the status until the bot is running', async () => {
    serveIndex(RETRYING)
    telegram.getBotStatus.mockResolvedValueOnce(RETRYING).mockResolvedValue(RUNNING)
    const page = await open()

    expect(
      screen.getByText('Reconnecting to Telegram. Next attempt in 42 s; Start Bot tries now.')
    ).toBeInTheDocument()
    expect(screen.getByText('Reconnecting')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Start Bot' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Stop Bot' })).toBeEnabled()

    await afterSeconds(2)
    expect(telegram.getBotStatus).toHaveBeenCalledTimes(1)
    await afterSeconds(2)
    expect(telegram.getBotStatus).toHaveBeenCalledTimes(2)
    expect(screen.getByText('Bot is running')).toBeInTheDocument()
    expect(screen.getByText('Online')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Start Bot' })).not.toBeInTheDocument()

    await afterSeconds(20)
    expect(telegram.getBotStatus).toHaveBeenCalledTimes(2)
    page.unmount()
  })

  it('keeps reading the status through a failed read', async () => {
    serveIndex(RETRYING)
    telegram.getBotStatus.mockRejectedValueOnce(new Error('offline')).mockResolvedValue(STOPPED)
    const page = await open()

    await afterSeconds(4)
    expect(telegram.getBotStatus).toHaveBeenCalledTimes(2)
    expect(screen.getByText('Bot is stopped')).toBeInTheDocument()
    page.unmount()
  })

  it('stops reading the status once the page is closed', async () => {
    serveIndex(RETRYING)
    telegram.getBotStatus.mockResolvedValue(RETRYING)
    const page = await open()
    page.unmount()

    await afterSeconds(20)
    expect(telegram.getBotStatus).not.toHaveBeenCalled()
  })

  it('does not read the status again for a stopped bot', async () => {
    serveIndex(STOPPED)
    const page = await open()

    expect(screen.getByText('Bot is stopped')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Stop Bot' })).not.toBeInTheDocument()
    await afterSeconds(20)
    expect(telegram.getBotStatus).not.toHaveBeenCalled()
    page.unmount()
  })

  it('shows the wait Telegram asked for without offering to cut it short', async () => {
    serveIndex(TOLD_TO_WAIT)
    telegram.getBotStatus.mockResolvedValue(RUNNING)
    const page = await open()

    expect(
      screen.getByText('Telegram asked the bot to wait. Next attempt in 37 s.')
    ).toBeInTheDocument()
    expect(screen.getByText('Reconnecting')).toBeInTheDocument()
    await afterSeconds(2)
    expect(telegram.getBotStatus).toHaveBeenCalledTimes(1)
    expect(screen.getByText('Bot is running')).toBeInTheDocument()
    page.unmount()
  })

  it('shows a bot being stopped until it has stopped', async () => {
    serveIndex(STOPPING)
    telegram.getBotStatus.mockResolvedValueOnce(STOPPING).mockResolvedValue(STOPPED)
    const page = await open()

    expect(screen.getByText('Stopping the bot...')).toBeInTheDocument()
    expect(screen.getByText('Stopping')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Stop Bot' })).not.toBeInTheDocument()

    await afterSeconds(4)
    expect(telegram.getBotStatus).toHaveBeenCalledTimes(2)
    expect(screen.getByText('Bot is stopped')).toBeInTheDocument()
    expect(screen.getByText('Offline')).toBeInTheDocument()
    await afterSeconds(20)
    expect(telegram.getBotStatus).toHaveBeenCalledTimes(2)
    page.unmount()
  })

  it('says why when Telegram refused the token', async () => {
    serveIndex(REJECTED)
    const page = await open()

    expect(
      screen.getByText(
        'Telegram did not accept the bot token. Copy it again from BotFather, save it under Configuration, then press Start Bot.'
      )
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Start Bot' })).toBeEnabled()
    await afterSeconds(20)
    expect(telegram.getBotStatus).not.toHaveBeenCalled()
    page.unmount()
  })
})
