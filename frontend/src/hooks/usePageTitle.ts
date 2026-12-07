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
  '/search': 'Search',
  '/search/token': 'Token Search',
  '/apikey': 'API Key',
  '/platforms': 'Platforms',
  '/tradingview': 'TradingView',
  '/gocharting': 'GoCharting',
  '/pnl-tracker': 'P&L Tracker',
  '/sandbox': 'Sandbox',
  '/sandbox/mypnl': 'Sandbox P&L',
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
  '/websocket/test': 'WebSocket Test',
  '/websocket/order': 'Order Stream',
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
  '/telegram': 'Telegram',
  '/telegram/config': 'Telegram Config',
  '/telegram/users': 'Telegram Users',
  '/telegram/analytics': 'Telegram Analytics',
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
  '/playground': 'Playground',
  '/historify': 'Historify',
  '/historify/charts': 'Historify Charts',
  '/historify/seconds-recorder': 'Seconds Recorder',
  '/seconds-recorder': 'Seconds Recorder',
  '/homework': 'Trading Homework',
  '/trading': 'Charts',
  '/backtest-archive': 'Backtest Archive',
  '/stress-test': 'Stress Testing',
  '/scalping': 'Scalping',
  '/portfolio-backtester': 'Portfolio Backtester',
  '/sip-backtester': 'SIP Backtester',
  '/portfolio-analyzer': 'Portfolio Analyzer',
  '/sector-rotation': 'Sector Rotation',
  '/arbitrage': 'Arbitrage',
  '/agent': 'Agent',
  '/agent/config': 'Agent Config',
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
]

function getPageTitle(pathname: string): string {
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

export function formatPageTitle(prefix?: string | null): string {
  const clean = prefix?.trim()
  if (!clean || clean === 'OpenAlgo') return 'OpenAlgo'
  return `${clean} | OpenAlgo`
}

export function usePageTitle() {
  const { pathname } = useLocation()

  useEffect(() => {
    const title = getPageTitle(pathname)
    document.title = formatPageTitle(title)
  }, [pathname])
}
