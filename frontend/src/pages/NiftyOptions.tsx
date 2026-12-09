import {
  Activity,
  CandlestickChart,
  Pause,
  Play,
  RefreshCw,
  Save,
  ShieldAlert,
  Square,
  Zap,
} from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router'
import {
  type CompiledScriptInput,
  type CompiledStrategySummary,
  type NiftyBacktestResult,
  type NiftyOptionsConfig,
  type NiftyOptionsStatus,
  niftyOptionsApi,
} from '@/api/niftyOptions'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { usePageTitle } from '@/hooks/usePageTitle'
import { showToast } from '@/utils/toast'

const OFFSET_LIST: string[] = [
  ...Array.from({ length: 50 }, (_, i) => `ITM${50 - i}`),
  'ATM',
  ...Array.from({ length: 50 }, (_, i) => `OTM${i + 1}`),
]

function stepOffset(current: string, delta: number): string {
  const idx = OFFSET_LIST.indexOf((current || 'ATM').toUpperCase())
  const base = idx === -1 ? 50 : idx
  const next = Math.max(0, Math.min(OFFSET_LIST.length - 1, base + delta))
  return OFFSET_LIST[next] ?? 'ATM'
}

function isoDaysAgo(days: number): string {
  const d = new Date()
  d.setDate(d.getDate() - days)
  return d.toISOString().slice(0, 10)
}

function todayIso(): string {
  return new Date().toISOString().slice(0, 10)
}

/**
 * The saved values that still fit the strategy's declarations.
 *
 * A value of the wrong type - the "b,false" a tagged default used to become -
 * is dropped, so the field shows the strategy's own default and saving writes a
 * value the engine accepts. A setting the currently chosen strategy does not
 * declare is dropped too, which is what switching strategies leaves behind.
 */
export function usableInputs(
  values: Record<string, string | number | boolean>,
  inputs: CompiledScriptInput[]
): Record<string, string | number | boolean> {
  const declared = new Map(inputs.map((inp) => [String(inp.key || inp.name || ''), inp]))
  const usable: Record<string, string | number | boolean> = {}
  for (const [key, value] of Object.entries(values)) {
    const field = declared.get(key)
    if (!field) continue
    const type = String(field.type || field.kind || '').toLowerCase()
    const fallback = Array.isArray(field.default) ? undefined : field.default
    if (type === 'bool' || typeof fallback === 'boolean') {
      if (typeof value === 'boolean') usable[key] = value
      continue
    }
    if (type === 'number' || type === 'int' || type === 'float') {
      const num = typeof value === 'number' ? value : Number(value)
      if (Number.isFinite(num)) usable[key] = num
      continue
    }
    usable[key] = String(value)
  }
  return usable
}

export default function NiftyOptions() {
  usePageTitle()

  const [status, setStatus] = useState<NiftyOptionsStatus | null>(null)
  const [statusLoadFailed, setStatusLoadFailed] = useState(false)
  const [scripts, setScripts] = useState<CompiledStrategySummary[]>([])
  const [draft, setDraft] = useState<NiftyOptionsConfig | null>(null)
  const [saving, setSaving] = useState(false)
  const [actionBusy, setActionBusy] = useState(false)

  const [selectedLog, setSelectedLog] = useState<string>('')
  const [logText, setLogText] = useState<string>('')

  const [btStart, setBtStart] = useState<string>(isoDaysAgo(30))
  const [btEnd, setBtEnd] = useState<string>(todayIso())
  const [btMode, setBtMode] = useState<'recorded_or_synthetic' | 'spot_only'>(
    'recorded_or_synthetic'
  )
  const [btRunning, setBtRunning] = useState(false)
  const [btResult, setBtResult] = useState<NiftyBacktestResult | null>(null)

  const loadStatus = useCallback(async (seedDraft = false) => {
    try {
      const next = await niftyOptionsApi.getStatus()
      setStatus(next)
      setStatusLoadFailed(false)
      if (seedDraft) {
        setDraft(next.config)
      }
      if (next.log_file) {
        setSelectedLog((prev) => prev || next.log_file || '')
      } else if (next.logs.length > 0) {
        setSelectedLog((prev) => prev || next.logs[0]?.name || '')
      }
    } catch {
      if (seedDraft) setStatusLoadFailed(true)
    }
  }, [])

  useEffect(() => {
    void loadStatus(true)
    void niftyOptionsApi
      .getScripts()
      .then(setScripts)
      .catch(() => {})
    const timer = setInterval(() => {
      void loadStatus(false)
    }, 5000)
    return () => clearInterval(timer)
  }, [loadStatus])

  useEffect(() => {
    if (!selectedLog) return
    void niftyOptionsApi
      .getLogContent(selectedLog)
      .then(setLogText)
      .catch(() => {})
  }, [selectedLog])

  const patchDraft = <K extends keyof NiftyOptionsConfig>(key: K, value: NiftyOptionsConfig[K]) => {
    setDraft((prev) => (prev ? { ...prev, [key]: value } : prev))
  }

  const cleanInputs = (config: NiftyOptionsConfig) => {
    const active = scripts.find((s) => s.file === config.script_file)?.inputs ?? []
    return usableInputs(config.script_inputs, active)
  }

  const handleSaveConfig = async () => {
    if (!draft) return
    try {
      setSaving(true)
      const saved = await niftyOptionsApi.updateConfig({
        ...draft,
        script_inputs: cleanInputs(draft),
      })
      setDraft(saved)
      showToast.success('Live configuration updated (hot-reloaded).')
      await loadStatus(false)
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'Failed to update configuration'
      showToast.error(msg)
    } finally {
      setSaving(false)
    }
  }

  const handleAction = async (fn: () => Promise<{ message?: string }>, okText: string) => {
    try {
      setActionBusy(true)
      const res = await fn()
      showToast.success(res.message || okText)
      await loadStatus(false)
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'Action failed'
      showToast.error(msg)
    } finally {
      setActionBusy(false)
    }
  }

  const handleRunBacktest = async () => {
    if (!draft) return
    try {
      setBtRunning(true)
      const res = await niftyOptionsApi.runBacktest({
        script_file: draft.script_file,
        script_inputs: cleanInputs(draft),
        interval: draft.interval,
        start_date: btStart,
        end_date: btEnd,
        lots: draft.lots,
        trade_direction: draft.trade_direction,
        ce_offset: draft.ce_offset,
        pe_offset: draft.pe_offset,
        option_mode: btMode,
      })
      setBtResult(res)
      showToast.success(`Backtest completed (${res.summary.total_trades} trades).`)
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'Backtest failed'
      showToast.error(msg)
    } finally {
      setBtRunning(false)
    }
  }

  const isRunning = Boolean(status?.running)
  const activeLeg = status?.state?.active_leg ?? null

  return (
    <div className="container mx-auto space-y-4 p-4">
      <header className="flex flex-wrap items-center justify-between gap-3 rounded-lg border bg-card p-4">
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-md border bg-accent/60">
            <CandlestickChart className="h-5 w-5 text-primary" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h1 className="text-lg font-semibold">Nifty Two Options</h1>
              <Badge
                variant={
                  status?.mode === 'live'
                    ? 'destructive'
                    : status?.mode === 'analyze'
                      ? 'secondary'
                      : 'outline'
                }
              >
                {status?.mode === 'live'
                  ? 'LIVE TRADING'
                  : status?.mode === 'analyze'
                    ? 'ANALYZE / SANDBOX'
                    : 'MODE UNKNOWN'}
              </Badge>
              <Badge variant={isRunning ? 'default' : 'outline'}>
                {isRunning ? 'RUNNING' : 'STOPPED'}
              </Badge>
            </div>
            <p className="text-xs text-muted-foreground">
              NIFTY (NSE_INDEX) signals → ATM NFO Option Buying Only (Bullish = CE, Bearish = PE)
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {!isRunning ? (
            <Button
              size="sm"
              disabled={actionBusy || !status}
              onClick={() => handleAction(() => niftyOptionsApi.start(), 'Started')}
            >
              <Play className="mr-1.5 h-3.5 w-3.5" />
              Start
            </Button>
          ) : (
            <>
              <Button
                size="sm"
                variant="outline"
                disabled={actionBusy}
                onClick={() => handleAction(() => niftyOptionsApi.pause(), 'Paused')}
              >
                <Pause className="mr-1.5 h-3.5 w-3.5" />
                Pause
              </Button>
              <Button
                size="sm"
                variant="destructive"
                disabled={actionBusy}
                onClick={() => handleAction(() => niftyOptionsApi.stop(), 'Stopped & flattened')}
              >
                <Square className="mr-1.5 h-3.5 w-3.5" />
                Stop & Flatten
              </Button>
            </>
          )}
          <Button
            size="sm"
            variant="secondary"
            disabled={actionBusy || !activeLeg}
            onClick={() => handleAction(() => niftyOptionsApi.squareOff(), 'Squared off')}
          >
            <Zap className="mr-1.5 h-3.5 w-3.5" />
            Square Off Leg
          </Button>
          <Button
            size="sm"
            variant="ghost"
            aria-label="Refresh Nifty options status"
            onClick={() => void loadStatus(false)}
          >
            <RefreshCw className="h-3.5 w-3.5" />
          </Button>
        </div>
      </header>

      {statusLoadFailed && !status && (
        <div
          role="alert"
          className="rounded-md border border-destructive/50 bg-destructive/10 p-3 text-sm text-destructive"
        >
          The current trading destination could not be verified. Refresh the status before starting;
          this runner follows OpenAlgo’s selected destination.
        </div>
      )}

      {status?.state?.halted_reason && (
        <div className="flex items-center gap-2 rounded-md border border-destructive/50 bg-destructive/10 p-3 text-sm text-destructive">
          <ShieldAlert className="h-4 w-4 shrink-0" />
          <span>{status.state.halted_reason}</span>
        </div>
      )}

      <Tabs defaultValue="config" className="space-y-4">
        <TabsList>
          <TabsTrigger value="config">Live Controls & Hot Config</TabsTrigger>
          <TabsTrigger value="monitor">Position & Logs</TabsTrigger>
          <TabsTrigger value="backtest">Backtester (DuckDB)</TabsTrigger>
        </TabsList>

        <TabsContent value="config" className="space-y-4">
          {draft && (
            <div className="grid gap-4 md:grid-cols-2">
              <Card>
                <CardHeader>
                  <CardTitle className="text-base">Signal & Option Buying Rules</CardTitle>
                  <CardDescription>
                    Edit any setting on the fly — applied without restarting or editing code.
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-3">
                  <div className="space-y-1.5">
                    <Label>OpenScript Strategy (.oscript)</Label>
                    <select
                      value={draft.script_file}
                      onChange={(e) => {
                        // A different strategy declares different settings, so the
                        // values saved for the old one would be refused as unknown
                        // fields. Clearing them lets the new strategy's own
                        // defaults apply.
                        const next = e.target.value
                        patchDraft('script_file', next)
                        patchDraft('script_inputs', {})
                      }}
                      className="flex h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
                    >
                      {scripts.map((s) => (
                        <option key={s.file} value={s.file}>
                          {s.title} ({s.file})
                        </option>
                      ))}
                      {!scripts.some((s) => s.file === draft.script_file) && (
                        <option value={draft.script_file}>{draft.script_file}</option>
                      )}
                    </select>
                  </div>

                  <div className="grid grid-cols-2 gap-3">
                    <div className="space-y-1.5">
                      <Label htmlFor="nifty-options-timeframe">Timeframe</Label>
                      <select
                        id="nifty-options-timeframe"
                        value={draft.interval}
                        onChange={(e) =>
                          patchDraft('interval', e.target.value as NiftyOptionsConfig['interval'])
                        }
                        className="flex h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
                      >
                        <option value="1s">1s</option>
                        <option value="2s">2s</option>
                        <option value="3s">3s</option>
                        <option value="5s">5s</option>
                        <option value="10s">10s</option>
                        <option value="15s">15s</option>
                        <option value="1m">1m</option>
                        <option value="3m">3m</option>
                        <option value="5m">5m</option>
                        <option value="15m">15m</option>
                      </select>
                    </div>
                    <div className="space-y-1.5">
                      <Label>Lots (1 lot = 65 qty)</Label>
                      <Input
                        type="number"
                        min={1}
                        max={100}
                        value={draft.lots}
                        onChange={(e) =>
                          patchDraft('lots', Math.max(1, Number.parseInt(e.target.value || '1', 10)))
                        }
                      />
                    </div>
                  </div>

                  <div className="grid grid-cols-3 gap-3">
                    <div className="space-y-1.5">
                      <Label>Product</Label>
                      <select
                        value={draft.product}
                        onChange={(e) =>
                          patchDraft('product', e.target.value as NiftyOptionsConfig['product'])
                        }
                        className="flex h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
                      >
                        <option value="MIS">MIS (Intraday)</option>
                        <option value="NRML">NRML</option>
                      </select>
                    </div>
                    <div className="space-y-1.5">
                      <Label>Weekly Expiry</Label>
                      <select
                        value={draft.expiry_rank}
                        onChange={(e) =>
                          patchDraft(
                            'expiry_rank',
                            e.target.value as NiftyOptionsConfig['expiry_rank']
                          )
                        }
                        className="flex h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
                      >
                        <option value="current_week">Current Week</option>
                        <option value="next_week">Next Week</option>
                        <option value="monthly">Monthly</option>
                      </select>
                    </div>
                    <div className="space-y-1.5">
                      <Label>Direction</Label>
                      <select
                        value={draft.trade_direction}
                        onChange={(e) =>
                          patchDraft(
                            'trade_direction',
                            e.target.value as NiftyOptionsConfig['trade_direction']
                          )
                        }
                        className="flex h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
                      >
                        <option value="BOTH">Both (CE & PE)</option>
                        <option value="CE_ONLY">CE Only</option>
                        <option value="PE_ONLY">PE Only</option>
                      </select>
                    </div>
                  </div>

                  <div className="grid grid-cols-2 gap-3">
                    <div className="space-y-1.5">
                      <Label htmlFor="nifty-options-ce-offset">CE Offset (Strike Step)</Label>
                      <div className="flex items-center gap-1">
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          aria-label="Move CE offset down one strike step"
                          onClick={() => patchDraft('ce_offset', stepOffset(draft.ce_offset, -1))}
                        >
                          -
                        </Button>
                        <select
                          id="nifty-options-ce-offset"
                          value={draft.ce_offset}
                          onChange={(e) => patchDraft('ce_offset', e.target.value)}
                          className="flex h-9 w-full rounded-md border border-input bg-background px-2 text-center font-mono text-sm"
                        >
                          {OFFSET_LIST.map((off) => (
                            <option key={off} value={off}>
                              {off}
                            </option>
                          ))}
                        </select>
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          aria-label="Move CE offset up one strike step"
                          onClick={() => patchDraft('ce_offset', stepOffset(draft.ce_offset, 1))}
                        >
                          +
                        </Button>
                      </div>
                    </div>
                    <div className="space-y-1.5">
                      <Label htmlFor="nifty-options-pe-offset">PE Offset (Strike Step)</Label>
                      <div className="flex items-center gap-1">
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          aria-label="Move PE offset down one strike step"
                          onClick={() => patchDraft('pe_offset', stepOffset(draft.pe_offset, -1))}
                        >
                          -
                        </Button>
                        <select
                          id="nifty-options-pe-offset"
                          value={draft.pe_offset}
                          onChange={(e) => patchDraft('pe_offset', e.target.value)}
                          className="flex h-9 w-full rounded-md border border-input bg-background px-2 text-center font-mono text-sm"
                        >
                          {OFFSET_LIST.map((off) => (
                            <option key={off} value={off}>
                              {off}
                            </option>
                          ))}
                        </select>
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          aria-label="Move PE offset up one strike step"
                          onClick={() => patchDraft('pe_offset', stepOffset(draft.pe_offset, 1))}
                        >
                          +
                        </Button>
                      </div>
                    </div>
                  </div>

                  {(() => {
                    const activeScript = scripts.find((s) => s.file === draft.script_file)
                    const inputs = activeScript?.inputs ?? []
                    if (inputs.length === 0) return null
                    const saved = usableInputs(draft.script_inputs, inputs)
                    return (
                      <div className="space-y-2 rounded-md border p-3">
                        <div className="text-xs font-medium uppercase tracking-wider text-muted-foreground">
                          Strategy Parameters ({activeScript?.title})
                        </div>
                        <div className="grid grid-cols-2 gap-2.5">
                          {inputs.map((inp) => {
                            const key = String(inp.key || inp.name || '')
                            if (!key) return null
                            const label = String(inp.label || key)
                            // The declaration says what the field is. Reading the
                            // runtime type of the default instead is what turned a
                            // tagged default into the text "b,false" and stopped
                            // the strategy from starting.
                            const declaredType = String(inp.type || inp.kind || '').toLowerCase()
                            const fallback = Array.isArray(inp.default) ? undefined : inp.default
                            const rawVal = saved[key] !== undefined ? saved[key] : fallback
                            const isBool = declaredType === 'bool' || typeof fallback === 'boolean'
                            const isNum =
                              declaredType === 'number' ||
                              declaredType === 'int' ||
                              declaredType === 'float'
                            const setInput = (value: string | number | boolean | undefined) => {
                              const next = { ...draft.script_inputs }
                              if (value === undefined) {
                                delete next[key]
                              } else {
                                next[key] = value
                              }
                              patchDraft('script_inputs', next)
                            }
                            if (isBool) {
                              return (
                                <div
                                  key={key}
                                  className="col-span-2 flex items-center justify-between rounded border px-2.5 py-1.5"
                                >
                                  <span className="text-xs">{label}</span>
                                  <Switch
                                    aria-label={label}
                                    checked={rawVal === true}
                                    onCheckedChange={(checked) => setInput(checked)}
                                  />
                                </div>
                              )
                            }
                            return (
                              <div key={key} className="space-y-1">
                                <Label htmlFor={`nifty-script-input-${key}`} className="text-xs">
                                  {label}
                                </Label>
                                <Input
                                  id={`nifty-script-input-${key}`}
                                  type={isNum ? 'number' : 'text'}
                                  className="h-8 text-xs"
                                  min={isNum && typeof inp.min === 'number' ? inp.min : undefined}
                                  max={isNum && typeof inp.max === 'number' ? inp.max : undefined}
                                  step={
                                    isNum && typeof inp.step === 'number' ? inp.step : undefined
                                  }
                                  value={
                                    rawVal === undefined || rawVal === null ? '' : String(rawVal)
                                  }
                                  onChange={(e) => {
                                    const v = e.target.value
                                    setInput(isNum ? (v === '' ? undefined : Number(v)) : v)
                                  }}
                                />
                              </div>
                            )
                          })}
                        </div>
                      </div>
                    )
                  })()}
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <CardTitle className="text-base">Risk, Session & Live Controls</CardTitle>
                  <CardDescription>
                    Updates take effect on the next poll cycle ({draft.poll_seconds}s).
                  </CardDescription>
                </CardHeader>
                <CardContent className="space-y-3">
                  <div className="flex items-center justify-between rounded-md border p-3">
                    <div>
                      <div className="text-sm font-medium">Pause New Entries</div>
                      <div className="text-xs text-muted-foreground">
                        Blocks new CE/PE buys while still managing/exiting any open leg.
                      </div>
                    </div>
                    <Switch
                      checked={draft.pause_new_entries}
                      onCheckedChange={(checked) => patchDraft('pause_new_entries', checked)}
                    />
                  </div>

                  <div className="grid grid-cols-2 gap-3">
                    <div className="space-y-1.5">
                      <Label>Entry Window (IST)</Label>
                      <Input
                        value={draft.entry_window}
                        onChange={(e) => patchDraft('entry_window', e.target.value)}
                      />
                    </div>
                    <div className="space-y-1.5">
                      <Label>EOD Square-Off (IST)</Label>
                      <Input
                        value={draft.eod_squareoff_time}
                        onChange={(e) => patchDraft('eod_squareoff_time', e.target.value)}
                      />
                    </div>
                  </div>

                  <div className="grid grid-cols-2 gap-3">
                    <div className="space-y-1.5">
                      <Label>Option SL (%)</Label>
                      <Input
                        type="number"
                        placeholder="Off"
                        value={draft.option_sl_pct ?? ''}
                        onChange={(e) =>
                          patchDraft(
                            'option_sl_pct',
                            e.target.value === '' ? null : Number(e.target.value)
                          )
                        }
                      />
                    </div>
                    <div className="space-y-1.5">
                      <Label>Option Target (%)</Label>
                      <Input
                        type="number"
                        placeholder="Off"
                        value={draft.option_target_pct ?? ''}
                        onChange={(e) =>
                          patchDraft(
                            'option_target_pct',
                            e.target.value === '' ? null : Number(e.target.value)
                          )
                        }
                      />
                    </div>
                  </div>

                  <div className="grid grid-cols-2 gap-3">
                    <div className="space-y-1.5">
                      <Label>Max Trades / Day (0 = ∞)</Label>
                      <Input
                        type="number"
                        min={0}
                        value={draft.max_trades_per_day}
                        onChange={(e) =>
                          patchDraft(
                            'max_trades_per_day',
                            Math.max(0, Number.parseInt(e.target.value || '0', 10))
                          )
                        }
                      />
                    </div>
                    <div className="space-y-1.5">
                      <Label>Daily Max Loss (INR)</Label>
                      <Input
                        type="number"
                        placeholder="Off"
                        value={draft.daily_max_loss_inr ?? ''}
                        onChange={(e) =>
                          patchDraft(
                            'daily_max_loss_inr',
                            e.target.value === '' ? null : Number(e.target.value)
                          )
                        }
                      />
                    </div>
                  </div>

                  <div className="pt-2">
                    <Button className="w-full" disabled={saving} onClick={handleSaveConfig}>
                      <Save className="mr-1.5 h-4 w-4" />
                      {saving ? 'Applying…' : 'Apply Live Config'}
                    </Button>
                  </div>
                </CardContent>
              </Card>
            </div>
          )}
        </TabsContent>

        <TabsContent value="monitor" className="space-y-4">
          <div className="grid gap-4 md:grid-cols-3">
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-sm">Active Option Leg</CardTitle>
              </CardHeader>
              <CardContent>
                {activeLeg ? (
                  <div className="space-y-1 font-mono text-xs">
                    <div className="text-sm font-semibold">{activeLeg.symbol}</div>
                    <div>
                      {activeLeg.action} {activeLeg.quantity} ({activeLeg.lots} lot) ·{' '}
                      {activeLeg.product}
                    </div>
                    <div>Entry @ {activeLeg.entry_price.toFixed(2)}</div>
                  </div>
                ) : (
                  <div className="text-sm text-muted-foreground">Flat — no option leg open.</div>
                )}
              </CardContent>
            </Card>
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-sm">Today&apos;s Realized PnL</CardTitle>
              </CardHeader>
              <CardContent>
                <div className="font-mono text-lg font-semibold">
                  ₹{(status?.state?.realized_pnl_today ?? 0).toFixed(2)}
                </div>
                <div className="text-xs text-muted-foreground">
                  Trades today: {status?.state?.trades_today ?? 0}
                </div>
              </CardContent>
            </Card>
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-sm">Last Signal</CardTitle>
              </CardHeader>
              <CardContent>
                <div className="font-mono text-sm">{status?.state?.last_signal || 'None'}</div>
                <div className="text-xs text-muted-foreground">
                  Date: {status?.state?.trade_date || '-'}
                </div>
              </CardContent>
            </Card>
          </div>

          <Card>
            <CardHeader className="flex flex-row items-center justify-between">
              <CardTitle className="text-base">Runner Logs</CardTitle>
              <select
                value={selectedLog}
                onChange={(e) => setSelectedLog(e.target.value)}
                className="h-8 rounded-md border border-input bg-background px-2 text-xs"
              >
                {(status?.logs ?? []).map((l) => (
                  <option key={l.name} value={l.name}>
                    {l.name} ({l.size_kb} KB)
                  </option>
                ))}
              </select>
            </CardHeader>
            <CardContent>
              <pre className="max-h-96 overflow-auto rounded-md border bg-muted/40 p-3 font-mono text-xs whitespace-pre-wrap">
                {logText || 'No log output yet.'}
              </pre>
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="backtest" className="space-y-4">
          <Card>
            <CardHeader>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle className="text-base">Nifty Index → ATM Option Backtester</CardTitle>
                  <CardDescription>
                    Uses existing historify.duckdb NIFTY bars + recorded NFO data (or clearly tagged
                    Black-Scholes estimate).
                  </CardDescription>
                </div>
                <div className="flex gap-2">
                  <Link
                    to="/trading"
                    className="inline-flex h-8 items-center rounded border px-2.5 text-xs hover:bg-accent"
                  >
                    Open /trading
                  </Link>
                  <Link
                    to="/stress-test"
                    className="inline-flex h-8 items-center rounded border px-2.5 text-xs hover:bg-accent"
                  >
                    <Activity className="mr-1 h-3.5 w-3.5" />
                    Stress Test Lab
                  </Link>
                </div>
              </div>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="grid gap-3 sm:grid-cols-4">
                <div className="space-y-1.5">
                  <Label>From Date</Label>
                  <Input type="date" value={btStart} onChange={(e) => setBtStart(e.target.value)} />
                </div>
                <div className="space-y-1.5">
                  <Label>To Date</Label>
                  <Input type="date" value={btEnd} onChange={(e) => setBtEnd(e.target.value)} />
                </div>
                <div className="space-y-1.5">
                  <Label>Pricing Mode</Label>
                  <select
                    value={btMode}
                    onChange={(e) =>
                      setBtMode(e.target.value as 'recorded_or_synthetic' | 'spot_only')
                    }
                    className="flex h-9 w-full rounded-md border border-input bg-background px-3 text-sm"
                  >
                    <option value="recorded_or_synthetic">Recorded / Synthetic BS Estimate</option>
                    <option value="spot_only">Spot Index Points Only</option>
                  </select>
                </div>
                <div className="flex items-end">
                  <Button className="w-full" disabled={btRunning} onClick={handleRunBacktest}>
                    {btRunning ? 'Running...' : 'Run Backtest'}
                  </Button>
                </div>
              </div>

              {btResult && (
                <div className="space-y-3">
                  <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
                    <div className="rounded border p-2.5">
                      <div className="text-xs text-muted-foreground">Net Profit</div>
                      <div className="font-mono text-sm font-semibold">
                        ₹{btResult.summary.net_profit}
                      </div>
                    </div>
                    <div className="rounded border p-2.5">
                      <div className="text-xs text-muted-foreground">Trades</div>
                      <div className="font-mono text-sm font-semibold">
                        {btResult.summary.total_trades}
                      </div>
                    </div>
                    <div className="rounded border p-2.5">
                      <div className="text-xs text-muted-foreground">Win Rate</div>
                      <div className="font-mono text-sm font-semibold">
                        {btResult.summary.win_rate_pct}%
                      </div>
                    </div>
                    <div className="rounded border p-2.5">
                      <div className="text-xs text-muted-foreground">Max DD</div>
                      <div className="font-mono text-sm font-semibold">
                        {btResult.summary.max_drawdown_pct}%
                      </div>
                    </div>
                    <div className="rounded border p-2.5">
                      <div className="text-xs text-muted-foreground">Recorded / Synthetic</div>
                      <div className="font-mono text-sm font-semibold">
                        {btResult.data_coverage.recorded_option_trades} /{' '}
                        {btResult.data_coverage.synthetic_option_trades}
                      </div>
                    </div>
                  </div>
                </div>
              )}
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>
    </div>
  )
}
