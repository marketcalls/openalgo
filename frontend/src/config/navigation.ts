import {
  Activity,
  Archive,
  BarChart3,
  Bell,
  BellRing,
  BookOpen,
  BookOpenCheck,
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
  { href: '/homework', label: 'Homework', icon: BookOpenCheck, collapseBelow: 'xl' },
  { href: '/platforms', label: 'Platforms', icon: Layers, collapseBelow: 'xl' },
  { href: '/strategy', label: 'Strategies', icon: Boxes, collapseBelow: 'xl' },
  { href: '/stress-test', label: 'Stress Test Lab', icon: Activity, collapseBelow: 'xl' },
  { href: '/nifty-options', label: 'Nifty Options', icon: CandlestickChart, collapseBelow: 'xl' },
  { href: '/logs', label: 'Logs', icon: FileBarChart, collapseBelow: 'xl' },
  { href: '/tools', label: 'Tools', icon: Wrench, collapseBelow: 'xl' },
]

// Items shown in mobile bottom navigation
export const bottomNavItems: NavItem[] = [
  { href: '/dashboard', label: 'Dashboard', icon: LayoutDashboard },
  { href: '/orderbook', label: 'Orderbook', icon: ClipboardList },
  { href: '/tradebook', label: 'Tradebook', icon: FileText },
  { href: '/positions', label: 'Positions', icon: TrendingUp },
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
  // Agent Config is NOT here. It lives under /admin with the other
  // configuration surfaces. The chat header carries its own settings control,
  // so a configured /agent still has a route back to its settings without this
  // menu holding one.
  { href: '/agent', label: 'Agent', icon: Bot },
  { href: '/master-contract', label: 'Master Contract', icon: FileStack },
  // One entry for every alert channel. /alerts links to the Telegram,
  // WhatsApp, Slack and Discord pages, so none needs an entry of its own.
  { href: '/alerts', label: 'Alerts', icon: BellRing },
  { href: '/holdings', label: 'Holdings', icon: ClipboardList },
  { href: '/flow', label: 'Flow Editor', icon: Workflow },
  { href: '/scalping', label: 'Scalping', icon: Zap },
  { href: '/python', label: 'Python Strategies', icon: Code2 },
  { href: '/backtest-archive', label: 'Backtest Archive', icon: Archive },
  { href: '/pnl-tracker', label: 'PnL Tracker', icon: BarChart3 },
  { href: '/historify', label: 'Historify', icon: Database },
  { href: '/historify/seconds-recorder', label: 'Seconds Recorder', icon: Zap },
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
