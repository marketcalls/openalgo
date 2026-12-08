import type { Mock } from 'vitest'
import type {
  McpConnector,
  McpConnectorCheck,
  McpConnectorCreate,
  McpConnectorEdit,
  McpConnectorPatch,
  McpConnectorsListing,
  McpConnectorTool,
  McpSignInStatus,
} from '@/api/agentMcp'
import { customConnector, listingOf, TESTED_TOOLS } from './mcpFixtures'

function serverRefusal(status: number, message: string) {
  return Object.assign(new Error(`Request failed with status code ${status}`), {
    response: { status, data: { status: 'error', message } },
  })
}

function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T
}

const SAFE_FINGERPRINT = 'sha256:0123456789ab'

const CREDENTIAL_HEADER =
  /authorization|key|token|auth|secret|session|cookie|password|signature|credential/i

export const SIGN_IN_PAGE = 'https://auth.fal.example/authorize?client_id=c1&state=s1'

/**
 * The connector routes as the plan specifies them, in memory: custom rows are
 * saved off, an edit clears the test, enabling needs a current passing test,
 * and nothing it answers carries a header value.
 */
export class FakeMcpServer {
  rows: McpConnector[]
  mcpEnabled = true
  testTools: McpConnectorTool[] = TESTED_TOOLS
  testOk = true
  /** Keys whose server answers 401 with an OAuth sign-in until signed in. */
  signsIn = new Set<string>()
  /** Keys whose server refuses even the signed-in token, as when it refuses a renewed one. */
  refusesSignIn = new Set<string>()
  flows = new Map<string, McpSignInStatus>()
  #flowCount = 0

  constructor(rows: McpConnector[]) {
    this.rows = clone(rows)
  }

  private find(key: string): McpConnector {
    const row = this.rows.find((item) => item.key === key)
    if (!row) throw serverRefusal(404, 'That connector is not there any more.')
    return row
  }

  listing(): McpConnectorsListing {
    return listingOf(clone(this.rows), { enabled: this.mcpEnabled })
  }

  create(body: McpConnectorCreate): McpConnector {
    const row = customConnector({
      key: body.key,
      title: body.title,
      url: body.url,
      description: body.description,
      use_for: body.use_for,
      headers: Object.keys(body.headers).map((name) => ({
        name,
        set: true,
        fingerprint: SAFE_FINGERPRINT,
      })),
      oauth: Object.keys(body.headers).some((name) => CREDENTIAL_HEADER.test(name))
        ? null
        : { state: 'none' },
    })
    this.rows.push(row)
    return clone(row)
  }

  update(key: string, body: McpConnectorEdit): McpConnector {
    const row = this.find(key)
    if (row.source !== 'custom') throw serverRefusal(409, 'That connector is part of OpenAlgo.')
    row.title = body.title
    row.url = body.url
    row.description = body.description
    row.use_for = body.use_for
    row.headers = Object.keys(body.headers).map((name) => ({
      name,
      set: true,
      fingerprint: SAFE_FINGERPRINT,
    }))
    row.enabled = false
    row.test_current = false
    row.last_test_ok = null
    row.last_test_message = null
    return clone(row)
  }

  patch(key: string, body: McpConnectorPatch): McpConnector {
    const row = this.find(key)
    if (body.header_value !== undefined) {
      row.headers = row.headers.map((header) => ({
        ...header,
        set: body.header_value !== null,
        fingerprint: body.header_value === null ? null : SAFE_FINGERPRINT,
      }))
      row.test_current = body.header_value !== null && this.testOk
      if (body.header_value === null) row.enabled = false
    }
    if (body.trusted_tools !== undefined) row.trusted_tools = [...body.trusted_tools]
    if (body.enabled !== undefined) {
      if (body.enabled && row.source === 'custom' && !row.test_current)
        throw serverRefusal(409, `Test ${row.title} and see it pass before switching it on.`)
      row.enabled = body.enabled
    }
    return clone(row)
  }

  remove(key: string): void {
    const row = this.find(key)
    if (row.source !== 'custom') throw serverRefusal(409, 'That connector is part of OpenAlgo.')
    this.rows = this.rows.filter((item) => item.key !== key)
  }

  test(key: string): McpConnectorCheck[] {
    const row = this.find(key)
    const refused = row.oauth?.state === 'signed_in' && this.refusesSignIn.has(key)
    if (row.oauth && ((this.signsIn.has(key) && row.oauth.state !== 'signed_in') || refused)) {
      row.oauth = { state: 'needs_sign_in' }
      row.last_test_ok = false
      row.test_current = false
      row.last_test_message = `${row.title} asks you to sign in. Press Sign in to continue.`
      return [
        {
          key,
          title: row.title,
          ok: false,
          latency_ms: 40,
          tool_count: 0,
          message: row.last_test_message,
          tools: [],
        },
      ]
    }
    row.last_test_ok = this.testOk
    row.test_current = this.testOk
    row.last_test_message = this.testOk ? null : `${row.title} did not answer.`
    if (row.source === 'custom') row.tools = this.testOk ? clone(this.testTools) : []
    return [
      {
        key,
        title: row.title,
        ok: this.testOk,
        latency_ms: 80,
        tool_count: this.testOk ? this.testTools.length : 0,
        message: this.testOk
          ? `Connected to ${row.title}. It offers ${this.testTools.length} tools.`
          : `${row.title} did not answer.`,
        tools: this.testOk ? clone(this.testTools) : [],
      },
    ]
  }

  startSignIn(key: string): McpSignInStatus {
    const row = this.find(key)
    if (!row.oauth) throw serverRefusal(409, `${row.title} does not sign in from here.`)
    this.#flowCount += 1
    const flow: McpSignInStatus = {
      flow_id: `flow-${this.#flowCount}`,
      state: 'waiting',
      authorization_url: SIGN_IN_PAGE,
      expires_at: '2026-12-08T10:05:00+00:00',
      message: null,
    }
    this.flows.set(flow.flow_id, flow)
    return clone(flow)
  }

  private flow(flowId: string): McpSignInStatus {
    const flow = this.flows.get(flowId)
    if (!flow) throw serverRefusal(404, 'That sign-in is not there any more.')
    return flow
  }

  signInStatus(_key: string, flowId: string): McpSignInStatus {
    return clone(this.flow(flowId))
  }

  /** The trader signed in on the server's page and it sent the browser back. */
  approveSignIn(key: string, flowId: string): void {
    const row = this.find(key)
    const flow = this.flow(flowId)
    flow.state = 'succeeded'
    flow.authorization_url = null
    row.oauth = { state: 'signed_in' }
    this.signsIn.delete(key)
  }

  denySignIn(flowId: string, message: string): void {
    const flow = this.flow(flowId)
    flow.state = 'failed'
    flow.authorization_url = null
    flow.message = message
  }

  cancelSignIn(_key: string, flowId: string): McpSignInStatus {
    const flow = this.flow(flowId)
    flow.state = 'cancelled'
    flow.authorization_url = null
    return clone(flow)
  }

  signOut(key: string): McpConnector {
    const row = this.find(key)
    if (!row.oauth) throw serverRefusal(409, `${row.title} does not sign in from here.`)
    row.oauth = { state: 'needs_sign_in' }
    this.signsIn.add(key)
    return clone(row)
  }
}

export interface McpApiMocks {
  getMcpConnectors: Mock
  createMcpConnector: Mock
  updateMcpConnector: Mock
  patchMcpConnector: Mock
  deleteMcpConnector: Mock
  testMcpConnector: Mock
  startMcpSignIn?: Mock
  getMcpSignInStatus?: Mock
  cancelMcpSignIn?: Mock
  signOutMcpConnector?: Mock
}

export function wireMcpApi(api: McpApiMocks, server: FakeMcpServer): void {
  for (const fn of Object.values(api)) fn.mockReset()
  api.getMcpConnectors.mockImplementation(async () => server.listing())
  api.createMcpConnector.mockImplementation(async (body: McpConnectorCreate) => server.create(body))
  api.updateMcpConnector.mockImplementation(async (key: string, body: McpConnectorEdit) =>
    server.update(key, body)
  )
  api.patchMcpConnector.mockImplementation(async (key: string, body: McpConnectorPatch) =>
    server.patch(key, body)
  )
  api.deleteMcpConnector.mockImplementation(async (key: string) => server.remove(key))
  api.testMcpConnector.mockImplementation(async (key: string) => server.test(key))
  api.startMcpSignIn?.mockImplementation(async (key: string) => server.startSignIn(key))
  api.getMcpSignInStatus?.mockImplementation(async (key: string, flowId: string) =>
    server.signInStatus(key, flowId)
  )
  api.cancelMcpSignIn?.mockImplementation(async (key: string, flowId: string) =>
    server.cancelSignIn(key, flowId)
  )
  api.signOutMcpConnector?.mockImplementation(async (key: string) => server.signOut(key))
}

/** Every value in both storages, joined, for a test that no secret was kept there. */
export function storedText(): string {
  const values: string[] = []
  for (const storage of [window.localStorage, window.sessionStorage]) {
    for (let index = 0; index < storage.length; index += 1) {
      const key = storage.key(index)
      if (key !== null) values.push(key, storage.getItem(key) ?? '')
    }
  }
  return values.join('\n')
}

class MemoryStorage {
  #items = new Map<string, string>()
  get length() {
    return this.#items.size
  }
  key(index: number) {
    return [...this.#items.keys()][index] ?? null
  }
  getItem(key: string) {
    return this.#items.get(key) ?? null
  }
  setItem(key: string, value: string) {
    this.#items.set(key, String(value))
  }
  removeItem(key: string) {
    this.#items.delete(key)
  }
  clear() {
    this.#items.clear()
  }
}

/** Node 25 and later put an unusable storage global over jsdom's unless started with --localstorage-file. */
export function installMemoryStorage(): void {
  for (const name of ['localStorage', 'sessionStorage'] as const) {
    if (typeof window[name]?.setItem !== 'function') {
      Object.defineProperty(window, name, { configurable: true, value: new MemoryStorage() })
    }
  }
}
