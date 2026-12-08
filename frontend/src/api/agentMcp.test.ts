import { beforeEach, describe, expect, it, vi } from 'vitest'
import { builtinConnector, customConnector, moduleConnector } from '@/test/mcpFixtures'
import {
  cancelMcpSignIn,
  connectorLogoPath,
  createMcpConnector,
  deleteMcpConnector,
  getMcpConnectors,
  getMcpSignInStatus,
  mcpErrorMessage,
  normalizeConnector,
  patchMcpConnector,
  signInPageLink,
  signOutMcpConnector,
  startMcpSignIn,
  testMcpConnector,
  updateMcpConnector,
} from './agentMcp'

const client = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  patch: vi.fn(),
  delete: vi.fn(),
}))

vi.mock('./client', () => ({ webClient: client }))

beforeEach(() => {
  for (const method of Object.values(client)) method.mockReset()
})

describe('connector routes', () => {
  it('lists builtin rows first, then modules, then custom rows', async () => {
    const body = {
      status: 'success',
      enabled: true,
      max_custom: 20,
      servers: [customConnector(), moduleConnector(), builtinConnector()],
    }
    client.get.mockResolvedValue({ data: body })

    const listing = await getMcpConnectors()
    expect(client.get).toHaveBeenCalledWith('/agent/api/mcp')
    expect(listing.enabled).toBe(true)
    expect(listing.servers.map((server) => server.source)).toEqual(['builtin', 'module', 'custom'])
    expect(listing.servers[0]).toEqual(builtinConnector())
  })

  it('reads a listing with missing fields as empty and off, with the default limit', async () => {
    client.get.mockResolvedValue({ data: { status: 'success' } })

    expect(await getMcpConnectors()).toEqual({ enabled: false, servers: [], max_custom: 20 })
  })

  it('creates a connector with its header values and nothing else', async () => {
    client.post.mockResolvedValue({ data: { status: 'success', data: customConnector() } })
    const body = {
      key: 'acme',
      title: 'Acme research',
      url: 'https://mcp.acme.example/mcp',
      description: '',
      use_for: '',
      headers: { 'X-Api-Key': 'typed-value' },
    }

    const row = await createMcpConnector(body)
    expect(client.post).toHaveBeenCalledWith('/agent/api/mcp/servers', body)
    expect(row?.key).toBe('acme')
  })

  it('edits, patches and deletes by key', async () => {
    client.put.mockResolvedValue({ data: { status: 'success', data: customConnector() } })
    client.patch.mockResolvedValue({ data: { status: 'success', data: customConnector() } })
    client.delete.mockResolvedValue({ data: { status: 'success' } })

    const edit = {
      title: 'Acme',
      url: 'https://mcp.acme.example/v2/mcp',
      description: '',
      use_for: '',
      headers: { 'X-Api-Key': true as const },
    }
    await updateMcpConnector('acme', edit)
    await patchMcpConnector('acme', { trusted_tools: ['search_notes'] })
    await deleteMcpConnector('acme')

    expect(client.put).toHaveBeenCalledWith('/agent/api/mcp/servers/acme', edit)
    expect(client.patch).toHaveBeenCalledWith('/agent/api/mcp/servers/acme', {
      trusted_tools: ['search_notes'],
    })
    expect(client.delete).toHaveBeenCalledWith('/agent/api/mcp/servers/acme')
  })

  it('tests one connector and reads its tools', async () => {
    client.post.mockResolvedValue({
      data: {
        status: 'success',
        results: [
          {
            key: 'acme',
            title: 'Acme research',
            ok: true,
            latency_ms: 120,
            tool_count: 1,
            message: 'Connected.',
            tools: [{ name: 'search_notes', description: 'Search.', read_only_hint: true }],
          },
        ],
      },
    })

    const [check] = await testMcpConnector('acme')
    expect(client.post).toHaveBeenCalledWith('/agent/api/mcp/test', { server: 'acme' })
    expect(check?.tools).toEqual([
      { name: 'search_notes', access: null, description: 'Search.', read_only_hint: true },
    ])
  })
})

describe('normalizeConnector', () => {
  it('reads a sign-in state, and null for anything else', () => {
    for (const state of ['none', 'needs_sign_in', 'signed_in'] as const) {
      expect(normalizeConnector(customConnector({ oauth: { state } }))?.oauth).toEqual({ state })
    }
    expect(normalizeConnector({ key: 'acme', oauth: { state: 'odd' } })?.oauth).toBeNull()
    expect(normalizeConnector({ key: 'acme', oauth: 'signed_in' })?.oauth).toBeNull()
    expect(normalizeConnector({ key: 'acme' })?.oauth).toBeNull()
  })

  it('reads a builtin flag as builtin whatever the source says', () => {
    expect(
      normalizeConnector({ key: 'nse_bhavcopy', builtin: true, source: 'module' })?.source
    ).toBe('builtin')
    expect(normalizeConnector({ key: 'x' })?.source).toBe('custom')
  })

  it('takes header names alone, and never a value', () => {
    const row = normalizeConnector({
      key: 'acme',
      header_names: ['X-Api-Key'],
      headers_values: { 'X-Api-Key': 'leaked' },
    })
    expect(row?.headers).toEqual([{ name: 'X-Api-Key', set: true, fingerprint: null }])
    const echoed = normalizeConnector({
      key: 'acme',
      headers: [{ name: 'X-Api-Key', set: true, value: 'leaked', fingerprint: '...aked' }],
    })
    expect(JSON.stringify(echoed)).not.toContain('"leaked"')
  })

  it('reads the tested tool names when the row carries no tool objects', () => {
    expect(
      normalizeConnector({ key: 'acme', last_test_tools: ['search_notes'] })?.tools.map(
        (tool) => tool.name
      )
    ).toEqual(['search_notes'])
  })

  it('reads the header auth and vendor under either name', () => {
    const row = normalizeConnector({
      key: 'exampledata_eod',
      source: 'module',
      provider: 'Example Data Ltd',
      auth: { kind: 'header', header_name: 'X-API-Key', label: 'Example Data API key', help: '' },
    })
    expect(row?.vendor).toBe('Example Data Ltd')
    expect(row?.auth).toEqual({
      type: 'header',
      header_name: 'X-API-Key',
      label: 'Example Data API key',
      help: '',
    })
  })

  it('reads unavailable from either field', () => {
    expect(normalizeConnector({ key: 'a', status: 'unavailable' })?.status).toBe('unavailable')
    expect(normalizeConnector({ key: 'a', unavailable: true })?.status).toBe('unavailable')
    expect(normalizeConnector({ key: 'a' })?.status).toBe('available')
  })

  it('gives a logo to a module row only', () => {
    expect(normalizeConnector({ ...customConnector(), has_logo: true })?.has_logo).toBe(false)
    expect(
      normalizeConnector({ ...builtinConnector(), has_logo: true, module_slug: 'nse' })?.has_logo
    ).toBe(false)
    expect(normalizeConnector(moduleConnector())?.has_logo).toBe(true)
  })
})

describe('sign-in routes', () => {
  const waiting = {
    flow_id: 'f1',
    state: 'waiting',
    authorization_url: 'https://auth.fal.example/authorize?client_id=c1',
    expires_at: '2026-12-08T10:05:00+00:00',
    message: null,
  }

  it('starts, polls and cancels a sign-in by key and flow', async () => {
    client.post.mockResolvedValue({ data: { status: 'success', data: waiting } })
    client.get.mockResolvedValue({ data: { status: 'success', data: waiting } })
    client.delete.mockResolvedValue({
      data: {
        status: 'success',
        data: { ...waiting, state: 'cancelled', authorization_url: null },
      },
    })

    expect(await startMcpSignIn('fal')).toEqual(waiting)
    expect(client.post).toHaveBeenCalledWith('/agent/api/mcp/servers/fal/sign-in')
    expect(await getMcpSignInStatus('fal', 'f1')).toEqual(waiting)
    expect(client.get).toHaveBeenCalledWith('/agent/api/mcp/servers/fal/sign-in/f1')
    expect((await cancelMcpSignIn('fal', 'f1')).state).toBe('cancelled')
    expect(client.delete).toHaveBeenCalledWith('/agent/api/mcp/servers/fal/sign-in/f1')
  })

  it('signs a connector out and reads the row back', async () => {
    const row = customConnector({ headers: [], oauth: { state: 'needs_sign_in' } })
    client.post.mockResolvedValue({ data: { status: 'success', data: row } })

    expect(await signOutMcpConnector('acme')).toEqual(row)
    expect(client.post).toHaveBeenCalledWith('/agent/api/mcp/servers/acme/sign-out')
  })

  it('drops a sign-in page it would not open, and reads an unknown state as failed', async () => {
    client.post.mockResolvedValue({
      data: {
        status: 'success',
        data: { ...waiting, state: 'odd', authorization_url: 'javascript:alert(1)' },
      },
    })

    const started = await startMcpSignIn('fal')
    expect(started.state).toBe('failed')
    expect(started.authorization_url).toBeNull()
  })

  it.each([
    ['https://auth.fal.example/authorize?x=1', 'https://auth.fal.example/authorize?x=1'],
    ['http://127.0.0.1:8123/authorize', 'http://127.0.0.1:8123/authorize'],
    ['http://localhost/authorize', 'http://localhost/authorize'],
    ['http://[::1]:9/authorize', 'http://[::1]:9/authorize'],
    ['http://auth.fal.example/authorize', null],
    ['https://user:pw@auth.fal.example/authorize', null],
    ['javascript:alert(1)', null],
    ['data:text/html,hi', null],
    ['not a url', null],
    ['', null],
  ])('opens %s as %s', (value, expected) => {
    expect(signInPageLink(value)).toBe(expected)
  })
})

describe('the pieces', () => {
  it('builds the logo route for a module slug only', () => {
    expect(connectorLogoPath('exampledata')).toBe('/agent/api/mcp/connectors/exampledata/logo')
    for (const bad of ['', null, undefined, '../etc', 'Example', 'a', 'x'.repeat(25), 'ex/ample']) {
      expect(connectorLogoPath(bad)).toBeNull()
    }
  })

  it("shows the server's own sentence, never a transport error", () => {
    const refused = { response: { data: { status: 'error', message: 'Test it first.' } } }
    expect(mcpErrorMessage(refused, 'fallback')).toBe('Test it first.')
    expect(mcpErrorMessage(new Error('Request failed with status code 500'), 'fallback')).toBe(
      'fallback'
    )
  })
})
