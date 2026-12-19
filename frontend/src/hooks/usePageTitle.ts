import { useEffect } from 'react'
import { useLocation } from 'react-router'

const PAGE_TITLES: Record<string, string> = {
  '/': 'Home',
  '/faq': 'FAQ',
  '/setup': 'Setup',
  '/login': 'Login',
  '/reset-password': 'Reset Password',
  '/download': 'Download',
  '/broker': 'Select Broker',
  '/broker/config': 'Broker Configuration',
  '/dashboard': 'Trading Dashboard',
  '/positions': 'Positions',
  '/orderbook': 'Order Book',
  '/tradebook': 'Trade Book',
  '/holdings': 'Investor Summary',
  '/search': 'Search Results',
  '/search/token': 'Symbol Search',
  '/apikey': 'API Key',
  '/platforms': 'Trading Platforms',
  '/tradingview': 'TradingView Configuration',
  '/gocharting': 'GoCharting Configuration',
  '/portfolio-backtester/results': 'Backtest Report',
  '/pnl-tracker': 'P&L Tracker',
  '/sandbox': 'Sandbox Configuration',
  '/sandbox/mypnl': 'My P&L History',
  '/sandbox/commissions': 'Sandbox Charges',
  '/analyzer': 'Sandbox Request Monitor',
  '/tools': 'Tools',
  '/scalping': 'Scalping Terminal',
  '/strategybuilder': 'Strategy Builder',
  '/strategybuilder/portfolio': 'Strategy Portfolio',
  '/optionchain': 'Option Chain',
  '/ivchart': 'Option Greeks',
  '/oitracker': 'OI Tracker',
  '/oirange': 'OI Range',
  '/gammadensity': 'Gamma Density',
  '/maxpain': 'Max Pain',
  '/straddle': 'Straddle Chart',
  '/straddlepnl': 'Straddle P&L',
  '/volsurface': 'Vol Surface',
  '/gex': 'GEX Dashboard',
  '/strikeprofile': 'Strike Profile',
  '/ivsmile': 'IV Smile',
  '/oiprofile': 'OI Profile',
  '/websocket/test': 'WebSocket Console',
  '/websocket/order': 'Order Stream',
  '/chart/test': 'Chart Test',
  '/python': 'Python Strategies',
  '/python/new': 'Add Python Strategy',
  '/python/guide': 'Python Strategy Guide',
  '/strategy': 'Strategies',
  '/strategy/new': 'New strategy',
  '/chartink': 'Chartink Strategies',
  '/chartink/new': 'Create Chartink Strategy',
  '/flow': 'Flow Editor',
  '/flow/shortcuts': 'Keyboard Shortcuts',
  '/leverage': 'Leverage',
  '/admin': 'Admin Dashboard',
  '/admin/freeze': 'Freeze Quantities',
  '/admin/holidays': 'Market Holidays',
  '/admin/timings': 'Market Timings',
  '/admin/diagnostics': 'Diagnostics',
  '/admin/remote-mcp': 'Remote MCP',
  '/admin/device-sign-in': 'Device sign-in',
  '/telegram': 'Telegram Bot',
  '/telegram/config': 'Bot Configuration',
  '/telegram/users': 'Telegram Users',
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
  '/master-contract': 'Master Contract',
  '/action-center': 'Action Center',
  '/playground': 'Playground',
  '/historify': 'Historify',
  '/historify/charts': 'Historify Charts',
}

/** Dynamic route patterns for parameterized routes */
const DYNAMIC_TITLES: Array<{ pattern: RegExp; title: string }> = [
  { pattern: /^\/python\/[^/]+\/edit$/, title: 'Edit Strategy' },
  { pattern: /^\/python\/[^/]+\/logs$/, title: 'Strategy Logs' },
  { pattern: /^\/python\/[^/]+\/schedule$/, title: 'Edit Schedule' },
  { pattern: /^\/strategy\/[^/]+\/edit$/, title: 'Edit Strategy' },
  { pattern: /^\/strategy\/[^/]+$/, title: 'Strategy' },
  { pattern: /^\/chartink\/[^/]+\/configure$/, title: 'Configure Symbols' },
  { pattern: /^\/chartink\/[^/]+$/, title: 'View Chartink Strategy' },
  { pattern: /^\/flow\/editor\/[^/]+$/, title: 'Flow Editor' },
  { pattern: /^\/historify\/charts\/[^/]+$/, title: 'Historify Charts' },
  { pattern: /^\/websocket\/test\/\d+$/, title: 'WebSocket Console' },
  // /agent/config/:section? and the connector page inside it.
  { pattern: /^\/agent\/config(?:\/[^/]+|\/connectors\/[^/]+\/[^/]+)?$/, title: 'Agent settings' },
  { pattern: /^\/agent\/automations(?:\/[^/]+)?$/, title: 'Automations' },
]

export function getPageTitle(pathname: string): string {
  if (PAGE_TITLES[pathname]) {
    return PAGE_TITLES[pathname]
  }

  for (const { pattern, title } of DYNAMIC_TITLES) {
    if (pattern.test(pathname)) {
      return title
    }
  }

  return 'OpenAlgo'
}

export function usePageTitle() {
  const { pathname } = useLocation()

  useEffect(() => {
    const title = getPageTitle(pathname)
    document.title = title === 'OpenAlgo' ? 'OpenAlgo' : `${title} | OpenAlgo`
  }, [pathname])
}
