/**
 * Portfolio Analyzer — the account you actually hold, not one you typed in.
 *
 * The backtester answers "what would this allocation have done". This answers
 * "what am I holding, and is it any good": live weights from the broker, then
 * the same health, risk and crisis analysis run over them.
 *
 * The distinction the page has to keep making is that historical figures
 * describe *today's* holdings run over past prices, not the account's own
 * performance — the broker says what is held now, never when it was bought.
 * Stated plainly rather than left for the reader to assume the stronger claim.
 */
import { CircleAlert, TriangleAlert } from 'lucide-react'
import { useState } from 'react'
import { analyseHoldings, type HoldingsAnalysis, type PriceSource } from '@/api/portfolio'
import { CrisisChart } from '@/components/portfolio/CrisisChart'
import { CorrelationLegend, HeadRow, ReportTable } from '@/components/portfolio/ReportParts'
import { correlationColour, MISSING } from '@/components/portfolio/reportFormat'
import {
  Notice,
  Panel,
  ScoreBar,
  StatStrip,
  ToolHeader,
  ToolPage,
} from '@/components/portfolio/ToolParts'
import {
  FIELD,
  INSET,
  MICRO,
  NOTE,
  RULE,
  SELECT_FIELD_SM,
  SPLIT_XL,
  STACKED,
  TBODY_ROW,
  TD,
  tdNum,
  th,
} from '@/components/portfolio/toolClasses'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { healthGradeTone } from '@/lib/portfolioRequest'
import { formatIndian } from '@/lib/trading/format'
import { cn } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'

const inr = (v: number) => `₹${formatIndian(v, 2)}`
const pct = (v: number | null | undefined, dp = 2) =>
  v === null || v === undefined ? MISSING : `${formatIndian(v * 100, dp)}%`
const num = (v: number | null | undefined, dp = 2) =>
  v === null || v === undefined ? MISSING : formatIndian(v, dp)

/** A column the phone folds into the Symbol and P&L cells of the Holdings table. */
const PHONE_HIDDEN = 'max-md:hidden'

/** A holding's weight, in the warning tone above 30% of the account. */
function HoldingWeight({ weight, className }: { weight: number; className?: string }) {
  return (
    <span
      className={cn(
        'rounded-sm px-1.5 py-0.5 font-mono text-xs tabular-nums',
        weight > 0.3 ? 'bg-warning-soft text-warning' : 'text-text-2',
        className
      )}
    >
      {pct(weight, 1)}
    </span>
  )
}

export default function PortfolioAnalyzer() {
  const { apiKey } = useAuthStore()
  const [lookback, setLookback] = useState(365)
  const [source, setSource] = useState<PriceSource>('db')
  const [result, setResult] = useState<HoldingsAnalysis | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const run = async () => {
    if (!apiKey) {
      setError('No API key found. Generate one on the API Key page.')
      return
    }
    setBusy(true)
    setError(null)
    try {
      const res = await analyseHoldings({
        apikey: apiKey,
        lookback_days: lookback,
        benchmark: 'NIFTY',
        source,
      })
      if (res.status !== 'success') throw new Error(res.message || 'analysis failed')
      setResult(res)
    } catch (err: unknown) {
      const e = err as { response?: { data?: { message?: unknown } }; message?: string }
      const msg = e.response?.data?.message ?? e.message ?? 'analysis failed'
      setError(typeof msg === 'string' ? msg : JSON.stringify(msg))
      setResult(null)
    } finally {
      setBusy(false)
    }
  }

  const s = result?.summary
  const health = result?.analysis?.health
  const m = result?.analysis?.metrics

  return (
    <ToolPage>
      <ToolHeader
        title="Portfolio Analyzer"
        description="Your live holdings, graded: concentration, co-movement, drawdown resilience and how they behaved in past crises."
        actions={
          <div className="flex w-full flex-wrap items-end gap-2 md:w-auto">
            <div className="min-w-0 flex-1 space-y-1.5 md:flex-none">
              <Label className={MICRO}>Lookback (days)</Label>
              <Input
                className={cn(FIELD, 'text-right font-mono md:h-8 md:w-28')}
                type="number"
                value={lookback}
                onChange={(e) => setLookback(Number(e.target.value))}
              />
            </div>
            <div className="min-w-0 flex-1 space-y-1.5 md:flex-none">
              <Label className={MICRO}>Data source</Label>
              <Select value={source} onValueChange={(v) => setSource(v as PriceSource)}>
                <SelectTrigger className={cn(SELECT_FIELD_SM, 'md:w-40')}>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="db">Historify (local)</SelectItem>
                  <SelectItem value="api">Broker API</SelectItem>
                </SelectContent>
              </Select>
            </div>
            <Button className="h-11 max-md:w-full md:h-8" onClick={run} disabled={busy}>
              {busy ? 'Analysing…' : 'Analyse Holdings'}
            </Button>
          </div>
        }
      />

      {error && (
        <div className="p-3 xl:p-4">
          <Notice tone="loss">
            <CircleAlert aria-hidden="true" />
            <div>{error}</div>
          </Notice>
        </div>
      )}

      {result && s && (
        <>
          <StatStrip
            // Three to a row on a portrait tablet, so a lakh figure with paise keeps one line.
            cols="grid-cols-2 md:grid-cols-3 lg:grid-cols-5"
            items={[
              { label: 'Worth Today', value: inr(s.current), sub: `${s.count} holdings` },
              {
                label: 'Invested',
                value: s.invested === null ? MISSING : inr(s.invested),
                sub: s.invested === null ? 'broker reports no average price' : undefined,
              },
              {
                label: 'Total P&L',
                value: inr(s.pnl),
                sub: s.pnl_pct === null ? 'percent needs a cost basis' : `${s.pnl_pct.toFixed(2)}%`,
                tone: s.pnl >= 0 ? 'good' : 'bad',
              },
              {
                label: 'Health',
                value: health?.grade ? `${health.score}/100 (${health.grade})` : MISSING,
                sub: health ? `${health.pillars.length} pillars, formulas shown` : undefined,
                tone: healthGradeTone(health?.grade),
              },
              {
                label: 'Effective Bets',
                value: result.analysis ? String(result.analysis.structure.effective_bets) : MISSING,
                sub: `from ${s.count} names`,
              },
            ]}
          />

          {m && (
            <StatStrip
              cols="grid-cols-2 md:grid-cols-5"
              items={[
                { label: 'CAGR', value: pct(m.cagr), sub: `over ${lookback} days` },
                { label: 'Volatility', value: pct(m.volatility) },
                { label: 'Sharpe', value: num(m.sharpe) },
                { label: 'Max Drawdown', value: pct(m.max_drawdown), tone: 'bad' },
                { label: 'Value at Risk', value: pct(m.value_at_risk) },
              ]}
            />
          )}

          {(s.has_cost_basis === false || result.skipped.length > 0) && (
            <div className="flex flex-col gap-2 p-3 xl:p-4">
              {s.has_cost_basis === false && (
                <Notice tone="warning">
                  <TriangleAlert aria-hidden="true" />
                  <div>
                    <span className="text-warning font-medium">No cost basis: </span>
                    your broker returns holdings without an average price, so invested value and
                    return percentages cannot be computed. Everything that depends on current value,
                    weights, concentration, co-movement, health and risk, is unaffected, and the
                    P&amp;L shown is the broker's own figure.
                  </div>
                </Notice>
              )}

              {result.skipped.length > 0 && (
                <Notice tone="warning">
                  <TriangleAlert aria-hidden="true" />
                  <div>
                    <span className="text-warning font-medium">Not analysed: </span>
                    {result.skipped.join(', ')}, held on an exchange this tool does not price. They
                    are listed below but excluded from the figures above.
                  </div>
                </Notice>
              )}
            </div>
          )}

          <Panel className={STACKED} title="Holdings">
            {/* Phones fold the table into two columns: the symbol with its weight, exchange
                and the quantity line, beside P&L with Current under it, so a phone shows
                every figure the table has. */}
            <ReportTable>
              <HeadRow>
                <th className={th()}>Symbol</th>
                <th className={cn(th('right'), PHONE_HIDDEN)}>Weight</th>
                <th className={cn(th('right'), PHONE_HIDDEN)}>Qty</th>
                <th className={cn(th('right'), PHONE_HIDDEN)}>Avg</th>
                <th className={cn(th('right'), PHONE_HIDDEN)}>Live</th>
                <th className={cn(th('right'), PHONE_HIDDEN)}>Invested</th>
                <th className={cn(th('right'), PHONE_HIDDEN)}>Current</th>
                <th className={th('right')}>P&amp;L</th>
              </HeadRow>
              <tbody>
                {s.holdings.map((h) => {
                  const avg = h.average_price > 0 ? formatIndian(h.average_price, 2) : MISSING
                  const invested = h.invested > 0 ? inr(h.invested) : MISSING
                  return (
                    <tr key={`${h.symbol}-${h.exchange}`} className={TBODY_ROW}>
                      <td className={cn(TD, 'md:whitespace-nowrap')}>
                        <div className="flex items-baseline gap-2">
                          <span className="font-mono font-medium [overflow-wrap:anywhere]">
                            {h.symbol}
                          </span>
                          <HoldingWeight weight={h.weight} className="md:hidden" />
                        </div>
                        <div className="text-text-3 text-xs leading-4">
                          {h.exchange}
                          {h.product ? ` · ${h.product}` : ''}
                        </div>
                        <dl className="text-text-2 mt-0.5 flex flex-wrap gap-x-3 text-xs leading-4 md:hidden">
                          {(
                            [
                              ['Qty', formatIndian(h.quantity, 0)],
                              ['Avg', avg],
                              ['Live', formatIndian(h.last_price, 2)],
                              ['Invested', invested],
                            ] as const
                          ).map(([label, value]) => (
                            <div key={label} className="flex gap-1">
                              <dt className="text-text-3">{label}</dt>
                              <dd className="font-mono tabular-nums">{value}</dd>
                            </div>
                          ))}
                        </dl>
                      </td>
                      <td className={cn(tdNum, PHONE_HIDDEN)}>
                        <HoldingWeight weight={h.weight} />
                      </td>
                      <td className={cn(tdNum, PHONE_HIDDEN)}>{formatIndian(h.quantity, 0)}</td>
                      <td className={cn(tdNum, 'text-text-2', PHONE_HIDDEN)}>{avg}</td>
                      <td className={cn(tdNum, PHONE_HIDDEN)}>{formatIndian(h.last_price, 2)}</td>
                      <td className={cn(tdNum, 'text-text-2', PHONE_HIDDEN)}>{invested}</td>
                      <td className={cn(tdNum, PHONE_HIDDEN)}>{inr(h.current)}</td>
                      <td
                        className={cn(
                          tdNum,
                          'align-top whitespace-nowrap md:align-middle',
                          h.pnl >= 0 ? 'text-profit' : 'text-loss'
                        )}
                      >
                        {inr(h.pnl)}
                        {h.pnl_pct !== null && (
                          <div className="text-xs">{h.pnl_pct.toFixed(2)}%</div>
                        )}
                        <div className="text-text-2 text-xs leading-4 md:hidden">
                          <span className="text-text-3">Current </span>
                          {inr(h.current)}
                        </div>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </ReportTable>
          </Panel>

          {health && (
            <Panel
              className={STACKED}
              title="Health Breakdown"
              note="Every pillar shows its inputs and formula, so the grade can be argued with rather than merely believed."
            >
              {/* Cells draw their own right and bottom rules; the frame clips the outer ones. */}
              <div className="mt-2 overflow-hidden">
                <div className="-mr-px -mb-px grid md:grid-cols-2 xl:grid-cols-3">
                  {health.pillars.map((p) => (
                    <div
                      key={p.key}
                      className={cn('border-t border-r border-line py-3', INSET, RULE)}
                    >
                      <div className="flex items-center justify-between">
                        <span className="text-foreground text-sm font-medium">{p.label}</span>
                        <span className="text-text-2 font-mono text-sm tabular-nums">
                          {p.score === null ? 'not measured' : `${p.score}/100`}
                        </span>
                      </div>
                      {p.score !== null && <ScoreBar className="mt-1.5" score={p.score} />}
                      <p className="text-foreground mt-2 text-sm leading-5">{p.comment}</p>
                      <p className="text-text-2 mt-1 text-xs leading-4">{p.formula}</p>
                    </div>
                  ))}
                </div>
              </div>
            </Panel>
          )}

          {result.analysis?.asset_returns?.length ||
          result.analysis?.correlation?.symbols?.length ? (
            <div className={cn(SPLIT_XL, 'xl:grid-cols-2')}>
              {result.analysis?.asset_returns?.length ? (
                <Panel
                  title="Asset Returns"
                  note="Each holding on its own, close to close. A window longer than the available history shows n/a rather than a since-inception figure dressed up as a five-year return."
                >
                  <ReportTable>
                    <HeadRow>
                      <th className={th()}>Symbol</th>
                      {(['1W', '1M', '3M', '1Y', '3Y', '5Y'] as const).map((w) => (
                        <th key={w} className={th('right')}>
                          {w}
                        </th>
                      ))}
                    </HeadRow>
                    <tbody>
                      {result.analysis.asset_returns.map((a) => (
                        <tr key={a.symbol} className={TBODY_ROW}>
                          <td className={cn(TD, 'font-mono font-medium')}>{a.symbol}</td>
                          {(['1W', '1M', '3M', '1Y', '3Y', '5Y'] as const).map((w) => {
                            const v = a[w]
                            return (
                              <td key={w} className="p-1 text-right">
                                {v === null ? (
                                  <span className="text-text-3 text-xs">n/a</span>
                                ) : (
                                  <span
                                    className={cn(
                                      'inline-block w-full rounded-sm px-2 py-1 text-right font-mono text-xs tabular-nums',
                                      v >= 0
                                        ? 'bg-profit-soft text-profit'
                                        : 'bg-loss-soft text-loss'
                                    )}
                                    style={{
                                      // Stronger colour for a bigger move, so the
                                      // eye lands on what actually moved.
                                      opacity: Math.min(1, 0.45 + Math.abs(v) * 1.2),
                                    }}
                                  >
                                    {v >= 0 ? '+' : ''}
                                    {(v * 100).toFixed(1)}%
                                  </span>
                                )}
                              </td>
                            )
                          })}
                        </tr>
                      ))}
                    </tbody>
                  </ReportTable>
                </Panel>
              ) : null}

              {result.analysis?.correlation?.symbols?.length ? (
                <Panel
                  title="Asset Correlation Matrix"
                  actions={<CorrelationLegend />}
                  note="How each pair moved together over the lookback. Holdings that move as one are a single bet however many names they carry."
                >
                  <div className={cn('overflow-x-auto py-3 xl:py-4', INSET)}>
                    <table className="border-separate border-spacing-0.5 text-xs">
                      <thead>
                        <tr>
                          <th className="p-2" />
                          {result.analysis.correlation.symbols.map((c) => (
                            <th key={c} className="text-text-2 p-2 font-mono font-medium">
                              {c}
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {result.analysis.correlation.symbols.map((row, i) => (
                          <tr key={row}>
                            <td className="text-text-2 p-2 font-mono font-medium whitespace-nowrap">
                              {row}
                            </td>
                            {result.analysis?.correlation.symbols.map((col, j) => {
                              const v = result.analysis?.correlation.matrix[i]?.[j] ?? null
                              return (
                                <td
                                  key={col}
                                  title={
                                    v === null
                                      ? 'too little overlap to measure'
                                      : `${row} vs ${col}: ${v.toFixed(2)}`
                                  }
                                  className="text-foreground h-12 min-w-16 rounded-sm border border-grid p-2 text-center font-mono tabular-nums"
                                  style={{ background: correlationColour(v) }}
                                >
                                  {v === null ? MISSING : v.toFixed(2)}
                                </td>
                              )
                            })}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </Panel>
              ) : null}
            </div>
          ) : null}

          {result.analysis?.crisis?.periods?.length ? (
            <>
              {result.analysis.crisis.summary && (
                <StatStrip
                  cols="grid-cols-1 md:grid-cols-3"
                  items={[
                    {
                      label: 'Crises Covered',
                      value: String(result.analysis.crisis.summary.count),
                      sub: `inside the ${lookback}-day lookback`,
                    },
                    {
                      label: 'Beat the Benchmark',
                      value: pct(result.analysis.crisis.summary.hit_rate, 0),
                      sub: 'of those periods',
                      tone: (result.analysis.crisis.summary.hit_rate ?? 0) >= 0.5 ? 'good' : 'bad',
                    },
                    {
                      label: 'Worst Crisis',
                      value: pct(result.analysis.crisis.summary.worst),
                      tone: 'bad',
                    },
                  ]}
                />
              )}

              <Panel
                className={STACKED}
                title="In Past Crises"
                note="How these same weights would have fared, with the window each one ran over and how long it lasted. Only crises inside the lookback appear, widen it to see more."
              >
                <div className={cn('py-3 xl:py-4', INSET)}>
                  <CrisisChart periods={result.analysis.crisis.periods} />
                </div>
              </Panel>
            </>
          ) : null}

          <p className={cn(NOTE, 'text-text-3 py-3', INSET)}>{result.meta.basis}</p>
          {result.analysis_error && (
            <div className="px-3 pb-3 xl:px-4 xl:pb-4">
              <Notice tone="warning" className="space-y-1">
                <TriangleAlert aria-hidden="true" />
                <div>
                  <span className="text-warning font-medium">
                    Historical analysis unavailable:{' '}
                  </span>
                  {result.analysis_error}
                </div>
                {source === 'db' && (
                  <div className="text-text-2 text-xs leading-4">
                    A real account usually holds something nobody has ingested. Switch the data
                    source to <strong>Broker API</strong> and run again, slower and rate limited,
                    but it covers every symbol you own. The figures above do not depend on this and
                    are unaffected.
                  </div>
                )}
              </Notice>
            </div>
          )}
        </>
      )}
    </ToolPage>
  )
}
