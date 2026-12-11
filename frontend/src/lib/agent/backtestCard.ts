/**
 * A backtest's result card, read from its `viz` spec.
 *
 * Every number on the card comes from the run itself (`run_backtest` builds the
 * spec from the engine's result), never from the model. This reads it once, so
 * the card draws only what it could read: a figure that is missing is shown as
 * a dash, never as zero.
 *
 * Security invariant: the two links the card opens are this server's own
 * backtest routes, `/agent/api/backtests/<run id>/tearsheet` and `/trades`. A
 * spec naming any other address gets no link.
 */

import { asNumber, asRecord, asText } from '@/components/agent/viz/spec'
import type { ReportMarker } from '@/lib/trading/backtestMarkers'

export const BACKTEST_VIZ = 'backtest'

const RUN_LINK = /^\/agent\/api\/backtests\/\d{8}-\d{6}-\d{6}-[0-9a-f]{6}\/(tearsheet|trades)$/

export interface BacktestMetrics {
  netProfit: number | null
  totalReturnPct: number | null
  cagrPct: number | null
  maxDrawdownPct: number | null
  maxDrawdownAmount: number | null
  trades: number | null
  openTrades: number | null
  winRatePct: number | null
  profitFactor: number | null
  sharpe: number | null
  exposurePct: number | null
  totalCosts: number | null
  endEquity: number | null
}

export interface CurvePoint {
  /** Seconds since the epoch. */
  time: number
  equity: number
  drawdownPct: number | null
  benchmark: number | null
}

export interface BacktestTrade {
  entryTime: string
  exitTime: string
  quantity: number | null
  entryPrice: number | null
  exitPrice: number | null
  netPnl: number | null
  returnPct: number | null
  exitReason: string
}

export interface BacktestView {
  strategy: string
  symbol: string
  exchange: string
  interval: string
  start: string
  end: string
  capital: number | null
  positionSize: string
  benchmark: string
  benchmarkReturnPct: number | null
  metrics: BacktestMetrics
  curve: CurvePoint[]
  yearly: { year: string; returnPct: number }[]
  bestTrades: BacktestTrade[]
  worstTrades: BacktestTrade[]
  markers: ReportMarker[]
  tearsheetUrl: string | null
  tradesUrl: string | null
  code: string
}

const METRIC_KEYS: Record<keyof BacktestMetrics, string> = {
  netProfit: 'net_profit',
  totalReturnPct: 'total_return_pct',
  cagrPct: 'cagr_pct',
  maxDrawdownPct: 'max_drawdown_pct',
  maxDrawdownAmount: 'max_drawdown_amount',
  trades: 'trades',
  openTrades: 'open_trades',
  winRatePct: 'win_rate_pct',
  profitFactor: 'profit_factor',
  sharpe: 'sharpe',
  exposurePct: 'exposure_pct',
  totalCosts: 'total_costs',
  endEquity: 'end_equity',
}

function metricsOf(value: unknown): BacktestMetrics {
  const row = asRecord(value) ?? {}
  return Object.fromEntries(
    Object.entries(METRIC_KEYS).map(([name, key]) => [name, asNumber(row[key])])
  ) as unknown as BacktestMetrics
}

function curveOf(value: unknown): CurvePoint[] {
  if (!Array.isArray(value)) return []
  const points: CurvePoint[] = []
  for (const entry of value) {
    const row = asRecord(entry)
    const time = asNumber(row?.time)
    const equity = asNumber(row?.equity)
    if (!row || time === null || equity === null) continue
    points.push({
      time,
      equity,
      drawdownPct: asNumber(row.drawdown_pct),
      benchmark: asNumber(row.benchmark),
    })
  }
  return points
}

function yearlyOf(value: unknown): { year: string; returnPct: number }[] {
  if (!Array.isArray(value)) return []
  return value.flatMap((entry) => {
    if (!Array.isArray(entry) || entry.length !== 2) return []
    const year = asText(String(entry[0] ?? ''))
    const returnPct = asNumber(entry[1])
    return year && returnPct !== null ? [{ year, returnPct }] : []
  })
}

function tradesOf(value: unknown): BacktestTrade[] {
  if (!Array.isArray(value)) return []
  return value.flatMap((entry) => {
    const row = asRecord(entry)
    if (!row) return []
    return [
      {
        entryTime: asText(row.entry_time) ?? '',
        exitTime: asText(row.exit_time) ?? '',
        quantity: asNumber(row.quantity),
        entryPrice: asNumber(row.entry_price),
        exitPrice: asNumber(row.exit_price),
        netPnl: asNumber(row.net_pnl),
        returnPct: asNumber(row.return_pct),
        exitReason: asText(row.exit_reason) ?? '',
      },
    ]
  })
}

function markersOf(value: unknown): ReportMarker[] {
  if (!Array.isArray(value)) return []
  return value.flatMap((entry) => {
    const row = asRecord(entry)
    return row ? [row as ReportMarker] : []
  })
}

function runLink(value: unknown): string | null {
  const link = asText(value)
  return link && RUN_LINK.test(link) ? link : null
}

/**
 * Read a backtest card's spec.
 *
 * @param spec - The `spec` of a `backtest` viz item, straight off the wire.
 * @returns The card, or `null` when the spec names no strategy or no symbol,
 *   which the card reads as "nothing to draw".
 */
export function readBacktest(spec: Record<string, unknown>): BacktestView | null {
  const strategy = asText(spec.strategy)
  const symbol = asText(spec.symbol)
  if (!strategy || !symbol) return null
  const period = asRecord(spec.period) ?? {}
  return {
    strategy,
    symbol,
    exchange: asText(spec.exchange) ?? 'NSE',
    interval: asText(spec.interval) ?? '',
    start: asText(period.start) ?? '',
    end: asText(period.end) ?? '',
    capital: asNumber(spec.capital),
    positionSize: asText(spec.position_size) ?? '',
    benchmark: asText(spec.benchmark) ?? '',
    benchmarkReturnPct: asNumber(spec.benchmark_return_pct),
    metrics: metricsOf(spec.metrics),
    curve: curveOf(spec.curve),
    yearly: yearlyOf(spec.yearly),
    bestTrades: tradesOf(spec.best_trades),
    worstTrades: tradesOf(spec.worst_trades),
    markers: markersOf(spec.markers),
    tearsheetUrl: runLink(spec.tearsheet_url),
    tradesUrl: runLink(spec.trades_url),
    code: typeof spec.code === 'string' ? spec.code : '',
  }
}

/** Whether a backtest ran on the instrument and interval a chart shows. */
export function isOnChart(
  view: Pick<BacktestView, 'symbol' | 'exchange' | 'interval'>,
  chart: { symbol: string; exchange: string; interval: string } | null
): boolean {
  if (!chart) return false
  return (
    view.symbol.toUpperCase() === chart.symbol.toUpperCase() &&
    view.exchange.toUpperCase() === chart.exchange.toUpperCase() &&
    view.interval === chart.interval
  )
}

/** Each point of a series as SVG coordinates in a `width` by `height` box, oldest at the left. */
export function polyline(
  values: readonly (number | null)[],
  width: number,
  height: number,
  range: { low: number; high: number }
): string {
  const span = range.high - range.low || 1
  const step = values.length > 1 ? width / (values.length - 1) : 0
  return values
    .map((value, index) =>
      value === null
        ? null
        : `${(index * step).toFixed(1)},${(height - ((value - range.low) / span) * height).toFixed(1)}`
    )
    .filter((point): point is string => point !== null)
    .join(' ')
}

/** The lowest and highest of the numbers given, ignoring the missing ones. */
export function rangeOf(...series: readonly (readonly (number | null)[])[]): {
  low: number
  high: number
} {
  let low = Number.POSITIVE_INFINITY
  let high = Number.NEGATIVE_INFINITY
  for (const values of series) {
    for (const value of values) {
      if (value === null) continue
      low = Math.min(low, value)
      high = Math.max(high, value)
    }
  }
  return Number.isFinite(low) ? { low, high } : { low: 0, high: 1 }
}
