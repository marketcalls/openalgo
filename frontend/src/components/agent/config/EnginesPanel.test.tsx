import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { EngineSignInFlow, EngineSnapshot, EnginesListing } from '@/api/agentEngines'
import {
  claudeSnapshot,
  codexSnapshot,
  grokSnapshot,
  listing,
  signInFlow,
} from '@/test/engineFixtures'
import { fireEvent, render, screen, userEvent, waitFor, within } from '@/test/test-utils'
import { EnginesPanel } from './EnginesPanel'
import { type EngineRowState, engineRowState } from './engineRowState'

const api = vi.hoisted(() => ({
  getEngines: vi.fn(),
  refreshEngines: vi.fn(),
  updateEngine: vi.fn(),
  startEngineSignIn: vi.fn(),
  getEngineSignIn: vi.fn(),
  cancelEngineSignIn: vi.fn(),
  signOutEngine: vi.fn(),
  setEngineEnabled: vi.fn(),
  addEngineModel: vi.fn(),
}))

vi.mock('@/api/agentEngines', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agentEngines')>()),
  ...api,
}))

let served: EnginesListing

function idleFlow(kind: EngineSignInFlow['kind'] = 'codex'): EngineSignInFlow {
  return signInFlow({
    kind,
    flow_id: null,
    state: 'idle',
    verification_url: null,
    user_code: null,
    expires_at: null,
  })
}

function renderPanel() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <EnginesPanel />
    </QueryClientProvider>
  )
}

/** The start route answers `flow`, and the poll answers it from then on. */
function startsWith(flow: EngineSignInFlow) {
  api.startEngineSignIn.mockImplementation(async () => {
    api.getEngineSignIn.mockResolvedValue(flow)
    return flow
  })
}

function row(name: string) {
  return screen.findByRole('region', { name })
}

function serverRefusal(message: string) {
  return Object.assign(new Error('Request failed with status code 400'), {
    response: { status: 400, data: { status: 'error', message } },
  })
}

beforeEach(() => {
  for (const fn of Object.values(api)) fn.mockReset()
  served = listing([claudeSnapshot(), codexSnapshot(), grokSnapshot()])
  api.getEngines.mockImplementation(async () => served)
  api.refreshEngines.mockResolvedValue(undefined)
  api.getEngineSignIn.mockImplementation(async (kind: EngineSignInFlow['kind']) => idleFlow(kind))
})

describe('engineRowState', () => {
  const vectors: Array<[string, Partial<EngineSnapshot>, EngineRowState]> = [
    ['not available here', { available: false }, 'unavailable'],
    [
      'not available wins before the first probe',
      { available: false, checked_at: null, installed: false },
      'unavailable',
    ],
    ['never probed', { checked_at: null }, 'loading'],
    ['no program found', { installed: false, path: null, version: null }, 'not_installed'],
    ['found, but no version answer', { version: null }, 'error'],
    ['a timeout is never read as not installed', { installed: true, version: null }, 'error'],
    ['older than the floor', { needs_update: true }, 'error'],
    ['signed out', { signed_in: false }, 'signed_out'],
    [
      'signed out comes before cannot be confined',
      { signed_in: false, confinement: 'cannot_confine' },
      'signed_out',
    ],
    ['signed in, not tested', {}, 'untested'],
    ['sign-in not reported', { signed_in: null }, 'untested'],
    ['cannot be confined', { confinement: 'cannot_confine' }, 'cannot_confine'],
    ['confined', { confinement: 'confined' }, 'ready'],
  ]

  it.each(vectors)('%s', (_name, overrides, expected) => {
    expect(engineRowState(codexSnapshot(overrides))).toBe(expected)
  })
})

describe('EnginesPanel', () => {
  it('lists each engine by its plain-text name, in the order the server sends', async () => {
    renderPanel()

    await row('Claude Code')
    const headings = screen.getAllByRole('heading', { level: 3 }).map((h) => h.textContent)
    expect(headings).toEqual(['Claude Code', 'Codex', 'Grok Build'])
  })

  it('says a row is still being checked before its first probe', async () => {
    served = listing([codexSnapshot({ checked_at: null })], { refreshing: true })
    renderPanel()

    const codex = await row('Codex')
    expect(within(codex).getByText('Checking')).toBeInTheDocument()
    expect(within(codex).getByText(/Checking whether Codex is installed/)).toBeInTheDocument()
  })

  it('shows Grok Build as not available on Windows, with nothing to install or sign in', async () => {
    served = listing([
      grokSnapshot({
        available: false,
        unavailable_reason: 'Grok Build is not available on Windows.',
        installed: false,
        path: null,
        version: null,
        signed_in: null,
      }),
    ])
    renderPanel()

    const grok = await row('Grok Build')
    expect(within(grok).getByText('Grok Build is not available on Windows.')).toBeInTheDocument()
    expect(within(grok).getByText('Not available')).toBeInTheDocument()
    expect(within(grok).queryByRole('button')).not.toBeInTheDocument()
    expect(grok.textContent).not.toContain('install.sh')
  })

  it('offers the vendor install command and a re-check when a CLI is missing', async () => {
    served = listing([
      codexSnapshot({ installed: false, path: null, candidates: [], version: null }),
    ])
    const user = userEvent.setup()
    renderPanel()

    const codex = await row('Codex')
    expect(within(codex).getByText('Not installed')).toBeInTheDocument()
    expect(within(codex).getByText('npm install -g @openai/codex')).toBeInTheDocument()
    expect(within(codex).getByText(/on the machine running OpenAlgo/)).toBeInTheDocument()
    expect(within(codex).queryByRole('button', { name: /Sign in/ })).not.toBeInTheDocument()

    const docs = within(codex).getByRole('link', { name: 'Codex install instructions' })
    expect(docs).toHaveAttribute('rel', 'noopener noreferrer')

    await user.click(within(codex).getByRole('button', { name: 'Copy command' }))
    expect(await navigator.clipboard.readText()).toBe('npm install -g @openai/codex')

    await user.click(within(codex).getByRole('button', { name: 'Check again' }))
    expect(api.refreshEngines).toHaveBeenCalledTimes(1)
  })

  it('names the problem when a program was found but did not answer', async () => {
    served = listing([
      codexSnapshot({
        version: null,
        signed_in: null,
        reason: 'Codex did not answer within 8 seconds. Check again in a moment.',
      }),
    ])
    renderPanel()

    const codex = await row('Codex')
    expect(within(codex).getByText('Needs attention')).toBeInTheDocument()
    expect(within(codex).getByText(/did not answer within 8 seconds/)).toBeInTheDocument()
    expect(within(codex).getByRole('button', { name: 'Check again' })).toBeInTheDocument()
    expect(within(codex).queryByText('Not installed')).not.toBeInTheDocument()
  })

  it('shows the update command for a CLI below its floor', async () => {
    served = listing([
      codexSnapshot({
        version: '0.140.0',
        needs_update: true,
        reason: 'Update Codex on the machine running OpenAlgo: 0.140.0 is older than 0.146.0.',
        models_note: 'Update Codex to see its models.',
      }),
    ])
    renderPanel()

    const codex = await row('Codex')
    expect(within(codex).getByText('Needs an update')).toBeInTheDocument()
    expect(within(codex).getByText(/older than 0.146.0/)).toBeInTheDocument()
    expect(within(codex).getByText('Update Codex to see its models.')).toBeInTheDocument()
    expect(within(codex).getByText('npm install -g @openai/codex')).toBeInTheDocument()
  })

  it('gives Claude Code the exact server command and no sign-in button', async () => {
    const command =
      'sudo -u openalgo env HOME=/opt/openalgo/tmp /opt/openalgo/tmp/.local/bin/claude auth login'
    served = listing([claudeSnapshot({ signed_in: false, sign_in_command: command })], {
      run_as: { user: 'openalgo', home: '/opt/openalgo/tmp' },
    })
    const user = userEvent.setup()
    renderPanel()

    const claude = await row('Claude Code')
    expect(within(claude).getByText('Signed out')).toBeInTheDocument()
    expect(within(claude).getByText(command)).toBeInTheDocument()
    expect(within(claude).getByText(/OpenAlgo never signs in to Claude Code for you/)).toBeVisible()
    expect(within(claude).queryByRole('button', { name: /sign in/i })).not.toBeInTheDocument()
    expect(screen.getByText(/OpenAlgo runs as the user/)).toHaveTextContent('openalgo')

    await user.click(within(claude).getByRole('button', { name: 'Copy command' }))
    expect(await navigator.clipboard.readText()).toBe(command)
    expect(api.startEngineSignIn).not.toHaveBeenCalled()
  })

  it('starts the vendor device login for Codex and shows its code and link', async () => {
    served = listing([codexSnapshot({ signed_in: false })])
    startsWith(signInFlow())
    renderPanel()

    const codex = await row('Codex')
    await userEvent.click(within(codex).getByRole('button', { name: 'Sign in to Codex' }))

    expect(await within(codex).findByText('ABCD-EFGH')).toBeInTheDocument()
    expect(api.startEngineSignIn).toHaveBeenCalledWith('codex', false)
    const link = within(codex).getByRole('link', { name: 'auth.openai.com/codex/device' })
    expect(link).toHaveAttribute('target', '_blank')
    expect(link).toHaveAttribute('rel', 'noopener noreferrer')
    expect(
      within(codex).queryByRole('button', { name: 'Sign in to Codex' })
    ).not.toBeInTheDocument()
  })

  it('starts Grok Build the same way, with its own allowlist', async () => {
    served = listing([grokSnapshot({ signed_in: false })])
    const flow = signInFlow({
      kind: 'grok',
      verification_url: 'https://accounts.x.ai/device?user_code=QWER-TYUI',
      user_code: 'QWER-TYUI',
    })
    startsWith(flow)
    renderPanel()

    const grok = await row('Grok Build')
    await userEvent.click(within(grok).getByRole('button', { name: 'Sign in to Grok Build' }))

    expect(await within(grok).findByText('QWER-TYUI')).toBeInTheDocument()
    expect(api.startEngineSignIn).toHaveBeenCalledWith('grok', false)
    expect(within(grok).getByRole('link', { name: 'accounts.x.ai/device' })).toBeInTheDocument()
  })

  it('shows a sign-in that is already running when the page opens', async () => {
    served = listing([codexSnapshot({ signed_in: false })])
    api.getEngineSignIn.mockResolvedValue(signInFlow({ flow_id: 'flow-from-another-tab' }))
    renderPanel()

    const codex = await row('Codex')
    expect(await within(codex).findByText('ABCD-EFGH')).toBeInTheDocument()
    expect(within(codex).queryByRole('button', { name: 'Sign in to Codex' })).toBeNull()
    expect(within(codex).getByRole('button', { name: 'Cancel sign-in' })).toBeInTheDocument()
  })

  it('does not replay an old finished sign-in from before the page opened', async () => {
    served = listing([codexSnapshot({ signed_in: false })])
    api.getEngineSignIn.mockResolvedValue(
      signInFlow({ flow_id: 'old', state: 'failed', message: 'Old failure.', user_code: null })
    )
    renderPanel()

    const codex = await row('Codex')
    expect(await within(codex).findByRole('button', { name: 'Sign in to Codex' })).toBeVisible()
    await waitFor(() => expect(api.getEngineSignIn).toHaveBeenCalledWith('codex'))
    expect(within(codex).queryByText('Old failure.')).toBeNull()
  })

  it('cancels a sign-in, says so, and offers it again', async () => {
    served = listing([codexSnapshot({ signed_in: false })])
    startsWith(signInFlow())
    api.cancelEngineSignIn.mockResolvedValue(signInFlow({ state: 'cancelled', user_code: null }))
    renderPanel()

    const codex = await row('Codex')
    await userEvent.click(within(codex).getByRole('button', { name: 'Sign in to Codex' }))
    await within(codex).findByText('ABCD-EFGH')
    api.getEngineSignIn.mockResolvedValue(signInFlow({ state: 'cancelled', user_code: null }))

    await userEvent.click(within(codex).getByRole('button', { name: 'Cancel sign-in' }))

    expect(api.cancelEngineSignIn).toHaveBeenCalledWith('codex')
    expect(await within(codex).findByRole('status')).toHaveTextContent('Sign-in cancelled.')
    expect(within(codex).getByRole('button', { name: 'Sign in to Codex' })).toBeInTheDocument()
    expect(codex.textContent).not.toContain('ABCD-EFGH')
  })

  it('reports the server sentence when a sign-in cannot start', async () => {
    served = listing([codexSnapshot({ signed_in: false })])
    api.startEngineSignIn.mockRejectedValue(
      serverRefusal('Update Codex on the server: this version has no device sign-in.')
    )
    renderPanel()

    const codex = await row('Codex')
    await userEvent.click(within(codex).getByRole('button', { name: 'Sign in to Codex' }))

    expect(await within(codex).findByText(/this version has no device sign-in/)).toBeVisible()
    expect(codex.textContent).not.toContain('status code')
  })

  it('refreshes the row when a polled sign-in completes', async () => {
    served = listing([codexSnapshot({ signed_in: false })])
    startsWith(signInFlow())
    renderPanel()

    const codex = await row('Codex')
    await userEvent.click(within(codex).getByRole('button', { name: 'Sign in to Codex' }))
    await within(codex).findByText('ABCD-EFGH')
    const listedBefore = api.getEngines.mock.calls.length

    served = listing([codexSnapshot({ signed_in: true, account: 'trader@example.com' })])
    api.getEngineSignIn.mockResolvedValue(signInFlow({ state: 'signed_in', user_code: null }))

    expect(
      await within(codex).findByText('Codex is signed in.', undefined, { timeout: 4000 })
    ).toBeInTheDocument()
    await waitFor(() => expect(api.getEngines.mock.calls.length).toBeGreaterThan(listedBefore))
    expect(await within(codex).findByText('Yes, as trader@example.com')).toBeInTheDocument()
  })

  it('shows version, program and account once signed in, with no Test or Enable', async () => {
    served = listing([claudeSnapshot({ account: 'trader@example.com' })])
    renderPanel()

    const claude = await row('Claude Code')
    expect(within(claude).getByText('Signed in', { selector: '[data-slot="badge"]' })).toBeVisible()
    expect(within(claude).getByText('2.1.40')).toBeInTheDocument()
    expect(within(claude).getByText('/home/trader/.local/bin/claude')).toBeInTheDocument()
    expect(within(claude).getByText('Yes, as trader@example.com')).toBeInTheDocument()
    expect(within(claude).getByText(/cannot be used for chats yet/)).toBeInTheDocument()
    expect(within(claude).queryByRole('button', { name: /test|enable/i })).not.toBeInTheDocument()
    expect(within(claude).queryByText('/home/trader/.local/bin/claude auth login')).toBeNull()
  })

  it('says when a CLI is signed in with an API key rather than a subscription', async () => {
    served = listing([
      codexSnapshot({ sign_in_method: 'api_key' }),
      claudeSnapshot({ sign_in_method: 'api_key', account: 'trader@example.com' }),
    ])
    renderPanel()

    const codex = await row('Codex')
    expect(within(codex).getByText('Yes, with an API key')).toBeInTheDocument()
    expect(within(codex).getByText(/billed to that API account/)).toHaveTextContent(
      'Choose Sign in again'
    )
    const claude = await row('Claude Code')
    expect(within(claude).getByText('Yes, with an API key, as trader@example.com')).toBeVisible()
    expect(within(claude).getByText(/billed to that API account/)).toHaveTextContent(
      'Run the sign-in command below'
    )
    expect(within(claude).getByText('/home/trader/.local/bin/claude auth login')).toBeVisible()
  })

  it('lists the models Codex reported for its account, marking its default', async () => {
    served = listing([
      codexSnapshot({
        models: {
          source: 'cli',
          default: 'gpt-6-luna',
          options: [
            { id: 'gpt-6-luna', label: 'GPT-6-Luna' },
            { id: 'gpt-5.6-luna', label: 'GPT-5.6-Luna' },
          ],
        },
      }),
    ])
    renderPanel()

    const codex = await row('Codex')
    const list = within(codex).getByRole('list', { name: 'Models' })
    const items = within(list).getAllByRole('listitem')
    expect(items.map((item) => item.textContent)).toEqual(['GPT-6-Luna (default)', 'GPT-5.6-Luna'])
    expect(within(codex).getByText(/as Codex listed them for the account/i)).toBeVisible()
  })

  it("shows OpenAlgo's list for Claude Code and says the account decides", async () => {
    served = listing([
      claudeSnapshot({
        models: {
          source: 'openalgo',
          default: null,
          options: [
            { id: 'claude-opus-5-5', label: 'Claude Opus 5.5' },
            { id: 'claude-sonnet-5-5', label: 'Claude Sonnet 5.5' },
          ],
        },
      }),
    ])
    renderPanel()

    const claude = await row('Claude Code')
    const list = within(claude).getByRole('list', { name: 'Models' })
    expect(
      within(list)
        .getAllByRole('listitem')
        .map((item) => item.textContent)
    ).toEqual(['Claude Opus 5.5', 'Claude Sonnet 5.5'])
    expect(within(claude).getByText(/your account may not offer every one/)).toHaveTextContent(
      "OpenAlgo's list: Claude Code has no command that lists its models"
    )
  })

  it('says why an engine has no model list instead of showing an empty one', async () => {
    served = listing([
      codexSnapshot({
        signed_in: false,
        sign_in_method: null,
        models: null,
        models_note: 'Sign in to Codex to see its models.',
      }),
    ])
    renderPanel()

    const codex = await row('Codex')
    expect(within(codex).getByText('Sign in to Codex to see its models.')).toBeVisible()
    expect(within(codex).queryByRole('list', { name: 'Models' })).not.toBeInTheDocument()
  })

  it('shows no models section when the server sends neither a list nor a note', async () => {
    served = listing([codexSnapshot()])
    renderPanel()

    const codex = await row('Codex')
    expect(within(codex).queryByText('Models')).not.toBeInTheDocument()
  })

  it('says nothing about billing for a subscription sign-in', async () => {
    served = listing([codexSnapshot(), claudeSnapshot()])
    renderPanel()

    await row('Codex')
    expect(screen.queryByText(/billed to that API account/)).not.toBeInTheDocument()
    expect(screen.queryByText(/with an API key/)).not.toBeInTheDocument()
  })

  it('names PowerShell where the commands are written for it', async () => {
    const command = String.raw`& 'C:\Users\a b\npm\claude.cmd' auth login`
    served = listing(
      [
        claudeSnapshot({ signed_in: false, sign_in_command: command }),
        codexSnapshot({ installed: false, path: null, candidates: [], version: null }),
      ],
      { command_shell: 'powershell' }
    )
    renderPanel()

    const claude = await row('Claude Code')
    expect(within(claude).getByText(/yourself, in PowerShell on the machine/)).toBeVisible()
    expect(within(claude).getByText(command)).toBeInTheDocument()
    const codex = await row('Codex')
    expect(within(codex).getByText(/command in PowerShell on that machine/)).toBeVisible()
    expect(screen.queryByText(/in a terminal/)).not.toBeInTheDocument()
  })

  it('says why an engine cannot be confined, and offers no Enable', async () => {
    served = listing([
      codexSnapshot({
        confinement: 'cannot_confine',
        reason: 'This version cannot switch its own tools off.',
      }),
    ])
    renderPanel()

    const codex = await row('Codex')
    expect(within(codex).getByText('Cannot be confined yet')).toBeInTheDocument()
    expect(
      within(codex).getByText(/cannot yet keep Codex's own file and shell tools switched off/)
    ).toBeInTheDocument()
    expect(within(codex).getByText('This version cannot switch its own tools off.')).toBeVisible()
    expect(within(codex).queryByRole('button', { name: /enable/i })).not.toBeInTheDocument()
  })

  it('marks a confined engine ready, still without an Enable control in this release', async () => {
    served = listing([codexSnapshot({ confinement: 'confined' })])
    renderPanel()

    const codex = await row('Codex')
    expect(within(codex).getByText('Ready')).toBeInTheDocument()
    expect(within(codex).queryByRole('button', { name: /test|enable/i })).not.toBeInTheDocument()
  })

  it("asks before running the CLI's own sign-out", async () => {
    served = listing([codexSnapshot()])
    api.signOutEngine.mockResolvedValue(codexSnapshot({ signed_in: false }))
    renderPanel()

    const codex = await row('Codex')
    await userEvent.click(within(codex).getByRole('button', { name: 'Sign out' }))
    expect(await screen.findByText('Sign Codex out')).toBeInTheDocument()
    expect(api.signOutEngine).not.toHaveBeenCalled()

    served = listing([codexSnapshot({ signed_in: false })])
    await userEvent.click(screen.getByRole('button', { name: 'Sign out' }))

    await waitFor(() => expect(api.signOutEngine).toHaveBeenCalledWith('codex'))
    expect(
      await within(codex).findByText('Signed out', { selector: '[data-slot="badge"]' })
    ).toBeInTheDocument()
  })

  it('starts over only when asked, with force', async () => {
    served = listing([codexSnapshot()])
    startsWith(signInFlow())
    renderPanel()

    const codex = await row('Codex')
    await userEvent.click(within(codex).getByRole('button', { name: 'Sign in again' }))

    expect(api.startEngineSignIn).toHaveBeenCalledWith('codex', true)
  })

  it('rescans on request and polls while the server is still checking', async () => {
    renderPanel()

    await row('Codex')
    served = listing(served.engines, { refreshing: true })
    await userEvent.click(screen.getByRole('button', { name: 'Rescan' }))

    expect(api.refreshEngines).toHaveBeenCalledTimes(1)
    expect(await screen.findByRole('button', { name: 'Checking' })).toBeDisabled()

    served = listing(served.engines, { refreshing: false })
    expect(
      await screen.findByRole('button', { name: 'Rescan' }, { timeout: 4000 })
    ).not.toBeDisabled()
  })

  it('saves a program path, and shows the reason when the server refuses one', async () => {
    served = listing([codexSnapshot()])
    api.updateEngine.mockRejectedValueOnce(
      serverRefusal('That program is not Codex: its version answer did not match.')
    )
    api.updateEngine.mockResolvedValueOnce(codexSnapshot({ cli_path: '/opt/codex/bin/codex' }))
    const user = userEvent.setup()
    renderPanel()

    const codex = await row('Codex')
    await user.click(within(codex).getByRole('button', { name: 'Change program path' }))
    const input = within(codex).getByLabelText(/Full path to the Codex program/)
    expect(input).toHaveValue('/home/trader/.npm-global/bin/codex')

    await user.clear(input)
    await user.type(input, '/usr/bin/python3')
    await user.click(within(codex).getByRole('button', { name: 'Save path' }))
    expect(await within(codex).findByText(/That program is not Codex/)).toBeInTheDocument()
    expect(api.updateEngine).toHaveBeenLastCalledWith('codex', { cli_path: '/usr/bin/python3' })

    await user.clear(input)
    await user.type(input, '  /opt/codex/bin/codex  ')
    await user.click(within(codex).getByRole('button', { name: 'Save path' }))
    await waitFor(() =>
      expect(api.updateEngine).toHaveBeenLastCalledWith('codex', {
        cli_path: '/opt/codex/bin/codex',
      })
    )
    await waitFor(() =>
      expect(within(codex).queryByLabelText(/Full path to the Codex program/)).toBeNull()
    )
  })

  it('goes back to the automatic search when the path is cleared', async () => {
    served = listing([
      codexSnapshot({ cli_path: '/opt/codex/bin/codex', path: '/opt/codex/bin/codex' }),
    ])
    api.updateEngine.mockResolvedValue(codexSnapshot())
    renderPanel()

    const codex = await row('Codex')
    expect(within(codex).getByText('Program (your setting)')).toBeInTheDocument()
    await userEvent.click(within(codex).getByRole('button', { name: 'Use the automatic search' }))

    expect(api.updateEngine).toHaveBeenCalledWith('codex', { cli_path: null })
  })

  it('lets the operator choose between several copies', async () => {
    served = listing([
      codexSnapshot({
        candidates: ['/home/trader/.npm-global/bin/codex', '/usr/local/bin/codex'],
      }),
    ])
    api.updateEngine.mockResolvedValue(codexSnapshot())
    renderPanel()

    const codex = await row('Codex')
    expect(within(codex).getByText(/2 copies found/)).toBeInTheDocument()
    await userEvent.click(within(codex).getByRole('button', { name: 'Use this copy' }))

    expect(api.updateEngine).toHaveBeenCalledWith('codex', { cli_path: '/usr/local/bin/codex' })
  })

  it('says so in a sentence when the engines cannot be listed', async () => {
    api.getEngines.mockRejectedValue(
      Object.assign(new Error('Request failed with status code 404'), {
        response: { status: 404, data: '<html>' },
      })
    )
    const { container } = renderPanel()

    expect(await screen.findByText('OpenAlgo could not list the engines.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument()
    expect(container.textContent).not.toMatch(/404|status code/)
  })
})

describe('EnginesPanel chat preview', () => {
  const claudeModels = {
    source: 'openalgo' as const,
    default: 'claude-opus-5-5',
    options: [
      { id: 'claude-opus-5-5', label: 'Claude Opus 5.5' },
      { id: 'claude-sonnet-5-5', label: 'Claude Sonnet 5.5' },
    ],
  }

  function chatSwitch(region: HTMLElement) {
    return within(region).queryByRole('switch', { name: 'Use for chats (preview)' })
  }

  it('looks exactly as before while the server does not allow the preview', async () => {
    served = listing([claudeSnapshot({ enabled: true, models: claudeModels })])
    renderPanel()

    const claude = await row('Claude Code')
    expect(chatSwitch(claude)).toBeNull()
    expect(within(claude).queryByRole('button', { name: 'Add as model' })).toBeNull()
    expect(within(claude).getByText(/cannot be used for chats yet/)).toBeVisible()
  })

  it('offers the switch on a usable engine only, with the safety sentence', async () => {
    served = listing(
      [
        claudeSnapshot(),
        codexSnapshot({ signed_in: false }),
        grokSnapshot({ installed: false, path: null, candidates: [], version: null }),
      ],
      { preview: true }
    )
    renderPanel()

    const claude = await row('Claude Code')
    expect(chatSwitch(claude)).not.toBeChecked()
    expect(
      within(claude).getByText(
        'The safety test for this arrives in a later update, so for now OpenAlgo starts Claude Code with its own tools switched off and checks its report on every reply.'
      )
    ).toBeVisible()
    expect(within(claude).queryByText(/cannot be used for chats yet/)).toBeNull()
    expect(within(claude).queryByRole('button', { name: 'Add as model' })).toBeNull()

    expect(chatSwitch(await row('Codex'))).toBeNull()
    expect(chatSwitch(await row('Grok Build'))).toBeNull()
  })

  it('offers no switch on a usable engine whose chats come in a later update', async () => {
    served = listing([claudeSnapshot(), codexSnapshot(), grokSnapshot()], { preview: true })
    renderPanel()

    expect(chatSwitch(await row('Claude Code'))).not.toBeNull()
    for (const name of ['Codex', 'Grok Build']) {
      const engine = await row(name)
      expect(chatSwitch(engine)).toBeNull()
      expect(within(engine).getByText(/cannot be used for chats yet/)).toBeVisible()
    }
  })

  it('turns an engine on and shows the server sentence', async () => {
    served = listing([claudeSnapshot({ models: claudeModels })], { preview: true })
    api.setEngineEnabled.mockImplementation(async () => {
      served = listing([claudeSnapshot({ models: claudeModels, enabled: true })], { preview: true })
      return { data: served.engines[0], message: 'Claude Code answers in the Agent chat now.' }
    })
    renderPanel()

    const claude = await row('Claude Code')
    await userEvent.click(chatSwitch(claude) as HTMLElement)

    expect(api.setEngineEnabled).toHaveBeenCalledWith('claude_code', true)
    expect(await within(claude).findByRole('status')).toHaveTextContent(
      'Claude Code answers in the Agent chat now.'
    )
    expect(chatSwitch(claude)).toBeChecked()
    expect(within(claude).getByRole('button', { name: 'Add as model' })).toBeVisible()
  })

  it("shows the server's refusal when an engine cannot be turned on", async () => {
    const signedOut =
      'Claude Code is signed out on the machine running OpenAlgo. Sign in to it as the Engines panel shows, then choose Check again.'
    served = listing([claudeSnapshot()], { preview: true })
    api.setEngineEnabled.mockRejectedValue(serverRefusal(signedOut))
    renderPanel()

    const claude = await row('Claude Code')
    await userEvent.click(chatSwitch(claude) as HTMLElement)

    expect(await within(claude).findByText(signedOut)).toBeVisible()
    expect(chatSwitch(claude)).not.toBeChecked()
    expect(claude.textContent).not.toContain('status code')
  })

  it('keeps the switch on an engine that is on but no longer usable, so it can be turned off', async () => {
    served = listing([claudeSnapshot({ enabled: true, signed_in: false })], { preview: true })
    api.setEngineEnabled.mockImplementation(async () => {
      served = listing([claudeSnapshot({ enabled: false, signed_in: false })], { preview: true })
      return { data: served.engines[0], message: '' }
    })
    renderPanel()

    const claude = await row('Claude Code')
    expect(chatSwitch(claude)).toBeChecked()
    await userEvent.click(chatSwitch(claude) as HTMLElement)

    expect(api.setEngineEnabled).toHaveBeenCalledWith('claude_code', false)
    await waitFor(() => expect(chatSwitch(claude)).toBeNull())
    expect(within(claude).queryByRole('button', { name: 'Add as model' })).toBeNull()
  })

  const offStates: Array<[string, Partial<EngineSnapshot>]> = [
    ['still being checked', { checked_at: null }],
    [
      'not available on this server',
      {
        available: false,
        unavailable_reason:
          "Engines do not run inside OpenAlgo's Docker image. Install OpenAlgo directly on the machine to use them.",
      },
    ],
    ['not installed', { installed: false, path: null, candidates: [], version: null }],
  ]

  it.each(offStates)('keeps the switch on an engine that is on and %s', async (_name, state) => {
    served = listing([claudeSnapshot({ enabled: true, ...state })], { preview: true })
    api.setEngineEnabled.mockResolvedValue({
      data: claudeSnapshot({ enabled: false, ...state }),
      message: '',
    })
    renderPanel()

    const claude = await row('Claude Code')
    expect(chatSwitch(claude)).toBeChecked()
    await userEvent.click(chatSwitch(claude) as HTMLElement)

    expect(api.setEngineEnabled).toHaveBeenCalledWith('claude_code', false)
  })

  it("adds the engine's own default model", async () => {
    served = listing([claudeSnapshot({ enabled: true, models: claudeModels })], { preview: true })
    api.addEngineModel.mockResolvedValue({
      data: { id: 9, display_name: 'Claude Code: its default model' },
      message: 'Added Claude Code: its default model. Pick it in the Agent chat.',
    })
    renderPanel()

    const claude = await row('Claude Code')
    expect(within(claude).getByRole('combobox', { name: 'Model to add' })).toHaveTextContent(
      'Its default model'
    )
    await userEvent.click(within(claude).getByRole('button', { name: 'Add as model' }))

    expect(api.addEngineModel).toHaveBeenCalledWith('claude_code', null)
    expect(await within(claude).findByRole('status')).toHaveTextContent(
      'Added Claude Code: its default model. Pick it in the Agent chat.'
    )
  })

  it('adds a listed model, marks the default, and shows a refusal for one already added', async () => {
    served = listing([claudeSnapshot({ enabled: true, models: claudeModels })], { preview: true })
    api.addEngineModel.mockRejectedValue(
      Object.assign(new Error('Request failed with status code 409'), {
        response: {
          status: 409,
          data: { status: 'error', message: 'Claude Code: Claude Sonnet 5.5 is already added.' },
        },
      })
    )
    renderPanel()

    const claude = await row('Claude Code')
    fireEvent.keyDown(within(claude).getByRole('combobox', { name: 'Model to add' }), {
      key: 'ArrowDown',
    })
    const options = await screen.findAllByRole('option')
    expect(options.map((option) => option.textContent)).toEqual([
      'Its default model',
      'Claude Opus 5.5 (default)',
      'Claude Sonnet 5.5',
    ])
    fireEvent.click(screen.getByRole('option', { name: 'Claude Sonnet 5.5' }))
    await userEvent.click(within(claude).getByRole('button', { name: 'Add as model' }))

    expect(api.addEngineModel).toHaveBeenCalledWith('claude_code', 'claude-sonnet-5-5')
    expect(
      await within(claude).findByText('Claude Code: Claude Sonnet 5.5 is already added.')
    ).toBeVisible()
    expect(claude.textContent).not.toContain('409')
  })
})
