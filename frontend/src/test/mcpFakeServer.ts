import type { Mock } from 'vitest'
import type {
  McpAuthMethod,
  McpConnector,
  McpConnectorAdd,
  McpConnectorCheck,
  McpConnectorCreate,
  McpConnectorEdit,
  McpConnectorPatch,
  McpConnectorsListing,
  McpConnectorTool,
  McpNewSignIn,
  McpProbe,
  McpSignInChange,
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
  /** What a probe of an address finds; `null` refuses it as not an MCP server. */
  probeFinds: McpAuthMethod | null = 'none'
  probeRegistration = true
  probeClientDocument = false
  probeClientDocumentReady = false
  probeClientCredentials = false
  /** New connectors whose sign-in started before they were saved, by flow. */
  drafts = new Map<string, McpConnectorAdd & { key: string }>()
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
        : { state: 'none', ended_at: null },
    })
    this.rows.push(row)
    return clone(row)
  }

  probe(url: string): McpProbe {
    if (this.probeFinds === null)
      throw serverRefusal(422, 'This address did not answer as an MCP server.')
    const host = new URL(url).hostname
    return {
      url,
      host,
      detected: this.probeFinds,
      registration: this.probeRegistration,
      client_id_metadata_document: this.probeClientDocument,
      client_credentials: this.probeClientCredentials,
      client_document_ready: this.probeClientDocumentReady,
      name: 'Acme MCP',
      server_info: {
        name: 'acme-mcp',
        title: 'Acme MCP',
        version: '1.2.0',
        description: '',
        website_url: null,
        website_host: null,
        has_icon: false,
      },
    }
  }

  private keyFor(title: string): string {
    const base =
      title
        .toLowerCase()
        .replace(/[^a-z0-9]+/g, '_')
        .replace(/^_+|_+$/g, '') || 'connector'
    let key = base
    for (let number = 2; this.rows.some((row) => row.key === key); number += 1)
      key = `${base}_${number}`
    return key
  }

  private saved(body: McpConnectorAdd, key: string, enabled: boolean): McpConnector {
    const row = customConnector({
      key,
      title: body.title,
      url: body.url,
      host: new URL(body.url).hostname,
      use_for: body.use_for ?? '',
      description: body.description ?? '',
      headers: Object.keys(body.headers).map((name) => ({
        name,
        set: true,
        fingerprint: SAFE_FINGERPRINT,
      })),
      auth_method: body.auth_method,
      enabled,
      test_current: enabled,
      last_test_ok: enabled ? true : null,
      tools: enabled ? clone(this.testTools) : [],
      oauth:
        body.auth_method === 'oauth' || body.auth_method === 'auto'
          ? { state: 'signed_in', ended_at: null }
          : null,
    })
    this.rows.push(row)
    return row
  }

  /** Test with exactly these settings, then save it on; nothing is saved when it fails. */
  add(body: McpConnectorAdd): McpConnector {
    if (body.auth_method === 'oauth' && !body.sign_in_later)
      throw serverRefusal(409, 'Sign in first: a connector that signs in is saved once you have.')
    if (body.auth_method === 'oauth') {
      const row = this.saved(body, this.keyFor(body.title), false)
      row.enabled = true
      row.oauth = { state: 'needs_sign_in', ended_at: null }
      return clone(row)
    }
    if (body.auth_method === 'auto' && !body.client?.secret)
      throw serverRefusal(400, 'Enter the client secret too.')
    if (!this.testOk) throw serverRefusal(422, `${body.title} did not answer.`)
    return clone(this.saved(body, this.keyFor(body.title), true))
  }

  /** As the server does, a sign-in under the same name holds it until it ends, is finished or is cancelled. */
  startNewSignIn(body: McpConnectorAdd): McpNewSignIn {
    const key = this.keyFor(body.title)
    const signsIn = (flowId: string) => {
      const state = this.flows.get(flowId)?.state
      return state === 'waiting' || state === 'succeeded'
    }
    const held = [...this.drafts].some(([flowId, draft]) => draft.key === key && signsIn(flowId))
    if (held)
      throw serverRefusal(
        409,
        'A sign-in for a connector with that name is waiting. Finish or cancel it first.'
      )
    this.#flowCount += 1
    const flow: McpSignInStatus = {
      flow_id: `flow-${this.#flowCount}`,
      state: 'waiting',
      authorization_url: SIGN_IN_PAGE,
      expires_at: '2026-12-08T10:05:00+00:00',
      message: null,
    }
    this.flows.set(flow.flow_id, flow)
    this.drafts.set(flow.flow_id, { ...body, key })
    return { key, sign_in: clone(flow) }
  }

  /** The trader signed in to a connector not saved yet, and pressed Connect. */
  approveNewSignIn(flowId: string): void {
    const flow = this.flow(flowId)
    flow.state = 'succeeded'
    flow.authorization_url = null
  }

  finishNewSignIn(flowId: string): McpConnector {
    const draft = this.drafts.get(flowId)
    const flow = this.flows.get(flowId)
    this.drafts.delete(flowId)
    if (!draft || !flow) throw serverRefusal(404, 'That sign-in is no longer waiting.')
    if (flow.state !== 'succeeded')
      throw serverRefusal(409, 'The sign-in did not finish, so nothing was saved. Start again.')
    if (!this.testOk) throw serverRefusal(422, `${draft.title} did not answer.`)
    return clone(this.saved(draft, draft.key, true))
  }

  cancelNewSignIn(flowId: string): void {
    this.drafts.delete(flowId)
    this.flows.delete(flowId)
  }

  /**
   * As the server does, OAuth and Auto-connect keep the extra headers sent and
   * refuse one that carries a key.
   */
  changeSignIn(key: string, body: McpSignInChange): McpConnector {
    const row = this.find(key)
    if (row.source !== 'custom')
      throw serverRefusal(409, `${row.title} signs in as OpenAlgo set it up.`)
    const oauth = body.auth_method === 'oauth'
    const auto = body.auth_method === 'auto'
    if (auto && !body.client?.secret) throw serverRefusal(400, 'Enter the client secret too.')
    const carriesKey = (name: string) => CREDENTIAL_HEADER.test(name)
    const keyless = oauth || auto
    const names = body.headers
      ? Object.keys(body.headers)
      : row.headers.map((header) => header.name).filter((name) => !keyless || !carriesKey(name))
    const keyed = keyless ? names.find(carriesKey) : undefined
    if (keyed)
      throw serverRefusal(
        409,
        `${oauth ? 'A connector that signs in with OAuth' : 'A connector on Auto-connect'} sends no key of its own. Remove the ${keyed} header, or choose API key to keep using it.`
      )
    if (!oauth && !this.testOk) throw serverRefusal(422, `${row.title} refused the connection.`)
    row.auth_method = body.auth_method
    if (oauth) row.oauth = { state: 'needs_sign_in', ended_at: null }
    else row.oauth = auto ? { state: 'signed_in', ended_at: null } : null
    row.headers = names.map((name) => ({ name, set: true, fingerprint: SAFE_FINGERPRINT }))
    return clone(row)
  }

  update(key: string, body: McpConnectorEdit): McpConnector {
    const row = this.find(key)
    if (row.source !== 'custom') throw serverRefusal(409, 'That connector is part of OpenAlgo.')
    for (const [name, value] of Object.entries(body.headers)) {
      const saved = row.headers.some((header) => header.name.toLowerCase() === name.toLowerCase())
      if (value === true && !saved)
        throw serverRefusal(400, `The ${name} header has no saved value to keep. Enter one.`)
    }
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
    if (body.default_permission !== undefined) {
      row.default_permission = body.default_permission
      for (const item of row.tools)
        if (item.own_permission === null)
          item.permission =
            item.locked && body.default_permission === 'allow' ? 'ask' : body.default_permission
    }
    for (const [name, permission] of Object.entries(body.permissions ?? {})) {
      const item = row.tools.find((entry) => entry.name === name)
      if (!item) throw serverRefusal(400, `${name} is not one of ${row.title}'s tools.`)
      if (permission === 'allow' && item.locked)
        throw serverRefusal(409, `${name} cannot be set to Allow. ${item.locked}`)
      item.own_permission = permission
      item.permission = permission ?? row.default_permission ?? (item.locked ? 'ask' : 'allow')
    }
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
      row.oauth = { state: 'needs_sign_in', ended_at: null }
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
    if (row.auth_method === 'auto') {
      row.oauth = { state: 'signed_in', ended_at: null }
      return {
        flow_id: '',
        state: 'succeeded',
        authorization_url: null,
        expires_at: '2026-12-08T10:05:00+00:00',
        message: null,
      }
    }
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
    row.oauth = { state: 'signed_in', ended_at: null }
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
    row.oauth = { state: 'needs_sign_in', ended_at: null }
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
  probeMcpServer?: Mock
  addMcpConnector?: Mock
  startNewMcpSignIn?: Mock
  finishNewMcpSignIn?: Mock
  cancelNewMcpSignIn?: Mock
  changeMcpSignIn?: Mock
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
  api.probeMcpServer?.mockImplementation(async (url: string) => server.probe(url))
  api.addMcpConnector?.mockImplementation(async (body: McpConnectorAdd) => server.add(body))
  api.startNewMcpSignIn?.mockImplementation(async (body: McpConnectorAdd) =>
    server.startNewSignIn(body)
  )
  api.finishNewMcpSignIn?.mockImplementation(async (flowId: string) =>
    server.finishNewSignIn(flowId)
  )
  api.cancelNewMcpSignIn?.mockImplementation(async (flowId: string) =>
    server.cancelNewSignIn(flowId)
  )
  api.changeMcpSignIn?.mockImplementation(async (key: string, body: McpSignInChange) =>
    server.changeSignIn(key, body)
  )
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
