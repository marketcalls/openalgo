/**
 * Links into the /trading terminal for one instrument.
 *
 * The order book, trade book and positions pages show symbols a trader wants
 * to look at on a chart. They link to `/trading?symbol=...&exchange=...`, and
 * the terminal loads that instrument into its focused pane once the page is
 * up, then drops the parameters so a refresh does not undo a later change.
 */
import type { SearchRow } from './terminal'

const SYMBOL = 'symbol'
const EXCHANGE = 'exchange'
const OPEN_PANEL = 'openPanel'
const BT_FILE = 'btFile'
const BT_FROM = 'btFrom'
const BT_TO = 'btTo'
const BT_INPUTS = 'btInputs'
const SCRIPT_FILE = 'scriptFile'

export function scriptHref(
  file: string,
  target?: { symbol: string; exchange: string; interval?: string } | null
): string {
  const params = new URLSearchParams({
    [OPEN_PANEL]: 'scripts',
    [SCRIPT_FILE]: file,
  })
  if (target?.symbol && target?.exchange) {
    params.set(SYMBOL, target.symbol)
    params.set(EXCHANGE, target.exchange)
    if (target.interval) params.set('interval', target.interval)
  }
  return `/trading?${params.toString()}`
}

export function readScriptLinkRequest(params: URLSearchParams): string | null {
  if (params.get(OPEN_PANEL) !== 'scripts') return null
  const file = params.get(SCRIPT_FILE)?.trim() ?? ''
  return file || null
}

export function hasPanelLinkRequest(params: URLSearchParams): boolean {
  return params.has(OPEN_PANEL) || params.has(SCRIPT_FILE) || params.has(BT_FILE)
}

export interface BacktestLinkRequest {
  file?: string
  from?: string
  to?: string
  inputs?: Record<string, string>
  openPanel?: boolean
}

export function readBacktestLinkRequest(params: URLSearchParams): BacktestLinkRequest | null {
  const openPanel = params.get(OPEN_PANEL) === 'backtest'
  const file = params.get(BT_FILE)?.trim() || undefined
  const from = params.get(BT_FROM)?.trim() || undefined
  const to = params.get(BT_TO)?.trim() || undefined
  let inputs: Record<string, string> | undefined
  const rawInputs = params.get(BT_INPUTS)
  if (rawInputs) {
    try {
      const parsed = JSON.parse(rawInputs) as unknown
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
        const clean: Record<string, string> = {}
        for (const [k, v] of Object.entries(parsed as Record<string, unknown>)) {
          if (typeof v === 'string') clean[k] = v
        }
        inputs = clean
      }
    } catch {
      // Ignore malformed btInputs
    }
  }
  if (!openPanel && !file && !from && !to && !inputs) return null
  return { file, from, to, inputs, openPanel }
}

/** The path that opens `symbol` on `exchange` in the chart terminal. */
export function chartHref(symbol: string, exchange: string): string {
  const params = new URLSearchParams({ [SYMBOL]: symbol, [EXCHANGE]: exchange })
  return `/trading?${params.toString()}`
}

/**
 * The instrument a link asked for, or null when it asked for none.
 *
 * Both parts are required: a symbol without its exchange names more than one
 * instrument, and guessing one would chart the wrong thing.
 */
export function readChartRequest(params: URLSearchParams): SearchRow | null {
  const symbol = params.get(SYMBOL)?.trim() ?? ''
  const exchange = params.get(EXCHANGE)?.trim().toUpperCase() ?? ''
  if (!symbol || !exchange) return null
  return { symbol, exchange }
}

/** Whether the URL carries either part of a chart request. */
export function hasChartRequest(params: URLSearchParams): boolean {
  return params.has(SYMBOL) || params.has(EXCHANGE)
}

/** The same parameters without the chart request, for replacing the URL. */
export function withoutChartRequest(params: URLSearchParams): URLSearchParams {
  const next = new URLSearchParams(params)
  next.delete(SYMBOL)
  next.delete(EXCHANGE)
  next.delete(OPEN_PANEL)
  next.delete(BT_FILE)
  next.delete(BT_FROM)
  next.delete(BT_TO)
  next.delete(BT_INPUTS)
  next.delete(SCRIPT_FILE)
  return next
}
