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
 * | probeMcpServer      | POST   /agent/api/mcp/probe                  | `{url}`             | `{data: McpProbe}`; 422 when it is not an MCP server; saves nothing |
 * | addMcpConnector     | POST   /agent/api/mcp/servers                | McpConnectorAdd     | `{data: McpConnector}`, tested and on; 422 with nothing saved |
 * | startNewMcpSignIn   | POST   /agent/api/mcp/sign-ins               | McpConnectorAdd     | `{data: {key, sign_in: McpSignInStatus}}`; nothing saved yet |
 * | finishNewMcpSignIn  | POST   /agent/api/mcp/sign-ins/<flow_id>     |                     | `{data: McpConnector}`, tested and on; 409 or 422 with nothing saved |
 * | cancelNewMcpSignIn  | DELETE /agent/api/mcp/sign-ins/<flow_id>     |                     | `{}`                            |
 * | changeMcpSignIn     | PUT    /agent/api/mcp/servers/<key>/auth     | McpSignInChange     | `{data: McpConnector}`; 422 with nothing changed |
 * | createMcpConnector  | POST   /agent/api/mcp/servers                | McpConnectorCreate  | `{data: McpConnector}`, saved off |
 * | updateMcpConnector  | PUT    /agent/api/mcp/servers/<key>          | McpConnectorEdit    | `{data: McpConnector}`; 409 for builtin and module rows |
 * | patchMcpConnector   | PATCH  /agent/api/mcp/servers/<key>          | McpConnectorPatch   | `{data: McpConnector}`          |
 * | deleteMcpConnector  | DELETE /agent/api/mcp/servers/<key>          |                     | `{}`; 409 for builtin and module rows |
 * | testMcpConnector    | POST   /agent/api/mcp/test                   | `{server}`          | `{results: McpConnectorCheck[]}` |
 * | startMcpSignIn      | POST   /agent/api/mcp/servers/<key>/sign-in  |                     | `{data: McpSignInStatus}`; 409 when the row cannot sign in |
 * | getMcpSignInStatus  | GET    /agent/api/mcp/servers/<key>/sign-in/<flow_id> |           | `{data: McpSignInStatus}`; 404 for another session's sign-in |
 * | cancelMcpSignIn     | DELETE /agent/api/mcp/servers/<key>/sign-in/<flow_id> |           | `{data: McpSignInStatus}`; 404 for another session's sign-in |
 * | signOutMcpConnector | POST   /agent/api/mcp/servers/<key>/sign-out |                     | `{data: McpConnector}`          |
 * | connectorLogoPath   | GET    /agent/api/mcp/connectors/<slug>/logo |                     | PNG or WebP, nosniff            |
 * | connectorIconPath   | GET    /agent/api/mcp/servers/<key>/icon     |                     | the icon a custom server sent, sandboxed |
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
 * - Permissions come from the server: each tool's `permission` is what a call
 *   meets now. A `locked` tool (a reviewed write tool, or one named for an
 *   action) is refused `allow`. A server's own `readOnlyHint` and
 *   `destructiveHint` only sort and label the list; they never set a
 *   permission. A trading action is never in `tools`, only in
 *   `unavailable_tools`.
 * - A logo is fetched only from OpenAlgo's own logo route, for a module slug,
 *   and a custom server's icon only from OpenAlgo's icon route.
 * - A custom server's own name, description and website are plain text; its
 *   website is a link only when it is https.
 * - An OAuth sign-in's tokens, code and verifier stay on the server. The page
 *   sees a row's sign-in state and, while a sign-in waits, the server's
 *   sign-in page address; the sign-in returns to the session that started it.
 */

import { agentQueryKeys, type ConfirmRequirement } from './agent'
import { webClient } from './client'

/** Built in (NSE), a reviewed vendor module, or one the trader added. */
export type McpConnectorSource = 'builtin' | 'module' | 'custom'

/** `unavailable` while the breaker is open or the last call failed. */
export type McpConnectorStatus = 'available' | 'unavailable'

/** A reviewed tool's access: `read` runs without asking, `write` always asks. */
export type McpToolAccess = 'read' | 'write'

/** What a call to a tool meets: runs, waits for the trader, or is never offered. */
export type McpPermission = 'allow' | 'ask' | 'block'

export const MCP_PERMISSIONS: readonly McpPermission[] = ['allow', 'ask', 'block']

export interface McpConnectorTool {
  name: string
  /** The manifest's or the server's display title, else "". */
  title: string
  /** Builtin and module tools: the reviewed access. Custom tools: null. */
  access: McpToolAccess | null
  description: string
  /** The server's own `readOnlyHint` from the last test. A label only; null when it said nothing. */
  read_only_hint: boolean | null
  /** The server's own `destructiveHint`: true labels the tool as one that deletes or overwrites. */
  destructive_hint: boolean | null
  /** Which list it is shown in. Never sets a permission. */
  group: 'read' | 'write'
  /** What a call meets now: its own setting, else the default, never `allow` while locked. */
  permission: McpPermission
  /** The trader's own setting for it; null when it takes the default. */
  own_permission: McpPermission | null
  /** Why it may not be set to `allow`, or null. */
  locked: string | null
}

/** A tool the server lists that reads as an order or money action: never offered or called. */
export interface McpUnavailableTool {
  name: string
  title: string
}

/** What a custom server said about itself at its last passing test. Plain text, never markup. */
export interface McpServerInfo {
  name: string
  title: string
  version: string
  description: string
  /** https only; null otherwise. */
  website_url: string | null
  website_host: string | null
  /** An icon is served at `connectorIconPath(key)`. */
  has_icon: boolean
}

/**
 * How a custom connector proves who it is. `auto` is Auto-connect: OpenAlgo
 * gets its own access with a client ID and secret the trader created at the
 * service (OAuth client credentials), and no one signs in.
 */
export type McpAuthMethod = 'oauth' | 'auto' | 'header' | 'none'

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

/**
 * `none` until the server asks for a sign-in, then `needs_sign_in` or
 * `signed_in`; `expired` once a sign-in OpenAlgo held stopped working, until
 * the trader signs in again, signs out or removes the connector.
 */
export type McpConnectorOAuthState = 'none' | 'needs_sign_in' | 'signed_in' | 'expired'

/** A custom connector's OAuth sign-in. Never a token. */
export interface McpConnectorOAuth {
  state: McpConnectorOAuthState
  /** ISO 8601: when the sign-in stopped working, for `expired`; else null. */
  ended_at: string | null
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
  /** The host name of `url`. */
  host: string
  enabled: boolean
  status: McpConnectorStatus
  /** The sentence shown while unavailable, or null. */
  status_message: string | null
  /** Module rows: the vendor's legal name. Builtin rows: the data owner, such as NSE. */
  vendor: string | null
  /** Builtin and module rows: the module's slug, which names its page and its logo route. */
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
  /** Builtin and module rows: the manifest tools. Custom rows: the tools the last test listed, trading actions left out. */
  tools: McpConnectorTool[]
  /** Tools the last test listed that read as a trading or money action. */
  unavailable_tools: McpUnavailableTool[]
  /** The permission of a tool with none of its own; null means `allow`. */
  default_permission: McpPermission | null
  /** Null before the first test. */
  last_test_ok: boolean | null
  /** ISO 8601, or null before the first test. */
  last_tested_at: string | null
  last_test_message: string | null
  /** The last test passed against the current URL and headers, so the row may be switched on. */
  test_current: boolean
  /**
   * Custom rows that may sign in with OAuth: its sign-in. Null for builtin and
   * module rows, and for a custom row that sends a header of its own that
   * signs in, such as `Authorization` or `X-Api-Key`.
   */
  oauth: McpConnectorOAuth | null
  /** Custom rows: how it signs in. Null for builtin and module rows. */
  auth_method: McpAuthMethod | null
  /** Custom rows: what its server said about itself. Null for builtin and module rows. */
  server_info: McpServerInfo | null
  /** A tool its last test listed ships its own view (MCP Apps). */
  has_views: boolean
  /** "Show its views in chat": on unless the trader switched it off. */
  show_views: boolean
}

export interface McpModuleHighlight {
  title: string
  text: string
}

/** A bundled connector module, for its card and page. Plain text only. */
export interface McpModule {
  slug: string
  /** The connector's name; the vendor's when the manifest gives none. */
  name: string
  vendor: string
  summary: string
  description: string
  highlights: McpModuleHighlight[]
  category: string | null
  /** https only. */
  homepage: string | null
  version: string
  terms_url: string | null
  privacy_url: string | null
  data_disclaimer: string | null
  has_logo: boolean
  logo_notice: string | null
  /** Its servers' keys, in manifest order. */
  keys: string[]
  hosts: string[]
}

export interface McpConnectorsListing {
  /** The global switch, `mcp_enabled`. */
  enabled: boolean
  /** Builtin rows first, then module rows, then custom rows. */
  servers: McpConnector[]
  modules: McpModule[]
  /** The most custom connectors the server keeps. */
  max_custom: number
}

/** What an address offers, before anything is saved. */
export interface McpProbe {
  url: string
  host: string
  /**
   * `oauth` when it asked for a browser sign-in it describes, `auto` when it
   * only gives apps their own access with a client ID and secret, `header`
   * when it refused without either.
   */
  detected: McpAuthMethod
  /** OpenAlgo can register itself with its sign-in server. */
  registration: boolean
  /** Its sign-in server takes a client ID metadata document. */
  client_id_metadata_document: boolean
  /** Its sign-in server gives apps their own access with a client ID and secret. */
  client_credentials: boolean
  /** OpenAlgo is at a public https address, where a sign-in server can read its client document. */
  client_document_ready: boolean
  /** The server's own name, else its host. */
  name: string
  server_info: McpServerInfo
}

/** The trader's own OAuth client, created at the service. */
export interface McpOwnClient {
  id: string
  secret?: string
}

/** A new custom connector, tested before it is saved. */
export interface McpConnectorAdd {
  url: string
  title: string
  description?: string
  use_for?: string
  /** Header name to value. With `header`, one of them carries the key. */
  headers: Record<string, string>
  auth_method: McpAuthMethod
  /** `oauth` only: save it now and sign in when the agent first needs it. */
  sign_in_later?: boolean
  /**
   * `oauth`: the trader's own client in place of OpenAlgo registering itself.
   * `auto`: the client ID and secret OpenAlgo gets its access with.
   */
  client?: McpOwnClient
  /** `oauth` only: sign in as OpenAlgo's published client (its client ID metadata document). */
  client_id_metadata_document?: boolean
}

/** A new way for a custom connector to sign in, kept only once it works. */
export interface McpSignInChange {
  auth_method: McpAuthMethod
  /** `header`: header name to a new value, or `true` to keep the saved one. */
  headers?: Record<string, string | true>
  client?: McpOwnClient
  /** `oauth` only: sign in as OpenAlgo's published client. */
  client_id_metadata_document?: boolean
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

export interface McpConnectorPatch {
  /** Switching a custom row on is refused unless `test_current`; switching a module row on runs its test first. */
  enabled?: boolean
  /** Tool name to a permission, or null to put it back on the default. Tools left out keep theirs. */
  permissions?: Record<string, McpPermission | null>
  default_permission?: McpPermission
  /** Module rows with header auth: the trader's value, which runs the test; null removes it and switches the row off. */
  header_value?: string | null
  /** "Show its views in chat". */
  show_views?: boolean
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

export type McpSignInState = 'waiting' | 'succeeded' | 'failed' | 'cancelled' | 'expired'

/** A sign-in started from this browser session. */
export interface McpSignInStatus {
  flow_id: string
  state: McpSignInState
  /** The server's sign-in page while `waiting`, else null. */
  authorization_url: string | null
  /** ISO 8601. A waiting sign-in ends then. */
  expires_at: string
  /** A sentence for the trader when it failed, else null. */
  message: string | null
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

/** The icon route for a custom connector key, or null for anything that is not one. */
export function connectorIconPath(key: string | null | undefined): string | null {
  return key && MCP_KEY_PATTERN.test(key) ? `${MCP_BASE}/servers/${key}/icon` : null
}

export type ConnectorPageKind = 'module' | 'custom'

/** A connector's page in Agent settings: its module's page, or its own for a custom one. */
export function connectorPagePath(
  connector: Pick<McpConnector, 'source' | 'key' | 'module_slug'>
): string {
  if (connector.source !== 'custom' && connector.module_slug)
    return `/agent/config/connectors/module/${connector.module_slug}`
  return `/agent/config/connectors/custom/${connector.key}`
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

function permissionOrNull(value: unknown): McpPermission | null {
  return value === 'allow' || value === 'ask' || value === 'block' ? value : null
}

function booleanOrNull(value: unknown): boolean | null {
  return typeof value === 'boolean' ? value : null
}

function groupOf(raw: Raw, access: McpToolAccess | null, readOnly: boolean | null) {
  if (raw.group === 'read' || raw.group === 'write') return raw.group
  const reads = access ? access === 'read' : readOnly === true
  return reads ? 'read' : 'write'
}

function normalizeTool(value: unknown): McpConnectorTool | null {
  const raw: Raw = typeof value === 'string' ? { name: value } : record(value)
  const name = text(raw.name)
  if (!name) return null
  const access = raw.access === 'read' || raw.access === 'write' ? raw.access : null
  const readOnly = booleanOrNull(raw.read_only_hint)
  return {
    name,
    title: text(raw.title),
    access,
    description: text(raw.description),
    read_only_hint: readOnly,
    destructive_hint: booleanOrNull(raw.destructive_hint),
    group: groupOf(raw, access, readOnly),
    permission: permissionOrNull(raw.permission) ?? 'ask',
    own_permission: permissionOrNull(raw.own_permission),
    locked: textOrNull(raw.locked),
  }
}

function normalizeUnavailable(value: unknown): McpUnavailableTool[] {
  if (!Array.isArray(value)) return []
  return value.flatMap((entry) => {
    const raw = record(entry)
    const name = text(raw.name)
    return name ? [{ name, title: text(raw.title) }] : []
  })
}

/** An https address with no user name or password in it, else null. */
export function httpsLink(value: string | null | undefined): string | null {
  if (!value) return null
  try {
    const url = new URL(value)
    return url.protocol === 'https:' && !url.username && !url.password ? url.href : null
  } catch {
    return null
  }
}

const NO_SERVER_INFO: McpServerInfo = {
  name: '',
  title: '',
  version: '',
  description: '',
  website_url: null,
  website_host: null,
  has_icon: false,
}

function normalizeServerInfo(value: unknown): McpServerInfo | null {
  if (!value || typeof value !== 'object') return null
  const raw = record(value)
  const website = httpsLink(textOrNull(raw.website_url))
  return {
    name: text(raw.name),
    title: text(raw.title),
    version: text(raw.version),
    description: text(raw.description),
    website_url: website,
    website_host: website ? (textOrNull(raw.website_host) ?? new URL(website).hostname) : null,
    has_icon: raw.has_icon === true,
  }
}

function normalizeAuthMethod(value: unknown): McpAuthMethod | null {
  return value === 'oauth' || value === 'auto' || value === 'header' || value === 'none'
    ? value
    : null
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

const OAUTH_STATES: ReadonlySet<string> = new Set(['none', 'needs_sign_in', 'signed_in', 'expired'])

function normalizeOAuth(value: unknown): McpConnectorOAuth | null {
  const raw = record(value)
  const state = raw.state
  return typeof state === 'string' && OAUTH_STATES.has(state)
    ? { state: state as McpConnectorOAuthState, ended_at: textOrNull(raw.ended_at) }
    : null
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
    host: text(raw.host) || hostOf(text(raw.url)),
    enabled: raw.enabled === true,
    status: raw.status === 'unavailable' || raw.unavailable === true ? 'unavailable' : 'available',
    status_message: textOrNull(raw.status_message),
    vendor: textOrNull(raw.vendor ?? raw.provider),
    module_slug: source === 'custom' ? null : textOrNull(raw.module_slug),
    has_logo: source === 'module' && raw.has_logo === true,
    logo_notice: textOrNull(raw.logo_notice),
    data_disclaimer: textOrNull(raw.data_disclaimer),
    terms_url: textOrNull(raw.terms_url),
    privacy_url: textOrNull(raw.privacy_url),
    auth: normalizeAuth(raw.auth),
    headers: normalizeHeaders(raw),
    tools: normalizeTools(Array.isArray(raw.tools) ? raw.tools : raw.last_test_tools),
    unavailable_tools: normalizeUnavailable(raw.unavailable_tools),
    default_permission: permissionOrNull(raw.default_permission),
    last_test_ok: typeof raw.last_test_ok === 'boolean' ? raw.last_test_ok : null,
    last_tested_at: textOrNull(raw.last_tested_at),
    last_test_message: textOrNull(raw.last_test_message),
    test_current: raw.test_current === true,
    oauth: normalizeOAuth(raw.oauth),
    auth_method: source === 'custom' ? normalizeAuthMethod(raw.auth_method) : null,
    server_info: source === 'custom' ? normalizeServerInfo(raw.server_info) : null,
    has_views: raw.has_views === true,
    show_views: raw.show_views !== false,
  }
}

function hostOf(url: string): string {
  try {
    return new URL(url).hostname
  } catch {
    return ''
  }
}

function normalizeHighlights(value: unknown): McpModuleHighlight[] {
  if (!Array.isArray(value)) return []
  return value.flatMap((entry) => {
    const item = record(entry)
    const title = text(item.title)
    return title ? [{ title, text: text(item.text) }] : []
  })
}

function normalizeModule(value: unknown): McpModule | null {
  const raw = record(value)
  const slug = text(raw.slug)
  if (!MODULE_SLUG.test(slug)) return null
  return {
    slug,
    name: text(raw.name) || text(raw.vendor) || slug,
    vendor: text(raw.vendor),
    summary: text(raw.summary),
    description: text(raw.description),
    highlights: normalizeHighlights(raw.highlights),
    category: textOrNull(raw.category),
    homepage: httpsLink(textOrNull(raw.homepage)),
    version: text(raw.version),
    terms_url: httpsLink(textOrNull(raw.terms_url)),
    privacy_url: httpsLink(textOrNull(raw.privacy_url)),
    data_disclaimer: textOrNull(raw.data_disclaimer),
    has_logo: raw.has_logo === true,
    logo_notice: textOrNull(raw.logo_notice),
    keys: strings(raw.keys),
    hosts: strings(raw.hosts),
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
  const modules = (Array.isArray(listing.modules) ? listing.modules : [])
    .map(normalizeModule)
    .filter((module): module is McpModule => module !== null)
  return {
    enabled: listing.enabled === true,
    servers,
    modules,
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

function normalizeProbe(value: unknown): McpProbe {
  const raw = record(record(value).data)
  return {
    url: text(raw.url),
    host: text(raw.host),
    detected: normalizeAuthMethod(raw.detected) ?? 'none',
    registration: raw.registration === true,
    client_id_metadata_document: raw.client_id_metadata_document === true,
    client_credentials: raw.client_credentials === true,
    client_document_ready: raw.client_document_ready === true,
    name: text(raw.name) || text(raw.host),
    server_info: normalizeServerInfo(raw.server_info) ?? NO_SERVER_INFO,
  }
}

/** What an address offers. Saves nothing. */
export async function probeMcpServer(url: string): Promise<McpProbe> {
  const response = await webClient.post(`${MCP_BASE}/probe`, { url })
  return normalizeProbe(response.data)
}

/** Add a connector that signs in with a key, not at all, or later: tested first, then saved on. */
export async function addMcpConnector(body: McpConnectorAdd): Promise<McpConnector | null> {
  const response = await webClient.post(`${MCP_BASE}/servers`, body)
  return connectorFrom(response.data)
}

export interface McpNewSignIn {
  /** The key the connector will be saved under. */
  key: string
  sign_in: McpSignInStatus
}

function newSignInUrl(flowId: string): string {
  return `${MCP_BASE}/sign-ins/${encodeURIComponent(flowId)}`
}

/** Sign a new OAuth connector in before it is saved. Open `sign_in.authorization_url` in a new tab. */
export async function startNewMcpSignIn(body: McpConnectorAdd): Promise<McpNewSignIn> {
  const response = await webClient.post(`${MCP_BASE}/sign-ins`, body)
  const data = record(record(response.data).data)
  return { key: text(data.key), sign_in: normalizeSignIn({ data: data.sign_in }) }
}

/** Save a new connector once its sign-in finished and it answered. */
export async function finishNewMcpSignIn(flowId: string): Promise<McpConnector | null> {
  const response = await webClient.post(newSignInUrl(flowId))
  return connectorFrom(response.data)
}

/** Stop a new connector's sign-in. Nothing was saved. */
export async function cancelNewMcpSignIn(flowId: string): Promise<void> {
  await webClient.delete(newSignInUrl(flowId))
}

/** Change how a custom connector signs in, once the new way works. */
export async function changeMcpSignIn(
  key: string,
  body: McpSignInChange
): Promise<McpConnector | null> {
  const response = await webClient.put(`${serverUrl(key)}/auth`, body)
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

const SIGN_IN_STATES: ReadonlySet<string> = new Set([
  'waiting',
  'succeeded',
  'failed',
  'cancelled',
  'expired',
])

function isLoopbackHost(host: string): boolean {
  return host === '127.0.0.1' || host === 'localhost' || host === '[::1]'
}

/**
 * A sign-in page the browser may open: https, or http on this computer, with
 * no user name or password in it. Anything else is null.
 */
export function signInPageLink(value: string | null | undefined): string | null {
  if (!value) return null
  let url: URL
  try {
    url = new URL(value)
  } catch {
    return null
  }
  if (url.username || url.password) return null
  const allowed =
    url.protocol === 'https:' || (url.protocol === 'http:' && isLoopbackHost(url.hostname))
  return allowed ? url.href : null
}

function normalizeSignIn(value: unknown): McpSignInStatus {
  const raw = record(record(value).data)
  const state = text(raw.state)
  return {
    flow_id: text(raw.flow_id),
    state: SIGN_IN_STATES.has(state) ? (state as McpSignInState) : 'failed',
    authorization_url: signInPageLink(textOrNull(raw.authorization_url)),
    expires_at: text(raw.expires_at),
    message: textOrNull(raw.message),
  }
}

function signInUrl(key: string, flowId?: string): string {
  const base = `${serverUrl(key)}/sign-in`
  return flowId ? `${base}/${encodeURIComponent(flowId)}` : base
}

/** Start signing a custom connector in. Open `authorization_url` in a new tab. */
export async function startMcpSignIn(key: string): Promise<McpSignInStatus> {
  const response = await webClient.post(signInUrl(key))
  return normalizeSignIn(response.data)
}

export async function getMcpSignInStatus(key: string, flowId: string): Promise<McpSignInStatus> {
  const response = await webClient.get(signInUrl(key, flowId))
  return normalizeSignIn(response.data)
}

export async function cancelMcpSignIn(key: string, flowId: string): Promise<McpSignInStatus> {
  const response = await webClient.delete(signInUrl(key, flowId))
  return normalizeSignIn(response.data)
}

/** Forget a connector's sign-in, revoking it where its server offers that. */
export async function signOutMcpConnector(key: string): Promise<McpConnector | null> {
  const response = await webClient.post(`${serverUrl(key)}/sign-out`)
  return connectorFrom(response.data)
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

/** The `BroadcastChannel` a finished sign-in's page posts on, so a waiting page checks at once. */
export const MCP_SIGN_IN_CHANNEL = 'openalgo-mcp-sign-in'

export const mcpQueryKeys = {
  list: () => agentQueryKeys.mcp(),
  signIn: (key: string, flowId: string) =>
    [...agentQueryKeys.all, 'mcp-sign-in', key, flowId] as const,
  probe: (url: string) => [...agentQueryKeys.all, 'mcp-probe', url] as const,
}
