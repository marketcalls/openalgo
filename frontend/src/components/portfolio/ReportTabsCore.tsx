/**
 * The Backtest Report's first eight tabs: the result itself, its returns and
 * risk, and how the holdings moved together. Each tab reads the one result the
 * builder left in the store; none of them fetches or computes anything new.
 */
import type { BacktestResponse } from '@/api/portfolio'
import { formatDate, formatIndian } from '@/lib/trading/format'
import { cn } from '@/lib/utils'
import { EoyChart } from './EoyChart'
import { MetricGuide } from './MetricGuide'
import { MonthlyReturnsHeatmap } from './MonthlyReturnsHeatmap'
import { PortfolioLineChart } from './PortfolioLineChart'
import {
  CorrelationHeatmap,
  CorrelationLegend,
  Footnote,
  HeadRow,
  ReportTable,
} from './ReportParts'
import { MISSING, money, num, pct } from './reportFormat'
import { Panel, PanelEmpty, StatStrip } from './ToolParts'
import { INSET, RULE, SPLIT_XL, STACKED, TBODY_ROW, TD, tdNum, th } from './toolClasses'
import { WeeklyReturnsHeatmap } from './WeeklyReturnsHeatmap'

type TabProps = { result: BacktestResponse }

/** Room around a chart inside its panel. */
const CHART = cn('py-3 xl:py-4', INSET)

export function OverviewTab({ result }: TabProps) {
  const lines = (
    [
      ['Brokerage', result.costs.brokerage],
      ['STT', result.costs.stt],
      ['Exchange txn charge', result.costs.exchange_txn],
      ['GST', result.costs.gst],
      ['SEBI charges', result.costs.sebi],
      ['Stamp duty', result.costs.stamp_duty],
      ['Slippage', result.costs.slippage],
    ] as const
  ).filter(([, v]) => v !== undefined)
  // Two columns of lines on a wide screen, read down the left then the right; one list below.
  const halves = [
    lines.slice(0, Math.ceil(lines.length / 2)),
    lines.slice(Math.ceil(lines.length / 2)),
  ]
  return (
    <Panel
      className={STACKED}
      title="What the trading cost"
      note="The real schedule, itemised. Note which line dominates, it is not brokerage, which is why zero-brokerage does not make rebalancing free."
    >
      <div className="divide-grid grid max-xl:divide-y xl:grid-cols-2">
        {halves.map((half) =>
          half.length > 0 ? (
            <ReportTable key={half[0][0]}>
              <tbody>
                {half.map(([k, v]) => (
                  <tr key={k} className={TBODY_ROW}>
                    <td className={cn(TD, 'text-text-2')}>{k}</td>
                    <td className={tdNum}>{money(v as number)}</td>
                  </tr>
                ))}
              </tbody>
            </ReportTable>
          ) : null
        )}
      </div>
      <div
        className={cn('divide-grid grid border-t border-line max-xl:divide-y xl:grid-cols-2', RULE)}
      >
        <ReportTable>
          <tbody>
            <tr className="font-medium">
              <td className={TD}>Total tax and charges</td>
              <td className={tdNum}>{money(result.costs.total)}</td>
            </tr>
          </tbody>
        </ReportTable>
        <ReportTable>
          <tbody>
            <tr className="text-text-2">
              <td className={TD}>
                Return given up ({(result.costs.turnover * 100).toFixed(1)}% turnover)
              </td>
              <td className={tdNum}>{pct(result.costs.drag)}</td>
            </tr>
          </tbody>
        </ReportTable>
      </div>
      <Footnote>
        Returns are price-only: broker history excludes dividends, so income is not counted here.
      </Footnote>
    </Panel>
  )
}

export function ReturnsTab({ result }: TabProps) {
  return (
    <Panel
      className={STACKED}
      title="Cumulative Returns"
      note={
        <>
          Value of {money(result.meta.initial_capital)} invested on {formatDate(result.meta.start)}
        </>
      }
    >
      <div className={CHART}>
        <PortfolioLineChart
          height={340}
          format={money}
          series={[
            { name: 'Portfolio', color: 'var(--foreground)', data: result.equity },
            ...(result.benchmark_equity.length > 1
              ? [
                  {
                    name: result.meta.benchmark ?? 'Benchmark',
                    color: 'var(--text-3)',
                    lineStyle: 'dashed' as const,
                    lineWidth: 1.5,
                    data: result.benchmark_equity,
                  },
                ]
              : []),
          ]}
        />
      </div>
    </Panel>
  )
}

export function StatsTab({ result }: TabProps) {
  const m = result.metrics
  const rows = [
    ['Annual Return (CAGR)', pct(m.cagr)],
    ['Annual Volatility', pct(m.volatility)],
    ['Sharpe Ratio', num(m.sharpe)],
    ['Sortino Ratio', num(m.sortino)],
    ['Calmar Ratio', num(m.calmar)],
    ['Max Drawdown', pct(m.max_drawdown)],
    ['Win Rate', pct(m.win_rate)],
    ['Best Day', pct(m.best_day)],
    ['Worst Day', pct(m.worst_day)],
    ['Value at Risk', pct(m.value_at_risk)],
    ['Conditional VaR', pct(m.cvar)],
    ['Ulcer Index', num(m.ulcer_index)],
    ['Recovery Factor', num(m.recovery_factor)],
    ['Tail Ratio', num(m.tail_ratio)],
    ['Skew', num(m.skew)],
    ['Kurtosis', num(m.kurtosis)],
    ['Alpha', num(m.alpha, 4)],
    ['Beta', num(m.beta)],
    ['Information Ratio', num(m.information_ratio)],
    ['Excess CAGR vs benchmark', pct(m.excess_cagr)],
  ]
  return (
    <>
      <Panel
        // A heading, as it was: it introduces the guide and the table under it.
        title={<h3>Understanding your results</h3>}
        note="What each number means, what good looks like, and where this portfolio landed."
      >
        <div className="pt-2">
          <MetricGuide metrics={{ ...m }} />
        </div>
      </Panel>
      {/* Twenty rows read as two columns of ten on a wide screen, one list below that. */}
      <div className={cn(SPLIT_XL, 'xl:grid-cols-2')}>
        {[rows.slice(0, 10), rows.slice(10)].map((half) => (
          <ReportTable key={half[0][0]}>
            <HeadRow>
              <th className={th()}>Metric</th>
              <th className={th('right')}>Value</th>
            </HeadRow>
            <tbody>
              {half.map(([k, v]) => (
                <tr key={k} className={TBODY_ROW}>
                  <td className={TD}>{k}</td>
                  <td className={tdNum}>{v}</td>
                </tr>
              ))}
            </tbody>
          </ReportTable>
        ))}
      </div>
    </>
  )
}

export function PnlTab({ result }: TabProps) {
  return (
    <Panel
      className={STACKED}
      title="Itemised P&L"
      note="Contribution is each holding's share of the portfolio return, so the column sums to the total. It differs from the holding's own return because of its weight."
    >
      <ReportTable>
        <HeadRow>
          <th className={th()}>Symbol</th>
          <th className={th('right')}>Invested</th>
          <th className={th('right')}>Net P&amp;L</th>
          <th className={th('right')}>Costs</th>
          <th className={th('right')}>Own Return</th>
          <th className={th('right')}>Contribution</th>
          <th className={th('right')}>Weight → Final</th>
        </HeadRow>
        <tbody>
          {result.items.map((it) => (
            <tr key={it.symbol} className={TBODY_ROW}>
              <td className={cn(TD, 'font-mono font-medium')}>{it.symbol}</td>
              <td className={tdNum}>{money(it.invested)}</td>
              <td className={cn(tdNum, it.net_pnl >= 0 ? 'text-profit' : 'text-loss')}>
                {money(it.net_pnl)}
              </td>
              <td className={cn(tdNum, 'text-text-2')}>{money(it.costs)}</td>
              <td className={tdNum}>{pct(it.symbol_return)}</td>
              <td className={cn(tdNum, 'font-medium')}>{pct(it.contribution_pct)}</td>
              <td className={cn(tdNum, 'text-text-2 whitespace-nowrap')}>
                {pct(it.weight_target, 1)} → {pct(it.weight_final, 1)}
              </td>
            </tr>
          ))}
        </tbody>
      </ReportTable>
    </Panel>
  )
}

export function CorrelationTab({ result }: TabProps) {
  return (
    <>
      <StatStrip
        cols="grid-cols-1 md:grid-cols-3"
        items={[
          {
            label: 'Average Correlation',
            value: num(result.correlation.average_pairwise),
            sub: 'between holdings',
          },
          {
            label: 'Diversification Ratio',
            value: num(result.diversification.diversification_ratio),
            sub: '1.0 means none at all',
          },
          {
            label: 'Largest Weight',
            value: pct(result.diversification.largest_weight, 1),
            sub: `HHI ${num(result.diversification.hhi, 3)}`,
          },
        ]}
      />
      <Panel
        className={STACKED}
        title="Correlation Heatmap"
        actions={<CorrelationLegend />}
        note="Red moves together, blue moves apart. Holdings that all move together are one bet wearing several names."
      >
        <div className={CHART}>
          <CorrelationHeatmap
            symbols={result.correlation.symbols}
            matrix={result.correlation.matrix}
          />
        </div>
      </Panel>
    </>
  )
}

export function DrawdownTab({ result }: TabProps) {
  const episodes = result.series.drawdown_episodes
  const hasEpisodes = Boolean(episodes && episodes.length > 0)
  return (
    <div className={cn(SPLIT_XL, hasEpisodes && 'xl:grid-cols-[minmax(0,1fr)_440px]')}>
      <Panel
        title="Drawdown"
        note="How far below the previous peak, and for how long. The shape matters more than the worst number."
      >
        <div className={CHART}>
          <PortfolioLineChart
            height={260}
            format={(v) => `${v.toFixed(2)}%`}
            series={[
              {
                name: 'Drawdown',
                color: 'var(--loss)',
                data: result.series.drawdown,
                area: true,
              },
            ]}
          />
        </div>
      </Panel>
      {episodes && episodes.length > 0 && (
        <Panel title="Worst Episodes">
          <ReportTable>
            <HeadRow>
              <th className={th()}>Start</th>
              <th className={th()}>Valley</th>
              <th className={th()}>Recovered</th>
              <th className={th('right')}>Days</th>
              <th className={th('right')}>Depth</th>
            </HeadRow>
            <tbody>
              {episodes.map((d) => (
                <tr key={`${d.start}-${d.valley}`} className={TBODY_ROW}>
                  <td className={cn(TD, 'whitespace-nowrap')}>{formatDate(d.start)}</td>
                  <td className={cn(TD, 'whitespace-nowrap')}>{formatDate(d.valley)}</td>
                  <td className={cn(TD, 'whitespace-nowrap')}>{formatDate(d.end)}</td>
                  <td className={tdNum}>{formatIndian(d.days, 0)}</td>
                  <td className={cn(tdNum, 'text-loss')}>{pct(d.depth)}</td>
                </tr>
              ))}
            </tbody>
          </ReportTable>
        </Panel>
      )}
    </div>
  )
}

export function PeriodReturnsTab({ result }: TabProps) {
  const s = result.series
  return (
    <>
      {s.yearly_returns && s.yearly_returns.length > 0 && (
        <div className={cn(SPLIT_XL, 'xl:grid-cols-[minmax(0,1fr)_520px]')}>
          <Panel
            title="EOY Returns vs Benchmark"
            note="One pair of bars per calendar year. The dashed red line is the portfolio's own average year. A run of ordinary years beside one spectacular one should read as exactly that."
          >
            <div className={CHART}>
              <EoyChart
                rows={s.yearly_returns}
                benchmarkLabel={result.meta.benchmark ?? 'Benchmark'}
                height={300}
              />
            </div>
          </Panel>

          <Panel
            title="Yearly Returns"
            note={`An investor lives through calendar years, not annualised averages, "did it beat the index this year" is the question actually asked of a portfolio.`}
          >
            <ReportTable>
              <HeadRow>
                <th className={th()}>Year</th>
                <th className={th('right')}>Portfolio</th>
                <th className={th('right')}>Benchmark</th>
                <th className={th('right')}>Difference</th>
                <th className={th('right')}>Multiplier</th>
                <th className={th('center')}>Won</th>
              </HeadRow>
              <tbody>
                {s.yearly_returns.map((y) => (
                  <tr key={y.year} className={TBODY_ROW}>
                    <td className={cn(TD, 'font-mono font-medium')}>{y.year}</td>
                    <td
                      className={cn(tdNum, (y.portfolio ?? 0) >= 0 ? 'text-profit' : 'text-loss')}
                    >
                      {pct(y.portfolio)}
                    </td>
                    <td className={cn(tdNum, 'text-text-2')}>{pct(y.benchmark)}</td>
                    <td
                      className={cn(
                        tdNum,
                        'font-medium',
                        (y.difference ?? 0) >= 0 ? 'text-profit' : 'text-loss'
                      )}
                    >
                      {y.difference === null || y.difference === undefined
                        ? MISSING
                        : `${y.difference >= 0 ? '+' : ''}${(y.difference * 100).toFixed(2)}%`}
                    </td>
                    <td className={cn(tdNum, 'text-text-2')}>
                      {y.multiplier === null || y.multiplier === undefined
                        ? MISSING
                        : `${y.multiplier.toFixed(2)}x`}
                    </td>
                    <td
                      className={cn(
                        TD,
                        'text-center font-mono font-semibold',
                        y.won ? 'text-profit' : 'text-loss'
                      )}
                    >
                      {y.won === undefined ? '' : y.won ? '+' : '-'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </ReportTable>
          </Panel>
        </div>
      )}
      {(s.monthly_returns || s.weekly_returns.length > 0) && (
        <div
          className={cn(
            SPLIT_XL,
            s.monthly_returns && s.weekly_returns.length > 0 && 'xl:grid-cols-2'
          )}
        >
          {s.monthly_returns && (
            <Panel
              title="Monthly Returns"
              note="A run of bad months is what makes people abandon a strategy, and an annualised number cannot show one."
            >
              <div className={CHART}>
                <MonthlyReturnsHeatmap
                  years={s.monthly_returns.years}
                  columns={s.monthly_returns.columns}
                  values={s.monthly_returns.values}
                />
              </div>
            </Panel>
          )}
          {s.weekly_returns.length > 0 && (
            <Panel title="Weekly Returns" note="Select a year to see every week.">
              <div className={CHART}>
                <WeeklyReturnsHeatmap series={s.weekly_returns} />
              </div>
            </Panel>
          )}
        </div>
      )}
      {s.seasonality && (
        <StatStrip
          cols="grid-cols-2 md:grid-cols-3 xl:grid-cols-6"
          items={[
            { label: 'Best Month', value: pct(s.seasonality.best_month), tone: 'good' },
            { label: 'Worst Month', value: pct(s.seasonality.worst_month), tone: 'bad' },
            { label: 'Avg Up Month', value: pct(s.seasonality.avg_up_month), tone: 'good' },
            { label: 'Avg Down Month', value: pct(s.seasonality.avg_down_month), tone: 'bad' },
            { label: 'Win Months', value: pct(s.seasonality.win_months, 0) },
            { label: 'Win Quarters', value: pct(s.seasonality.win_quarters, 0) },
          ]}
        />
      )}
      {s.return_quantiles && s.return_quantiles.length > 0 && (
        <Panel
          className={STACKED}
          title="Return Quantiles"
          note="How the spread narrows with holding period. The share of periods that ended down is the practical read."
        >
          <ReportTable>
            <HeadRow>
              <th className={th()}>Period</th>
              <th className={th('right')}>n</th>
              <th className={th('right')}>Worst</th>
              <th className={th('right')}>25%</th>
              <th className={th('right')}>Median</th>
              <th className={th('right')}>75%</th>
              <th className={th('right')}>Best</th>
              <th className={th('right')}>Ended down</th>
            </HeadRow>
            <tbody>
              {s.return_quantiles.map((q) => (
                <tr key={q.period} className={TBODY_ROW}>
                  <td className={cn(TD, 'font-medium')}>{q.period}</td>
                  <td className={cn(tdNum, 'text-text-2')}>{formatIndian(q.count, 0)}</td>
                  <td className={cn(tdNum, 'text-loss')}>{pct(q.min)}</td>
                  <td className={tdNum}>{pct(q.q1)}</td>
                  <td className={cn(tdNum, 'font-medium')}>{pct(q.median)}</td>
                  <td className={tdNum}>{pct(q.q3)}</td>
                  <td className={cn(tdNum, 'text-profit')}>{pct(q.max)}</td>
                  <td className={tdNum}>{pct(q.negative_share, 0)}</td>
                </tr>
              ))}
            </tbody>
          </ReportTable>
        </Panel>
      )}
    </>
  )
}

export function RollingTab({ result }: TabProps) {
  const rolling = result.series.rolling
  if (!rolling) {
    return (
      <div className={STACKED}>
        <PanelEmpty>Not enough history for a rolling window over this period.</PanelEmpty>
      </div>
    )
  }
  return (
    <div className={cn(SPLIT_XL, 'xl:grid-cols-2')}>
      <Panel
        title={`Rolling Sharpe (${rolling.window} sessions)`}
        note="A flattering full-period Sharpe can hide one that has been deteriorating for a year."
      >
        <div className={CHART}>
          <PortfolioLineChart
            height={240}
            format={(v) => v.toFixed(2)}
            series={[
              {
                name: 'Rolling Sharpe',
                color: 'var(--foreground)',
                lineWidth: 1.5,
                data: rolling.sharpe,
              },
            ]}
          />
        </div>
      </Panel>
      <Panel title="Rolling Volatility">
        <div className={CHART}>
          <PortfolioLineChart
            height={240}
            format={(v) => `${(v * 100).toFixed(1)}%`}
            series={[
              {
                name: 'Rolling Volatility',
                color: 'var(--foreground)',
                lineWidth: 1.5,
                data: rolling.volatility,
              },
            ]}
          />
        </div>
      </Panel>
    </div>
  )
}
