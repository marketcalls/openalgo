import { describe, expect, it } from 'vitest'
import { getPageTitle } from '@/hooks/usePageTitle'
import { pageHeading } from './navPlace'

// The titles and trails the top bar shows. Written out rather than read from
// the maps, so a changed entry fails.

/** The heading from 768 up; the phone title has its own cases below. */
function desktop(pathname: string) {
  const { title, parents } = pageHeading(pathname)
  return { title, parents }
}

describe('pageHeading', () => {
  it.each([
    ['/dashboard', 'Trading Dashboard', []],
    ['/holdings', 'Investor Summary', []],
    ['/profile', 'Profile Settings', []],
    ['/admin', 'Admin Dashboard', []],
    ['/logs', 'Logs & Monitoring', []],
    ['/sandbox', 'Sandbox Configuration', []],
    ['/platforms', 'Trading Platforms', []],
    ['/scalping', 'Scalping Terminal', []],
    ['/flow', 'Flow Editor', []],
    ['/websocket/test', 'WebSocket Console', []],
    ['/websocket/test/20', 'WebSocket Console', []],
    ['/chart/test', 'Chart Test', []],
  ])('gives %s the title %s and no parent', (pathname, title, parents) => {
    expect(desktop(pathname)).toEqual({ title, parents })
  })

  it.each([
    ['/logs/live', 'Live Trading Logs', 'Logs'],
    ['/logs/sandbox', 'Sandbox Request Monitor', 'Logs'],
    ['/admin/freeze', 'Freeze Quantities', 'Admin'],
    ['/admin/diagnostics', 'Diagnostics', 'Admin'],
    ['/admin/device-sign-in', 'Device sign-in', 'Admin'],
    ['/sandbox/mypnl', 'My P&L History', 'Sandbox'],
    ['/sandbox/commissions', 'Sandbox Charges', 'Sandbox'],
    ['/python/new', 'Add Python Strategy', 'Python Strategies'],
    ['/python/7/schedule', 'Edit Schedule', 'Python Strategies'],
    ['/strategy/new', 'New strategy', 'Strategies'],
    ['/flow/shortcuts', 'Keyboard Shortcuts', 'Flow Editor'],
    ['/agent/config', 'Agent settings', 'Agent'],
    ['/agent/config/models', 'Agent settings', 'Agent'],
    ['/agent/config/connectors/mcp/nse-india', 'Agent settings', 'Agent'],
    ['/agent/automations', 'Automations', 'Agent'],
    ['/agent/automations/desk', 'Automations', 'Agent'],
    ['/ivchart', 'Option Greeks', 'Tools'],
    ['/optionchain', 'Option Chain', 'Tools'],
  ])('takes the one parent of %s from the navigation', (pathname, title, parent) => {
    expect(desktop(pathname)).toEqual({ title, parents: [parent] })
  })

  it.each([
    ['/telegram', 'Telegram Bot', ['Alerts']],
    ['/telegram/config', 'Bot Configuration', ['Alerts', 'Telegram Bot']],
    ['/telegram/users', 'Telegram Users', ['Alerts', 'Telegram Bot']],
    ['/telegram/analytics', 'Bot Analytics', ['Alerts', 'Telegram Bot']],
    ['/whatsapp', 'WhatsApp Bot', ['Alerts']],
    ['/slack', 'Slack alerts', ['Alerts']],
    ['/discord', 'Discord alerts', ['Alerts']],
    ['/analyzer', 'Sandbox Request Monitor', ['Logs']],
    ['/health', 'System Health Monitor', ['Logs']],
    ['/search/token', 'Symbol Search', ['Data']],
    ['/search', 'Search Results', ['Data', 'Search']],
    ['/master-contract', 'Master Contract', ['Data']],
    ['/historify', 'Historify', ['Data']],
    ['/historify/charts', 'Historify Charts', ['Data', 'Historify']],
    ['/historify/charts/RELIANCE', 'Historify Charts', ['Data', 'Historify']],
    ['/portfolio-backtester/results', 'Backtest Report', ['Portfolio Backtester']],
    ['/tradingview', 'TradingView Configuration', ['Platforms']],
    ['/gocharting', 'GoCharting Configuration', ['Platforms']],
    ['/chartink', 'Chartink Strategies', ['Platforms']],
    ['/chartink/new', 'Create Chartink Strategy', ['Platforms', 'Chartink Strategies']],
    ['/chartink/12/configure', 'Configure Symbols', ['Chartink Strategies']],
  ])('gives %s its title and parents', (pathname, title, parents) => {
    expect(desktop(pathname)).toEqual({ title, parents })
  })

  it.each([
    ['/platforms', 'Platforms'],
    ['/tradingview', 'TradingView'],
    ['/gocharting', 'GoCharting'],
    ['/chartink/new', 'New Chartink Strategy'],
    ['/chartink/12/configure', 'Configure Chartink'],
  ])('gives %s the shorter phone title %s', (pathname, phoneTitle) => {
    expect(pageHeading(pathname).phoneTitle).toBe(phoneTitle)
  })

  it('keeps one title on phones for every other page', () => {
    for (const pathname of [
      '/dashboard',
      '/logs/live',
      '/telegram/config',
      '/chartink',
      '/chartink/12',
    ]) {
      expect(pageHeading(pathname).phoneTitle, pathname).toBeUndefined()
    }
  })

  it('keeps the titles whose only change would be the spelling of P&L', () => {
    expect(pageHeading('/pnl-tracker').title).toBe('P&L Tracker')
    expect(pageHeading('/straddlepnl').title).toBe('Straddle P&L')
  })

  it('gives a fixed bar title to pages whose own title comes from loaded data', () => {
    expect(pageHeading('/strategy/12')).toEqual({ title: 'Strategy', parents: ['Strategies'] })
    expect(pageHeading('/strategy/12/edit')).toEqual({
      title: 'Edit Strategy',
      parents: ['Strategies'],
    })
    expect(pageHeading('/chartink/12')).toEqual({ title: 'View Chartink Strategy', parents: [] })
    expect(pageHeading('/python/7/edit')).toEqual({
      title: 'Edit Strategy',
      parents: ['Python Strategies'],
    })
    expect(pageHeading('/sip-backtester/results')).toEqual({
      title: 'SIP Backtester',
      parents: ['Tools'],
    })
    expect(pageHeading('/sandbox/calculator')).toEqual({ title: 'Sandbox', parents: [] })
  })

  // Every path App.tsx routes, with a sample value for each parameter.
  it.each([
    ['/', 'Home'],
    ['/faq', 'FAQ'],
    ['/setup', 'Setup'],
    ['/login', 'Login'],
    ['/reset-password', 'Reset Password'],
    ['/download', 'Download'],
    ['/error', 'OpenAlgo'],
    ['/rate-limited', 'OpenAlgo'],
    ['/device', 'OpenAlgo'],
    ['/broker', 'Select Broker'],
    ['/broker/config', 'Broker Configuration'],
    ['/broker/zerodha/totp', 'OpenAlgo'],
    ['/broker/samco/auth', 'OpenAlgo'],
    ['/zerodha/auth', 'OpenAlgo'],
    ['/dashboard', 'Trading Dashboard'],
    ['/positions', 'Positions'],
    ['/orderbook', 'Order Book'],
    ['/tradebook', 'Trade Book'],
    ['/holdings', 'Investor Summary'],
    ['/search/token', 'Symbol Search'],
    ['/search', 'Search Results'],
    ['/apikey', 'API Key'],
    ['/platforms', 'Trading Platforms'],
    ['/tradingview', 'TradingView Configuration'],
    ['/portfolio-backtester', 'Portfolio Backtester'],
    ['/portfolio-backtester/results', 'Backtest Report'],
    ['/portfolio', 'OpenAlgo'],
    ['/sip-backtester', 'SIP Backtester'],
    ['/sip-backtester/results', 'SIP Backtester'],
    ['/portfolio-analyzer', 'Portfolio Analyzer'],
    ['/sector-rotation', 'Sector Rotation'],
    ['/gocharting', 'GoCharting Configuration'],
    ['/pnl-tracker', 'P&L Tracker'],
    ['/sandbox', 'Sandbox Configuration'],
    ['/sandbox/mypnl', 'My P&L History'],
    ['/sandbox/commissions', 'Sandbox Charges'],
    ['/sandbox/calculator', 'Sandbox'],
    ['/analyzer', 'Sandbox Request Monitor'],
    ['/tools', 'Tools'],
    ['/scalping', 'Scalping Terminal'],
    ['/optionchain', 'Option Chain'],
    ['/ivchart', 'Option Greeks'],
    ['/oitracker', 'OI Tracker'],
    ['/oirange', 'OI Range'],
    ['/gammadensity', 'Gamma Density'],
    ['/maxpain', 'Max Pain'],
    ['/straddle', 'Straddle Chart'],
    ['/straddlepnl', 'Straddle P&L'],
    ['/volsurface', 'Vol Surface'],
    ['/gex', 'GEX Dashboard'],
    ['/strikeprofile', 'Strike Profile'],
    ['/ivsmile', 'IV Smile'],
    ['/oiprofile', 'OI Profile'],
    ['/arbitrage', 'Arbitrage'],
    ['/strategybuilder', 'Strategy Builder'],
    ['/strategybuilder/portfolio', 'Strategy Portfolio'],
    ['/tools/strategy', 'Tools'],
    ['/tools/strategy/portfolio', 'Tools'],
    ['/websocket/test', 'WebSocket Console'],
    ['/websocket/order', 'Order Stream'],
    ['/chart/test', 'Chart Test'],
    ['/websocket/test/20', 'WebSocket Console'],
    ['/websocket/test/30', 'WebSocket Console'],
    ['/websocket/test/50', 'WebSocket Console'],
    ['/websocket/test/200', 'WebSocket Console'],
    ['/python', 'Python Strategies'],
    ['/python/new', 'Add Python Strategy'],
    ['/python/7/edit', 'Edit Strategy'],
    ['/python/7/logs', 'Strategy Logs'],
    ['/python/7/schedule', 'Edit Schedule'],
    ['/python/guide', 'Python Strategy Guide'],
    ['/strategy', 'Strategies'],
    ['/strategy/new', 'New strategy'],
    ['/strategy/12', 'Strategy'],
    ['/strategy/12/edit', 'Edit Strategy'],
    ['/chartink', 'Chartink Strategies'],
    ['/chartink/new', 'Create Chartink Strategy'],
    ['/chartink/12', 'View Chartink Strategy'],
    ['/chartink/12/configure', 'Configure Symbols'],
    ['/flow', 'Flow Editor'],
    ['/flow/shortcuts', 'Keyboard Shortcuts'],
    ['/leverage', 'Leverage'],
    ['/admin', 'Admin Dashboard'],
    ['/admin/freeze', 'Freeze Quantities'],
    ['/admin/holidays', 'Market Holidays'],
    ['/admin/timings', 'Market Timings'],
    ['/admin/diagnostics', 'Diagnostics'],
    ['/admin/remote-mcp', 'Remote MCP'],
    ['/admin/device-sign-in', 'Device sign-in'],
    ['/telegram', 'Telegram Bot'],
    ['/telegram/config', 'Bot Configuration'],
    ['/telegram/users', 'Telegram Users'],
    ['/telegram/analytics', 'Bot Analytics'],
    ['/whatsapp', 'WhatsApp Bot'],
    ['/alerts', 'Alerts'],
    ['/slack', 'Slack alerts'],
    ['/discord', 'Discord alerts'],
    ['/logs', 'Logs & Monitoring'],
    ['/logs/live', 'Live Trading Logs'],
    ['/logs/sandbox', 'Sandbox Request Monitor'],
    ['/logs/security', 'Security Dashboard'],
    ['/logs/traffic', 'Traffic Dashboard'],
    ['/logs/latency', 'Latency Monitor'],
    ['/health', 'System Health Monitor'],
    ['/profile', 'Profile Settings'],
    ['/master-contract', 'Master Contract'],
    ['/action-center', 'Action Center'],
    ['/devices', 'Connected devices'],
    ['/playground', 'Playground'],
    ['/charts', 'Charts'],
    ['/agent', 'Agent'],
    ['/agent/c/42', 'Agent'],
    ['/agent/inbox', 'Agent'],
    ['/agent/config', 'Agent settings'],
    ['/agent/config/models', 'Agent settings'],
    ['/agent/config/connectors/mcp/nse-india', 'Agent settings'],
    ['/agent/automations', 'Automations'],
    ['/agent/automations/desk', 'Automations'],
    ['/historify', 'Historify'],
    ['/historify/charts', 'Historify Charts'],
    ['/historify/charts/RELIANCE', 'Historify Charts'],
    ['/flow/editor/3', 'Flow Editor'],
    ['/no-such-page', 'OpenAlgo'],
  ])('gives %s the bar title %s', (pathname, title) => {
    expect(pageHeading(pathname).title).toBe(title)
  })
})

describe('getPageTitle', () => {
  it('keeps the tab title apart from the bar title', () => {
    expect(getPageTitle('/logs/latency')).toBe('Latency')
    expect(pageHeading('/logs/latency').title).toBe('Latency Monitor')
    expect(getPageTitle('/dashboard')).toBe('Dashboard')
    expect(pageHeading('/dashboard').title).toBe('Trading Dashboard')
    expect(getPageTitle('/python/7/schedule')).toBe('Schedule Strategy')
    expect(pageHeading('/python/7/schedule').title).toBe('Edit Schedule')
  })

  it('names the tab of a page the bar names in its own words', () => {
    expect(getPageTitle('/scalping')).toBe('Scalping')
    expect(pageHeading('/scalping').title).toBe('Scalping Terminal')
    expect(getPageTitle('/agent/config/models')).toBe('Agent Settings')
    expect(pageHeading('/agent/config/models').title).toBe('Agent settings')
  })

  it('names the tab of a page the bar takes from the navigation', () => {
    for (const pathname of ['/devices', '/alerts', '/charts', '/agent', '/arbitrage']) {
      expect(getPageTitle(pathname), pathname).toBe(pageHeading(pathname).title)
    }
  })

  it('leaves the tab of an unknown path as plain OpenAlgo', () => {
    expect(getPageTitle('/no-such-page')).toBe('OpenAlgo')
  })
})
