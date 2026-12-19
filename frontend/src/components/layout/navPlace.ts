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
 * The titles the boards draw in the top bar where they differ from the
 * browser tab's (usePageTitle). The tab keeps its own words; only the bar
 * reads these, so a board name never reaches document.title.
 */
const BAR_TITLES: Record<string, string> = {
  '/dashboard': 'Trading Dashboard',
  '/holdings': 'Investor Summary',
  '/search': 'Search Results',
  '/search/token': 'Symbol Search',
  '/platforms': 'Trading Platforms',
  '/tradingview': 'TradingView Configuration',
  '/gocharting': 'GoCharting Configuration',
  '/portfolio-backtester/results': 'Backtest Report',
  '/sandbox': 'Sandbox Configuration',
  '/sandbox/mypnl': 'My P&L History',
  '/sandbox/commissions': 'Sandbox Charges',
  '/analyzer': 'Sandbox Request Monitor',
  '/scalping': 'Scalping Terminal',
  '/ivchart': 'Option Greeks',
  '/websocket/test': 'WebSocket Console',
  '/chart/test': 'Chart Test',
  '/python/new': 'Add Python Strategy',
  '/strategy/new': 'New strategy',
  '/chartink/new': 'Create Chartink Strategy',
  '/flow': 'Flow Editor',
  '/flow/shortcuts': 'Keyboard Shortcuts',
  '/admin': 'Admin Dashboard',
  '/admin/freeze': 'Freeze Quantities',
  '/admin/holidays': 'Market Holidays',
  '/admin/diagnostics': 'Diagnostics',
  '/admin/remote-mcp': 'Remote MCP',
  '/admin/device-sign-in': 'Device sign-in',
  '/telegram': 'Telegram Bot',
  '/telegram/config': 'Bot Configuration',
  '/telegram/analytics': 'Bot Analytics',
  '/whatsapp': 'WhatsApp Bot',
  '/slack': 'Slack alerts',
  '/discord': 'Discord alerts',
  '/logs': 'Logs & Monitoring',
  '/logs/live': 'Live Trading Logs',
  '/logs/sandbox': 'Sandbox Request Monitor',
  '/logs/security': 'Security Dashboard',
  '/logs/traffic': 'Traffic Dashboard',
  '/logs/latency': 'Latency Monitor',
  '/health': 'System Health Monitor',
  '/profile': 'Profile Settings',
}

const DYNAMIC_BAR_TITLES: Array<{ pattern: RegExp; title: string }> = [
  { pattern: /^\/python\/[^/]+\/schedule$/, title: 'Edit Schedule' },
  { pattern: /^\/chartink\/[^/]+\/configure$/, title: 'Configure Symbols' },
  { pattern: /^\/websocket\/test\/\d+$/, title: 'WebSocket Console' },
  // /agent/config/:section? and the connector page inside it.
  { pattern: /^\/agent\/config(?:\/[^/]+|\/connectors\/[^/]+\/[^/]+)?$/, title: 'Agent settings' },
  { pattern: /^\/agent\/automations(?:\/[^/]+)?$/, title: 'Automations' },
]

function barTitleOf(pathname: string): string {
  return (
    BAR_TITLES[pathname] ??
    DYNAMIC_BAR_TITLES.find(({ pattern }) => pattern.test(pathname))?.title ??
    getPageTitle(pathname)
  )
}

/**
 * Shorter titles for the phone bar, which leaves about 214 px for the title,
 * too little for "TradingView Configuration". The chartink-platforms boards
 * draw these on phones (brief section 0.2, phone column); the bar from 768 up
 * keeps the full title, and the browser tab keeps its own (usePageTitle).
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
 * title is the board's name for the page, else the browser tab's title; a
 * page neither names takes its navigation label or its Tools hub title, so
 * the bar never reads a bare "OpenAlgo" where a label exists. `phoneTitle`,
 * set for a few pages only, replaces the title below 768.
 */
export function pageHeading(pathname: string): {
  title: string
  phoneTitle?: string
  parents: readonly string[]
} {
  const section = navSection(pathname, NAV_ENTRIES, TOOL_HREFS)
  let title = barTitleOf(pathname)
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
