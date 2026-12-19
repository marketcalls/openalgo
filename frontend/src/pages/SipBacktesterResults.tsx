/**
 * SIP Backtester results.
 *
 * Renders from the stored response rather than re-running: every panel is a
 * view of one simulation, so a re-fetch per tab could show two panels
 * disagreeing about the same SIP.
 *
 * The headline is deliberately written as a sentence a person can read out
 * loud. XIRR is the honest single number for a SIP, but "you put in X, it
 * became Y" is what people actually want first.
 */

import { ArrowLeft, TriangleAlert } from 'lucide-react'
import { useMemo, useState } from 'react'
import { useNavigate } from 'react-router'
import { MonthlyReturnsHeatmap } from '@/components/portfolio/MonthlyReturnsHeatmap'
import { PortfolioLineChart } from '@/components/portfolio/PortfolioLineChart'
import { HeadRow, ReportTable } from '@/components/portfolio/ReportParts'
import { MISSING } from '@/components/portfolio/reportFormat'
import { Notice, Panel, StatStrip, ToolHeader, ToolPage } from '@/components/portfolio/ToolParts'
import {
  INSET,
  NOTE,
  PICKED_ROW,
  RULE,
  SPLIT_WIDE,
  SPLIT_XL,
  STACKED,
  TBODY_ROW,
  TD,
  tdNum,
  th,
} from '@/components/portfolio/toolClasses'
import { Button } from '@/components/ui/button'
import { formatDate, formatIndian } from '@/lib/trading/format'
import { cn } from '@/lib/utils'
import { useSipBacktestStore } from '@/stores/sipBacktestStore'

const inr = (n: number | null | undefined, dp = 0) =>
  n === null || n === undefined ? MISSING : `₹${formatIndian(n, dp)}`

const pct = (n: number | null | undefined, dp = 2) =>
  n === null || n === undefined ? MISSING : `${formatIndian(n * 100, dp)}%`

const signedPct = (n: number | null | undefined, dp = 2) =>
  n === null || n === undefined ? MISSING : `${n >= 0 ? '+' : ''}${formatIndian(n * 100, dp)}%`

/** Sessions to a readable duration. ~21 trading sessions to a month. */
const sessionsToText = (n: number | null | undefined) => {
  if (n === null || n === undefined) return MISSING
  if (n < 21) return `${n} sessions`
  const months = Math.round(n / 21)
  if (months < 12) return `${months} month${months === 1 ? '' : 's'}`
  const years = (months / 12).toFixed(1)
  return `${years} years`
}

/** Room around a chart inside its panel. */
const CHART = cn('py-3 xl:py-4', INSET)

/** A figure inside the sentence: Geist Mono 500, as the strip's figures are. */
const FIG = 'font-mono font-medium tabular-nums'

/** A four-figure strip inside a half-width panel: two by two until the half is wide enough. */
const HALF_STRIP = 'grid-cols-2 md:grid-cols-4 xl:grid-cols-2 min-[87.5rem]:grid-cols-4'

/** A four-figure strip in a pair that splits only from 87.5rem, where a half fits four. */
const WIDE_HALF_STRIP = 'grid-cols-2 md:grid-cols-4'

/*
 * The four views' strip scrolls sideways on a narrow phone. The 1px under the tabs keeps the
 * whole 2px underline inside the clip, the scrollbar stays visible for a pointer, and a sticky
 * fade at the right edge shows there is more (at the end it sits after the last tab).
 */
const TAB_STRIP = cn(
  'bg-surface flex overflow-x-auto border-b border-line px-1 pb-px [scrollbar-width:thin] xl:px-2',
  "after:pointer-events-none after:sticky after:right-0 after:z-[1] after:w-12 after:flex-none after:bg-linear-to-l after:from-surface after:to-transparent after:content-['']",
  RULE
)

export default function SipBacktesterResults() {
  const navigate = useNavigate()
  const result = useSipBacktestStore((s) => s.result)
  const request = useSipBacktestStore((s) => s.request)
  const [tab, setTab] = useState<'overview' | 'timing' | 'compare' | 'detail'>('overview')

  const valueSeries = useMemo(() => {
    if (!result) return []
    return [
      {
        name: 'Value',
        color: 'var(--profit)',
        data: result.curves.value,
      },
      {
        name: 'Invested',
        color: 'var(--text-3)',
        lineStyle: 'dashed' as const,
        lineWidth: 1.5,
        data: result.curves.invested,
      },
      ...(result.benchmark?.curve
        ? [
            {
              name: `${result.benchmark.symbol} SIP`,
              color: 'var(--foreground)',
              lineStyle: 'dotted' as const,
              lineWidth: 1,
              data: result.benchmark.curve,
            },
          ]
        : []),
    ]
  }, [result])

  if (!result || !request) {
    return (
      <ToolPage>
        <ToolHeader
          title="SIP Backtester"
          description="No result to show. Run a backtest first."
          stackActions
          actions={
            <Button className="max-md:h-11" onClick={() => navigate('/sip-backtester')}>
              Set up a SIP
            </Button>
          }
        />
      </ToolPage>
    )
  }

  const h = result.headline
  const u = result.underwater
  const d = result.drawdown
  const gainPositive = (h.gain ?? 0) >= 0
  const hasCrisis = Boolean(result.crisis && result.crisis.periods.length > 0)
  const hasRolling = Boolean(result.rolling_xirr && result.rolling_xirr.length > 0)
  const hasBenchmark = Boolean(result.benchmark && !result.benchmark.error)

  return (
    <ToolPage>
      <ToolHeader
        showTitleOnPhone
        title={
          <>
            <span className="font-mono">{request.symbol}</span>{' '}
            <span className="text-text-3 font-mono">{request.exchange}</span>
          </>
        }
        description={
          <>
            {inr(request.amount)} {result.request.frequency} from {formatDate(h.start)} to{' '}
            {formatDate(h.end)}
            {request.step_up_percent ? ` · ${request.step_up_percent}% annual step-up` : ''}
            {' · '}
            {result.request.source === 'db' ? 'Historify' : 'Broker API'}
          </>
        }
        actions={
          <Button
            variant="outline"
            size="sm"
            className="max-md:h-11"
            onClick={() => navigate('/sip-backtester')}
          >
            <ArrowLeft aria-hidden="true" className="mr-1 h-4 w-4" /> Change
          </Button>
        }
      />

      {/* The sentence: the result as a person would say it out loud. */}
      <div className={cn('space-y-1.5 border-b border-line py-4', INSET, RULE)}>
        <p className="text-foreground text-lg leading-7">
          You invested <span className={FIG}>{inr(h.invested)}</span> across{' '}
          <span className={FIG}>{formatIndian(h.installments, 0)}</span> installments. It became{' '}
          <span className={cn(FIG, gainPositive ? 'text-profit' : 'text-loss')}>
            {inr(h.final_value)}
          </span>{' '}
          — {h.multiple === null ? MISSING : `${h.multiple.toFixed(2)}×`} your money. That is{' '}
          <span className={FIG}>{signedPct(h.absolute_return)}</span> on the capital you put in, an{' '}
          <span className="font-semibold">
            XIRR of <span className={FIG}>{pct(h.xirr)}</span>
          </span>{' '}
          a year, over {h.years?.toFixed(1)} years.
        </p>
        {h.cost_advantage !== null && h.cost_advantage < 0 && (
          <p className="text-text-2 text-sm leading-5">
            Buying a fixed amount each time got your shares{' '}
            <span className="text-profit font-medium">
              {Math.abs(h.cost_advantage * 100).toFixed(2)}% cheaper
            </span>{' '}
            than the average price over the same dates — {inr(h.average_cost, 2)} against{' '}
            {inr(h.average_price, 2)}.
          </p>
        )}
        {u.ever_underwater && (
          <p className="text-text-2 text-sm leading-5">
            Along the way it was worth less than you had put in for{' '}
            <span className="font-medium">{pct(u.share_below, 0)}</span> of the time, the longest
            stretch running {sessionsToText(u.longest_streak_sessions)}, at worst{' '}
            {pct(u.worst_shortfall)} below cost.
          </p>
        )}
      </div>

      <StatStrip
        // Five and four on a desktop, so a crore figure keeps its digits on one line.
        cols="grid-cols-2 md:grid-cols-3 xl:grid-cols-5"
        items={[
          {
            label: 'XIRR',
            value: pct(h.xirr),
            tone: (h.xirr ?? 0) >= 0 ? 'good' : 'bad',
            sub: 'annualised, cash-flow aware',
          },
          { label: 'Invested', value: inr(h.invested) },
          { label: 'Current value', value: inr(h.final_value) },
          {
            label: 'Gain',
            value: inr(h.gain),
            tone: gainPositive ? 'good' : 'bad',
            sub: 'value minus invested',
          },
          {
            label: 'Absolute return',
            value: signedPct(h.absolute_return),
            tone: gainPositive ? 'good' : 'bad',
            sub: 'on total capital invested',
          },
          {
            label: 'Shares held',
            value: h.units === null ? MISSING : formatIndian(h.units, 0),
            sub: `avg ${inr(h.average_cost, 2)}`,
          },
          {
            label: 'Uninvested cash',
            value: inr(h.cash, 2),
            sub: 'whole shares leave a remainder',
          },
          {
            label: 'Max drawdown',
            value: pct(d.max_drawdown),
            tone: 'bad',
            sub: d.recovered
              ? `recovered in ${sessionsToText(d.recovery_sessions)}`
              : 'not recovered',
          },
          { label: 'Charges', value: inr(h.charges), sub: 'brokerage across all installments' },
        ]}
      />

      {result.warnings.length > 0 && (
        <div className="p-3 xl:p-4">
          <Notice tone="warning">
            <TriangleAlert aria-hidden="true" />
            <div>
              <span className="font-medium">Check this data.</span> {result.warnings.join(' ')}
            </div>
          </Notice>
        </div>
      )}

      {/* The four views, as plain buttons drawn as underline tabs. */}
      <div className={TAB_STRIP}>
        {(
          [
            ['overview', 'Overview'],
            ['timing', 'Starting in a crisis'],
            ['compare', 'Comparisons'],
            ['detail', 'Detail'],
          ] as const
        ).map(([key, label]) => (
          <button
            key={key}
            type="button"
            onClick={() => setTab(key)}
            className={cn(
              'relative h-11 flex-none px-3 text-sm leading-5 font-medium whitespace-nowrap transition-colors md:h-9',
              'focus-visible:outline-ring focus-visible:outline-2 focus-visible:-outline-offset-4',
              'after:pointer-events-none after:absolute after:inset-x-0 after:-bottom-px after:h-0.5',
              tab === key ? 'text-foreground after:bg-brand' : 'text-text-2 hover:text-foreground'
            )}
          >
            {label}
          </button>
        ))}
      </div>

      {/* ── Overview ─────────────────────────────────────────────────── */}
      {tab === 'overview' && (
        <>
          <Panel className={STACKED} title="Value against what you put in">
            <div className={CHART}>
              <PortfolioLineChart series={valueSeries} height={340} format={(v) => inr(v)} />
            </div>
            <p className={cn(NOTE, INSET, 'pb-3')}>
              The grey line is money paid in. Wherever green sits below it, the holding was worth
              less than its cost.
            </p>
          </Panel>

          <div className={cn(SPLIT_XL, 'xl:grid-cols-2')}>
            <Panel title="Year by year">
              <ReportTable>
                <HeadRow>
                  <th className={th()}>Year</th>
                  <th className={th('right')}>Invested</th>
                  <th className={th('right')}>Value</th>
                  <th className={th('right')}>Gain</th>
                </HeadRow>
                <tbody>
                  {result.yearly.map((y) => (
                    <tr key={y.year} className={TBODY_ROW}>
                      <td className={cn(TD, 'font-mono')}>{y.year}</td>
                      <td className={tdNum}>{inr(y.invested_to_date)}</td>
                      <td className={tdNum}>{inr(y.value)}</td>
                      <td className={cn(tdNum, (y.gain ?? 0) >= 0 ? 'text-profit' : 'text-loss')}>
                        {inr(y.gain)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </ReportTable>
            </Panel>

            <Panel title="Month by month">
              <div className={CHART}>
                <MonthlyReturnsHeatmap
                  years={result.monthly_heatmap.years}
                  columns={result.monthly_heatmap.columns}
                  values={result.monthly_heatmap.values}
                />
              </div>
              <p className={cn(NOTE, INSET, 'pb-3')}>
                Market movement only — the installment paid in that month is subtracted, so this is
                not just a picture of your deposits.
              </p>
            </Panel>
          </div>
        </>
      )}

      {/* ── Timing ───────────────────────────────────────────────────── */}
      {tab === 'timing' && (
        <>
          {/* The crisis table beside the date chips from xl; the start-date heatmap beside
              every window from 87.5rem, where the six-column table fits its half. */}
          {(hasCrisis || result.sip_date_heatmap) && (
            <div
              className={cn(
                SPLIT_XL,
                hasCrisis && result.sip_date_heatmap && 'xl:grid-cols-[minmax(0,1fr)_360px]'
              )}
            >
              {result.crisis && result.crisis.periods.length > 0 && (
                <Panel title="Would starting in a crash have ruined it?">
                  <p className={cn('text-foreground py-3 text-sm leading-5', INSET)}>
                    Across{' '}
                    <span className="font-semibold">
                      <span className={FIG}>{result.crisis.summary.crises}</span> crises
                    </span>{' '}
                    your data covers, beginning the SIP{' '}
                    <span className="font-semibold">as the crash started</span> beat waiting for it
                    to end in <span className={FIG}>{result.crisis.summary.early_wins}</span> of
                    them
                    {result.crisis.summary.median_advantage !== null && (
                      <>
                        , by a median of{' '}
                        <span className={FIG}>
                          {signedPct(result.crisis.summary.median_advantage)}
                        </span>{' '}
                        XIRR
                      </>
                    )}
                    .
                  </p>
                  <ReportTable>
                    <HeadRow>
                      <th className={th()}>Crisis</th>
                      <th className={th('right')}>Market</th>
                      <th className={th('right')}>Started into it</th>
                      <th className={th('right')}>Waited for the end</th>
                      <th className={th('right')}>Difference</th>
                    </HeadRow>
                    <tbody>
                      {result.crisis.periods.map((c) => (
                        <tr key={c.key} className={TBODY_ROW}>
                          <td className={cn(TD, 'min-w-44')}>
                            <div>{c.label}</div>
                            <div className="text-text-3 text-xs leading-4">
                              {formatDate(c.crisis_start)} to {formatDate(c.crisis_end)}
                            </div>
                          </td>
                          <td className={cn(tdNum, (c.market_move ?? 0) < 0 && 'text-loss')}>
                            {signedPct(c.market_move, 1)}
                          </td>
                          <td className={tdNum}>
                            <div className="font-medium">{pct(c.started_into_it.xirr)}</div>
                            <div className="text-text-3 text-xs leading-4">
                              {inr(c.started_into_it.final_value)}
                            </div>
                          </td>
                          <td className={tdNum}>
                            <div className="font-medium">{pct(c.waited_for_the_end.xirr)}</div>
                            <div className="text-text-3 text-xs leading-4">
                              {inr(c.waited_for_the_end.final_value)}
                            </div>
                          </td>
                          <td
                            className={cn(
                              tdNum,
                              'font-medium',
                              c.starting_early_won ? 'text-profit' : 'text-text-2'
                            )}
                          >
                            {signedPct(c.xirr_advantage)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </ReportTable>
                  <p className={cn(NOTE, INSET, 'py-3')}>
                    Both columns run the same installment to the same end date, so only the start
                    moves. A SIP begun into a falling market spends the decline buying cheap units;
                    one begun after the recovery pays post-rebound prices from its first
                    installment. That is the opposite of the lumpsum intuition, which is exactly why
                    it is worth measuring rather than assuming. Crises your price history does not
                    fully cover are left out rather than reported from partial data.
                  </p>
                </Panel>
              )}
              {result.sip_date_heatmap && (
                <Panel title="Which date of the month?">
                  <div className={cn('flex flex-wrap gap-1 pt-3', INSET)}>
                    {result.sip_date_heatmap.days.map((day, i) => {
                      const v = result.sip_date_heatmap!.values[i]
                      const best = day === result.sip_date_heatmap!.best_day
                      return (
                        <div
                          key={day}
                          className={cn(
                            'w-16 rounded-sm border px-1 py-1 text-center font-mono text-xs tabular-nums',
                            best ? 'border-profit bg-profit-soft' : 'border-grid'
                          )}
                        >
                          <div className="text-text-2">{day}</div>
                          <div className="text-foreground font-medium">{pct(v, 1)}</div>
                        </div>
                      )
                    })}
                  </div>
                  <p className={cn(NOTE, INSET, 'py-3')}>
                    Best was the {result.sip_date_heatmap.best_day}th, worst the{' '}
                    {result.sip_date_heatmap.worst_day}th — a spread of{' '}
                    {pct(result.sip_date_heatmap.spread)}. Usually small enough that picking a date
                    you will not miss matters more than picking the best one.
                  </p>
                </Panel>
              )}
            </div>
          )}
          {(result.start_date_heatmap || hasRolling) && (
            <div
              className={cn(
                SPLIT_WIDE,
                result.start_date_heatmap && hasRolling && 'min-[87.5rem]:grid-cols-2'
              )}
            >
              {result.start_date_heatmap && (
                <Panel title="Would it have mattered when you started?">
                  <div className={CHART}>
                    <MonthlyReturnsHeatmap
                      years={result.start_date_heatmap.rows}
                      columns={result.start_date_heatmap.columns}
                      values={result.start_date_heatmap.values}
                    />
                  </div>
                  <p className={cn(NOTE, INSET, 'pb-3')}>
                    XIRR for a SIP begun in each month and held for each period. Columns that
                    flatten out to the right mean the start date stopped mattering once the horizon
                    was long enough.
                  </p>
                </Panel>
              )}
              {result.rolling_xirr && result.rolling_xirr.length > 0 && (
                <Panel title="Every window in history, not just this one">
                  <ReportTable>
                    <HeadRow>
                      <th className={th()}>Holding period</th>
                      <th className={th('right')}>Windows</th>
                      <th className={th('right')}>Worst</th>
                      <th className={th('right')}>Median</th>
                      <th className={th('right')}>Best</th>
                      <th className={th('right')}>Profitable</th>
                    </HeadRow>
                    <tbody>
                      {result.rolling_xirr.map((r) => (
                        <tr key={r.years} className={TBODY_ROW}>
                          <td className={TD}>
                            {r.years} year{r.years === 1 ? '' : 's'}
                          </td>
                          <td className={tdNum}>{formatIndian(r.windows, 0)}</td>
                          <td className={cn(tdNum, 'text-loss')}>{pct(r.worst)}</td>
                          <td className={cn(tdNum, 'font-medium')}>{pct(r.median)}</td>
                          <td className={cn(tdNum, 'text-profit')}>{pct(r.best)}</td>
                          <td className={tdNum}>{pct(r.positive_share, 0)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </ReportTable>
                  <p className={cn(NOTE, INSET, 'py-3')}>
                    A single headline XIRR is one draw from this distribution. The gap between worst
                    and best is what starting at a different time would have cost or gained you.
                  </p>
                </Panel>
              )}
            </div>
          )}
        </>
      )}

      {/* ── Comparisons ──────────────────────────────────────────────── */}
      {tab === 'compare' && (
        <>
          {/* The lumpsum beside the index SIP from xl; the frequencies beside the charges
              from 87.5rem, where the six-column table fits its half. */}
          {(result.lumpsum || hasBenchmark) && (
            <div className={cn(SPLIT_XL, result.lumpsum && hasBenchmark && 'xl:grid-cols-2')}>
              {result.lumpsum && (
                <Panel title="SIP against a lumpsum">
                  <StatStrip
                    cols={HALF_STRIP}
                    items={[
                      { label: 'SIP value', value: inr(result.lumpsum.sip_final_value) },
                      { label: 'Lumpsum value', value: inr(result.lumpsum.final_value) },
                      {
                        label: 'Difference',
                        value: inr(Math.abs(result.lumpsum.difference ?? 0)),
                        tone: result.lumpsum.sip_won ? 'good' : 'bad',
                        sub: result.lumpsum.sip_won ? 'SIP ahead' : 'lumpsum ahead',
                      },
                      { label: 'Lumpsum XIRR', value: pct(result.lumpsum.xirr) },
                    ]}
                  />
                  <p className={cn(NOTE, INSET, 'py-3')}>
                    The same total money put in on {result.lumpsum.entry_date} at{' '}
                    {inr(result.lumpsum.entry_price, 2)}. In a market that rose steadily, lumpsum
                    usually wins — money in earlier compounds longer. Shown either way rather than
                    only when it flatters the SIP.
                  </p>
                </Panel>
              )}
              {result.benchmark && !result.benchmark.error && (
                <Panel title={`Against a SIP into ${result.benchmark.symbol}`}>
                  <StatStrip
                    className="border-b-0"
                    cols={HALF_STRIP}
                    items={[
                      { label: `${request.symbol} XIRR`, value: pct(h.xirr) },
                      {
                        label: `${result.benchmark.symbol} XIRR`,
                        value: pct(result.benchmark.xirr),
                      },
                      {
                        label: 'Excess',
                        value: signedPct(result.benchmark.excess_xirr),
                        tone: result.benchmark.beat_benchmark ? 'good' : 'bad',
                      },
                      {
                        label: `${result.benchmark.symbol} value`,
                        value: inr(result.benchmark.headline?.final_value),
                      },
                    ]}
                  />
                </Panel>
              )}
            </div>
          )}
          <div className={cn(SPLIT_WIDE, result.charges && 'min-[87.5rem]:grid-cols-2')}>
            <Panel title="Would a different frequency have helped?">
              <ReportTable>
                <HeadRow>
                  <th className={th()}>Frequency</th>
                  <th className={th('right')}>Per installment</th>
                  <th className={th('right')}>Count</th>
                  <th className={th('right')}>Invested</th>
                  <th className={th('right')}>Value</th>
                  <th className={th('right')}>XIRR</th>
                </HeadRow>
                <tbody>
                  {result.frequency_comparison.map((f) => (
                    <tr
                      key={f.frequency}
                      className={cn(
                        TBODY_ROW,
                        f.frequency === result.request.frequency && cn(PICKED_ROW, 'font-medium')
                      )}
                    >
                      <td className={cn(TD, 'capitalize')}>{f.frequency}</td>
                      <td className={tdNum}>{inr(f.amount_per_installment)}</td>
                      <td className={tdNum}>{formatIndian(f.installments, 0)}</td>
                      <td className={tdNum}>{inr(f.invested)}</td>
                      <td className={tdNum}>{inr(f.final_value)}</td>
                      <td className={tdNum}>{pct(f.xirr)}</td>
                    </tr>
                  ))}
                </tbody>
              </ReportTable>
              <p className={cn(NOTE, INSET, 'py-3')}>
                Amounts are scaled so each frequency invests about the same per year — otherwise a
                weekly SIP simply invests four times as much and "wins" for a reason that has
                nothing to do with frequency.
              </p>
            </Panel>
            {result.charges && (
              <Panel title="What the charges cost you">
                <StatStrip
                  cols={WIDE_HALF_STRIP}
                  items={[
                    { label: 'Total charges', value: inr(result.charges.total) },
                    { label: 'Per installment', value: inr(result.charges.per_installment, 2) },
                    {
                      label: 'Drag',
                      value: pct(result.charges.drag),
                      sub: 'of everything paid in',
                    },
                    {
                      label: 'Model',
                      value: result.charges.exchange,
                      sub: result.charges.model.replace('_', ' '),
                    },
                  ]}
                />
                <div className={cn('flex flex-wrap gap-2 pt-3', INSET)}>
                  {Object.entries(result.charges.breakdown)
                    .filter(([k, v]) => k !== 'total' && v > 0)
                    .map(([k, v]) => (
                      <div
                        key={k}
                        className="border-line rounded-sm border px-2 py-1 text-xs leading-4"
                      >
                        <span className="text-text-2">{k.replace(/_/g, ' ')}</span>{' '}
                        <span className="text-foreground font-mono font-medium tabular-nums">
                          {inr(v, 2)}
                        </span>
                      </div>
                    ))}
                </div>
                <p className={cn(NOTE, INSET, 'py-3')}>
                  Charged on every installment, so they scale with how often you invest. They reduce
                  the units bought rather than appearing as a separate deduction — which is why a
                  higher-frequency SIP can cost more for the same yearly outlay.
                </p>
              </Panel>
            )}
          </div>
        </>
      )}

      {/* ── Detail ───────────────────────────────────────────────────── */}
      {tab === 'detail' && (
        <Panel className={STACKED} title="Every installment">
          <ReportTable>
            <HeadRow>
              <th className={th()}>#</th>
              <th className={th()}>Scheduled</th>
              <th className={th()}>Executed</th>
              <th className={th('right')}>Amount</th>
            </HeadRow>
            <tbody>
              {result.installments.map((i, n) => (
                <tr key={`${i.executed}-${n}`} className={TBODY_ROW}>
                  <td className={cn(TD, 'text-text-2 font-mono tabular-nums')}>{n + 1}</td>
                  <td className={cn(TD, 'whitespace-nowrap')}>{formatDate(i.requested)}</td>
                  <td
                    className={cn(
                      TD,
                      'whitespace-nowrap',
                      i.requested !== i.executed && 'text-warning'
                    )}
                  >
                    {formatDate(i.executed)}
                  </td>
                  <td className={tdNum}>{inr(i.amount)}</td>
                </tr>
              ))}
            </tbody>
          </ReportTable>
          <p className={cn(NOTE, INSET, 'py-3')}>
            Highlighted dates rolled forward because the scheduled day was a holiday or a weekend,
            which is what a broker actually does.
          </p>
        </Panel>
      )}
    </ToolPage>
  )
}
