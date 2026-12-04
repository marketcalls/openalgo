/**
 * Wire contract for the MCP connector routes under `/agent/api/mcp`.
 *
 * The types in this file are the exact JSON the backend sends and accepts for
 * the Connectors section of /agent/config. Every route is session
 * authenticated and CSRF checked. A failure answers
 * `{status: 'error', message}`, where `message` is a sentence for the trader.
 *
 * | Call                | Route                                        | Body                | Answer                          |
 * | ------------------- | -------------------------------------------- | ------------------- | ------------------------------- |
 * | getMcpConnectors    | GET    /agent/api/mcp                        |                     | McpConnectorsListing, flat      |
 * | createMcpConnector  | POST   /agent/api/mcp/servers                | McpConnectorCreate  | `{data: McpConnector}`          |
 * | updateMcpConnector  | PUT    /agent/api/mcp/servers/<key>          | McpConnectorEdit    | `{data: McpConnector}`; 409 for builtin and module rows |
 * | patchMcpConnector   | PATCH  /agent/api/mcp/servers/<key>          | McpConnectorPatch   | `{data: McpConnector}`          |
 * | deleteMcpConnector  | DELETE /agent/api/mcp/servers/<key>          |                     | `{}`; 409 for builtin and module rows |
 * | testMcpConnector    | POST   /agent/api/mcp/test                   | `{server}`          | `{results: McpConnectorCheck[]}` |
 * | connectorLogoPath   | GET    /agent/api/mcp/connectors/<slug>/logo |                     | PNG or WebP, nosniff            |
 *
 * The global switch is `mcp_enabled` on the agent settings, written through
 * `updateSettings` in `./agent`.
 *
 * Security invariants of this contract:
 *
 * - A header value travels only from the browser to the server: in a create,
 *   an edit, or a module key save. No answer carries one. A listing names each
 *   header, says whether a value is saved, and may carry the server's
 *   display-safe fingerprint.
 * - In an edit, a header value of `true` keeps the saved value; a saved header
 *   left out of the map is deleted with its value.
 * - Trust comes from the server: a builtin or module tool's `access` is the
 *   reviewed manifest's, and a custom tool is trusted only when its name is in
 *   `trusted_tools`. A server's own `readOnlyHint` is a suggestion the page
 *   shows and never applies.
 * - A logo is fetched only from OpenAlgo's own logo route, for a module slug.
 */

import { agentQueryKeys, type ConfirmRequirement } from './agent'
import { webClient } from './client'

/** Built in (NSE), a reviewed vendor module, or one the trader added. */
export type McpConnectorSource = 'builtin' | 'module' | 'custom'

/** `unavailable` while the breaker is open or the last call failed. */
export type McpConnectorStatus = 'available' | 'unavailable'

/** A reviewed tool's access: `read` runs without asking, `write` always asks. */
export type McpToolAccess = 'read' | 'write'

export interface McpConnectorTool {
  name: string
  /** Builtin and module tools: the reviewed access. Custom tools: null, trust is `trusted_tools`. */
  access: McpToolAccess | null
  description: string
  /** The server's own `readOnlyHint` from the last test. A suggestion only; null when it said nothing. */
  read_only_hint: boolean | null
}

/** One header a connector sends. Never carries the value. */
export interface McpSavedHeader {
  name: string
  /** True when a value is stored for it. */
  set: boolean
  /** Display safe, never the value; null when none is stored or the server sends none. */
  fingerprint: string | null
  /** Never present. Declared so nothing can put a value on a saved header. */
  value?: never
}

/** How a module server signs in. A custom connector reports `none` and lists its headers instead. */
export type McpConnectorAuth =
  | { type: 'none' }
  | {
      type: 'header'
      header_name: string
      /** What to call the value, such as "Example Data API key". */
      label: string
      /** One sentence on where to get it. Plain text. */
      help: string
    }

export interface McpConnector {
  /** The name the model uses for the server. Immutable. */
  key: string
  source: McpConnectorSource
  /** Plain-text name, shown as is. */
  title: string
  description: string
  /** When the model should use it. Custom rows carry what the trader typed. */
  use_for: string
  url: string
  enabled: boolean
  status: McpConnectorStatus
  /** The sentence shown while unavailable, or null. */
  status_message: string | null
  /** Module rows: the vendor's legal name. Builtin rows: the data owner, such as NSE. */
  vendor: string | null
  /** Module rows: the module's slug, which names its logo route. */
  module_slug: string | null
  /** Module rows: the module ships a logo that passed validation. */
  has_logo: boolean
  /** Module rows with a logo: the vendor's ownership line. */
  logo_notice: string | null
  /** Builtin and module rows: the line shown on the row, such as delays or permitted use. */
  data_disclaimer: string | null
  terms_url: string | null
  privacy_url: string | null
  auth: McpConnectorAuth
  /** Custom rows: every header sent. Module rows with header auth: the one header. */
  headers: McpSavedHeader[]
  /** Builtin and module rows: the pinned or manifest tools. Custom rows: the tools the last passing test listed. */
  tools: McpConnectorTool[]
  /** Custom rows: tools that run without approval. Empty until the trader ticks one. */
  trusted_tools: string[]
  /** Null before the first test. */
  last_test_ok: boolean | null
  /** ISO 8601, or null before the first test. */
  last_tested_at: string | null
  last_test_message: string | null
  /** The last test passed against the current URL and headers, so the row may be switched on. */
  test_current: boolean
}

export interface McpConnectorsListing {
  /** The global switch, `mcp_enabled`. */
  enabled: boolean
  /** Builtin rows first, then module rows, then custom rows. */
  servers: McpConnector[]
  /** The most custom connectors the server keeps. */
  max_custom: number
}

/** A new custom connector. It is saved off and untested. */
export interface McpConnectorCreate {
  key: string
  title: string
  url: string
  description: string
  use_for: string
  /** Header name to value. Every value is new. */
  headers: Record<string, string>
}

/** An edit of a custom connector. Clears its test, so it has to pass again before it can be switched on. */
export interface McpConnectorEdit {
  title: string
  url: string
  description: string
  use_for: string
  /** Header name to a new value, or `true` to keep the saved one. A saved header left out is deleted. */
  headers: Record<string, string | true>
}

/** Builtin rows take `enabled` only. */
export interface McpConnectorPatch {
  /** Switching a custom row on is refused unless `test_current`; switching a module row on runs its test first. */
  enabled?: boolean
  /** Custom rows: the complete trusted list. */
  trusted_tools?: string[]
  /** Module rows with header auth: the trader's value, which runs the test; null removes it and switches the row off. */
  header_value?: string | null
}

/** The outcome of one connection test. A failure is `ok: false`, not an HTTP error. */
export interface McpConnectorCheck {
  key: string
  title: string
  ok: boolean
  latency_ms: number
  tool_count: number
  /** A sentence for the trader, with any header value redacted. */
  message: string
  /** The tools listed, at most 100, with header values redacted from names and descriptions. */
  tools: McpConnectorTool[]
}

/** The model-facing key rule, `^[a-z][a-z0-9_]{1,31}$`. */
export const MCP_KEY_PATTERN = /^[a-z][a-z0-9_]{1,31}$/

/** Keys no custom connector may take. Module keys are taken by their rows in the listing. */
export const RESERVED_MCP_KEYS: ReadonlySet<string> = new Set([
  'openalgo',
  'nse_bhavcopy',
  'nse_cm_market',
])

export const MAX_CUSTOM_CONNECTORS = 20

/** A module slug, as the module validator accepts it. */
const MODULE_SLUG = /^[a-z][a-z0-9]{1,23}$/

const MCP_BASE = '/agent/api/mcp'

function serverUrl(key: string): string {
  return `${MCP_BASE}/servers/${encodeURIComponent(key)}`
}

/** The logo route for a module slug, or null for anything that is not one. */
export function connectorLogoPath(slug: string | null | undefined): string | null {
  return slug && MODULE_SLUG.test(slug) ? `${MCP_BASE}/connectors/${slug}/logo` : null
}

type Raw = Record<string, unknown>

function record(value: unknown): Raw {
  return value && typeof value === 'object' && !Array.isArray(value) ? (value as Raw) : {}
}

function text(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function textOrNull(value: unknown): string | null {
  return typeof value === 'string' && value.trim() ? value : null
}

function strings(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === 'string')
    : []
}

function normalizeTool(value: unknown): McpConnectorTool | null {
  if (typeof value === 'string')
    return value ? { name: value, access: null, description: '', read_only_hint: null } : null
  const raw = record(value)
  const name = text(raw.name)
  if (!name) return null
  return {
    name,
    access: raw.access === 'read' || raw.access === 'write' ? raw.access : null,
    description: text(raw.description),
    read_only_hint: typeof raw.read_only_hint === 'boolean' ? raw.read_only_hint : null,
  }
}

function normalizeTools(value: unknown): McpConnectorTool[] {
  return Array.isArray(value)
    ? value.map(normalizeTool).filter((tool): tool is McpConnectorTool => tool !== null)
    : []
}

function normalizeHeaders(raw: Raw): McpSavedHeader[] {
  if (Array.isArray(raw.headers)) {
    return raw.headers.flatMap((entry) => {
      const header = record(entry)
      const name = text(header.name)
      if (!name) return []
      return [{ name, set: header.set !== false, fingerprint: textOrNull(header.fingerprint) }]
    })
  }
  return strings(raw.header_names).map((name) => ({ name, set: true, fingerprint: null }))
}

function normalizeAuth(value: unknown): McpConnectorAuth {
  const raw = record(value)
  const headerName = text(raw.header_name)
  if ((raw.type ?? raw.kind) === 'header' && headerName) {
    return {
      type: 'header',
      header_name: headerName,
      label: text(raw.label) || headerName,
      help: text(raw.help),
    }
  }
  return { type: 'none' }
}

function normalizeSource(raw: Raw): McpConnectorSource {
  if (raw.builtin === true || raw.source === 'builtin') return 'builtin'
  return raw.source === 'module' ? 'module' : 'custom'
}

export function normalizeConnector(value: unknown): McpConnector | null {
  const raw = record(value)
  const key = text(raw.key)
  if (!key) return null
  const source = normalizeSource(raw)
  return {
    key,
    source,
    title: text(raw.title) || key,
    description: text(raw.description),
    use_for: text(raw.use_for),
    url: text(raw.url),
    enabled: raw.enabled === true,
    status: raw.status === 'unavailable' || raw.unavailable === true ? 'unavailable' : 'available',
    status_message: textOrNull(raw.status_message),
    vendor: textOrNull(raw.vendor ?? raw.provider),
    module_slug: source === 'module' ? textOrNull(raw.module_slug) : null,
    has_logo: source === 'module' && raw.has_logo === true,
    logo_notice: textOrNull(raw.logo_notice),
    data_disclaimer: textOrNull(raw.data_disclaimer),
    terms_url: textOrNull(raw.terms_url),
    privacy_url: textOrNull(raw.privacy_url),
    auth: normalizeAuth(raw.auth),
    headers: normalizeHeaders(raw),
    tools: normalizeTools(Array.isArray(raw.tools) ? raw.tools : raw.last_test_tools),
    trusted_tools: strings(raw.trusted_tools),
    last_test_ok: typeof raw.last_test_ok === 'boolean' ? raw.last_test_ok : null,
    last_tested_at: textOrNull(raw.last_tested_at),
    last_test_message: textOrNull(raw.last_test_message),
    test_current: raw.test_current === true,
  }
}

const SOURCE_ORDER: Record<McpConnectorSource, number> = { builtin: 0, module: 1, custom: 2 }

export async function getMcpConnectors(): Promise<McpConnectorsListing> {
  const response = await webClient.get<Raw>(MCP_BASE)
  const body = record(response.data)
  const listing = Array.isArray(body.servers) ? body : record(body.data)
  const servers = (Array.isArray(listing.servers) ? listing.servers : [])
    .map(normalizeConnector)
    .filter((connector): connector is McpConnector => connector !== null)
    .map((connector, index) => ({ connector, index }))
    .sort(
      (a, b) =>
        SOURCE_ORDER[a.connector.source] - SOURCE_ORDER[b.connector.source] || a.index - b.index
    )
    .map(({ connector }) => connector)
  const maxCustom = listing.max_custom
  return {
    enabled: listing.enabled === true,
    servers,
    max_custom:
      typeof maxCustom === 'number' && Number.isInteger(maxCustom) && maxCustom >= 0
        ? maxCustom
        : MAX_CUSTOM_CONNECTORS,
  }
}

function connectorFrom(body: unknown): McpConnector | null {
  return normalizeConnector(record(body).data)
}

export async function createMcpConnector(body: McpConnectorCreate): Promise<McpConnector | null> {
  const response = await webClient.post(`${MCP_BASE}/servers`, body)
  return connectorFrom(response.data)
}

export async function updateMcpConnector(
  key: string,
  body: McpConnectorEdit
): Promise<McpConnector | null> {
  const response = await webClient.put(serverUrl(key), body)
  return connectorFrom(response.data)
}

export async function patchMcpConnector(
  key: string,
  body: McpConnectorPatch
): Promise<McpConnector | null> {
  const response = await webClient.patch(serverUrl(key), body)
  return connectorFrom(response.data)
}

export async function deleteMcpConnector(key: string): Promise<void> {
  await webClient.delete(serverUrl(key))
}

function normalizeCheck(value: unknown): McpConnectorCheck | null {
  const raw = record(value)
  const key = text(raw.key)
  if (!key) return null
  return {
    key,
    title: text(raw.title) || key,
    ok: raw.ok === true,
    latency_ms: typeof raw.latency_ms === 'number' ? raw.latency_ms : 0,
    tool_count: typeof raw.tool_count === 'number' ? raw.tool_count : 0,
    message: text(raw.message),
    tools: normalizeTools(raw.tools),
  }
}

/** Test one connector, or every one when `key` is omitted. Records the result on each row. */
export async function testMcpConnector(key?: string): Promise<McpConnectorCheck[]> {
  const response = await webClient.post<Raw>(`${MCP_BASE}/test`, key ? { server: key } : {})
  const results = record(response.data).results
  return (Array.isArray(results) ? results : [])
    .map(normalizeCheck)
    .filter((check): check is McpConnectorCheck => check !== null)
}

/** The agno tool whose confirm card sends one call to a connector. Its arguments are `{server, tool, arguments}`. */
export const MCP_ACTION_TOOL = 'request_mcp_action'

export function isMcpActionRequirement(requirement: ConfirmRequirement): boolean {
  return requirement.tool_name === MCP_ACTION_TOOL
}

/** The server's own sentence for a failed call, else `fallback`; never a transport error or status code. */
export function mcpErrorMessage(error: unknown, fallback: string): string {
  const message = (error as { response?: { data?: { message?: unknown } } } | null | undefined)
    ?.response?.data?.message
  return typeof message === 'string' && message.trim() ? message : fallback
}

export const mcpQueryKeys = {
  list: () => agentQueryKeys.mcp(),
}
