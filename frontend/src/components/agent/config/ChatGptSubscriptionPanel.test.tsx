import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactElement } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  agentQueryKeys,
  type ChatGptImportCode,
  type ChatGptLogin,
  type ChatGptStatus,
} from '@/api/agent'
import { AgentEvents } from '@/components/agent/AgentEvents'
import { testSocket } from '@/test/fakeSocket'
import { render, screen, userEvent, waitFor, within } from '@/test/test-utils'
import { ChatGptSubscriptionPanel } from './ChatGptSubscriptionPanel'
import { chatGptPanelState, loginOutcome } from './chatGptSignIn'

let statusAnswer: ChatGptStatus
let statusFailure: unknown = null
const startLogin = vi.fn()
const cancelLogin = vi.fn()
const issueCode = vi.fn()
const disconnect = vi.fn()

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  getChatGptStatus: async () => {
    if (statusFailure) throw statusFailure
    return structuredClone(statusAnswer)
  },
  startChatGptLogin: () => startLogin(),
  cancelChatGptLogin: () => cancelLogin(),
  createChatGptImportCode: () => issueCode(),
  disconnectChatGpt: (options?: unknown) => disconnect(options),
}))

// The sentences services/agent/chatgpt_oauth.py answers with, word for word.
const NOT_REVOKED_MESSAGE =
  "ChatGPT is disconnected here, but ChatGPT did not confirm that OpenAlgo's access was revoked. Remove OpenAlgo's access in ChatGPT Settings as well."
const TRANSFERRED_MESSAGE =
  "ChatGPT is disconnected here. A sign-in transferred from another computer cannot be revoked from this server, so remove OpenAlgo's access in ChatGPT Settings as well."
const ACCOUNT_REMOVED_MESSAGE = 'The saved ChatGPT account was removed from OpenAlgo.'
const DIFFERENT_ACCOUNT =
  'ChatGPT returned a different account from the one OpenAlgo is signed in to. Nothing was changed. To switch accounts, disconnect ChatGPT and remove the saved account first.'

const STATE_VALUE = 'state-k3J9q'
const NONCE_VALUE = 'nonce-Z81x'

vi.mock('@/components/socket/SocketProvider', async () => {
  const { testSocket } = await import('@/test/fakeSocket')
  return { useSocketContext: () => ({ socket: testSocket, playAlertSound: () => {} }) }
})

function authorizeUrl(redirect = 'http://127.0.0.1:1455/auth/callback'): string {
  const params = new URLSearchParams({
    client_id: 'dynamic_agent_client',
    agent_name_hint: 'openalgo',
    ext_agent_host_id: 'urn:uuid:7b1c0a52-8f43-4b6e-9a51-2f0c6d1e9b11',
    response_type: 'code',
    redirect_uri: redirect,
    scope: 'openid profile email offline_access resource.invoke chatgpt.tokens.use.direct',
    resource: 'https://api.openai.com/v1',
    state: STATE_VALUE,
    nonce: NONCE_VALUE,
    code_challenge: 'challenge-value',
    code_challenge_method: 'S256',
  })
  return `https://auth.openai.com/api/accounts/authorize?${params}`
}

function login(overrides: Partial<ChatGptLogin> = {}): ChatGptLogin {
  return { state: 'idle', flow_id: null, expires_at: null, message: '', ...overrides }
}

function status(overrides: Partial<ChatGptStatus> = {}): ChatGptStatus {
  return {
    authorised: false,
    email: null,
    fingerprint: '',
    plan_usage_allowed: false,
    transferred: false,
    account_saved: false,
    direct_sign_in: true,
    old_sign_in_removed: false,
    login: login(),
    ...overrides,
  }
}

function signedIn(overrides: Partial<ChatGptStatus> = {}): ChatGptStatus {
  return status({
    authorised: true,
    email: 'trader@example.com',
    fingerprint: '...9f2c sha256:0123456789ab',
    plan_usage_allowed: true,
    account_saved: true,
    login: login({ state: 'authorised' }),
    ...overrides,
  })
}

function inSeconds(seconds: number): number {
  return Date.now() / 1000 + seconds
}

function pendingStart() {
  const expires = inSeconds(900)
  startLogin.mockImplementation(async () => {
    statusAnswer = status({
      login: login({ state: 'pending', flow_id: 'f1', expires_at: expires }),
    })
    return { authorization_url: authorizeUrl(), flow_id: 'f1', expires_at: expires }
  })
}

function importCode(overrides: Partial<ChatGptImportCode> = {}): ChatGptImportCode {
  return { code: 'K7QD-M2XP', expires_at: inSeconds(600), ...overrides }
}

function wrap(node: ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const view = render(
    <QueryClientProvider client={client}>
      <AgentEvents />
      {node}
    </QueryClientProvider>
  )
  return { ...view, client }
}

function httpFailure(code: number, message: string) {
  return Object.assign(new Error(`Request failed with status code ${code}`), {
    response: { status: code, data: { status: 'error', message } },
  })
}

let openTab: ReturnType<typeof vi.spyOn>

beforeEach(() => {
  statusAnswer = status()
  statusFailure = null
  startLogin.mockReset()
  cancelLogin.mockReset()
  issueCode.mockReset()
  disconnect.mockReset()
  openTab = vi.spyOn(window, 'open').mockReturnValue(null)
})

afterEach(() => {
  openTab.mockRestore()
})

describe('chatGptPanelState', () => {
  it('is loading until the first answer, and unavailable when there is none', () => {
    expect(chatGptPanelState({ status: undefined, isError: false, directRefused: false })).toBe(
      'loading'
    )
    expect(chatGptPanelState({ status: undefined, isError: true, directRefused: false })).toBe(
      'unavailable'
    )
  })

  it('offers the direct sign-in only where the server allows it', () => {
    expect(chatGptPanelState({ status: status(), isError: false, directRefused: false })).toBe(
      'signed_out'
    )
    expect(
      chatGptPanelState({
        status: status({ direct_sign_in: false }),
        isError: false,
        directRefused: false,
      })
    ).toBe('transfer')
    expect(chatGptPanelState({ status: status(), isError: false, directRefused: true })).toBe(
      'transfer'
    )
  })

  it('puts a sign-in in flight ahead of everything, then a stored sign-in', () => {
    const pending = signedIn({ login: login({ state: 'pending' }) })
    expect(chatGptPanelState({ status: pending, isError: false, directRefused: false })).toBe(
      'waiting'
    )
    const after = signedIn({ login: login({ state: 'failed' }), direct_sign_in: false })
    expect(chatGptPanelState({ status: after, isError: false, directRefused: true })).toBe(
      'signed_in'
    )
  })
})

describe('loginOutcome', () => {
  it('prefers the server sentence and has one of its own for every ending', () => {
    expect(loginOutcome(login({ state: 'failed', message: 'You declined.' }))).toBe('You declined.')
    expect(loginOutcome(login({ state: 'failed' }))).toMatch(/did not complete/)
    expect(loginOutcome(login({ state: 'expired' }))).toMatch(/not finished in time/)
    expect(loginOutcome(login({ state: 'cancelled' }))).toBe('Sign-in cancelled.')
    expect(loginOutcome(login({ state: 'idle' }))).toBeNull()
    expect(loginOutcome(login({ state: 'pending' }))).toBeNull()
    expect(loginOutcome(login({ state: 'authorised' }))).toBeNull()
  })
})

describe('ChatGptSubscriptionPanel on the machine running OpenAlgo', () => {
  it('offers Continue with ChatGPT and no key field', async () => {
    wrap(<ChatGptSubscriptionPanel />)

    expect(await screen.findByRole('button', { name: 'Continue with ChatGPT' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Disconnect/ })).not.toBeInTheDocument()
    expect(screen.queryByLabelText(/API key/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/Download the sign-in tool/)).not.toBeInTheDocument()
  })

  it("opens OpenAI's page in a new tab with no opener, then waits with a deadline and a way out", async () => {
    pendingStart()
    const user = userEvent.setup()
    wrap(<ChatGptSubscriptionPanel />)

    await user.click(await screen.findByRole('button', { name: 'Continue with ChatGPT' }))

    await waitFor(() => expect(openTab).toHaveBeenCalledTimes(1))
    expect(openTab).toHaveBeenCalledWith(authorizeUrl(), '_blank', 'noopener,noreferrer')
    expect(await screen.findByText('Waiting for you to finish signing in')).toBeInTheDocument()
    const again = screen.getByRole('link', { name: "open OpenAI's sign-in page" })
    expect(again).toHaveAttribute('href', authorizeUrl())
    expect(again).toHaveAttribute('target', '_blank')
    expect(again).toHaveAttribute('rel', 'noopener noreferrer')
    expect(screen.getByText(/Expires in 1[45]:/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Cancel sign-in' })).toBeInTheDocument()
  })

  it('cancels and says so', async () => {
    pendingStart()
    cancelLogin.mockImplementation(async () => {
      statusAnswer = status({ login: login({ state: 'cancelled', flow_id: 'f1' }) })
      return statusAnswer.login
    })
    const user = userEvent.setup()
    wrap(<ChatGptSubscriptionPanel />)

    await user.click(await screen.findByRole('button', { name: 'Continue with ChatGPT' }))
    await user.click(await screen.findByRole('button', { name: 'Cancel sign-in' }))

    expect(cancelLogin).toHaveBeenCalledTimes(1)
    expect(await screen.findByRole('button', { name: 'Continue with ChatGPT' })).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('Sign-in cancelled.')
    expect(
      screen.queryByRole('link', { name: "open OpenAI's sign-in page" })
    ).not.toBeInTheDocument()
  })

  it.each([
    'http://localhost:1455/auth/callback',
    'https://127.0.0.1:1455/auth/callback',
  ])('opens nothing and cancels when the callback is %s', async (redirect) => {
    startLogin.mockResolvedValue({
      authorization_url: authorizeUrl(redirect),
      flow_id: 'f1',
      expires_at: inSeconds(900),
    })
    cancelLogin.mockResolvedValue(login({ state: 'cancelled' }))
    const user = userEvent.setup()
    wrap(<ChatGptSubscriptionPanel />)

    await user.click(await screen.findByRole('button', { name: 'Continue with ChatGPT' }))

    expect(await screen.findByText(/did not get a valid OpenAI sign-in page/)).toBeInTheDocument()
    expect(openTab).not.toHaveBeenCalled()
    await waitFor(() => expect(cancelLogin).toHaveBeenCalledTimes(1))
  })

  it('notices the sign-in on its own and shows the account', async () => {
    pendingStart()
    const user = userEvent.setup()
    wrap(<ChatGptSubscriptionPanel />)

    await user.click(await screen.findByRole('button', { name: 'Continue with ChatGPT' }))
    await screen.findByText('Waiting for you to finish signing in')
    statusAnswer = signedIn()
    testSocket.push('agent_sign_in', { provider: 'chatgpt' })

    expect(await screen.findByText('trader@example.com')).toBeInTheDocument()
    expect(screen.getByText('Plan usage allowed')).toBeInTheDocument()
    expect(screen.getByText("You're using your ChatGPT plan")).toBeInTheDocument()
    expect(screen.getByText('The machine running OpenAlgo')).toBeInTheDocument()
    expect(screen.queryByText('Waiting for you to finish signing in')).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Got it' }))
    expect(screen.queryByText("You're using your ChatGPT plan")).not.toBeInTheDocument()
  })

  it('waits on a sign-in started elsewhere without inventing a link', async () => {
    statusAnswer = status({ login: login({ state: 'pending', expires_at: inSeconds(600) }) })
    wrap(<ChatGptSubscriptionPanel />)

    expect(await screen.findByText(/already waiting, started from another tab/)).toBeInTheDocument()
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Cancel sign-in' })).toBeInTheDocument()
  })

  it.each([
    ['failed', 'You chose not to allow plan usage.', 'You chose not to allow plan usage.'],
    ['expired', '', 'The sign-in was not finished in time'],
  ] as const)('reports a %s sign-in and offers it again', async (state, message, expected) => {
    statusAnswer = status({ login: login({ state, message }) })
    wrap(<ChatGptSubscriptionPanel />)

    expect(await screen.findByRole('status')).toHaveTextContent(expected)
    expect(screen.getByRole('button', { name: 'Continue with ChatGPT' })).toBeInTheDocument()
  })

  it('reports a start that failed with the server sentence only', async () => {
    startLogin.mockRejectedValue(httpFailure(502, 'OpenAI did not answer. Try again in a minute.'))
    const user = userEvent.setup()
    wrap(<ChatGptSubscriptionPanel />)

    await user.click(await screen.findByRole('button', { name: 'Continue with ChatGPT' }))

    expect(
      await screen.findByText('OpenAI did not answer. Try again in a minute.')
    ).toBeInTheDocument()
    expect(screen.queryByText(/status code/)).not.toBeInTheDocument()
  })
})

describe('ChatGptSubscriptionPanel on a remote or Docker install', () => {
  it('explains the local tool, offers it from this server and shows the command', async () => {
    statusAnswer = status({ direct_sign_in: false })
    wrap(<ChatGptSubscriptionPanel />)

    expect(await screen.findByText('Sign in on your own computer')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Continue with ChatGPT' })).not.toBeInTheDocument()
    expect(screen.getByText(/not on the machine running OpenAlgo/)).toBeInTheDocument()
    const download = screen.getByRole('link', { name: 'Download the sign-in tool' })
    expect(download).toHaveAttribute('href', '/agent/api/chatgpt/sign-in-tool')
    expect(download).toHaveAttribute('download', 'chatgpt_sign_in.py')
    expect(
      screen.getByText(`python3 chatgpt_sign_in.py --server ${window.location.origin}`)
    ).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Get an import code' })).toBeInTheDocument()
  })

  it('moves to the transfer when the server refuses the direct start', async () => {
    startLogin.mockRejectedValue(
      httpFailure(403, 'This request came through a proxy. Sign in on your own computer instead.')
    )
    const user = userEvent.setup()
    wrap(<ChatGptSubscriptionPanel />)

    await user.click(await screen.findByRole('button', { name: 'Continue with ChatGPT' }))

    expect(await screen.findByText('Sign in on your own computer')).toBeInTheDocument()
    expect(screen.getByText(/came through a proxy/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Continue with ChatGPT' })).not.toBeInTheDocument()
    expect(openTab).not.toHaveBeenCalled()
  })

  it('shows a single-use code with its ten minute countdown and a copy button', async () => {
    statusAnswer = status({ direct_sign_in: false })
    issueCode.mockResolvedValue(importCode())
    const user = userEvent.setup()
    wrap(<ChatGptSubscriptionPanel />)

    await user.click(await screen.findByRole('button', { name: 'Get an import code' }))

    expect(await screen.findByText('K7QD-M2XP')).toBeInTheDocument()
    expect(screen.getByText(/Expires in (10:00|9:5\d)/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Copy code' }))
    expect(await navigator.clipboard.readText()).toBe('K7QD-M2XP')
  })

  it('hides a code that ran out and offers a new one', async () => {
    statusAnswer = status({ direct_sign_in: false })
    issueCode
      .mockResolvedValueOnce(importCode({ expires_at: inSeconds(-1) }))
      .mockResolvedValueOnce(importCode({ code: 'P4NW-8TQE' }))
    const user = userEvent.setup()
    wrap(<ChatGptSubscriptionPanel />)

    await user.click(await screen.findByRole('button', { name: 'Get an import code' }))

    expect(await screen.findByText('This code has expired. Get a new code.')).toBeInTheDocument()
    expect(screen.queryByText('K7QD-M2XP')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Get a new code' }))
    expect(await screen.findByText('P4NW-8TQE')).toBeInTheDocument()
    expect(issueCode).toHaveBeenCalledTimes(2)
  })

  it('refreshes when the import lands and drops the used code', async () => {
    statusAnswer = status({ direct_sign_in: false })
    issueCode.mockResolvedValue(importCode())
    const user = userEvent.setup()
    wrap(<ChatGptSubscriptionPanel />)

    await user.click(await screen.findByRole('button', { name: 'Get an import code' }))
    await screen.findByText('K7QD-M2XP')
    statusAnswer = signedIn({ direct_sign_in: false, transferred: true })
    testSocket.push('agent_sign_in', { provider: 'chatgpt' })

    expect(await screen.findByText('trader@example.com')).toBeInTheDocument()
    expect(screen.getByText('Your own computer, with the sign-in tool')).toBeInTheDocument()
    expect(screen.queryByText('K7QD-M2XP')).not.toBeInTheDocument()
    expect(screen.getByText("You're using your ChatGPT plan")).toBeInTheDocument()
  })

  it('leaves its timers behind when it goes away', async () => {
    const started = vi.spyOn(window, 'setInterval')
    const cleared = vi.spyOn(window, 'clearInterval')
    statusAnswer = status({ direct_sign_in: false })
    issueCode.mockResolvedValue(importCode())
    const user = userEvent.setup()
    const { unmount } = wrap(<ChatGptSubscriptionPanel />)

    await user.click(await screen.findByRole('button', { name: 'Get an import code' }))
    await screen.findByText(/Expires in/)
    const timers = started.mock.results.map((result) => result.value)
    expect(timers.length).toBeGreaterThan(0)

    unmount()

    for (const timer of timers) expect(cleared).toHaveBeenCalledWith(timer)
    started.mockRestore()
    cleared.mockRestore()
  })
})

describe('ChatGptSubscriptionPanel once signed in', () => {
  it('shows the email, plan usage allowed, the fingerprint, Manage usage and Disconnect', async () => {
    statusAnswer = signedIn()
    wrap(<ChatGptSubscriptionPanel />)

    expect(await screen.findByText('trader@example.com')).toBeInTheDocument()
    expect(screen.getByText('Plan usage allowed')).toBeInTheDocument()
    expect(screen.getByText('...9f2c sha256:0123456789ab')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Disconnect' })).toBeInTheDocument()
    const usage = screen.getByRole('link', { name: 'Manage usage' })
    expect(usage).toHaveAttribute('href', 'https://chatgpt.com/settings/usage')
    expect(usage).toHaveAttribute('rel', 'noopener noreferrer')
    expect(screen.queryByText("You're using your ChatGPT plan")).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Continue with ChatGPT' })).not.toBeInTheDocument()
  })

  it('says so when the sign-in does not allow plan usage', async () => {
    statusAnswer = signedIn({ plan_usage_allowed: false })
    wrap(<ChatGptSubscriptionPanel />)

    expect(await screen.findByText('Plan usage not allowed')).toBeInTheDocument()
    expect(screen.getByText(/does not allow plan usage/)).toBeInTheDocument()
  })

  it('asks first, then shows the server sentence after a confirmed revocation', async () => {
    statusAnswer = signedIn()
    disconnect.mockImplementation(async () => {
      statusAnswer = status()
      return { revoked: true, message: "Disconnected. OpenAI withdrew OpenAlgo's access." }
    })
    const user = userEvent.setup()
    wrap(<ChatGptSubscriptionPanel />)

    await user.click(await screen.findByRole('button', { name: 'Disconnect' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText(/asks OpenAI to withdraw/)).toBeInTheDocument()
    expect(within(dialog).getByText(/stays in the list/)).toBeInTheDocument()
    expect(disconnect).not.toHaveBeenCalled()

    await user.click(within(dialog).getByRole('button', { name: 'Disconnect' }))

    expect(
      await screen.findByText("Disconnected. OpenAI withdrew OpenAlgo's access.")
    ).toBeInTheDocument()
    expect(screen.queryByText(/ChatGPT Settings/)).not.toBeInTheDocument()
    expect(await screen.findByRole('button', { name: 'Continue with ChatGPT' })).toBeInTheDocument()
  })

  it.each([
    ['not confirmed', NOT_REVOKED_MESSAGE],
    ['transferred', TRANSFERRED_MESSAGE],
  ])('says once to remove access in ChatGPT Settings when revocation is %s', async (_case, sentence) => {
    statusAnswer = signedIn()
    disconnect.mockImplementation(async () => {
      statusAnswer = status({ account_saved: true, email: 'trader@example.com' })
      return { revoked: false, message: sentence }
    })
    const user = userEvent.setup()
    wrap(<ChatGptSubscriptionPanel />)

    await user.click(await screen.findByRole('button', { name: 'Disconnect' }))
    await user.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: 'Disconnect' })
    )

    const outcome = (await screen.findByText(sentence)).closest('output')
    expect(outcome?.textContent?.match(/ChatGPT Settings/g)).toHaveLength(1)
    expect(disconnect).toHaveBeenCalledWith({})
  })

  it('adds the ChatGPT Settings sentence itself when the server sent none', async () => {
    statusAnswer = signedIn()
    disconnect.mockImplementation(async () => {
      statusAnswer = status()
      return { revoked: false, message: '' }
    })
    const user = userEvent.setup()
    wrap(<ChatGptSubscriptionPanel />)

    await user.click(await screen.findByRole('button', { name: 'Disconnect' }))
    await user.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: 'Disconnect' })
    )

    const outcome = await screen.findByText(/OpenAlgo deleted its copy of your ChatGPT sign-in/)
    expect(outcome.closest('output')).toHaveTextContent(
      "remove OpenAlgo's access in your ChatGPT Settings as well"
    )
  })

  it('carries the ChatGPT Settings sentence on the Disconnect of a transferred sign-in', async () => {
    statusAnswer = signedIn({ transferred: true, direct_sign_in: false })
    const user = userEvent.setup()
    wrap(<ChatGptSubscriptionPanel />)

    await user.click(await screen.findByRole('button', { name: 'Disconnect' }))

    const dialog = await screen.findByRole('dialog')
    expect(
      within(dialog).getByText(/cannot yet withdraw a sign-in that was transferred/)
    ).toBeInTheDocument()
    expect(within(dialog).getByText(/ChatGPT Settings as well/)).toBeInTheDocument()
  })
})

describe('ChatGptSubscriptionPanel and the saved account', () => {
  it('offers to remove a saved account once signed out, and removes it', async () => {
    statusAnswer = status({ account_saved: true, email: 'trader@example.com' })
    disconnect.mockImplementation(async () => {
      statusAnswer = status()
      return { revoked: true, message: ACCOUNT_REMOVED_MESSAGE }
    })
    const user = userEvent.setup()
    wrap(<ChatGptSubscriptionPanel />)

    expect(await screen.findByText(/last signed in to \(trader@example\.com\)/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Remove saved ChatGPT account' }))

    expect(disconnect).toHaveBeenCalledWith({ forgetAccount: true })
    expect(await screen.findByText(ACCOUNT_REMOVED_MESSAGE)).toBeInTheDocument()
    await waitFor(() =>
      expect(
        screen.queryByRole('button', { name: 'Remove saved ChatGPT account' })
      ).not.toBeInTheDocument()
    )
    expect(screen.getByRole('button', { name: 'Continue with ChatGPT' })).toBeInTheDocument()
  })

  it('offers it beside the failure that asks for it, on the transfer too', async () => {
    statusAnswer = status({
      account_saved: true,
      direct_sign_in: false,
      login: login({ state: 'failed', message: DIFFERENT_ACCOUNT }),
    })
    wrap(<ChatGptSubscriptionPanel />)

    expect(await screen.findByRole('status')).toHaveTextContent('remove the saved account first')
    expect(screen.getByText('Sign in on your own computer')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Remove saved ChatGPT account' })).toBeInTheDocument()
  })

  it('shows the server sentence when the account could not be removed', async () => {
    statusAnswer = status({ account_saved: true })
    disconnect.mockRejectedValue(
      httpFailure(500, 'OpenAlgo could not save the ChatGPT sign-in. Try again.')
    )
    const user = userEvent.setup()
    wrap(<ChatGptSubscriptionPanel />)

    await user.click(await screen.findByRole('button', { name: 'Remove saved ChatGPT account' }))

    expect(
      await screen.findByText('OpenAlgo could not save the ChatGPT sign-in. Try again.')
    ).toBeInTheDocument()
  })

  it('offers nothing to remove while signed in or with no saved account', async () => {
    statusAnswer = signedIn()
    const first = wrap(<ChatGptSubscriptionPanel />)
    await screen.findByText('trader@example.com')
    expect(
      screen.queryByRole('button', { name: 'Remove saved ChatGPT account' })
    ).not.toBeInTheDocument()
    first.unmount()

    statusAnswer = status()
    wrap(<ChatGptSubscriptionPanel />)
    await screen.findByRole('button', { name: 'Continue with ChatGPT' })
    expect(
      screen.queryByRole('button', { name: 'Remove saved ChatGPT account' })
    ).not.toBeInTheDocument()
  })
})

describe('ChatGptSubscriptionPanel notices', () => {
  it('asks a trader whose earlier sign-in was removed to sign in again', async () => {
    statusAnswer = status({ old_sign_in_removed: true })
    wrap(<ChatGptSubscriptionPanel />)

    expect(await screen.findByText(/earlier ChatGPT sign-in was removed/)).toBeInTheDocument()
  })

  it('drops that notice once signed in again', async () => {
    statusAnswer = signedIn({ old_sign_in_removed: true })
    wrap(<ChatGptSubscriptionPanel />)

    await screen.findByText('trader@example.com')
    expect(screen.queryByText(/earlier ChatGPT sign-in was removed/)).not.toBeInTheDocument()
  })

  it('says so plainly when the status cannot be read, without a transport error', async () => {
    statusFailure = new Error('Request failed with status code 500')
    wrap(<ChatGptSubscriptionPanel />)

    expect(
      await screen.findByText('OpenAlgo could not read whether a ChatGPT plan is signed in.')
    ).toBeInTheDocument()
    expect(screen.queryByText(/status code/)).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument()
  })
})

describe('ChatGptSubscriptionPanel keeps secrets out of storage and logs', () => {
  const consoleSpies: Array<ReturnType<typeof vi.spyOn>> = []

  beforeEach(() => {
    for (const method of ['log', 'info', 'debug', 'warn', 'error'] as const) {
      consoleSpies.push(vi.spyOn(console, method))
    }
  })

  afterEach(() => {
    for (const spy of consoleSpies.splice(0)) spy.mockRestore()
  })

  function storages(): Storage[] {
    return [globalThis.localStorage, globalThis.sessionStorage].filter(
      (storage): storage is Storage => typeof storage?.setItem === 'function'
    )
  }

  it('never stores or logs the sign-in address, its state or nonce, or an import code', async () => {
    const setItems = [...new Set(storages().map((storage) => Object.getPrototypeOf(storage)))].map(
      (prototype) => vi.spyOn(prototype, 'setItem')
    )
    pendingStart()
    const user = userEvent.setup()
    const { client, unmount } = wrap(<ChatGptSubscriptionPanel />)

    await user.click(await screen.findByRole('button', { name: 'Continue with ChatGPT' }))
    await screen.findByText('Waiting for you to finish signing in')
    const cached = JSON.stringify(client.getQueryData(agentQueryKeys.chatgpt()))
    expect(cached).not.toContain(STATE_VALUE)
    expect(cached).not.toContain(NONCE_VALUE)
    unmount()

    statusAnswer = status({ direct_sign_in: false })
    issueCode.mockResolvedValue(importCode())
    const second = wrap(<ChatGptSubscriptionPanel />)
    await user.click(await screen.findByRole('button', { name: 'Get an import code' }))
    await screen.findByText('K7QD-M2XP')
    await user.click(screen.getByRole('button', { name: 'Copy code' }))
    expect(JSON.stringify(second.client.getQueryData(agentQueryKeys.chatgpt()))).not.toContain(
      'K7QD-M2XP'
    )

    for (const setItem of setItems) expect(setItem).not.toHaveBeenCalled()
    for (const storage of storages()) {
      const stored = JSON.stringify({ ...storage })
      for (const secret of [STATE_VALUE, NONCE_VALUE, 'K7QD-M2XP']) {
        expect(stored).not.toContain(secret)
      }
    }
    for (const spy of consoleSpies) expect(spy).not.toHaveBeenCalled()
    for (const setItem of setItems) setItem.mockRestore()
  })

  it('never renders a field the status contract does not name', async () => {
    statusAnswer = {
      ...signedIn(),
      ...({ refresh_token: 'rt_live_do_not_render_me' } as Record<string, unknown>),
    } as ChatGptStatus
    const { container } = wrap(<ChatGptSubscriptionPanel />)

    await screen.findByText('trader@example.com')
    expect(container.textContent).not.toContain('rt_live_do_not_render_me')
  })

  it.each([
    'components/agent/config/ChatGptSubscriptionPanel.tsx',
    'components/agent/config/chatGptSignIn.ts',
    'components/agent/config/useSecondsLeft.ts',
  ])('%s never touches browser storage or the console', (file) => {
    const source = readFileSync(join(process.cwd(), 'src', file), 'utf8')
    expect(source).not.toMatch(/\b(?:localStorage|sessionStorage|indexedDB|document\.cookie)\b/)
    expect(source).not.toMatch(/\bconsole\./)
  })
})
