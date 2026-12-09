import { ArrowUpDown, Download, FileJson, Search, X } from 'lucide-react'
import { useMemo, useState } from 'react'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { cn } from '@/lib/utils'

interface Props {
  open: boolean
  onOpenChange: (open: boolean) => void
  trades: readonly Record<string, unknown>[]
  money: (value: unknown) => string
  timeZone?: string
  title?: string
  subtitle?: string
  onSelectTrade?: (timeSec: number) => void
  onExportJson?: () => void
}

type SortKey = 'index' | 'side' | 'qty' | 'openedAt' | 'closedAt' | 'netProfit' | 'cumulativeProfit'
type OutcomeFilter = 'all' | 'profit' | 'loss'
type SideFilter = 'all' | 'long' | 'short'

function finiteNumber(value: unknown): number | null {
  if (value === null || value === undefined || value === '') return null
  const n = Number(value)
  return Number.isFinite(n) ? n : null
}

function formatFullTime(ms: number | null, timeZone: string): string {
  if (ms === null) return '-'
  try {
    return new Intl.DateTimeFormat('en-IN', {
      timeZone,
      day: '2-digit',
      month: 'short',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hour12: false,
    }).format(new Date(ms))
  } catch {
    return new Date(ms).toISOString().slice(0, 19).replace('T', ' ')
  }
}

function formatDuration(openedAt: number | null, closedAt: number | null): string {
  if (openedAt === null || closedAt === null || closedAt < openedAt) return '-'
  const totalSec = Math.round((closedAt - openedAt) / 1000)
  if (totalSec < 60) return `${totalSec}s`
  const mins = Math.floor(totalSec / 60)
  const secs = totalSec % 60
  if (mins < 60) return secs ? `${mins}m ${secs}s` : `${mins}m`
  const hrs = Math.floor(mins / 60)
  const remMins = mins % 60
  if (hrs < 24) return remMins ? `${hrs}h ${remMins}m` : `${hrs}h`
  const days = Math.floor(hrs / 24)
  return `${days}d ${hrs % 24}h`
}

export function BacktestTradesModal({
  open,
  onOpenChange,
  trades,
  money,
  timeZone = 'Asia/Kolkata',
  title = 'Backtest Trades Table',
  subtitle,
  onSelectTrade,
  onExportJson,
}: Props) {
  const [outcomeFilter, setOutcomeFilter] = useState<OutcomeFilter>('all')
  const [sideFilter, setSideFilter] = useState<SideFilter>('all')
  const [query, setQuery] = useState('')
  const [sortKey, setSortKey] = useState<SortKey>('index')
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>('asc')

  const enriched = useMemo(() => {
    let runningCum = 0
    return trades.map((t, idx) => {
      const net = finiteNumber(t.netProfit) ?? 0
      runningCum += net
      const explicitCum = finiteNumber(t.cumulativeProfit)
      const cumulativeProfit = explicitCum ?? runningCum
      const openedAt = finiteNumber(t.openedAt)
      const closedAt = finiteNumber(t.closedAt)
      const qty = finiteNumber(t.units ?? t.quantity ?? t.qty) ?? 0
      const entryPrice = finiteNumber(t.entryPrice)
      const exitPrice = finiteNumber(t.exitPrice)
      const grossProfit = finiteNumber(t.grossProfit)
      const charges = finiteNumber(t.charges)
      const side = String(t.side ?? '').toLowerCase()
      const displayIndex = finiteNumber(t.index) ?? idx + 1

      return {
        raw: t,
        index: displayIndex,
        side,
        qty,
        openedAt,
        closedAt,
        entryPrice,
        exitPrice,
        grossProfit,
        charges,
        netProfit: net,
        cumulativeProfit,
        isOpen: Boolean(t.isOpen),
        duration: formatDuration(openedAt, closedAt),
        openedText: formatFullTime(openedAt, timeZone),
        closedText: t.isOpen ? 'Open' : formatFullTime(closedAt, timeZone),
      }
    })
  }, [trades, timeZone])

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    return enriched
      .filter((row) => {
        if (outcomeFilter === 'profit' && row.netProfit <= 0) return false
        if (outcomeFilter === 'loss' && row.netProfit >= 0) return false
        if (sideFilter !== 'all' && row.side !== sideFilter) return false
        if (q) {
          const hay =
            `${row.index} ${row.side} ${row.qty} ${row.openedText} ${row.closedText}`.toLowerCase()
          if (!hay.includes(q)) return false
        }
        return true
      })
      .sort((a, b) => {
        let cmp = 0
        if (sortKey === 'side') {
          cmp = a.side.localeCompare(b.side)
        } else {
          const av = (a[sortKey] as number | null) ?? -Infinity
          const bv = (b[sortKey] as number | null) ?? -Infinity
          cmp = av - bv
        }
        return sortDir === 'asc' ? cmp : -cmp
      })
  }, [enriched, outcomeFilter, sideFilter, query, sortKey, sortDir])

  const stats = useMemo(() => {
    const wins = filtered.filter((r) => r.netProfit > 0).length
    const losses = filtered.filter((r) => r.netProfit < 0).length
    const netSum = filtered.reduce((acc, r) => acc + r.netProfit, 0)
    const chargesSum = filtered.reduce((acc, r) => acc + (r.charges ?? 0), 0)
    return {
      count: filtered.length,
      wins,
      losses,
      winRate: filtered.length > 0 ? (wins / filtered.length) * 100 : null,
      netSum,
      chargesSum,
    }
  }, [filtered])

  const toggleSort = (key: SortKey) => {
    if (sortKey === key) {
      setSortDir((d) => (d === 'asc' ? 'desc' : 'asc'))
    } else {
      setSortKey(key)
      setSortDir(key === 'index' || key === 'openedAt' ? 'asc' : 'desc')
    }
  }

  const exportCsv = () => {
    const headers = [
      'Trade#',
      'Side',
      'Qty',
      'Entry Time',
      'Exit Time',
      'Duration',
      'Entry Price',
      'Exit Price',
      'Gross Profit',
      'Charges',
      'Net Profit',
      'Cumulative Profit',
    ]
    const lines = [
      headers.join(','),
      ...filtered.map((r) =>
        [
          r.index,
          r.side,
          r.qty,
          `"${r.openedText}"`,
          `"${r.closedText}"`,
          `"${r.duration}"`,
          r.entryPrice ?? '',
          r.exitPrice ?? '',
          r.grossProfit ?? '',
          r.charges ?? '',
          r.netProfit,
          r.cumulativeProfit,
        ].join(',')
      ),
    ]
    const blob = new Blob([lines.join('\n')], { type: 'text/csv;charset=utf-8;' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = 'backtest-trades.csv'
    a.click()
    URL.revokeObjectURL(url)
  }

  const sortBtn = (label: string, key: SortKey, right = false) => (
    <button
      type="button"
      onClick={() => toggleSort(key)}
      className={cn(
        'inline-flex items-center gap-1 font-medium text-muted-foreground hover:text-foreground',
        right && 'ml-auto flex-row-reverse'
      )}
    >
      <span>{label}</span>
      <ArrowUpDown className={cn('h-3 w-3', sortKey === key ? 'text-primary' : 'opacity-40')} />
    </button>
  )

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex h-[85vh] w-[96vw] max-w-6xl flex-col gap-3 p-4 sm:max-w-6xl">
        <DialogHeader className="shrink-0 space-y-1 pr-8">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <DialogTitle className="text-base">{title}</DialogTitle>
              <DialogDescription className={subtitle ? 'text-xs' : 'sr-only'}>
                {subtitle ?? 'Filter, sort, inspect, and export individual backtest trades.'}
              </DialogDescription>
            </div>
            <div className="flex items-center gap-1.5">
              {onExportJson && (
                <button
                  type="button"
                  onClick={onExportJson}
                  className="inline-flex h-7 items-center gap-1.5 rounded border border-border px-2.5 text-xs hover:bg-accent"
                  title="Download full backtest events, sizing breakdown, and equity curve as JSON"
                >
                  <FileJson className="h-3.5 w-3.5" />
                  Export JSON
                </button>
              )}
              <button
                type="button"
                onClick={exportCsv}
                className="inline-flex h-7 items-center gap-1.5 rounded border border-border px-2.5 text-xs hover:bg-accent"
              >
                <Download className="h-3.5 w-3.5" />
                Export CSV
              </button>
            </div>
          </div>
        </DialogHeader>

        {/* Summary & Filters */}
        <div className="flex shrink-0 flex-wrap items-center gap-2 border-y border-border py-2 text-xs">
          <div className="flex items-center gap-1 rounded border border-border p-0.5">
            {(['all', 'profit', 'loss'] as const).map((v) => (
              <button
                key={v}
                type="button"
                onClick={() => setOutcomeFilter(v)}
                className={cn(
                  'rounded px-2 py-0.5 text-[11px] capitalize transition-colors',
                  outcomeFilter === v
                    ? 'bg-accent font-medium text-foreground'
                    : 'text-muted-foreground hover:text-foreground'
                )}
              >
                {v === 'all' ? 'All P&L' : v === 'profit' ? 'Winners' : 'Losers'}
              </button>
            ))}
          </div>

          <div className="flex items-center gap-1 rounded border border-border p-0.5">
            {(['all', 'long', 'short'] as const).map((v) => (
              <button
                key={v}
                type="button"
                onClick={() => setSideFilter(v)}
                className={cn(
                  'rounded px-2 py-0.5 text-[11px] capitalize transition-colors',
                  sideFilter === v
                    ? 'bg-accent font-medium text-foreground'
                    : 'text-muted-foreground hover:text-foreground'
                )}
              >
                {v === 'all' ? 'All Sides' : v}
              </button>
            ))}
          </div>

          <div className="relative min-w-[160px] flex-1 max-w-xs">
            <Search className="pointer-events-none absolute top-2 left-2 h-3.5 w-3.5 text-muted-foreground" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search #, qty, time..."
              className="h-7 w-full rounded border border-border bg-background pr-7 pl-7 text-xs focus:outline-none focus:ring-1 focus:ring-ring"
            />
            {query && (
              <button
                type="button"
                onClick={() => setQuery('')}
                className="absolute top-1.5 right-1.5 text-muted-foreground hover:text-foreground"
                aria-label="Clear search"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}
          </div>

          <div className="ml-auto flex flex-wrap items-center gap-3 font-mono text-[11px] tabular-nums">
            <span className="text-muted-foreground">
              Trades: <strong className="text-foreground">{stats.count}</strong> ({stats.wins}W /{' '}
              {stats.losses}L
              {stats.winRate !== null ? ` · ${stats.winRate.toFixed(1)}%` : ''})
            </span>
            <span className="text-muted-foreground">
              Charges: <strong className="text-foreground">{money(stats.chargesSum)}</strong>
            </span>
            <span className="text-muted-foreground">
              Net:{' '}
              <strong className={stats.netSum >= 0 ? 'text-emerald-500' : 'text-destructive'}>
                {money(stats.netSum)}
              </strong>
            </span>
          </div>
        </div>

        {/* Full Pop-up Table */}
        <div className="min-h-0 flex-1 overflow-auto rounded border border-border">
          <table className="w-full text-xs">
            <thead className="sticky top-0 z-10 border-b border-border bg-muted/90 backdrop-blur">
              <tr>
                <th className="px-2.5 py-2 text-left">{sortBtn('#', 'index')}</th>
                <th className="px-2.5 py-2 text-left">{sortBtn('Side', 'side')}</th>
                <th className="px-2.5 py-2 text-right">{sortBtn('Qty', 'qty', true)}</th>
                <th className="px-2.5 py-2 text-left">{sortBtn('Entry Time', 'openedAt')}</th>
                <th className="px-2.5 py-2 text-left">{sortBtn('Exit Time', 'closedAt')}</th>
                <th className="px-2.5 py-2 text-left font-medium text-muted-foreground">
                  Duration
                </th>
                <th className="px-2.5 py-2 text-right font-medium text-muted-foreground">Entry</th>
                <th className="px-2.5 py-2 text-right font-medium text-muted-foreground">Exit</th>
                <th className="px-2.5 py-2 text-right font-medium text-muted-foreground">
                  Charges
                </th>
                <th className="px-2.5 py-2 text-right">{sortBtn('Net P&L', 'netProfit', true)}</th>
                <th className="px-2.5 py-2 text-right">
                  {sortBtn('Cum. P&L', 'cumulativeProfit', true)}
                </th>
              </tr>
            </thead>
            <tbody className="font-mono tabular-nums">
              {filtered.length === 0 ? (
                <tr>
                  <td colSpan={11} className="px-4 py-8 text-center text-muted-foreground">
                    No trades match the active filters.
                  </td>
                </tr>
              ) : (
                filtered.map((row) => {
                  const tradeTimeSec =
                    row.openedAt !== null ? Math.floor(row.openedAt / 1000) : null
                  const clickable = Boolean(onSelectTrade && tradeTimeSec !== null)
                  return (
                    <tr
                      key={String(row.index)}
                      onClick={clickable ? () => onSelectTrade?.(tradeTimeSec!) : undefined}
                      className={cn(
                        'border-t border-border',
                        clickable && 'cursor-pointer hover:bg-accent/50'
                      )}
                      title={clickable ? 'Click to jump chart to this trade' : undefined}
                    >
                      <td className="px-2.5 py-1.5 text-muted-foreground">{row.index}</td>
                      <td className="px-2.5 py-1.5">
                        <span
                          className={cn(
                            'rounded px-1.5 py-0.5 text-[10px] uppercase',
                            row.side === 'long'
                              ? 'bg-emerald-500/15 text-emerald-500'
                              : 'bg-destructive/15 text-destructive'
                          )}
                        >
                          {row.side}
                        </span>
                      </td>
                      <td className="px-2.5 py-1.5 text-right">{row.qty.toLocaleString()}</td>
                      <td className="px-2.5 py-1.5 whitespace-nowrap text-muted-foreground">
                        {row.openedText}
                      </td>
                      <td className="px-2.5 py-1.5 whitespace-nowrap text-muted-foreground">
                        {row.closedText}
                      </td>
                      <td className="px-2.5 py-1.5 whitespace-nowrap text-muted-foreground">
                        {row.duration}
                      </td>
                      <td className="px-2.5 py-1.5 text-right">
                        {row.entryPrice !== null ? money(row.entryPrice) : '-'}
                      </td>
                      <td className="px-2.5 py-1.5 text-right">
                        {row.isOpen
                          ? 'Open'
                          : row.exitPrice !== null
                            ? money(row.exitPrice)
                            : '-'}
                      </td>
                      <td className="px-2.5 py-1.5 text-right text-muted-foreground">
                        {row.charges !== null ? money(row.charges) : '-'}
                      </td>
                      <td
                        className={cn(
                          'px-2.5 py-1.5 text-right font-medium',
                          row.netProfit >= 0 ? 'text-emerald-500' : 'text-destructive'
                        )}
                      >
                        {money(row.netProfit)}
                      </td>
                      <td
                        className={cn(
                          'px-2.5 py-1.5 text-right',
                          row.cumulativeProfit >= 0 ? 'text-emerald-500' : 'text-destructive'
                        )}
                      >
                        {money(row.cumulativeProfit)}
                      </td>
                    </tr>
                  )
                })
              )}
            </tbody>
          </table>
        </div>
      </DialogContent>
    </Dialog>
  )
}
