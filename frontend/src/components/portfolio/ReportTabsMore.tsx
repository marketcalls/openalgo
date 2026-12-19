/**
 * The Backtest Report's last seven tabs: other rebalancing rules, robustness,
 * what was held, how the holdings cluster, attribution, crises and the health
 * grade. Each reads the one result the builder left in the store.
 */
import type { BacktestResponse } from '@/api/portfolio'
import { Badge } from '@/components/ui/badge'
import { healthGradeTone } from '@/lib/portfolioRequest'
import { formatDate, formatIndian } from '@/lib/trading/format'
import { cn } from '@/lib/utils'
import { AllocationChart } from './AllocationChart'
import { CrisisChart } from './CrisisChart'
import { PortfolioLineChart } from './PortfolioLineChart'
import { Footnote, HeadRow, ReportTable } from './ReportParts'
import { MISSING, money, num, pct } from './reportFormat'
import { Panel, PanelEmpty, ScoreBar, StatStrip } from './ToolParts'
import {
  INSET,
  MICRO,
  PICKED_ROW,
  RULE,
  SPLIT_XL,
  STACKED,
  TBODY_ROW,
  TD,
  tdNum,
  th,
} from './toolClasses'

type TabProps = { result: BacktestResponse }

/** Room around a chart inside its panel. */
const CHART = cn('py-3 xl:py-4', INSET)

/** The other rules: neutral, told apart by their dash rather than by a hue. */
const OTHER_RULE_LINES = ['dashed', 'dotted'] as const

/** Rows stacked on hairlines inside a panel. */
const ROWS = cn('divide-y divide-line *:[--tw-border-style:var(--rule-style)]')

export function CompareTab({ result }: TabProps) {
  const sweep = result.rebalancing_sweep
  // The run's own rule is drawn in ink at 2px; every other rule is a thinner neutral line.
  const ownRule = sweep.variants.find(
    (v) => v.rule === result.meta.rule && v.drift_band === result.meta.drift_band
  )?.label
  return (
    <>
      <StatStrip
        cols="grid-cols-1 md:grid-cols-2"
        items={[
          {
            label: 'Best Risk-Adjusted',
            value: sweep.best_by_sharpe ?? MISSING,
            sub: 'highest Sharpe',
            tone: 'good',
          },
          {
            label: 'Highest Return',
            value: sweep.best_by_return ?? MISSING,
            sub: 'often not the same thing',
          },
        ]}
      />

      <Panel
        className={STACKED}
        title="Rebalancing Comparison"
        note="The same holdings under every rule. Trading more is not better - watch the cost drag column against what the extra trades bought."
      >
        <ReportTable>
          <HeadRow>
            <th className={th()}>Rule</th>
            <th className={th('right')}>Total</th>
            <th className={th('right')}>CAGR</th>
            <th className={th('right')}>Sharpe</th>
            <th className={th('right')}>Max DD</th>
            <th className={th('right')}>Cost drag</th>
            <th className={th('right')}>Turnover</th>
            <th className={th('right')}>Rebalances</th>
          </HeadRow>
          <tbody>
            {sweep.variants.map((v) => {
              const bestSharpe = v.label === sweep.best_by_sharpe
              return (
                <tr key={v.label} className={cn(TBODY_ROW, bestSharpe && PICKED_ROW)}>
                  <td className={cn(TD, 'font-medium whitespace-nowrap')}>
                    {v.label}
                    {bestSharpe && (
                      <Badge variant="accent" className="ml-2">
                        best
                      </Badge>
                    )}
                  </td>
                  <td className={tdNum}>{pct(v.total_return)}</td>
                  <td className={tdNum}>{pct(v.cagr)}</td>
                  <td className={cn(tdNum, 'font-medium')}>{num(v.sharpe)}</td>
                  <td className={cn(tdNum, 'text-loss')}>{pct(v.max_drawdown)}</td>
                  <td className={cn(tdNum, 'text-warning')}>{pct(v.cost_drag, 3)}</td>
                  <td className={cn(tdNum, 'text-text-2')}>{pct(v.turnover, 0)}</td>
                  <td className={cn(tdNum, 'text-text-2')}>{v.rebalances}</td>
                </tr>
              )
            })}
          </tbody>
        </ReportTable>
      </Panel>

      <Panel
        className={STACKED}
        title="Equity Curves"
        note="On one axis, because the difference between two schedules is usually invisible in their headline returns."
      >
        <div className={CHART}>
          <PortfolioLineChart
            height={320}
            format={money}
            series={Object.entries(sweep.curves).map(([label, data], i) =>
              label === ownRule
                ? { name: label, color: 'var(--foreground)', lineWidth: 2, data }
                : {
                    name: label,
                    color: 'var(--text-3)',
                    lineWidth: 1.5,
                    lineStyle: OTHER_RULE_LINES[i % OTHER_RULE_LINES.length],
                    data,
                  }
            )}
          />
        </div>
      </Panel>
    </>
  )
}

export function RobustnessTab({ result }: TabProps) {
  const wf = result.walk_forward
  const mc = result.monte_carlo
  return (
    <>
      <Footnote className={cn('text-text-2 text-sm leading-5', STACKED)}>
        A single backtest answers “what happened”. These answer whether it would have held on
        windows you did not pick, and how much was luck.
      </Footnote>

      {wf.summary ? (
        <StatStrip
          items={[
            {
              label: 'Windows Positive',
              value: pct(wf.summary.positive_share, 0),
              sub: `of ${wf.summary.count} rolling windows`,
              tone: wf.summary.positive_share > 0.7 ? 'good' : undefined,
            },
            {
              label: 'Median Window',
              value: pct(wf.summary.median),
              sub: `${wf.summary.window_years}y windows`,
            },
            { label: 'Best', value: pct(wf.summary.best), tone: 'good' },
            { label: 'Worst', value: pct(wf.summary.worst), tone: 'bad' },
          ]}
        />
      ) : null}

      <div className={cn(SPLIT_XL, 'xl:grid-cols-2')}>
        {wf.summary ? (
          <Panel
            title="Walk-Forward Windows"
            note="The spread is the point, not the average. A strategy whose whole result came from one exceptional stretch looks very different here from one that worked repeatedly."
          >
            <div className="max-h-80 overflow-y-auto">
              <table className="w-full text-sm leading-5">
                <thead className="bg-surface sticky top-0">
                  <tr className={cn('border-b border-line', RULE)}>
                    <th className={th()}>Window</th>
                    <th className={th('right')}>Return</th>
                    <th className={th('right')}>CAGR</th>
                    <th className={th('right')}>Max DD</th>
                  </tr>
                </thead>
                <tbody>
                  {wf.windows.map((w) => (
                    <tr key={w.start} className={TBODY_ROW}>
                      <td className={cn(TD, 'text-text-2 text-xs whitespace-nowrap')}>
                        {formatDate(w.start)} → {formatDate(w.end)}
                      </td>
                      <td className={cn(tdNum, w.total_return >= 0 ? 'text-profit' : 'text-loss')}>
                        {pct(w.total_return)}
                      </td>
                      <td className={tdNum}>{pct(w.cagr)}</td>
                      <td className={cn(tdNum, 'text-loss')}>{pct(w.max_drawdown)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Panel>
        ) : (
          <PanelEmpty>{wf.note ?? 'Not enough history for walk-forward.'}</PanelEmpty>
        )}

        {mc.paths > 0 && mc.cagr ? (
          <Panel
            title={`Monte Carlo, ${formatIndian(mc.paths, 0)} paths`}
            note="Block bootstrap, not independent days: drawing single days destroys volatility clustering and makes drawdowns look far milder than markets produce. Seeded, so the risk numbers do not change each time you look at them."
          >
            <StatStrip
              className="mt-2 border-t"
              cols="grid-cols-1 md:grid-cols-3"
              items={[
                {
                  label: 'Probability of Loss',
                  value: pct(mc.probability_of_loss, 1),
                  sub: 'of resampled paths ended down',
                },
                {
                  label: 'Median CAGR',
                  value: pct(mc.cagr.median),
                  sub: `5th-95th: ${pct(mc.cagr.p05)} to ${pct(mc.cagr.p95)}`,
                },
                {
                  label: 'Worst Drawdown Seen',
                  value: pct(mc.worst_drawdown_seen),
                  sub: 'across all paths',
                  tone: 'bad',
                },
              ]}
            />

            <ReportTable>
              <HeadRow>
                <th className={th()}>Outcome</th>
                <th className={th('right')}>5%</th>
                <th className={th('right')}>25%</th>
                <th className={th('right')}>Median</th>
                <th className={th('right')}>75%</th>
                <th className={th('right')}>95%</th>
              </HeadRow>
              <tbody>
                {(
                  [
                    { label: 'Total return', band: mc.total_return },
                    { label: 'CAGR', band: mc.cagr },
                    { label: 'Max drawdown', band: mc.max_drawdown },
                  ] as const
                ).map(({ label, band }) =>
                  band ? (
                    <tr key={label} className={TBODY_ROW}>
                      <td className={TD}>{label}</td>
                      {(['p05', 'p25', 'median', 'p75', 'p95'] as const).map((k) => (
                        <td key={k} className={tdNum}>
                          {pct(band[k])}
                        </td>
                      ))}
                    </tr>
                  ) : null
                )}
              </tbody>
            </ReportTable>
          </Panel>
        ) : (
          <PanelEmpty>{mc.note ?? 'Not enough history for Monte Carlo.'}</PanelEmpty>
        )}
      </div>
    </>
  )
}

export function AllocationTab({ result }: TabProps) {
  return (
    <div className={cn(SPLIT_XL, 'xl:grid-cols-[minmax(0,1fr)_440px]')}>
      <Panel
        title="Portfolio Allocation Over Time"
        note="What you actually held, session by session. Bands widen as winners run and snap back on each rebalance. A portfolio left alone stops being the one you chose."
      >
        <div className={CHART}>
          <AllocationChart
            dates={result.allocation.dates}
            symbols={result.allocation.symbols}
            series={result.allocation.series}
            average={result.allocation.average}
            height={320}
          />
        </div>
      </Panel>

      <Panel
        title="Target versus Realised"
        note="The average weight actually held differs from the target whenever the portfolio was allowed to drift."
      >
        <ReportTable>
          <HeadRow>
            <th className={th()}>Symbol</th>
            <th className={th('right')}>Target</th>
            <th className={th('right')}>Average held</th>
            <th className={th('right')}>Final</th>
            <th className={th('right')}>Drift</th>
          </HeadRow>
          <tbody>
            {result.items.map((it) => {
              const avg = result.allocation.average[it.symbol] ?? 0
              return (
                <tr key={it.symbol} className={TBODY_ROW}>
                  <td className={cn(TD, 'font-mono font-medium')}>{it.symbol}</td>
                  <td className={cn(tdNum, 'text-text-2')}>{pct(it.weight_target, 1)}</td>
                  <td className={tdNum}>{pct(avg, 1)}</td>
                  <td className={tdNum}>{pct(it.weight_final, 1)}</td>
                  <td
                    className={cn(
                      tdNum,
                      'font-medium',
                      Math.abs(it.weight_final - it.weight_target) > 0.05
                        ? 'text-warning'
                        : 'text-text-2'
                    )}
                  >
                    {`${it.weight_final - it.weight_target >= 0 ? '+' : ''}${((it.weight_final - it.weight_target) * 100).toFixed(1)}pp`}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </ReportTable>
      </Panel>
    </div>
  )
}

export function StructureTab({ result }: TabProps) {
  const st = result.structure
  return (
    <>
      <StatStrip
        cols="grid-cols-1 md:grid-cols-3"
        items={[
          {
            label: 'Effective Bets',
            value: String(st.effective_bets),
            sub: `from ${result.items.length} holdings`,
          },
          {
            label: 'Largest Cluster',
            value: pct(st.largest_cluster_weight, 1),
            sub: 'moves as one position',
            tone: st.largest_cluster_weight > 0.5 ? 'bad' : undefined,
          },
          {
            label: 'Funds vs Stocks',
            value: `${pct(st.instrument_classes.fund ?? 0, 0)} / ${pct(
              st.instrument_classes.stock ?? 0,
              0
            )}`,
            sub: st.instrument_class_basis,
          },
        ]}
      />

      <Panel
        className={STACKED}
        title="Co-movement Clusters"
        note={
          <>
            Holdings correlated above {st.threshold} are grouped: they behave as one position,
            whatever their names or sectors say. A shock to any member hits the whole cluster.
          </>
        }
      >
        <div className={ROWS}>
          {st.clusters.map((c) => (
            <div key={c.id} className={cn('py-3', INSET)}>
              <div className="flex items-center justify-between">
                <span className="text-foreground text-sm font-medium">
                  {c.independent ? 'Independent holding' : `Cluster ${c.id}`}
                </span>
                <span className="font-mono text-sm tabular-nums">{pct(c.weight, 1)}</span>
              </div>
              <div className="bg-raised mt-1.5 h-1 w-full overflow-hidden rounded-full">
                <div
                  className={cn('h-full rounded-full', c.independent ? 'bg-profit' : 'bg-warning')}
                  style={{ width: `${Math.min(c.weight * 100, 100)}%` }}
                />
              </div>
              <div className="mt-2 flex flex-wrap gap-1.5">
                {c.members.map((m) => (
                  <Badge key={m} variant="secondary" className="font-mono">
                    {m}
                  </Badge>
                ))}
              </div>
            </div>
          ))}
        </div>
      </Panel>

      <PanelEmpty className={STACKED}>{st.sector_note}</PanelEmpty>
    </>
  )
}

export function AttributionTab({ result }: TabProps) {
  const at = result.attribution
  if (!at.available) {
    return (
      <PanelEmpty className={STACKED}>{at.reason ?? 'Attribution needs a benchmark.'}</PanelEmpty>
    )
  }
  return (
    <>
      <StatStrip
        items={[
          {
            label: 'Excess vs Benchmark',
            value: pct(at.excess_return),
            sub: 'what has to be explained',
            tone: (at.excess_return ?? 0) >= 0 ? 'good' : 'bad',
          },
          {
            label: 'Selection',
            value: pct(at.selection_effect),
            sub: 'were these the right things to own',
          },
          {
            label: 'Allocation',
            value: pct(at.allocation_effect),
            sub: 'did the weighting help',
          },
          {
            label: 'Trading costs',
            value: pct(at.cost_effect),
            sub: 'net return versus gross',
          },
        ]}
      />

      <div className={cn(SPLIT_XL, 'xl:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]')}>
        <Panel
          title="How it splits"
          note="Selection is an equal-weighted basket of the same holdings against the benchmark: the picks, with sizing removed. Allocation is the realized gross portfolio against that basket. Trading costs bridge gross to net. Together they sum to the net excess."
        >
          <ReportTable>
            <tbody>
              {[
                ['Portfolio', at.portfolio_return],
                ['Equal-weighted basket', at.equal_weight_return],
                ['Benchmark', at.benchmark_return],
              ].map(([label, v]) => (
                <tr key={label as string} className={TBODY_ROW}>
                  <td className={cn(TD, 'text-text-2')}>{label}</td>
                  <td className={tdNum}>{pct(v as number)}</td>
                </tr>
              ))}
            </tbody>
          </ReportTable>
        </Panel>

        <Panel
          title="Contribution by Holding"
          note="Each holding's share of the out- or under-performance, not its standalone result, the column sums to the excess."
        >
          {(at.holdings ?? []).length > 0 ? (
            <ReportTable>
              <HeadRow>
                <th className={th()}>Symbol</th>
                <th className={th('right')}>Weight</th>
                <th className={th('right')}>Own return</th>
                <th className={th('right')}>vs benchmark</th>
                <th className={th('right')}>Contribution</th>
              </HeadRow>
              <tbody>
                {(at.holdings ?? []).map((h) => (
                  <tr key={h.symbol} className={TBODY_ROW}>
                    <td className={cn(TD, 'font-mono font-medium')}>{h.symbol}</td>
                    <td className={cn(tdNum, 'text-text-2')}>{pct(h.weight, 1)}</td>
                    <td className={tdNum}>{pct(h.return)}</td>
                    <td className={cn(tdNum, h.vs_benchmark >= 0 ? 'text-profit' : 'text-loss')}>
                      {h.vs_benchmark >= 0 ? '+' : ''}
                      {(h.vs_benchmark * 100).toFixed(2)}%
                    </td>
                    <td
                      className={cn(
                        tdNum,
                        'font-medium',
                        h.contribution >= 0 ? 'text-profit' : 'text-loss'
                      )}
                    >
                      {h.contribution >= 0 ? '+' : ''}
                      {(h.contribution * 100).toFixed(2)}%
                    </td>
                  </tr>
                ))}
              </tbody>
            </ReportTable>
          ) : (
            <PanelEmpty>{at.holdings_reason}</PanelEmpty>
          )}
        </Panel>
      </div>

      <Footnote>{at.method}</Footnote>
    </>
  )
}

export function CrisisTab({ result }: TabProps) {
  const cr = result.crisis
  return (
    <>
      {cr.summary && (
        <StatStrip
          items={[
            {
              label: 'Average Return',
              value: pct(cr.summary.average_return),
              sub: `across ${cr.summary.count} periods`,
            },
            {
              label: 'Hit Rate',
              value: pct(cr.summary.hit_rate, 0),
              sub: 'beat the benchmark',
            },
            { label: 'Worst Crisis', value: pct(cr.summary.worst), tone: 'bad' },
            { label: 'Best Period', value: pct(cr.summary.best), tone: 'good' },
          ]}
        />
      )}

      {cr.summary?.by_scope && (
        <div className={cn('grid border-b border-line md:grid-cols-2', RULE)}>
          {Object.entries(cr.summary.by_scope).map(([scope, v], i) => (
            <div
              key={scope}
              className={cn(
                'py-3',
                INSET,
                i > 0 && 'border-line max-md:border-t md:border-l',
                RULE
              )}
            >
              <div className={MICRO}>{scope === 'india' ? 'Domestic events' : 'Global shocks'}</div>
              <div className="mt-1 flex items-baseline gap-4">
                <span className="text-foreground font-mono text-lg leading-6 font-medium tabular-nums">
                  {pct(v.average_return)}
                </span>
                <span className="text-text-2 text-sm">
                  hit rate {pct(v.hit_rate, 0)} over {v.count}
                </span>
              </div>
            </div>
          ))}
        </div>
      )}

      <Panel
        className={STACKED}
        title="Crisis Period Summary"
        note="How the portfolio held up when it mattered, against the benchmark over the same window. Recoveries are included on purpose, a crashes-only view flatters anything defensive."
      >
        <div className={CHART}>
          <CrisisChart periods={cr.periods} />
        </div>
      </Panel>

      <Panel className={STACKED}>
        <ReportTable>
          <HeadRow>
            <th className={th()}>Period</th>
            <th className={th()}>Scope</th>
            <th className={th()}>Window</th>
            <th className={th('right')}>Portfolio</th>
            <th className={th('right')}>Benchmark</th>
            <th className={th('right')}>Excess</th>
          </HeadRow>
          <tbody>
            {cr.periods.map((c) => (
              <tr key={c.key} className={TBODY_ROW}>
                <td className={cn(TD, 'min-w-48')}>
                  <div className="font-medium">{c.label}</div>
                  {c.note && <div className="text-text-2 text-xs leading-4">{c.note}</div>}
                </td>
                <td className={cn(TD, 'text-text-2 text-xs')}>
                  {c.scope === 'india' ? 'Domestic' : 'Global'}
                  {c.partial && <span className="text-warning ml-1">partial</span>}
                </td>
                <td className={cn(TD, 'text-text-2 text-xs whitespace-nowrap')}>
                  {formatDate(c.start)} → {formatDate(c.end)}
                  {c.days ? (
                    <div>
                      {c.days} days
                      {c.sessions ? ` · ${c.sessions} sessions` : ''}
                    </div>
                  ) : null}
                </td>
                <td className={cn(tdNum, (c.portfolio ?? 0) >= 0 ? 'text-profit' : 'text-loss')}>
                  {pct(c.portfolio)}
                </td>
                <td className={cn(tdNum, 'text-text-2')}>{pct(c.benchmark)}</td>
                <td
                  className={cn(
                    tdNum,
                    'font-medium',
                    (c.excess ?? 0) >= 0 ? 'text-profit' : 'text-loss'
                  )}
                >
                  {c.excess === null
                    ? MISSING
                    : `${c.excess >= 0 ? '+' : ''}${(c.excess * 100).toFixed(2)}%`}
                </td>
              </tr>
            ))}
          </tbody>
        </ReportTable>
      </Panel>
    </>
  )
}

export function HealthTab({ result }: TabProps) {
  const health = result.health
  const tone = healthGradeTone(health.grade)
  return (
    <Panel
      className={STACKED}
      title="Portfolio Health"
      note="Every pillar shows the inputs it read, the formula it applied and the weight it carried, so you can disagree with the grade and see exactly where."
    >
      <div className={cn(SPLIT_XL, 'border-b-0 xl:grid-cols-[280px_minmax(0,1fr)]')}>
        <div
          className={cn('flex flex-wrap items-baseline gap-x-4 gap-y-1 py-3 xl:flex-col', INSET)}
        >
          <div
            className={cn(
              'font-mono text-5xl leading-none font-semibold tabular-nums',
              tone === 'good' ? 'text-profit' : tone === 'bad' ? 'text-loss' : 'text-text-2'
            )}
          >
            {health.grade ?? MISSING}
          </div>
          <div className="text-text-2 font-mono text-2xl tabular-nums">
            {health.score ?? MISSING}/100
          </div>
          {health.unmeasured.length > 0 && (
            <div className="text-text-2 text-xs leading-4">
              {health.unmeasured.join(', ')} could not be measured and were left out rather than
              scored zero
            </div>
          )}
        </div>

        <div className={ROWS}>
          {health.pillars.map((p) => (
            <div key={p.key} className={cn('py-3', INSET)}>
              <div className="flex items-center justify-between gap-4">
                <span className="text-foreground text-sm font-medium">{p.label}</span>
                <span className="text-text-2 font-mono text-xs tabular-nums">
                  {p.score === null ? 'not measured' : `${p.score}/100`}
                  {p.effective_weight > 0 &&
                    ` · ${(p.effective_weight * 100).toFixed(0)}% of grade`}
                </span>
              </div>
              {p.score !== null && <ScoreBar className="mt-2" score={p.score} />}
              <p className="text-foreground mt-2 text-sm leading-5">{p.comment}</p>
              <p className="text-text-2 mt-1 text-xs leading-4">
                <span className="font-medium">Formula: </span>
                {p.formula}
              </p>
              <p className="bg-raised text-text-2 mt-1.5 rounded-sm px-2 py-1 font-mono text-xs leading-4 break-all">
                {JSON.stringify(p.inputs)}
              </p>
            </div>
          ))}
        </div>
      </div>
    </Panel>
  )
}
