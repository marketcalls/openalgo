/**
 * Consolidated Particulars | Value statistics table for backtest results.
 *
 * Replaces scattered stat tiles with a compact, TradingView-inspired table
 * supporting Overview (default 10 high-signal rows), Full (all performance,
 * trade, excursion, and risk/return ratios), and L/S (Long vs Short breakdown).
 */

import { useState } from 'react'
import { moneyText, signedPercent } from '@/lib/trading/backtestFormat'
import type { BacktestMetrics } from '@/lib/trading/backtestMetrics'
import { cn } from '@/lib/utils'

type MetricsView = 'overview' | 'full' | 'sides'

const VIEW_KEY = 'trading.panel.backtest.metricsView'

function loadView(): MetricsView {
  try {
    const v = window.localStorage.getItem(VIEW_KEY)
    return v === 'full' || v === 'sides' ? v : 'overview'
  } catch {
    return 'overview'
  }
}

function saveView(view: MetricsView): void {
  try {
    window.localStorage.setItem(VIEW_KEY, view)
  } catch {
    // Non-blocking
  }
}

interface MetricRow {
  label: string
  value: string
  tone?: 'plain' | 'good' | 'bad'
  title?: string
}

function fmtNum(v: number | null, digits = 2): string {
  return v !== null && Number.isFinite(v) ? v.toFixed(digits) : '-'
}

function fmtPctFraction(v: number | null): string {
  return v !== null && Number.isFinite(v) ? `${(v * 100).toFixed(2)}%` : '-'
}

function fmtSignedPct(v: number | null): string {
  return v !== null && Number.isFinite(v) ? signedPercent(v) : '-'
}

function fmtMoney(v: number | null, currency: string): string {
  return v !== null && Number.isFinite(v) ? moneyText(v, currency) : '-'
}

function fmtBars(v: number | null): string {
  return v !== null && Number.isFinite(v) ? v.toFixed(1) : '-'
}

export function BacktestMetricsTable({
  metrics,
  defaultView,
}: {
  metrics: BacktestMetrics
  defaultView?: MetricsView
}) {
  const [view, setView] = useState<MetricsView>(() => defaultView ?? loadView())
  const cur = metrics.currency

  const chooseView = (next: MetricsView) => {
    setView(next)
    saveView(next)
  }

  const overviewRows: MetricRow[] = [
    {
      label: 'Net Profit',
      value: fmtMoney(metrics.netProfit, cur),
      tone: metrics.netProfit >= 0 ? 'good' : 'bad',
    },
    {
      label: 'Return',
      value: fmtSignedPct(metrics.returnPercent * 100),
      tone: metrics.returnPercent >= 0 ? 'good' : 'bad',
    },
    {
      label: 'Closed Trades',
      value:
        metrics.openTradeCount > 0
          ? `${metrics.tradeCount} (${metrics.openTradeCount} open)`
          : String(metrics.tradeCount),
    },
    {
      label: 'Win Rate',
      value: fmtPctFraction(metrics.winRate),
    },
    {
      label: 'Profit Factor',
      value: fmtNum(metrics.profitFactor),
      tone:
        metrics.profitFactor !== null
          ? metrics.profitFactor >= 1.5
            ? 'good'
            : metrics.profitFactor < 1
              ? 'bad'
              : 'plain'
          : 'plain',
    },
    {
      label: 'Expectancy',
      value: fmtMoney(metrics.expectancy, cur),
      tone:
        metrics.expectancy !== null
          ? metrics.expectancy >= 0
            ? 'good'
            : 'bad'
          : 'plain',
    },
    {
      label: 'Avg Winning Trade',
      value: fmtMoney(metrics.averageWin, cur),
      tone: metrics.averageWin !== null ? 'good' : 'plain',
    },
    {
      label: 'Avg Losing Trade',
      value: fmtMoney(metrics.averageLoss, cur),
      tone: metrics.averageLoss !== null ? 'bad' : 'plain',
    },
    {
      label: 'Sharpe Ratio',
      value: fmtNum(metrics.sharpeRatio),
      title: 'Annualized Sharpe ratio (252 trading days, rf = 0, >= 5 active days)',
      tone:
        metrics.sharpeRatio !== null
          ? metrics.sharpeRatio >= 1
            ? 'good'
            : metrics.sharpeRatio < 0
              ? 'bad'
              : 'plain'
          : 'plain',
    },
    {
      label: 'Max Drawdown',
      value:
        metrics.maxDrawdownPercent !== null
          ? `${fmtMoney(metrics.maxDrawdown, cur)} (${(metrics.maxDrawdownPercent * 100).toFixed(2)}%)`
          : fmtMoney(metrics.maxDrawdown, cur),
      tone: metrics.maxDrawdown < 0 ? 'bad' : 'plain',
    },
  ]

  const fullSections: { title: string; rows: MetricRow[] }[] = [
    {
      title: 'Performance',
      rows: [
        {
          label: 'Net Profit',
          value: fmtMoney(metrics.netProfit, cur),
          tone: metrics.netProfit >= 0 ? 'good' : 'bad',
        },
        {
          label: 'Total Return',
          value: fmtSignedPct(metrics.returnPercent * 100),
          tone: metrics.returnPercent >= 0 ? 'good' : 'bad',
        },
        {
          label: 'CAGR (Annualized)',
          value: fmtSignedPct(metrics.cagrPercent),
          title: 'Compound annual growth rate (requires >= 30 calendar days)',
        },
        {
          label: 'Gross Profit',
          value: fmtMoney(metrics.grossProfit, cur),
          tone: 'good',
        },
        {
          label: 'Gross Loss',
          value: fmtMoney(metrics.grossLoss, cur),
          tone: metrics.grossLoss > 0 ? 'bad' : 'plain',
        },
        {
          label: 'Total Charges',
          value: fmtMoney(metrics.charges, cur),
        },
        {
          label: 'Profit Factor',
          value: fmtNum(metrics.profitFactor),
        },
        {
          label: 'Recovery Factor',
          value: fmtNum(metrics.recoveryFactor),
          title: 'Net Profit / |Max Drawdown|',
        },
      ],
    },
    {
      title: 'Trades & Averages',
      rows: [
        {
          label: 'Closed / Open Trades',
          value: `${metrics.tradeCount} / ${metrics.openTradeCount}`,
        },
        {
          label: 'Wins / Losses / Scratches',
          value: `${metrics.wins} / ${metrics.losses} / ${metrics.scratches}`,
        },
        {
          label: 'Win Rate',
          value: fmtPctFraction(metrics.winRate),
        },
        {
          label: 'Expectancy (± SE)',
          value:
            metrics.expectancyStandardError !== null
              ? `${fmtMoney(metrics.expectancy, cur)} (±${fmtMoney(metrics.expectancyStandardError, cur)})`
              : fmtMoney(metrics.expectancy, cur),
        },
        {
          label: 'Avg Winning Trade',
          value: fmtMoney(metrics.averageWin, cur),
          tone: metrics.averageWin !== null ? 'good' : 'plain',
        },
        {
          label: 'Avg Losing Trade',
          value: fmtMoney(metrics.averageLoss, cur),
          tone: metrics.averageLoss !== null ? 'bad' : 'plain',
        },
        {
          label: 'Payoff Ratio (Avg W/L)',
          value: fmtNum(metrics.payoffRatio),
        },
        {
          label: 'Largest Winning Trade',
          value: fmtMoney(metrics.largestWin, cur),
          tone: metrics.largestWin > 0 ? 'good' : 'plain',
        },
        {
          label: 'Largest Losing Trade',
          value: fmtMoney(metrics.largestLoss, cur),
          tone: metrics.largestLoss > 0 ? 'bad' : 'plain',
        },
        {
          label: 'Max Consec. Wins / Losses',
          value: `${metrics.maxConsecutiveWins} / ${metrics.maxConsecutiveLosses}`,
        },
        {
          label: 'Half-Kelly %',
          value: fmtSignedPct(metrics.halfKellyPercent),
          title: 'Half of Kelly Criterion optimal fraction',
        },
      ],
    },
    {
      title: 'Excursions & Holding',
      rows: [
        {
          label: 'Avg Bars Held (All)',
          value: fmtBars(metrics.averageBarsHeld),
        },
        {
          label: 'Avg Bars (Win / Loss)',
          value: `${fmtBars(metrics.avgBarsWin)} / ${fmtBars(metrics.avgBarsLoss)}`,
        },
        {
          label: 'Time in Market',
          value:
            metrics.timeInMarketPercent !== null
              ? `${metrics.timeInMarketPercent.toFixed(1)}%`
              : '-',
        },
        {
          label: 'Avg MFE (Max Favourable)',
          value: fmtMoney(metrics.avgMfe, cur),
          tone: metrics.avgMfe !== null && metrics.avgMfe > 0 ? 'good' : 'plain',
        },
        {
          label: 'Avg MAE (Max Adverse)',
          value: fmtMoney(metrics.avgMae, cur),
          tone: metrics.avgMae !== null && metrics.avgMae < 0 ? 'bad' : 'plain',
        },
      ],
    },
    {
      title: 'Risk & Return Ratios',
      rows: [
        {
          label: 'Sharpe Ratio',
          value: fmtNum(metrics.sharpeRatio),
          title: 'Annualized daily Sharpe ratio (252d, rf = 0, >= 5 days)',
        },
        {
          label: 'Sortino Ratio',
          value: fmtNum(metrics.sortinoRatio),
          title: 'Annualized downside-deviation ratio (target 0, >= 5 days)',
        },
        {
          label: 'Calmar Ratio',
          value: fmtNum(metrics.calmarRatio),
          title: 'CAGR / |Max Drawdown %| (>= 30 days)',
        },
        {
          label: 'Annualized Volatility',
          value:
            metrics.annualizedVolatilityPercent !== null
              ? `${metrics.annualizedVolatilityPercent.toFixed(2)}%`
              : '-',
        },
        {
          label: 'Max Drawdown',
          value:
            metrics.maxDrawdownPercent !== null
              ? `${fmtMoney(metrics.maxDrawdown, cur)} (${(metrics.maxDrawdownPercent * 100).toFixed(2)}%)`
              : fmtMoney(metrics.maxDrawdown, cur),
          tone: metrics.maxDrawdown < 0 ? 'bad' : 'plain',
        },
        {
          label: 'Longest Drawdown (Bars)',
          value:
            metrics.longestDrawdownBars !== null
              ? String(metrics.longestDrawdownBars)
              : '-',
        },
        {
          label: 'Max Run-Up',
          value:
            metrics.maxRunUp !== null
              ? metrics.maxRunUpPercent !== null
                ? `${fmtMoney(metrics.maxRunUp, cur)} (${(metrics.maxRunUpPercent * 100).toFixed(2)}%)`
                : fmtMoney(metrics.maxRunUp, cur)
              : '-',
          tone: metrics.maxRunUp !== null && metrics.maxRunUp > 0 ? 'good' : 'plain',
        },
        {
          label: 'Ulcer Index',
          value: fmtNum(metrics.ulcerIndex),
          title: 'Root-mean-square percentage drawdown across bars',
        },
        {
          label: 'Daily VaR (95%)',
          value: fmtSignedPct(metrics.var95Percent),
          title: '5th percentile worst daily return (>= 10 days)',
        },
        {
          label: 'Daily CVaR (95%)',
          value: fmtSignedPct(metrics.cvar95Percent),
          title: 'Expected Shortfall below 5th percentile (>= 10 days)',
        },
        {
          label: 'Best / Worst Day',
          value: `${fmtSignedPct(metrics.bestDayPercent)} / ${fmtSignedPct(metrics.worstDayPercent)}`,
        },
        {
          label: 'SQN (Van Tharp)',
          value: fmtNum(metrics.sqn),
          title: 'System Quality Number over closed trades (>= 10 trades)',
        },
        {
          label: 'Trade P&L Skewness',
          value: fmtNum(metrics.skewness),
        },
      ],
    },
  ]

  const sideRows: { label: string; longVal: string; shortVal: string }[] = [
    {
      label: 'Net Profit',
      longVal: fmtMoney(metrics.long.netProfit, cur),
      shortVal: fmtMoney(metrics.short.netProfit, cur),
    },
    {
      label: 'Closed Trades',
      longVal: String(metrics.long.count),
      shortVal: String(metrics.short.count),
    },
    {
      label: 'Wins / Losses',
      longVal: `${metrics.long.wins} / ${metrics.long.losses}`,
      shortVal: `${metrics.short.wins} / ${metrics.short.losses}`,
    },
    {
      label: 'Win Rate',
      longVal: fmtPctFraction(metrics.long.winRate),
      shortVal: fmtPctFraction(metrics.short.winRate),
    },
    {
      label: 'Profit Factor',
      longVal: fmtNum(metrics.long.profitFactor),
      shortVal: fmtNum(metrics.short.profitFactor),
    },
    {
      label: 'Expectancy',
      longVal: fmtMoney(metrics.long.expectancy, cur),
      shortVal: fmtMoney(metrics.short.expectancy, cur),
    },
    {
      label: 'Avg Win',
      longVal: fmtMoney(metrics.long.averageWin, cur),
      shortVal: fmtMoney(metrics.short.averageWin, cur),
    },
    {
      label: 'Avg Loss',
      longVal: fmtMoney(metrics.long.averageLoss, cur),
      shortVal: fmtMoney(metrics.short.averageLoss, cur),
    },
    {
      label: 'Payoff Ratio',
      longVal: fmtNum(metrics.long.payoffRatio),
      shortVal: fmtNum(metrics.short.payoffRatio),
    },
    {
      label: 'Largest Win',
      longVal: fmtMoney(metrics.long.largestWin, cur),
      shortVal: fmtMoney(metrics.short.largestWin, cur),
    },
    {
      label: 'Largest Loss',
      longVal: fmtMoney(metrics.long.largestLoss, cur),
      shortVal: fmtMoney(metrics.short.largestLoss, cur),
    },
    {
      label: 'Avg Bars Held',
      longVal: fmtBars(metrics.long.averageBarsHeld),
      shortVal: fmtBars(metrics.short.averageBarsHeld),
    },
  ]

  return (
    <div className="shrink-0 overflow-hidden rounded border border-border bg-card/30">
      <div className="flex items-center justify-between border-b border-border bg-muted/40 px-2 py-1">
        <span className="text-[10px] font-medium uppercase tracking-wide text-muted-foreground">
          Performance &amp; Risk
        </span>
        <div className="inline-flex items-center gap-0.5 rounded border border-border bg-background p-0.5">
          {(
            [
              ['overview', 'Overview'],
              ['full', 'Full'],
              ['sides', 'L / S'],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              onClick={() => chooseView(id)}
              className={cn(
                'rounded px-1.5 py-0.5 text-[10px] transition-colors',
                view === id
                  ? 'bg-accent font-medium text-foreground'
                  : 'text-muted-foreground hover:text-foreground'
              )}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {view === 'sides' ? (
        <table className="w-full text-[11px]">
          <thead className="border-b border-border bg-muted/20 text-[10px] text-muted-foreground">
            <tr>
              <th className="px-2 py-1 text-left font-normal">Particulars</th>
              <th className="px-2 py-1 text-right font-normal">Long</th>
              <th className="px-2 py-1 text-right font-normal">Short</th>
            </tr>
          </thead>
          <tbody className="tabular-nums">
            {sideRows.map((r) => (
              <tr key={r.label} className="border-t border-border/70 first:border-t-0">
                <td className="px-2 py-1 text-muted-foreground">{r.label}</td>
                <td className="px-2 py-1 text-right font-mono">{r.longVal}</td>
                <td className="px-2 py-1 text-right font-mono">{r.shortVal}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : view === 'overview' ? (
        <table className="w-full text-[11px]">
          <thead className="border-b border-border bg-muted/20 text-[10px] text-muted-foreground">
            <tr>
              <th className="px-2 py-1 text-left font-normal">Particulars</th>
              <th className="px-2 py-1 text-right font-normal">Value</th>
            </tr>
          </thead>
          <tbody className="tabular-nums">
            {overviewRows.map((r) => (
              <tr
                key={r.label}
                title={r.title}
                className="border-t border-border/70 first:border-t-0"
              >
                <td className="px-2 py-1 text-muted-foreground">{r.label}</td>
                <td
                  className={cn(
                    'px-2 py-1 text-right font-mono font-medium',
                    r.tone === 'good' && 'text-emerald-500',
                    r.tone === 'bad' && 'text-destructive'
                  )}
                >
                  {r.value}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <div className="max-h-80 overflow-y-auto">
          <table className="w-full text-[11px]">
            <thead className="sticky top-0 z-10 border-b border-border bg-muted/80 text-[10px] text-muted-foreground backdrop-blur">
              <tr>
                <th className="px-2 py-1 text-left font-normal">Particulars</th>
                <th className="px-2 py-1 text-right font-normal">Value</th>
              </tr>
            </thead>
            <tbody className="tabular-nums">
              {fullSections.map((sec) => (
                <SectionRows key={sec.title} title={sec.title} rows={sec.rows} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}

function SectionRows({ title, rows }: { title: string; rows: MetricRow[] }) {
  return (
    <>
      <tr className="border-t border-border bg-muted/30">
        <th
          colSpan={2}
          className="px-2 py-1 text-left text-[10px] font-semibold uppercase tracking-wide text-muted-foreground"
        >
          {title}
        </th>
      </tr>
      {rows.map((r) => (
        <tr key={r.label} title={r.title} className="border-t border-border/60">
          <td className="px-2 py-1 text-muted-foreground">{r.label}</td>
          <td
            className={cn(
              'px-2 py-1 text-right font-mono font-medium',
              r.tone === 'good' && 'text-emerald-500',
              r.tone === 'bad' && 'text-destructive'
            )}
          >
            {r.value}
          </td>
        </tr>
      ))}
    </>
  )
}
