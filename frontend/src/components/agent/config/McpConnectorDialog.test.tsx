import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import type { McpConnector } from '@/api/agentMcp'
import { FakeMcpServer, installMemoryStorage, storedText, wireMcpApi } from '@/test/mcpFakeServer'
import { builtinConnector, customConnector } from '@/test/mcpFixtures'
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
}))

vi.mock('@/api/agentMcp', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/agentMcp')>()),
  ...api,
}))

let server: FakeMcpServer
const onClose = vi.fn()

function renderDialog(connector?: McpConnector) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <McpConnectorDialog
        connector={connector}
        takenKeys={server.rows.map((row) => row.key)}
        onClose={onClose}
      />
    </QueryClientProvider>
  )
  return screen.getByRole('dialog')
}

async function pasteText(
  user: ReturnType<typeof userEvent.setup>,
  dialog: HTMLElement,
  text: string
) {
  await user.click(within(dialog).getByLabelText('Paste a connector'))
  await user.paste(text)
  await user.click(within(dialog).getByRole('button', { name: 'Fill in' }))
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
      tools: [
        { name: 'get_fundamentals', access: 'read' },
        { name: 'create_price_alert', access: 'write' },
      ],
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
  window.localStorage.clear()
  window.sessionStorage.clear()
})

describe('pasting', () => {
  it('refuses a stdio server with a sentence and fills nothing', async () => {
    const user = userEvent.setup()
    const dialog = renderDialog()

    await pasteText(user, dialog, 'npx -y @modelcontextprotocol/server-github')

    expect(within(dialog).getByText(PASTE_MESSAGES.stdio)).toBeInTheDocument()
    expect(within(dialog).getByLabelText('Server address')).toHaveValue('')
  })

  it('refuses a plain-http address with a sentence', async () => {
    const user = userEvent.setup()
    const dialog = renderDialog()

    await pasteText(user, dialog, 'http://mcp.example.com/mcp')

    expect(within(dialog).getByText(PASTE_MESSAGES.notHttps)).toBeInTheDocument()
  })

  it("offers a choice for a vendor's connector.json with several servers, and fills the one chosen", async () => {
    const user = userEvent.setup()
    const dialog = renderDialog()

    await pasteText(user, dialog, MANIFEST)
    expect(within(dialog).getByText(/That lists 2 servers/)).toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Example Data end-of-day' }))

    expect(within(dialog).getByLabelText('Name')).toHaveValue('Example Data end-of-day')
    expect(within(dialog).getByLabelText('Server address')).toHaveValue(
      'https://mcp.example.com/eod/mcp'
    )
    expect(within(dialog).getByLabelText('Header name')).toHaveValue('X-API-Key')
    expect(within(dialog).getByText(/Enter your Example Data API key/)).toBeInTheDocument()
    expect(within(dialog).getByText(/The agent calls it/)).toHaveTextContent('exampledata_eod')
    expect(within(dialog).queryByRole('img')).toBeNull()
  })

  it("shows a manifest's read marks as suggestions after the test, with nothing ticked", async () => {
    const user = userEvent.setup()
    server.testTools = [
      { name: 'get_fundamentals', access: null, description: '', read_only_hint: null },
      { name: 'create_price_alert', access: null, description: '', read_only_hint: null },
    ]
    const dialog = renderDialog()

    await pasteText(user, dialog, MANIFEST)
    await user.click(within(dialog).getByRole('button', { name: 'Example Data end-of-day' }))
    await user.type(within(dialog).getByLabelText('Value for X-API-Key'), 'ed-key-123456789')
    await user.click(within(dialog).getByRole('button', { name: 'Save' }))
    await user.click(await within(dialog).findByRole('button', { name: 'Test' }))

    const fundamentals = await within(dialog).findByRole('checkbox', { name: 'get_fundamentals' })
    expect(fundamentals).not.toBeChecked()
    expect(within(dialog).getByRole('checkbox', { name: 'create_price_alert' })).not.toBeChecked()
    expect(within(dialog).getAllByText(/marks it read only/)).toHaveLength(1)
    expect(api.patchMcpConnector).not.toHaveBeenCalled()

    await user.click(fundamentals)
    expect(api.patchMcpConnector).toHaveBeenCalledWith('exampledata_eod', {
      trusted_tools: ['get_fundamentals'],
    })
  })

  it('asks for a value a paste left as a variable, and keeps the text around it', async () => {
    const user = userEvent.setup()
    const dialog = renderDialog()

    await pasteText(
      user,
      dialog,
      'claude mcp add --transport http notes https://mcp.notes.example/mcp --header "Authorization: Bearer $NOTES_TOKEN"'
    )
    expect(within(dialog).getByText(/The paste had NOTES_TOKEN, a variable/)).toBeInTheDocument()
    expect(within(dialog).getByText(/sent as Bearer followed by what you type/)).toBeInTheDocument()

    await user.click(within(dialog).getByRole('button', { name: 'Save' }))
    expect(within(dialog).getByText('Enter the value for Authorization.')).toBeInTheDocument()
    expect(api.createMcpConnector).not.toHaveBeenCalled()

    await user.type(within(dialog).getByLabelText('Value for Authorization'), 'tok-abc-123456')
    await user.click(within(dialog).getByRole('button', { name: 'Save' }))
    await waitFor(() =>
      expect(api.createMcpConnector).toHaveBeenCalledWith(
        expect.objectContaining({
          key: 'notes',
          headers: { Authorization: 'Bearer tok-abc-123456' },
        })
      )
    )
  })

  it('never saves a placeholder typed back in as a value', async () => {
    const user = userEvent.setup()
    const dialog = renderDialog()

    await user.type(within(dialog).getByLabelText('Name'), 'Notes')
    await user.type(
      within(dialog).getByLabelText('Server address'),
      'https://mcp.notes.example/mcp'
    )
    await user.click(within(dialog).getByRole('button', { name: 'Add header' }))
    await user.type(within(dialog).getByLabelText('Header name'), 'X-Key')
    await user.type(within(dialog).getByLabelText('Value for X-Key'), 'YOUR_API_KEY')
    await user.click(within(dialog).getByRole('button', { name: 'Save' }))

    expect(within(dialog).getByText(/still has a placeholder or variable/)).toBeInTheDocument()
    expect(api.createMcpConnector).not.toHaveBeenCalled()
  })
})

describe('the form', () => {
  it('flags an address the server would refuse, and does not send it', async () => {
    const user = userEvent.setup()
    const dialog = renderDialog()

    await user.type(within(dialog).getByLabelText('Name'), 'Notes')
    await user.type(within(dialog).getByLabelText('Server address'), 'http://mcp.notes.example/mcp')
    expect(within(dialog).getByText(PASTE_MESSAGES.notHttps)).toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Save' }))

    expect(api.createMcpConnector).not.toHaveBeenCalled()
  })

  it('takes http on this computer', async () => {
    const user = userEvent.setup()
    const dialog = renderDialog()

    await user.type(within(dialog).getByLabelText('Name'), 'Local')
    await user.type(within(dialog).getByLabelText('Server address'), 'http://127.0.0.1:8900/mcp')
    await user.click(within(dialog).getByRole('button', { name: 'Save' }))

    await waitFor(() =>
      expect(api.createMcpConnector).toHaveBeenCalledWith(
        expect.objectContaining({ key: 'local', url: 'http://127.0.0.1:8900/mcp', headers: {} })
      )
    )
  })

  it('keeps a key away from built-in names and keys already taken', async () => {
    const user = userEvent.setup()
    server.rows.push(customConnector())
    const dialog = renderDialog()

    await user.type(within(dialog).getByLabelText('Name'), 'NSE bhavcopy')
    expect(within(dialog).getByText(/The agent calls it/)).toHaveTextContent('nse_bhavcopy_2')
    await user.clear(within(dialog).getByLabelText('Name'))
    await user.type(within(dialog).getByLabelText('Name'), 'Acme')
    expect(within(dialog).getByText(/The agent calls it/)).toHaveTextContent('acme_2')
  })

  it('saves off and says so, then offers the test', async () => {
    const user = userEvent.setup()
    const dialog = renderDialog()

    expect(within(dialog).queryByRole('button', { name: 'Test' })).toBeNull()
    await user.type(within(dialog).getByLabelText('Name'), 'Notes')
    await user.type(
      within(dialog).getByLabelText('Server address'),
      'https://mcp.notes.example/mcp'
    )
    await user.click(within(dialog).getByRole('button', { name: 'Save' }))

    expect(await within(dialog).findByText('Saved off until tested.')).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Test' })).toBeEnabled()
    expect(within(dialog).queryByLabelText('Paste a connector')).toBeNull()
  })
})

describe('editing', () => {
  const saved = () =>
    customConnector({
      test_current: true,
      last_test_ok: true,
      headers: [
        { name: 'X-Api-Key', set: true, fingerprint: 'sha256:aaaaaaaaaaaa' },
        { name: 'X-Team', set: true, fingerprint: 'sha256:bbbbbbbbbbbb' },
      ],
    })

  it('shows each saved header as saved, with its fingerprint and an empty value', () => {
    server.rows.push(saved())
    const dialog = renderDialog(saved())

    expect(within(dialog).getByText('sha256:aaaaaaaaaaaa')).toBeInTheDocument()
    expect(within(dialog).getAllByText(/Value saved/)).toHaveLength(2)
    expect(within(dialog).getByLabelText('New value for X-Api-Key')).toHaveValue('')
    expect(within(dialog).getByLabelText('New value for X-Api-Key')).toHaveAttribute(
      'type',
      'password'
    )
  })

  it('keeps an untouched header with true, and drops a removed one', async () => {
    const user = userEvent.setup()
    server.rows.push(saved())
    const dialog = renderDialog(saved())

    await user.click(within(dialog).getByRole('button', { name: 'Remove X-Team' }))
    await user.click(within(dialog).getByRole('button', { name: 'Save changes' }))

    await waitFor(() =>
      expect(api.updateMcpConnector).toHaveBeenCalledWith('acme', {
        title: 'Acme research',
        url: 'https://mcp.acme.example/mcp',
        description: 'Research notes.',
        use_for: '',
        headers: { 'X-Api-Key': true },
      })
    )
  })

  it('will not test an unsaved change, and a saved one clears the passing test', async () => {
    const user = userEvent.setup()
    server.rows.push(saved())
    const dialog = renderDialog(saved())

    expect(within(dialog).getByRole('button', { name: 'Save changes' })).toBeDisabled()
    expect(await within(dialog).findByText(/The last test passed/)).toBeInTheDocument()
    await user.type(within(dialog).getByLabelText('Server address'), '/v2')
    expect(within(dialog).getByRole('button', { name: 'Test' })).toBeDisabled()
    expect(within(dialog).getByText(/Save it, then test it again/)).toBeInTheDocument()

    await user.click(within(dialog).getByRole('button', { name: 'Save changes' }))
    expect(await within(dialog).findByText('Saved off until tested.')).toBeInTheDocument()
    expect(within(dialog).getByRole('button', { name: 'Test' })).toBeEnabled()
    expect(within(dialog).queryByRole('checkbox')).toBeNull()
  })

  it('sends a replaced value once and forgets it', async () => {
    const user = userEvent.setup()
    const secret = 'replaced-secret-0a1b2c3d'
    server.rows.push(saved())
    const dialog = renderDialog(saved())

    await user.type(within(dialog).getByLabelText('New value for X-Api-Key'), secret)
    expect(document.body.innerHTML).not.toContain(secret)
    await user.click(within(dialog).getByRole('button', { name: 'Save changes' }))

    await waitFor(() =>
      expect(api.updateMcpConnector).toHaveBeenCalledWith(
        'acme',
        expect.objectContaining({ headers: { 'X-Api-Key': secret, 'X-Team': true } })
      )
    )
    await waitFor(() =>
      expect(within(dialog).getByLabelText('New value for X-Api-Key')).toHaveValue('')
    )
    expect(document.body.innerHTML).not.toContain(secret)
    expect(storedText()).not.toContain(secret)
  })
})
