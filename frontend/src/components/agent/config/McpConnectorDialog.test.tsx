import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  FakeMcpServer,
  installMemoryStorage,
  SIGN_IN_PAGE,
  storedText,
  wireMcpApi,
} from '@/test/mcpFakeServer'
import { builtinConnector } from '@/test/mcpFixtures'
import { render, screen, userEvent, waitFor, within } from '@/test/test-utils'
import { McpConnectorDialog } from './McpConnectorDialog'
import { PASTE_MESSAGES } from './mcpPaste'

const api = vi.hoisted(() => ({
  getMcpConnectors: vi.fn(),
  createMcpConnector: vi.fn(),
  updateMcpConnector: vi.fn(),
  patchMcpConnector: vi.fn(),
  deleteMcpConnector: vi.fn(),
  testMcpConnector: vi.fn(),
  getMcpSignInStatus: vi.fn(),
  probeMcpServer: vi.fn(),
  addMcpConnector: vi.fn(),
  startNewMcpSignIn: vi.fn(),
  finishNewMcpSignIn: vi.fn(),
  cancelNewMcpSignIn: vi.fn(),
}))

vi.mock('@/api/agentMcp', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agentMcp')>()),
  ...api,
}))

let server: FakeMcpServer
const onClose = vi.fn()
const onAdded = vi.fn()
const ADDRESS = 'https://mcp.acme.example/mcp'

function renderDialog() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <McpConnectorDialog onClose={onClose} onAdded={onAdded} />
    </QueryClientProvider>
  )
  return screen.getByRole('dialog')
}

type User = ReturnType<typeof userEvent.setup>

/** On step two: open the paste box from the menu, paste, and fill in. */
async function pasteText(user: User, dialog: HTMLElement, text: string) {
  await user.click(within(dialog).getByRole('button', { name: 'More options' }))
  await user.click(await screen.findByRole('menuitem', { name: 'Paste a JSON config' }))
  await user.click(within(dialog).getByLabelText('Paste a connector'))
  await user.paste(text)
  await user.click(within(dialog).getByRole('button', { name: 'Fill in' }))
}

/** Step one with an address typed, then on to step two. */
async function lookAt(user: User, dialog: HTMLElement, address = ADDRESS) {
  await user.type(within(dialog).getByLabelText('Server URL'), address)
  await user.click(within(dialog).getByRole('button', { name: 'Continue' }))
  await within(dialog).findByLabelText('Name')
}

const MANIFEST = JSON.stringify({
  schema_version: 1,
  slug: 'exampledata',
  vendor: 'Example Data Ltd',
  servers: [
    {
      key: 'exampledata_eod',
      title: 'Example Data end-of-day',
      description: 'Daily prices.',
      use_for: 'Fundamentals.',
      url: 'https://mcp.example.com/eod/mcp',
      transport: 'streamable-http',
      auth: {
        type: 'header',
        header_name: 'X-API-Key',
        label: 'Example Data API key',
        help: 'Create a key on the Example Data account page.',
      },
      tools: [{ name: 'get_fundamentals', access: 'read' }],
    },
    {
      key: 'exampledata_live',
      title: 'Example Data live',
      url: 'https://mcp.example.com/live/mcp',
      transport: 'streamable-http',
      auth: { type: 'none' },
      tools: [],
    },
  ],
})

beforeAll(() => {
  installMemoryStorage()
})

beforeEach(() => {
  server = new FakeMcpServer([builtinConnector()])
  wireMcpApi(api, server)
  onClose.mockReset()
  onAdded.mockReset()
  vi.spyOn(window, 'open').mockReturnValue(null)
  window.localStorage.clear()
  window.sessionStorage.clear()
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('step one: the address', () => {
  it('looks at the address first and saves nothing', async () => {
    const user = userEvent.setup()
    const dialog = renderDialog()

    await lookAt(user, dialog)

    expect(api.probeMcpServer).toHaveBeenCalledWith(ADDRESS)
    expect(within(dialog).getByLabelText('Name')).toHaveValue('Acme MCP')
    expect(within(dialog).getByText(ADDRESS)).toBeInTheDocument()
    expect(api.addMcpConnector).not.toHaveBeenCalled()
    expect(api.startNewMcpSignIn).not.toHaveBeenCalled()
  })

  it('flags an address the server would refuse, and does not look at it', async () => {
    const user = userEvent.setup()
    const dialog = renderDialog()

    await user.type(within(dialog).getByLabelText('Server URL'), 'http://mcp.notes.example/mcp')

    expect(within(dialog).getByText(PASTE_MESSAGES.notHttps)).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Continue' })).toBeDisabled()
    expect(api.probeMcpServer).not.toHaveBeenCalled()
  })

  it('takes http on this computer', async () => {
    const user = userEvent.setup()
    const dialog = renderDialog()

    await lookAt(user, dialog, 'http://127.0.0.1:8900/mcp')

    expect(api.probeMcpServer).toHaveBeenCalledWith('http://127.0.0.1:8900/mcp')
  })

  it('closes from step one with Cancel, saving nothing', async () => {
    const user = userEvent.setup()
    const dialog = renderDialog()

    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    expect(onClose).toHaveBeenCalled()
    expect(api.probeMcpServer).not.toHaveBeenCalled()
  })

  it('stays on step one and says why when the address is not an MCP server', async () => {
    const user = userEvent.setup()
    server.probeFinds = null
    const dialog = renderDialog()

    await user.type(within(dialog).getByLabelText('Server URL'), ADDRESS)
    await user.click(within(dialog).getByRole('button', { name: 'Continue' }))

    expect(
      await within(dialog).findByText('This address did not answer as an MCP server.')
    ).toBeInTheDocument()
    expect(within(dialog).getByLabelText('Server URL')).toHaveValue(ADDRESS)
    expect(within(dialog).queryByLabelText('Name')).toBeNull()
  })
})

describe('pasting on step two', () => {
  it('refuses a stdio server with a sentence and fills nothing', async () => {
    const user = userEvent.setup()
    const dialog = renderDialog()

    await lookAt(user, dialog)
    await pasteText(user, dialog, 'npx -y @modelcontextprotocol/server-github')

    expect(within(dialog).getByText(PASTE_MESSAGES.stdio)).toBeInTheDocument()
    expect(within(dialog).getByLabelText('Name')).toHaveValue('Acme MCP')
  })

  it("takes the server of a vendor's connector.json at this address", async () => {
    const user = userEvent.setup()
    const dialog = renderDialog()

    await lookAt(user, dialog, 'https://mcp.example.com/eod/mcp')
    await pasteText(user, dialog, MANIFEST)

    expect(within(dialog).getByLabelText('Name')).toHaveValue('Example Data end-of-day')
    expect(within(dialog).getByLabelText('Describe when to use it')).toHaveValue('Fundamentals.')
    expect(within(dialog).getByRole('combobox', { name: 'Sign-in method' })).toHaveTextContent(
      'API key or token in a header'
    )
    expect(within(dialog).getByLabelText('Header name')).toHaveValue('X-API-Key')
    expect(within(dialog).queryByLabelText('Paste a connector')).toBeNull()
    expect(within(dialog).queryByRole('img')).toBeNull()
  })

  it('refuses a configuration for another address, and changes nothing', async () => {
    const user = userEvent.setup()
    const dialog = renderDialog()

    await lookAt(user, dialog)
    await pasteText(user, dialog, MANIFEST)

    expect(within(dialog).getByText(/That lists 2 servers/)).toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Example Data live' }))
    expect(
      within(dialog).getByText(/That configuration is for https:\/\/mcp\.example\.com\/live\/mcp/)
    ).toBeInTheDocument()
    expect(within(dialog).getByLabelText('Name')).toHaveValue('Acme MCP')
  })

  it('refuses a configuration whose path differs only in case, and fills in no key', async () => {
    const user = userEvent.setup()
    const dialog = renderDialog()

    await lookAt(user, dialog, 'https://mcp.acme.example/teama/mcp')
    await pasteText(
      user,
      dialog,
      'claude mcp add --transport http team-a https://mcp.acme.example/TeamA/mcp --header "X-Api-Key: team-a-key-7f31"'
    )

    expect(
      within(dialog).getByText(
        /That configuration is for https:\/\/mcp\.acme\.example\/TeamA\/mcp,/
      )
    ).toBeInTheDocument()
    expect(within(dialog).getByLabelText('Name')).toHaveValue('Acme MCP')
    expect(within(dialog).queryByLabelText('Header name')).toBeNull()
    await user.click(within(dialog).getByRole('button', { name: 'Test and add' }))
    await waitFor(() =>
      expect(api.addMcpConnector).toHaveBeenCalledWith(
        expect.objectContaining({ url: 'https://mcp.acme.example/teama/mcp', headers: {} })
      )
    )
    expect(JSON.stringify(api.addMcpConnector.mock.calls)).not.toContain('team-a-key-7f31')
  })

  it('fills in a configuration whose address differs only in the case of its host', async () => {
    const user = userEvent.setup()
    const dialog = renderDialog()

    await lookAt(user, dialog, 'https://mcp.acme.example/TeamA/mcp')
    await pasteText(
      user,
      dialog,
      'claude mcp add --transport http team-a HTTPS://MCP.Acme.Example:443/TeamA/mcp --header "X-Api-Key: team-a-key-7f31"'
    )

    expect(within(dialog).getByLabelText('Name')).toHaveValue('team-a')
    expect(within(dialog).getByLabelText('Header name')).toHaveValue('X-Api-Key')
  })

  it('asks for a value a paste left as a variable, and keeps the text around it', async () => {
    const user = userEvent.setup()
    const dialog = renderDialog()

    await lookAt(user, dialog, 'https://mcp.notes.example/mcp')
    await pasteText(
      user,
      dialog,
      'claude mcp add --transport http notes https://mcp.notes.example/mcp --header "Authorization: Bearer $NOTES_TOKEN"'
    )
    expect(within(dialog).getByText(/The paste had NOTES_TOKEN, a variable/)).toBeInTheDocument()

    await user.click(within(dialog).getByRole('button', { name: 'Test and add' }))
    expect(within(dialog).getByText('Enter the value for Authorization.')).toBeInTheDocument()
    expect(api.addMcpConnector).not.toHaveBeenCalled()

    await user.type(within(dialog).getByLabelText('Value for Authorization'), 'tok-abc-123456')
    await user.click(within(dialog).getByRole('button', { name: 'Test and add' }))
    await waitFor(() =>
      expect(api.addMcpConnector).toHaveBeenCalledWith(
        expect.objectContaining({
          title: 'notes',
          auth_method: 'header',
          headers: { Authorization: 'Bearer tok-abc-123456' },
        })
      )
    )
  })

  it('shows when to use it from the menu, and sends it', async () => {
    const user = userEvent.setup()
    const dialog = renderDialog()

    await lookAt(user, dialog)
    expect(within(dialog).queryByLabelText('Describe when to use it')).toBeNull()
    await user.click(within(dialog).getByRole('button', { name: 'More options' }))
    await user.click(await screen.findByRole('menuitem', { name: 'Describe when to use it' }))
    await user.type(within(dialog).getByLabelText('Describe when to use it'), 'Research notes.')
    await user.click(within(dialog).getByRole('button', { name: 'Test and add' }))

    await waitFor(() =>
      expect(api.addMcpConnector).toHaveBeenCalledWith(
        expect.objectContaining({ use_for: 'Research notes.' })
      )
    )
  })
})

describe('step two: how it signs in', () => {
  it('tests with exactly these settings, then saves it on and hands it back', async () => {
    const user = userEvent.setup()
    const dialog = renderDialog()

    await lookAt(user, dialog)
    await user.click(within(dialog).getByRole('button', { name: 'Test and add' }))

    await waitFor(() => expect(onAdded).toHaveBeenCalled())
    expect(api.addMcpConnector).toHaveBeenCalledWith({
      url: ADDRESS,
      title: 'Acme MCP',
      use_for: '',
      headers: {},
      auth_method: 'none',
    })
    expect(onAdded.mock.calls[0]?.[0]).toMatchObject({ key: 'acme_mcp', enabled: true })
  })

  it('shows a failed test on step two and saves nothing', async () => {
    const user = userEvent.setup()
    server.testOk = false
    const dialog = renderDialog()

    await lookAt(user, dialog)
    await user.click(within(dialog).getByRole('button', { name: 'Test and add' }))

    expect(await within(dialog).findByText('Acme MCP did not answer.')).toBeInTheDocument()
    expect(within(dialog).getByLabelText('Name')).toBeInTheDocument()
    expect(onAdded).not.toHaveBeenCalled()
    expect(server.rows.map((row) => row.key)).toEqual(['nse_bhavcopy'])
  })

  it('goes back to the address, keeping it', async () => {
    const user = userEvent.setup()
    const dialog = renderDialog()

    await lookAt(user, dialog)
    await user.click(within(dialog).getByRole('button', { name: 'Back' }))

    expect(within(dialog).getByLabelText('Server URL')).toHaveValue(ADDRESS)
  })
})

describe('signing in before saving', () => {
  it('signs in first with a registered client, then tests and saves it', async () => {
    const user = userEvent.setup()
    server.probeFinds = 'oauth'
    const dialog = renderDialog()

    await lookAt(user, dialog)
    expect(within(dialog).getByRole('combobox', { name: 'Sign-in method' })).toHaveTextContent(
      'Sign in (OAuth)'
    )
    expect(within(dialog).getByRole('combobox', { name: 'OAuth client' })).toHaveTextContent(
      'Automatic registration (DCR)'
    )
    await user.click(within(dialog).getByRole('button', { name: 'Sign in and add' }))

    await waitFor(() =>
      expect(window.open).toHaveBeenCalledWith(SIGN_IN_PAGE, '_blank', 'noopener,noreferrer')
    )
    expect(api.startNewMcpSignIn).toHaveBeenCalledWith({
      url: ADDRESS,
      title: 'Acme MCP',
      use_for: '',
      headers: {},
      auth_method: 'oauth',
    })
    expect(within(dialog).getByText(/press Connect on OpenAlgo's last check/)).toBeInTheDocument()
    expect(api.addMcpConnector).not.toHaveBeenCalled()

    server.approveNewSignIn('flow-1')
    await waitFor(() => expect(onAdded).toHaveBeenCalled(), { timeout: 4000 })
    expect(api.finishNewMcpSignIn).toHaveBeenCalledWith('flow-1')
    expect(onAdded.mock.calls[0]?.[0]).toMatchObject({
      key: 'acme_mcp',
      enabled: true,
      oauth: { state: 'signed_in' },
    })
  })

  it("signs in as OpenAlgo's own client when the server takes it and OpenAlgo is public", async () => {
    const user = userEvent.setup()
    server.probeFinds = 'oauth'
    server.probeClientDocument = true
    server.probeClientDocumentReady = true
    const dialog = renderDialog()

    await lookAt(user, dialog)
    expect(within(dialog).getByRole('combobox', { name: 'OAuth client' })).toHaveTextContent(
      "OpenAlgo's client (CIMD)"
    )
    await user.click(within(dialog).getByRole('button', { name: 'Sign in and add' }))

    await waitFor(() =>
      expect(api.startNewMcpSignIn).toHaveBeenCalledWith({
        url: ADDRESS,
        title: 'Acme MCP',
        use_for: '',
        headers: {},
        auth_method: 'oauth',
        client_id_metadata_document: true,
      })
    )
  })

  it("offers OpenAlgo's client only once OpenAlgo is at a public https address", async () => {
    const user = userEvent.setup()
    server.probeFinds = 'oauth'
    server.probeClientDocument = true
    server.probeClientDocumentReady = false
    const dialog = renderDialog()

    await lookAt(user, dialog)
    const client = within(dialog).getByRole('combobox', { name: 'OAuth client' })
    expect(client).toHaveTextContent('Automatic registration (DCR)')
    await user.click(client)
    const cimd = await screen.findByRole('option', { name: /OpenAlgo's client \(CIMD\)/ })
    expect(cimd).toHaveAttribute('aria-disabled', 'true')
    expect(cimd).toHaveTextContent('Needs OpenAlgo at a public https address')
  })

  it('adds an Auto-connect server with its client ID and secret, no sign-in page', async () => {
    const user = userEvent.setup()
    const secret = 'machine-secret-9e8d7c'
    server.probeFinds = 'auto'
    server.probeClientCredentials = true
    const dialog = renderDialog()

    await lookAt(user, dialog)
    expect(within(dialog).getByRole('combobox', { name: 'Sign-in method' })).toHaveTextContent(
      'Auto-connect'
    )
    await user.click(within(dialog).getByRole('button', { name: 'Test and add' }))
    expect(
      within(dialog).getByText('Enter the client ID and secret you created at the service.')
    ).toBeInTheDocument()

    await user.type(within(dialog).getByLabelText('Client ID'), 'desk-machine')
    await user.type(within(dialog).getByLabelText('Client secret'), secret)
    await user.click(within(dialog).getByRole('button', { name: 'Test and add' }))

    await waitFor(() =>
      expect(api.addMcpConnector).toHaveBeenCalledWith({
        url: ADDRESS,
        title: 'Acme MCP',
        use_for: '',
        headers: {},
        auth_method: 'auto',
        client: { id: 'desk-machine', secret },
      })
    )
    await waitFor(() => expect(onAdded).toHaveBeenCalled())
    expect(api.startNewMcpSignIn).not.toHaveBeenCalled()
    expect(window.open).not.toHaveBeenCalled()
    expect(document.body.innerHTML).not.toContain(secret)
    expect(storedText()).not.toContain(secret)
  })

  it("asks for the trader's own client when the server takes no registration, and never shows its secret", async () => {
    const user = userEvent.setup()
    const secret = 'client-secret-7f6e5d4c'
    server.probeFinds = 'oauth'
    server.probeRegistration = false
    const dialog = renderDialog()

    await lookAt(user, dialog)
    expect(within(dialog).getByRole('combobox', { name: 'OAuth client' })).toHaveTextContent(
      'Your own OAuth client'
    )
    await user.click(within(dialog).getByRole('button', { name: 'Sign in and add' }))
    expect(
      within(dialog).getByText("Enter your OAuth client's ID, as the service shows it.")
    ).toBeInTheDocument()
    expect(api.startNewMcpSignIn).not.toHaveBeenCalled()

    await user.type(within(dialog).getByLabelText('Client ID'), 'my-client')
    await user.type(within(dialog).getByLabelText('Client secret (if it has one)'), secret)
    expect(document.body.innerHTML).not.toContain(secret)
    await user.click(within(dialog).getByRole('button', { name: 'Sign in and add' }))

    await waitFor(() =>
      expect(api.startNewMcpSignIn).toHaveBeenCalledWith(
        expect.objectContaining({ client: { id: 'my-client', secret } })
      )
    )
    expect(document.body.innerHTML).not.toContain(secret)
    expect(storedText()).not.toContain(secret)
  })

  it('says why a sign-in did not finish, and saves nothing', async () => {
    const user = userEvent.setup()
    server.probeFinds = 'oauth'
    const dialog = renderDialog()

    await lookAt(user, dialog)
    await user.click(within(dialog).getByRole('button', { name: 'Sign in and add' }))
    await waitFor(() => expect(window.open).toHaveBeenCalled())
    server.denySignIn('flow-1', 'Acme refused the sign-in.')

    expect(
      await within(dialog).findByText('Acme refused the sign-in.', undefined, { timeout: 4000 })
    ).toBeInTheDocument()
    expect(api.finishNewMcpSignIn).not.toHaveBeenCalled()
    expect(onAdded).not.toHaveBeenCalled()
  })

  it('lets go of a sign-in that did not finish on the server too, so it can start again', async () => {
    const user = userEvent.setup()
    server.probeFinds = 'oauth'
    const dialog = renderDialog()

    await lookAt(user, dialog)
    await user.click(within(dialog).getByRole('button', { name: 'Sign in and add' }))
    await waitFor(() => expect(window.open).toHaveBeenCalled())
    server.denySignIn('flow-1', 'Acme refused the sign-in.')
    await within(dialog).findByText('Acme refused the sign-in.', undefined, { timeout: 4000 })

    expect(api.cancelNewMcpSignIn).toHaveBeenCalledWith('flow-1')
    await user.click(within(dialog).getByRole('button', { name: 'Sign in and add' }))
    await waitFor(() => expect(api.startNewMcpSignIn).toHaveBeenCalledTimes(2))
    expect(
      await within(dialog).findByText(/press Connect on OpenAlgo's last check/)
    ).toBeInTheDocument()
  })

  it('cancels a sign-in still waiting', async () => {
    const user = userEvent.setup()
    server.probeFinds = 'oauth'
    const dialog = renderDialog()

    await lookAt(user, dialog)
    await user.click(within(dialog).getByRole('button', { name: 'Sign in and add' }))
    await user.click(await within(dialog).findByRole('button', { name: 'Cancel' }))

    expect(api.cancelNewMcpSignIn).toHaveBeenCalledWith('flow-1')
    expect(within(dialog).getByRole('button', { name: 'Sign in and add' })).toBeEnabled()
  })

  it('saves it now to sign in when needed, switched on', async () => {
    const user = userEvent.setup()
    server.probeFinds = 'oauth'
    const dialog = renderDialog()

    await lookAt(user, dialog)
    await user.click(within(dialog).getByRole('button', { name: 'More options' }))
    await user.click(await screen.findByRole('menuitemcheckbox', { name: 'Sign in when needed' }))
    await user.click(within(dialog).getByRole('button', { name: 'Add' }))

    await waitFor(() => expect(onAdded).toHaveBeenCalled())
    expect(api.addMcpConnector).toHaveBeenCalledWith(
      expect.objectContaining({ auth_method: 'oauth', sign_in_later: true })
    )
    expect(api.startNewMcpSignIn).not.toHaveBeenCalled()
    expect(window.open).not.toHaveBeenCalled()
    expect(onAdded.mock.calls[0]?.[0]).toMatchObject({
      enabled: true,
      oauth: { state: 'needs_sign_in' },
    })
  })
})
