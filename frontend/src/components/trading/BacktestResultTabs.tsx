/**
 * A backtest's equity curve, its drawdown and its trades, one tab at a time.
 *
 * Inline tabs rather than a stack, because the panel is narrow and each of the
 * three wants its full height: an equity curve squeezed into half of a small
 * box beside its drawdown was easy to miss entirely. The tab last chosen is
 * remembered in this browser, so a trader who reads drawdown first gets it
 * first on the next run.
 */

import { FileJson, Maximize2 } from 'lucide-react'
import { type ReactNode, useState } from 'react'
import {
  type BacktestExportContext,
  downloadBacktestEventsJson,
} from '@/lib/trading/backtestExportJson'
import type { BacktestOutcome } from '@/lib/trading/backtestRun'
import { cn } from '@/lib/utils'
import { momentText, moneyText, signedMoney, signedPercent } from '@/lib/trading/backtestFormat'
import { BacktestChart, type CurveKind, type CurvePoint, seriesFrom } from './BacktestChart'
import { BacktestTradesModal } from './BacktestTradesModal'

type Tab = 'equity' | 'drawdown' | 'trades'

const TABS: { id: Tab; label: string }[] = [
  { id: 'equity', label: 'Equity' },
  { id: 'drawdown', label: 'Drawdown' },
  { id: 'trades', label: 'Trades' },
]

const TAB_KEY = 'trading.panel.backtest.tab'

function storedTab(): Tab {
  try {
    const value = window.localStorage.getItem(TAB_KEY)
    return value === 'drawdown' || value === 'trades' ? value : 'equity'
  } catch {
    return 'equity'
  }
}

function rememberTab(tab: Tab): void {
  try {
    window.localStorage.setItem(TAB_KEY, tab)
  } catch {
    // Not remembered; the choice still applies now.
  }
}

interface Props {
  outcome: BacktestOutcome
  /** How the panel writes money, so the trades read as the figures above do. */
  money: (value: unknown) => string
  /** Jump the chart to a trade's bar timestamp (Unix seconds). */
  onSelectTrade?: (timeSec: number) => void
  /** Optional title for the popped-out trades table dialog. */
  title?: string
  /** Optional subtitle for the popped-out trades table dialog. */
  subtitle?: string
  /** Strategy/target/input metadata included when exporting the full events JSON. */
  exportContext?: BacktestExportContext
}

function quantityText(value: unknown): string {
  if (value === null || value === undefined || value === '') return '-'
  const n = Number(value)
  return Number.isFinite(n) ? n.toLocaleString() : '-'
}

function tradeTimeText(seconds: number, timeZone: string): string {
  try {
    return new Intl.DateTimeFormat('en-IN', {
      timeZone,
      day: '2-digit',
      month: 'short',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hour12: false,
    }).format(new Date(seconds * 1000))
  } catch {
    return new Date(seconds * 1000).toISOString().slice(5, 19).replace('T', ' ')
  }
}

export function BacktestResultTabs({
  outcome,
  money,
  onSelectTrade,
  title,
  subtitle,
  exportContext,
}: Props) {
  const [tab, setTab] = useState<Tab>(storedTab)
  const [tablePopoutOpen, setTablePopoutOpen] = useState(false)
  const [selected, setSelected] = useState<{ outcome: BacktestOutcome; index: unknown } | null>(
    null
  )
  const points = (outcome.equity ?? []) as readonly CurvePoint[]
  const trades = outcome.trades ?? []
  const currency = outcome.contract?.currency ?? 'INR'
  const timeZone = outcome.instrument?.timezone ?? 'Asia/Kolkata'

  const choose = (next: Tab) => {
    setTab(next)
    rememberTab(next)
  }

  const selectTrade = (index: unknown, timeSec: number) => {
    setSelected({ outcome, index })
    onSelectTrade?.(timeSec)
  }

  let runningCum = 0
  const tradeRows = trades.map((t) => {
    const net = Number(t.netProfit)
    if (Number.isFinite(net)) runningCum += net
    const explicitCum = Number(t.cumulativeProfit)
    const cumulativeProfit =
      t.cumulativeProfit !== null &&
      t.cumulativeProfit !== undefined &&
      t.cumulativeProfit !== '' &&
      Number.isFinite(explicitCum)
        ? explicitCum
        : runningCum
    return { trade: t, cumulativeProfit }
  })

  let body: ReactNode
  if (tab === 'trades') {
    body =
      trades.length === 0 ? (
        <Empty>This run took no trades.</Empty>
      ) : (
        <div className="max-h-60 overflow-y-auto rounded border border-border">
          <table className="w-full text-[10px]">
            <thead className="sticky top-0 bg-muted/60 text-muted-foreground">
              <tr>
                <th className="px-1.5 py-1 text-left font-normal">Side</th>
                <th className="px-1.5 py-1 text-right font-normal">Qty</th>
                <th className="px-1.5 py-1 text-left font-normal">Time</th>
                <th className="px-1.5 py-1 text-right font-normal">Net</th>
                <th className="px-1.5 py-1 text-right font-normal">Cum.</th>
              </tr>
            </thead>
            <tbody className="font-mono tabular-nums">
              {tradeRows.map(({ trade: t, cumulativeProfit }) => {
                const openedAt =
                  t.openedAt !== null && t.openedAt !== undefined && t.openedAt !== ''
                    ? Number(t.openedAt)
                    : Number.NaN
                const tradeTimeSec = Number.isFinite(openedAt) ? Math.floor(openedAt / 1000) : null
                const canSelect = !!onSelectTrade && tradeTimeSec !== null
                const isSelected =
                  selected?.outcome === outcome && String(selected.index) === String(t.index)
                const qty = quantityText(t.units ?? t.quantity ?? t.qty)
                const fullWhen = tradeTimeSec !== null ? momentText(tradeTimeSec, timeZone) : null
                const shortWhen =
                  tradeTimeSec !== null ? tradeTimeText(tradeTimeSec, timeZone) : '-'
                const entryExitTip = `Entry ${money(t.entryPrice)} · Exit ${t.isOpen ? 'open' : money(t.exitPrice)}`

                return (
                  <tr
                    key={String(t.index)}
                    onClick={canSelect ? () => selectTrade(t.index, tradeTimeSec) : undefined}
                    onKeyDown={
                      canSelect
                        ? (e) => {
                            if (e.key === 'Enter' || e.key === ' ') {
                              e.preventDefault()
                              selectTrade(t.index, tradeTimeSec)
                            }
                          }
                        : undefined
                    }
                    tabIndex={canSelect ? 0 : undefined}
                    title={
                      fullWhen
                        ? `Jump to trade (${fullWhen}) · ${entryExitTip}`
                        : entryExitTip
                    }
                    aria-label={
                      canSelect
                        ? `Go to ${String(t.side)} trade qty ${qty}${fullWhen ? ` at ${fullWhen}` : ''}`
                        : undefined
                    }
                    className={cn(
                      'border-t border-border',
                      canSelect &&
                        'cursor-pointer transition-colors hover:bg-accent/50 focus-visible:bg-accent/50 focus-visible:outline-none',
                      isSelected && 'bg-accent/70'
                    )}
                  >
                    <td className="px-1.5 py-1 whitespace-nowrap">{String(t.side)}</td>
                    <td className="px-1.5 py-1 text-right whitespace-nowrap">{qty}</td>
                    <td className="px-1.5 py-1 text-left whitespace-nowrap text-muted-foreground">
                      {shortWhen}
                    </td>
                    <td
                      className={cn(
                        'px-1.5 py-1 text-right whitespace-nowrap',
                        Number(t.netProfit) >= 0 ? 'text-emerald-500' : 'text-destructive'
                      )}
                    >
                      {money(t.netProfit)}
                    </td>
                    <td
                      className={cn(
                        'px-1.5 py-1 text-right whitespace-nowrap',
                        cumulativeProfit >= 0 ? 'text-emerald-500' : 'text-destructive'
                      )}
                    >
                      {money(cumulativeProfit)}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )
  } else if (seriesFrom(points)[tab].length < 2) {
    body = (
      <Empty>
        {tab === 'equity'
          ? 'This run has too few bars to draw an equity curve.'
          : 'This run has too few bars to draw its drawdown.'}
      </Empty>
    )
  } else {
    // Keyed by tab, so switching builds the chart afresh for the series shown.
    body = (
      <div className="flex flex-col gap-1">
        <p className="text-[11px] tabular-nums text-muted-foreground">
          {headline(points, tab, currency, timeZone)}
        </p>
        <BacktestChart
          key={tab}
          points={points}
          show={tab}
          currency={currency}
          timeZone={timeZone}
        />
      </div>
    )
  }

  return (
    <div className="flex flex-col gap-1.5">
      <div role="tablist" aria-label="Backtest results" className="flex items-center gap-1">
        {TABS.map(({ id, label }) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={tab === id}
            onClick={() => choose(id)}
            className={cn(
              'h-6 rounded px-2 text-[11px] transition-colors',
              tab === id
                ? 'bg-accent font-medium text-foreground'
                : 'text-muted-foreground hover:bg-accent/50 hover:text-foreground'
            )}
          >
            {label}
            {id === 'trades' && trades.length > 0 ? ` (${trades.length})` : ''}
          </button>
        ))}
        <div className="ml-auto flex items-center gap-1">
          <button
            type="button"
            onClick={() => downloadBacktestEventsJson(outcome, exportContext)}
            className="inline-flex h-6 items-center gap-1 rounded border border-border px-1.5 text-[10px] text-muted-foreground hover:bg-accent hover:text-foreground"
            title="Download full backtest events, trade sizing breakdown, and equity curve as JSON"
            aria-label="Export backtest JSON"
          >
            <FileJson className="h-3 w-3" />
            Export JSON
          </button>
          {trades.length > 0 && (
            <button
              type="button"
              onClick={() => setTablePopoutOpen(true)}
              className="inline-flex h-6 items-center gap-1 rounded border border-border px-1.5 text-[10px] text-muted-foreground hover:bg-accent hover:text-foreground"
              title="Pop out trades table"
              aria-label="Pop out trades table"
            >
              <Maximize2 className="h-3 w-3" />
              Table
            </button>
          )}
        </div>
      </div>
      <div role="tabpanel" aria-label={TABS.find((t) => t.id === tab)?.label}>
        {body}
      </div>
      {tablePopoutOpen && (
        <BacktestTradesModal
          open={tablePopoutOpen}
          onOpenChange={setTablePopoutOpen}
          trades={trades}
          money={money}
          timeZone={timeZone}
          title={title || 'Backtest Trades Table'}
          subtitle={subtitle}
          onSelectTrade={onSelectTrade}
          onExportJson={() => downloadBacktestEventsJson(outcome, exportContext)}
        />
      )}
    </div>
  )
}

function Empty({ children }: { children: ReactNode }) {
  return (
    <p className="flex h-24 items-center justify-center rounded border border-dashed border-border px-3 text-center text-[11px] text-muted-foreground">
      {children}
    </p>
  )
}

/**
 * One line over a curve, in words: where equity ended and how far it moved,
 * or how deep the worst drawdown went and when.
 */
export function headline(
  points: readonly CurvePoint[],
  show: CurveKind,
  currency: string,
  timeZone: string
): ReactNode {
  const series = seriesFrom(points)
  if (show === 'equity') {
    const first = series.equity[0]
    const last = series.equity[series.equity.length - 1]
    if (!first || !last) return null
    const change = last.value - first.value
    const pct = first.value !== 0 ? (change / first.value) * 100 : 0
    return (
      <>
        <span className="font-medium text-foreground">Equity {moneyText(last.value, currency)}</span>
        <span className={change >= 0 ? 'text-emerald-500' : 'text-destructive'}>
          {` ${signedMoney(change, currency)} (${signedPercent(pct)})`}
        </span>
        {` from ${moneyText(first.value, currency)} at the start`}
      </>
    )
  }
  let deepest: { time: number; value: number } | null = null
  for (const point of series.drawdown) if (!deepest || point.value < deepest.value) deepest = point
  if (!deepest || deepest.value >= 0) return 'No drawdown: equity never fell below an earlier high.'
  const at = deepest.time
  const pct = series.drawdownPercent.find((point) => point.time === at)?.value
  return (
    <>
      <span className="font-medium text-foreground">Deepest drawdown </span>
      <span className="text-destructive">
        {moneyText(deepest.value, currency)}
        {pct !== undefined ? ` (${signedPercent(pct)})` : ''}
      </span>
      {` on ${momentText(at, timeZone)}`}
    </>
  )
}
