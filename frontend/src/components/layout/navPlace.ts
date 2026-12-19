import { navGroups, navSection } from '@/config/navigation'
import { getPageTitle } from '@/hooks/usePageTitle'
import { tools } from '@/lib/tools'

const NAV_ENTRIES = navGroups.flatMap((group) => group.items)

/** The pages the Tools hub lists, which the rail draws under Tools. */
export const TOOL_HREFS = tools.map((tool) => tool.href)

/**
 * Trails the boards draw that the navigation cannot give, outermost first:
 * a page outside its section's path (Telegram under Alerts, Health under
 * Logs), a rail group before the page (Data), or more than one level. A page
 * listed here shows exactly these parents; any other page takes its one
 * parent from the navigation.
 */
const PAGE_PARENTS: Record<string, readonly string[]> = {
  '/search': ['Data', 'Search'],
  '/search/token': ['Data'],
  '/master-contract': ['Data'],
  '/historify': ['Data'],
  '/historify/charts': ['Data', 'Historify'],
  '/portfolio-backtester/results': ['Portfolio Backtester'],
  '/tradingview': ['Platforms'],
  '/gocharting': ['Platforms'],
  '/chartink': ['Platforms'],
  '/chartink/new': ['Platforms', 'Chartink Strategies'],
  '/telegram': ['Alerts'],
  '/telegram/config': ['Alerts', 'Telegram Bot'],
  '/telegram/users': ['Alerts', 'Telegram Bot'],
  '/telegram/analytics': ['Alerts', 'Telegram Bot'],
  '/whatsapp': ['Alerts'],
  '/slack': ['Alerts'],
  '/discord': ['Alerts'],
  '/analyzer': ['Logs'],
  '/health': ['Logs'],
}

const DYNAMIC_PARENTS: Array<{ pattern: RegExp; parents: readonly string[] }> = [
  { pattern: /^\/historify\/charts\/[^/]+$/, parents: ['Data', 'Historify'] },
  // The board puts the strategy's name after this once it has loaded; the
  // name is the page's data, so the trail here is what shows before it.
  { pattern: /^\/chartink\/[^/]+\/configure$/, parents: ['Chartink Strategies'] },
]

function listedParents(pathname: string): readonly string[] | undefined {
  return (
    PAGE_PARENTS[pathname] ?? DYNAMIC_PARENTS.find(({ pattern }) => pattern.test(pathname))?.parents
  )
}

/**
 * Shorter titles for the phone bar, which leaves about 214 px for the title,
 * too little for "TradingView Configuration". The chartink-platforms boards
 * draw these on phones (brief section 0.2, phone column); the browser tab and
 * the bar from 768 up keep the full title.
 */
const PHONE_TITLES: Record<string, string> = {
  '/platforms': 'Platforms',
  '/tradingview': 'TradingView',
  '/gocharting': 'GoCharting',
  '/chartink/new': 'New Chartink Strategy',
}

const DYNAMIC_PHONE_TITLES: Array<{ pattern: RegExp; title: string }> = [
  { pattern: /^\/chartink\/[^/]+\/configure$/, title: 'Configure Chartink' },
]

function phoneTitleOf(pathname: string): string | undefined {
  return (
    PHONE_TITLES[pathname] ??
    DYNAMIC_PHONE_TITLES.find(({ pattern }) => pattern.test(pathname))?.title
  )
}

/**
 * The top bar's title and the parents shown before it, outermost first. The
 * title comes from the same map as the browser tab; a page that map does not
 * name takes its navigation label or its Tools hub title (decision 17), so
 * the bar never reads a bare "OpenAlgo" where a label exists. `phoneTitle`,
 * set for a few pages only, replaces the title below 768.
 */
export function pageHeading(pathname: string): {
  title: string
  phoneTitle?: string
  parents: readonly string[]
} {
  const section = navSection(pathname, NAV_ENTRIES, TOOL_HREFS)
  let title = getPageTitle(pathname)
  if (title === 'OpenAlgo') {
    const tool =
      tools.find((candidate) => candidate.href === pathname) ??
      tools.find((candidate) => pathname.startsWith(`${candidate.href}/`))
    title =
      NAV_ENTRIES.find((item) => item.href === pathname)?.label ??
      tool?.title ??
      section?.label ??
      title
  }
  const phoneTitle = phoneTitleOf(pathname)
  const listed = listedParents(pathname)
  if (listed) return { title, phoneTitle, parents: listed }
  const parent =
    section && section.href !== pathname && section.label !== title ? section.label : undefined
  return { title, phoneTitle, parents: parent ? [parent] : [] }
}
