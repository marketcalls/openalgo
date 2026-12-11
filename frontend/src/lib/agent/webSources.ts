/**
 * Pages a view cites with `WebSources`, and the one way a view opens one.
 *
 * Security invariants:
 *
 * - `render_ui` accepts a citation only for a page this turn's web search,
 *   research or page reads returned or opened (`services/agent/web_sources.py`).
 * - A view never fetches a page or its favicon. A cited page opens only when
 *   the trader clicks it, through the view's `onAction`, in a new tab with no
 *   opener and no referrer, and only an http or https address with no user
 *   name or password that the view itself cites.
 */

/** A cited page as a view shows it. */
export interface WebPage {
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

function unsafe(url: string): boolean {
  if (UNSAFE.test(url)) return true
  for (let index = 0; index < url.length; index += 1) {
    const code = url.charCodeAt(index)
    if (code < 0x20 || code === 0x7f) return true
  }
  return false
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
  if (parsed.username || parsed.password || !parsed.hostname) return null
  const domain = parsed.hostname.toLowerCase().replace(/^www\./, '')
  const named = typeof title === 'string' ? title.replace(/\s+/g, ' ').trim() : ''
  return { url, title: named.slice(0, MAX_TITLE) || domain, domain }
}

/** Open a cited page in a new tab with no opener and no referrer. */
export function openWebPage(page: WebPage): void {
  window.open(page.url, '_blank', 'noopener,noreferrer')
}
