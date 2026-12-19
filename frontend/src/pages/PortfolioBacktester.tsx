/**
 * Portfolio Backtester — build a weighted portfolio, backtest it, read the result.
 *
 * Every tab renders from one response: they are all views of a single
 * simulation, so re-fetching per tab would risk two tabs disagreeing about
 * the same portfolio.
 */

import { useQuery } from '@tanstack/react-query'
import { CircleAlert, X } from 'lucide-react'
import { useId, useMemo, useState } from 'react'
import { useNavigate } from 'react-router'
import {
  downloadTearsheet,
  listBenchmarks,
  type PortfolioHolding,
  type PriceSource,
  type RebalanceRule,
  runPortfolioBacktest,
} from '@/api/portfolio'
import { ChargeControls } from '@/components/portfolio/ChargeControls'
import { SymbolSearchInput } from '@/components/portfolio/SymbolSearchInput'
import { Notice, Panel, ToolHeader, ToolPage } from '@/components/portfolio/ToolParts'
import { FIELD, MICRO, NOTE, RULE, SELECT_FIELD } from '@/components/portfolio/toolClasses'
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
import { buildPortfolioRequest, type ChargeState, DEFAULT_CHARGES } from '@/lib/portfolioRequest'
import { cn } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'
import { usePortfolioBacktestStore } from '@/stores/portfolioBacktestStore'

const REBALANCE: { value: RebalanceRule; label: string; note: string }[] = [
  { value: 'never', label: 'Never', note: 'Buy & Hold' },
  { value: 'monthly', label: 'Monthly', note: '12x per year' },
  { value: 'quarterly', label: 'Quarterly', note: '4x per year' },
  { value: 'yearly', label: 'Yearly', note: '1x per year' },
]

/** A settings panel: a hairline under it. */
const SETTING = cn('border-b border-line', RULE)
/** A panel's body: the panel inset on every side. */
const BODY = 'space-y-2 p-3 xl:p-4'

function todayISO(offsetYears = 0): string {
  const d = new Date()
  d.setFullYear(d.getFullYear() - offsetYears)
  return d.toISOString().slice(0, 10)
}

/**
 * A holding as the form keeps it: the holding plus an id for its row. Rows can
 * be removed from the middle, and each holds its own search box and picker
 * state, so a row keyed by its position would hand that state to the row
 * below it. The id never reaches the request (see `buildRequest`).
 */
type HoldingRow = PortfolioHolding & { rowId: number }

let holdingRowSeq = 0
const nextHoldingRowId = () => ++holdingRowSeq

export default function PortfolioBacktester() {
  const navigate = useNavigate()
  const { apiKey } = useAuthStore()
  const setBacktestResult = usePortfolioBacktestStore((s) => s.setResult)
  const startDateId = useId()
  const endDateId = useId()
  const sourceId = useId()
  const riskFreeId = useId()

  const [holdings, setHoldings] = useState<HoldingRow[]>(() => [
    { rowId: nextHoldingRowId(), symbol: 'NIFTYBEES', exchange: 'NSE', weight: 60 },
    { rowId: nextHoldingRowId(), symbol: 'GOLDBEES', exchange: 'NSE', weight: 40 },
  ])
  const [benchmark, setBenchmark] = useState('NIFTY')
  const [rebalance, setRebalance] = useState<RebalanceRule>('never')
  const [source, setSource] = useState<PriceSource>('api')
  const [startDate, setStartDate] = useState(todayISO(5))
  const [endDate, setEndDate] = useState(todayISO(0))
  const [charges, setCharges] = useState<ChargeState>(DEFAULT_CHARGES)
  const [costExchange, setCostExchange] = useState<'NSE' | 'BSE'>('NSE')
  const [riskFree, setRiskFree] = useState(0)

  const [busy, setBusy] = useState(false)
  const [exporting, setExporting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // Read from the instrument master rather than hardcoded: which indices
  // exist depends on which broker's master contract was downloaded.
  const { data: benchmarks = [] } = useQuery({
    queryKey: ['portfolio', 'benchmarks'],
    queryFn: () => listBenchmarks(apiKey ?? ''),
    enabled: !!apiKey,
    staleTime: 5 * 60_000,
  })

  const totalWeight = useMemo(
    () => holdings.reduce((s, h) => s + (Number(h.weight) || 0), 0),
    [holdings]
  )

  const setHolding = (i: number, patch: Partial<PortfolioHolding>) =>
    setHoldings((prev) => prev.map((h, n) => (n === i ? { ...h, ...patch } : h)))

  // Editing one weight by hand rescales every other row proportionally, so
  // the total stays at 100 instead of drifting past it one field at a time.
  const setWeight = (i: number, raw: number) =>
    setHoldings((prev) => {
      const newWeight = Math.max(0, Math.min(100, Number.isFinite(raw) ? raw : 0))
      const remaining = 100 - newWeight
      const othersSum = prev.reduce((s, h, n) => (n === i ? s : s + (Number(h.weight) || 0)), 0)
      const otherCount = prev.length - 1
      return prev.map((h, n) => {
        if (n === i) return { ...h, weight: newWeight }
        const w = Number(h.weight) || 0
        const scaled =
          othersSum > 0 ? (w * remaining) / othersSum : otherCount > 0 ? remaining / otherCount : 0
        return { ...h, weight: Number(scaled.toFixed(2)) }
      })
    })

  // New stock takes an equal share; the existing holdings shrink
  // proportionally to make room, so the total stays at 100 instead of
  // just growing by whatever the new row is given.
  const addHolding = () =>
    setHoldings((prev) => {
      const newWeight = Number((100 / (prev.length + 1)).toFixed(2))
      const remaining = 100 - newWeight
      const existingSum = prev.reduce((s, h) => s + (Number(h.weight) || 0), 0)
      const scaled = prev.map((h) => ({
        ...h,
        weight:
          existingSum > 0
            ? Number(((Number(h.weight) || 0) * (remaining / existingSum)).toFixed(2))
            : Number((remaining / prev.length).toFixed(2)),
      }))
      return [
        ...scaled,
        { rowId: nextHoldingRowId(), symbol: '', exchange: 'NSE', weight: newWeight },
      ]
    })

  const distributeEqually = () =>
    setHoldings((prev) =>
      prev.map((h) => ({ ...h, weight: Number((100 / prev.length).toFixed(2)) }))
    )

  const buildRequest = () =>
    buildPortfolioRequest({
      apiKey: apiKey ?? '',
      holdings: holdings.map(({ rowId: _rowId, ...holding }) => holding),
      startDate,
      endDate,
      benchmark: benchmark === 'none' ? null : benchmark,
      benchmarkExchange:
        benchmarks.find((item) => item.symbol === benchmark)?.exchange ?? 'NSE_INDEX',
      rebalance,
      source,
      charges,
      costExchange,
      riskFree,
    })

  const exportTearsheet = async () => {
    if (!apiKey) {
      setError('No API key found. Generate one on the API Key page.')
      return
    }
    setExporting(true)
    setError(null)
    try {
      await downloadTearsheet(buildRequest())
    } catch (err: unknown) {
      const e = err as { message?: string }
      setError(e.message ?? 'tearsheet export failed')
    } finally {
      setExporting(false)
    }
  }

  const analyse = async () => {
    if (!apiKey) {
      setError('No API key found. Generate one on the API Key page.')
      return
    }
    setBusy(true)
    setError(null)
    try {
      const req = buildRequest()
      const res = await runPortfolioBacktest(req)
      if (res.status !== 'success') throw new Error(res.message || 'backtest failed')
      setBacktestResult(res, req)
      navigate('/portfolio-backtester/results')
    } catch (err: unknown) {
      const e = err as { response?: { data?: { message?: unknown } }; message?: string }
      const msg = e.response?.data?.message ?? e.message ?? 'backtest failed'
      setError(typeof msg === 'string' ? msg : JSON.stringify(msg))
    } finally {
      setBusy(false)
    }
  }

  const weightsNote = <p className={NOTE}>Weights are normalised, so they need not total 100.</p>
  const total = (
    <span
      className={cn(
        'font-mono text-sm whitespace-nowrap tabular-nums',
        Math.abs(totalWeight - 100) < 0.01 ? 'text-profit' : 'text-text-2'
      )}
    >
      Total {totalWeight.toFixed(1)}%
    </span>
  )

  return (
    <ToolPage actionBar>
      <ToolHeader
        title="Portfolio Backtester"
        description="Build a portfolio, set weights, pick a benchmark, and see how it would have performed. Costs and rebalancing are modelled, not assumed away."
      />

      {/* Phones read the holdings first; from 768 the settings row leads and the costs
          run down the right. */}
      <div
        className={cn(
          'grid grid-cols-1 border-b border-line md:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_320px] md:grid-rows-[auto_auto_auto_1fr] xl:grid-cols-[repeat(3,minmax(0,1fr))_320px]',
          RULE
        )}
      >
        <Panel title="Benchmark" className={cn(SETTING, 'order-2 md:order-none md:border-r')}>
          <div className={BODY}>
            <Select value={benchmark} onValueChange={setBenchmark}>
              <SelectTrigger className={cn(SELECT_FIELD, 'font-mono')}>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="none">None</SelectItem>
                {benchmarks.map((b) => (
                  <SelectItem key={`${b.exchange}-${b.symbol}`} value={b.symbol}>
                    {b.symbol}{' '}
                    <span className="text-text-3">{b.exchange.replace('_INDEX', '')}</span>
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <p className={NOTE}>
              Indices only, from your broker's instrument master -- alpha and beta against a single
              stock would not mean anything.
            </p>
          </div>
        </Panel>

        <Panel title="Rebalancing" className={cn(SETTING, 'order-3 md:order-none md:border-r')}>
          <div className={BODY}>
            <Select value={rebalance} onValueChange={(v) => setRebalance(v as RebalanceRule)}>
              <SelectTrigger className={SELECT_FIELD}>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {REBALANCE.map((r) => (
                  <SelectItem key={r.value} value={r.value}>
                    {r.label} <span className="text-text-3">{r.note}</span>
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <p className={NOTE}>More often is not better, it costs turnover.</p>
          </div>
        </Panel>

        <Panel title="Analysis Period" className={cn(SETTING, 'order-4 md:order-none')}>
          <div className={cn(BODY, 'grid grid-cols-2 gap-2 space-y-0')}>
            <div className="space-y-1.5">
              <Label htmlFor={startDateId} className={MICRO}>
                Start
              </Label>
              <Input
                id={startDateId}
                type="date"
                className={cn(FIELD, 'font-mono')}
                value={startDate}
                onChange={(e) => setStartDate(e.target.value)}
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor={endDateId} className={MICRO}>
                End
              </Label>
              <Input
                id={endDateId}
                type="date"
                className={cn(FIELD, 'font-mono')}
                value={endDate}
                onChange={(e) => setEndDate(e.target.value)}
              />
            </div>
          </div>
        </Panel>

        <Panel
          title="Portfolio Holdings"
          meta="NSE and BSE cash equity and ETFs."
          className={cn(
            'order-1 border-b border-line md:order-none md:col-span-2 xl:col-span-3',
            RULE
          )}
          stackActions
          actions={
            <div className="flex gap-2 max-md:grid max-md:grid-cols-2">
              <Button
                variant="outline"
                size="sm"
                className="max-md:h-11 max-md:text-sm"
                onClick={addHolding}
              >
                Add Stock
              </Button>
              <Button
                variant="outline"
                size="sm"
                className="max-md:h-11 max-md:text-sm"
                onClick={distributeEqually}
              >
                Distribute Equally
              </Button>
            </div>
          }
        >
          {/* A holding row is compact (search takes the room, % inside the weight, an X for
              Remove) on phones and wherever the holdings column is under 34rem, as it is from
              768 to about 900 beside the costs. The full row needs about 33rem; spilling past
              its column put Remove under the costs panel. */}
          <div className={cn(BODY, '@container space-y-2')}>
            {holdings.map((h, i) => (
              <div key={h.rowId} className="flex items-center gap-2">
                <SymbolSearchInput
                  className="min-w-0 flex-1 md:@min-[34rem]:w-56 md:@min-[34rem]:flex-none"
                  value={h.symbol}
                  exchange={h.exchange as 'NSE' | 'BSE'}
                  onSelect={(sym) => setHolding(i, { symbol: sym })}
                />
                <Select value={h.exchange} onValueChange={(v) => setHolding(i, { exchange: v })}>
                  <SelectTrigger
                    className={cn(SELECT_FIELD, 'w-20 shrink-0 font-mono md:@min-[34rem]:w-24')}
                  >
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="NSE">NSE</SelectItem>
                    <SelectItem value="BSE">BSE</SelectItem>
                  </SelectContent>
                </Select>
                <div className="relative flex shrink-0 items-center gap-1.5">
                  <Input
                    className={cn(
                      FIELD,
                      'w-20 pr-7 text-right font-mono md:@min-[34rem]:w-24 md:@min-[34rem]:pr-[9px]'
                    )}
                    type="number"
                    value={h.weight}
                    onChange={(e) => setWeight(i, Number(e.target.value))}
                  />
                  <span className="text-text-3 pointer-events-none absolute right-2.5 text-xs md:@min-[34rem]:pointer-events-auto md:@min-[34rem]:static">
                    %
                  </span>
                </div>
                {/* Removing a holding is destructive, so danger-outline (decision 18). */}
                <Button
                  variant="danger-outline"
                  size="sm"
                  className="max-md:size-11 max-md:px-0 md:@max-[34rem]:size-9 md:@max-[34rem]:px-0"
                  disabled={holdings.length <= 1}
                  onClick={() => setHoldings((p) => p.filter((_, n) => n !== i))}
                >
                  <X aria-hidden="true" className="size-5 md:@min-[34rem]:hidden" />
                  <span className="sr-only md:@min-[34rem]:not-sr-only">Remove</span>
                </Button>
              </div>
            ))}
            <div className="flex items-start justify-between gap-4 pt-1 md:hidden">
              {weightsNote}
              {total}
            </div>
          </div>
        </Panel>

        <div className={cn('order-5 md:order-none md:col-span-2 xl:col-span-3', BODY)}>
          <div className="flex flex-wrap items-end gap-x-4 gap-y-3">
            <div className="min-w-0 flex-1 space-y-1.5 md:flex-none">
              <Label htmlFor={sourceId} className={MICRO}>
                Data source
              </Label>
              <Select value={source} onValueChange={(v) => setSource(v as PriceSource)}>
                <SelectTrigger id={sourceId} className={cn(SELECT_FIELD, 'md:w-40')}>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="db">Historify (local)</SelectItem>
                  <SelectItem value="api">Broker API</SelectItem>
                </SelectContent>
              </Select>
            </div>
            <div className="min-w-0 flex-1 space-y-1.5 md:flex-none">
              <Label htmlFor={riskFreeId} className={MICRO}>
                Risk-free rate (%)
              </Label>
              <Input
                id={riskFreeId}
                className={cn(FIELD, 'text-right font-mono md:w-28')}
                type="number"
                step="0.1"
                value={riskFree}
                onChange={(e) => setRiskFree(Number(e.target.value))}
              />
            </div>
            {/* The total and the two runs keep together at the right: when they do not fit
                beside the fields they move to their own line as one group. */}
            <div className="flex flex-wrap items-center justify-end gap-x-3 gap-y-2 md:ml-auto">
              <div className="max-md:hidden">{total}</div>
              {/* Phones pin the two runs above the bottom bar, so the primary never scrolls
                  away under a long basket. */}
              <div
                className={cn(
                  'flex items-center gap-2',
                  'max-md:bg-surface max-md:fixed max-md:inset-x-0 max-md:bottom-[calc(3.5rem+env(safe-area-inset-bottom))] max-md:z-40 max-md:border-t max-md:border-line max-md:p-3',
                  RULE
                )}
              >
                <Button
                  variant="outline"
                  className="max-md:h-11 max-md:flex-1"
                  onClick={exportTearsheet}
                  disabled={exporting || busy}
                  title="Full openstatz tearsheet as a self-contained HTML file"
                >
                  {exporting ? 'Building…' : 'Tearsheet'}
                </Button>
                <Button className="max-md:h-11 max-md:flex-[1.6]" onClick={analyse} disabled={busy}>
                  {busy ? 'Analysing…' : 'Analyze Portfolio'}
                </Button>
              </div>
            </div>
          </div>
          <div className="pt-1 max-md:hidden">{weightsNote}</div>
        </div>

        {/* Every charge, editable */}
        <ChargeControls
          className={cn(
            'order-6 border-t border-line md:order-none md:col-start-3 md:row-span-3 md:row-start-2 md:border-t-0 md:border-l xl:col-start-4 xl:row-span-4 xl:row-start-1',
            RULE
          )}
          value={charges}
          onChange={setCharges}
          exchange={costExchange}
          onExchange={setCostExchange}
        />
      </div>

      {error && (
        <div className="p-3 xl:p-4">
          <Notice tone="loss">
            <CircleAlert aria-hidden="true" />
            <div>{error}</div>
          </Notice>
        </div>
      )}
    </ToolPage>
  )
}
