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
  '/dashboard': 'Dashboard',
  '/positions': 'Positions',
  '/orderbook': 'Order Book',
  '/tradebook': 'Trade Book',
  '/holdings': 'Holdings',
  '/charts': 'Charts',
  '/scalping': 'Scalping',
  '/search': 'Search',
  '/search/token': 'Token Search',
  '/apikey': 'API Key',
  '/platforms': 'Platforms',
  '/tradingview': 'TradingView',
  '/gocharting': 'GoCharting',
  '/pnl-tracker': 'P&L Tracker',
  '/portfolio-backtester': 'Portfolio Backtester',
  '/portfolio-backtester/results': 'Backtest Report',
  '/sip-backtester': 'SIP Backtester',
  '/sip-backtester/results': 'SIP Backtest Report',
  '/portfolio-analyzer': 'Portfolio Analyzer',
  '/sector-rotation': 'Sector Rotation',
  '/sandbox': 'Sandbox',
  '/sandbox/mypnl': 'Sandbox P&L',
  '/sandbox/commissions': 'Sandbox Charges',
  '/sandbox/calculator': 'Sandbox Calculator',
  '/analyzer': 'Analyzer',
  '/tools': 'Tools',
  '/strategybuilder': 'Strategy Builder',
  '/strategybuilder/portfolio': 'Strategy Portfolio',
  '/optionchain': 'Option Chain',
  '/ivchart': 'IV Chart',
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
  '/arbitrage': 'Arbitrage',
  '/websocket/test': 'WebSocket Test',
  '/websocket/order': 'Order Stream',
  '/chart/test': 'Chart Test',
  '/python': 'Python Strategies',
  '/python/new': 'New Python Strategy',
  '/python/guide': 'Python Strategy Guide',
  '/strategy': 'Strategies',
  '/strategy/new': 'New Strategy',
  '/chartink': 'Chartink Strategies',
  '/chartink/new': 'New Chartink Strategy',
  '/flow': 'Flow',
  '/flow/shortcuts': 'Flow Shortcuts',
  '/leverage': 'Leverage',
  '/admin': 'Admin',
  '/admin/freeze': 'Freeze Qty',
  '/admin/holidays': 'Holidays',
  '/admin/timings': 'Market Timings',
  '/admin/diagnostics': 'Diagnostics',
  '/admin/remote-mcp': 'Remote MCP',
  '/admin/device-sign-in': 'Device Sign-in',
  '/telegram': 'Telegram',
  '/telegram/config': 'Telegram Config',
  '/telegram/users': 'Telegram Users',
  '/telegram/analytics': 'Telegram Analytics',
  '/alerts': 'Alerts',
  '/whatsapp': 'WhatsApp',
  '/slack': 'Slack',
  '/discord': 'Discord',
  '/logs': 'Logs',
  '/logs/live': 'Live Logs',
  '/logs/sandbox': 'Sandbox Logs',
  '/logs/security': 'Security',
  '/logs/traffic': 'Traffic',
  '/logs/latency': 'Latency',
  '/health': 'Health Monitor',
  '/profile': 'Profile',
  '/master-contract': 'Master Contract',
  '/action-center': 'Action Center',
  '/devices': 'Connected devices',
  '/agent': 'Agent',
  '/agent/inbox': 'Agent Inbox',
  '/playground': 'Playground',
  '/historify': 'Historify',
  '/historify/charts': 'Historify Charts',
}

/** Dynamic route patterns for parameterized routes */
const DYNAMIC_TITLES: Array<{ pattern: RegExp; title: string }> = [
  { pattern: /^\/python\/[^/]+\/edit$/, title: 'Edit Strategy' },
  { pattern: /^\/python\/[^/]+\/logs$/, title: 'Strategy Logs' },
  { pattern: /^\/python\/[^/]+\/schedule$/, title: 'Schedule Strategy' },
  { pattern: /^\/strategy\/[^/]+\/edit$/, title: 'Edit Strategy' },
  { pattern: /^\/strategy\/[^/]+$/, title: 'Strategy' },
  { pattern: /^\/chartink\/[^/]+\/configure$/, title: 'Configure Chartink' },
  { pattern: /^\/chartink\/[^/]+$/, title: 'View Chartink Strategy' },
  { pattern: /^\/flow\/editor\/[^/]+$/, title: 'Flow Editor' },
  { pattern: /^\/historify\/charts\/[^/]+$/, title: 'Historify Charts' },
  { pattern: /^\/websocket\/test\/\d+$/, title: 'WebSocket Test' },
  { pattern: /^\/agent\/c\/[^/]+$/, title: 'Agent' },
  // /agent/config/:section? and the connector page inside it.
  { pattern: /^\/agent\/config(?:\/[^/]+|\/connectors\/[^/]+\/[^/]+)?$/, title: 'Agent Settings' },
  { pattern: /^\/agent\/automations(?:\/[^/]+)?$/, title: 'Agent Automations' },
]

/**
 * The browser tab's title for a path, written into document.title as
 * "<title> | OpenAlgo". The top bar reads it too, after its own names
 * (`pageHeading` in components/layout/navPlace.ts).
 */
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
