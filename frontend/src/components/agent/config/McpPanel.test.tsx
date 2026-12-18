import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useEffect, useState } from 'react'
import { MemoryRouter, Route, Routes, useLocation, useParams } from 'react-router'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import type { McpConnector } from '@/api/agentMcp'
import { subscribeComposerPrefill } from '@/lib/agent/composer'
import {
  FakeMcpServer,
  installMemoryStorage,
  SIGN_IN_PAGE,
  storedText,
  wireMcpApi,
} from '@/test/mcpFakeServer'
import {
  builtinConnector,
  customConnector,
  moduleConnector,
  NSE_DISCLAIMER,
  nseCashMarket,
  tool,
} from '@/test/mcpFixtures'
import { McpConnectorPage } from './McpConnectorPage'
import { McpPanel } from './McpPanel'
import { NOT_AVAILABLE_SENTENCE } from './McpPermissions'

const api = vi.hoisted(() => ({
  getMcpConnectors: vi.fn(),
  createMcpConnector: vi.fn(),
  updateMcpConnector: vi.fn(),
  patchMcpConnector: vi.fn(),
  deleteMcpConnector: vi.fn(),
  testMcpConnector: vi.fn(),
  startMcpSignIn: vi.fn(),
  getMcpSignInStatus: vi.fn(),
  cancelMcpSignIn: vi.fn(),
  signOutMcpConnector: vi.fn(),
  probeMcpServer: vi.fn(),
  addMcpConnector: vi.fn(),
  startNewMcpSignIn: vi.fn(),
  finishNewMcpSignIn: vi.fn(),
  cancelNewMcpSignIn: vi.fn(),
  changeMcpSignIn: vi.fn(),
}))

const settingsApi = vi.hoisted(() => ({
  getSettings: vi.fn(),
  updateSettings: vi.fn(),
}))

vi.mock('@/api/agentMcp', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agentMcp')>()),
  ...api,
}))

vi.mock('@/api/agent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agent')>()),
  ...settingsApi,
}))

let server: FakeMcpServer
const POLLED = { timeout: 5000 }
const SECRET = 'sk-live-SECRET-value-9f8e7d'

function serve(rows: McpConnector[] = [builtinConnector(), nseCashMarket()]) {
  server = new FakeMcpServer(rows)
  wireMcpApi(api, server)
}

function PageAt() {
  const { kind = '', name = '' } = useParams()
  return <McpConnectorPage kind={kind} name={name} />
}

function Chat() {
  const [text, setText] = useState('')
  useEffect(() => subscribeComposerPrefill(setText), [])
  return <p>Chat with {text}</p>
}

function Where() {
  const location = useLocation()
  return <output aria-label="Address">{`${location.pathname}${location.search}`}</output>
}

function renderAt(path = '/agent/config/connectors') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/agent" element={<Chat />} />
          <Route path="/agent/config/connectors" element={<McpPanel />} />
          <Route path="/agent/config/connectors/:kind/:name" element={<PageAt />} />
        </Routes>
        <Where />
      </MemoryRouter>
    </QueryClientProvider>
  )
}

const page = (kind: 'module' | 'custom', name: string, tab?: string) =>
  `/agent/config/connectors/${kind}/${name}${tab ? `?tab=${tab}` : ''}`

async function heading(name: string) {
  return screen.findByRole('heading', { level: 2, name })
}

async function openTab(user: ReturnType<typeof userEvent.setup>, name: string) {
  await user.click(await screen.findByRole('tab', { name }))
}

function choice(group: string, name: string) {
  return within(screen.getByRole('group', { name: group })).getByRole('radio', { name })
}

beforeAll(() => {
  installMemoryStorage()
})

beforeEach(() => {
  serve()
  settingsApi.getSettings.mockReset()
  settingsApi.updateSettings.mockReset()
  settingsApi.getSettings.mockImplementation(async () => ({
    data: { mcp_enabled: server.mcpEnabled },
    defaults: {},
  }))
  settingsApi.updateSettings.mockImplementation(async (values: { mcp_enabled: boolean }) => {
    server.mcpEnabled = values.mcp_enabled
    return { mcp_enabled: values.mcp_enabled }
  })
  vi.spyOn(window, 'open').mockReturnValue(null)
  window.localStorage.clear()
  window.sessionStorage.clear()
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('the connectors page', () => {
  it('puts what is added under Added and the reviewed modules not added under Available', async () => {
    serve([builtinConnector(), nseCashMarket(), moduleConnector(), customConnector()])
    renderAt()

    const added = await screen.findByRole('region', { name: 'Added' })
    const nse = within(added).getByRole('link', { name: /NSE India/ })
    expect(nse).toHaveAttribute('href', '/agent/config/connectors/module/nse')
    expect(nse).toHaveTextContent('By National Stock Exchange of India Limited')
    expect(nse).toHaveTextContent('Added')
    expect(nse).not.toHaveTextContent('Reviewed by OpenAlgo')
    const acme = within(added).getByRole('link', { name: /Acme research/ })
    expect(acme).toHaveTextContent('Custom connector · mcp.acme.example')
    expect(acme).toHaveTextContent('Off')

    const available = screen.getByRole('region', { name: 'Available' })
    const example = within(available).getByRole('link', { name: /Example Data/ })
    expect(example).toHaveTextContent('By Example Data Ltd')
    expect(example).toHaveTextContent('Reviewed by OpenAlgo')
    expect(example).toHaveTextContent('Not added')
  })

  it('searches by name, vendor and host', async () => {
    const user = userEvent.setup()
    serve([builtinConnector(), moduleConnector(), customConnector()])
    renderAt()

    const search = await screen.findByRole('searchbox', { name: 'Search connectors' })
    await user.type(search, 'acme.example')
    expect(screen.getAllByRole('link').map((link) => link.textContent)).toEqual([
      expect.stringContaining('Acme research'),
    ])
    await user.clear(search)
    await user.type(search, 'Example Data Ltd')
    expect(screen.getByRole('link', { name: /Example Data/ })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /Acme research/ })).toBeNull()
    await user.clear(search)
    await user.type(search, 'nothing like it')
    expect(screen.getByText('No connector matches "nothing like it".')).toBeInTheDocument()
  })

  it('says so when no connector is added yet', async () => {
    serve([moduleConnector()])
    renderAt()

    expect(await screen.findByText('No connectors added yet.')).toBeInTheDocument()
  })

  it('shows an expired sign-in on its card', async () => {
    serve([customConnector({ oauth: { state: 'expired', ended_at: null }, enabled: true })])
    renderAt()

    expect(await screen.findByRole('link', { name: /Acme research/ })).toHaveTextContent(
      'Sign-in expired'
    )
  })

  it("switches the agent's connectors off", async () => {
    const user = userEvent.setup()
    renderAt()

    const toggle = await screen.findByRole('switch', { name: 'Let the agent use connectors' })
    await waitFor(() => expect(toggle).toBeChecked())
    await user.click(toggle)
    expect(settingsApi.updateSettings).toHaveBeenCalledWith({ mcp_enabled: false })
  })

  it('browses the built-in connectors from the Add connector menu', async () => {
    const user = userEvent.setup()
    serve([builtinConnector(), moduleConnector()])
    renderAt()

    await user.click(await screen.findByRole('button', { name: 'Add connector' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Browse built-in connectors' }))
    await waitFor(() => expect(screen.getByRole('heading', { name: 'Available' })).toHaveFocus())
    await user.click(screen.getByRole('link', { name: /Example Data/ }))
    expect(await heading('Example Data')).toBeInTheDocument()
  })

  it('adds a module that needs no key from its page, and sends a module that does to its key', async () => {
    const user = userEvent.setup()
    serve([
      builtinConnector({ enabled: false }),
      nseCashMarket({ enabled: false }),
      moduleConnector(),
    ])
    const first = renderAt(page('module', 'nse'))

    await user.click(await screen.findByRole('button', { name: 'Add' }))
    await waitFor(() =>
      expect(api.patchMcpConnector).toHaveBeenCalledWith('nse_bhavcopy', { enabled: true })
    )
    expect(api.patchMcpConnector).toHaveBeenCalledWith('nse_cm_market', { enabled: true })
    expect(await screen.findByText('Added')).toBeInTheDocument()
    first.unmount()

    renderAt(page('module', 'exampledata'))
    await user.click(await screen.findByRole('button', { name: 'Add' }))
    expect(await screen.findByLabelText(/Example Data API key/)).toBeInTheDocument()
    expect(api.patchMcpConnector).not.toHaveBeenCalledWith('exampledata_eod', { enabled: true })
  })

  it('adds a custom connector and opens its Permissions tab', async () => {
    const user = userEvent.setup()
    renderAt()

    await user.click(await screen.findByRole('button', { name: 'Add connector' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Add custom connector' }))
    const dialog = await screen.findByRole('dialog')
    await user.type(within(dialog).getByLabelText('Server URL'), 'https://mcp.acme.example/mcp')
    await user.click(within(dialog).getByRole('button', { name: 'Continue' }))
    await user.click(await within(dialog).findByRole('button', { name: 'Test and add' }))

    expect(await heading('Acme MCP')).toBeInTheDocument()
    expect(screen.getByRole('status', { name: 'Address' })).toHaveTextContent(
      '/agent/config/connectors/custom/acme_mcp?tab=permissions'
    )
    expect(screen.getByRole('tab', { name: 'Permissions' })).toHaveAttribute(
      'aria-selected',
      'true'
    )
    expect(await screen.findByRole('region', { name: /^Read-only tools/ })).toBeInTheDocument()
  })

  it('offers no custom connector once the limit is reached', async () => {
    const user = userEvent.setup()
    serve([customConnector()])
    api.getMcpConnectors.mockImplementation(async () => ({ ...server.listing(), max_custom: 1 }))
    renderAt()

    expect(
      await screen.findByText(/You have 1 custom connectors, the most OpenAlgo keeps/)
    ).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Add connector' }))
    expect(await screen.findByRole('menuitem', { name: 'Add custom connector' })).toHaveAttribute(
      'aria-disabled',
      'true'
    )
  })
})

describe("a connector's page", () => {
  it("shows a reviewed module's header, overview and the facts beside it", async () => {
    const user = userEvent.setup()
    serve([builtinConnector(), moduleConnector()])
    renderAt(page('module', 'exampledata'))

    expect(await heading('Example Data')).toBeInTheDocument()
    expect(screen.getByText('By Example Data Ltd')).toBeInTheDocument()
    expect(screen.getAllByText('Reviewed by OpenAlgo').length).toBeGreaterThan(0)
    expect(screen.getByRole('link', { name: 'Connectors' })).toHaveAttribute(
      'href',
      '/agent/config/connectors'
    )
    expect(
      screen.getByText('Example Data publishes end-of-day prices and fundamentals.')
    ).toBeInTheDocument()
    expect(screen.getByText('Quarterly results for every listed company.')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Connects to' })).toBeInTheDocument()
    expect(screen.queryByText('https://mcp.example.com/eod/mcp')).toBeNull()
    expect(screen.getByText('Bundled with OpenAlgo, reviewed by OpenAlgo')).toBeInTheDocument()
    expect(screen.getByText('A key in a header')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Add' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Terms of use' })).toHaveAttribute(
      'rel',
      'noopener noreferrer'
    )
    expect(
      screen.getByText('Prices are delayed by up to 15 minutes and are for information only.')
    ).toBeInTheDocument()
    expect(document.querySelectorAll('img')).toHaveLength(1)
    expect(document.querySelector('img')).toHaveAttribute(
      'src',
      '/agent/api/mcp/connectors/exampledata/logo'
    )

    await user.click(screen.getByRole('button', { name: 'More actions' }))
    expect(await screen.findByRole('menuitem', { name: 'Test again' })).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Turn off' })).toBeNull()
    expect(screen.queryByRole('menuitem', { name: 'Remove' })).toBeNull()
  })

  it("lists NSE's built-in servers, each with its own switch", async () => {
    const user = userEvent.setup()
    renderAt(page('module', 'nse'))

    expect(await heading('NSE India')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Built-in servers' })).toBeInTheDocument()
    expect(screen.getByText(NSE_DISCLAIMER)).toBeInTheDocument()
    expect(screen.getByRole('switch', { name: 'Use NSE cash market' })).toBeChecked()
    await user.click(screen.getByRole('switch', { name: 'Use NSE bhavcopy' }))
    expect(api.patchMcpConnector).toHaveBeenCalledWith('nse_bhavcopy', { enabled: false })
  })

  it('says when there is no connector at that address', async () => {
    renderAt(page('custom', 'nothere'))

    expect(await screen.findByText(/There is no connector here/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Connectors' })).toBeInTheDocument()
  })

  it('opens the chat with a sentence started, and sends nothing', async () => {
    const user = userEvent.setup()
    renderAt(page('module', 'nse'))

    await user.click(await screen.findByRole('button', { name: 'Try in chat' }))
    expect(await screen.findByText('Chat with What can you do with NSE India?')).toBeInTheDocument()
  })

  it('offers Try in chat only once a connector can answer', async () => {
    serve([customConnector()])
    renderAt(page('custom', 'acme'))

    expect(await screen.findByRole('button', { name: 'Try in chat' })).toBeDisabled()
    expect(screen.getByText('Switch it on first.')).toBeVisible()
    expect(screen.getByText('Custom connector · mcp.acme.example')).toBeInTheDocument()
    expect(screen.getByText('https://mcp.acme.example/mcp')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Copy' })).toBeInTheDocument()
  })

  it('removes a custom connector once the trader confirms, then goes back to the list', async () => {
    const user = userEvent.setup()
    serve([builtinConnector(), customConnector()])
    renderAt(page('custom', 'acme'))

    await heading('Acme research')
    await user.click(screen.getByRole('button', { name: 'More actions' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Remove' }))
    const confirm = await screen.findByRole('dialog', { name: 'Remove Acme research?' })
    await user.click(within(confirm).getByRole('button', { name: 'Remove' }))

    await waitFor(() => expect(api.deleteMcpConnector).toHaveBeenCalledWith('acme'))
    const added = await screen.findByRole('region', { name: 'Added' })
    expect(within(added).queryByRole('link', { name: /Acme research/ })).toBeNull()
  })
})

describe('the Permissions tab', () => {
  const notes = (overrides: Partial<McpConnector> = {}) =>
    customConnector({
      enabled: true,
      test_current: true,
      tools: [
        tool('search_notes', { group: 'read', permission: 'allow' }),
        tool('save_note', { permission: 'allow' }),
        tool('delete_note', { destructive_hint: true, permission: 'ask', own_permission: 'ask' }),
      ],
      ...overrides,
    })

  it('groups the tools by what they do, with a count, and marks one that deletes', async () => {
    serve([notes()])
    renderAt(page('custom', 'acme', 'permissions'))

    expect(await screen.findByRole('region', { name: 'Read-only tools (1)' })).toBeInTheDocument()
    const writes = screen.getByRole('region', { name: /^Write\/delete tools \(2\)/ })
    expect(writes).toHaveTextContent('Mixed')
    expect(within(writes).getByText('Deletes or overwrites')).toBeInTheDocument()
    expect(choice('Permission for save_note', 'Allow')).toBeChecked()
    expect(choice('Permission for delete_note', 'Ask first')).toBeChecked()
    expect(
      within(screen.getByRole('group', { name: 'Permission for every tool in Write/delete tools' }))
        .getAllByRole('radio')
        .filter((radio) => (radio as HTMLInputElement).checked)
    ).toEqual([])
  })

  it('sets one tool, and puts it back on the default', async () => {
    const user = userEvent.setup()
    serve([notes()])
    renderAt(page('custom', 'acme', 'permissions'))

    await screen.findByRole('region', { name: 'Read-only tools (1)' })
    await user.click(choice('Permission for search_notes', 'Blocked'))
    expect(api.patchMcpConnector).toHaveBeenCalledWith('acme', {
      permissions: { search_notes: 'block' },
    })
    await waitFor(() => expect(choice('Permission for search_notes', 'Blocked')).toBeChecked())

    const reads = screen.getByRole('region', { name: 'Read-only tools (1)' })
    await user.click(within(reads).getByRole('button', { name: 'Use default' }))
    expect(api.patchMcpConnector).toHaveBeenLastCalledWith('acme', {
      permissions: { search_notes: null },
    })
    await waitFor(() => expect(within(reads).getByText('Uses default')).toBeInTheDocument())
  })

  it('changes nothing when a tool on the default is set to what it already has', async () => {
    const user = userEvent.setup()
    serve([notes()])
    renderAt(page('custom', 'acme', 'permissions'))

    await screen.findByRole('region', { name: 'Read-only tools (1)' })
    await user.click(choice('Permission for save_note', 'Allow'))
    expect(api.patchMcpConnector).not.toHaveBeenCalled()
  })

  it('sets the default for every tool not set on its own', async () => {
    const user = userEvent.setup()
    serve([notes()])
    renderAt(page('custom', 'acme', 'permissions'))

    await screen.findByRole('region', { name: 'Read-only tools (1)' })
    expect(choice('Default permission for Acme research', 'Allow')).toBeChecked()
    await user.click(choice('Default permission for Acme research', 'Ask first'))
    expect(api.patchMcpConnector).toHaveBeenCalledWith('acme', { default_permission: 'ask' })
    await waitFor(() => expect(choice('Permission for save_note', 'Ask first')).toBeChecked())
    expect(choice('Permission for delete_note', 'Ask first')).toBeChecked()
  })

  it('never offers Allow on a locked tool, and Allow on its group skips it', async () => {
    const user = userEvent.setup()
    const lock = 'Its name says it places, modifies, cancels, exits or transfers something.'
    serve([
      notes({
        tools: [
          tool('save_note', { permission: 'ask' }),
          tool('transfer_notes', { permission: 'ask', locked: lock }),
        ],
      }),
    ])
    renderAt(page('custom', 'acme', 'permissions'))

    await screen.findByRole('region', { name: /^Write\/delete tools/ })
    expect(choice('Permission for transfer_notes', 'Allow')).toBeDisabled()
    expect(screen.getByText('Always asks first or stays blocked')).toBeInTheDocument()
    expect(screen.getByText('Allow skips the tools that always ask first.')).toBeInTheDocument()
    await user.click(choice('Permission for every tool in Write/delete tools', 'Allow'))
    expect(api.patchMcpConnector).toHaveBeenCalledWith('acme', {
      permissions: { save_note: 'allow' },
    })
  })

  it("locks a reviewed module's write tools, and hides a group with no tools", async () => {
    serve([builtinConnector(), moduleConnector({ enabled: true })])
    renderAt(page('module', 'exampledata', 'permissions'))

    await screen.findByRole('region', { name: 'Read-only tools (1)' })
    expect(choice('Permission for create_price_alert', 'Allow')).toBeDisabled()
    expect(choice('Permission for every tool in Write/delete tools', 'Allow')).toBeDisabled()
    expect(screen.getByText('Company fundamentals')).toBeInTheDocument()
  })

  it('has one section per server for a module with several', async () => {
    renderAt(page('module', 'nse', 'permissions'))

    expect(await screen.findByRole('region', { name: 'NSE bhavcopy' })).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'NSE cash market' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: /^Write\/delete tools/ })).toBeNull()
  })

  it('names the tools that read as trading actions, with no control for them', async () => {
    serve([notes({ unavailable_tools: [{ name: 'place_order', title: 'Place order' }] })])
    renderAt(page('custom', 'acme', 'permissions'))

    expect(await screen.findByText('Not available (1)')).toBeInTheDocument()
    expect(screen.getByText(NOT_AVAILABLE_SENTENCE)).toBeInTheDocument()
    expect(screen.getByText('place_order')).toBeInTheDocument()
    expect(screen.queryByRole('group', { name: /place_order|Place order/ })).toBeNull()
  })

  it('asks for a sign-in first, or a reconnect once one expired', async () => {
    serve([
      customConnector({
        key: 'fresh',
        title: 'Fresh',
        auth_method: 'oauth',
        headers: [],
        oauth: { state: 'needs_sign_in', ended_at: null },
      }),
      customConnector({
        auth_method: 'oauth',
        headers: [],
        oauth: { state: 'expired', ended_at: null },
      }),
    ])
    const first = renderAt(page('custom', 'fresh', 'permissions'))

    expect(
      await screen.findByText(
        "Sign in to load this connector's tools. Until then the agent cannot use it."
      )
    ).toBeVisible()
    expect(screen.queryByRole('group', { name: /^Default permission/ })).toBeNull()
    first.unmount()

    renderAt(page('custom', 'acme', 'permissions'))
    expect(
      await screen.findByText(
        'OpenAlgo lost access to Acme research. Reconnect to load its tools. Until then the agent cannot use it.'
      )
    ).toBeVisible()
    expect(screen.getAllByRole('button', { name: 'Reconnect' }).length).toBeGreaterThan(0)
  })
})

describe('signing in on the page', () => {
  const signsIn = (state: 'needs_sign_in' | 'expired' | 'signed_in') =>
    customConnector({ auth_method: 'oauth', headers: [], oauth: { state, ended_at: null } })

  it('signs in from the header, shows the wait on any tab, and tests once signed in', async () => {
    const user = userEvent.setup()
    serve([signsIn('needs_sign_in')])
    server.signsIn.add('acme')
    renderAt(page('custom', 'acme'))

    await heading('Acme research')
    expect(screen.getByText('Needs sign-in')).toBeInTheDocument()
    await user.click(within(screen.getByRole('banner')).getByRole('button', { name: 'Sign in' }))
    expect(api.startMcpSignIn).toHaveBeenCalledWith('acme')
    expect(window.open).toHaveBeenCalledWith(SIGN_IN_PAGE, '_blank', 'noopener,noreferrer')
    const fallback = await screen.findByRole('link', { name: 'open the sign-in page' })
    expect(fallback).toHaveAttribute('rel', 'noopener noreferrer')
    await openTab(user, 'Permissions')
    expect(screen.getByRole('link', { name: 'open the sign-in page' })).toBeInTheDocument()

    server.approveSignIn('acme', 'flow-1')
    expect(
      await screen.findByText('Connected to Acme research. It offers 2 tools.', {}, POLLED)
    ).toBeInTheDocument()
    expect(await screen.findByRole('region', { name: /^Read-only tools/ })).toBeInTheDocument()
  })

  it('marks an expired sign-in and offers Reconnect', async () => {
    serve([signsIn('expired')])
    renderAt(page('custom', 'acme'))

    await heading('Acme research')
    expect(screen.getByText('Sign-in expired')).toBeInTheDocument()
    expect(
      within(screen.getByRole('banner')).getByRole('button', { name: 'Reconnect' })
    ).toBeEnabled()
    expect(screen.getByText('OpenAlgo lost access. Reconnect to continue.')).toBeInTheDocument()
    expect(
      screen.getByText(
        'OpenAlgo lost access to Acme research: its sign-in stopped working. Reconnect to use it again.'
      )
    ).toBeInTheDocument()
  })

  it('says why a sign-in did not finish', async () => {
    const user = userEvent.setup()
    serve([signsIn('needs_sign_in')])
    renderAt(page('custom', 'acme'))

    await heading('Acme research')
    await user.click(within(screen.getByRole('banner')).getByRole('button', { name: 'Sign in' }))
    await screen.findByRole('button', { name: 'Cancel' })
    server.denySignIn('flow-1', 'Sign-in was not approved. Press Sign in to try again.')
    expect(
      await screen.findByText('Sign-in was not approved. Press Sign in to try again.', {}, POLLED)
    ).toBeInTheDocument()
    expect(api.testMcpConnector).not.toHaveBeenCalled()
  })

  it('cancels a sign-in still waiting', async () => {
    const user = userEvent.setup()
    serve([signsIn('needs_sign_in')])
    renderAt(page('custom', 'acme'))

    await heading('Acme research')
    const header = screen.getByRole('banner')
    await user.click(within(header).getByRole('button', { name: 'Sign in' }))
    await user.click(await screen.findByRole('button', { name: 'Cancel' }))
    expect(api.cancelMcpSignIn).toHaveBeenCalledWith('acme', 'flow-1')
    await waitFor(() =>
      expect(within(header).getByRole('button', { name: 'Sign in' })).toBeEnabled()
    )
    expect(screen.queryByRole('link', { name: 'open the sign-in page' })).toBeNull()
  })

  it('signs out from the menu, and then needs a sign-in again', async () => {
    const user = userEvent.setup()
    serve([signsIn('signed_in')])
    renderAt(page('custom', 'acme'))

    await heading('Acme research')
    await user.click(screen.getByRole('button', { name: 'More actions' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Sign out' }))
    expect(api.signOutMcpConnector).toHaveBeenCalledWith('acme')
    expect(
      await within(screen.getByRole('banner')).findByRole('button', { name: 'Sign in' })
    ).toBeInTheDocument()
  })
})

describe('the Configuration tab', () => {
  it('saves new details, which switch it off until a test passes', async () => {
    const user = userEvent.setup()
    serve([customConnector({ enabled: true, test_current: true, last_test_ok: true })])
    renderAt(page('custom', 'acme', 'configuration'))

    const name = await screen.findByLabelText('Name')
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled()
    await user.clear(name)
    await user.type(name, 'Acme notes')
    await user.type(screen.getByLabelText('Describe when to use it'), 'Research notes.')
    expect(
      screen.getByText('Saving switches it off until a test passes with the new settings.')
    ).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Save changes' }))

    await waitFor(() =>
      expect(api.updateMcpConnector).toHaveBeenCalledWith('acme', {
        title: 'Acme notes',
        url: 'https://mcp.acme.example/mcp',
        description: 'Research notes.',
        use_for: 'Research notes.',
        headers: { 'X-Api-Key': true },
      })
    )
    expect(
      await screen.findByText('Saved. Test the connection on the Overview tab, then switch it on.')
    ).toBeInTheDocument()
  })

  it('changes how it connects once the new way answers', async () => {
    const user = userEvent.setup()
    serve([customConnector()])
    renderAt(page('custom', 'acme', 'configuration'))

    expect(
      await screen.findByRole('heading', { name: 'How OpenAlgo connects to Acme research' })
    ).toBeInTheDocument()
    expect(screen.getByText('In use').closest('p')).toHaveTextContent('API key')
    const none = screen.getByText('No sign-in').closest('div.px-4') as HTMLElement
    await user.click(within(none).getByRole('button', { name: 'Use this' }))
    await user.click(within(none).getByRole('button', { name: 'Remove X-Api-Key' }))
    await user.click(within(none).getByRole('button', { name: 'Save' }))

    await waitFor(() =>
      expect(api.changeMcpSignIn).toHaveBeenCalledWith('acme', {
        auth_method: 'none',
        headers: {},
      })
    )
    await waitFor(() =>
      expect(screen.getByText('In use').closest('p')).toHaveTextContent('No sign-in')
    )
  })

  it('removes the API key once the trader confirms', async () => {
    const user = userEvent.setup()
    serve([customConnector()])
    renderAt(page('custom', 'acme', 'configuration'))

    await screen.findByRole('heading', { name: 'How OpenAlgo connects to Acme research' })
    await user.click(screen.getByRole('button', { name: 'Remove' }))
    const confirm = await screen.findByRole('dialog', { name: 'Remove the API key?' })
    await user.click(within(confirm).getByRole('button', { name: 'Remove' }))

    await waitFor(() =>
      expect(api.changeMcpSignIn).toHaveBeenCalledWith('acme', {
        auth_method: 'none',
        headers: {},
      })
    )
  })

  it('keeps the current way when the new one is refused, and says why', async () => {
    const user = userEvent.setup()
    serve([customConnector()])
    server.testOk = false
    renderAt(page('custom', 'acme', 'configuration'))

    await screen.findByRole('heading', { name: 'How OpenAlgo connects to Acme research' })
    const none = screen.getByText('No sign-in').closest('div.px-4') as HTMLElement
    await user.click(within(none).getByRole('button', { name: 'Use this' }))
    await user.click(within(none).getByRole('button', { name: 'Save' }))

    expect(await screen.findByText('Acme research refused the connection.')).toBeInTheDocument()
    expect(screen.getByText('In use').closest('p')).toHaveTextContent('API key')
  })

  it('signs out of a browser sign-in from its switch, once the trader confirms', async () => {
    const user = userEvent.setup()
    serve([
      customConnector({
        auth_method: 'oauth',
        headers: [],
        oauth: { state: 'signed_in', ended_at: null },
      }),
    ])
    renderAt(page('custom', 'acme', 'configuration'))

    const toggle = await screen.findByRole('switch', { name: 'Browser sign-in' })
    expect(toggle).toBeChecked()
    expect(screen.getByText('Signed in.')).toBeInTheDocument()
    await user.click(toggle)
    const confirm = await screen.findByRole('dialog', { name: 'Sign out of Acme research?' })
    await user.click(within(confirm).getByRole('button', { name: 'Sign out' }))

    await waitFor(() => expect(api.signOutMcpConnector).toHaveBeenCalledWith('acme'))
  })

  it('sets up Auto-connect with a client ID and secret, never showing the secret', async () => {
    const user = userEvent.setup()
    const secret = 'machine-secret-41c9a0'
    serve([customConnector()])
    renderAt(page('custom', 'acme', 'configuration'))

    await screen.findByRole('heading', { name: 'How OpenAlgo connects to Acme research' })
    const auto = screen.getByText('Auto-connect').closest('div.px-4') as HTMLElement
    expect(
      within(auto).getByText(
        'OpenAlgo gets its own access with a client ID and secret you created at the service. No one signs in.'
      )
    ).toBeInTheDocument()
    await user.click(within(auto).getByRole('button', { name: 'Set up' }))
    await user.click(within(auto).getByRole('button', { name: 'Save' }))
    expect(
      within(auto).getByText('Enter the client ID and secret you created at the service.')
    ).toBeInTheDocument()
    expect(api.changeMcpSignIn).not.toHaveBeenCalled()

    await user.type(within(auto).getByLabelText('Client ID'), 'desk-machine')
    await user.type(within(auto).getByLabelText('Client secret'), secret)
    expect(document.body.innerHTML).not.toContain(secret)
    await user.click(within(auto).getByRole('button', { name: 'Save' }))
    expect(await within(auto).findByText(/Remove the X-Api-Key header/)).toBeInTheDocument()
    expect(screen.getByText('In use').closest('p')).toHaveTextContent('API key')

    await user.click(within(auto).getByRole('button', { name: 'Remove X-Api-Key' }))
    await user.click(within(auto).getByRole('button', { name: 'Save' }))

    await waitFor(() =>
      expect(api.changeMcpSignIn).toHaveBeenLastCalledWith('acme', {
        auth_method: 'auto',
        headers: {},
        client: { id: 'desk-machine', secret },
      })
    )
    await waitFor(() =>
      expect(screen.getByText('In use').closest('p')).toHaveTextContent('Auto-connect')
    )
    expect(screen.getByText('Connected with its own client ID.')).toBeInTheDocument()
    expect(document.body.innerHTML).not.toContain(secret)
    expect(storedText()).not.toContain(secret)
  })

  it('sends the extra headers of Auto-connect as the trader edited them', async () => {
    const user = userEvent.setup()
    const secret = 'machine-secret-58d2e1'
    serve([
      customConnector({
        auth_method: 'auto',
        headers: [{ name: 'X-Workspace', set: true, fingerprint: null }],
        oauth: { state: 'signed_in', ended_at: null },
      }),
    ])
    renderAt(page('custom', 'acme', 'configuration'))

    await screen.findByRole('heading', { name: 'How OpenAlgo connects to Acme research' })
    const auto = screen.getByText('In use').closest('div.px-4') as HTMLElement
    await user.click(within(auto).getByRole('button', { name: 'Replace client' }))
    await user.click(within(auto).getByRole('button', { name: 'Remove X-Workspace' }))
    await user.click(within(auto).getByRole('button', { name: 'Add header' }))
    await user.type(within(auto).getByLabelText('Header name'), 'X-Desk')
    await user.type(within(auto).getByLabelText('Value for X-Desk'), 'blue-desk')
    await user.type(within(auto).getByLabelText('Client ID'), 'desk-machine-2')
    await user.type(within(auto).getByLabelText('Client secret'), secret)
    await user.click(within(auto).getByRole('button', { name: 'Save' }))

    await waitFor(() =>
      expect(api.changeMcpSignIn).toHaveBeenCalledWith('acme', {
        auth_method: 'auto',
        headers: { 'X-Desk': 'blue-desk' },
        client: { id: 'desk-machine-2', secret },
      })
    )
    expect(await screen.findByText('Connected with its own client ID.')).toBeInTheDocument()
    expect(document.body.innerHTML).not.toContain('blue-desk')
    expect(document.body.innerHTML).not.toContain(secret)
  })

  it('reconnects Auto-connect at once, opening no sign-in page', async () => {
    const user = userEvent.setup()
    serve([
      customConnector({
        auth_method: 'auto',
        headers: [],
        oauth: { state: 'expired', ended_at: '2026-12-08T10:00:00+00:00' },
      }),
    ])
    renderAt(page('custom', 'acme', 'configuration'))

    await screen.findByRole('heading', { name: 'How OpenAlgo connects to Acme research' })
    expect(
      screen.getByText('OpenAlgo lost access. Reconnect to get new access with the saved client.')
    ).toBeInTheDocument()
    const auto = screen.getByText('In use').closest('div.px-4') as HTMLElement
    expect(auto).toHaveTextContent('Auto-connect')
    await user.click(within(auto).getByRole('button', { name: 'Reconnect' }))

    await waitFor(() => expect(api.startMcpSignIn).toHaveBeenCalledWith('acme'))
    expect(await screen.findByText('Connected with its own client ID.')).toBeInTheDocument()
    expect(window.open).not.toHaveBeenCalled()
  })

  it('replaces the OAuth client of a connector that signs in, never showing the secret', async () => {
    const user = userEvent.setup()
    const secret = 'rotated-secret-7d21c4'
    serve([
      customConnector({
        auth_method: 'oauth',
        headers: [],
        oauth: { state: 'signed_in', ended_at: null },
      }),
    ])
    renderAt(page('custom', 'acme', 'configuration'))

    expect(await screen.findByRole('switch', { name: 'Browser sign-in' })).toBeChecked()
    const browserSignIn = screen.getByText('In use').closest('div.px-4') as HTMLElement
    await user.click(within(browserSignIn).getByRole('button', { name: 'Replace client' }))
    await user.click(within(browserSignIn).getByRole('button', { name: 'Save' }))
    expect(
      within(browserSignIn).getByText("Enter your OAuth client's ID, as the service shows it.")
    ).toBeInTheDocument()
    expect(api.changeMcpSignIn).not.toHaveBeenCalled()

    await user.type(within(browserSignIn).getByLabelText('Client ID'), 'desk-client-2')
    await user.type(within(browserSignIn).getByLabelText('Client secret (if it has one)'), secret)
    expect(document.body.innerHTML).not.toContain(secret)
    await user.click(within(browserSignIn).getByRole('button', { name: 'Save' }))

    await waitFor(() =>
      expect(api.changeMcpSignIn).toHaveBeenCalledWith('acme', {
        auth_method: 'oauth',
        headers: {},
        client: { id: 'desk-client-2', secret },
      })
    )
    expect(await screen.findByText('Sign-in required.')).toBeInTheDocument()
    expect(screen.getByRole('switch', { name: 'Browser sign-in' })).not.toBeChecked()
    expect(document.body.innerHTML).not.toContain(secret)
    expect(storedText()).not.toContain(secret)
  })

  it('sends the extra headers of a Browser sign-in as the trader edited them', async () => {
    const user = userEvent.setup()
    serve([
      customConnector({
        auth_method: 'oauth',
        headers: [{ name: 'X-Workspace', set: true, fingerprint: null }],
        oauth: { state: 'signed_in', ended_at: null },
      }),
    ])
    renderAt(page('custom', 'acme', 'configuration'))

    await screen.findByRole('switch', { name: 'Browser sign-in' })
    const browserSignIn = screen.getByText('In use').closest('div.px-4') as HTMLElement
    await user.click(within(browserSignIn).getByRole('button', { name: 'Replace client' }))
    await user.click(within(browserSignIn).getByRole('button', { name: 'Remove X-Workspace' }))
    await user.click(within(browserSignIn).getByRole('button', { name: 'Add header' }))
    await user.type(within(browserSignIn).getByLabelText('Header name'), 'X-Desk')
    await user.type(within(browserSignIn).getByLabelText('Value for X-Desk'), 'blue-desk')
    await user.type(within(browserSignIn).getByLabelText('Client ID'), 'desk-client-2')
    await user.click(within(browserSignIn).getByRole('button', { name: 'Save' }))

    await waitFor(() =>
      expect(api.changeMcpSignIn).toHaveBeenCalledWith('acme', {
        auth_method: 'oauth',
        headers: { 'X-Desk': 'blue-desk' },
        client: { id: 'desk-client-2' },
      })
    )
    expect(await screen.findByText('Sign-in required.')).toBeInTheDocument()
    expect(document.body.innerHTML).not.toContain('blue-desk')
  })

  it('asks for the key header to go before it switches to a Browser sign-in', async () => {
    const user = userEvent.setup()
    serve([customConnector()])
    renderAt(page('custom', 'acme', 'configuration'))

    await screen.findByRole('heading', { name: 'How OpenAlgo connects to Acme research' })
    const browserSignIn = screen.getByText('Browser sign-in').closest('div.px-4') as HTMLElement
    await user.click(within(browserSignIn).getByRole('button', { name: 'Use this' }))
    await user.click(within(browserSignIn).getByRole('button', { name: 'Save' }))

    expect(
      await within(browserSignIn).findByText(/Remove the X-Api-Key header/)
    ).toBeInTheDocument()
    expect(screen.getByText('In use').closest('p')).toHaveTextContent('API key')

    await user.click(within(browserSignIn).getByRole('button', { name: 'Remove X-Api-Key' }))
    await user.click(within(browserSignIn).getByRole('button', { name: 'Save' }))
    await waitFor(() =>
      expect(api.changeMcpSignIn).toHaveBeenLastCalledWith('acme', {
        auth_method: 'oauth',
        headers: {},
      })
    )
    expect(await screen.findByText('Sign-in required.')).toBeInTheDocument()
  })

  it('keeps the details in step with a new way of connecting, and what the trader typed', async () => {
    const user = userEvent.setup()
    serve([customConnector()])
    renderAt(page('custom', 'acme', 'configuration'))

    const name = await screen.findByLabelText('Name')
    await user.clear(name)
    await user.type(name, 'Acme notes')
    const none = screen.getByText('No sign-in').closest('div.px-4') as HTMLElement
    await user.click(within(none).getByRole('button', { name: 'Use this' }))
    await user.click(within(none).getByRole('button', { name: 'Remove X-Api-Key' }))
    await user.click(within(none).getByRole('button', { name: 'Save' }))
    await waitFor(() =>
      expect(screen.getByText('In use').closest('p')).toHaveTextContent('No sign-in')
    )

    expect(screen.getByLabelText('Name')).toHaveValue('Acme notes')
    expect(screen.queryByRole('button', { name: 'Remove X-Api-Key' })).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Save changes' }))

    await waitFor(() =>
      expect(api.updateMcpConnector).toHaveBeenCalledWith('acme', {
        title: 'Acme notes',
        url: 'https://mcp.acme.example/mcp',
        description: 'Research notes.',
        use_for: '',
        headers: {},
      })
    )
    expect(
      await screen.findByText('Saved. Test the connection on the Overview tab, then switch it on.')
    ).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it("saves a module's key once and never shows it again", async () => {
    const user = userEvent.setup()
    serve([builtinConnector(), moduleConnector()])
    renderAt(page('module', 'exampledata', 'configuration'))

    const key = await screen.findByLabelText(/Example Data API key/)
    await user.type(key, SECRET)
    expect(document.body.innerHTML).not.toContain(SECRET)
    await user.click(screen.getByRole('button', { name: 'Save' }))

    await waitFor(() =>
      expect(api.patchMcpConnector).toHaveBeenCalledWith('exampledata_eod', {
        header_value: SECRET,
      })
    )
    expect(await screen.findByRole('button', { name: 'Replace' })).toBeInTheDocument()
    expect(key).toHaveValue('')
    expect(document.body.innerHTML).not.toContain(SECRET)
    expect(storedText()).not.toContain(SECRET)
  })

  it('has nothing to set up for a module that needs no key', async () => {
    renderAt(page('module', 'nse', 'configuration'))

    expect(await screen.findByText(/Nothing to set up/)).toBeInTheDocument()
  })
})

describe('what the connector code may touch', () => {
  it.each([
    'api/agentMcp.ts',
    'components/agent/config/McpPanel.tsx',
    'components/agent/config/McpConnectorCard.tsx',
    'components/agent/config/McpConnectorPage.tsx',
    'components/agent/config/McpConnectorDialog.tsx',
    'components/agent/config/McpConfiguration.tsx',
    'components/agent/config/McpOverview.tsx',
    'components/agent/config/McpPermissions.tsx',
    'components/agent/config/McpSignIn.tsx',
    'components/agent/config/McpSignInMethod.tsx',
    'components/agent/config/mcpSignInTold.ts',
    'components/agent/config/mcpConnectors.ts',
    'components/agent/config/McpHeaderRows.tsx',
    'components/agent/config/mcpHeaders.ts',
    'components/agent/config/mcpPaste.ts',
    'components/agent/config/ConnectorLogo.tsx',
    'components/agent/viz/ConnectorSignInCard.tsx',
    'components/agent/McpActionRequest.tsx',
  ])('%s never touches browser storage or the console', (file) => {
    const source = readFileSync(join(process.cwd(), 'src', file), 'utf8')
    expect(source).not.toMatch(/\b(?:localStorage|sessionStorage|indexedDB|document\.cookie)\b/)
    expect(source).not.toMatch(/\bconsole\./)
  })
})
