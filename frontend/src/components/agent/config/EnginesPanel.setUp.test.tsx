/** One press of Set up on an engine's row, from nothing installed to ready. */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { EngineSignInFlow, EngineSnapshot, EnginesListing } from '@/api/agentEngines'
import { AgentEvents } from '@/components/agent/AgentEvents'
import {
  claudeSnapshot,
  codexSnapshot,
  listing,
  opencodeSnapshot,
  signInFlow,
} from '@/test/engineFixtures'
import { testSocket } from '@/test/fakeSocket'
import { render, screen, userEvent, waitFor, within } from '@/test/test-utils'
import { EngineRows } from './EnginesPanel'

const api = vi.hoisted(() => ({
  getEngines: vi.fn(),
  installEngine: vi.fn(),
  refreshEngines: vi.fn(),
  startEngineSignIn: vi.fn(),
  getEngineSignIn: vi.fn(),
  setUpEngine: vi.fn(),
  testEngine: vi.fn(),
}))

vi.mock('@/api/agentEngines', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agentEngines')>()),
  ...api,
}))

vi.mock('@/components/socket/SocketProvider', async () => {
  const { testSocket } = await import('@/test/fakeSocket')
  return { useSocketContext: () => ({ socket: testSocket, playAlertSound: () => {} }) }
})

const STATUS = { selector: '[data-settings-status]' }
const OWN = {
  state: 'absent' as const,
  version: '2.5.1',
  bytes: 136_000_000,
  done: 0,
  reason: null,
}
const NOTHING = signInFlow({
  flow_id: null,
  state: 'idle',
  verification_url: null,
  user_code: null,
  expires_at: null,
})

const missing = opencodeSnapshot({
  installed: false,
  path: null,
  candidates: [],
  version: null,
  signed_in: null,
  sign_in_method: null,
  own_copy: OWN,
  set_up_step: 'install',
  tests_after_sign_in: true,
})
const installing = {
  ...missing,
  own_copy: { ...OWN, state: 'installing' as const, done: 40_000_000 },
  set_up_step: null,
}
const signedOut = codexSnapshot({
  signed_in: false,
  set_up_step: 'sign_in',
  tests_after_sign_in: true,
})

let served: EnginesListing

function serve(...engines: EngineSnapshot[]) {
  served = listing(engines)
}

/** Set up answers with `engine`, which the listing then shows. */
function setsUp(engine: EngineSnapshot) {
  api.setUpEngine.mockImplementation(async () => {
    serve(engine)
    return engine
  })
}

function renderPanel() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <AgentEvents />
      <EngineRows />
    </QueryClientProvider>
  )
  return client
}

async function openMore() {
  await userEvent.click(await screen.findByRole('button', { name: /^More providers/ }))
}

const card = (name: string) => screen.findByRole('region', { name })

async function press(region: HTMLElement, name: string | RegExp) {
  await userEvent.click(within(region).getByRole('button', { name }))
}

function refused(message: string) {
  return Object.assign(new Error('Request failed'), {
    response: { status: 409, data: { status: 'error', message } },
  })
}

beforeEach(() => {
  for (const fn of Object.values(api)) fn.mockReset()
  api.getEngines.mockImplementation(async () => served)
  api.refreshEngines.mockResolvedValue(undefined)
  api.getEngineSignIn.mockResolvedValue(NOTHING)
})

describe('Set up on an engine OpenAlgo may install', () => {
  it('says what it downloads and spends, then installs, tests and is ready from one press', async () => {
    serve(missing)
    setsUp(installing)
    const client = renderPanel()
    await openMore()
    const opencode = await card('OpenCode')
    expect(
      within(opencode).getByText(
        /Set up downloads OpenCode 2.5.1 \(136 MB\), then sends one short test request/,
        STATUS
      )
    ).toBeVisible()
    await client.refetchQueries()
    expect(api.setUpEngine).not.toHaveBeenCalled()

    await press(opencode, 'Set up')

    expect(await within(opencode).findByRole('status')).toHaveTextContent(
      'Installing OpenCode 2.5.1: 40 of 136 MB.'
    )
    expect(within(opencode).queryByText('npm install -g opencode-ai')).toBeNull()

    serve(opencodeSnapshot({ test_waiting: true }))
    testSocket.push('agent_engines', {})
    expect(await within(opencode).findByText('Checking safety', STATUS)).toBeVisible()

    serve(opencodeSnapshot({ confinement: 'confined', enabled: true }))
    testSocket.push('agent_engines', {})
    expect(await within(opencode).findByText('Ready', STATUS)).toBeVisible()

    expect(api.setUpEngine).toHaveBeenCalledExactlyOnceWith('opencode', 'install', true)
    expect(api.testEngine).not.toHaveBeenCalled()
  })

  it('opens and closes on the name alone, and Set up then takes the step it describes', async () => {
    serve(missing)
    setsUp(installing)
    renderPanel()
    await openMore()
    const opencode = await card('OpenCode')
    const name = within(opencode).getByRole('button', { name: 'OpenCode' })
    expect(name).toHaveAttribute('aria-expanded', 'false')

    await userEvent.click(name)
    expect(name).toHaveAttribute('aria-expanded', 'true')
    const steps = within(opencode).getByRole('list', { name: 'Setting up OpenCode' })
    expect(steps.closest(`[id="${name.getAttribute('aria-controls')}"]`)).not.toBeNull()
    expect(steps).toHaveTextContent('Press Test after the steps above')
    expect(within(opencode).getByText('Not installed', STATUS)).toBeVisible()
    await userEvent.click(name)
    expect(steps).not.toBeInTheDocument()
    expect(api.setUpEngine).not.toHaveBeenCalled()

    const setUp = within(opencode).getByRole('button', { name: 'Set up' })
    expect(setUp).toHaveAccessibleDescription(/^Not installed\. Set up downloads OpenCode 2\.5\.1/)
    await userEvent.click(setUp)
    expect(api.setUpEngine).toHaveBeenCalledExactlyOnceWith('opencode', 'install', true)
    expect(name).toHaveAttribute('aria-expanded', 'true')
  })

  it('only closes an open card, whatever step comes up under the finger', async () => {
    serve(missing)
    setsUp(installing)
    renderPanel()
    await openMore()
    const opencode = await card('OpenCode')
    await press(opencode, 'Set up')
    await within(opencode).findByRole('status')

    serve({ ...missing, own_copy: { ...OWN, state: 'failed', reason: 'HTTP 503.' } })
    testSocket.push('agent_engines', {})
    await within(opencode).findByText('HTTP 503.')
    const close = within(opencode).getByRole('button', { name: 'Close' })
    expect(close).not.toHaveAccessibleDescription()
    expect(within(opencode).queryByRole('button', { name: 'Set up' })).toBeNull()

    await userEvent.click(close)
    expect(within(opencode).getByRole('button', { name: 'Set up' })).toBeVisible()
    expect(api.setUpEngine).toHaveBeenCalledOnce()
  })

  it('says that it looks again before and after the download, and asks for no install then', async () => {
    const looking = { ...missing, checking: true, set_up_step: null }
    serve(missing)
    setsUp(looking)
    renderPanel()
    await openMore()
    const opencode = await card('OpenCode')
    await press(opencode, 'Set up')
    expect(
      await within(opencode).findByText('Looking for OpenCode on this machine', STATUS)
    ).toBeVisible()
    expect(within(opencode).getByRole('status')).toHaveTextContent(
      'OpenAlgo is looking for OpenCode on this machine before it downloads it.'
    )

    serve({ ...looking, own_copy: { ...OWN, state: 'installed' } })
    testSocket.push('agent_engines', {})
    expect(await within(opencode).findByText('Installed, being checked', STATUS)).toBeVisible()
    expect(within(opencode).getByRole('status')).toHaveTextContent(
      'OpenAlgo installed OpenCode and is checking it.'
    )
    expect(within(opencode).queryByText('npm install -g opencode-ai')).toBeNull()
    expect(within(opencode).queryByRole('button', { name: /^Install/ })).toBeNull()
  })

  it.each([
    ['its own copy does not start', null, ['npm install -g opencode-ai', 'Install OpenCode 2.5.1']],
    ['the path saved for it is gone', '/gone/opencode', []],
  ])('says so when %s, and not that it is being checked', async (_why, cli_path, ways) => {
    const reason = 'OpenCode does not run here.'
    const own_copy = { ...OWN, state: 'installed' as const }
    serve({ ...missing, own_copy, cli_path, reason, set_up_step: null })
    renderPanel()
    await openMore()
    const opencode = await card('OpenCode')
    expect(within(opencode).getByText(reason, STATUS)).toBeVisible()

    await press(opencode, 'Set up')
    expect(within(opencode).getByRole('alert')).toHaveTextContent(reason)
    expect(within(opencode).getAllByText(reason)).toHaveLength(1)
    const shown = [
      within(opencode).queryByText('npm install -g opencode-ai'),
      within(opencode).queryByRole('button', { name: /^Install/ }),
    ]
    expect(shown.filter(Boolean).map((element) => element?.textContent)).toEqual(ways)
    expect(api.setUpEngine).not.toHaveBeenCalled()
  })

  it('keeps the open row where it was opened until it is closed', async () => {
    serve(missing, claudeSnapshot())
    setsUp(installing)
    renderPanel()
    await openMore()
    await press(await card('OpenCode'), 'Set up')

    serve(opencodeSnapshot({ confinement: 'confined', enabled: true }), claudeSnapshot())
    testSocket.push('agent_engines', {})
    await within(await card('OpenCode')).findByText('Ready', STATUS)
    expect(screen.getByRole('button', { name: /^More providers/ })).toBeVisible()

    await press(await card('OpenCode'), 'Close')
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: /^More providers/ })).toBeNull()
    )
    expect(within(await card('OpenCode')).getByRole('button', { name: 'Manage' })).toBeVisible()
  })

  it('says why an install failed, and tries again from the card or the row', async () => {
    const failed = {
      ...missing,
      own_copy: { ...OWN, state: 'failed' as const, reason: 'The download failed with HTTP 503.' },
    }
    serve(missing)
    setsUp(failed)
    renderPanel()
    await openMore()
    const opencode = await card('OpenCode')
    await press(opencode, 'Set up')

    const status = await within(opencode).findByText('Could not be installed', STATUS)
    expect(within(opencode).getByText('The download failed with HTTP 503.')).toBeVisible()
    api.installEngine.mockResolvedValue(undefined)
    await press(opencode, 'Try installing OpenCode 2.5.1 again')
    expect(api.installEngine).toHaveBeenCalledExactlyOnceWith('opencode')
    expect(api.setUpEngine).toHaveBeenCalledOnce()

    await press(opencode, 'Close')
    expect(status).toHaveTextContent(
      /^Could not be installed\. The download failed with HTTP 503\. Set up downloads OpenCode/
    )
    await press(opencode, 'Set up')
    expect(api.setUpEngine).toHaveBeenCalledTimes(2)
  })

  it('only opens a heavy one, which keeps its own Install button', async () => {
    serve({ ...missing, set_up_step: null })
    api.installEngine.mockResolvedValue(undefined)
    renderPanel()
    await openMore()
    const opencode = await card('OpenCode')
    expect(within(opencode).getByText('Not installed', STATUS)).toBeVisible()

    await press(opencode, 'Set up')
    expect(api.setUpEngine).not.toHaveBeenCalled()
    await press(opencode, 'Install OpenCode 2.5.1')
    expect(api.installEngine).toHaveBeenCalledExactlyOnceWith('opencode')
  })

  it('goes on from Check again once the trader ran the vendor install', async () => {
    serve(
      claudeSnapshot({
        installed: false,
        path: null,
        candidates: [],
        version: null,
        signed_in: null,
        sign_in_method: null,
        tests_after_sign_in: true,
      })
    )
    renderPanel()
    await openMore()
    const claude = await card('Claude Code')
    await press(claude, 'Set up')
    expect(
      within(claude).getByText('Starts by itself after the steps above, with one short request')
    ).toBeVisible()
    expect(api.setUpEngine).not.toHaveBeenCalled()
    expect(within(claude).queryByRole('alert')).toBeNull()

    await press(claude, 'Check again')
    expect(api.refreshEngines).toHaveBeenLastCalledWith('claude_code')
  })
})

describe('Set up on an engine that is signed out', () => {
  const live: EngineSignInFlow = signInFlow()

  function startsSignIn() {
    api.setUpEngine.mockImplementation(async () => {
      api.getEngineSignIn.mockResolvedValue(live)
      serve({ ...signedOut, signing_in: true, set_up_step: null })
      return served.engines[0]
    })
  }

  it('starts its sign-in and shows the code, with no second button to press', async () => {
    serve(signedOut)
    startsSignIn()
    renderPanel()
    const codex = await card('Codex')
    expect(
      within(codex).getByText(/^Not signed in\. Set up starts its sign-in/, STATUS)
    ).toBeVisible()

    await press(codex, 'Set up')

    expect(await within(codex).findByText('ABCD-EFGH')).toBeVisible()
    expect(within(codex).getByText('Waiting for you to sign in', STATUS)).toBeVisible()
    expect(within(codex).queryByRole('button', { name: 'Sign in to Codex' })).toBeNull()
    expect(api.setUpEngine).toHaveBeenCalledExactlyOnceWith('codex', 'sign_in', true)
    expect(api.startEngineSignIn).not.toHaveBeenCalled()
  })

  it('shows the code of a sign-in that was still starting when the push was lost', async () => {
    serve(signedOut)
    api.setUpEngine.mockImplementation(async () => {
      let asked = 0
      api.getEngineSignIn.mockImplementation(async () => {
        asked += 1
        return asked > 2 ? live : signInFlow({ state: 'starting', user_code: null })
      })
      serve({ ...signedOut, signing_in: true, set_up_step: null })
      return served.engines[0]
    })
    renderPanel()
    const codex = await card('Codex')
    await press(codex, 'Set up')

    expect(await within(codex).findByText('ABCD-EFGH', {}, { timeout: 8_000 })).toBeVisible()
  }, 12_000)

  it.each([
    ['ran out of time', 'expired' as const, 'The code was not entered in time.'],
    ['failed', 'failed' as const, 'Codex refused the sign-in.'],
  ])('says so when the sign-in %s, and offers it again', async (_how, state, message) => {
    serve(signedOut)
    startsSignIn()
    renderPanel()
    const codex = await card('Codex')
    await press(codex, 'Set up')
    await within(codex).findByText('ABCD-EFGH')

    api.getEngineSignIn.mockResolvedValue(
      signInFlow({ state, message, user_code: null, verification_url: null })
    )
    serve(signedOut)
    testSocket.push('agent_sign_in', { provider: 'codex' })

    expect(await within(codex).findByText(message)).toBeVisible()
    expect(within(codex).getByRole('button', { name: 'Sign in to Codex' })).toBeEnabled()
    await press(codex, 'Codex')
    expect(
      within(codex).getByText(/^Not signed in\. Set up starts its sign-in/, STATUS)
    ).toBeVisible()
  })

  it('says so when a sign-in ended before the page could show it', async () => {
    serve(signedOut)
    api.setUpEngine.mockImplementation(async () => {
      api.getEngineSignIn.mockResolvedValue(
        signInFlow({ state: 'failed', message: 'Codex stopped.', user_code: null })
      )
      return { ...signedOut, signing_in: true, set_up_step: null }
    })
    renderPanel()
    const codex = await card('Codex')
    await press(codex, 'Set up')

    expect(await within(codex).findByText('Codex stopped.')).toBeVisible()
    expect(await within(codex).findByRole('button', { name: 'Sign in to Codex' })).toBeEnabled()
  })

  it('says why it could not start, and leaves its own button', async () => {
    serve(signedOut)
    api.setUpEngine.mockRejectedValue(refused('Two sign-ins are already running.'))
    renderPanel()
    const codex = await card('Codex')
    await press(codex, 'Set up')

    expect(await within(codex).findByRole('alert')).toHaveTextContent(
      'Two sign-ins are already running.'
    )
    expect(within(codex).getByRole('button', { name: 'Sign in to Codex' })).toBeEnabled()
  })

  it('keeps why it could not start for a card that was closed by then', async () => {
    let refuse = () => {}
    serve(signedOut)
    api.setUpEngine.mockImplementation(
      () =>
        new Promise((_done, reject) => {
          refuse = () => reject(refused('Two sign-ins are already running.'))
        })
    )
    renderPanel()
    const codex = await card('Codex')
    await press(codex, 'Set up')
    await press(codex, 'Close')
    const read = api.getEngines.mock.calls.length
    refuse()
    await waitFor(() => expect(api.getEngines.mock.calls.length).toBeGreaterThan(read))

    await press(codex, 'Codex')
    expect(within(codex).getByRole('alert')).toHaveTextContent('Two sign-ins are already running.')
    await press(codex, 'Close')
    await press(codex, 'Codex')
    expect(within(codex).queryByRole('alert')).toBeNull()
  })
})

describe('Set up after a step stopped', () => {
  const ended = {
    result: 'inconclusive' as const,
    message: "OpenAlgo stopped while Claude Code's safety check ran, so it did not finish.",
    at: 1,
    automatic: true,
    version: null,
    refused: false,
  }

  it('runs a test that did not finish again, saying why and what it spends first', async () => {
    const engine = claudeSnapshot({ set_up_step: 'test', last_test: ended })
    serve(engine)
    setsUp({ ...engine, test_waiting: true, set_up_step: null })
    renderPanel()
    const claude = await card('Claude Code')
    expect(within(claude).getByText(/^OpenAlgo stopped while/, STATUS)).toHaveTextContent(
      'so it did not finish. Set up tries again, with one short test request on its account.'
    )

    await press(claude, 'Set up')
    expect(await within(claude).findByText('Checking safety', STATUS)).toBeVisible()
    expect(api.setUpEngine).toHaveBeenCalledExactlyOnceWith('claude_code', 'test', false)
  })

  it('says once why a safety test failed, in full in the alert', async () => {
    const reason = 'Claude Code ran a shell command during the safety test.'
    const message = `Claude Code did not pass the safety test, so it answers no chat until it does. ${reason}`
    const failed = claudeSnapshot({
      confinement: 'cannot_confine',
      confinement_reason: reason,
      last_test: { ...ended, result: 'fail', message },
    })
    serve(failed)
    renderPanel()
    const claude = await card('Claude Code')
    await press(claude, 'Manage')

    expect(await within(claude).findByRole('alert')).toHaveTextContent(message)
    expect(within(claude).queryByText(reason)).toBeNull()

    serve({ ...failed, testing: true })
    testSocket.push('agent_engines', {})
    expect(await within(claude).findByText(reason)).toBeVisible()
    expect(within(claude).queryByRole('alert')).toBeNull()
  })

  it('keeps the reason of an engine that broke out in a chat, which its last test does not say', async () => {
    const reason = 'Claude Code read a file in a chat.'
    serve(
      claudeSnapshot({
        confinement: 'cannot_confine',
        confinement_reason: reason,
        last_test: { ...ended, result: 'pass', message: 'Claude Code passed the safety test.' },
      })
    )
    renderPanel()
    const claude = await card('Claude Code')
    await press(claude, 'Manage')
    expect(within(claude).getByText(reason)).toBeVisible()
  })

  it('starts nothing on an engine that is off', async () => {
    serve(claudeSnapshot({ switched_off: true }))
    renderPanel()
    const claude = await card('Claude Code')
    await press(claude, 'Set up')
    expect(within(claude).queryByRole('list', { name: 'Setting up Claude Code' })).toBeNull()
    expect(api.setUpEngine).not.toHaveBeenCalled()
  })
})
