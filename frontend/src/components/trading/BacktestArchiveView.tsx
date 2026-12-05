import {
  ArrowUpDown,
  BarChart2,
  ExternalLink,
  RefreshCw,
  Search,
  Star,
  Table2,
  Trash2,
  X,
} from 'lucide-react'
import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  type ArchivedBacktestDetail,
  type ArchivedBacktestSummary,
  type ArchiveFilters,
  type BacktestArchiveListResponse,
  backtestArchiveApi,
} from '@/api/backtestArchive'
import { moneyText, signedPercent } from '@/lib/trading/backtestFormat'
import { cn } from '@/lib/utils'
import { BacktestChart, type CurvePoint } from './BacktestChart'
import { BacktestTradesModal } from './BacktestTradesModal'

interface Props {
  /** Compact mode when embedded inside the popped-out BacktestPanel dialog. */
  compact?: boolean
  /** Bump to reload list when a new backtest completes while archive is open. */
  refreshSignal?: number
  /** Navigate chart to a trade bar if user clicks a trade inside /trading. */
  onSelectTrade?: (timeSec: number) => void
  /** Optional handler to open symbol+interval in trading chart directly. */
  onOpenChart?: (symbol: string, exchange: string, interval: string) => void
}

type InspectorTab = 'equity' | 'drawdown' | 'trades' | 'inputs' | 'notes'

function formatRanAt(ms: number): string {
  try {
    return new Intl.DateTimeFormat('en-IN', {
      day: '2-digit',
      month: 'short',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    }).format(new Date(ms))
  } catch {
    return new Date(ms).toISOString().slice(0, 16).replace('T', ' ')
  }
}

function safeMoney(value: unknown, currency = 'INR'): string {
  const n = Number(value)
  return Number.isFinite(n) ? moneyText(n, currency) : '-'
}

function safePercent(value: unknown): string {
  const n = Number(value)
  return Number.isFinite(n) ? signedPercent(n * 100) : '-'
}

function safeWinRate(value: unknown): string {
  const n = Number(value)
  return Number.isFinite(n) ? `${(n * 100).toFixed(1)}%` : '-'
}

export function BacktestArchiveView({
  compact = false,
  refreshSignal = 0,
  onSelectTrade,
  onOpenChart,
}: Props) {
  const [filters, setFilters] = useState<ArchiveFilters>({
    pnl: 'all',
    sortBy: 'createdAt',
    sortDir: 'desc',
    limit: 200,
  })
  const [searchInput, setSearchInput] = useState('')
  const [data, setData] = useState<BacktestArchiveListResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [detail, setDetail] = useState<ArchivedBacktestDetail | null>(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [inspectorTab, setInspectorTab] = useState<InspectorTab>('equity')

  const [compareIds, setCompareIds] = useState<string[]>([])
  const [showCompare, setShowCompare] = useState(false)

  const [tradesModalRun, setTradesModalRun] = useState<ArchivedBacktestDetail | null>(null)
  const [notesDraft, setNotesDraft] = useState('')
  const [tagsDraft, setTagsDraft] = useState('')
  const [savingMeta, setSavingMeta] = useState(false)
  const [dedupNotice, setDedupNotice] = useState<string | null>(null)

  // Debounced search query into filters.q
  useEffect(() => {
    const id = window.setTimeout(() => {
      setFilters((f) => (f.q === searchInput ? f : { ...f, q: searchInput }))
    }, 180)
    return () => window.clearTimeout(id)
  }, [searchInput])

  const loadList = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      const res = await backtestArchiveApi.listRuns(filters)
      setData(res)
      setSelectedId((prev) => {
        if (prev && res.runs.some((r) => r.id === prev)) return prev
        return res.runs[0]?.id ?? null
      })
    } catch {
      setError('Could not load archived backtests.')
    } finally {
      setLoading(false)
    }
  }, [filters])

  useEffect(() => {
    void loadList()
  }, [loadList, refreshSignal])

  useEffect(() => {
    if (!selectedId) {
      setDetail(null)
      return
    }
    let live = true
    setDetailLoading(true)
    void (async () => {
      try {
        const loaded = await backtestArchiveApi.getRun(selectedId)
        if (!live) return
        setDetail(loaded)
        setNotesDraft(loaded.notes || '')
        setTagsDraft((loaded.tags || []).join(', '))
      } catch {
        if (live) setDetail(null)
      } finally {
        if (live) setDetailLoading(false)
      }
    })()
    return () => {
      live = false
    }
  }, [selectedId])

  const runs = data?.runs ?? []
  const aggregates = data?.aggregates
  const facets = data?.facets

  const toggleSort = (col: string) => {
    setFilters((f) => ({
      ...f,
      sortBy: col,
      sortDir: f.sortBy === col && f.sortDir === 'desc' ? 'asc' : 'desc',
    }))
  }

  const toggleFavorite = async (run: ArchivedBacktestSummary) => {
    try {
      await backtestArchiveApi.updateRun(run.id, { isFavorite: !run.isFavorite })
      void loadList()
    } catch {
      // ignore
    }
  }

  const handleDelete = async (runId: string) => {
    try {
      await backtestArchiveApi.deleteRun(runId)
      setCompareIds((ids) => ids.filter((id) => id !== runId))
      if (selectedId === runId) setSelectedId(null)
      void loadList()
    } catch {
      // ignore
    }
  }

  const handleSaveNotes = async () => {
    if (!detail) return
    setSavingMeta(true)
    try {
      const tags = tagsDraft
        .split(',')
        .map((t) => t.trim())
        .filter(Boolean)
      const updated = await backtestArchiveApi.updateRun(detail.id, { notes: notesDraft, tags })
      setDetail((d) => (d ? { ...d, notes: updated.notes, tags: updated.tags } : d))
      void loadList()
    } finally {
      setSavingMeta(false)
    }
  }

  const openPopoutTradesFor = async (runId: string) => {
    if (detail && detail.id === runId) {
      setTradesModalRun(detail)
      return
    }
    try {
      const loaded = await backtestArchiveApi.getRun(runId)
      setTradesModalRun(loaded)
    } catch {
      // ignore
    }
  }

  const handleDeduplicate = async () => {
    try {
      const removed = await backtestArchiveApi.deduplicateRuns()
      setDedupNotice(
        removed > 0 ? `Removed ${removed} duplicate run(s).` : 'No duplicate runs found.'
      )
      void loadList()
    } catch {
      // ignore
    }
  }

  const comparedRuns = useMemo(
    () => runs.filter((r) => compareIds.includes(r.id)),
    [runs, compareIds]
  )

  const hasActiveFilters = Boolean(
    filters.security ||
      filters.strategy ||
      (filters.pnl && filters.pnl !== 'all') ||
      filters.interval ||
      filters.minPnl ||
      filters.maxPnl ||
      filters.minWinRate ||
      filters.favorites ||
      searchInput
  )

  const clearFilters = () => {
    setSearchInput('')
    setFilters((f) => ({
      pnl: 'all',
      sortBy: f.sortBy,
      sortDir: f.sortDir,
      limit: 200,
    }))
  }

  const sortHeader = (label: string, key: string, alignRight = false) => (
    <button
      type="button"
      onClick={() => toggleSort(key)}
      className={cn(
        'inline-flex items-center gap-1 text-[11px] font-medium text-muted-foreground hover:text-foreground',
        alignRight && 'ml-auto flex-row-reverse'
      )}
    >
      <span>{label}</span>
      <ArrowUpDown
        className={cn('h-3 w-3', filters.sortBy === key ? 'text-primary' : 'opacity-40')}
      />
    </button>
  )

  return (
    <div className={cn('flex min-h-0 flex-1 flex-col gap-3', compact ? 'text-xs' : 'text-sm')}>
      {/* Filter Controls */}
      <div className="flex flex-wrap items-center gap-2 rounded-md border border-border bg-card/50 p-2.5">
        {/* Search */}
        <div className="relative min-w-[180px] flex-1 max-w-xs">
          <Search className="pointer-events-none absolute top-2 left-2.5 h-3.5 w-3.5 text-muted-foreground" />
          <input
            type="text"
            value={searchInput}
            onChange={(e) => setSearchInput(e.target.value)}
            placeholder="Search symbol, strategy, notes, tags..."
            className="h-8 w-full rounded border border-border bg-background pr-7 pl-8 text-xs focus:outline-none focus:ring-1 focus:ring-ring"
          />
          {searchInput && (
            <button
              type="button"
              onClick={() => setSearchInput('')}
              className="absolute top-2 right-2 text-muted-foreground hover:text-foreground"
              aria-label="Clear search"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>

        {/* Security / Underlying */}
        <select
          aria-label="Filter by security"
          className="h-8 rounded border border-border bg-background px-2 text-xs"
          value={filters.security ?? ''}
          onChange={(e) => setFilters((f) => ({ ...f, security: e.target.value || undefined }))}
        >
          <option value="">All Securities</option>
          {(facets?.underlyings ?? []).length > 0 && (
            <optgroup label="Underlying Groups">
              {facets?.underlyings.map((u) => (
                <option key={`u-${u}`} value={u}>
                  {u} (all contracts)
                </option>
              ))}
            </optgroup>
          )}
          {(facets?.symbols ?? []).length > 0 && (
            <optgroup label="Exact Contracts / Symbols">
              {facets?.symbols.map((s) => (
                <option key={`s-${s}`} value={s}>
                  {s}
                </option>
              ))}
            </optgroup>
          )}
        </select>

        {/* Strategy */}
        <select
          aria-label="Filter by strategy"
          className="h-8 rounded border border-border bg-background px-2 text-xs"
          value={filters.strategy ?? ''}
          onChange={(e) => setFilters((f) => ({ ...f, strategy: e.target.value || undefined }))}
        >
          <option value="">All Strategies</option>
          {facets?.strategies.map((st) => (
            <option key={st} value={st}>
              {st}
            </option>
          ))}
        </select>

        {/* P&L Segmented Filter */}
        <div
          role="group"
          aria-label="Filter by profit or loss"
          className="flex h-8 items-center gap-0.5 rounded border border-border bg-background p-0.5"
        >
          {(
            [
              { id: 'all', label: 'All P&L' },
              { id: 'profit', label: 'Profit' },
              { id: 'loss', label: 'Loss' },
              { id: 'breakeven', label: 'Flat' },
            ] as const
          ).map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => setFilters((f) => ({ ...f, pnl: item.id }))}
              className={cn(
                'h-6.5 rounded px-2 text-[11px] transition-colors',
                (filters.pnl ?? 'all') === item.id
                  ? item.id === 'profit'
                    ? 'bg-emerald-500/20 font-medium text-emerald-500'
                    : item.id === 'loss'
                      ? 'bg-destructive/20 font-medium text-destructive'
                      : 'bg-accent font-medium text-foreground'
                  : 'text-muted-foreground hover:text-foreground'
              )}
            >
              {item.label}
            </button>
          ))}
        </div>

        {/* Interval */}
        <select
          aria-label="Filter by interval"
          className="h-8 rounded border border-border bg-background px-2 text-xs"
          value={filters.interval ?? ''}
          onChange={(e) => setFilters((f) => ({ ...f, interval: e.target.value || undefined }))}
        >
          <option value="">All Timeframes</option>
          {facets?.intervals.map((iv) => (
            <option key={iv} value={iv}>
              {iv}
            </option>
          ))}
        </select>

        {/* Min Win Rate */}
        <input
          type="number"
          min={0}
          max={100}
          placeholder="Min Win%"
          value={filters.minWinRate ? String(Math.round(Number(filters.minWinRate) * 100)) : ''}
          onChange={(e) => {
            const raw = e.target.value.trim()
            setFilters((f) => ({
              ...f,
              minWinRate: raw === '' ? undefined : String(Number(raw) / 100),
            }))
          }}
          className="h-8 w-22 rounded border border-border bg-background px-2 text-xs"
          title="Minimum Win Rate (%)"
        />

        {/* Favorites toggle */}
        <button
          type="button"
          onClick={() => setFilters((f) => ({ ...f, favorites: !f.favorites }))}
          className={cn(
            'inline-flex h-8 items-center gap-1 rounded border border-border px-2.5 text-xs',
            filters.favorites
              ? 'border-amber-500/50 bg-amber-500/15 text-amber-400'
              : 'text-muted-foreground hover:bg-accent'
          )}
        >
          <Star className={cn('h-3.5 w-3.5', filters.favorites && 'fill-current')} />
          Pinned
        </button>

        {compareIds.length >= 2 && (
          <button
            type="button"
            onClick={() => setShowCompare((v) => !v)}
            className={cn(
              'inline-flex h-8 items-center gap-1 rounded border px-2.5 text-xs font-medium',
              showCompare
                ? 'border-primary bg-primary/15 text-primary'
                : 'border-border hover:bg-accent'
            )}
          >
            <BarChart2 className="h-3.5 w-3.5" />
            Compare ({compareIds.length})
          </button>
        )}

        {hasActiveFilters && (
          <button
            type="button"
            onClick={clearFilters}
            className="h-8 rounded border border-border px-2.5 text-xs text-muted-foreground hover:bg-accent hover:text-foreground"
          >
            Reset
          </button>
        )}

        <div className="ml-auto flex items-center gap-1.5">
          {dedupNotice && (
            <span className="text-[11px] text-muted-foreground">{dedupNotice}</span>
          )}
          <button
            type="button"
            onClick={() => void handleDeduplicate()}
            className="inline-flex h-8 items-center gap-1 rounded border border-border px-2.5 text-xs hover:bg-accent"
            title="Remove exact duplicate backtests from archive"
          >
            Deduplicate
          </button>
          <button
            type="button"
            onClick={() => void loadList()}
            className="inline-flex h-8 items-center gap-1 rounded border border-border px-2.5 text-xs hover:bg-accent"
            title="Refresh archive"
          >
            <RefreshCw className={cn('h-3.5 w-3.5', loading && 'animate-spin')} />
            Refresh
          </button>
        </div>
      </div>

      {/* Aggregates Strip */}
      {aggregates && (
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
          <StatTile
            label="Matching Runs"
            value={`${aggregates.totalRuns}`}
            sub={`${aggregates.profitableRuns}W · ${aggregates.losingRuns}L · ${aggregates.breakevenRuns}F`}
          />
          <StatTile
            label="Combined Net P&L"
            value={safeMoney(aggregates.totalNetProfit)}
            tone={aggregates.totalNetProfit >= 0 ? 'good' : 'bad'}
          />
          <StatTile
            label="Avg Net P&L"
            value={safeMoney(aggregates.avgNetProfit)}
            tone={aggregates.avgNetProfit >= 0 ? 'good' : 'bad'}
            sub={`Avg Return ${safePercent(aggregates.avgReturnPercent)}`}
          />
          <StatTile
            label="Avg Win Rate"
            value={safeWinRate(aggregates.avgWinRate)}
            sub={`${aggregates.totalTrades.toLocaleString()} total trades`}
          />
          <StatTile
            label="Best Run"
            value={aggregates.bestRun ? safeMoney(aggregates.bestRun.netProfit) : '-'}
            tone={
              aggregates.bestRun && aggregates.bestRun.netProfit >= 0 ? 'good' : 'plain'
            }
            sub={
              aggregates.bestRun
                ? `${aggregates.bestRun.symbol} · ${aggregates.bestRun.strategyFile}`
                : undefined
            }
            onClick={
              aggregates.bestRun ? () => setSelectedId(aggregates.bestRun!.id) : undefined
            }
          />
          <StatTile
            label="Worst Run"
            value={aggregates.worstRun ? safeMoney(aggregates.worstRun.netProfit) : '-'}
            tone={aggregates.worstRun && aggregates.worstRun.netProfit < 0 ? 'bad' : 'plain'}
            sub={
              aggregates.worstRun
                ? `${aggregates.worstRun.symbol} · ${aggregates.worstRun.strategyFile}`
                : undefined
            }
            onClick={
              aggregates.worstRun ? () => setSelectedId(aggregates.worstRun!.id) : undefined
            }
          />
        </div>
      )}

      {/* Side-by-Side Compare Strip */}
      {showCompare && comparedRuns.length >= 2 && (
        <div className="rounded-md border border-primary/40 bg-card p-3">
          <div className="mb-2 flex items-center justify-between">
            <span className="text-xs font-semibold uppercase tracking-wide text-primary">
              Side-by-Side Comparison ({comparedRuns.length} runs)
            </span>
            <button
              type="button"
              onClick={() => {
                setShowCompare(false)
                setCompareIds([])
              }}
              className="text-xs text-muted-foreground hover:text-foreground"
            >
              Close compare
            </button>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead className="border-b border-border text-muted-foreground">
                <tr>
                  <th className="px-2 py-1.5 text-left">Metric</th>
                  {comparedRuns.map((r) => (
                    <th key={r.id} className="px-2 py-1.5 text-right font-mono">
                      <div>{r.symbol}</div>
                      <div className="text-[10px] font-normal text-muted-foreground">
                        {r.strategyFile} · {r.interval}
                      </div>
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody className="font-mono tabular-nums">
                {(
                  [
                    ['Net P&L', (r: ArchivedBacktestSummary) => safeMoney(r.netProfit, r.currency)],
                    ['Return %', (r: ArchivedBacktestSummary) => safePercent(r.returnPercent)],
                    ['Trades', (r: ArchivedBacktestSummary) => String(r.tradeCount)],
                    [
                      'Win Rate',
                      (r: ArchivedBacktestSummary) => safeWinRate(r.winRate),
                    ],
                    [
                      'Profit Factor',
                      (r: ArchivedBacktestSummary) =>
                        r.profitFactor !== null ? r.profitFactor.toFixed(2) : '-',
                    ],
                    ['Max Drawdown', (r: ArchivedBacktestSummary) => safeMoney(r.maxDrawdown, r.currency)],
                    [
                      'Range',
                      (r: ArchivedBacktestSummary) => `${r.startDate} → ${r.endDate}`,
                    ],
                  ] as const
                ).map(([label, getter]) => (
                  <tr key={label} className="border-t border-border">
                    <td className="px-2 py-1 font-sans text-muted-foreground">{label}</td>
                    {comparedRuns.map((r) => (
                      <td key={r.id} className="px-2 py-1 text-right">
                        {getter(r)}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {error && (
        <p className="rounded border border-destructive/40 px-3 py-2 text-xs text-destructive">
          {error}
        </p>
      )}

      {/* Main Split: Archive Table + Selected Run Inspector */}
      <div
        className={cn(
          'grid min-h-0 flex-1 gap-3',
          compact ? 'grid-cols-1 lg:grid-cols-12' : 'grid-cols-1 xl:grid-cols-12'
        )}
      >
        {/* Left: Archived Runs Table */}
        <div
          className={cn(
            'flex min-h-[240px] flex-col overflow-hidden rounded-md border border-border bg-card/30',
            compact ? 'lg:col-span-7' : 'xl:col-span-7'
          )}
        >
          <div className="min-h-0 flex-1 overflow-auto">
            <table className="w-full text-xs">
              <thead className="sticky top-0 z-10 border-b border-border bg-muted/85 backdrop-blur">
                <tr>
                  <th className="w-7 px-2 py-2 text-center" title="Select to compare">
                    Cmp
                  </th>
                  <th className="w-7 px-1 py-2 text-center">★</th>
                  <th className="px-2 py-2 text-left">{sortHeader('Ran', 'createdAt')}</th>
                  <th className="px-2 py-2 text-left">{sortHeader('Security', 'symbol')}</th>
                  <th className="px-2 py-2 text-left">{sortHeader('Strategy', 'strategyFile')}</th>
                  <th className="px-2 py-2 text-center font-medium text-muted-foreground">TF</th>
                  <th className="px-2 py-2 text-right">{sortHeader('Trades', 'tradeCount', true)}</th>
                  <th className="px-2 py-2 text-right">{sortHeader('Win%', 'winRate', true)}</th>
                  <th className="px-2 py-2 text-right">{sortHeader('Net P&L', 'netProfit', true)}</th>
                  <th className="px-2 py-2 text-right">
                    {sortHeader('Ret%', 'returnPercent', true)}
                  </th>
                  <th className="px-2 py-2 text-right font-medium text-muted-foreground">
                    Actions
                  </th>
                </tr>
              </thead>
              <tbody className="font-mono tabular-nums">
                {runs.length === 0 ? (
                  <tr>
                    <td colSpan={11} className="px-4 py-10 text-center font-sans text-muted-foreground">
                      {loading
                        ? 'Loading backtest archive...'
                        : 'No archived backtests match these filters yet. Run a strategy on the Trading chart to archive it automatically.'}
                    </td>
                  </tr>
                ) : (
                  runs.map((run) => {
                    const isSelected = run.id === selectedId
                    const isCompared = compareIds.includes(run.id)
                    return (
                      <tr
                        key={run.id}
                        onClick={() => setSelectedId(run.id)}
                        className={cn(
                          'cursor-pointer border-t border-border transition-colors hover:bg-accent/40',
                          isSelected && 'bg-accent/65'
                        )}
                      >
                        <td
                          className="px-2 py-1.5 text-center"
                          onClick={(e) => e.stopPropagation()}
                        >
                          <input
                            type="checkbox"
                            checked={isCompared}
                            onChange={(e) => {
                              setCompareIds((prev) =>
                                e.target.checked
                                  ? prev.length >= 4
                                    ? prev
                                    : [...prev, run.id]
                                  : prev.filter((id) => id !== run.id)
                              )
                            }}
                            aria-label={`Compare ${run.symbol} ${run.strategyFile}`}
                          />
                        </td>
                        <td
                          className="px-1 py-1.5 text-center"
                          onClick={(e) => e.stopPropagation()}
                        >
                          <button
                            type="button"
                            onClick={() => void toggleFavorite(run)}
                            className={cn(
                              'p-0.5 hover:text-amber-400',
                              run.isFavorite ? 'text-amber-400' : 'text-muted-foreground/40'
                            )}
                            aria-label={run.isFavorite ? 'Unpin run' : 'Pin run'}
                          >
                            <Star
                              className={cn('h-3.5 w-3.5', run.isFavorite && 'fill-current')}
                            />
                          </button>
                        </td>
                        <td className="px-2 py-1.5 whitespace-nowrap text-[11px] text-muted-foreground">
                          {formatRanAt(run.createdAt)}
                        </td>
                        <td className="px-2 py-1.5 font-sans">
                          <div className="font-medium">{run.symbol}</div>
                          <div className="text-[10px] text-muted-foreground">
                            {run.exchange} · {run.startDate} → {run.endDate}
                          </div>
                        </td>
                        <td className="px-2 py-1.5 font-sans">
                          <div className="max-w-[160px] truncate" title={run.strategyFile}>
                            {run.strategyFile}
                          </div>
                          {run.tags.length > 0 && (
                            <div className="text-[10px] text-muted-foreground">
                              {run.tags.slice(0, 3).join(', ')}
                            </div>
                          )}
                        </td>
                        <td className="px-2 py-1.5 text-center">{run.interval}</td>
                        <td className="px-2 py-1.5 text-right">{run.tradeCount}</td>
                        <td className="px-2 py-1.5 text-right">{safeWinRate(run.winRate)}</td>
                        <td
                          className={cn(
                            'px-2 py-1.5 text-right font-semibold',
                            run.netProfit >= 0 ? 'text-emerald-500' : 'text-destructive'
                          )}
                        >
                          {safeMoney(run.netProfit, run.currency)}
                        </td>
                        <td
                          className={cn(
                            'px-2 py-1.5 text-right',
                            run.returnPercent >= 0 ? 'text-emerald-500' : 'text-destructive'
                          )}
                        >
                          {safePercent(run.returnPercent)}
                        </td>
                        <td
                          className="px-2 py-1.5 text-right whitespace-nowrap"
                          onClick={(e) => e.stopPropagation()}
                        >
                          <div className="inline-flex items-center gap-1">
                            <button
                              type="button"
                              onClick={() => void openPopoutTradesFor(run.id)}
                              className="rounded border border-border p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
                              title="Pop out trades table"
                              aria-label="Pop out trades table"
                            >
                              <Table2 className="h-3.5 w-3.5" />
                            </button>
                            {onOpenChart ? (
                              <button
                                type="button"
                                onClick={() => onOpenChart(run.symbol, run.exchange, run.interval)}
                                className="rounded border border-border p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
                                title="Open symbol in chart"
                              >
                                <ExternalLink className="h-3.5 w-3.5" />
                              </button>
                            ) : (
                              <a
                                href={`/trading?symbol=${encodeURIComponent(run.symbol)}&exchange=${encodeURIComponent(run.exchange)}&interval=${encodeURIComponent(run.interval)}`}
                                className="rounded border border-border p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
                                title="Open in Trading chart"
                              >
                                <ExternalLink className="h-3.5 w-3.5" />
                              </a>
                            )}
                            <button
                              type="button"
                              onClick={() => void handleDelete(run.id)}
                              className="rounded border border-border p-1 text-muted-foreground hover:border-destructive/50 hover:text-destructive"
                              title="Delete archived run"
                              aria-label="Delete archived run"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          </div>
                        </td>
                      </tr>
                    )
                  })
                )}
              </tbody>
            </table>
          </div>
        </div>

        {/* Right: Selected Run Inspector */}
        <div
          className={cn(
            'flex min-h-[300px] flex-col gap-2.5 overflow-y-auto rounded-md border border-border bg-card/30 p-3',
            compact ? 'lg:col-span-5' : 'xl:col-span-5'
          )}
        >
          {!selectedId ? (
            <div className="flex flex-1 items-center justify-center text-xs text-muted-foreground">
              Select a backtest run to inspect its curve, trades, parameters, and notes.
            </div>
          ) : detailLoading && detail?.id !== selectedId ? (
            <div className="flex flex-1 items-center justify-center text-xs text-muted-foreground">
              Loading backtest details...
            </div>
          ) : detail ? (
            <>
              <div className="flex flex-wrap items-start justify-between gap-2 border-b border-border pb-2">
                <div>
                  <div className="font-semibold text-sm">
                    {detail.symbol}{' '}
                    <span className="font-mono text-xs text-muted-foreground">
                      {detail.exchange} · {detail.interval}
                    </span>
                  </div>
                  <div className="text-xs text-muted-foreground">
                    {detail.strategyFile} · {detail.startDate} → {detail.endDate} (
                    {detail.barCount.toLocaleString()} bars)
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => setTradesModalRun(detail)}
                  className="inline-flex h-7 items-center gap-1.5 rounded border border-border bg-accent/50 px-2.5 text-xs font-medium hover:bg-accent"
                >
                  <Table2 className="h-3.5 w-3.5" />
                  Pop-out Trades ({detail.trades.length})
                </button>
              </div>

              {/* Metrics Grid */}
              <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-4">
                <StatTile
                  label="Net Profit"
                  value={safeMoney(detail.netProfit, detail.currency)}
                  tone={detail.netProfit >= 0 ? 'good' : 'bad'}
                />
                <StatTile
                  label="Return"
                  value={safePercent(detail.returnPercent)}
                  tone={detail.returnPercent >= 0 ? 'good' : 'bad'}
                />
                <StatTile
                  label="Win Rate"
                  value={safeWinRate(detail.winRate)}
                  sub={`${detail.tradeCount} trades`}
                />
                <StatTile
                  label="Max Drawdown"
                  value={safeMoney(detail.maxDrawdown, detail.currency)}
                  tone="bad"
                />
                <StatTile
                  label="Profit Factor"
                  value={detail.profitFactor !== null ? detail.profitFactor.toFixed(2) : '-'}
                />
                <StatTile
                  label="Expectancy"
                  value={
                    detail.expectancy !== null ? safeMoney(detail.expectancy, detail.currency) : '-'
                  }
                />
                <StatTile
                  label="Gross Profit"
                  value={safeMoney(detail.grossProfit, detail.currency)}
                  tone="good"
                />
                <StatTile
                  label="Gross Loss"
                  value={safeMoney(detail.grossLoss, detail.currency)}
                  tone="bad"
                />
              </div>

              {/* Inspector Tabs */}
              <div className="flex items-center gap-1 border-b border-border pb-1.5">
                {(
                  [
                    ['equity', 'Equity'],
                    ['drawdown', 'Drawdown'],
                    ['trades', `Trades (${detail.trades.length})`],
                    ['inputs', 'Inputs'],
                    ['notes', 'Notes & Tags'],
                  ] as const
                ).map(([id, label]) => (
                  <button
                    key={id}
                    type="button"
                    onClick={() => setInspectorTab(id)}
                    className={cn(
                      'rounded px-2 py-1 text-[11px] transition-colors',
                      inspectorTab === id
                        ? 'bg-accent font-medium text-foreground'
                        : 'text-muted-foreground hover:bg-accent/50'
                    )}
                  >
                    {label}
                  </button>
                ))}
              </div>

              {(inspectorTab === 'equity' || inspectorTab === 'drawdown') && (
                <div className="min-h-[200px]">
                  {detail.equity.length < 2 ? (
                    <p className="flex h-40 items-center justify-center rounded border border-dashed border-border text-xs text-muted-foreground">
                      Not enough bars saved to plot curve.
                    </p>
                  ) : (
                    <BacktestChart
                      key={`${detail.id}-${inspectorTab}`}
                      points={detail.equity as readonly CurvePoint[]}
                      show={inspectorTab}
                      currency={detail.currency}
                      timeZone={String(detail.instrument?.timezone ?? 'Asia/Kolkata')}
                    />
                  )}
                </div>
              )}

              {inspectorTab === 'trades' && (
                <div className="max-h-72 overflow-auto rounded border border-border">
                  <table className="w-full text-[11px]">
                    <thead className="sticky top-0 bg-muted/80 text-muted-foreground">
                      <tr>
                        <th className="px-2 py-1 text-left">Side</th>
                        <th className="px-2 py-1 text-right">Qty</th>
                        <th className="px-2 py-1 text-right">Entry</th>
                        <th className="px-2 py-1 text-right">Exit</th>
                        <th className="px-2 py-1 text-right">Net</th>
                      </tr>
                    </thead>
                    <tbody className="font-mono tabular-nums">
                      {detail.trades.length === 0 ? (
                        <tr>
                          <td colSpan={5} className="px-3 py-6 text-center text-muted-foreground">
                            No trades taken in this run.
                          </td>
                        </tr>
                      ) : (
                        detail.trades.map((t, i) => {
                          const openedAt = Number(t.openedAt)
                          const timeSec = Number.isFinite(openedAt)
                            ? Math.floor(openedAt / 1000)
                            : null
                          const net = Number(t.netProfit ?? 0)
                          return (
                            <tr
                              key={String(t.index ?? i)}
                              onClick={
                                onSelectTrade && timeSec !== null
                                  ? () => onSelectTrade(timeSec)
                                  : undefined
                              }
                              className={cn(
                                'border-t border-border',
                                onSelectTrade &&
                                  timeSec !== null &&
                                  'cursor-pointer hover:bg-accent/50'
                              )}
                            >
                              <td className="px-2 py-1">{String(t.side ?? '-')}</td>
                              <td className="px-2 py-1 text-right">
                                {Number(t.units ?? t.quantity ?? t.qty ?? 0).toLocaleString()}
                              </td>
                              <td className="px-2 py-1 text-right">
                                {safeMoney(t.entryPrice, detail.currency)}
                              </td>
                              <td className="px-2 py-1 text-right">
                                {t.isOpen ? 'Open' : safeMoney(t.exitPrice, detail.currency)}
                              </td>
                              <td
                                className={cn(
                                  'px-2 py-1 text-right',
                                  net >= 0 ? 'text-emerald-500' : 'text-destructive'
                                )}
                              >
                                {safeMoney(net, detail.currency)}
                              </td>
                            </tr>
                          )
                        })
                      )}
                    </tbody>
                  </table>
                </div>
              )}

              {inspectorTab === 'inputs' && (
                <div className="flex flex-col gap-3 text-xs">
                  <div>
                    <div className="mb-1 text-[10px] font-medium uppercase tracking-wide text-muted-foreground">
                      Strategy Input Overrides
                    </div>
                    {Object.keys(detail.inputs || {}).length === 0 ? (
                      <p className="text-muted-foreground">Ran with script defaults.</p>
                    ) : (
                      <dl className="grid grid-cols-2 gap-1 rounded border border-border p-2 font-mono text-[11px]">
                        {Object.entries(detail.inputs).map(([k, v]) => (
                          <div key={k} className="contents">
                            <dt className="text-muted-foreground">{k}</dt>
                            <dd className="text-right">{String(v)}</dd>
                          </div>
                        ))}
                      </dl>
                    )}
                  </div>
                  <div>
                    <div className="mb-1 text-[10px] font-medium uppercase tracking-wide text-muted-foreground">
                      Strategy & Contract Snapshot
                    </div>
                    <dl className="grid grid-cols-2 gap-1 rounded border border-border p-2 font-mono text-[11px]">
                      {Object.entries({ ...detail.declared, ...detail.contract }).map(([k, v]) => (
                        <div key={k} className="contents">
                          <dt className="text-muted-foreground">{k}</dt>
                          <dd className="text-right">{String(v)}</dd>
                        </div>
                      ))}
                    </dl>
                  </div>
                </div>
              )}

              {inspectorTab === 'notes' && (
                <div className="flex flex-col gap-2">
                  <label className="flex flex-col gap-1 text-xs">
                    <span className="text-[10px] uppercase tracking-wide text-muted-foreground">
                      Tags (comma separated)
                    </span>
                    <input
                      type="text"
                      value={tagsDraft}
                      onChange={(e) => setTagsDraft(e.target.value)}
                      placeholder="e.g. breakout, nifty-weekly, high-adx"
                      className="h-8 rounded border border-border bg-background px-2 text-xs"
                    />
                  </label>
                  <label className="flex flex-col gap-1 text-xs">
                    <span className="text-[10px] uppercase tracking-wide text-muted-foreground">
                      Notes
                    </span>
                    <textarea
                      rows={4}
                      value={notesDraft}
                      onChange={(e) => setNotesDraft(e.target.value)}
                      placeholder="Write observations about market regime, slippage, parameter sensitivity..."
                      className="rounded border border-border bg-background p-2 text-xs"
                    />
                  </label>
                  <button
                    type="button"
                    disabled={savingMeta}
                    onClick={() => void handleSaveNotes()}
                    className="self-start rounded border border-border bg-accent/60 px-3 py-1.5 text-xs font-medium hover:bg-accent disabled:opacity-50"
                  >
                    {savingMeta ? 'Saving...' : 'Save Notes & Tags'}
                  </button>
                </div>
              )}
            </>
          ) : null}
        </div>
      </div>

      {/* Pop-up Full Trades Table Modal */}
      {tradesModalRun && (
        <BacktestTradesModal
          open={true}
          onOpenChange={(open) => {
            if (!open) setTradesModalRun(null)
          }}
          trades={tradesModalRun.trades}
          money={(v) => safeMoney(v, tradesModalRun.currency)}
          timeZone={String(tradesModalRun.instrument?.timezone ?? 'Asia/Kolkata')}
          title={`${tradesModalRun.symbol} · ${tradesModalRun.strategyFile}`}
          subtitle={`${tradesModalRun.exchange} · ${tradesModalRun.interval} · ${tradesModalRun.startDate} → ${tradesModalRun.endDate}`}
          onSelectTrade={onSelectTrade}
        />
      )}
    </div>
  )
}

function StatTile({
  label,
  value,
  sub,
  tone = 'plain',
  onClick,
}: {
  label: string
  value: string
  sub?: string
  tone?: 'plain' | 'good' | 'bad'
  onClick?: () => void
}) {
  const cls = cn(
    'flex flex-col gap-0.5 rounded border border-border bg-card/40 px-2.5 py-2 text-left',
    onClick && 'cursor-pointer hover:bg-accent/40'
  )
  const content = (
    <>
      <span className="text-[10px] uppercase tracking-wide text-muted-foreground">{label}</span>
      <span
        className={cn(
          'font-mono text-sm font-semibold tabular-nums',
          tone === 'good' && 'text-emerald-500',
          tone === 'bad' && 'text-destructive'
        )}
      >
        {value}
      </span>
      {sub && <span className="truncate text-[10px] text-muted-foreground">{sub}</span>}
    </>
  )
  return onClick ? (
    <button type="button" onClick={onClick} className={cls}>
      {content}
    </button>
  ) : (
    <div className={cls}>{content}</div>
  )
}
