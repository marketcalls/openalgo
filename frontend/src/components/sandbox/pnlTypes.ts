/** What /sandbox/mypnl/api/data sends. */
export interface DailyPnL {
  date: string
  realized_pnl: number
  positions_unrealized: number
  holdings_unrealized: number
  total_unrealized: number
  total_mtm: number
  /** Brokerage and statutory charges paid that day. */
  charges: number
  /** total_mtm less the day's charges. */
  net_mtm: number
  portfolio_value: number
}

export interface Position {
  symbol: string
  exchange: string
  product: string
  quantity: number
  average_price: number
  ltp: number
  today_realized_pnl: number
  all_time_realized_pnl: number
  status: string
  updated_at: string
}

export interface Holding {
  symbol: string
  exchange: string
  quantity: number
  average_price: number
  ltp: number
  unrealized_pnl: number
  pnl_percent: number
  settlement_date: string
}

export interface Trade {
  tradeid: string
  symbol: string
  exchange: string
  action: string
  quantity: number
  price: number
  product: string
  /** Brokerage and statutory charges this trade paid. */
  charges: number
  timestamp: string
}

export interface Summary {
  today_realized_pnl: number
  positions_unrealized_pnl: number
  holdings_unrealized_pnl: number
  today_total_mtm: number
  all_time_realized_pnl: number
  /** Charges paid today. Every P&L figure above is before charges. */
  today_charges: number
  total_charges: number
  today_net_mtm: number
  all_time_net_realized_pnl: number
}

export interface SandboxData {
  summary: Summary
  daily_pnl: DailyPnL[]
  positions: Position[]
  holdings: Holding[]
  trades: Trade[]
}

/** A money figure, or the missing-value dash when the server sent none. */
export type Money = (value: number | null | undefined) => string

/** Profit and loss take their tones; zero stays ink. */
export function getPnLColor(value: number): string {
  if (value > 0) return 'text-profit'
  if (value < 0) return 'text-loss'
  return ''
}
