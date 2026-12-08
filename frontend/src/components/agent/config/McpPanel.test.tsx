import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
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
  TESTED_TOOLS,
} from '@/test/mcpFixtures'
import { fireEvent, render, screen, userEvent, waitFor, within } from '@/test/test-utils'
import { McpPanel } from './McpPanel'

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

function serve(rows = [builtinConnector(), nseCashMarket()]) {
  server = new FakeMcpServer(rows)
  wireMcpApi(api, server)
}

function renderPanel() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <McpPanel />
    </QueryClientProvider>
  )
}

/** The connector's row with its details open. */
async function row(name: string) {
  const region = await screen.findByRole('region', { name })
  const manage = within(region).queryByRole('button', { name: 'Manage' })
  if (manage?.getAttribute('aria-expanded') === 'false') fireEvent.click(manage)
  return region
}

const SECRET = 'sk-live-SECRET-value-9f8e7d'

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
  window.localStorage.clear()
  window.sessionStorage.clear()
})

describe('built-in connectors', () => {
  it('lists the two NSE connectors as built in and on, with their status and no Edit or Delete', async () => {
    renderPanel()

    for (const title of ['NSE bhavcopy', 'NSE cash market']) {
      const nse = await row(title)
      expect(within(nse).getByText(/^Built in · On · \d+ tools?$/)).toBeInTheDocument()
      expect(within(nse).getByRole('switch', { name: `Use ${title}` })).toBeChecked()
      expect(within(nse).getByText(NSE_DISCLAIMER)).toBeInTheDocument()
      expect(within(nse).queryByRole('button', { name: 'Edit' })).toBeNull()
      expect(within(nse).queryByRole('button', { name: 'Delete' })).toBeNull()
    }
  })

  it('lists their pinned tools as read only', async () => {
    renderPanel()

    const nse = await row('NSE bhavcopy')
    expect(within(nse).getByText('3 tools, all read only')).toBeInTheDocument()
    expect(within(nse).getByText('get_52_week_high_low')).toBeInTheDocument()
    expect(within(nse).queryByRole('checkbox')).toBeNull()
  })

  it('says a built-in is unavailable, and why', async () => {
    serve([
      builtinConnector({
        status: 'unavailable',
        status_message: 'NSE bhavcopy is not answering. The agent carries on without it.',
      }),
    ])
    renderPanel()

    const nse = await row('NSE bhavcopy')
    expect(within(nse).getByText('Built in · Not answering')).toBeInTheDocument()
    expect(
      within(nse).getByText('NSE bhavcopy is not answering. The agent carries on without it.')
    ).toBeInTheDocument()
  })

  it('switches a built-in off', async () => {
    const user = userEvent.setup()
    renderPanel()

    const nse = await row('NSE bhavcopy')
    await user.click(within(nse).getByRole('switch', { name: 'Use NSE bhavcopy' }))

    expect(api.patchMcpConnector).toHaveBeenCalledWith('nse_bhavcopy', { enabled: false })
    await waitFor(() =>
      expect(within(nse).getByRole('switch', { name: 'Use NSE bhavcopy' })).not.toBeChecked()
    )
    expect(within(nse).getByText('Built in · Off')).toBeInTheDocument()
  })
})

describe('the global switch', () => {
  it('turns connectors off for the next message', async () => {
    const user = userEvent.setup()
    renderPanel()

    const toggle = await screen.findByRole('switch', { name: 'Let the agent use connectors' })
    await waitFor(() => expect(toggle).toBeChecked())
    await user.click(toggle)

    expect(settingsApi.updateSettings).toHaveBeenCalledWith({ mcp_enabled: false })
    expect(
      await screen.findByText('Off · The agent answers from your broker alone')
    ).toBeInTheDocument()
  })
})

describe('custom connectors', () => {
  it('shows the empty state with Add when none are added', async () => {
    renderPanel()

    expect(await screen.findByRole('button', { name: 'Add connector' })).toBeEnabled()
    expect(screen.getByText(/a claude mcp add line/)).toBeInTheDocument()
    expect(screen.queryByText(/^Added by you/)).toBeNull()
  })

  it('offers Add no more once the limit is reached', async () => {
    serve([builtinConnector()])
    server.rows.push(customConnector({ key: 'a1', title: 'One' }))
    api.getMcpConnectors.mockImplementation(async () => ({ ...server.listing(), max_custom: 1 }))
    renderPanel()

    expect(await screen.findByRole('button', { name: 'Add connector' })).toBeDisabled()
    expect(screen.getByText(/the most OpenAlgo keeps/)).toBeInTheDocument()
  })

  it('has Edit, Delete and Test, and cannot be switched on before a passing test', async () => {
    serve([builtinConnector(), customConnector()])
    renderPanel()

    const acme = await row('Acme research')
    expect(within(acme).getByText('Added by you · Off')).toBeInTheDocument()
    expect(within(acme).getByRole('button', { name: 'Edit' })).toBeInTheDocument()
    expect(within(acme).getByRole('button', { name: 'Delete' })).toBeInTheDocument()
    expect(within(acme).getByRole('button', { name: 'Test' })).toBeInTheDocument()
    expect(within(acme).getByRole('switch', { name: 'Use Acme research' })).toBeDisabled()
    expect(within(acme).getByText(/Saved off until tested/)).toBeInTheDocument()
    expect(within(acme).queryByRole('checkbox')).toBeNull()
  })

  it('after a passing test, can be switched on, with every tool unticked', async () => {
    const user = userEvent.setup()
    serve([builtinConnector(), customConnector()])
    renderPanel()

    const acme = await row('Acme research')
    await user.click(within(acme).getByRole('button', { name: 'Test' }))

    expect(api.testMcpConnector).toHaveBeenCalledWith('acme')
    expect(await within(acme).findByText(/Connected to Acme research/)).toBeInTheDocument()
    await waitFor(() =>
      expect(within(acme).getByRole('switch', { name: 'Use Acme research' })).toBeEnabled()
    )
    const boxes = within(acme).getAllByRole('checkbox')
    expect(boxes).toHaveLength(TESTED_TOOLS.length)
    for (const box of boxes) expect(box).not.toBeChecked()
    expect(
      within(acme).getByText(/trusts this server with whatever the model writes/)
    ).toBeInTheDocument()
    expect(within(acme).getByText(/The server says it only reads/)).toBeInTheDocument()

    await user.click(within(acme).getByRole('checkbox', { name: 'search_notes' }))
    expect(api.patchMcpConnector).toHaveBeenCalledWith('acme', { trusted_tools: ['search_notes'] })
    await waitFor(() =>
      expect(within(acme).getByRole('checkbox', { name: 'search_notes' })).toBeChecked()
    )
    expect(within(acme).getByRole('checkbox', { name: 'save_note' })).not.toBeChecked()

    await user.click(within(acme).getByRole('switch', { name: 'Use Acme research' }))
    expect(api.patchMcpConnector).toHaveBeenCalledWith('acme', { enabled: true })
    await waitFor(() =>
      expect(within(acme).getByRole('switch', { name: 'Use Acme research' })).toBeChecked()
    )
  })

  it('stays off after a failing test, and says why', async () => {
    const user = userEvent.setup()
    serve([customConnector()])
    server.testOk = false
    renderPanel()

    const acme = await row('Acme research')
    await user.click(within(acme).getByRole('button', { name: 'Test' }))

    expect(await within(acme).findAllByText('Acme research did not answer.')).not.toHaveLength(0)
    expect(within(acme).getByText(/It stays off until a test passes/)).toBeInTheDocument()
    expect(within(acme).getByRole('switch', { name: 'Use Acme research' })).toBeDisabled()
    expect(within(acme).queryByRole('checkbox')).toBeNull()
  })

  it('an address edit clears the passing test, so the switch is disabled again', async () => {
    const user = userEvent.setup()
    serve([customConnector({ test_current: true, last_test_ok: true, tools: TESTED_TOOLS })])
    renderPanel()

    const acme = await row('Acme research')
    expect(within(acme).getByRole('switch', { name: 'Use Acme research' })).toBeEnabled()

    await user.click(within(acme).getByRole('button', { name: 'Edit' }))
    const dialog = await screen.findByRole('dialog')
    const address = within(dialog).getByLabelText('Server address')
    await user.clear(address)
    await user.type(address, 'https://mcp.acme.example/v2/mcp')
    await user.click(within(dialog).getByRole('button', { name: 'Save changes' }))

    await waitFor(() => expect(api.updateMcpConnector).toHaveBeenCalled())
    expect(api.updateMcpConnector).toHaveBeenCalledWith('acme', {
      title: 'Acme research',
      url: 'https://mcp.acme.example/v2/mcp',
      description: 'Research notes.',
      use_for: '',
      headers: { 'X-Api-Key': true },
    })
    await user.click(within(dialog).getByRole('button', { name: 'Done' }))

    await waitFor(() =>
      expect(within(acme).getByRole('switch', { name: 'Use Acme research' })).toBeDisabled()
    )
    expect(within(acme).queryByRole('checkbox')).toBeNull()
  })

  it('a header edit clears the passing test too', async () => {
    const user = userEvent.setup()
    serve([customConnector({ test_current: true, last_test_ok: true, tools: TESTED_TOOLS })])
    renderPanel()

    const acme = await row('Acme research')
    await user.click(within(acme).getByRole('button', { name: 'Edit' }))
    const dialog = await screen.findByRole('dialog')
    await user.type(within(dialog).getByLabelText('New value for X-Api-Key'), SECRET)
    await user.click(within(dialog).getByRole('button', { name: 'Save changes' }))

    await waitFor(() =>
      expect(api.updateMcpConnector).toHaveBeenCalledWith(
        'acme',
        expect.objectContaining({ headers: { 'X-Api-Key': SECRET } })
      )
    )
    await user.click(within(dialog).getByRole('button', { name: 'Done' }))
    await waitFor(() =>
      expect(within(acme).getByRole('switch', { name: 'Use Acme research' })).toBeDisabled()
    )
    expect(document.body.innerHTML).not.toContain(SECRET)
  })

  it('deletes a connector after the trader confirms', async () => {
    const user = userEvent.setup()
    serve([builtinConnector(), customConnector()])
    renderPanel()

    const acme = await row('Acme research')
    await user.click(within(acme).getByRole('button', { name: 'Delete' }))
    const confirm = await screen.findByRole('dialog')
    expect(within(confirm).getByText(/header values saved for it are deleted/)).toBeInTheDocument()
    await user.click(within(confirm).getByRole('button', { name: 'Delete' }))

    expect(api.deleteMcpConnector).toHaveBeenCalledWith('acme')
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Acme research' })).toBeNull())
    expect(screen.queryByText(/^Added by you/)).toBeNull()
  })

  it('adds a pasted connector with its header value kept out of the page and out of storage', async () => {
    const user = userEvent.setup()
    renderPanel()

    await user.click(await screen.findByRole('button', { name: 'Add connector' }))
    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByLabelText('Paste a connector'))
    await user.paste(
      `claude mcp add --transport http broker-notes https://mcp.notes.example/mcp --header "X-Api-Key: ${SECRET}"`
    )
    expect(document.body.innerHTML).not.toContain(SECRET)
    await user.click(within(dialog).getByRole('button', { name: 'Fill in' }))

    expect(within(dialog).getByLabelText('Name')).toHaveValue('broker-notes')
    expect(within(dialog).getByLabelText('Server address')).toHaveValue(
      'https://mcp.notes.example/mcp'
    )
    expect(within(dialog).getByText(/The agent calls it/)).toHaveTextContent('broker_notes')
    expect(within(dialog).getByLabelText('Value for X-Api-Key')).toHaveValue(SECRET)
    expect(within(dialog).getByLabelText('Paste a connector')).toHaveValue('')
    expect(document.body.innerHTML).not.toContain(SECRET)

    await user.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() =>
      expect(api.createMcpConnector).toHaveBeenCalledWith({
        key: 'broker_notes',
        title: 'broker-notes',
        url: 'https://mcp.notes.example/mcp',
        description: '',
        use_for: '',
        headers: { 'X-Api-Key': SECRET },
      })
    )
    expect(await within(dialog).findByText('Saved off until tested.')).toBeInTheDocument()
    expect(within(dialog).getByText(/Value saved/)).toBeInTheDocument()
    expect(within(dialog).getByLabelText('New value for X-Api-Key')).toHaveValue('')
    expect(document.body.innerHTML).not.toContain(SECRET)
    expect(storedText()).not.toContain(SECRET)

    await user.click(within(dialog).getByRole('button', { name: 'Done' }))
    const added = await row('broker-notes')
    expect(within(added).getByRole('switch', { name: 'Use broker-notes' })).toBeDisabled()
    expect(within(added).getByText(/Sends X-Api-Key/)).toBeInTheDocument()
    expect(document.body.innerHTML).not.toContain(SECRET)
  })
})

describe('signing in to a connector', () => {
  const POLLED = { timeout: 5000 }
  const ASKS = 'Acme research asks you to sign in. Press Sign in to continue.'
  const signsIn = () => customConnector({ headers: [], oauth: { state: 'none' } })

  function opened() {
    return vi.spyOn(window, 'open').mockImplementation(() => null)
  }

  it('shows nothing about signing in for a server that needs none', async () => {
    const user = userEvent.setup()
    serve([signsIn()])
    renderPanel()

    const acme = await row('Acme research')
    await user.click(within(acme).getByRole('button', { name: 'Test' }))
    expect(await within(acme).findByText(/Connected to Acme research/)).toBeInTheDocument()
    expect(within(acme).queryByRole('button', { name: 'Sign in' })).toBeNull()
    expect(within(acme).queryByRole('button', { name: 'Sign out' })).toBeNull()
    expect(within(acme).queryByText(/sign-in/i)).toBeNull()
    expect(api.startMcpSignIn).not.toHaveBeenCalled()
  })

  it('never offers a sign-in to a connector that sends its own key', async () => {
    const user = userEvent.setup()
    serve([customConnector()])
    server.signsIn.add('acme')
    renderPanel()

    const acme = await row('Acme research')
    await user.click(within(acme).getByRole('button', { name: 'Test' }))
    expect(await within(acme).findByText(/Connected to Acme research/)).toBeInTheDocument()
    expect(within(acme).queryByRole('button', { name: 'Sign in' })).toBeNull()
  })

  it('asks for a sign-in after the test, opens the sign-in page, and lists the tools once signed in', async () => {
    const user = userEvent.setup()
    const open = opened()
    serve([signsIn()])
    server.signsIn.add('acme')
    renderPanel()

    const acme = await row('Acme research')
    await user.click(within(acme).getByRole('button', { name: 'Test' }))
    expect(await within(acme).findByText(ASKS)).toBeInTheDocument()
    expect(await within(acme).findByText('Added by you · Off · Needs sign-in')).toBeInTheDocument()

    await user.click(within(acme).getByRole('button', { name: 'Sign in' }))
    expect(api.startMcpSignIn).toHaveBeenCalledWith('acme')
    expect(open).toHaveBeenCalledWith(SIGN_IN_PAGE, '_blank', 'noopener,noreferrer')
    const fallback = await within(acme).findByRole('link', { name: 'open the sign-in page' })
    expect(fallback).toHaveAttribute('href', SIGN_IN_PAGE)
    expect(fallback).toHaveAttribute('rel', 'noopener noreferrer')

    server.approveSignIn('acme', 'flow-1')
    expect(
      await within(acme).findByText('Connected to Acme research. It offers 2 tools.', {}, POLLED)
    ).toBeInTheDocument()
    expect(api.testMcpConnector).toHaveBeenCalledTimes(2)
    expect(within(acme).getByRole('button', { name: 'Sign out' })).toBeInTheDocument()
    expect(within(acme).getByText(/^Signed in\./)).toBeInTheDocument()
    expect(within(acme).getByRole('switch', { name: 'Use Acme research' })).toBeEnabled()
    open.mockRestore()
  })

  it('signs out, and then needs a sign-in again', async () => {
    const user = userEvent.setup()
    serve([customConnector({ headers: [], oauth: { state: 'signed_in' } })])
    renderPanel()

    const acme = await row('Acme research')
    await user.click(within(acme).getByRole('button', { name: 'Sign out' }))
    expect(api.signOutMcpConnector).toHaveBeenCalledWith('acme')
    expect(await within(acme).findByRole('button', { name: 'Sign in' })).toBeInTheDocument()
    expect(within(acme).getByText('Added by you · Off · Needs sign-in')).toBeInTheDocument()
  })

  it('offers Sign in again when a test finds the server refuses the signed-in token', async () => {
    const user = userEvent.setup()
    serve([customConnector({ headers: [], oauth: { state: 'signed_in' } })])
    server.refusesSignIn.add('acme')
    renderPanel()

    const acme = await row('Acme research')
    expect(within(acme).getByRole('button', { name: 'Sign out' })).toBeInTheDocument()
    await user.click(within(acme).getByRole('button', { name: 'Test' }))
    expect(await within(acme).findByText(ASKS)).toBeInTheDocument()
    expect(await within(acme).findByRole('button', { name: 'Sign in' })).toBeInTheDocument()
    expect(within(acme).queryByRole('button', { name: 'Sign out' })).toBeNull()
    expect(within(acme).getByText('Added by you · Off · Needs sign-in')).toBeInTheDocument()
  })

  it('cancels a sign-in still waiting', async () => {
    const user = userEvent.setup()
    const open = opened()
    serve([customConnector({ headers: [], oauth: { state: 'needs_sign_in' } })])
    renderPanel()

    const acme = await row('Acme research')
    await user.click(within(acme).getByRole('button', { name: 'Sign in' }))
    await user.click(await within(acme).findByRole('button', { name: 'Cancel' }))
    expect(api.cancelMcpSignIn).toHaveBeenCalledWith('acme', 'flow-1')
    expect(await within(acme).findByRole('button', { name: 'Sign in' })).toBeInTheDocument()
    expect(within(acme).queryByRole('link', { name: 'open the sign-in page' })).toBeNull()
    open.mockRestore()
  })

  it('says why a sign-in did not finish', async () => {
    const user = userEvent.setup()
    const open = opened()
    serve([customConnector({ headers: [], oauth: { state: 'needs_sign_in' } })])
    renderPanel()

    const acme = await row('Acme research')
    await user.click(within(acme).getByRole('button', { name: 'Sign in' }))
    await within(acme).findByRole('button', { name: 'Cancel' })
    server.denySignIn('flow-1', 'Sign-in was not approved. Press Sign in to try again.')
    expect(
      await within(acme).findByText(
        'Sign-in was not approved. Press Sign in to try again.',
        {},
        POLLED
      )
    ).toBeInTheDocument()
    expect(within(acme).getByRole('button', { name: 'Sign in' })).toBeInTheDocument()
    expect(api.testMcpConnector).not.toHaveBeenCalled()
    open.mockRestore()
  })

  it("shows the server's refusal to start, and opens nothing", async () => {
    const user = userEvent.setup()
    const open = opened()
    serve([customConnector({ headers: [], oauth: { state: 'needs_sign_in' } })])
    api.startMcpSignIn.mockRejectedValue({
      response: {
        status: 409,
        data: { status: 'error', message: 'This server only signs in apps registered with it.' },
      },
    })
    renderPanel()

    const acme = await row('Acme research')
    await user.click(within(acme).getByRole('button', { name: 'Sign in' }))
    expect(
      await within(acme).findByText('This server only signs in apps registered with it.')
    ).toBeInTheDocument()
    expect(open).not.toHaveBeenCalled()
    open.mockRestore()
  })

  it('opens nothing when no sign-in page came back, and ends that sign-in', async () => {
    const user = userEvent.setup()
    const open = opened()
    serve([customConnector({ headers: [], oauth: { state: 'needs_sign_in' } })])
    api.startMcpSignIn.mockResolvedValue({
      flow_id: 'flow-9',
      state: 'waiting',
      authorization_url: null,
      expires_at: '',
      message: null,
    })
    api.cancelMcpSignIn.mockResolvedValue({})
    renderPanel()

    const acme = await row('Acme research')
    await user.click(within(acme).getByRole('button', { name: 'Sign in' }))
    expect(await within(acme).findByText(/did not get a sign-in page back/)).toBeInTheDocument()
    expect(open).not.toHaveBeenCalled()
    expect(api.cancelMcpSignIn).toHaveBeenCalledWith('acme', 'flow-9')
    open.mockRestore()
  })
})

describe('module connectors', () => {
  it('shows the vendor, its own logo and notice, and the disclaimer', async () => {
    serve([builtinConnector(), moduleConnector()])
    renderPanel()

    const example = await row('Example Data end-of-day')
    expect(within(example).getByText(/^From a vendor · /)).toBeInTheDocument()
    expect(within(example).getByText('From Example Data Ltd')).toBeInTheDocument()
    expect(within(example).getByRole('img', { name: 'Example Data end-of-day' })).toHaveAttribute(
      'src',
      '/agent/api/mcp/connectors/exampledata/logo'
    )
    expect(within(example).getByText(/trademark of Example Data Ltd/)).toBeInTheDocument()
    expect(within(example).getByText(/delayed by up to 15 minutes/)).toBeInTheDocument()
    expect(within(example).queryByRole('button', { name: 'Edit' })).toBeNull()
    expect(within(example).queryByRole('button', { name: 'Delete' })).toBeNull()
    expect(within(example).getByText('2 tools, 1 of them ask you first')).toBeInTheDocument()
  })

  it('asks for its key before it can be switched on, and never shows the key', async () => {
    const user = userEvent.setup()
    serve([moduleConnector()])
    renderPanel()

    const example = await row('Example Data end-of-day')
    const toggle = within(example).getByRole('switch', { name: 'Use Example Data end-of-day' })
    expect(toggle).toBeDisabled()
    expect(within(example).getByText('Save your Example Data API key first.')).toBeInTheDocument()

    const input = within(example).getByLabelText('Example Data API key')
    await user.type(input, SECRET)
    expect(document.body.innerHTML).not.toContain(SECRET)
    await user.click(within(example).getByRole('button', { name: 'Save' }))

    expect(api.patchMcpConnector).toHaveBeenCalledWith('exampledata_eod', {
      header_value: SECRET,
    })
    expect(input).toHaveValue('')
    await waitFor(() => expect(toggle).toBeEnabled())
    expect(within(example).getByText(/sha256:0123456789ab/)).toBeInTheDocument()
    expect(document.body.innerHTML).not.toContain(SECRET)
    expect(storedText()).not.toContain(SECRET)
  })

  it('a module without auth can be switched on, which the server tests first', async () => {
    const user = userEvent.setup()
    serve([moduleConnector({ auth: { type: 'none' }, headers: [], has_logo: false })])
    renderPanel()

    const example = await row('Example Data end-of-day')
    expect(within(example).queryByRole('img')).toBeNull()
    expect(within(example).getByText(/tests the connection first/)).toBeInTheDocument()
    await user.click(within(example).getByRole('switch', { name: 'Use Example Data end-of-day' }))
    expect(api.patchMcpConnector).toHaveBeenCalledWith('exampledata_eod', { enabled: true })
  })
})

describe('images', () => {
  it('draws one image on the whole panel: the module logo from the logo route', async () => {
    serve([
      builtinConnector(),
      nseCashMarket(),
      moduleConnector(),
      moduleConnector({ key: 'other_eod', title: 'Other end-of-day', has_logo: false }),
      customConnector(),
    ])
    renderPanel()

    await row('Acme research')
    const images = document.querySelectorAll('img')
    expect(images).toHaveLength(1)
    expect(images[0]).toHaveAttribute('src', '/agent/api/mcp/connectors/exampledata/logo')
  })
})

describe('what the connector code may touch', () => {
  it.each([
    'api/agentMcp.ts',
    'components/agent/config/McpPanel.tsx',
    'components/agent/config/McpConnectorDialog.tsx',
    'components/agent/config/McpConnectorRows.tsx',
    'components/agent/config/McpSignIn.tsx',
    'components/agent/config/McpHeaderRows.tsx',
    'components/agent/config/mcpHeaders.ts',
    'components/agent/config/McpTools.tsx',
    'components/agent/config/mcpPaste.ts',
    'components/agent/config/ConnectorLogo.tsx',
    'components/agent/McpActionRequest.tsx',
  ])('%s never touches browser storage or the console', (file) => {
    const source = readFileSync(join(process.cwd(), 'src', file), 'utf8')
    expect(source).not.toMatch(/\b(?:localStorage|sessionStorage|indexedDB|document\.cookie)\b/)
    expect(source).not.toMatch(/\bconsole\./)
  })
})
