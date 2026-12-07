import type { BacktestOutcome } from './backtestRun'

export interface BacktestExportContext {
  file?: string
  target?: { symbol: string; exchange: string; interval: string } | null
  from?: string
  to?: string
  inputs?: Readonly<Record<string, unknown>>
}

export interface BacktestTimelineEvent {
  seq: number
  kind: 'entry' | 'exit' | 'marker' | 'stopped'
  timestampMs: number | null
  time: string | null
  tradeIndex?: number
  side?: string
  qty?: number
  lots?: number | null
  price?: number | null
  notionalValue?: number | null
  equityNearest?: number | null
  openPositionsAtEvent?: number
  grossProfit?: number | null
  charges?: number | null
  netProfit?: number | null
  cumulativeProfit?: number | null
  detail?: Record<string, unknown>
}

export interface BacktestEventsReport {
  meta: {
    exportedAt: string
    file: string | null
    target: { symbol: string; exchange: string; interval: string } | null
    dateRange: { from: string | null; to: string | null }
    barCount: number | null
    ranMs: number | null
    ok: boolean
    problem: string | null
  }
  strategyConfig: {
    inputs: Readonly<Record<string, unknown>>
    contract: BacktestOutcome['contract'] | null
    instrument: BacktestOutcome['instrument'] | null
  }
  summary: Record<string, unknown> | null
  stopped: BacktestOutcome['stopped'] | null
  diagnostics: BacktestOutcome['diagnostics'] | null
  sizingAnalysis: {
    totalTrades: number
    minQty: number | null
    maxQty: number | null
    mostCommonQty: number | null
    distinctQuantities: Array<{ qty: number; count: number }>
    anomalousQtyTrades: Array<{
      tradeIndex: number
      side: string
      qty: number
      lots: number | null
      entryTime: string | null
      entryPrice: number | null
      notionalValue: number | null
      equityAtEntry: number | null
      openPositionsAtEntry: number
      isOpen: boolean
      extraFields: Record<string, unknown>
    }>
  }
  events: BacktestTimelineEvent[]
  trades: readonly Record<string, unknown>[]
  equityCurve: readonly Record<string, unknown>[]
}

function asNum(value: unknown): number | null {
  if (value === null || value === undefined || value === '') return null
  const n = Number(value)
  return Number.isFinite(n) ? n : null
}

function formatTimeIso(ms: number | null, timeZone: string): string | null {
  if (ms === null) return null
  try {
    return new Intl.DateTimeFormat('en-IN', {
      timeZone,
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hour12: false,
    }).format(new Date(ms))
  } catch {
    return new Date(ms).toISOString()
  }
}

function findNearestEquity(
  equityPoints: Array<{ timeMs: number; equity: number | null }>,
  targetMs: number | null
): number | null {
  if (targetMs === null || equityPoints.length === 0) return null
  let lo = 0
  let hi = equityPoints.length - 1
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1
    if (equityPoints[mid].timeMs <= targetMs) lo = mid
    else hi = mid - 1
  }
  return equityPoints[lo].equity
}

const STANDARD_TRADE_KEYS = new Set([
  'index',
  'side',
  'units',
  'quantity',
  'qty',
  'lots',
  'openedAt',
  'closedAt',
  'entryPrice',
  'exitPrice',
  'grossProfit',
  'charges',
  'netProfit',
  'cumulativeProfit',
  'isOpen',
])

function extractExtraFields(t: Record<string, unknown>): Record<string, unknown> {
  const extra: Record<string, unknown> = {}
  for (const [k, v] of Object.entries(t)) {
    if (!STANDARD_TRADE_KEYS.has(k) && v !== undefined) {
      extra[k] = v
    }
  }
  return extra
}

/**
 * Build a structured JSON report containing configuration, summary, quantity
 * distribution / outlier breakdown, full chronological events, raw trades, and equity curve.
 */
export function buildBacktestEventsReport(
  outcome: BacktestOutcome,
  context: BacktestExportContext = {}
): BacktestEventsReport {
  const timeZone = outcome.instrument?.timezone ?? 'Asia/Kolkata'
  const lotSize = outcome.contract?.lotSize && outcome.contract.lotSize > 0
    ? outcome.contract.lotSize
    : null
  const pointValue = outcome.contract?.pointValue && outcome.contract.pointValue > 0
    ? outcome.contract.pointValue
    : 1
  const trades = outcome.trades ?? []
  const equityRaw = outcome.equity ?? []

  const equityPoints = equityRaw
    .map((pt) => {
      const rawTime = asNum(pt.time ?? pt.t ?? pt.timestamp)
      if (rawTime === null) return null
      const timeMs = rawTime < 1e12 ? rawTime * 1000 : rawTime
      return {
        timeMs,
        equity: asNum(pt.equity ?? pt.value ?? pt.close),
      }
    })
    .filter((p): p is { timeMs: number; equity: number | null } => p !== null)
    .sort((a, b) => a.timeMs - b.timeMs)

  // Track open interval windows so each entry knows concurrent open positions
  const intervals = trades.map((t, idx) => {
    const openedAt = asNum(t.openedAt)
    const closedAt = asNum(t.closedAt)
    return {
      idx,
      openedAt,
      closedAt: t.isOpen ? Infinity : (closedAt ?? Infinity),
    }
  })

  const openCountAt = (ts: number | null, currentIdx: number): number => {
    if (ts === null) return 1
    let count = 0
    for (const w of intervals) {
      if (w.openedAt === null) continue
      if (w.openedAt < ts && w.closedAt > ts) count++
      else if (w.openedAt === ts && w.idx <= currentIdx) count++
    }
    return Math.max(1, count)
  }

  const rawEvents: Omit<BacktestTimelineEvent, 'seq'>[] = []
  let runningCum = 0
  const qtyCounts = new Map<number, number>()
  const parsedTrades: Array<{
    tradeIndex: number
    side: string
    qty: number
    lots: number | null
    openedAt: number | null
    entryPrice: number | null
    notionalValue: number | null
    equityAtEntry: number | null
    openPositionsAtEntry: number
    isOpen: boolean
    extraFields: Record<string, unknown>
  }> = []

  trades.forEach((t, idx) => {
    const tradeIndex = asNum(t.index) ?? idx + 1
    const side = String(t.side ?? 'unknown').toLowerCase()
    const qty = Math.abs(asNum(t.units ?? t.quantity ?? t.qty) ?? 0)
    const lots = asNum(t.lots) ?? (lotSize ? qty / lotSize : null)
    const openedAt = asNum(t.openedAt)
    const closedAt = asNum(t.closedAt)
    const entryPrice = asNum(t.entryPrice)
    const exitPrice = asNum(t.exitPrice)
    const grossProfit = asNum(t.grossProfit)
    const charges = asNum(t.charges)
    const netProfit = asNum(t.netProfit)
    if (netProfit !== null) runningCum += netProfit
    const cumulativeProfit = asNum(t.cumulativeProfit) ?? runningCum
    const notionalValue = entryPrice !== null ? qty * entryPrice * pointValue : null
    const equityAtEntry = findNearestEquity(equityPoints, openedAt)
    const openPositionsAtEntry = openCountAt(openedAt, idx)
    const extraFields = extractExtraFields(t)

    qtyCounts.set(qty, (qtyCounts.get(qty) ?? 0) + 1)
    parsedTrades.push({
      tradeIndex,
      side,
      qty,
      lots,
      openedAt,
      entryPrice,
      notionalValue,
      equityAtEntry,
      openPositionsAtEntry,
      isOpen: Boolean(t.isOpen),
      extraFields,
    })

    rawEvents.push({
      kind: 'entry',
      timestampMs: openedAt,
      time: formatTimeIso(openedAt, timeZone),
      tradeIndex,
      side,
      qty,
      lots,
      price: entryPrice,
      notionalValue,
      equityNearest: equityAtEntry,
      openPositionsAtEvent: openPositionsAtEntry,
      ...(Object.keys(extraFields).length > 0 ? { detail: extraFields } : {}),
    })

    if (!t.isOpen && closedAt !== null) {
      rawEvents.push({
        kind: 'exit',
        timestampMs: closedAt,
        time: formatTimeIso(closedAt, timeZone),
        tradeIndex,
        side,
        qty,
        lots,
        price: exitPrice,
        notionalValue: exitPrice !== null ? qty * exitPrice * pointValue : null,
        equityNearest: findNearestEquity(equityPoints, closedAt),
        grossProfit,
        charges,
        netProfit,
        cumulativeProfit,
      })
    }
  })

  for (const m of outcome.markers ?? []) {
    const rawT = asNum(m.time ?? m.t ?? m.timestamp)
    const ms = rawT !== null ? (rawT < 1e12 ? rawT * 1000 : rawT) : null
    rawEvents.push({
      kind: 'marker',
      timestampMs: ms,
      time: formatTimeIso(ms, timeZone),
      detail: { ...m },
    })
  }

  if (outcome.stopped) {
    const ms = asNum(outcome.stopped.barTime)
    rawEvents.push({
      kind: 'stopped',
      timestampMs: ms,
      time: formatTimeIso(ms, timeZone),
      detail: { ...outcome.stopped },
    })
  }

  const kindOrder: Record<BacktestTimelineEvent['kind'], number> = {
    marker: 0,
    entry: 1,
    exit: 2,
    stopped: 3,
  }
  rawEvents.sort((a, b) => {
    const ta = a.timestampMs ?? Number.MAX_SAFE_INTEGER
    const tb = b.timestampMs ?? Number.MAX_SAFE_INTEGER
    if (ta !== tb) return ta - tb
    return kindOrder[a.kind] - kindOrder[b.kind]
  })

  const events: BacktestTimelineEvent[] = rawEvents.map((ev, i) => ({
    seq: i + 1,
    ...ev,
  }))

  const distinctQuantities = [...qtyCounts.entries()]
    .map(([qty, count]) => ({ qty, count }))
    .sort((a, b) => b.count - a.count || a.qty - b.qty)
  const qtys = parsedTrades.map((t) => t.qty)
  const minQty = qtys.length > 0 ? Math.min(...qtys) : null
  const maxQty = qtys.length > 0 ? Math.max(...qtys) : null
  const mostCommonQty = distinctQuantities[0]?.qty ?? null
  const anomalousQtyTrades =
    mostCommonQty === null
      ? []
      : parsedTrades
          .filter((t) => t.qty !== mostCommonQty)
          .map((t) => ({
            tradeIndex: t.tradeIndex,
            side: t.side,
            qty: t.qty,
            lots: t.lots,
            entryTime: formatTimeIso(t.openedAt, timeZone),
            entryPrice: t.entryPrice,
            notionalValue: t.notionalValue,
            equityAtEntry: t.equityAtEntry,
            openPositionsAtEntry: t.openPositionsAtEntry,
            isOpen: t.isOpen,
            extraFields: t.extraFields,
          }))

  return {
    meta: {
      exportedAt: new Date().toISOString(),
      file: context.file ?? null,
      target: context.target ?? null,
      dateRange: {
        from: context.from ?? null,
        to: context.to ?? null,
      },
      barCount: outcome.barCount ?? null,
      ranMs: outcome.ranMs ?? null,
      ok: outcome.ok,
      problem: outcome.problem ?? null,
    },
    strategyConfig: {
      inputs: context.inputs ?? {},
      contract: outcome.contract ?? null,
      instrument: outcome.instrument ?? null,
    },
    summary: outcome.summary ?? null,
    stopped: outcome.stopped ?? null,
    diagnostics: outcome.diagnostics ?? null,
    sizingAnalysis: {
      totalTrades: parsedTrades.length,
      minQty,
      maxQty,
      mostCommonQty,
      distinctQuantities,
      anomalousQtyTrades,
    },
    events,
    trades,
    equityCurve: equityRaw,
  }
}

export function downloadBacktestEventsJson(
  outcome: BacktestOutcome,
  context: BacktestExportContext = {}
): void {
  const payload = buildBacktestEventsReport(outcome, context)
  const blob = new Blob([JSON.stringify(payload, null, 2)], {
    type: 'application/json;charset=utf-8',
  })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  const baseName = (context.file || context.target?.symbol || 'backtest')
    .replace(/[^a-zA-Z0-9._-]+/g, '_')
    .slice(0, 60)
  a.download = `${baseName}-events.json`
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  URL.revokeObjectURL(url)
}
