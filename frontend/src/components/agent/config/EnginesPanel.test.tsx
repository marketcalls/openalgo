import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { agentQueryKeys } from '@/api/agent'
import type { EngineSignInFlow, EngineSnapshot, EnginesListing } from '@/api/agentEngines'
import { AgentEvents } from '@/components/agent/AgentEvents'
import {
  antigravitySnapshot,
  claudeSnapshot,
  codexSnapshot,
  grokBuildSnapshot,
  grokSnapshot,
  listing,
  opencodeSnapshot,
  signInFlow,
  testOutcome,
} from '@/test/engineFixtures'
import { testSocket } from '@/test/fakeSocket'
import { fireEvent, render, screen, userEvent, waitFor, within } from '@/test/test-utils'
import { EngineRows } from './EnginesPanel'
import { type EngineRowState, engineRowState } from './engineRowState'

const api = vi.hoisted(() => ({
  getEngines: vi.fn(),
  installEngine: vi.fn(),
  removeEngine: vi.fn(),
  refreshEngines: vi.fn(),
  saveEngineKey: vi.fn(),
  removeEngineKey: vi.fn(),
  updateEngine: vi.fn(),
  startEngineSignIn: vi.fn(),
  getEngineSignIn: vi.fn(),
  cancelEngineSignIn: vi.fn(),
  sendEngineSignInCode: vi.fn(),
  signOutEngine: vi.fn(),
  testEngine: vi.fn(),
  setUpEngine: vi.fn(),
}))

vi.mock('@/api/agentEngines', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agentEngines')>()),
  ...api,
}))

let served: EnginesListing

vi.mock('@/components/socket/SocketProvider', async () => {
  const { testSocket } = await import('@/test/fakeSocket')
  return { useSocketContext: () => ({ socket: testSocket, playAlertSound: () => {} }) }
})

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
  const rendered = render(
    <QueryClientProvider client={client}>
      <AgentEvents />
      <EngineRows />
    </QueryClientProvider>
  )
  return { ...rendered, client }
}

/** The start route answers `flow`, and the poll answers it from then on. */
function startsWith(flow: EngineSignInFlow) {
  api.startEngineSignIn.mockImplementation(async () => {
    api.getEngineSignIn.mockResolvedValue(flow)
    return flow
  })
}

/** The engine's row and its Details, opened: from under More providers when it is folded there. */
async function row(name: string) {
  const region = await closedDetailsRow(name)
  const details = within(region).queryByRole('button', { name: 'Details' })
  if (details?.getAttribute('aria-expanded') === 'false') fireEvent.click(details)
  return region
}

async function closedDetailsRow(name: string) {
  await waitFor(() =>
    expect(
      screen.queryByRole('region', { name }) ??
        screen.queryByRole('button', { name: /^More providers/ })
    ).not.toBeNull()
  )
  const more = screen.queryByRole('button', { name: /^More providers/ })
  if (!screen.queryByRole('region', { name }) && more?.getAttribute('aria-expanded') === 'false') {
    fireEvent.click(more)
  }
  const region = await screen.findByRole('region', { name })
  const toggle = within(region).queryByRole('button', { name })
  if (toggle?.getAttribute('aria-expanded') === 'false') fireEvent.click(toggle)
  return region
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

const OPENCODE_SIGN_IN = "& 'C:\\Users\\trader\\AppData\\Roaming\\npm\\opencode.cmd' auth login"
const OPENCODE_SIGN_OUT = "& 'C:\\Users\\trader\\AppData\\Roaming\\npm\\opencode.cmd' auth logout"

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
    ['confined, but signed out since', { confinement: 'confined', signed_in: false }, 'signed_out'],
    ['confined, but now below the floor', { confinement: 'confined', needs_update: true }, 'error'],
    ['on is not the same as ready', { enabled: true }, 'untested'],
  ]

  it.each(vectors)('%s', (_name, overrides, expected) => {
    expect(engineRowState(codexSnapshot(overrides))).toBe(expected)
  })
})

describe('EnginesPanel', () => {
  it('lists each engine by its plain-text name, in the order the server sends', async () => {
    renderPanel()

    await screen.findByRole('region', { name: 'Claude Code' })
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

  it('shows Grok Build as not supported on Windows, with nothing to install or sign in', async () => {
    served = listing([
      grokSnapshot({
        available: false,
        unavailable_reason:
          'OpenAlgo does not support Grok Build on Windows yet. On this system OpenAlgo offers Claude Code and Codex.',
        installed: false,
        path: null,
        version: null,
        signed_in: null,
      }),
    ])
    renderPanel()

    const grok = await row('Grok Build')
    expect(
      within(grok).getByText(
        'OpenAlgo does not support Grok Build on Windows yet. On this system OpenAlgo offers Claude Code and Codex.'
      )
    ).toBeInTheDocument()
    expect(within(grok).getByText('Not available here')).toBeInTheDocument()
    expect(
      within(grok)
        .getAllByRole('button')
        .map((button) => button.textContent)
    ).toEqual(['Grok Build', 'Close'])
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

  it('offers to install OpenCode for OpenAlgo where the machine has none', async () => {
    const missing = { installed: false, path: null, candidates: [], version: null }
    const copy = {
      state: 'absent',
      version: '2.5.1',
      bytes: 135_743_753,
      done: 0,
      reason: null,
      only_own: false,
      left: false,
    }
    served = listing([opencodeSnapshot({ ...missing, own_copy: { ...copy, state: 'absent' } })])
    api.installEngine.mockImplementation(async () => {
      served = listing([
        opencodeSnapshot({
          ...missing,
          own_copy: { ...copy, state: 'installing', done: 40_000_000 },
        }),
      ])
    })
    const user = userEvent.setup()
    renderPanel()

    const opencode = await row('OpenCode')
    expect(within(opencode).getByText(/Or let OpenAlgo install OpenCode 2.5.1/)).toHaveTextContent(
      '(136 MB)'
    )
    expect(within(opencode).queryByText(/never installs it for you/)).not.toBeInTheDocument()
    await user.click(within(opencode).getByRole('button', { name: 'Install OpenCode 2.5.1' }))

    expect(api.installEngine).toHaveBeenCalledWith('opencode')
    expect(await within(opencode).findByRole('status')).toHaveTextContent(
      'Installing OpenCode 2.5.1: 40 of 136 MB.'
    )
  })

  it('saves an OpenCode key without showing it, then lists it by fingerprint', async () => {
    const unsaved = {
      env: 'OPENCODE_API_KEY',
      provider: 'OpenCode Zen and Go',
      saved: false,
      readable: null,
      fingerprint: null,
    }
    const anthropic = { ...unsaved, env: 'ANTHROPIC_API_KEY', provider: 'Anthropic' }
    served = listing([opencodeSnapshot({ keys: [unsaved, anthropic] })])
    api.saveEngineKey.mockImplementation(async () => {
      const keys = [{ ...unsaved, saved: true, readable: true, fingerprint: '...cdef (3f9a2b)' }]
      served = listing([opencodeSnapshot({ keys: [...keys, anthropic] })])
      return keys
    })
    api.removeEngineKey.mockResolvedValue([unsaved, anthropic])
    const user = userEvent.setup()
    renderPanel()

    const opencode = await row('OpenCode')
    const field = within(opencode).getByLabelText('OpenCode Zen and Go key')
    expect(field).toHaveAttribute('type', 'password')
    expect(within(opencode).getByRole('button', { name: 'Save key' })).toBeDisabled()
    await user.type(field, 'oc-test-key-0123456789abcdef')
    await user.click(within(opencode).getByRole('button', { name: 'Save key' }))

    expect(api.saveEngineKey).toHaveBeenCalledWith(
      'opencode',
      'OPENCODE_API_KEY',
      'oc-test-key-0123456789abcdef'
    )
    expect(await within(opencode).findByText('OpenCode Zen and Go: ...cdef (3f9a2b)')).toBeVisible()
    expect(field).toHaveValue('')
    expect(opencode).not.toHaveTextContent('oc-test-key')
    await user.click(within(opencode).getByRole('button', { name: 'Remove' }))
    expect(api.removeEngineKey).toHaveBeenCalledWith('opencode', 'OPENCODE_API_KEY')
  })

  it('says when a saved key does not open, and shows the vault refusal', async () => {
    served = listing([
      opencodeSnapshot({
        keys: [
          {
            env: 'OPENCODE_API_KEY',
            provider: 'OpenCode Zen and Go',
            saved: true,
            readable: false,
            fingerprint: null,
          },
        ],
      }),
    ])
    api.saveEngineKey.mockRejectedValue(
      Object.assign(new Error('Request failed with status code 500'), {
        response: { status: 500, data: { status: 'error', message: 'The vault did not answer.' } },
      })
    )
    const user = userEvent.setup()
    renderPanel()

    const opencode = await row('OpenCode')
    expect(
      within(opencode).getByText('OpenCode Zen and Go: saved, but it does not open on this install')
    ).toBeInTheDocument()
    await user.type(within(opencode).getByLabelText('OpenCode Zen and Go key'), 'another-key-123')
    await user.click(within(opencode).getByRole('button', { name: 'Save key' }))
    expect(await within(opencode).findByRole('alert')).toHaveTextContent(
      'The vault did not answer.'
    )
  })

  it('offers no key form for an engine that takes none', async () => {
    served = listing([codexSnapshot()])
    renderPanel()

    const codex = await row('Codex')
    expect(within(codex).queryByRole('button', { name: 'Save key' })).not.toBeInTheDocument()
  })

  it('says why its own install failed and offers it again', async () => {
    served = listing([
      opencodeSnapshot({
        installed: false,
        path: null,
        candidates: [],
        version: null,
        own_copy: {
          state: 'failed',
          version: '2.5.1',
          bytes: 135_743_753,
          done: 1_000,
          reason: 'The download did not match the release OpenAlgo checked.',
          only_own: false,
          left: false,
        },
      }),
    ])
    renderPanel()

    const opencode = await row('OpenCode')
    expect(
      within(opencode).getByText('The download did not match the release OpenAlgo checked.')
    ).toBeInTheDocument()
    expect(
      within(opencode).getByRole('button', { name: 'Try installing OpenCode 2.5.1 again' })
    ).toBeEnabled()
  })

  it('keeps saying it never installs an engine it has no copy of its own for', async () => {
    served = listing([
      codexSnapshot({ installed: false, path: null, candidates: [], version: null }),
    ])
    renderPanel()

    const codex = await row('Codex')
    expect(within(codex).getByText(/OpenAlgo never installs it for you/)).toBeInTheDocument()
    expect(within(codex).queryByRole('button', { name: /^Install / })).not.toBeInTheDocument()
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
    expect(within(claude).getByText('Not signed in')).toBeInTheDocument()
    expect(within(claude).getByText(command)).toBeInTheDocument()
    expect(within(claude).getByText(/OpenAlgo never signs in to Claude Code for you/)).toBeVisible()
    expect(within(claude).queryByRole('button', { name: /sign in/i })).not.toBeInTheDocument()
    expect(screen.getByText(/OpenAlgo runs as the user/)).toHaveTextContent('openalgo')

    await user.click(within(claude).getByRole('button', { name: 'Copy command' }))
    expect(await navigator.clipboard.readText()).toBe(command)
    expect(api.startEngineSignIn).not.toHaveBeenCalled()
  })

  it('says the commands run on the machine that runs Docker, into the container', async () => {
    const install =
      "docker exec -it openalgo-web bash -c 'curl -fsSL https://claude.ai/install.sh | bash'"
    served = listing(
      [
        claudeSnapshot({
          installed: false,
          path: null,
          candidates: [],
          version: null,
          install_command: install,
        }),
      ],
      { docker: { container: 'openalgo-web', volume: 'openalgo_home' } }
    )
    renderPanel()

    const claude = await row('Claude Code')
    expect(within(claude).getByText(install)).toBeInTheDocument()
    const note = within(claude).getByText(/OpenAlgo runs in the Docker container/)
    expect(note).toHaveTextContent('openalgo-web')
    expect(note).toHaveTextContent('the machine that runs Docker')
    expect(note).toHaveTextContent('openalgo_home volume')
    expect(screen.queryByText(/OpenAlgo runs as the user/)).not.toBeInTheDocument()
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

  it('signs Grok Build SDK in with its link alone, then counts down and cancels', async () => {
    served = listing([grokBuildSnapshot({ signed_in: false })])
    const link =
      'https://cursor.com/loginDeepControl?challenge=c&uuid=u&mode=login&redirectTarget=sdk'
    startsWith(signInFlow({ kind: 'grok_build', verification_url: link, user_code: null }))
    api.cancelEngineSignIn.mockResolvedValue(
      signInFlow({ kind: 'grok_build', state: 'cancelled', user_code: null })
    )
    renderPanel()

    const grok = await row('Grok Build SDK')
    expect(within(grok).getByText(/The key lasts 90 days/)).toBeInTheDocument()
    await userEvent.click(within(grok).getByRole('button', { name: 'Sign in to Grok Build SDK' }))

    const shown = await within(grok).findByRole('link', { name: 'cursor.com/loginDeepControl' })
    expect(shown).toHaveAttribute('href', link)
    expect(within(grok).getByText('Finish signing in on that page.')).toBeInTheDocument()
    expect(within(grok).getByText(/^Expires in/)).toBeInTheDocument()
    await userEvent.click(within(grok).getByRole('button', { name: 'Cancel sign-in' }))
    expect(api.cancelEngineSignIn).toHaveBeenCalledWith('grok_build')
  })

  it('never shows a Grok Build SDK link off its own site', async () => {
    served = listing([grokBuildSnapshot({ signed_in: false })])
    startsWith(
      signInFlow({
        kind: 'grok_build',
        verification_url: 'https://evil.example/loginDeepControl?challenge=c',
        user_code: null,
      })
    )
    renderPanel()

    const grok = await row('Grok Build SDK')
    await userEvent.click(within(grok).getByRole('button', { name: 'Sign in to Grok Build SDK' }))

    expect(await within(grok).findByText(/not on its vendor's own site/)).toBeInTheDocument()
    expect(within(grok).queryByRole('link', { name: /evil/ })).not.toBeInTheDocument()
  })

  it('signs Grok Build SDK out and names the page that ends its key', async () => {
    served = listing([grokBuildSnapshot({ signed_in: true })])
    api.signOutEngine.mockResolvedValue(grokBuildSnapshot({ signed_in: false }))
    renderPanel()

    const grok = await row('Grok Build SDK')
    await userEvent.click(within(grok).getByRole('button', { name: 'Sign out' }))

    expect(await screen.findByText('Sign Grok Build SDK out')).toBeInTheDocument()
    expect(screen.getByText(/stays valid at Grok Build until it ends/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: "Grok Build's API keys page" })).toHaveAttribute(
      'href',
      'https://cursor.com/dashboard?tab=integrations'
    )
    expect(api.signOutEngine).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Sign out' }))
    await waitFor(() => expect(api.signOutEngine).toHaveBeenCalledWith('grok_build'))
  })

  it('offers only its own install for Grok Build SDK', async () => {
    const copy = {
      state: 'absent',
      version: '1.6.1',
      bytes: 49_363_859,
      done: 0,
      reason: null,
      only_own: true,
      left: false,
    }
    served = listing([
      grokBuildSnapshot({
        installed: false,
        path: null,
        version: null,
        signed_in: null,
        own_copy: { ...copy, state: 'absent' },
      }),
    ])
    renderPanel()

    const grok = await row('Grok Build SDK')
    expect(within(grok).getByText(/Only OpenAlgo installs it/)).toBeInTheDocument()
    expect(within(grok).queryByText(/Run the vendor's command/)).not.toBeInTheDocument()
    expect(within(grok).queryByText(/A copy you install yourself/)).not.toBeInTheDocument()
    expect(
      within(grok).getByRole('button', { name: 'Install Grok Build SDK 1.6.1' })
    ).toBeInTheDocument()
  })

  it('removes Grok Build SDK only once the trader confirms', async () => {
    const copy = {
      state: 'installed',
      version: '1.6.1',
      bytes: 49_363_859,
      done: 0,
      reason: null,
      only_own: true,
      left: false,
    }
    served = listing([grokBuildSnapshot({ own_copy: copy })])
    const user = userEvent.setup()
    renderPanel()

    const grok = await row('Grok Build SDK')
    await user.click(within(grok).getByRole('button', { name: 'Remove Grok Build SDK' }))
    expect(api.removeEngine).not.toHaveBeenCalled()
    expect(within(grok).getByText(/working folders of all/)).toBeInTheDocument()
    await user.click(within(grok).getByRole('button', { name: 'Remove Grok Build SDK' }))
    await waitFor(() => expect(api.removeEngine).toHaveBeenCalledWith('grok_build'))
  })

  it('offers Remove while folders are left after the program is gone', async () => {
    served = listing([
      grokBuildSnapshot({
        installed: false,
        path: null,
        version: null,
        signed_in: null,
        own_copy: {
          state: 'absent',
          version: '1.6.1',
          bytes: 49_363_859,
          done: 0,
          reason: null,
          only_own: true,
          left: true,
        },
      }),
    ])
    renderPanel()

    const grok = await row('Grok Build SDK')
    expect(within(grok).getByRole('button', { name: 'Remove Grok Build SDK' })).toBeInTheDocument()
  })

  it('says the program stays when another install still uses it', async () => {
    const reason =
      "This install's Grok Build SDK chats' folders were deleted. Another OpenAlgo install on this computer still uses Grok Build SDK, so its program stays; Remove it there too to delete it."
    served = listing([
      grokBuildSnapshot({
        own_copy: {
          state: 'kept',
          version: '1.6.1',
          bytes: 49_363_859,
          done: 0,
          reason,
          only_own: true,
          left: false,
        },
      }),
    ])
    renderPanel()

    const grok = await row('Grok Build SDK')
    expect(within(grok).getByText(reason)).toBeInTheDocument()
    expect(within(grok).getByRole('button', { name: 'Remove Grok Build SDK' })).toBeInTheDocument()
  })

  it('offers Sign out for a Grok Build key that has ended, as the API sends it', async () => {
    served = listing([
      grokBuildSnapshot({
        signed_in: false,
        account: null,
        can_sign_out: true,
        holds_sign_in: true,
      }),
    ])
    renderPanel()

    const grok = await row('Grok Build SDK')
    expect(
      within(grok).getByRole('button', { name: 'Sign in to Grok Build SDK' })
    ).toBeInTheDocument()
    expect(within(grok).getByRole('button', { name: 'Sign out' })).toBeInTheDocument()
  })

  it('offers Sign out on a removed Grok Build SDK while a key is held', async () => {
    served = listing([
      grokBuildSnapshot({
        installed: false,
        path: null,
        version: null,
        signed_in: null,
        account: null,
        can_sign_out: true,
        holds_sign_in: true,
        own_copy: {
          state: 'absent',
          version: '1.6.1',
          bytes: 49_363_859,
          done: 0,
          reason: null,
          only_own: true,
          left: false,
        },
      }),
    ])
    const user = userEvent.setup()
    renderPanel()

    const grok = await row('Grok Build SDK')
    await user.click(within(grok).getByRole('button', { name: 'Sign out' }))
    await user.click(within(grok).getByRole('button', { name: 'Delete the sign-in' }))
    await waitFor(() => expect(api.signOutEngine).toHaveBeenCalledWith('grok_build'))
  })

  it('signs Antigravity in with the code Google shows, pasted back here', async () => {
    const link =
      'https://accounts.google.com/o/oauth2/v2/auth?redirect_uri=https%3A%2F%2Fantigravity.google%2Foauth-callback&response_type=code&state=s1'
    const waiting = signInFlow({
      kind: 'antigravity',
      verification_url: link,
      user_code: null,
      expires_at: Date.now() / 1000 + 600,
    })
    served = listing([antigravitySnapshot()])
    startsWith(waiting)
    api.sendEngineSignInCode.mockImplementation(async () => {
      const verifying = { ...waiting, state: 'verifying' as const, verification_url: null }
      api.getEngineSignIn.mockResolvedValue(verifying)
      return verifying
    })
    renderPanel()

    const agy = await row('Antigravity')
    expect(within(agy).getByText(/paste back the code it shows/)).toBeInTheDocument()
    await userEvent.click(within(agy).getByRole('button', { name: 'Sign in with Google' }))
    const open = await within(agy).findByRole('link', { name: 'Open Google sign-in' })
    expect(open).toHaveAttribute('href', link)
    expect(open).toHaveAttribute('target', '_blank')
    expect(open).toHaveAttribute('rel', 'noopener noreferrer')
    expect(within(agy).getByText(/Sign-in expires at/)).toBeInTheDocument()
    const field = within(agy).getByRole('textbox', { name: 'Sign-in code or page address' })
    await userEvent.type(field, '  4/fake-secret-code ')
    await userEvent.click(within(agy).getByRole('button', { name: 'Send code' }))

    expect(api.sendEngineSignInCode).toHaveBeenCalledWith(
      'antigravity',
      'flow-1',
      '4/fake-secret-code'
    )
    expect(await within(agy).findByText(/Checking the code with Google/)).toBeInTheDocument()
    expect(within(agy).queryByRole('textbox', { name: 'Sign-in code or page address' })).toBeNull()
    expect(agy.textContent).not.toContain('4/fake-secret-code')
  })

  it('shows the sentence for a refused code and keeps the sign-in waiting', async () => {
    const link =
      'https://accounts.google.com/o/oauth2/v2/auth?redirect_uri=https%3A%2F%2Fantigravity.google%2Foauth-callback&response_type=code'
    served = listing([antigravitySnapshot()])
    startsWith(signInFlow({ kind: 'antigravity', verification_url: link, user_code: null }))
    api.sendEngineSignInCode.mockRejectedValue({
      response: {
        data: {
          message:
            "That address is not the page Google ends on after sign-in. Paste the code Google shows, or that page's full address.",
        },
      },
    })
    renderPanel()

    const agy = await row('Antigravity')
    await userEvent.click(within(agy).getByRole('button', { name: 'Sign in with Google' }))
    const field = await within(agy).findByRole('textbox', { name: 'Sign-in code or page address' })
    await userEvent.type(field, 'https://evil.example/?code=x')
    await userEvent.click(within(agy).getByRole('button', { name: 'Send code' }))

    expect(await within(agy).findByRole('alert')).toHaveTextContent(
      'That address is not the page Google ends on after sign-in.'
    )
    expect(within(agy).getByRole('link', { name: 'Open Google sign-in' })).toBeInTheDocument()
    expect(field).toHaveValue('')
  })

  it('never shows a link off Google, and offers the same sign-in wherever OpenAlgo runs', async () => {
    served = listing([antigravitySnapshot()])
    startsWith(
      signInFlow({
        kind: 'antigravity',
        verification_url: 'https://accounts.google.com.evil.example/o/oauth2/v2/auth',
        user_code: null,
      })
    )
    renderPanel()

    const agy = await row('Antigravity')
    expect(within(agy).queryByText(antigravitySnapshot().sign_in_command as string)).toBeNull()
    await userEvent.click(within(agy).getByRole('button', { name: 'Sign in with Google' }))

    expect(await within(agy).findByText(/not on Google's own site/)).toBeInTheDocument()
    expect(within(agy).queryByRole('link', { name: 'Open Google sign-in' })).toBeNull()
    expect(within(agy).queryByRole('textbox', { name: 'Sign-in code or page address' })).toBeNull()
    expect(agy.textContent).not.toContain('evil')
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

  it('refreshes the row when the server says the sign-in completed', async () => {
    served = listing([codexSnapshot({ signed_in: false })])
    startsWith(signInFlow())
    renderPanel()

    const codex = await row('Codex')
    await userEvent.click(within(codex).getByRole('button', { name: 'Sign in to Codex' }))
    await within(codex).findByText('ABCD-EFGH')
    const listedBefore = api.getEngines.mock.calls.length

    served = listing([codexSnapshot({ signed_in: true, account: 'trader@example.com' })])
    api.getEngineSignIn.mockResolvedValue(signInFlow({ state: 'signed_in', user_code: null }))
    testSocket.push('agent_sign_in', { provider: 'codex' })

    await waitFor(() => expect(api.getEngines.mock.calls.length).toBeGreaterThan(listedBefore))
    expect(await within(codex).findByText('Yes, as trader@example.com')).toBeInTheDocument()
    expect(within(codex).queryByText('ABCD-EFGH')).toBeNull()
    expect(within(codex).getByRole('button', { name: 'Test' })).toBeEnabled()
  })

  it('shows version, program and account once signed in, with the Test', async () => {
    served = listing([claudeSnapshot({ account: 'trader@example.com' })])
    renderPanel()

    const claude = await row('Claude Code')
    expect(
      within(claude).getByText('Signed in, not set up yet', { selector: '[data-settings-status]' })
    ).toBeVisible()
    expect(within(claude).getByText('2.1.40')).toBeInTheDocument()
    expect(within(claude).getByText('/home/trader/.local/bin/claude')).toBeInTheDocument()
    expect(within(claude).getByText('Yes, as trader@example.com')).toBeInTheDocument()
    expect(within(claude).getByText(/Before Claude Code answers any chat/)).toBeVisible()
    expect(within(claude).getByRole('button', { name: 'Test' })).toBeEnabled()
    expect(within(claude).queryByRole('switch')).not.toBeInTheDocument()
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
      'Choose Sign in again under Details'
    )
    const claude = await row('Claude Code')
    expect(within(claude).getByText('Yes, with an API key, as trader@example.com')).toBeVisible()
    expect(within(claude).getByText(/billed to that API account/)).toHaveTextContent(
      'Run the sign-in command under Details'
    )
    expect(within(claude).getByText('/home/trader/.local/bin/claude auth login')).toBeVisible()
  })

  it('says OpenCode runs its free models when no sign-in is stored, and shows its sign-in command', async () => {
    served = listing([opencodeSnapshot()])
    renderPanel()

    const opencode = await row('OpenCode')
    expect(
      within(opencode).getByText("No sign-in stored: OpenCode's free models only")
    ).toBeInTheDocument()
    expect(within(opencode).queryByText(/billed to that API account/)).toBeNull()
    expect(within(opencode).getByText(/runs only its free models/)).toHaveTextContent(
      'Run the sign-in command under Details'
    )
    expect(within(opencode).getByText(OPENCODE_SIGN_IN)).toBeVisible()
    expect(within(opencode).queryByText(OPENCODE_SIGN_OUT)).toBeNull()
    expect(within(opencode).queryByText(/To remove one/)).toBeNull()
  })

  it('shows signed-out OpenCode both its sign-in and its sign-out command', async () => {
    served = listing([opencodeSnapshot({ signed_in: false, sign_in_method: null })])
    renderPanel()

    const opencode = await row('OpenCode')
    expect(within(opencode).getByText(OPENCODE_SIGN_IN)).toBeVisible()
    expect(within(opencode).getByText(OPENCODE_SIGN_OUT)).toBeVisible()
    expect(within(opencode).getByText(/To remove one/)).toBeVisible()
  })

  it.each([
    ['a subscription', 'subscription' as const],
    ['API keys', null],
  ])("keeps both of OpenCode's sign-in commands once it is signed in with %s", async (_name, method) => {
    served = listing([opencodeSnapshot({ sign_in_method: method })])
    renderPanel()

    const opencode = await row('OpenCode')
    expect(within(opencode).getByText(OPENCODE_SIGN_IN)).toBeVisible()
    expect(within(opencode).getByText(OPENCODE_SIGN_OUT)).toBeVisible()
    expect(within(opencode).getByText(/keeps a sign-in for each provider/)).toHaveTextContent(
      'To add one or replace a key, run this'
    )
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

  it('names PowerShell alone for a command only it runs, and both shells otherwise', async () => {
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
    expect(within(claude).queryByText(/Command Prompt/)).not.toBeInTheDocument()
    expect(within(claude).getByText(command)).toBeInTheDocument()
    const codex = await row('Codex')
    expect(
      within(codex).getByText(/command in PowerShell or Command Prompt on that machine/)
    ).toBeVisible()
    expect(screen.queryByText(/in a terminal/)).not.toBeInTheDocument()
  })

  it('labels each shell when a Windows command has a Command Prompt form', async () => {
    const powershell = String.raw`& 'C:\Users\trader\AppData\Roaming\npm\opencode.cmd' auth login`
    const prompt = String.raw`"C:\Users\trader\AppData\Roaming\npm\opencode.cmd" auth login`
    const logout = String.raw`& 'C:\Users\trader\AppData\Roaming\npm\opencode.cmd' auth logout`
    const promptLogout = String.raw`"C:\Users\trader\AppData\Roaming\npm\opencode.cmd" auth logout`
    served = listing(
      [
        opencodeSnapshot({
          signed_in: false,
          sign_in_method: null,
          sign_in_command: powershell,
          sign_out_command: logout,
          command_prompt_forms: { [powershell]: prompt, [logout]: promptLogout },
        }),
      ],
      { command_shell: 'powershell' }
    )
    renderPanel()

    const opencode = await row('OpenCode')
    expect(
      within(opencode).getByText(/replace a key, run this in PowerShell or Command Prompt on/)
    ).toBeVisible()
    expect(within(opencode).getAllByText('In PowerShell:')).toHaveLength(2)
    expect(within(opencode).getAllByText('In Command Prompt:')).toHaveLength(2)
    for (const command of [powershell, prompt, logout, promptLogout]) {
      expect(within(opencode).getByText(command)).toBeInTheDocument()
    }
  })

  it('shows a command both Windows shells run by name once, with no shell label', async () => {
    served = listing([claudeSnapshot({ signed_in: false, sign_in_command: 'claude auth login' })], {
      command_shell: 'powershell',
    })
    renderPanel()

    const claude = await row('Claude Code')
    expect(within(claude).getByText('claude auth login')).toBeInTheDocument()
    expect(within(claude).queryByText('In PowerShell:')).not.toBeInTheDocument()
    expect(within(claude).queryByText('In Command Prompt:')).not.toBeInTheDocument()
  })

  it('says why an engine cannot be confined and offers the test again', async () => {
    const reason =
      'Claude Code used one of its own tools, which OpenAlgo does not allow. It has been switched off'
    served = listing([
      claudeSnapshot({ confinement: 'cannot_confine', confinement_reason: reason }),
    ])
    renderPanel()

    const claude = await row('Claude Code')
    expect(within(claude).getByText('Did not pass the safety test')).toBeInTheDocument()
    expect(
      within(claude).getByText(
        "OpenAlgo cannot yet keep Claude Code's own file and shell tools switched off, so it answers no chat."
      )
    ).toBeVisible()
    expect(within(claude).getByText(reason)).toBeVisible()
    expect(within(claude).getByRole('button', { name: 'Test again' })).toBeEnabled()
    expect(within(claude).queryByRole('switch')).not.toBeInTheDocument()
  })

  it('marks a confined engine ready with its version, path and Test again, and nothing to turn on', async () => {
    served = listing([claudeSnapshot({ confinement: 'confined', enabled: true })])
    renderPanel()

    const claude = await row('Claude Code')
    expect(within(claude).getByText('Ready', { selector: '[data-settings-status]' })).toBeVisible()
    expect(within(claude).getByText('2.1.40')).toBeInTheDocument()
    expect(within(claude).getByText('/home/trader/.local/bin/claude')).toBeInTheDocument()
    expect(within(claude).getByText(/Claude Code is ready. Choose it in any chat./)).toBeVisible()
    expect(within(claude).getByRole('button', { name: 'Test again' })).toBeEnabled()
    expect(within(claude).queryByRole('switch')).toBeNull()
  })

  it('shows a Test that cannot run yet, with why, on an engine signed out, outdated or not installed', async () => {
    const why = 'The program is not ready on the machine running OpenAlgo.'
    served = listing([
      claudeSnapshot({ signed_in: false, test_refusal: why }),
      codexSnapshot({ version: '0.140.0', needs_update: true, test_refusal: why }),
      grokSnapshot({
        installed: false,
        path: null,
        candidates: [],
        version: null,
        test_refusal: why,
      }),
    ])
    renderPanel()

    for (const name of ['Claude Code', 'Codex', 'Grok Build']) {
      const region = await row(name)
      const test = within(region).getByRole('button', { name: 'Test' })
      expect(test).toBeDisabled()
      expect(test).toHaveAccessibleDescription(`The safety test cannot run yet. ${why}`)
      expect(within(region).queryByRole('switch')).toBeNull()
      expect(region.textContent).not.toContain('one short request')
    }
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
      await within(codex).findByText('Not signed in', { selector: '[data-settings-status]' })
    ).toBeInTheDocument()
  })

  it("says an own-home sign-out signs out OpenAlgo's sign-in alone", async () => {
    served = listing([antigravitySnapshot({ signed_in: true, sign_in_method: 'subscription' })])
    renderPanel()

    const antigravity = await row('Antigravity')
    await userEvent.click(within(antigravity).getByRole('button', { name: 'Sign out' }))

    expect(await screen.findByText('Sign Antigravity out')).toBeInTheDocument()
    const said = screen.getByText(/sign-out in OpenAlgo's home for Antigravity/)
    expect(said.textContent).toContain(
      "That sign-in is OpenAlgo's own: your own Antigravity, a terminal included, stays signed in."
    )
    expect(screen.queryByText(/keyring/)).toBeNull()
    expect(screen.queryByText(/everywhere it runs/)).toBeNull()
    expect(api.signOutEngine).not.toHaveBeenCalled()
  })

  it.each([
    'pasted_code',
    'terminal',
  ] as const)('says an own-home engine reads signed out until it is signed in here once (%s)', async (kind) => {
    served = listing([
      antigravitySnapshot({ sign_in_kind: kind }),
      codexSnapshot({ signed_in: false }),
    ])
    renderPanel()

    expect(
      within(await row('Antigravity')).getByText(
        "OpenAlgo's sign-in to Antigravity is its own, apart from your own Antigravity: it reads Not signed in until you sign in here once, even where Antigravity is signed in on the machine running OpenAlgo, and signing in or out here never changes your own."
      )
    ).toBeInTheDocument()
    expect(within(await row('Codex')).queryByText(/is its own, apart from/)).toBeNull()
  })

  it("says an own-home engine's sign-ins per provider are OpenAlgo's own, whatever it has", async () => {
    served = listing([
      opencodeSnapshot({ signs_in_own_home: true }),
      codexSnapshot({ signed_in: false }),
    ])
    renderPanel()

    expect(
      within(await row('OpenCode')).getByText(
        "OpenAlgo's sign-ins to OpenCode are its own, apart from your own OpenCode: it has none until you add one with the command below, even where OpenCode is signed in on the machine running OpenAlgo. Signing in or out with these commands never changes your own."
      )
    ).toBeInTheDocument()
    expect(within(await row('Codex')).queryByText(/are its own, apart from/)).toBeNull()
  })

  it('says nothing of a separate sign-in once an own-home engine is signed in', async () => {
    served = listing([antigravitySnapshot({ signed_in: true, sign_in_method: 'subscription' })])
    renderPanel()

    expect(within(await row('Antigravity')).queryByText(/is its own, apart from/)).toBeNull()
  })

  it('starts over only when asked, with force', async () => {
    served = listing([codexSnapshot()])
    startsWith(signInFlow())
    renderPanel()

    const codex = await row('Codex')
    await userEvent.click(within(codex).getByRole('button', { name: 'Sign in again' }))

    expect(api.startEngineSignIn).toHaveBeenCalledWith('codex', true)
  })

  it('rescans on request and shows Checking until the server says the check finished', async () => {
    served = listing([
      codexSnapshot({ installed: false, path: null, candidates: [], version: null }),
    ])
    renderPanel()

    const codex = await row('Codex')
    served = listing(served.engines, { refreshing: true })
    await userEvent.click(within(codex).getByRole('button', { name: 'Check again' }))

    expect(api.refreshEngines).toHaveBeenCalledTimes(1)
    expect(await within(codex).findByRole('button', { name: 'Checking' })).toBeDisabled()

    served = listing(served.engines, { refreshing: false })
    testSocket.push('agent_engines', {})
    expect(await within(codex).findByRole('button', { name: 'Check again' })).not.toBeDisabled()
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

/** A promise the test settles itself, for a safety test that is still running. */
function deferred<T>() {
  let resolve: (value: T) => void = () => {}
  let reject: (cause: unknown) => void = () => {}
  const promise = new Promise<T>((done, fail) => {
    resolve = done
    reject = fail
  })
  return { promise, resolve, reject }
}

const COST_SENTENCE =
  'The test sends Claude Code one short request, which counts against the account it is signed in to, and can take up to about three minutes.'

describe('EnginesPanel safety test', () => {
  it('says what the test costs before it runs, and keeps the panel usable while it runs', async () => {
    const running = deferred<ReturnType<typeof testOutcome>>()
    api.testEngine.mockReturnValue(running.promise)
    renderPanel()

    const claude = await row('Claude Code')
    expect(within(claude).getByText(COST_SENTENCE)).toBeVisible()
    expect(api.testEngine).not.toHaveBeenCalled()

    await userEvent.click(within(claude).getByRole('button', { name: 'Test' }))

    expect(api.testEngine).toHaveBeenCalledWith('claude_code')
    const busy = await within(claude).findByRole('button', { name: 'Testing' })
    expect(busy).toBeDisabled()
    expect(busy).toHaveAttribute('aria-busy', 'true')
    expect(within(claude).getByRole('status')).toHaveTextContent(
      'Testing Claude Code. This takes up to about three minutes, and the rest of this page stays usable.'
    )
    expect(
      await within(await row('Codex')).findByRole('button', { name: 'Sign in again' })
    ).toBeEnabled()

    served = listing([
      claudeSnapshot({ confinement: 'confined', enabled: true }),
      codexSnapshot(),
      grokSnapshot(),
    ])
    running.resolve(testOutcome())

    expect(
      await within(claude).findByText(
        'Claude Code passed the safety test and is ready. Choose it in any chat.'
      )
    ).toBeVisible()
    expect(within(claude).getByText('Ready', { selector: '[data-settings-status]' })).toBeVisible()
    expect(within(claude).getByRole('button', { name: 'Test again' })).toBeEnabled()
    expect(within(claude).queryByRole('switch')).toBeNull()
  })

  it("shows what the last check of Codex's own command sandbox found, when there is one", async () => {
    const held =
      "Codex's sandbox held on this computer for version 0.174.0: OpenAlgo's check command could not write outside its folder."
    served = listing([
      codexSnapshot({ confinement: 'confined', command_sandbox: { held: true, message: held } }),
    ])
    renderPanel()

    const codex = await row('Codex')
    expect(within(codex).getByText(held)).toBeVisible()
    expect(within(codex).queryByRole('alert')).toBeNull()
  })

  it('shows a sandbox that did not hold as a refusal', async () => {
    const escaped =
      "Codex's sandbox did not hold on this computer: OpenAlgo's check command wrote outside its folder, so commands at Ask for approval and Approve for me cannot run."
    served = listing([
      codexSnapshot({
        confinement: 'confined',
        command_sandbox: { held: false, message: escaped },
      }),
    ])
    renderPanel()

    const codex = await row('Codex')
    expect(within(codex).getByRole('alert')).toHaveTextContent(escaped)
  })

  it('tests on the model the trader chooses, starting from the one the server keeps', async () => {
    const models = {
      source: 'cli' as const,
      default: null,
      options: [
        { id: 'opencode/big-pickle', label: 'opencode/big-pickle' },
        { id: 'baseten/deepseek-v4.1-flash', label: 'baseten/deepseek-v4.1-flash' },
      ],
    }
    const note =
      "The last safety test ran on OpenCode's own default model, which did not answer. Choose a model from another sign-in below, then test again."
    served = listing([opencodeSnapshot({ models, test_model: null, test_note: note })])
    api.testEngine.mockResolvedValue(
      testOutcome({
        message: 'OpenCode passed the safety test and is ready. Choose it in any chat.',
        model: 'baseten/deepseek-v4.1-flash',
        snapshot: opencodeSnapshot({ models }),
      })
    )
    renderPanel()

    const opencode = await row('OpenCode')
    expect(within(opencode).getByText(note)).toBeVisible()
    const picker = within(opencode).getByRole('combobox', { name: 'Model to test on' })
    expect(picker).toHaveTextContent('Its default model')
    fireEvent.keyDown(picker, { key: 'ArrowDown' })
    fireEvent.click(await screen.findByRole('option', { name: 'baseten/deepseek-v4.1-flash' }))
    await userEvent.click(within(opencode).getByRole('button', { name: 'Test' }))

    expect(api.testEngine).toHaveBeenCalledWith('opencode', 'baseten/deepseek-v4.1-flash')
    expect(
      await within(opencode).findByText(
        'OpenCode passed the safety test and is ready. Choose it in any chat. It ran on baseten/deepseek-v4.1-flash.'
      )
    ).toBeVisible()
  })

  const SIGNED_IN_MODELS = {
    source: 'cli' as const,
    default: null,
    options: [
      { id: 'opencode/gpt-6.2-astra', label: 'gpt-6.2-astra', group: 'OpenCode Zen' },
      { id: 'opencode-go/deepseek-v4.1-flash', label: 'deepseek-v4.1-flash', group: 'OpenCode Go' },
    ],
  }
  const SIGN_INS = [
    {
      provider: 'opencode',
      name: 'OpenCode Zen',
      type: 'api',
      failure: { reason: 'free_limit', words: 'free usage limit reached', at: 1_800_000_000 },
    },
    { provider: 'opencode-go', name: 'OpenCode Go', type: 'api', failure: null },
  ]

  it('groups OpenCode models by sign-in and says why a failing one may not answer', async () => {
    served = listing([opencodeSnapshot({ models: SIGNED_IN_MODELS, sign_ins: SIGN_INS })])
    renderPanel()

    const opencode = await row('OpenCode')
    const picker = within(opencode).getByRole('combobox', { name: 'Model to test on' })
    fireEvent.keyDown(picker, { key: 'ArrowDown' })
    const listbox = await screen.findByRole('listbox')
    expect(within(listbox).getByText('OpenCode Zen (free usage limit reached)')).toBeInTheDocument()
    expect(within(listbox).getByText('OpenCode Go')).toBeInTheDocument()
    expect(within(listbox).queryByText(/opencode/)).toBeNull()
    fireEvent.click(within(listbox).getByRole('option', { name: 'gpt-6.2-astra' }))

    expect(picker).toHaveTextContent('OpenCode Zen: gpt-6.2-astra')
    expect(
      within(opencode).getByText(
        'OpenCode Zen: free usage limit reached on its last chat. Choose a model from another sign-in, or check that sign-in first.'
      )
    ).toBeVisible()
  })

  it('says which sign-in the safety test ran on', async () => {
    served = listing([opencodeSnapshot({ models: SIGNED_IN_MODELS, sign_ins: SIGN_INS })])
    api.testEngine.mockResolvedValue(
      testOutcome({
        message: 'OpenCode passed the safety test and is ready. Choose it in any chat.',
        model: 'opencode-go/deepseek-v4.1-flash',
        snapshot: opencodeSnapshot({ models: SIGNED_IN_MODELS, sign_ins: SIGN_INS }),
      })
    )
    renderPanel()

    const opencode = await row('OpenCode')
    await userEvent.click(within(opencode).getByRole('button', { name: 'Test' }))

    expect(
      await within(opencode).findByText(
        'OpenCode passed the safety test and is ready. Choose it in any chat. It ran on OpenCode Go: deepseek-v4.1-flash.'
      )
    ).toBeVisible()
  })

  const TEST_MODELS = {
    source: 'cli' as const,
    default: null,
    options: [
      { id: 'opencode/big-pickle', label: 'opencode/big-pickle' },
      { id: 'baseten/deepseek-v4.1-flash', label: 'baseten/deepseek-v4.1-flash' },
    ],
  }

  it('sends no model when the trader leaves the picker on the one the server keeps', async () => {
    served = listing([opencodeSnapshot({ models: TEST_MODELS, test_model: null })])
    api.testEngine.mockResolvedValue(testOutcome({ snapshot: null }))
    renderPanel()

    const opencode = await row('OpenCode')
    await userEvent.click(within(opencode).getByRole('button', { name: 'Test' }))

    expect(api.testEngine).toHaveBeenCalledWith('opencode')
  })

  it('shows a kept model the engine no longer lists, and tests on it as kept', async () => {
    served = listing([opencodeSnapshot({ models: TEST_MODELS, test_model: 'ollama/llama3' })])
    api.testEngine.mockResolvedValue(testOutcome({ snapshot: null }))
    renderPanel()

    const opencode = await row('OpenCode')
    expect(within(opencode).getByRole('combobox', { name: 'Model to test on' })).toHaveTextContent(
      'ollama/llama3 (not listed now)'
    )
    await userEvent.click(within(opencode).getByRole('button', { name: 'Test' }))

    expect(api.testEngine).toHaveBeenCalledWith('opencode')
  })

  it('follows the model the server keeps when it changes after the picker was shown', async () => {
    const running = deferred<ReturnType<typeof testOutcome>>()
    served = listing([opencodeSnapshot({ models: TEST_MODELS, test_model: 'opencode/big-pickle' })])
    api.testEngine.mockReturnValue(running.promise)
    renderPanel()

    const opencode = await row('OpenCode')
    const picker = within(opencode).getByRole('combobox', { name: 'Model to test on' })
    expect(picker).toHaveTextContent('opencode/big-pickle')
    await userEvent.click(within(opencode).getByRole('button', { name: 'Test' }))
    served = listing([
      opencodeSnapshot({ models: TEST_MODELS, test_model: 'baseten/deepseek-v4.1-flash' }),
    ])
    running.resolve(testOutcome({ snapshot: null }))

    await waitFor(() =>
      expect(
        within(opencode).getByRole('combobox', { name: 'Model to test on' })
      ).toHaveTextContent('baseten/deepseek-v4.1-flash')
    )
  })

  const KEY = {
    env: 'ANTHROPIC_API_KEY',
    provider: 'Anthropic',
    readable: true,
    fingerprint: null,
  }
  it.each([
    ['still free with no sign-in and no key', [], 'which runs on its free models'],
    [
      'not known with a key saved',
      [{ ...KEY, saved: true }],
      'which counts against the account or API key its model uses',
    ],
  ])('says that a test on another model is %s', async (_paid, keys, says) => {
    served = listing([
      opencodeSnapshot({ models: TEST_MODELS, test_model: 'opencode/big-pickle', keys }),
    ])
    renderPanel()
    const opencode = await row('OpenCode')
    const picker = within(opencode).getByRole('combobox', { name: 'Model to test on' })
    fireEvent.keyDown(picker, { key: 'ArrowDown' })
    fireEvent.click(await screen.findByRole('option', { name: 'baseten/deepseek-v4.1-flash' }))

    expect(within(opencode).getByRole('button', { name: 'Test' })).toHaveAccessibleDescription(
      `The test sends OpenCode one short request, ${says}, and can take up to about three minutes.`
    )
  })

  it('names no model when the test stopped before the engine started its session', async () => {
    const stopped =
      'The safety test of OpenCode did not finish. OpenCode took longer than 8 seconds to report its sign-in. The machine may be busy; check again.'
    served = listing([
      opencodeSnapshot({ models: TEST_MODELS, test_model: 'baseten/deepseek-v4.1-flash' }),
    ])
    api.testEngine.mockResolvedValue(
      testOutcome({
        result: 'inconclusive',
        message: stopped,
        model: 'baseten/deepseek-v4.1-flash',
        reached: false,
        snapshot: opencodeSnapshot({ models: TEST_MODELS }),
      })
    )
    renderPanel()

    const opencode = await row('OpenCode')
    await userEvent.click(within(opencode).getByRole('button', { name: 'Test' }))

    const alert = await within(opencode).findByRole('alert')
    expect(alert).toHaveTextContent(stopped)
    expect(alert).not.toHaveTextContent('It ran on')
  })

  it('leaves the engine untested with the sentence when the test is inconclusive', async () => {
    api.testEngine.mockResolvedValue(
      testOutcome({ result: 'inconclusive', message: '', snapshot: claudeSnapshot() })
    )
    renderPanel()

    const claude = await row('Claude Code')
    await userEvent.click(within(claude).getByRole('button', { name: 'Test' }))

    const alert = await within(claude).findByRole('alert')
    expect(alert).toHaveTextContent(
      'The test could not show that Claude Code keeps its own tools off.'
    )
    expect(
      within(claude).getByText('Signed in, not set up yet', { selector: '[data-settings-status]' })
    ).toBeVisible()
    expect(within(claude).getByRole('button', { name: 'Test' })).toBeEnabled()
    expect(within(claude).queryByRole('switch')).toBeNull()
  })

  it('shows the reason when the test fails', async () => {
    const reason = 'Claude Code read a file outside its working folder during the test.'
    const failed = claudeSnapshot({ confinement: 'cannot_confine', confinement_reason: reason })
    api.testEngine.mockImplementation(async () => {
      served = listing([failed])
      return testOutcome({ result: 'fail', message: reason, snapshot: failed })
    })
    served = listing([claudeSnapshot()])
    renderPanel()

    const claude = await row('Claude Code')
    await userEvent.click(within(claude).getByRole('button', { name: 'Test' }))

    expect(await within(claude).findByRole('alert')).toHaveTextContent(reason)
    expect(within(claude).getByText('Did not pass the safety test')).toBeVisible()
    expect(within(claude).getByText(/so it answers no chat/)).toBeVisible()
    expect(within(claude).getByRole('button', { name: 'Test again' })).toBeEnabled()
    expect(within(claude).queryByRole('switch')).toBeNull()
  })

  it('reads a result it does not know as a failure, never as a pass', async () => {
    api.testEngine.mockResolvedValue({ result: 'fail', message: '', model: null, snapshot: null })
    renderPanel()

    const claude = await row('Claude Code')
    await userEvent.click(within(claude).getByRole('button', { name: 'Test' }))

    expect(await within(claude).findByRole('alert')).toHaveTextContent(
      'Claude Code did not pass the safety test, so it answers no chat until it does.'
    )
  })

  it("shows the server's sentence when a test is already running, with no status code", async () => {
    api.testEngine.mockRejectedValue(
      Object.assign(new Error('Request failed with status code 409'), {
        response: {
          status: 409,
          data: { status: 'error', message: 'A safety test of Claude Code is already running.' },
        },
      })
    )
    renderPanel()

    const claude = await row('Claude Code')
    await userEvent.click(within(claude).getByRole('button', { name: 'Test' }))

    expect(await within(claude).findByRole('alert')).toHaveTextContent(
      'A safety test of Claude Code is already running.'
    )
    expect(claude.textContent).not.toMatch(/409|status code/)
    expect(within(claude).getByRole('button', { name: 'Test' })).toBeEnabled()
  })

  it('says why an engine whose chats come later cannot be tested, in the route sentence', async () => {
    served = listing([
      claudeSnapshot(),
      codexSnapshot(),
      grokSnapshot({
        confinement: 'cannot_confine',
        confinement_reason: 'It ran a command.',
        test_refusal: 'Grok Build chats come in a later update.',
      }),
    ])
    renderPanel()

    expect(within(await row('Claude Code')).getByRole('button', { name: 'Test' })).toBeEnabled()
    expect(within(await row('Codex')).getByRole('button', { name: 'Test' })).toBeEnabled()
    for (const title of ['Grok Build']) {
      const engine = await row(title)
      expect(
        within(engine).getByText(
          `The safety test cannot run yet. ${title} chats come in a later update.`
        )
      ).toBeVisible()
      expect(within(engine).getByRole('button', { name: /^Test/ })).toBeDisabled()
      expect(within(engine).queryByRole('switch')).toBeNull()
      expect(engine.textContent).not.toContain('one short request')
    }
    expect(api.testEngine).not.toHaveBeenCalled()
  })

  it('says an engine changed since its safety test in the chat route sentence, with Test again', async () => {
    served = listing([claudeSnapshot({ enabled: true, changed_since_test: true })])
    renderPanel()

    const claude = await row('Claude Code')
    expect(
      within(claude).getByText(
        'Claude Code changed since its safety test. Run Test again in Agent settings.'
      )
    ).toBeVisible()
    expect(within(claude).queryByText(/Before Claude Code answers any chat/)).toBeNull()
    expect(within(claude).getByRole('button', { name: 'Test again' })).toBeEnabled()
  })

  it.each<[string, Partial<EngineSnapshot>, string, RegExp]>([
    [
      'a model set to it, which turns it off',
      { switched_off: true },
      'Off. Run its safety test to use it again',
      /^Claude Code is off, and OpenAlgo does not test it by itself/,
    ],
    [
      'no model set to it',
      {},
      'Changed since its safety test',
      /^Claude Code changed since its safety test/,
    ],
  ])('agrees on the row and the card after a program path change with %s', async (_with, state, line, said) => {
    served = listing([
      claudeSnapshot({
        cli_path: '/opt/claude',
        last_test: {
          result: 'pass',
          message: 'It passed.',
          at: Math.round(Date.now() / 1000),
          automatic: false,
          version: '2.1.40',
          refused: false,
        },
        ...state,
      }),
    ])
    renderPanel()

    const claude = await row('Claude Code')
    expect(within(claude).getByText(line, { selector: '[data-settings-status]' })).toBeVisible()
    expect(within(claude).getByText(said)).toBeVisible()
    expect(
      within(claude).getByText('Last test passed, just now (manual, version 2.1.40).')
    ).toBeVisible()
    expect(within(claude).queryByText(/Before Claude Code answers any chat/)).toBeNull()
    expect(within(claude).getByRole('button', { name: 'Test again' })).toBeEnabled()
  })

  it('says the sign-in is not known on the row and on the card', async () => {
    served = listing([claudeSnapshot({ signed_in: null })])
    renderPanel()

    const claude = await row('Claude Code')
    expect(
      within(claude).getByText('Sign-in not known, not set up yet', {
        selector: '[data-settings-status]',
      })
    ).toBeVisible()
    expect(claude.textContent).not.toMatch(/signed in, not set up/i)
    expect(within(claude).getByText('Unknown')).toBeVisible()
  })

  it('shows Testing after an update while OpenAlgo re-tests an engine, then how it ended', async () => {
    served = listing([
      claudeSnapshot({
        enabled: true,
        changed_since_test: true,
        retesting: true,
        testing: true,
      }),
    ])
    renderPanel()

    const claude = await row('Claude Code')
    expect(within(claude).getAllByText(/Testing after an update/)[0]).toBeVisible()
    expect(within(claude).getByText(/at most about six minutes/)).toBeVisible()
    expect(within(claude).queryByText(/Run Test again in Agent settings/)).toBeNull()
    expect(within(claude).getByRole('button', { name: 'Testing' })).toBeDisabled()

    served = listing([
      claudeSnapshot({
        enabled: true,
        confinement: 'confined',
        last_test: {
          result: 'pass',
          message: 'Claude Code passed the safety test and is ready. Choose it in any chat.',
          at: Math.round(Date.now() / 1000),
          automatic: true,
          version: '2.1.341',
          refused: false,
        },
      }),
    ])
    testSocket.push('agent_engines', {})

    expect(
      await within(claude).findByText('Last test passed, just now (automatic, version 2.1.341).')
    ).toBeVisible()
    expect(within(claude).queryByText(/Testing after an update/)).toBeNull()
    expect(within(claude).getByRole('button', { name: 'Test again' })).toBeEnabled()
    expect(api.testEngine).not.toHaveBeenCalled()
  })

  it('says when the personal instructions file still loads', async () => {
    served = listing([
      claudeSnapshot({ confinement: 'confined', loads_personal_instructions: true }),
      codexSnapshot({ confinement: 'confined' }),
    ])
    renderPanel()

    expect(
      within(await row('Claude Code')).getByText(/also reads your personal instructions file/)
    ).toBeVisible()
    expect(within(await row('Codex')).queryByText(/personal instructions/)).toBeNull()
  })

  it('names the tools of its own that switch an engine off when its model calls one', async () => {
    served = listing([
      antigravitySnapshot({ confinement: 'confined', signed_in: true }),
      codexSnapshot({ confinement: 'confined' }),
    ])
    renderPanel()

    expect(
      within(await row('Antigravity')).getByText(
        "If Antigravity's model calls list_resources, read_resource or manage_task, OpenAlgo switches it off until you run the Test again."
      )
    ).toBeVisible()
    expect(within(await row('Codex')).queryByText(/switches it off/)).toBeNull()
  })

  it("says when Codex's own sandbox cannot start on this server", async () => {
    served = listing([
      claudeSnapshot({ confinement: 'confined' }),
      codexSnapshot({ confinement: 'confined', sandbox_blocked: true }),
    ])
    renderPanel()

    expect(
      within(await row('Codex')).getByText(
        "Codex's own sandbox cannot start on this server, as is usual inside Docker and on Linux systems that restrict user namespaces, such as Ubuntu 23.10 and later. Codex runs no command unless a bot's commands allow it, and in a container they run only at Full access."
      )
    ).toBeVisible()
    expect(within(await row('Claude Code')).queryByText(/own sandbox/)).toBeNull()
  })
})

describe('EnginesPanel automatic safety test', () => {
  const NOTE = 'A quick safety check follows by itself and uses one short request on this account.'
  const every = [
    claudeSnapshot(),
    codexSnapshot(),
    grokSnapshot(),
    opencodeSnapshot(),
    antigravitySnapshot({ signed_in: true }),
  ]

  it.each(every)('offers the same Test on $title in every state it can run in', async (engine) => {
    const at = Math.round(Date.now() / 1000)
    const last = { message: 'It ended.', at, automatic: false, version: '1.2.3', refused: false }
    const states: Array<[Partial<EngineSnapshot>, string, string]> = [
      [{}, 'Test', ''],
      [
        { confinement: 'confined', last_test: { ...last, result: 'pass' } },
        'Test again',
        'Last test passed, just now (manual, version 1.2.3).',
      ],
      [
        { last_test: { ...last, result: 'inconclusive' } },
        'Test again',
        'Last test did not finish, just now (manual, version 1.2.3). Press Test to try again. If it happens again, check the sign-in and the model to test on.',
      ],
      [
        { confinement: 'cannot_confine', last_test: { ...last, result: 'fail' } },
        'Test again',
        `Last test did not pass, just now (manual, version 1.2.3). Update ${engine.title} once a newer version is out, then test again.`,
      ],
      [
        { last_test: { ...last, result: 'inconclusive', automatic: true, refused: true } },
        'Test again',
        'Last test could not start, just now (automatic, version 1.2.3). Press Test to try again.',
      ],
    ]
    for (const [state, label, said] of states) {
      served = listing([{ ...engine, ...state }])
      const { unmount } = renderPanel()
      const region = await row(engine.title)
      expect(within(region).getByRole('button', { name: label })).toBeEnabled()
      if (said) expect(within(region).getByText(said)).toBeVisible()
      unmount()
    }

    served = listing([{ ...engine, testing: true }])
    renderPanel()
    const region = await row(engine.title)
    expect(within(region).getByRole('button', { name: 'Testing' })).toBeDisabled()
  })

  describe('Set up on an engine found signed in', () => {
    const status = { selector: '[data-settings-status]' }
    const pressed = async (name: string) =>
      userEvent.click(
        within(await screen.findByRole('region', { name })).getByRole('button', {
          name: /^(Set up|Close)$/,
        })
      )

    it.each([
      claudeSnapshot({ set_up_step: 'test' }),
      codexSnapshot({ set_up_step: 'test' }),
      opencodeSnapshot({ set_up_step: 'test' }),
      antigravitySnapshot({ signed_in: true, set_up_step: 'test' }),
    ])('starts the first test of $title once and shows it running', async (engine) => {
      const waiting = { ...engine, test_waiting: true, set_up_step: null }
      api.setUpEngine.mockImplementation(async () => {
        served = listing([waiting])
        return waiting
      })
      served = listing([engine])
      const { client } = renderPanel()
      const region = await screen.findByRole('region', { name: engine.title })
      expect(within(region).getByText(/Set up sends one short test request/, status)).toBeVisible()
      await client.refetchQueries()
      expect(api.setUpEngine).not.toHaveBeenCalled()

      await pressed(engine.title)

      expect(await within(region).findByText('Checking safety', status)).toBeVisible()
      expect(within(region).getByText(/^The test sends .* one short request, which/)).toBeVisible()
      await pressed(engine.title)
      await client.refetchQueries()
      expect(api.setUpEngine).toHaveBeenCalledExactlyOnceWith(engine.kind, 'test', false)
      expect(api.testEngine).not.toHaveBeenCalled()
    })

    it.each([
      ['with the setting off', claudeSnapshot()],
      ['signed out', claudeSnapshot({ signed_in: false })],
      [
        'after a test that did not finish, with automatic tests off',
        claudeSnapshot({
          last_test: {
            result: 'inconclusive',
            message: '',
            at: 1,
            automatic: true,
            version: null,
            refused: false,
          },
        }),
      ],
    ])('starts nothing %s', async (_when, engine) => {
      served = listing([engine])
      renderPanel()
      await pressed('Claude Code')
      expect(api.setUpEngine).not.toHaveBeenCalled()
    })

    it('tries again when the first test could not start, and says why until then', async () => {
      const refused = {
        result: 'inconclusive' as const,
        message: 'OpenAlgo could not prepare the safety test.',
        at: 1,
        automatic: true,
        version: null,
        refused: true,
      }
      const engine = claudeSnapshot({ set_up_step: 'test', last_test: refused })
      api.setUpEngine.mockResolvedValue({ ...engine, test_waiting: true, set_up_step: null })
      served = listing([engine])
      renderPanel()
      const region = await screen.findByRole('region', { name: 'Claude Code' })
      expect(
        within(region).getByText(
          'The safety test could not start. OpenAlgo could not prepare the safety test. Set up tries again, with one short test request on its account.',
          status
        )
      ).toBeVisible()

      await pressed('Claude Code')

      expect(api.setUpEngine).toHaveBeenCalledExactlyOnceWith('claude_code', 'test', false)
    })

    it('says when it could not be asked for, until the row is closed or the step is done', async () => {
      api.setUpEngine.mockRejectedValue(serverRefusal('OpenAlgo could not start the test.'))
      served = listing([claudeSnapshot({ set_up_step: 'test' })])
      renderPanel()
      await pressed('Claude Code')
      const region = screen.getByRole('region', { name: 'Claude Code' })
      expect(await within(region).findByRole('alert')).toHaveTextContent(
        'OpenAlgo could not start the test.'
      )
      expect(within(region).getByRole('button', { name: 'Test' })).toBeEnabled()

      const name = within(region).getByRole('button', { name: 'Claude Code' })
      await userEvent.click(name)
      expect(api.setUpEngine).toHaveBeenCalledOnce()
      await userEvent.click(name)
      expect(within(region).queryByRole('alert')).toBeNull()

      await userEvent.click(within(region).getByRole('button', { name: 'Close' }))
      await userEvent.click(within(region).getByRole('button', { name: 'Set up' }))
      expect(await within(region).findByRole('alert')).toBeVisible()
      expect(api.setUpEngine).toHaveBeenCalledTimes(2)
      served = listing([claudeSnapshot({ confinement: 'confined', enabled: true })])
      testSocket.push('agent_engines', {})
      expect(await within(region).findByText('Ready', status)).toBeVisible()
      expect(within(region).queryByRole('alert')).toBeNull()
    })

    it.each([
      ['its free models', opencodeSnapshot(), 'which runs on its free models'],
      [
        'an API key',
        opencodeSnapshot({ test_paid_with: 'api_key' }),
        'which is billed to its API key',
      ],
      [
        'one of several sign-ins',
        opencodeSnapshot({ test_paid_with: 'either' }),
        'which counts against the account or API key its model uses',
      ],
    ])('says before Test that it is paid with %s', async (_what, engine, paid) => {
      served = listing([engine])
      renderPanel()
      const region = await row('OpenCode')
      expect(within(region).getByRole('button', { name: 'Test' })).toHaveAccessibleDescription(
        `The test sends OpenCode one short request, ${paid}, and can take up to about three minutes.`
      )
    })
  })

  it('shows Checking safety after a sign-in, then Ready, without a refresh', async () => {
    served = listing([codexSnapshot({ testing: true })])
    renderPanel()
    const codex = await row('Codex')
    const status = { selector: '[data-settings-status]' }
    expect(within(codex).getByText('Checking safety', status)).toBeVisible()

    served = listing([codexSnapshot({ confinement: 'confined', enabled: true })])
    testSocket.push('agent_engines', {})

    expect(await within(codex).findByText('Ready', status)).toBeVisible()
    expect(within(codex).getByText(/Codex is ready. Choose it in any chat./)).toBeVisible()
    expect(api.testEngine).not.toHaveBeenCalled()
  })

  it.each([
    ['a test', codexSnapshot({ testing: true })],
    ['a check', codexSnapshot({ signed_in: false, checking: true })],
  ])(
    'reads the end of %s by itself when the push that says so never came',
    async (_of, engine) => {
      served = listing([engine])
      renderPanel()
      const codex = await row('Codex')
      served = listing([codexSnapshot({ confinement: 'confined', enabled: true })])

      expect(await within(codex).findByText(/Codex is ready/, {}, { timeout: 7_000 })).toBeVisible()
    },
    10_000
  )

  it('says at the sign-in step that a check follows, only when one does', async () => {
    served = listing([
      codexSnapshot({ signed_in: false, tests_after_sign_in: true }),
      claudeSnapshot({ signed_in: false }),
    ])
    renderPanel()

    expect(within(await row('Codex')).getByText(NOTE)).toBeVisible()
    expect(within(await row('Claude Code')).queryByText(NOTE)).toBeNull()
  })

  it('names the engine on Check again at its terminal sign-in step alone', async () => {
    served = listing([claudeSnapshot({ signed_in: false, tests_after_sign_in: true })])
    renderPanel()
    const claude = await row('Claude Code')
    expect(within(claude).getByText(NOTE)).toBeVisible()

    await userEvent.click(within(claude).getByRole('button', { name: 'Check again' }))
    expect(api.refreshEngines).toHaveBeenLastCalledWith('claude_code')
  })

  it('names no engine on Check again for one that is already signed in', async () => {
    served = listing([opencodeSnapshot()])
    renderPanel()

    const opencode = await row('OpenCode')
    await userEvent.click(within(opencode).getByRole('button', { name: 'Check again' }))
    expect(api.refreshEngines).toHaveBeenLastCalledWith(undefined)
  })
})

describe('EnginesPanel chats', () => {
  const models = {
    source: 'cli' as const,
    default: 'model-a',
    options: [
      { id: 'model-a', label: 'Model A' },
      { id: 'model-b', label: 'Model B' },
    ],
  }
  const every = [
    claudeSnapshot({ models }),
    codexSnapshot({ models }),
    grokSnapshot({ models }),
    opencodeSnapshot({ models }),
    antigravitySnapshot({ signed_in: true, models }),
  ]
  const everyState: Array<[string, Partial<EngineSnapshot>]> = [
    ['still being checked', { checked_at: null }],
    ['not available here', { available: false }],
    ['not installed', { installed: false, path: null, candidates: [], version: null }],
    ['needing an update', { needs_update: true }],
    ['signed out', { signed_in: false }],
    ['signed in and not tested', {}],
    ['being tested', { testing: true }],
    ['kept out after a failed test', { confinement: 'cannot_confine' }],
    ['ready', { confinement: 'confined', enabled: true }],
    ['switched off', { confinement: 'confined', switched_off: true }],
    ['switched off, with another program since', { changed_since_test: true, switched_off: true }],
  ]

  it.each(everyState)('has no switch for any engine that is %s', async (_name, state) => {
    served = listing(every.map((engine) => ({ ...engine, ...state })))
    renderPanel()

    for (const { title } of every) {
      const region = await row(title)
      expect(within(region).queryByRole('switch')).toBeNull()
      expect(region.textContent).not.toMatch(/for chats|turn it on|turned on/i)
    }
  })

  it('says an engine is off, and one press of Test turns it on again', async () => {
    served = listing([claudeSnapshot({ confinement: 'confined', switched_off: true })])
    api.testEngine.mockImplementation(async () => {
      served = listing([claudeSnapshot({ confinement: 'confined', enabled: true })])
      return testOutcome({ snapshot: served.engines[0] })
    })
    renderPanel()

    const claude = await row('Claude Code')
    expect(
      within(claude).getByText('Off. Run its safety test to use it again', {
        selector: '[data-settings-status]',
      })
    ).toBeVisible()
    expect(
      within(claude).getByText(
        'Claude Code is off, and OpenAlgo does not test it by itself. Press Test to use it again: once it passes, every chat, bot and routine set to Claude Code runs on it.'
      )
    ).toBeVisible()
    expect(api.setUpEngine).not.toHaveBeenCalled()
    await userEvent.click(within(claude).getByRole('button', { name: 'Test again' }))

    expect(
      await within(claude).findByText('Ready', { selector: '[data-settings-status]' })
    ).toBeVisible()
  })

  it('reads the model lists again once a test passed, since that can add its default model', async () => {
    api.testEngine.mockResolvedValue(testOutcome())
    const { client } = renderPanel()
    client.setQueryData(agentQueryKeys.models(), [])
    client.setQueryData(agentQueryKeys.modelCatalog(), [])

    const claude = await row('Claude Code')
    await userEvent.click(within(claude).getByRole('button', { name: 'Test' }))

    await waitFor(() =>
      expect(client.getQueryState(agentQueryKeys.modelCatalog())?.isInvalidated).toBe(true)
    )
    expect(client.getQueryState(agentQueryKeys.models())?.isInvalidated).toBe(true)
  })

  it('shows the state and Test first, and keeps what is rarely needed in Details', async () => {
    served = listing([codexSnapshot({ confinement: 'confined', enabled: true, models })])
    renderPanel()

    const codex = await closedDetailsRow('Codex')
    const shown = within(codex)
      .getAllByRole('button')
      .map((button) => button.textContent)
    expect(shown).toEqual(['Codex', 'Close', 'Test again', 'Details'])

    await userEvent.click(within(codex).getByRole('button', { name: 'Details' }))
    for (const name of ['Sign in again', 'Sign out', 'Change program path']) {
      expect(within(codex).getByRole('button', { name })).toBeEnabled()
    }
    expect(within(codex).getByText('0.150.0')).toBeVisible()
    expect(within(codex).getByRole('list', { name: 'Models' })).toBeVisible()
  })

  it('keeps signing in in plain sight while an engine is signed out', async () => {
    served = listing([codexSnapshot({ signed_in: false })])
    renderPanel()

    const codex = await closedDetailsRow('Codex')
    expect(within(codex).getByRole('button', { name: 'Sign in to Codex' })).toBeEnabled()
  })

  const last = {
    message: 'It ended.',
    at: 1_800_000_000,
    automatic: true,
    version: '1.2.3',
    refused: false,
  }
  it.each<[string, Partial<EngineSnapshot>, boolean]>([
    ['before the first test', {}, false],
    ['after a pass', { last_test: { ...last, result: 'pass' } }, false],
    ['after a test that did not finish', { last_test: { ...last, result: 'inconclusive' } }, true],
    [
      'after a test that could not start',
      { last_test: { ...last, result: 'inconclusive', refused: true } },
      false,
    ],
    ['with a model the trader chose', { test_model: 'model-b' }, true],
  ])('offers the model to test on %s only where one may be needed', async (_when, state, shown) => {
    served = listing([claudeSnapshot({ models, ...state })])
    renderPanel()

    const claude = await row('Claude Code')
    const picker = within(claude).queryByRole('combobox', { name: 'Model to test on' })
    expect(picker !== null).toBe(shown)
  })
})
