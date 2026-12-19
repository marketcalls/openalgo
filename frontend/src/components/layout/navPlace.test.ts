import { describe, expect, it } from 'vitest'
import { getPageTitle } from '@/hooks/usePageTitle'
import { pageHeading } from './navPlace'

// The titles and trails the v3 boards draw in the top bar (step 4 titles
// pass). Written out rather than read from the maps, so a changed entry fails.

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
  ])('gives %s the trail the board draws', (pathname, title, parents) => {
    expect(desktop(pathname)).toEqual({ title, parents })
  })

  it.each([
    ['/platforms', 'Platforms'],
    ['/tradingview', 'TradingView'],
    ['/gocharting', 'GoCharting'],
    ['/chartink/new', 'New Chartink Strategy'],
    ['/chartink/12/configure', 'Configure Chartink'],
  ])('gives %s the shorter phone title %s the phone boards draw', (pathname, phoneTitle) => {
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

  it('leaves pages whose board title comes from loaded data as they were', () => {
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
})

describe('getPageTitle', () => {
  it('names the tab with the board title where the map holds one', () => {
    expect(getPageTitle('/logs/latency')).toBe('Latency Monitor')
    expect(getPageTitle('/admin/remote-mcp')).toBe('Remote MCP')
  })

  it('leaves the tab of a page the map does not name as plain OpenAlgo', () => {
    // The top bar takes these from the navigation; the tab is unchanged.
    for (const pathname of ['/devices', '/alerts', '/trading', '/agent', '/arbitrage']) {
      expect(getPageTitle(pathname), pathname).toBe('OpenAlgo')
    }
  })
})
