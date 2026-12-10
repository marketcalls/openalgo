import {
  type ConnectorPageKind,
  connectorPagePath,
  type McpConnector,
  type McpConnectorsListing,
  type McpModule,
} from '@/api/agentMcp'

/** One card on the connectors page: a module with its servers, or one custom connector. */
export interface ConnectorEntry {
  kind: ConnectorPageKind
  /** The module slug, or the custom connector's key. */
  name: string
  title: string
  /** "By <vendor>", or "Custom connector · <host>". */
  subline: string
  /** A reviewed vendor module, not OpenAlgo's own servers or one the trader added. */
  reviewed: boolean
  summary: string
  servers: McpConnector[]
  module: McpModule | null
  /** Shown under Added; otherwise under Available. */
  added: boolean
  path: string
}

export type ConnectorBadgeTone = 'ready' | 'attention' | 'muted'

export interface ConnectorBadge {
  tone: ConnectorBadgeTone
  text: string
}

export const CONNECTORS_PATH = '/agent/config/connectors'

/** A path the chat or the inbox may link to: a connector's page, and nothing else. */
const CONNECTOR_PAGE = /^\/agent\/config\/connectors\/(?:module|custom)\/[a-z][a-z0-9_]{1,31}$/

/** The page of a connector by kind and name; see {@link isConnectorPage}. */
export function connectorPagePathFor(kind: ConnectorPageKind, name: string): string {
  return `${CONNECTORS_PATH}/${kind}/${name}`
}

export function isConnectorPage(path: unknown): path is string {
  return typeof path === 'string' && CONNECTOR_PAGE.test(path)
}

function keySaved(connector: McpConnector): boolean {
  const auth = connector.auth
  return (
    auth.type === 'header' &&
    connector.headers.some(
      (header) => header.name.toLowerCase() === auth.header_name.toLowerCase() && header.set
    )
  )
}

function moduleEntry(module: McpModule, servers: McpConnector[]): ConnectorEntry {
  const builtin = servers.some((server) => server.source === 'builtin')
  return {
    kind: 'module',
    name: module.slug,
    title: module.name,
    subline: `By ${module.vendor || module.name}`,
    reviewed: !builtin,
    summary: module.summary || module.description,
    servers,
    module,
    added: servers.some((server) => server.enabled || keySaved(server)),
    path: `${CONNECTORS_PATH}/module/${module.slug}`,
  }
}

function customEntry(connector: McpConnector): ConnectorEntry {
  return {
    kind: 'custom',
    name: connector.key,
    title: connector.title,
    subline: `Custom connector · ${connector.host || 'no address'}`,
    reviewed: false,
    summary: connector.description || connector.server_info?.description || '',
    servers: [connector],
    module: null,
    added: true,
    path: connectorPagePath(connector),
  }
}

/** Every card, modules first in listing order, then the trader's own. */
export function connectorEntries(listing: McpConnectorsListing): ConnectorEntry[] {
  const modules = listing.modules.flatMap((module) => {
    const servers = listing.servers.filter(
      (server) => server.source !== 'custom' && server.module_slug === module.slug
    )
    return servers.length > 0 ? [moduleEntry(module, servers)] : []
  })
  const customs = listing.servers.filter((server) => server.source === 'custom').map(customEntry)
  return [...modules, ...customs]
}

/** The card a page address names, or null. */
export function entryAt(
  listing: McpConnectorsListing,
  kind: string | undefined,
  name: string | undefined
): ConnectorEntry | null {
  return (
    connectorEntries(listing).find((entry) => entry.kind === kind && entry.name === name) ?? null
  )
}

export function matchesSearch(entry: ConnectorEntry, query: string): boolean {
  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean)
  if (words.length === 0) return true
  const haystack = [
    entry.title,
    entry.subline,
    entry.summary,
    entry.module?.vendor ?? '',
    entry.module?.category ?? '',
    ...entry.servers.map((server) => `${server.title} ${server.host}`),
  ]
    .join(' ')
    .toLowerCase()
  return words.every((word) => haystack.includes(word))
}

/** The sign-in a custom connector needs before it can answer, or null. */
export function signInNeeded(connector: McpConnector): 'needs_sign_in' | 'expired' | null {
  const state = connector.oauth?.state
  return state === 'needs_sign_in' || state === 'expired' ? state : null
}

/** The one badge on a card or a page header. */
export function entryBadge(entry: ConnectorEntry): ConnectorBadge {
  const expired = entry.servers.some((server) => server.oauth?.state === 'expired')
  if (expired) return { tone: 'attention', text: 'Sign-in expired' }
  if (entry.servers.some((server) => server.oauth?.state === 'needs_sign_in'))
    return { tone: 'attention', text: 'Needs sign-in' }
  const on = entry.servers.filter((server) => server.enabled)
  if (on.length === 0) return { tone: 'muted', text: entry.added ? 'Off' : 'Not added' }
  if (on.some((server) => server.status === 'unavailable'))
    return { tone: 'attention', text: 'Paused' }
  if (on.some((server) => server.last_test_ok === false))
    return { tone: 'attention', text: 'Failing' }
  return { tone: 'ready', text: 'Added' }
}

/** Why Try in chat cannot be used yet, or null when it can. */
export function notReadyReason(entry: ConnectorEntry): string | null {
  const badge = entryBadge(entry)
  switch (badge.text) {
    case 'Sign-in expired':
      return 'Reconnect it first: OpenAlgo lost access.'
    case 'Needs sign-in':
      return 'Sign in first.'
    case 'Off':
    case 'Not added':
      return 'Switch it on first.'
    case 'Paused':
      return 'It is paused after not answering. Try again in a minute.'
    case 'Failing':
      return 'Its last test failed. Test it again first.'
    default:
      return null
  }
}

/** The sentence a connector's page shows about its connection. */
export function connectionSentence(connector: McpConnector): string {
  const sign = signInNeeded(connector)
  if (sign === 'expired')
    return `OpenAlgo lost access to ${connector.title}: its sign-in stopped working. Reconnect to use it again.`
  if (sign === 'needs_sign_in')
    return `${connector.title} needs you to sign in before the agent can use it.`
  if (!connector.enabled) {
    if (connector.source === 'module' && connector.auth.type === 'header' && !keySaved(connector))
      return `Off. Save your ${connector.auth.label} on the Configuration tab to switch it on.`
    if (connector.source === 'custom' && !connector.test_current)
      return connector.last_test_ok === false && connector.last_test_message
        ? `${connector.last_test_message} It stays off until a test passes.`
        : 'Off until a test passes. Test the connection, then switch it on.'
    return 'Off. The agent does not use it.'
  }
  if (connector.status === 'unavailable')
    return (
      connector.status_message ??
      `${connector.title} is not answering right now. The agent carries on without it and tries again later.`
    )
  const tools = connector.tools.length === 1 ? '1 tool' : `${connector.tools.length} tools`
  return `On. The agent can use ${tools}, as the Permissions tab sets them.`
}

/** How OpenAlgo proves who it is to these servers, in a few words. */
export function authorizationText(servers: McpConnector[]): string {
  if (servers.some((server) => server.auth_method === 'auto'))
    return 'Auto-connect with its own client ID'
  if (servers.some((server) => server.auth_method === 'oauth' || server.oauth))
    return 'Sign-in required'
  if (servers.some((server) => server.auth.type === 'header' || server.auth_method === 'header'))
    return 'A key in a header'
  return 'No sign-in needed'
}
