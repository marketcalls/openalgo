import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { ChannelListing } from '@/api/agent'
import { render, screen, userEvent, waitFor } from '@/test/test-utils'
import {
  ChatAppsGroup,
  TELEGRAM_ANSWER_LABEL,
  TELEGRAM_TRADING_LABEL,
  WHATSAPP_ANSWER_LABEL,
  WHATSAPP_TRADING_LABEL,
} from './ChatAppsGroup'
import { telegramStatus, whatsappStatus } from './settingsStatus'

const api = vi.hoisted(() => ({
  listChannels: vi.fn(),
  makePairingCode: vi.fn(),
  setChannelEnabled: vi.fn(),
  setChannelTrading: vi.fn(),
  turnOnChannel: vi.fn(),
  unpairChannel: vi.fn(),
}))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  ...api,
}))

const NOT_CONNECTED = {
  tokens: 'missing' as const,
  bot_name: null,
  workspace: null,
  channel_id: null,
  running: false,
  connected: false,
  problem: null,
}

function listing(overrides: Partial<ChannelListing> = {}): ChannelListing {
  return {
    channels: [],
    telegram: { running: true, bot_username: 'openalgo_test_bot' },
    whatsapp: { linked: false, yours: false, running: false },
    slack: NOT_CONNECTED,
    discord: NOT_CONNECTED,
    ...overrides,
  }
}

const PAIRED = {
  kind: 'telegram' as const,
  label: '@trader',
  bot_id: null,
  conversation_id: null,
  trading: false,
  enabled: true,
  created_at: '2026-12-07T10:00:00+00:00',
}

const WHATSAPP_ON = { ...PAIRED, kind: 'whatsapp' as const, label: '+919876543210' }

const MINE = { linked: true, yours: true, running: true }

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
    api.setChannelEnabled.mockReset()
    api.setChannelTrading.mockReset()
    api.turnOnChannel.mockReset()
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

  it('pauses the paired account without unpairing it, and says what the sender gets', async () => {
    api.listChannels.mockResolvedValueOnce(listing({ channels: [PAIRED] }))
    api.listChannels.mockResolvedValue(listing({ channels: [{ ...PAIRED, enabled: false }] }))
    api.setChannelEnabled.mockResolvedValue(undefined)
    const user = userEvent.setup()
    renderGroup()

    await user.click(await screen.findByRole('button', { name: 'Manage' }))
    const answering = screen.getByRole('switch', { name: TELEGRAM_ANSWER_LABEL })
    expect(answering).toBeChecked()
    await user.click(answering)

    expect(api.setChannelEnabled).toHaveBeenCalledWith('telegram', false)
    await waitFor(() =>
      expect(screen.getByRole('switch', { name: TELEGRAM_ANSWER_LABEL })).not.toBeChecked()
    )
    expect(screen.getByText(/each gets one reply saying so/)).toBeInTheDocument()
    expect(screen.getByText('Paused · @trader')).toBeInTheDocument()
    expect(api.unpairChannel).not.toHaveBeenCalled()
  })
})

describe('WhatsApp in the chat apps settings', () => {
  beforeEach(() => {
    api.listChannels.mockReset()
    api.setChannelTrading.mockReset()
    api.turnOnChannel.mockReset()
    api.unpairChannel.mockReset()
  })

  it('sends the trader to the WhatsApp page until WhatsApp is linked', async () => {
    api.listChannels.mockResolvedValue(listing())
    const user = userEvent.setup()
    renderGroup()

    expect(await screen.findByText('Off · Link WhatsApp first')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Turn on' }))

    expect(screen.getByRole('link', { name: 'WhatsApp page' })).toHaveAttribute('href', '/whatsapp')
    expect(screen.queryByRole('button', { name: 'Turn on WhatsApp' })).not.toBeInTheDocument()
  })

  it('only the user who linked WhatsApp can turn it on', async () => {
    api.listChannels.mockResolvedValue(
      listing({
        channels: [WHATSAPP_ON],
        whatsapp: { linked: true, yours: false, running: true },
      })
    )
    const user = userEvent.setup()
    renderGroup()

    expect(await screen.findByText('Off · Linked by another user')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Turn on' }))

    expect(screen.getByText(/linked to OpenAlgo by another user/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Turn on WhatsApp' })).not.toBeInTheDocument()
  })

  it('turns WhatsApp on for the user who linked it', async () => {
    api.listChannels.mockResolvedValueOnce(listing({ whatsapp: MINE }))
    api.listChannels.mockResolvedValue(listing({ channels: [WHATSAPP_ON], whatsapp: MINE }))
    api.turnOnChannel.mockResolvedValue(WHATSAPP_ON)
    const user = userEvent.setup()
    renderGroup()

    await user.click(await screen.findByRole('button', { name: 'Turn on' }))
    expect(
      screen.getByText(/Your chats with anyone else never reach your bots/)
    ).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Turn on WhatsApp' }))

    expect(api.turnOnChannel).toHaveBeenCalledWith('whatsapp')
    expect(await screen.findByText('On · +919876543210')).toBeInTheDocument()
  })

  it('lets WhatsApp trade, and turns it off', async () => {
    api.listChannels.mockResolvedValue(listing({ channels: [WHATSAPP_ON], whatsapp: MINE }))
    api.setChannelTrading.mockResolvedValue(undefined)
    api.unpairChannel.mockResolvedValue(undefined)
    const user = userEvent.setup()
    renderGroup()

    await user.click(await screen.findByRole('button', { name: 'Manage' }))
    await user.click(screen.getByRole('switch', { name: WHATSAPP_TRADING_LABEL }))
    await user.click(screen.getByRole('button', { name: 'Turn off' }))

    expect(api.setChannelTrading).toHaveBeenCalledWith('whatsapp', true)
    expect(screen.getByRole('switch', { name: WHATSAPP_ANSWER_LABEL })).toBeChecked()
    expect(api.unpairChannel).toHaveBeenCalledWith('whatsapp')
    expect(screen.getByText(/reply approve, in WhatsApp or here/)).toBeInTheDocument()
  })

  it('says when the WhatsApp bot is stopped, so nothing arrives', async () => {
    api.listChannels.mockResolvedValue(
      listing({ channels: [WHATSAPP_ON], whatsapp: { ...MINE, running: false } })
    )
    const user = userEvent.setup()
    renderGroup()

    expect(await screen.findByText("On · OpenAlgo's WhatsApp bot is stopped")).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Manage' }))

    expect(screen.getByText(/so nothing arrives/)).toBeInTheDocument()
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
    expect(telegramStatus(listing({ channels: [{ ...PAIRED, enabled: false }] }), false)).toEqual({
      tone: 'attention',
      text: 'Paused · @trader',
    })
  })
})

describe('whatsappStatus', () => {
  it('says whether it is on, or what turning it on needs', () => {
    expect(whatsappStatus(undefined, false)).toEqual({ tone: null, text: 'Checking' })
    expect(whatsappStatus(listing(), false)).toEqual({
      tone: null,
      text: 'Off · Link WhatsApp first',
    })
    expect(whatsappStatus(listing({ whatsapp: MINE }), false)).toEqual({ tone: null, text: 'Off' })
    expect(whatsappStatus(listing({ channels: [WHATSAPP_ON], whatsapp: MINE }), false)).toEqual({
      tone: 'ready',
      text: 'On · +919876543210',
    })
    expect(
      whatsappStatus(
        listing({ channels: [{ ...WHATSAPP_ON, enabled: false }], whatsapp: MINE }),
        false
      )
    ).toEqual({ tone: 'attention', text: 'Paused · +919876543210' })
  })
})
