/**
 * Compact Stress & Sweep Archive browser inside the Stress Test tab.
 * Lets traders filter, pin, delete, and reload past Robustness scorecards or
 * collated Parameter Sweep heatmaps (2D/3D) without recomputing.
 */

import { Activity, Braces, Grid3x3, Play, RefreshCw, Search, Star, Trash2, X } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import {
  type ArchivedStressDetail,
  type ArchivedStressSummary,
  type StressArchiveFacets,
  type StressArchiveFilters,
  stressArchiveApi,
} from '@/api/stressArchive'
import { moneyText, signedMoney } from '@/lib/trading/backtestFormat'
import { cn } from '@/lib/utils'

interface Props {
  refreshSignal?: number
  onLoadRun: (detail: ArchivedStressDetail) => void
  onOpenScriptSource?: (file: string) => void
}

function formatTime(ms: number): string {
  try {
    return new Intl.DateTimeFormat('en-IN', {
      day: '2-digit',
      month: 'short',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    }).format(new Date(ms))
  } catch {
    return new Date(ms).toISOString().slice(5, 16).replace('T', ' ')
  }
}

export function BacktestStressArchiveList({ refreshSignal = 0, onLoadRun, onOpenScriptSource }: Props) {
  const [filters, setFilters] = useState<StressArchiveFilters>({
    kind: 'all',
    sortBy: 'createdAt',
    sortDir: 'desc',
    limit: 200,
  })
  const [searchInput, setSearchInput] = useState('')
  const [runs, setRuns] = useState<ArchivedStressSummary[]>([])
  const [facets, setFacets] = useState<StressArchiveFacets | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadingId, setLoadingId] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    const t = window.setTimeout(() => {
      setFilters((f) => (f.q === searchInput ? f : { ...f, q: searchInput }))
    }, 180)
    return () => window.clearTimeout(t)
  }, [searchInput])

  const loadList = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const res = await stressArchiveApi.listRuns(filters)
      setRuns(res.runs ?? [])
      setFacets(res.facets ?? null)
    } catch {
      setError('Could not load Stress & Sweep archive.')
    } finally {
      setLoading(false)
    }
  }, [filters])

  useEffect(() => {
    void loadList()
  }, [loadList, refreshSignal])

  const handleOpen = async (id: string) => {
    setLoadingId(id)
    try {
      const detail = await stressArchiveApi.getRun(id)
      onLoadRun(detail)
    } catch {
      setError('Failed to load archived stress run.')
    } finally {
      setLoadingId(null)
    }
  }

  const handlePin = async (run: ArchivedStressSummary) => {
    try {
      await stressArchiveApi.updateRun(run.id, { isFavorite: !run.isFavorite })
      void loadList()
    } catch {
      // ignore
    }
  }

  const handleDelete = async (id: string) => {
    try {
      await stressArchiveApi.deleteRun(id)
      void loadList()
    } catch {
      // ignore
    }
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2">
      {/* Compact Filters */}
      <div className="flex flex-wrap items-center gap-1.5 rounded border border-border bg-card/50 p-1.5 text-[11px]">
        <div className="relative min-w-[160px] flex-1 max-w-xs">
          <Search className="pointer-events-none absolute top-1.5 left-2 h-3.5 w-3.5 text-muted-foreground" />
          <input
            type="text"
            value={searchInput}
            onChange={(e) => setSearchInput(e.target.value)}
            placeholder="Search symbol, strategy..."
            className="h-7 w-full rounded border border-border bg-background pr-6 pl-7 text-[11px]"
          />
          {searchInput && (
            <button
              type="button"
              onClick={() => setSearchInput('')}
              className="absolute top-1.5 right-1.5 text-muted-foreground hover:text-foreground"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>

        <div className="inline-flex h-7 items-center gap-0.5 rounded border border-border bg-background p-0.5">
          {(['all', 'robustness', 'sweep'] as const).map((k) => (
            <button
              key={k}
              type="button"
              onClick={() => setFilters((f) => ({ ...f, kind: k }))}
              className={cn(
                'h-5.5 rounded px-2 text-[11px]',
                (filters.kind ?? 'all') === k
                  ? 'bg-accent font-medium text-foreground'
                  : 'text-muted-foreground hover:text-foreground'
              )}
            >
              {k === 'all' ? 'All' : k === 'robustness' ? 'Robustness' : 'Sweeps'}
            </button>
          ))}
        </div>

        <select
          aria-label="Filter stress archive by security"
          value={filters.security ?? ''}
          onChange={(e) => setFilters((f) => ({ ...f, security: e.target.value || undefined }))}
          className="h-7 rounded border border-border bg-background px-1.5 text-[11px]"
        >
          <option value="">All Securities</option>
          {(facets?.symbols ?? []).map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </select>

        <select
          aria-label="Filter stress archive by strategy"
          value={filters.strategy ?? ''}
          onChange={(e) => setFilters((f) => ({ ...f, strategy: e.target.value || undefined }))}
          className="h-7 rounded border border-border bg-background px-1.5 text-[11px]"
        >
          <option value="">All Strategies</option>
          {(facets?.strategies ?? []).map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </select>

        <button
          type="button"
          onClick={() => setFilters((f) => ({ ...f, favorites: !f.favorites }))}
          className={cn(
            'inline-flex h-7 items-center gap-1 rounded border border-border px-2 text-[11px]',
            filters.favorites
              ? 'border-amber-500/50 bg-amber-500/15 text-amber-400'
              : 'text-muted-foreground hover:bg-accent'
          )}
        >
          <Star className={cn('h-3 w-3', filters.favorites && 'fill-current')} />
          Pinned
        </button>

        <button
          type="button"
          onClick={() => void loadList()}
          className="ml-auto inline-flex h-7 items-center gap-1 rounded border border-border px-2 text-[11px] hover:bg-accent"
        >
          <RefreshCw className={cn('h-3 w-3', loading && 'animate-spin')} />
          Refresh
        </button>
      </div>

      {error && (
        <div className="rounded border border-destructive/40 bg-destructive/10 px-2.5 py-1.5 text-xs text-destructive">
          {error}
        </div>
      )}

      {/* Archive Table */}
      <div className="min-h-0 flex-1 overflow-auto rounded border border-border bg-card/30">
        <table className="w-full text-[11px]">
          <thead className="sticky top-0 z-10 border-b border-border bg-muted/85 backdrop-blur">
            <tr>
              <th className="w-7 px-1.5 py-1.5 text-center">★</th>
              <th className="px-2 py-1.5 text-left font-medium text-muted-foreground">Ran</th>
              <th className="px-2 py-1.5 text-left font-medium text-muted-foreground">Type</th>
              <th className="px-2 py-1.5 text-left font-medium text-muted-foreground">Security</th>
              <th className="px-2 py-1.5 text-left font-medium text-muted-foreground">Strategy</th>
              <th className="px-2 py-1.5 text-center font-medium text-muted-foreground">TF</th>
              <th className="px-2 py-1.5 text-left font-medium text-muted-foreground">Result</th>
              <th className="px-2 py-1.5 text-right font-medium text-muted-foreground">Best Net</th>
              <th className="px-2 py-1.5 text-right font-medium text-muted-foreground">Actions</th>
            </tr>
          </thead>
          <tbody className="font-mono tabular-nums">
            {runs.length === 0 ? (
              <tr>
                <td colSpan={9} className="px-4 py-8 text-center font-sans text-muted-foreground">
                  {loading
                    ? 'Loading Stress & Sweep archive...'
                    : 'No saved stress tests or sweeps yet. Run a Stress Suite or Parameter Sweep to archive it automatically.'}
                </td>
              </tr>
            ) : (
              runs.map((run) => (
                <tr
                  key={run.id}
                  onClick={() => void handleOpen(run.id)}
                  className="cursor-pointer border-t border-border transition-colors hover:bg-accent/40"
                >
                  <td
                    className="px-1.5 py-1 text-center"
                    onClick={(e) => e.stopPropagation()}
                  >
                    <button
                      type="button"
                      onClick={() => void handlePin(run)}
                      className={cn(
                        'p-0.5 hover:text-amber-400',
                        run.isFavorite ? 'text-amber-400' : 'text-muted-foreground/40'
                      )}
                      aria-label={run.isFavorite ? 'Unpin stress run' : 'Pin stress run'}
                    >
                      <Star className={cn('h-3 w-3', run.isFavorite && 'fill-current')} />
                    </button>
                  </td>
                  <td className="px-2 py-1 whitespace-nowrap text-[10px] text-muted-foreground">
                    {formatTime(run.createdAt)}
                  </td>
                  <td className="px-2 py-1 font-sans">
                    <span
                      className={cn(
                        'inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-medium',
                        run.kind === 'sweep'
                          ? 'bg-sky-500/15 text-sky-400'
                          : 'bg-primary/15 text-primary'
                      )}
                    >
                      {run.kind === 'sweep' ? (
                        <Grid3x3 className="h-3 w-3" />
                      ) : (
                        <Activity className="h-3 w-3" />
                      )}
                      {run.kind === 'sweep' ? 'Sweep' : 'Robustness'}
                    </span>
                  </td>
                  <td className="px-2 py-1 font-sans">
                    <div className="font-medium leading-tight">{run.symbol}</div>
                    <div className="text-[10px] text-muted-foreground">
                      {run.exchange} · {run.startDate} → {run.endDate}
                    </div>
                  </td>
                  <td className="px-2 py-1 font-sans">
                    <div className="max-w-[150px] truncate" title={run.strategyFile}>
                      {run.strategyFile}
                    </div>
                  </td>
                  <td className="px-2 py-1 text-center">{run.interval}</td>
                  <td className="px-2 py-1 font-sans text-[11px]">
                    {run.kind === 'robustness' ? (
                      <span
                        className={cn(
                          'font-medium',
                          run.grade === 'Robust'
                            ? 'text-emerald-500'
                            : run.grade === 'Moderate'
                              ? 'text-amber-500'
                              : 'text-destructive'
                        )}
                      >
                        {run.grade ?? 'Scored'} · {run.score ?? 0}/100
                      </span>
                    ) : (
                      <span className="text-muted-foreground">
                        {run.comboCount} runs · {run.axes.length}D
                      </span>
                    )}
                  </td>
                  <td
                    className={cn(
                      'px-2 py-1 text-right font-semibold',
                      run.bestNetProfit >= 0 ? 'text-emerald-500' : 'text-destructive'
                    )}
                  >
                    {run.kind === 'sweep'
                      ? signedMoney(run.bestNetProfit, run.currency)
                      : moneyText(run.baselineNetProfit, run.currency)}
                  </td>
                  <td
                    className="px-2 py-1 text-right whitespace-nowrap"
                    onClick={(e) => e.stopPropagation()}
                  >
                    <div className="inline-flex items-center gap-1">
                      <button
                        type="button"
                        disabled={loadingId === run.id}
                        onClick={() => void handleOpen(run.id)}
                        className="inline-flex h-6 items-center gap-1 rounded border border-border px-2 text-[10px] hover:bg-accent"
                      >
                        <Play className="h-2.5 w-2.5" />
                        Load
                      </button>
                      {onOpenScriptSource && (
                        <button
                          type="button"
                          onClick={() => onOpenScriptSource(run.strategyFile)}
                          className="rounded border border-border p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
                          title="Open strategy source code"
                          aria-label="Open strategy source code"
                        >
                          <Braces className="h-3 w-3" />
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={() => void handleDelete(run.id)}
                        className="rounded border border-border p-1 text-muted-foreground hover:border-destructive/50 hover:text-destructive"
                        aria-label="Delete stress run"
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    </div>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  )
}
