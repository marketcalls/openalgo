// Python Strategy Types

import type { Order, Trade } from '@/types/trading'

export interface PythonStrategy {
  id: string
  name: string
  file_name: string
  exchange: string
  status: 'stopped' | 'running' | 'error' | 'scheduled' | 'paused' | 'manually_stopped'
  status_message?: string
  process_id: number | null
  last_started: string | null
  last_stopped: string | null
  error_message: string | null
  is_scheduled: boolean
  manually_stopped?: boolean
  schedule_start_time: string | null
  schedule_stop_time: string | null
  schedule_days: string[]
  created_at: string
  updated_at: string
}

/** Today's figures for one strategy, from the orders that carry its name. */
export interface StrategyFigures {
  today_realized: number
  unrealized: number
  today_total: number
  open_legs: number
  /** Legs with no price or no contract size, which the P&L leaves out. */
  unpriced_legs: number
  /** Legs the strategies' records and the broker disagree on. */
  unmatched_legs: number
  /** Another strategy, here or on the Strategies page, has the same name and shares these figures. */
  shares_name: boolean
}

export interface StrategyBooks {
  strategies: Record<string, StrategyFigures>
}

/** An order resting at the broker that would close the leg. */
export interface WorkingExit {
  orderid: string
  kind: 'stop' | 'limit'
  trigger_price: number
  price: number
  quantity: number
}

export interface StrategyBookLeg {
  symbol: string
  exchange: string
  product: string
  /** Signed: negative is short. */
  quantity: number
  average_price: number
  ltp: number | null
  /** What one unit of quantity is worth: 0.01 on some crypto contracts, else 1; 0 if unknown. */
  multiplier: number
  unrealized: number
  today_realized: number
  /** Open in the strategy's record while the broker holds nothing. */
  closed_at_broker: boolean
  /** What the broker holds, when the strategies together claim more than that. */
  broker_quantity: number | null
  working_exits: WorkingExit[]
}

export interface StrategyBook extends StrategyFigures {
  /** The mode every figure, order and trade here is of. */
  mode: 'live' | 'sandbox'
  /** Legs from before Live and Sandbox were kept apart, which count in both. */
  undecided_legs: number
  legs: StrategyBookLeg[]
  orders: Order[]
  trades: Trade[]
}

export interface PythonStrategyContent {
  id: string
  name: string
  file_name: string
  content: string
  line_count: number
  size_kb: number
  last_modified: string
}

export interface LogFile {
  name: string
  path: string
  size_kb: number
  last_modified: string
}

export interface LogContent {
  content: string
  lines: number
  size_kb: number
  last_updated: string
}

export interface EnvironmentVariables {
  regular: Record<string, string>
  secure: Record<string, string>
}

export interface ScheduleConfig {
  start_time: string
  /** Null for a crypto strategy that runs 24/7 and is never stopped. */
  stop_time: string | null
  days: string[]
  exchange?: string
}

// Exchanges that drive the strategy's calendar/holiday awareness in /python.
// The session window shown against each one is served by /python/api/exchanges
// from the market calendar DB, so an exchange timing change (SEBI moving the
// F&O close to 15:40, or an admin edit under /admin/timings) reaches this
// dropdown with no code change. Per-date overrides (partial holidays, Muhurat
// sessions) are applied by the backend scheduler from the same DB.
export interface StrategyExchange {
  value: string
  label: string
  /** Descriptive segment name, e.g. 'NSE F&O'. Null for CRYPTO. */
  description: string | null
  /** Session open as HH:MM IST. Null for 24/7 exchanges. */
  start_time: string | null
  /** Session close as HH:MM IST. Null for 24/7 exchanges. */
  end_time: string | null
  /** Human-readable window, e.g. '09:15-15:40' or '24/7'. */
  window: string | null
  is_24x7: boolean
}

/** The exchanges the broker trades, and the one a new strategy starts on. */
export interface StrategyExchangeList {
  exchanges: StrategyExchange[]
  default: string
}

// Shown only until /python/api/exchanges responds. Deliberately carries no
// timings: a stale hardcoded window is worse than none, and the real values
// arrive a moment later.
export const FALLBACK_STRATEGY_EXCHANGES: StrategyExchange[] = [
  { value: 'NSE', label: 'NSE — Equity', description: 'Equity' },
  { value: 'BSE', label: 'BSE — Equity', description: 'Equity' },
  { value: 'NFO', label: 'NFO — NSE F&O', description: 'NSE F&O' },
  { value: 'BFO', label: 'BFO — BSE F&O', description: 'BSE F&O' },
  { value: 'CDS', label: 'CDS — NSE Currency', description: 'NSE Currency' },
  { value: 'BCD', label: 'BCD — BSE Currency', description: 'BSE Currency' },
  { value: 'MCX', label: 'MCX — Commodity', description: 'Commodity' },
  { value: 'NCO', label: 'NCO — NSE Commodity', description: 'NSE Commodity' },
  { value: 'CRYPTO', label: 'CRYPTO — 24/7', description: null },
].map((e) => ({
  ...e,
  start_time: null,
  end_time: null,
  window: e.value === 'CRYPTO' ? '24/7' : null,
  is_24x7: e.value === 'CRYPTO',
}))

export const CRYPTO_EXCHANGE_VALUE = 'CRYPTO'

export interface MasterContractStatus {
  ready: boolean
  message: string
  last_updated: string | null
}

export const SCHEDULE_DAYS = [
  { value: 'mon', label: 'Monday' },
  { value: 'tue', label: 'Tuesday' },
  { value: 'wed', label: 'Wednesday' },
  { value: 'thu', label: 'Thursday' },
  { value: 'fri', label: 'Friday' },
  { value: 'sat', label: 'Saturday' },
  { value: 'sun', label: 'Sunday' },
] as const

export const STATUS_LABELS: Record<string, string> = {
  running: 'Running',
  stopped: 'Stopped',
  error: 'Error',
  scheduled: 'Scheduled',
  paused: 'Paused',
  manually_stopped: 'Manual Stop',
}
