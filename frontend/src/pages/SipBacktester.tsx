/**
 * SIP Backtester — set up a systematic investment plan and see what it would
 * actually have returned.
 *
 * The whole result comes from one response, as with the portfolio backtester:
 * every tab is a view of the same simulation, so fetching per tab would risk
 * two tabs disagreeing about the same SIP.
 */

import { useQuery } from '@tanstack/react-query'
import { CircleAlert } from 'lucide-react'
import { useState } from 'react'
import { useNavigate } from 'react-router'
import { listBenchmarks } from '@/api/portfolio'
import { type PriceSource, runSipBacktest, type SipFrequency } from '@/api/sip'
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
import { type ChargeState, DEFAULT_CHARGES } from '@/lib/portfolioRequest'
import { formatIndian } from '@/lib/trading/format'
import { cn } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'
import { useSipBacktestStore } from '@/stores/sipBacktestStore'

const FREQUENCIES: { value: SipFrequency; label: string; note: string }[] = [
  { value: 'weekly', label: 'Weekly', note: '52x per year' },
  { value: 'fortnightly', label: 'Fortnightly', note: '26x per year' },
  { value: 'monthly', label: 'Monthly', note: '12x per year' },
  { value: 'quarterly', label: 'Quarterly', note: '4x per year' },
]

function todayISO(offsetYears = 0): string {
  const d = new Date()
  d.setFullYear(d.getFullYear() - offsetYears)
  return d.toISOString().slice(0, 10)
}

const inr = (n: number) => formatIndian(n, 0)

/** A settings panel: a hairline under it. */
const SETTING = cn('border-b border-line', RULE)
/** A panel's body: the panel inset on every side. */
const BODY = 'space-y-2 p-3 xl:p-4'

export default function SipBacktester() {
  const navigate = useNavigate()
  const { apiKey } = useAuthStore()
  const setResult = useSipBacktestStore((s) => s.setResult)

  const [symbol, setSymbol] = useState('ICICIBANK')
  const [exchange, setExchange] = useState<'NSE' | 'BSE'>('NSE')
  const [amount, setAmount] = useState(10000)
  const [frequency, setFrequency] = useState<SipFrequency>('monthly')
  const [dayOfMonth, setDayOfMonth] = useState(1)
  const [stepUp, setStepUp] = useState(0)
  const [benchmark, setBenchmark] = useState('NIFTY')
  const [source, setSource] = useState<PriceSource>('api')
  const [startDate, setStartDate] = useState(todayISO(5))
  const [endDate, setEndDate] = useState(todayISO(0))
  const [charges, setCharges] = useState<ChargeState>(DEFAULT_CHARGES)
  const [costExchange, setCostExchange] = useState<'NSE' | 'BSE'>('NSE')

  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // From the instrument master rather than hardcoded: which indices exist
  // depends on which broker's master contract was downloaded.
  const { data: benchmarks = [] } = useQuery({
    queryKey: ['portfolio', 'benchmarks'],
    queryFn: () => listBenchmarks(apiKey ?? ''),
    enabled: !!apiKey,
    staleTime: 5 * 60_000,
  })

  // Only monthly and quarterly SIPs have a meaningful day of month; a weekly
  // SIP is defined by its interval, not a calendar date.
  const usesDayOfMonth = frequency === 'monthly' || frequency === 'quarterly'

  const perYear = { weekly: 52, fortnightly: 26, monthly: 12, quarterly: 4 }[frequency]
  const yearlyOutlay = amount * perYear

  const run = async () => {
    if (!apiKey) {
      setError('No API key found. Generate one on the API Key page.')
      return
    }
    if (!symbol.trim()) {
      setError('Pick a symbol to invest in.')
      return
    }
    setBusy(true)
    setError(null)
    try {
      const req = {
        apikey: apiKey,
        symbol: symbol.trim().toUpperCase(),
        exchange,
        start_date: startDate,
        end_date: endDate,
        amount: Number(amount),
        frequency,
        day_of_month: usesDayOfMonth ? Number(dayOfMonth) : 1,
        step_up_percent: Number(stepUp),
        // The full statutory schedule, identical to the portfolio
        // backtester's mapping so the same trade costs the same in both.
        cost_model: 'indian_equity' as const,
        cost_exchange: costExchange,
        charges: {
          brokerage:
            charges.brokerageMode === 'flat'
              ? { flat: charges.brokerageFlat, rate: 0 }
              : {
                  flat: 0,
                  rate: charges.brokeragePct / 100,
                  cap: charges.brokerageCap,
                },
          stt: { rate: charges.stt / 100 },
          exchange_txn: { rate: charges.exchangeTxn / 100 },
          stamp_duty: { rate: charges.stampDuty / 100 },
          sebi: { rate: charges.sebiPerCrore / 1_00_00_000 },
        },
        gst_rate: charges.gst / 100,
        slippage: charges.slippage / 100,
        benchmark: benchmark === 'none' ? null : benchmark,
        benchmark_exchange: 'NSE_INDEX',
        source,
        include_grids: true,
      }
      const res = await runSipBacktest(req)
      if (res.status !== 'success') throw new Error('backtest failed')
      setResult(res, req)
      navigate('/sip-backtester/results')
    } catch (err: unknown) {
      const e = err as { response?: { data?: { message?: unknown } }; message?: string }
      const msg = e.response?.data?.message ?? e.message ?? 'backtest failed'
      setError(typeof msg === 'string' ? msg : JSON.stringify(msg))
    } finally {
      setBusy(false)
    }
  }

  return (
    <ToolPage actionBar>
      <ToolHeader
        title="SIP Backtester"
        description="What a systematic investment plan would actually have returned. Measured with XIRR, because money paid in month 60 has not compounded for five years — a single CAGR would overstate it."
      />

      {/* Phones read the plan, its schedule, the period and then the benchmark; from 768 the
          settings row leads and the costs run down the right. */}
      <div
        className={cn(
          'grid grid-cols-1 border-b border-line md:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_320px] md:grid-rows-[auto_auto_auto_1fr] xl:grid-cols-[repeat(3,minmax(0,1fr))_320px]',
          RULE
        )}
      >
        <Panel title="Benchmark" className={cn(SETTING, 'order-4 md:order-none md:border-r')}>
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
              The same schedule is run into the index, so it is SIP against SIP — not SIP against an
              index CAGR.
            </p>
          </div>
        </Panel>

        <Panel title="SIP Schedule" className={cn(SETTING, 'order-2 md:order-none md:border-r')}>
          <div className={BODY}>
            <Select value={frequency} onValueChange={(v) => setFrequency(v as SipFrequency)}>
              <SelectTrigger className={SELECT_FIELD}>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {FREQUENCIES.map((f) => (
                  <SelectItem key={f.value} value={f.value}>
                    {f.label} <span className="text-text-3">{f.note}</span>
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
            <div className="grid grid-cols-2 gap-2">
              <div className="space-y-1.5">
                <Label className={MICRO}>SIP date</Label>
                <Input
                  className={cn(FIELD, 'text-right font-mono')}
                  type="number"
                  min={1}
                  max={28}
                  disabled={!usesDayOfMonth}
                  value={dayOfMonth}
                  onChange={(e) => setDayOfMonth(Number(e.target.value))}
                />
              </div>
              <div className="space-y-1.5">
                <Label className={MICRO}>Step-up %/yr</Label>
                <Input
                  className={cn(FIELD, 'text-right font-mono')}
                  type="number"
                  min={0}
                  max={100}
                  value={stepUp}
                  onChange={(e) => setStepUp(Number(e.target.value))}
                />
              </div>
            </div>
            <p className={NOTE}>
              {usesDayOfMonth
                ? 'Days 1–28 only; later dates do not exist in every month.'
                : 'SIP date does not apply to this frequency.'}
            </p>
          </div>
        </Panel>

        <Panel title="Analysis Period" className={cn(SETTING, 'order-3 md:order-none')}>
          <div className={BODY}>
            <div className="grid grid-cols-2 gap-2">
              <div className="space-y-1.5">
                <Label className={MICRO}>Start</Label>
                <Input
                  className={cn(FIELD, 'font-mono')}
                  type="date"
                  value={startDate}
                  onChange={(e) => setStartDate(e.target.value)}
                />
              </div>
              <div className="space-y-1.5">
                <Label className={MICRO}>End</Label>
                <Input
                  className={cn(FIELD, 'font-mono')}
                  type="date"
                  value={endDate}
                  onChange={(e) => setEndDate(e.target.value)}
                />
              </div>
            </div>
            <p className={NOTE}>
              The first installment lands on the start date, or the next trading session after it.
            </p>
          </div>
        </Panel>

        <Panel
          title="Systematic Investment Plan"
          meta="NSE and BSE cash equity and ETFs."
          className={cn(
            'order-1 border-b border-line md:order-none md:col-span-2 xl:col-span-3',
            RULE
          )}
        >
          <div className={cn(BODY, 'flex flex-wrap items-end gap-3 space-y-0')}>
            <div className="w-full space-y-1.5 md:w-56">
              <Label className={MICRO}>Symbol</Label>
              <SymbolSearchInput
                value={symbol}
                exchange={exchange}
                onSelect={(next: string) => setSymbol(next)}
              />
            </div>
            <div className="w-24 space-y-1.5 md:w-28">
              <Label className={MICRO}>Exchange</Label>
              <Select value={exchange} onValueChange={(v) => setExchange(v as 'NSE' | 'BSE')}>
                <SelectTrigger className={cn(SELECT_FIELD, 'font-mono')}>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="NSE">NSE</SelectItem>
                  <SelectItem value="BSE">BSE</SelectItem>
                </SelectContent>
              </Select>
            </div>
            <div className="min-w-0 flex-1 space-y-1.5 md:w-40 md:flex-none">
              <Label className={MICRO}>Amount per installment (₹)</Label>
              <Input
                className={cn(FIELD, 'text-right font-mono')}
                type="number"
                min={1}
                value={amount}
                onChange={(e) => setAmount(Number(e.target.value))}
              />
            </div>
            <div className="text-text-2 text-sm leading-5 max-md:w-full md:pb-2">
              about{' '}
              <span className="text-foreground font-mono font-medium tabular-nums">
                ₹{inr(yearlyOutlay)}
              </span>{' '}
              a year
            </div>
          </div>
        </Panel>

        <div className={cn('order-5 md:order-none md:col-span-2 xl:col-span-3', BODY)}>
          <div className="flex flex-wrap items-end gap-x-4 gap-y-3">
            <div className="w-full space-y-1.5 md:w-auto">
              <Label className={MICRO}>Data source</Label>
              <Select value={source} onValueChange={(v) => setSource(v as PriceSource)}>
                <SelectTrigger className={cn(SELECT_FIELD, 'md:w-40')}>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="db">Historify (local)</SelectItem>
                  <SelectItem value="api">Broker API</SelectItem>
                </SelectContent>
              </Select>
            </div>
            {/* Phones pin the run above the bottom bar, so it never scrolls away. */}
            <div
              className={cn(
                'ml-auto flex items-center gap-3',
                'max-md:bg-surface max-md:fixed max-md:inset-x-0 max-md:bottom-[calc(3.5rem+env(safe-area-inset-bottom))] max-md:z-40 max-md:border-t max-md:border-line max-md:p-3',
                RULE
              )}
            >
              <Button className="max-md:h-11 max-md:flex-1" onClick={run} disabled={busy}>
                {busy ? 'Running…' : 'Run SIP Backtest'}
              </Button>
            </div>
          </div>
          <p className={NOTE}>
            {source === 'api'
              ? 'Broker history is adjusted for corporate actions and needs an active session.'
              : 'Historify works without a broker login, so backtesting at the weekend is fine.'}
          </p>
        </div>

        {/* Every charge, editable. Levied on each installment. */}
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
