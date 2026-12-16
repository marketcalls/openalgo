// Partly ported from OpenMausBot (shared/app-frame/csp.ts, shared/app-frame/document.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: connector views only, OpenAlgo's own origin is never a declared host, the policy leads a page written into a frame.

/**
 * What a connector's view may load and reach, and the page the frame writes.
 *
 * The MCP Apps construction from the page's `_meta.ui.csp`: `resourceDomains`
 * may serve its scripts, styles, fonts, images and media, `connectDomains` may
 * be fetched; nothing else, and `'none'` when a list is empty. `frameDomains`
 * and `baseUriDomains` are ignored, a further restriction the spec allows.
 *
 * Security invariants:
 * - The policy names neither `'self'` nor OpenAlgo's own origin, so a view can
 *   never reach OpenAlgo's API or agent routes, whatever its page declared.
 * - No byte of the page precedes the policy: a leading byte order mark,
 *   whitespace, comments and the page's own doctype are stripped first.
 */

export const APP_DOMAIN_LIMIT = 64
const REFUSED_SHOWN_CHARS = 120

const LABEL = '[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
const DOTTED_HOST = new RegExp(`^(?:${LABEL}\\.)+${LABEL}$`)
const PORT = /^(?:[1-9]\d{0,4})$/
const LOOPBACK_HOSTS = new Set(['localhost', '127.0.0.1'])

export interface AppDomainFilter {
  websockets: boolean
  /**
   * Keeps http://localhost and http://127.0.0.1 (any port), and with websockets
   * their ws:// forms: only for a connector on this computer.
   */
  loopback: boolean
  /** OpenAlgo's own origin, never kept. */
  own: string
}

export interface AppNetwork {
  connect: string[]
  resources: string[]
  /** Hosts the page asked for and was refused, as it named them. */
  refused: string[]
}

function hostOf(origin: string): { scheme: string; host: string; port: string } | null {
  try {
    const url = new URL(origin)
    return { scheme: url.protocol.slice(0, -1), host: url.hostname, port: url.port }
  } catch {
    return null
  }
}

/** Every name of this computer's loopback address, which all reach the same server. */
const LOOPBACK_NAMES = new Set(['localhost', '127.0.0.1', '[::1]', '::1'])
const DEFAULT_PORTS: Record<string, string> = { http: '80', ws: '80', https: '443', wss: '443' }

function machine(host: string): string {
  return LOOPBACK_NAMES.has(host) ? 'localhost' : host
}

/** Whether a host the page declared would match OpenAlgo's own origin, under any loopback name. */
function namesOwnOrigin(host: string, port: string | undefined, own: string): boolean {
  const self = hostOf(own)
  if (!self) return false
  const mine = machine(self.host)
  const bare = machine(host.startsWith('*.') ? host.slice(2) : host)
  const sameHost = host.startsWith('*.')
    ? mine === bare || mine.endsWith(`.${bare}`)
    : mine === machine(host)
  const ownPort = self.port || DEFAULT_PORTS[self.scheme]
  return sameHost && (port === undefined || port === ownPort)
}

/**
 * One declared host, normalised, or null when it is refused.
 *
 * Refuses a path, a query, a fragment, a quote, a semicolon, a comma or
 * whitespace, `*` alone, a wildcard anywhere but the leftmost label, user info,
 * a host without a dot (outside the loopback rule), and OpenAlgo's own origin.
 */
export function normalizeAppDomain(entry: string, filter: AppDomainFilter): string | null {
  if (entry.length > 300 || /[\s'";,\\]/.test(entry)) return null
  const match = /^([a-z][a-z0-9+.-]*):\/\/([^/?#@]+?)(?::(\d+))?\/?$/i.exec(entry)
  if (!match) return null
  const scheme = match[1].toLowerCase()
  const host = match[2].toLowerCase()
  const port = match[3]
  if (port !== undefined && (!PORT.test(port) || Number(port) > 65535)) return null
  if (namesOwnOrigin(host, port, filter.own)) return null
  const suffix = port !== undefined ? `:${port}` : ''
  if (scheme === 'http' || (scheme === 'ws' && filter.websockets)) {
    if (!filter.loopback || !LOOPBACK_HOSTS.has(host)) return null
    return `${scheme}://${host}${suffix}`
  }
  if (scheme !== 'https' && !(scheme === 'wss' && filter.websockets)) return null
  const bare = host.startsWith('*.') ? host.slice(2) : host
  if (!DOTTED_HOST.test(bare)) return null
  return `${scheme}://${host}${suffix}`
}

function shown(entry: string): string {
  const flat = [...entry]
    .map((char) => (char.charCodeAt(0) < 32 || char.charCodeAt(0) === 127 ? ' ' : char))
    .join('')
    .trim()
  return flat.length > REFUSED_SHOWN_CHARS ? `${flat.slice(0, REFUSED_SHOWN_CHARS - 3)}...` : flat
}

export function filterAppDomains(
  list: unknown,
  filter: AppDomainFilter
): { kept: string[]; refused: string[] } {
  const kept = new Set<string>()
  const refused: string[] = []
  if (!Array.isArray(list)) return { kept: [], refused }
  for (const entry of list) {
    if (typeof entry !== 'string') continue
    const normal = normalizeAppDomain(entry, filter)
    if (normal && kept.has(normal)) continue
    if (normal && kept.size < APP_DOMAIN_LIMIT) kept.add(normal)
    else refused.push(shown(entry))
  }
  return { kept: [...kept], refused }
}

/** The hosts a page may load from and reach, after the filter. */
export function appNetwork(
  declared: { connect: unknown; resources: unknown },
  options: { loopback: boolean; own: string }
): AppNetwork {
  const connect = filterAppDomains(declared.connect, { ...options, websockets: true })
  const resources = filterAppDomains(declared.resources, { ...options, websockets: false })
  return {
    connect: connect.kept,
    resources: resources.kept,
    refused: [...connect.refused, ...resources.refused],
  }
}

/** The policy of a view's page. No `'self'`: the frame's origin is opaque. */
export function appCsp(network: {
  connect: readonly string[]
  resources: readonly string[]
}): string {
  const loads = network.resources.length ? ` ${network.resources.join(' ')}` : ''
  const reaches = network.connect.length ? network.connect.join(' ') : "'none'"
  return [
    "default-src 'none'",
    `script-src 'unsafe-inline' 'unsafe-eval' 'wasm-unsafe-eval'${loads}`,
    `style-src 'unsafe-inline'${loads}`,
    `font-src data:${loads}`,
    `img-src data: blob:${loads}`,
    `media-src data: blob:${loads}`,
    `connect-src ${reaches}`,
    'worker-src blob:',
    "frame-src 'none'",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'none'",
  ].join('; ')
}

const CSP_META_PREFIX = '<!DOCTYPE html><meta http-equiv="Content-Security-Policy" content="'

function escapeAttribute(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/"/g, '&quot;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
}

/** An unterminated comment swallows the rest, as a browser's parser would. */
export function stripDocumentPreamble(html: string): string {
  let rest = html
  for (;;) {
    const before = rest
    rest = rest.replace(/^[﻿\s]+/, '')
    if (rest.startsWith('<!--')) {
      const end = rest.indexOf('-->', 4)
      rest = end === -1 ? '' : rest.slice(end + 3)
    } else if (/^<[!?]/.test(rest)) {
      const end = rest.indexOf('>')
      rest = end === -1 ? '' : rest.slice(end + 1)
    }
    if (rest === before) return rest
  }
}

/** The page a view's frame writes: its policy first, then the page as the connector sent it. */
export function viewDocument(html: string, csp: string): string {
  return `${CSP_META_PREFIX}${escapeAttribute(csp)}">${stripDocumentPreamble(html)}`
}
