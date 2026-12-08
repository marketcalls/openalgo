import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { ChannelListing } from '@/api/agent'
import { render, screen, userEvent, waitFor } from '@/test/test-utils'
import { ChatAppsGroup, TELEGRAM_TRADING_LABEL } from './ChatAppsGroup'
import { telegramStatus } from './settingsStatus'

const api = vi.hoisted(() => ({
  listChannels: vi.fn(),
  makePairingCode: vi.fn(),
  setChannelTrading: vi.fn(),
  unpairChannel: vi.fn(),
}))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  ...api,
}))

function listing(overrides: Partial<ChannelListing> = {}): ChannelListing {
  return {
    channels: [],
    telegram: { running: true, bot_username: 'openalgo_test_bot' },
    ...overrides,
  }
}

const PAIRED = {
  kind: 'telegram' as const,
  label: '@trader',
  bot_id: null,
  conversation_id: null,
  trading: false,
  created_at: '2026-12-07T10:00:00+00:00',
}

function renderGroup() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <ChatAppsGroup />
    </QueryClientProvider>
  )
}

describe('the chat apps settings', () => {
  beforeEach(() => {
    api.listChannels.mockReset()
    api.makePairingCode.mockReset()
    api.setChannelTrading.mockReset()
    api.unpairChannel.mockReset()
  })

  it('makes a one-time code and says where to send it', async () => {
    api.listChannels.mockResolvedValue(listing())
    api.makePairingCode.mockResolvedValue({
      code: 'ABCD-EFGH-JKMN',
      expires_at: new Date(Date.now() + 600_000).toISOString(),
      bot_username: 'openalgo_test_bot',
    })
    const user = userEvent.setup()
    renderGroup()

    expect(await screen.findByText('Not paired')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Pair' }))
    await user.click(screen.getByRole('button', { name: 'Make a code' }))

    expect(await screen.findByTestId('pairing-code')).toHaveTextContent('ABCD-EFGH-JKMN')
    expect(screen.getByText(/to @openalgo_test_bot in a private chat/)).toBeInTheDocument()
    expect(screen.getByText(/expires in 10 min/)).toBeInTheDocument()
    expect(api.makePairingCode).toHaveBeenCalledWith('telegram')
    expect(screen.queryByRole('button', { name: 'Make a code' })).not.toBeInTheDocument()
  })

  it('offers a new code once the last one expired', async () => {
    api.listChannels.mockResolvedValue(listing())
    api.makePairingCode.mockResolvedValue({
      code: 'ABCD-EFGH-JKMN',
      expires_at: new Date(Date.now() - 1_000).toISOString(),
      bot_username: null,
    })
    const user = userEvent.setup()
    renderGroup()

    await user.click(await screen.findByRole('button', { name: 'Pair' }))
    await user.click(screen.getByRole('button', { name: 'Make a code' }))

    expect(await screen.findByText('That code expired. Make a new one.')).toBeInTheDocument()
    expect(screen.queryByTestId('pairing-code')).not.toBeInTheDocument()
  })

  it('sends the trader to the Telegram page while the bot is stopped', async () => {
    api.listChannels.mockResolvedValue(
      listing({ telegram: { running: false, bot_username: null } })
    )
    const user = userEvent.setup()
    renderGroup()

    await user.click(await screen.findByRole('button', { name: 'Pair' }))

    expect(screen.getByRole('link', { name: 'Telegram page' })).toHaveAttribute('href', '/telegram')
    expect(screen.queryByRole('button', { name: 'Make a code' })).not.toBeInTheDocument()
  })

  it('shows the paired account and unpairs it', async () => {
    api.listChannels.mockResolvedValueOnce(listing({ channels: [PAIRED] }))
    api.listChannels.mockResolvedValue(listing())
    api.unpairChannel.mockResolvedValue(undefined)
    const user = userEvent.setup()
    renderGroup()

    expect(await screen.findByText('Paired · @trader')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Manage' }))
    await user.click(screen.getByRole('button', { name: 'Unpair' }))

    expect(api.unpairChannel).toHaveBeenCalledWith('telegram')
    expect(await screen.findByText('Not paired')).toBeInTheDocument()
  })

  it('lets the paired account trade, off until switched on', async () => {
    api.listChannels.mockResolvedValueOnce(listing({ channels: [PAIRED] }))
    api.listChannels.mockResolvedValue(listing({ channels: [{ ...PAIRED, trading: true }] }))
    api.setChannelTrading.mockResolvedValue(undefined)
    const user = userEvent.setup()
    renderGroup()

    await user.click(await screen.findByRole('button', { name: 'Manage' }))
    const trading = screen.getByRole('switch', { name: TELEGRAM_TRADING_LABEL })
    expect(trading).not.toBeChecked()
    await user.click(trading)

    expect(api.setChannelTrading).toHaveBeenCalledWith('telegram', true)
    await waitFor(() =>
      expect(screen.getByRole('switch', { name: TELEGRAM_TRADING_LABEL })).toBeChecked()
    )
  })
})

describe('telegramStatus', () => {
  it('names the paired account, or what pairing needs', () => {
    expect(telegramStatus(undefined, true)).toEqual({
      tone: 'attention',
      text: 'Could not read the chat apps',
    })
    expect(telegramStatus(undefined, false)).toEqual({ tone: null, text: 'Checking' })
    expect(telegramStatus(listing({ channels: [PAIRED] }), false)).toEqual({
      tone: 'ready',
      text: 'Paired · @trader',
    })
    expect(
      telegramStatus(listing({ telegram: { running: false, bot_username: null } }), false)
    ).toEqual({ tone: 'attention', text: "Not paired · Start OpenAlgo's Telegram bot first" })
    expect(telegramStatus(listing(), false)).toEqual({ tone: null, text: 'Not paired' })
  })
})
