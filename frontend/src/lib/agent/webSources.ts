/**
 * Pages a view cites with `WebSources`, and the one way a view opens one.
 *
 * Security invariants:
 *
 * - `render_ui` accepts a citation only for a page this turn's web search,
 *   research or page reads returned or opened (`services/agent/web_sources.py`),
 *   and sends the addresses it accepted with the view. The browser lists and
 *   opens only those exact addresses, whatever else the markup builds.
 * - A view never fetches a page or its favicon. A cited page opens only when
 *   the trader clicks it, through the view's `onAction`, in a new tab with no
 *   opener and no referrer, and only a public http or https address with no
 *   user name or password.
 */

/** A cited page as a view shows it. */
export interface WebPage {
  /** The address as the view cited it, which the server's list must hold. */
  cited: string
  /** The address the browser parsed, which is what is shown and opened. */
  url: string
  title: string
  domain: string
}

/**
 * The action type a cited page's click raises. Markup can name it too, so the
 * host opens only a page the view cites.
 */
export const OPEN_WEB_PAGE = 'OpenWebPage'

const MAX_URL = 2048
const MAX_TITLE = 160
const UNSAFE = /[\s"'<>`\\]/
/** Bidirectional overrides, zero-width marks and other invisible format characters. */
const FORMAT = /\p{Cf}/u
const LOCAL_NAMES = /(^|\.)(localhost|local|internal|home\.arpa)$/

function unsafe(url: string): boolean {
  if (UNSAFE.test(url) || FORMAT.test(url)) return true
  for (let index = 0; index < url.length; index += 1) {
    const code = url.charCodeAt(index)
    if (code < 0x20 || code === 0x7f) return true
  }
  return false
}

function privateV4(host: string): boolean {
  const parts = host.split('.')
  if (parts.length !== 4 || parts.some((part) => !/^\d{1,3}$/.test(part))) return false
  const [a, b] = parts.map(Number)
  return (
    a === 0 ||
    a === 10 ||
    a === 127 ||
    (a === 100 && b >= 64 && b <= 127) ||
    (a === 169 && b === 254) ||
    (a === 172 && b >= 16 && b <= 31) ||
    (a === 192 && b === 168) ||
    a >= 224
  )
}

function privateV6(host: string): boolean {
  if (!host.startsWith('[')) return false
  const address = host.slice(1, -1).toLowerCase()
  if (address === '::' || address === '::1') return true
  if (address.startsWith('::ffff:')) return true
  return /^(fc|fd|fe[89ab])/.test(address)
}

/** Whether a host is this machine, a private network or the app itself. */
function notPublic(parsed: URL): boolean {
  const host = parsed.hostname.toLowerCase()
  if (LOCAL_NAMES.test(host) || privateV4(host) || privateV6(host)) return true
  return typeof window !== 'undefined' && parsed.host.toLowerCase() === window.location.host
}

/**
 * A cited page, checked.
 *
 * @param value - `{url, title}` as a view wrote it.
 * @returns The page, or null when its address may not be opened.
 */
export function webPage(value: unknown): WebPage | null {
  if (typeof value !== 'object' || value === null) return null
  const { url, title } = value as { url?: unknown; title?: unknown }
  if (typeof url !== 'string' || url.length === 0 || url.length > MAX_URL || unsafe(url)) {
    return null
  }
  let parsed: URL
  try {
    parsed = new URL(url)
  } catch {
    return null
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return null
  if (parsed.username || parsed.password || !parsed.hostname || notPublic(parsed)) return null
  const domain = parsed.hostname.toLowerCase().replace(/^www\./, '')
  const named = typeof title === 'string' ? title.replace(/\s+/g, ' ').trim() : ''
  return { cited: url, url: parsed.href, title: named.slice(0, MAX_TITLE) || domain, domain }
}

/** Open a cited page in a new tab with no opener and no referrer. */
export function openWebPage(page: WebPage): void {
  window.open(page.url, '_blank', 'noopener,noreferrer')
}
