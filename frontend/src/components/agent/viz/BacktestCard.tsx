/**
 * A backtest's result, in the conversation.
 *
 * Drawn from the run's own result (`run_backtest`), never from the model's
 * words: the header, the strip of figures, the equity curve against the
 * benchmark, the drawdown, each year's return, the best and worst trades, and
 * the code that ran. Up and down take the chart theme's green and red, so a
 * year in the red reads the same here as a falling candle on `/trading`, in
 * light, dark and Analyzer mode alike.
 *
 * The tearsheet opens in a tab of its own and the trades download as CSV, both
 * from this server's backtest routes, which serve only the run's owner. In the
 * `/trading` panel, a run on the chart's own instrument can put its trades on
 * that chart with the marks the chart's backtest draws.
 */

import { BarChart3, Code2, FileDown, MapPin, SquareArrowOutUpRight } from 'lucide-react'
import { type ReactNode, useMemo, useState } from 'react'
import {
  type BacktestTrade,
  type BacktestView,
  isOnChart,
  polyline,
  rangeOf,
  readBacktest,
} from '@/lib/agent/backtestCard'
import { useBacktestOnChart } from '@/lib/agent/backtestOnChart'
import { chartMarkersFrom } from '@/lib/trading/backtestMarkers'
import { CANDLE_PAIRS, isLightTheme } from '@/lib/trading/chartTheme'
import { groupIndian } from '@/lib/trading/format'
import { cn } from '@/lib/utils'
import { useThemeStore } from '@/stores/themeStore'

const CHART_WIDTH = 600
const EQUITY_HEIGHT = 150
const DRAWDOWN_HEIGHT = 70

type Pair = { up: string; down: string }

function rupees(value: number | null): string {
  if (value === null) return '-'
  const rounded = Math.round(value)
  return `Rs ${rounded < 0 ? '-' : ''}${groupIndian(Math.abs(rounded).toString())}`
}

function pct(value: number | null, signed = false): string {
  if (value === null) return '-'
  const sign = signed && value > 0 ? '+' : ''
  return `${sign}${value.toFixed(2)}%`
}

function ratio(value: number | null): string {
  return value === null ? '-' : value.toFixed(2)
}

function day(stamp: string): string {
  return stamp.slice(0, 10)
}

function dateOf(seconds: number): string {
  return new Date(seconds * 1000).toISOString().slice(0, 10)
}

function toneOf(value: number | null, pair: Pair): string | undefined {
  if (value === null || value === 0) return undefined
  return value > 0 ? pair.up : pair.down
}

/** The chart theme's green and red for the page as drawn. */
function usePair(): Pair {
  const mode = useThemeStore((state) => state.mode)
  const appMode = useThemeStore((state) => state.appMode)
  return isLightTheme(mode, appMode) ? CANDLE_PAIRS.light : CANDLE_PAIRS.dark
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-1.5 border-t border-foreground/[0.08] px-3.5 py-3">
      <h4 className="text-[10px] leading-4 font-medium tracking-wide text-muted-foreground uppercase">
        {title}
      </h4>
      {children}
    </section>
  )
}

function Figure({
  label,
  value,
  note,
  color,
}: {
  label: string
  value: string
  note?: string
  color?: string
}) {
  const tone = color ? { color } : undefined
  return (
    <div className="min-w-0 rounded-[10px] bg-foreground/[0.04] px-2.5 py-2">
      <div className="truncate text-[10px] leading-4 tracking-wide text-muted-foreground uppercase">
        {label}
      </div>
      <div
        className="truncate text-[13px] leading-5 font-semibold tabular-nums text-foreground"
        style={tone}
      >
        {value}
      </div>
      {note && (
        <div className="truncate text-[11px] leading-4 font-medium tabular-nums" style={tone}>
          {note}
        </div>
      )}
    </div>
  )
}

function Strip({ view, pair }: { view: BacktestView; pair: Pair }) {
  const m = view.metrics
  const trades = m.trades === null ? '-' : String(m.trades)
  const open = m.openTrades ? ` (+${m.openTrades} open)` : ''
  return (
    <div className="grid grid-cols-2 gap-1.5 px-3.5 pb-3 @md:grid-cols-4 @2xl:grid-cols-5">
      <Figure label="Net profit" value={rupees(m.netProfit)} color={toneOf(m.netProfit, pair)} />
      <Figure
        label="Return"
        value={pct(m.totalReturnPct, true)}
        color={toneOf(m.totalReturnPct, pair)}
      />
      <Figure label="CAGR" value={pct(m.cagrPct, true)} color={toneOf(m.cagrPct, pair)} />
      <Figure
        label="Max drawdown"
        value={pct(m.maxDrawdownPct)}
        note={m.maxDrawdownAmount === null ? undefined : rupees(m.maxDrawdownAmount)}
        color={m.maxDrawdownPct ? pair.down : undefined}
      />
      <Figure label="Trades" value={`${trades}${open}`} />
      <Figure label="Win rate" value={pct(m.winRatePct)} />
      <Figure label="Profit factor" value={ratio(m.profitFactor)} />
      <Figure label="Sharpe" value={ratio(m.sharpe)} />
      <Figure label="Exposure" value={pct(m.exposurePct)} />
      <Figure label="Charges" value={rupees(m.totalCosts)} />
    </div>
  )
}

function EquityChart({ view }: { view: BacktestView }) {
  const equity = view.curve.map((point) => point.equity)
  const benchmark = view.curve.map((point) => point.benchmark)
  const hasBenchmark = benchmark.some((value) => value !== null)
  const range = rangeOf(equity, benchmark)
  const first = view.curve[0]
  const last = view.curve[view.curve.length - 1]
  return (
    <Section title="Equity against the benchmark">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[11px] text-muted-foreground">
        <span className="flex items-center gap-1.5">
          <span aria-hidden className="h-0.5 w-3 rounded-full bg-foreground" />
          {view.strategy}
        </span>
        {hasBenchmark && (
          <span className="flex items-center gap-1.5">
            <span aria-hidden className="h-0 w-3 border-t border-dashed border-muted-foreground" />
            {view.benchmark || 'Benchmark'}
            {view.benchmarkReturnPct !== null && ` ${pct(view.benchmarkReturnPct, true)}`}
          </span>
        )}
      </div>
      <div className="relative">
        <svg
          viewBox={`0 0 ${CHART_WIDTH} ${EQUITY_HEIGHT}`}
          preserveAspectRatio="none"
          className="h-[150px] w-full overflow-visible"
          role="img"
          aria-label={`Equity of ${view.strategy} from ${rupees(first?.equity ?? null)} to ${rupees(last?.equity ?? null)}`}
        >
          {hasBenchmark && (
            <polyline
              points={polyline(benchmark, CHART_WIDTH, EQUITY_HEIGHT, range)}
              fill="none"
              className="stroke-muted-foreground"
              strokeWidth={1.25}
              strokeDasharray="4 3"
              vectorEffect="non-scaling-stroke"
            />
          )}
          <polyline
            points={polyline(equity, CHART_WIDTH, EQUITY_HEIGHT, range)}
            fill="none"
            className="stroke-foreground"
            strokeWidth={1.75}
            vectorEffect="non-scaling-stroke"
          />
        </svg>
        <span className="pointer-events-none absolute top-0 left-0 text-[10px] tabular-nums text-muted-foreground">
          {rupees(range.high)}
        </span>
        <span className="pointer-events-none absolute bottom-0 left-0 text-[10px] tabular-nums text-muted-foreground">
          {rupees(range.low)}
        </span>
      </div>
      {first && last && (
        <div className="flex justify-between text-[10px] tabular-nums text-muted-foreground">
          <span>{dateOf(first.time)}</span>
          <span>{dateOf(last.time)}</span>
        </div>
      )}
    </Section>
  )
}

function DrawdownChart({ view, pair }: { view: BacktestView; pair: Pair }) {
  const values = view.curve.map((point) => point.drawdownPct)
  const deepest = Math.min(0, ...values.map((value) => value ?? 0))
  const range = { low: deepest, high: 0 }
  const line = polyline(values, CHART_WIDTH, DRAWDOWN_HEIGHT, range)
  return (
    <Section title="Drawdown">
      <div className="relative">
        <svg
          viewBox={`0 0 ${CHART_WIDTH} ${DRAWDOWN_HEIGHT}`}
          preserveAspectRatio="none"
          className="h-[70px] w-full overflow-visible"
          role="img"
          aria-label={`Deepest drawdown ${pct(deepest)}`}
        >
          {line && (
            <polygon
              points={`0,0 ${line} ${CHART_WIDTH},0`}
              fill={pair.down}
              fillOpacity={0.22}
              stroke={pair.down}
              strokeWidth={1.25}
              vectorEffect="non-scaling-stroke"
            />
          )}
        </svg>
        <span className="pointer-events-none absolute bottom-0 left-0 text-[10px] tabular-nums text-muted-foreground">
          {pct(deepest)}
        </span>
      </div>
    </Section>
  )
}

function Years({ view, pair }: { view: BacktestView; pair: Pair }) {
  const widest = Math.max(1, ...view.yearly.map((row) => Math.abs(row.returnPct)))
  return (
    <Section title="Year by year">
      <ul className="space-y-1">
        {view.yearly.map((row) => {
          const width = `${(Math.abs(row.returnPct) / widest) * 50}%`
          const color = row.returnPct >= 0 ? pair.up : pair.down
          return (
            <li key={row.year} className="flex items-center gap-2 text-[11px] tabular-nums">
              <span className="w-9 shrink-0 text-muted-foreground">{row.year}</span>
              <span className="relative h-3 flex-1">
                <span
                  aria-hidden
                  className="absolute inset-y-0 left-1/2 w-px bg-foreground/[0.15]"
                />
                <span
                  data-testid={`year-bar-${row.year}`}
                  className="absolute inset-y-0.5 rounded-[3px]"
                  style={{
                    width,
                    backgroundColor: color,
                    ...(row.returnPct >= 0 ? { left: '50%' } : { right: '50%' }),
                  }}
                />
              </span>
              <span className="w-16 shrink-0 text-right font-medium" style={{ color }}>
                {pct(row.returnPct, true)}
              </span>
            </li>
          )
        })}
      </ul>
    </Section>
  )
}

function TradeRows({
  title,
  trades,
  pair,
}: {
  title: string
  trades: BacktestTrade[]
  pair: Pair
}) {
  if (trades.length === 0) return null
  return (
    <div className="min-w-0">
      <div className="mb-1 text-[11px] font-medium text-foreground">{title}</div>
      <ul className="space-y-1">
        {trades.map((trade) => (
          <li
            key={`${trade.entryTime}-${trade.exitTime}`}
            className="flex items-baseline justify-between gap-2 text-[11px] tabular-nums"
          >
            <span className="min-w-0 truncate text-muted-foreground">
              {day(trade.entryTime)} to {day(trade.exitTime)}
            </span>
            <span className="shrink-0 font-medium" style={{ color: toneOf(trade.netPnl, pair) }}>
              {rupees(trade.netPnl)} ({pct(trade.returnPct, true)})
            </span>
          </li>
        ))}
      </ul>
    </div>
  )
}

const ACTION =
  'inline-flex h-7 items-center gap-1.5 rounded-[8px] border border-foreground/[0.1] px-2.5 text-[11px] font-medium text-foreground transition-colors hover:bg-foreground/[0.05] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring'

function Actions({
  view,
  showingCode,
  onCode,
}: {
  view: BacktestView
  showingCode: boolean
  onCode: () => void
}) {
  const chart = useBacktestOnChart()
  const [marked, setMarked] = useState<boolean | null>(null)
  const onThisChart = chart !== null && view.markers.length > 0 && isOnChart(view, chart.chart())
  return (
    <div className="flex flex-wrap items-center gap-1.5 border-t border-foreground/[0.08] px-3.5 py-2.5">
      {view.tearsheetUrl && (
        <a href={view.tearsheetUrl} target="_blank" rel="noopener noreferrer" className={ACTION}>
          <SquareArrowOutUpRight className="h-3.5 w-3.5" aria-hidden />
          Tearsheet
        </a>
      )}
      {view.tradesUrl && (
        <a href={view.tradesUrl} download className={ACTION}>
          <FileDown className="h-3.5 w-3.5" aria-hidden />
          Trades CSV
        </a>
      )}
      {view.code && (
        <button type="button" onClick={onCode} aria-expanded={showingCode} className={ACTION}>
          <Code2 className="h-3.5 w-3.5" aria-hidden />
          {showingCode ? 'Hide code' : 'View code'}
        </button>
      )}
      {onThisChart && chart && (
        <button
          type="button"
          className={ACTION}
          onClick={() => setMarked(chart.mark(chartMarkersFrom(view.markers)))}
        >
          <MapPin className="h-3.5 w-3.5" aria-hidden />
          Show trades on chart
        </button>
      )}
      {marked === false && (
        <span className="text-[11px] text-muted-foreground">No chart took the marks.</span>
      )}
    </div>
  )
}

export interface BacktestCardProps {
  spec: Record<string, unknown>
  title?: string
  className?: string
}

/**
 * Draw a backtest's result card, or nothing when its spec cannot be read.
 *
 * @param spec - The `spec` of a `backtest` viz item.
 * @param className - Extra classes on the card.
 */
export function BacktestCard({ spec, className }: BacktestCardProps) {
  const view = useMemo(() => readBacktest(spec), [spec])
  const pair = usePair()
  const [showingCode, setShowingCode] = useState(false)
  if (!view) return null
  const subtitle = [
    `${view.exchange}:${view.symbol}`,
    view.interval,
    view.start && view.end ? `${view.start} to ${view.end}` : '',
  ].filter(Boolean)
  return (
    <div
      className={cn(
        '@container my-3 min-w-0 overflow-hidden rounded-[14px] border border-foreground/[0.08] bg-card text-foreground',
        className
      )}
    >
      <header className="flex items-start gap-2.5 px-3.5 pt-3 pb-2.5">
        <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-[8px] bg-foreground/[0.05]">
          <BarChart3 className="h-4 w-4 text-muted-foreground" aria-hidden />
        </span>
        <div className="min-w-0">
          <div className="truncate text-[13px] leading-5 font-semibold">
            Backtest: {view.strategy}
          </div>
          <div className="text-[11px] leading-4 text-muted-foreground">{subtitle.join(' · ')}</div>
          <div className="text-[11px] leading-4 text-muted-foreground">
            Capital {rupees(view.capital)}
            {view.positionSize ? `, ${view.positionSize}` : ''}
          </div>
        </div>
      </header>
      <Strip view={view} pair={pair} />
      {view.curve.length > 1 && <EquityChart view={view} />}
      {view.curve.length > 1 && <DrawdownChart view={view} pair={pair} />}
      {view.yearly.length > 0 && <Years view={view} pair={pair} />}
      {(view.bestTrades.length > 0 || view.worstTrades.length > 0) && (
        <Section title="Best and worst trades">
          <div className="grid gap-3 @md:grid-cols-2">
            <TradeRows title="Best" trades={view.bestTrades} pair={pair} />
            <TradeRows title="Worst" trades={view.worstTrades} pair={pair} />
          </div>
        </Section>
      )}
      {showingCode && (
        <pre className="max-h-80 overflow-auto border-t border-foreground/[0.08] bg-foreground/[0.03] px-3.5 py-2.5 font-mono text-[11px] leading-relaxed">
          <code>{view.code}</code>
        </pre>
      )}
      <Actions
        view={view}
        showingCode={showingCode}
        onCode={() => setShowingCode((shown) => !shown)}
      />
    </div>
  )
}
