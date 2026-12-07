import type { SweepRunResult } from '@/lib/trading/backtestSweep'
import { webClient } from './client'

export type StressArchiveKind = 'robustness' | 'sweep'

export interface ArchivedStressSummary {
  id: string
  kind: StressArchiveKind
  contextKey: string
  strategyFile: string
  strategyName: string
  strategyHash: string
  symbol: string
  underlying: string
  exchange: string
  interval: string
  startDate: string
  endDate: string
  currency: string
  barCount: number
  grade: 'Robust' | 'Moderate' | 'Fragile' | null
  score: number | null
  breakEvenSlippage: number | null
  baselineNetProfit: number
  bestNetProfit: number
  bestPlateauNetProfit: number | null
  comboCount: number
  isFavorite: boolean
  notes: string
  tags: string[]
  axes: Array<{ key: string; label: string; values: Array<string | number | boolean> }>
  inputs: Record<string, unknown>
  createdAt: number
  updatedAt: number
  deduplicated?: boolean
}

export interface ArchivedStressDetail extends ArchivedStressSummary {
  payload: Record<string, unknown>
  cells?: SweepRunResult[]
}

export interface StressArchiveFacets {
  strategies: string[]
  symbols: string[]
  underlyings: string[]
  intervals: string[]
}

export interface StressArchiveFilters {
  kind?: 'all' | StressArchiveKind
  security?: string
  strategy?: string
  interval?: string
  grade?: string
  q?: string
  favorites?: boolean
  sortBy?: string
  sortDir?: 'asc' | 'desc'
  limit?: number
  offset?: number
}

export interface StressArchiveListResponse {
  status: 'success' | 'error'
  runs: ArchivedStressSummary[]
  total: number
  facets: StressArchiveFacets
}

export interface SaveStressArchivePayload {
  kind: StressArchiveKind
  contextKey?: string
  strategyFile: string
  strategyName?: string
  strategyHash?: string
  symbol: string
  exchange: string
  interval: string
  startDate: string
  endDate: string
  currency?: string
  barCount: number
  grade?: 'Robust' | 'Moderate' | 'Fragile' | null
  score?: number | null
  breakEvenSlippage?: number | null
  baselineNetProfit?: number
  bestNetProfit?: number
  bestPlateauNetProfit?: number | null
  comboCount?: number
  axes?: Array<{ key: string; label: string; values: Array<string | number | boolean> }>
  inputs?: Record<string, unknown>
  payload: Record<string, unknown>
  cells?: SweepRunResult[]
}

export const stressArchiveApi = {
  listRuns: async (filters: StressArchiveFilters = {}): Promise<StressArchiveListResponse> => {
    const params: Record<string, string> = {}
    if (filters.kind && filters.kind !== 'all') params.kind = filters.kind
    if (filters.security) params.security = filters.security
    if (filters.strategy) params.strategy = filters.strategy
    if (filters.interval) params.interval = filters.interval
    if (filters.grade) params.grade = filters.grade
    if (filters.q) params.q = filters.q
    if (filters.favorites) params.favorites = 'true'
    if (filters.sortBy) params.sort_by = filters.sortBy
    if (filters.sortDir) params.sort_dir = filters.sortDir
    if (filters.limit !== undefined) params.limit = String(filters.limit)
    if (filters.offset !== undefined) params.offset = String(filters.offset)

    const res = await webClient.get<StressArchiveListResponse>('/stress-archive/api/runs', {
      params,
    })
    return res.data
  },

  saveRun: async (payload: SaveStressArchivePayload): Promise<ArchivedStressSummary> => {
    const res = await webClient.post<{ status: string; run: ArchivedStressSummary }>(
      '/stress-archive/api/runs',
      payload
    )
    return res.data.run
  },

  getRun: async (runId: string): Promise<ArchivedStressDetail> => {
    const res = await webClient.get<{ status: string; run: ArchivedStressDetail }>(
      `/stress-archive/api/runs/${encodeURIComponent(runId)}`
    )
    return res.data.run
  },

  updateRun: async (
    runId: string,
    patch: { notes?: string; tags?: string[]; isFavorite?: boolean }
  ): Promise<ArchivedStressSummary> => {
    const res = await webClient.patch<{ status: string; run: ArchivedStressSummary }>(
      `/stress-archive/api/runs/${encodeURIComponent(runId)}`,
      patch
    )
    return res.data.run
  },

  deleteRun: async (runId: string): Promise<void> => {
    await webClient.delete(`/stress-archive/api/runs/${encodeURIComponent(runId)}`)
  },

  getCollatedCells: async (contextKey: string): Promise<SweepRunResult[]> => {
    const res = await webClient.post<{ status: string; cells: SweepRunResult[] }>(
      '/stress-archive/api/sweep/collated',
      { contextKey }
    )
    return res.data.cells ?? []
  },

  clearCollatedContext: async (contextKey: string): Promise<number> => {
    const res = await webClient.post<{ status: string; deleted: number }>(
      '/stress-archive/api/sweep/clear-context',
      { contextKey }
    )
    return res.data.deleted ?? 0
  },
}
