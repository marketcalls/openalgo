/**
 * A backtest's equity curve, its drawdown and its trades, one tab at a time.
 *
 * Inline tabs rather than a stack, because the panel is narrow and each of the
 * three wants its full height: an equity curve squeezed into half of a small
 * box beside its drawdown was easy to miss entirely. The tab last chosen is
 * remembered in this browser, so a trader who reads drawdown first gets it
 * first on the next run.
 */

import { type ReactNode, useState } from 'react'
import { momentText, moneyText, signedMoney, signedPercent } from '@/lib/trading/backtestFormat'
import type { BacktestOutcome } from '@/lib/trading/backtestRun'
import { cn } from '@/lib/utils'
import { BacktestChart, type CurveKind, type CurvePoint, seriesFrom } from './BacktestChart'
import { MICRO, NOTE, segment } from './panels/panelStyles'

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
}

export function BacktestResultTabs({ outcome, money }: Props) {
  const [tab, setTab] = useState<Tab>(storedTab)
  const points = (outcome.equity ?? []) as readonly CurvePoint[]
  const trades = outcome.trades ?? []
  const currency = outcome.contract?.currency ?? 'INR'
  const timeZone = outcome.instrument?.timezone ?? 'Asia/Kolkata'

  const choose = (next: Tab) => {
    setTab(next)
    rememberTab(next)
  }

  let body: ReactNode
  if (tab === 'trades') {
    body =
      trades.length === 0 ? (
        <Empty>This run took no trades.</Empty>
      ) : (
        <div className="max-h-60 overflow-y-auto rounded-md border border-line">
          <table className="w-full text-xs">
            <thead className={cn('sticky top-0 bg-raised', MICRO)}>
              <tr className="h-7">
                <th className="px-2 text-left font-medium">Side</th>
                <th className="px-2 text-right font-medium">Entry</th>
                <th className="px-2 text-right font-medium">Exit</th>
                <th className="px-2 text-right font-medium">Net</th>
              </tr>
            </thead>
            <tbody className="font-mono tabular-nums text-foreground">
              {trades.map((t) => (
                <tr key={String(t.index)} className="h-7 border-t border-grid hover:bg-raised">
                  <td className="px-2">{String(t.side)}</td>
                  <td className="px-2 text-right">{money(t.entryPrice)}</td>
                  <td className="px-2 text-right">{t.isOpen ? 'open' : money(t.exitPrice)}</td>
                  <td
                    className={cn(
                      'px-2 text-right',
                      Number(t.netProfit) >= 0 ? 'text-profit' : 'text-loss'
                    )}
                  >
                    {money(t.netProfit)}
                  </td>
                </tr>
              ))}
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
        <p className={cn(NOTE, 'tabular-nums')}>{headline(points, tab, currency, timeZone)}</p>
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
      <div role="tablist" aria-label="Backtest results" className="flex gap-1">
        {TABS.map(({ id, label }) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={tab === id}
            onClick={() => choose(id)}
            className={segment(tab === id)}
          >
            {label}
            {id === 'trades' && trades.length > 0 ? ` (${trades.length})` : ''}
          </button>
        ))}
      </div>
      <div role="tabpanel" aria-label={TABS.find((t) => t.id === tab)?.label}>
        {body}
      </div>
    </div>
  )
}

function Empty({ children }: { children: ReactNode }) {
  return (
    <p className="flex h-24 items-center justify-center rounded-md border border-dashed border-line px-3 text-center text-xs text-text-3">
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
        <span className="font-medium text-foreground">
          Equity {moneyText(last.value, currency)}
        </span>
        <span className={change >= 0 ? 'text-profit' : 'text-loss'}>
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
      <span className="text-loss">
        {moneyText(deepest.value, currency)}
        {pct !== undefined ? ` (${signedPercent(pct)})` : ''}
      </span>
      {` on ${momentText(at, timeZone)}`}
    </>
  )
}
