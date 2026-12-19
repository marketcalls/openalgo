import {
  BarChart3,
  Bell,
  BellRing,
  BookOpen,
  Bot,
  Boxes,
  CandlestickChart,
  ClipboardList,
  Code2,
  Database,
  FileBarChart,
  FileStack,
  FileText,
  FlaskConical,
  Gauge,
  Key,
  Layers,
  LayoutDashboard,
  type LucideIcon,
  MonitorSmartphone,
  Search,
  Settings,
  TrendingUp,
  User,
  Workflow,
  Wrench,
  Zap,
} from 'lucide-react'

export interface NavItem {
  href: string
  label: string
  icon: LucideIcon
  /** Served by Flask (not a React route): render as a full-page link. */
  external?: boolean
  /**
   * Desktop navbar only: below this Tailwind breakpoint the item leaves the
   * bar and is listed under More instead. Items without it always stay.
   */
  collapseBelow?: 'lg' | 'xl'
}

// Main navigation items shown in desktop navbar
export const navItems: NavItem[] = [
  { href: '/dashboard', label: 'Dashboard', icon: LayoutDashboard },
  { href: '/orderbook', label: 'Orderbook', icon: ClipboardList },
  { href: '/tradebook', label: 'Tradebook', icon: FileText, collapseBelow: 'lg' },
  { href: '/positions', label: 'Positions', icon: TrendingUp },
  { href: '/trading', label: 'Trading', icon: CandlestickChart, collapseBelow: 'lg' },
  { href: '/agent', label: 'Agent', icon: Bot, collapseBelow: 'lg' },
  { href: '/platforms', label: 'Platforms', icon: Layers, collapseBelow: 'xl' },
  { href: '/strategy', label: 'Strategies', icon: Boxes, collapseBelow: 'xl' },
  { href: '/logs', label: 'Logs', icon: FileBarChart, collapseBelow: 'xl' },
  { href: '/tools', label: 'Tools', icon: Wrench, collapseBelow: 'xl' },
]

// Items shown in mobile bottom navigation, before its Menu button. Tradebook
// moved behind Menu to make room for Trading (owner decision 57).
export const bottomNavItems: NavItem[] = [
  { href: '/dashboard', label: 'Dashboard', icon: LayoutDashboard },
  { href: '/orderbook', label: 'Orderbook', icon: ClipboardList },
  { href: '/positions', label: 'Positions', icon: TrendingUp },
  { href: '/trading', label: 'Trading', icon: CandlestickChart },
]

// Paths in bottom nav (for filtering mobile sheet items)
const bottomNavPaths = bottomNavItems.map((item) => item.href)

// Secondary items for mobile sheet (items not in bottom nav)
export const mobileSheetItems = navItems.filter((item) => !bottomNavPaths.includes(item.href))

// Profile dropdown menu items
export const profileMenuItems: NavItem[] = [
  { href: '/profile', label: 'Profile', icon: User },
  { href: '/apikey', label: 'API Key', icon: Key },
  // Action Center stays immediately after API Key. It was moved here out of the
  // main navbar on that understanding and a test pins the adjacency, so a new
  // entry goes after it rather than between the two.
  { href: '/action-center', label: 'Action Center', icon: Bell },
  // Phones and TVs signed in with a code; opens before a broker login.
  { href: '/devices', label: 'Connected devices', icon: MonitorSmartphone },
  { href: '/master-contract', label: 'Master Contract', icon: FileStack },
  // One entry for every alert channel. /alerts links to the Telegram,
  // WhatsApp, Slack and Discord pages, so none needs an entry of its own.
  { href: '/alerts', label: 'Alerts', icon: BellRing },
  { href: '/holdings', label: 'Holdings', icon: ClipboardList },
  { href: '/flow', label: 'Flow Editor', icon: Workflow },
  { href: '/scalping', label: 'Scalping', icon: Zap },
  { href: '/python', label: 'Python Strategies', icon: Code2 },
  { href: '/pnl-tracker', label: 'PnL Tracker', icon: BarChart3 },
  { href: '/historify', label: 'Historify', icon: Database },
  { href: '/search/token', label: 'Search', icon: Search },
  { href: '/sandbox', label: 'Sandbox', icon: FlaskConical },
  { href: '/leverage', label: 'Leverage', icon: Gauge },
  { href: '/admin', label: 'Admin', icon: Settings },
]

// External links
export const externalLinks = {
  docs: { href: 'https://docs.openalgo.in', label: 'Docs', icon: BookOpen },
}

// Shared utility to check if a route is active.
// Every nav item is a leaf route, so an exact match is all that is needed.
export function isActiveRoute(pathname: string, href: string): boolean {
  return pathname === href
}

export interface NavGroup {
  label: string
  items: NavItem[]
}

// Looked up rather than restated, so a group can never carry a label, icon or
// path that differs from the menus above.
function entry(href: string): NavItem {
  const item = [...navItems, ...profileMenuItems].find((candidate) => candidate.href === href)
  if (!item) throw new Error(`No navigation entry for ${href}`)
  return item
}

/**
 * Every destination of the navbar and the profile menu, plus Docs, regrouped
 * for the side rail and the phone menu (DESIGN-SPEC section 5). Holdings and
 * Leverage are listed unconditionally here; `useNavGroups` drops whatever
 * `useProfileMenuItems` drops, so the broker's capabilities are still decided
 * in one place.
 */
export const navGroups: NavGroup[] = [
  { label: 'Home', items: [entry('/dashboard')] },
  {
    label: 'Books',
    items: [
      entry('/positions'),
      entry('/orderbook'),
      entry('/tradebook'),
      entry('/holdings'),
      entry('/pnl-tracker'),
      entry('/action-center'),
    ],
  },
  { label: 'Terminals', items: [entry('/trading'), entry('/scalping'), entry('/agent')] },
  { label: 'Tools', items: [entry('/tools')] },
  {
    label: 'Automate',
    items: [
      entry('/strategy'),
      entry('/python'),
      entry('/flow'),
      entry('/platforms'),
      entry('/alerts'),
    ],
  },
  {
    label: 'Data',
    items: [entry('/historify'), entry('/search/token'), entry('/master-contract')],
  },
  {
    label: 'System',
    items: [
      entry('/logs'),
      entry('/sandbox'),
      entry('/apikey'),
      entry('/devices'),
      entry('/leverage'),
      entry('/admin'),
      entry('/profile'),
      { ...externalLinks.docs, external: true },
    ],
  },
]

/** A link that leaves OpenAlgo for another site, opened in a new tab. */
export function isOffsite(item: NavItem): boolean {
  return /^https?:\/\//.test(item.href)
}

/**
 * The entry a page belongs to, for drawing it as the current place: its own
 * entry, else the one whose path is the longest prefix of the page's (Live
 * Logs under Logs), else Tools for a page the Tools hub lists. Only an exact
 * match is the current page for assistive technology (`isActiveRoute`); this
 * is the look alone.
 */
export function navSection(
  pathname: string,
  items: NavItem[],
  toolHrefs: readonly string[] = []
): NavItem | undefined {
  let best: NavItem | undefined
  for (const item of items) {
    if (isOffsite(item)) continue
    const inside = pathname === item.href || pathname.startsWith(`${item.href}/`)
    if (inside && (!best || item.href.length > best.href.length)) best = item
  }
  if (best) return best
  const inTools = toolHrefs.some((href) => pathname === href || pathname.startsWith(`${href}/`))
  return inTools ? items.find((item) => item.href === '/tools') : undefined
}
