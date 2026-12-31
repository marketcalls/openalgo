export interface Position {
  symbol: string
  exchange: string
  product: 'MIS' | 'NRML' | 'CNC'
  quantity: number
  average_price: number
  ltp?: number
  pnl: number
  pnlpercent: number
  lot_size?: number | null // contract_value multiplier (e.g. 0.01 for ETHUSD.P), null: not known
  message?: string // Sandbox: what keeps an open position from being closed
  today_realized_pnl?: number // Sandbox: today's realized P&L from closed partial trades
}

/** The book a position or a strategy's leg belongs to. */
export type BookMode = 'live' | 'sandbox'

/** What one strategy, or the orders from one of OpenAlgo's own pages, hold in one contract. */
export interface StrategyLeg {
  symbol: string
  exchange: string
  product: string
  /** The tag its orders carry. */
  strategy: string
  /** The name a person reads: the strategy's, or the page's. */
  name: string
  /** Not a strategy's, but placed from one of OpenAlgo's own pages. */
  manual: boolean
  /** Signed: positive long, negative short. 0 for a leg closed today. */
  quantity: number
  /**
   * What the leg has when the newest orders of a contract count first. It differs from `quantity`
   * only for a page of OpenAlgo that sold what another bought, or the other way round.
   */
  newest: number
  /** Null when no fill price is known. */
  average_price: number | null
  /**
   * Price difference times quantity, without the contract multiplier (`Position.lot_size`).
   * Null when the order of the fills is not known.
   */
  today_realized_pnl: number | null
  /** Nobody else ever had a part of what the position carries. OpenAlgo's pages count as one. */
  alone: boolean
  /**
   * For a page of OpenAlgo: the average price and the P&L that the book has for the pages are
   * right, whatever the broker's are. False for a strategy.
   */
  own_figures: boolean
  /** False for an order whose fill OpenAlgo has not seen. */
  confirmed: boolean
}

/** A leg from before Live and Sandbox were kept apart, which may belong to either. */
export interface UndecidedLeg {
  strategy: string
  name: string
  symbol: string
  exchange: string
  product: string
  quantity: number
}

/** The answer of `GET /positions/strategies`. */
export interface PositionStrategies {
  status: 'success' | 'error'
  message?: string
  mode: BookMode
  legs: StrategyLeg[]
  undecided: UndecidedLeg[]
}

/** The strategy, or the page of OpenAlgo, that sent one order. */
export interface OrderOrigin {
  orderid: string
  /** The tag the order carries. */
  strategy: string
  /** The name a person reads: the strategy's, or the page's. */
  name: string
  /** Not a strategy's, but placed from one of OpenAlgo's own pages. */
  manual: boolean
}

/** The answer of `POST /orders/strategies`. */
export interface OrderStrategies {
  status: 'success' | 'error'
  message?: string
  mode: BookMode
  /** False when the broker's trades do not say which order they are of. */
  matched: boolean
  /** An order that is not listed is one OpenAlgo has no record of sending. */
  orders: OrderOrigin[]
}

export interface Order {
  symbol: string
  exchange: string
  action: 'BUY' | 'SELL'
  quantity: number
  price: number
  trigger_price: number
  pricetype: 'MARKET' | 'LIMIT' | 'SL' | 'SL-M'
  product: 'MIS' | 'NRML' | 'CNC'
  orderid: string
  order_status: 'complete' | 'rejected' | 'cancelled' | 'open' | 'pending' | 'trigger pending'
  timestamp: string
}

export interface Trade {
  symbol: string
  exchange: string
  action: 'BUY' | 'SELL'
  quantity: number
  average_price: number
  trade_value: number
  product: string
  orderid: string
  timestamp: string
}

export interface Holding {
  symbol: string
  exchange: string
  quantity: number
  product: string
  pnl: number
  pnlpercent: number
  ltp?: number
  average_price?: number
}

export interface PortfolioStats {
  totalholdingvalue: number
  totalinvvalue: number
  totalprofitandloss: number
  totalpnlpercentage: number
}

// Alias for consistency
export type HoldingsStats = PortfolioStats

export interface MarginData {
  futures_available_usdt?: number
  availablecash: number
  collateral: number
  m2munrealized: number
  m2mrealized: number
  utiliseddebits: number
}

export interface OrderStats {
  total_buy_orders: number
  total_sell_orders: number
  total_completed_orders: number
  total_open_orders: number
  total_rejected_orders: number
}

// -----------------------------------------------------------------------------
// GTT (Good Till Triggered)
// -----------------------------------------------------------------------------

export interface GttLeg {
  action: string // "BUY" | "SELL"
  quantity: number
  price: number
  pricetype: string // usually "LIMIT"
  product: string // "MIS" | "NRML" | "CNC"
  triggered_order_id?: string | null // the order this leg placed when it fired (sandbox)
}

export type GttStatus =
  | 'active'
  | 'triggered'
  | 'disabled'
  | 'expired'
  | 'cancelled'
  | 'rejected'
  | 'deleted'
  | string // broker-specific statuses passed through as-is

export interface GttOrder {
  trigger_id: string
  trigger_type: 'single' | 'two-leg' | string
  status: GttStatus
  symbol: string
  exchange: string
  trigger_prices: number[]
  last_price: number
  legs: GttLeg[]
  created_at?: string
  updated_at?: string
  expires_at?: string
}

export interface PlaceOrderRequest {
  apikey: string
  strategy: string
  exchange: string
  symbol: string
  action: 'BUY' | 'SELL'
  quantity: number
  pricetype?: 'MARKET' | 'LIMIT' | 'SL' | 'SL-M'
  product?: 'MIS' | 'NRML' | 'CNC'
  price?: number
  trigger_price?: number
  disclosed_quantity?: number
}

export interface ApiResponse<T> {
  status: 'success' | 'error' | 'info'
  message?: string
  data?: T
  /** The mode a book was read in. A broker's book may come without it. */
  mode?: 'live' | 'analyze'
}
