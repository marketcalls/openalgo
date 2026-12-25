import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { ChannelListing, ChatAppStatus, ChatChannel } from '@/api/agent'
import { render, screen, userEvent, waitFor, within } from '@/test/test-utils'
import { SLACK_MANIFEST } from './ChatAppConnection'
import { ChatAppsGroup, SLACK_ANSWER_LABEL, SLACK_TRADING_LABEL } from './ChatAppsGroup'
import { chatAppStatus } from './settingsStatus'

const api = vi.hoisted(() => ({
  listChannels: vi.fn(),
  makePairingCode: vi.fn(),
  setChannelEnabled: vi.fn(),
  setChannelTrading: vi.fn(),
  turnOnChannel: vi.fn(),
  unpairChannel: vi.fn(),
  connectChatApp: vi.fn(),
  pickDiscordChannel: vi.fn(),
  disconnectChatApp: vi.fn(),
}))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  ...api,
}))

const NOT_CONNECTED: ChatAppStatus = {
  tokens: 'missing',
  bot_name: null,
  workspace: null,
  channel_id: null,
  running: false,
  connected: false,
  problem: null,
}

const SLACK_ON: ChatAppStatus = {
  ...NOT_CONNECTED,
  tokens: 'set',
  bot_name: 'openalgo',
  workspace: 'Desk',
  running: true,
  connected: true,
}

const DISCORD_ON: ChatAppStatus = { ...SLACK_ON, workspace: null }

const SLACK_PAIRED: ChatChannel = {
  kind: 'slack',
  label: '@trader',
  bot_id: null,
  conversation_id: null,
  trading: false,
  enabled: true,
  created_at: '2026-12-22T10:00:00+00:00',
}

const TYPED_APP_LEVEL = 'typed-app-level'
const TYPED_BOT = 'typed-bot'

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

function renderGroup() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <ChatAppsGroup />
    </QueryClientProvider>
  )
}

async function openApp(title: 'Slack' | 'Discord', action: 'Connect' | 'Manage') {
  const user = userEvent.setup()
  renderGroup()
  const heading = await screen.findByText(title, { selector: 'span' })
  const row = heading.closest('div.min-h-16') as HTMLElement
  await user.click(await within(row).findByRole('button', { name: action }))
  return user
}

describe('Slack and Discord in the chat apps settings', () => {
  beforeEach(() => {
    for (const fn of Object.values(api)) fn.mockReset()
  })

  it('shows the setup guide and connects Slack with both tokens, then clears them', async () => {
    api.listChannels.mockResolvedValueOnce(listing())
    api.listChannels.mockResolvedValue(listing({ slack: SLACK_ON }))
    api.connectChatApp.mockResolvedValue(SLACK_ON)
    const user = await openApp('Slack', 'Connect')

    expect(screen.getByText(/connections:write scope/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Copy the manifest' })).toBeEnabled()
    const connect = screen.getByRole('button', { name: 'Connect Slack' })
    expect(connect).toBeDisabled()
    await user.type(screen.getByLabelText('App-level token'), TYPED_APP_LEVEL)
    await user.type(screen.getByLabelText('Bot token'), TYPED_BOT)
    await user.click(connect)

    expect(api.connectChatApp).toHaveBeenCalledWith({
      kind: 'slack',
      app_token: TYPED_APP_LEVEL,
      bot_token: TYPED_BOT,
    })
    expect(await screen.findByText('Connected · Not paired')).toBeInTheDocument()
    expect(screen.queryByDisplayValue(TYPED_BOT)).not.toBeInTheDocument()
  })

  it('keeps the token fields hidden as they are typed', async () => {
    api.listChannels.mockResolvedValue(listing())
    await openApp('Discord', 'Connect')

    expect(screen.getByLabelText('Bot token')).toHaveAttribute('type', 'password')
    expect(screen.queryByLabelText('App-level token')).not.toBeInTheDocument()
  })

  it('says why the platform refused the tokens', async () => {
    api.listChannels.mockResolvedValue(listing())
    api.connectChatApp.mockRejectedValue(
      Object.assign(new Error('refused'), {
        isAxiosError: true,
        response: { status: 409, data: { message: 'Discord did not accept the bot token.' } },
      })
    )
    const user = await openApp('Discord', 'Connect')

    await user.type(screen.getByLabelText('Bot token'), 'MTIz.abc.def')
    await user.click(screen.getByRole('button', { name: 'Connect Discord' }))

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Discord did not accept the bot token.'
    )
  })

  it('makes a pairing code once connected and says to send it in a direct message', async () => {
    api.listChannels.mockResolvedValue(listing({ slack: SLACK_ON }))
    api.makePairingCode.mockResolvedValue({
      code: 'ABCD-EFGH-JKMN',
      expires_at: new Date(Date.now() + 600_000).toISOString(),
      bot_username: 'openalgo',
    })
    const user = await openApp('Slack', 'Manage')

    expect(screen.getByText(/Connected as openalgo in Desk/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Make a code' }))

    expect(api.makePairingCode).toHaveBeenCalledWith('slack')
    expect(await screen.findByTestId('pairing-code')).toHaveTextContent('ABCD-EFGH-JKMN')
    expect(screen.getByText(/to openalgo in a direct message in Slack/)).toBeInTheDocument()
  })

  it('shows the pairing with its switches, and unpairs it', async () => {
    api.listChannels.mockResolvedValue(listing({ slack: SLACK_ON, channels: [SLACK_PAIRED] }))
    api.unpairChannel.mockResolvedValue(undefined)
    api.setChannelTrading.mockResolvedValue(undefined)
    const user = await openApp('Slack', 'Manage')

    expect(screen.getByText('Paired · @trader')).toBeInTheDocument()
    expect(screen.getByLabelText(SLACK_ANSWER_LABEL)).toBeChecked()
    const trading = screen.getByLabelText(SLACK_TRADING_LABEL)
    expect(trading).not.toBeChecked()
    await user.click(trading)
    await user.click(screen.getByRole('button', { name: 'Unpair' }))

    expect(api.setChannelTrading).toHaveBeenCalledWith('slack', true)
    expect(api.unpairChannel).toHaveBeenCalledWith('slack')
  })

  it('disconnects, which removes the tokens', async () => {
    api.listChannels.mockResolvedValueOnce(listing({ discord: DISCORD_ON }))
    api.listChannels.mockResolvedValue(listing())
    api.disconnectChatApp.mockResolvedValue(undefined)
    const user = await openApp('Discord', 'Manage')

    await user.click(screen.getByRole('button', { name: 'Disconnect Discord' }))

    expect(api.disconnectChatApp).toHaveBeenCalledWith('discord')
    await waitFor(() => expect(screen.getAllByText('Not connected')).toHaveLength(2))
  })

  it('reads the state again after a Disconnect that failed, and offers it again', async () => {
    api.listChannels.mockResolvedValueOnce(listing({ slack: SLACK_ON }))
    api.listChannels.mockResolvedValue(listing({ slack: { ...NOT_CONNECTED, tokens: 'partial' } }))
    api.disconnectChatApp.mockRejectedValue(new Error('failed'))
    const user = await openApp('Slack', 'Manage')

    await user.click(screen.getByRole('button', { name: 'Disconnect Slack' }))

    expect(await screen.findByText('Not fully disconnected')).toBeInTheDocument()
    expect(screen.getByText(/Part of an earlier Slack connection is still here/)).toBeVisible()
    expect(screen.getByRole('button', { name: 'Disconnect Slack' })).toBeEnabled()
  })

  it('does not say connected while it is connecting or once it stopped', async () => {
    api.listChannels.mockResolvedValue(
      listing({
        slack: { ...SLACK_ON, connected: false },
        discord: { ...DISCORD_ON, connected: false, running: false },
      })
    )
    const user = await openApp('Slack', 'Manage')

    expect(screen.getByText(/Connecting as openalgo in Desk/)).toHaveTextContent(
      'Slack has not answered yet.'
    )
    await user.keyboard('{Escape}')
    expect(chatAppStatus('discord', await api.listChannels(), false).text).toBe('Not connected')
  })

  it('picks one Discord channel by its id, and clears it', async () => {
    api.listChannels.mockResolvedValueOnce(listing({ discord: DISCORD_ON }))
    api.listChannels.mockResolvedValue(
      listing({ discord: { ...DISCORD_ON, channel_id: '666666666666666666' } })
    )
    api.pickDiscordChannel.mockResolvedValue(DISCORD_ON)
    const user = await openApp('Discord', 'Manage')

    expect(
      screen.getByText(/Everyone who can open that channel can read the bot's answers there/)
    ).toHaveTextContent('your positions, orders and P&L included')
    const field = screen.getByLabelText('Also answer in one server channel')
    await user.type(field, 'general')
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
    await user.clear(field)
    await user.type(field, '666666666666666666')
    await user.click(screen.getByRole('button', { name: 'Save' }))

    expect(api.pickDiscordChannel).toHaveBeenCalledWith('666666666666666666')
    await user.clear(await screen.findByDisplayValue('666666666666666666'))
    await user.click(screen.getByRole('button', { name: 'Clear' }))
    expect(api.pickDiscordChannel).toHaveBeenLastCalledWith(null)
  })

  it('says why a connection is down', async () => {
    api.listChannels.mockResolvedValue(
      listing({
        discord: {
          ...DISCORD_ON,
          connected: false,
          running: false,
          problem: 'Turn on the intent.',
        },
      })
    )
    await openApp('Discord', 'Manage')

    expect(screen.getAllByText(/Turn on the intent\./).length).toBeGreaterThan(0)
  })
})

describe('chatAppStatus', () => {
  it('says whether the app is connected and paired, or what it needs', () => {
    expect(chatAppStatus('slack', undefined, false)).toEqual({ tone: null, text: 'Checking' })
    expect(chatAppStatus('slack', undefined, true)).toEqual({
      tone: 'attention',
      text: 'Could not read the chat apps',
    })
    expect(chatAppStatus('slack', listing(), false)).toEqual({ tone: null, text: 'Not connected' })
    expect(chatAppStatus('slack', listing({ slack: SLACK_ON }), false)).toEqual({
      tone: null,
      text: 'Connected · Not paired',
    })
    expect(
      chatAppStatus('slack', listing({ slack: SLACK_ON, channels: [SLACK_PAIRED] }), false)
    ).toEqual({ tone: 'ready', text: 'Paired · @trader' })
    expect(
      chatAppStatus(
        'slack',
        listing({ slack: SLACK_ON, channels: [{ ...SLACK_PAIRED, enabled: false }] }),
        false
      )
    ).toEqual({ tone: 'attention', text: 'Paused · @trader' })
    expect(
      chatAppStatus('discord', listing({ discord: { ...DISCORD_ON, tokens: 'unreadable' } }), false)
    ).toEqual({ tone: 'attention', text: 'Connect again' })
  })

  it('offers a Slack manifest with Socket Mode and only the direct message scopes', () => {
    expect(SLACK_MANIFEST).toContain('socket_mode_enabled: true')
    expect(SLACK_MANIFEST).toContain('- message.im')
    expect(SLACK_MANIFEST).not.toMatch(/channels:history|groups:history|chat:write\.public/)
  })
})
