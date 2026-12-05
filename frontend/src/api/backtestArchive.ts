import { webClient } from './client'

export interface ArchivedBacktestSummary {
  id: string
  strategyFile: string
  strategyName: string
  symbol: string
  underlying: string
  exchange: string
  interval: string
  startDate: string
  endDate: string
  currency: string
  barCount: number
  ranMs: number
  netProfit: number
  returnPercent: number
  grossProfit: number
  grossLoss: number
  tradeCount: number
  winRate: number | null
  profitFactor: number | null
  expectancy: number | null
  maxDrawdown: number
  maxDrawdownPercent: number | null
  maxRunUp: number | null
  capital: number | null
  isFavorite: boolean
  triggerSource: 'manual' | 'auto'
  notes: string
  tags: string[]
  summary: Record<string, unknown>
  inputs: Record<string, unknown>
  declared: Record<string, unknown>
  contract: Record<string, unknown>
  instrument: Record<string, unknown>
  createdAt: number
  updatedAt: number
  deduplicated?: boolean
}

export interface ArchivedBacktestDetail extends ArchivedBacktestSummary {
  trades: Record<string, unknown>[]
  equity: Record<string, unknown>[]
}

export interface ArchiveAggregates {
  totalRuns: number
  profitableRuns: number
  losingRuns: number
  breakevenRuns: number
  totalNetProfit: number
  avgNetProfit: number
  avgReturnPercent: number
  avgWinRate: number | null
  totalTrades: number
  bestRun: { id: string; symbol: string; strategyFile: string; netProfit: number } | null
  worstRun: { id: string; symbol: string; strategyFile: string; netProfit: number } | null
}

export interface ArchiveFacets {
  strategies: string[]
  symbols: string[]
  underlyings: string[]
  intervals: string[]
  exchanges: string[]
}

export interface ArchiveFilters {
  security?: string
  strategy?: string
  pnl?: 'all' | 'profit' | 'loss' | 'breakeven'
  interval?: string
  exchange?: string
  q?: string
  minPnl?: string
  maxPnl?: string
  minWinRate?: string
  favorites?: boolean
  sortBy?: string
  sortDir?: 'asc' | 'desc'
  limit?: number
  offset?: number
}

export interface BacktestArchiveListResponse {
  status: 'success' | 'error'
  runs: ArchivedBacktestSummary[]
  total: number
  aggregates: ArchiveAggregates
  facets: ArchiveFacets
}

export interface SaveArchivedBacktestPayload {
  strategyFile: string
  strategyName?: string
  symbol: string
  exchange: string
  interval: string
  startDate: string
  endDate: string
  currency?: string
  barCount?: number
  ranMs?: number
  triggerSource?: 'manual' | 'auto'
  summary: Record<string, unknown>
  inputs: Record<string, unknown>
  declared?: Record<string, unknown>
  contract?: Record<string, unknown>
  instrument?: Record<string, unknown>
  trades: readonly Record<string, unknown>[]
  equity: readonly Record<string, unknown>[]
}

/**
 * Keep archived equity curves lightweight (~<= 1500 points) while preserving
 * every slice's peak and trough so Equity & Drawdown charts look identical.
 */
export function compressEquityForArchive(
  points: readonly Record<string, unknown>[],
  maxSlices = 750
): Record<string, unknown>[] {
  if (points.length <= maxSlices * 2) return points.map((p) => ({ ...p }))
  const out: Record<string, unknown>[] = [{ ...points[0] }]
  const middle = points.length - 2
  for (let i = 0; i < maxSlices; i++) {
    const start = 1 + Math.floor((i * middle) / maxSlices)
    const end = 1 + Math.floor(((i + 1) * middle) / maxSlices)
    if (start >= end) continue
    let lo = start
    let hi = start
    for (let j = start + 1; j < end; j++) {
      const val = Number(points[j]?.equity ?? 0)
      if (val < Number(points[lo]?.equity ?? 0)) lo = j
      if (val > Number(points[hi]?.equity ?? 0)) hi = j
    }
    if (lo === hi) {
      out.push({ ...points[lo] })
    } else if (lo < hi) {
      out.push({ ...points[lo] }, { ...points[hi] })
    } else {
      out.push({ ...points[hi] }, { ...points[lo] })
    }
  }
  out.push({ ...points[points.length - 1] })
  return out
}

export const backtestArchiveApi = {
  listRuns: async (filters: ArchiveFilters = {}): Promise<BacktestArchiveListResponse> => {
    const params: Record<string, string> = {}
    if (filters.security) params.security = filters.security
    if (filters.strategy) params.strategy = filters.strategy
    if (filters.pnl && filters.pnl !== 'all') params.pnl = filters.pnl
    if (filters.interval) params.interval = filters.interval
    if (filters.exchange) params.exchange = filters.exchange
    if (filters.q) params.q = filters.q
    if (filters.minPnl) params.min_pnl = filters.minPnl
    if (filters.maxPnl) params.max_pnl = filters.maxPnl
    if (filters.minWinRate) params.min_win_rate = filters.minWinRate
    if (filters.favorites) params.favorites = 'true'
    if (filters.sortBy) params.sort_by = filters.sortBy
    if (filters.sortDir) params.sort_dir = filters.sortDir
    if (filters.limit !== undefined) params.limit = String(filters.limit)
    if (filters.offset !== undefined) params.offset = String(filters.offset)

    const res = await webClient.get<BacktestArchiveListResponse>('/backtest-archive/api/runs', {
      params,
    })
    return res.data
  },

  saveRun: async (payload: SaveArchivedBacktestPayload): Promise<ArchivedBacktestSummary> => {
    const res = await webClient.post<{ status: string; run: ArchivedBacktestSummary }>(
      '/backtest-archive/api/runs',
      {
        ...payload,
        equity: compressEquityForArchive(payload.equity),
      }
    )
    return res.data.run
  },

  getRun: async (runId: string): Promise<ArchivedBacktestDetail> => {
    const res = await webClient.get<{ status: string; run: ArchivedBacktestDetail }>(
      `/backtest-archive/api/runs/${encodeURIComponent(runId)}`
    )
    return res.data.run
  },

  updateRun: async (
    runId: string,
    patch: { notes?: string; tags?: string[]; isFavorite?: boolean }
  ): Promise<ArchivedBacktestSummary> => {
    const res = await webClient.patch<{ status: string; run: ArchivedBacktestSummary }>(
      `/backtest-archive/api/runs/${encodeURIComponent(runId)}`,
      patch
    )
    return res.data.run
  },

  deleteRun: async (runId: string): Promise<void> => {
    await webClient.delete(`/backtest-archive/api/runs/${encodeURIComponent(runId)}`)
  },

  clearRuns: async (): Promise<number> => {
    const res = await webClient.delete<{ status: string; deleted: number }>(
      '/backtest-archive/api/runs'
    )
    return res.data.deleted ?? 0
  },

  deduplicateRuns: async (): Promise<number> => {
    const res = await webClient.post<{ status: string; removed: number }>(
      '/backtest-archive/api/deduplicate'
    )
    return res.data.removed ?? 0
  },
}
