/**
 * The tool registry, read by the /tools page, the home page, the side rail and
 * the navigation's place lookup.
 *
 * Lives here rather than inside the page so the others can list the tools or
 * state how many exist without importing the page component, and so the number
 * is derived rather than typed: a hardcoded count goes stale the moment a tool
 * is added.
 */
export interface Tool {
  title: string
  description: string
  href: string
}

export const tools: Tool[] = [
  {
    title: 'Strategy Builder',
    description:
      'Build multi-leg option strategies with live Greeks, payoff diagram and what-if simulators',
    href: '/strategybuilder',
  },
  {
    title: 'Strategy Portfolio',
    description: 'Saved strategies across MyTrades and Simulation watchlists',
    href: '/strategybuilder/portfolio',
  },
  {
    title: 'Portfolio Backtester',
    description:
      'Backtest a weighted portfolio against an index with real delivery costs, rebalancing rules, crisis periods and a full tearsheet',
    href: '/portfolio-backtester',
  },
  {
    title: 'SIP Backtester',
    description:
      'What a monthly, weekly or quarterly SIP would actually have returned: XIRR, rupee-cost averaging, start-date sensitivity and how it compares with a lumpsum',
    href: '/sip-backtester',
  },
  {
    title: 'Portfolio Analyzer',
    description:
      'Grade the holdings you actually own: concentration, co-movement, drawdown resilience and behaviour in past crises',
    href: '/portfolio-analyzer',
  },
  {
    title: 'Sector Rotation',
    description:
      'Which NSE sectors, stocks and indices are leading, weakening, lagging or improving against a benchmark, with daily or weekly trails',
    href: '/sector-rotation',
  },
  {
    title: 'Option Chain',
    description: 'Real-time option chain with live Greeks, OI data, and quick order placement',
    href: '/optionchain',
  },
  {
    title: 'Option Greeks',
    description: 'Historical IV, Delta, Theta, Vega, and Gamma charts for ATM options',
    href: '/ivchart',
  },
  {
    title: 'OI Tracker',
    description: 'Open Interest analysis with CE/PE OI bars, PCR overlay, and ATM strike marker',
    href: '/oitracker',
  },
  {
    title: 'OI Range',
    description:
      'Open Interest by strike for a custom range with ATM-relative quick selectors and optional 1-minute auto-refresh',
    href: '/oirange',
  },
  {
    title: 'Max Pain',
    description: 'Max Pain strike calculation with visual pain distribution across strikes',
    href: '/maxpain',
  },
  {
    title: 'Straddle Chart',
    description:
      'Dynamic ATM Straddle chart with rolling strike, Spot, and Synthetic Futures overlay',
    href: '/straddle',
  },
  {
    title: 'Straddle PnL',
    description:
      'Simulated intraday ATM straddle P&L with automated N-point adjustments and trade log',
    href: '/straddlepnl',
  },
  {
    title: 'Vol Surface',
    description:
      '3D Implied Volatility surface across strikes and expiries using live option chain data',
    href: '/volsurface',
  },
  {
    title: 'GEX Dashboard',
    description: 'Gamma Exposure analysis with OI Walls, Net GEX per strike, and top gamma strikes',
    href: '/gex',
  },
  {
    title: 'Strike Profile',
    description:
      'GEX and DEX heatmap by strike and expiry with per-expiry peaks, gamma flip, call and put walls',
    href: '/strikeprofile',
  },
  {
    title: 'Gamma Density',
    description:
      'Γ×OI density and convexity zones with intraday & to-expiry views, ATM IV, and ±1σ/±2σ expected-move bands',
    href: '/gammadensity',
  },
  {
    title: 'IV Smile',
    description: 'Implied Volatility smile with Call/Put IV curves, ATM IV, and skew analysis',
    href: '/ivsmile',
  },
  {
    title: 'OI Profile',
    description: 'Futures candlestick with OI butterfly and daily OI change across strikes',
    href: '/oiprofile',
  },
  {
    title: 'Arbitrage',
    description:
      'Realtime futures calendar-spread scanner across NFO & MCX, ranked by executable bid/ask spread % with one-click two-leg orders',
    href: '/arbitrage',
  },
]
