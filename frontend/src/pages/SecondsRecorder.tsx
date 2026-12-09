import { useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router'
import {
  Activity,
  ArrowLeft,
  Clock,
  Database,
  ExternalLink,
  LineChart,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Square,
  Trash2,
  Wifi,
  WifiOff,
} from 'lucide-react'
import {
  type RecorderConfig,
  type RecorderEntry,
  type RecorderStatus,
  secondsRecorderApi,
} from '@/api/secondsRecorder'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { showToast } from '@/utils/toast'

interface SearchHit {
  symbol: string
  name: string
  exchange: string
  token?: string
}

const EXCHANGES = ['ALL', 'NFO', 'NSE_INDEX', 'BSE_INDEX', 'BFO', 'NSE', 'BSE', 'MCX', 'CDS']
const QUICK_UNDERLYINGS = ['NIFTY', 'BANKNIFTY', 'FINNIFTY', 'MIDCPNIFTY', 'SENSEX']
const QUICK_OFFSETS = ['ATM', 'ITM1', 'ITM2', 'ITM3', 'OTM1', 'OTM2', 'OTM3']

function stateBadgeVariant(state: RecorderStatus['state']): {
  label: string
  className: string
} {
  switch (state) {
    case 'recording':
      return {
        label: 'Recording 1s',
        className: 'bg-emerald-500/15 text-emerald-500 border-emerald-500/30',
      }
    case 'armed':
      return {
        label: 'Scheduled (Auto)',
        className: 'bg-sky-500/15 text-sky-400 border-sky-500/30',
      }
    case 'waiting_auth':
      return {
        label: 'Waiting for broker sign-in',
        className: 'bg-amber-500/15 text-amber-400 border-amber-500/30',
      }
    default:
      return {
        label: 'Stopped',
        className: 'bg-muted text-muted-foreground border-border',
      }
  }
}

export default function SecondsRecorder() {
  const [status, setStatus] = useState<RecorderStatus | null>(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)

  // Add static symbol
  const [query, setQuery] = useState('')
  const [exchange, setExchange] = useState('ALL')
  const [searchHits, setSearchHits] = useState<SearchHit[]>([])
  const [showHits, setShowHits] = useState(false)
  const searchBoxRef = useRef<HTMLDivElement>(null)

  // Quick-add dynamic option
  const [optUnderlying, setOptUnderlying] = useState('NIFTY')
  const [optOffset, setOptOffset] = useState('OTM1')
  const [optType, setOptType] = useState<'CE' | 'PE'>('CE')

  const refreshStatus = useCallback(async () => {
    try {
      const next = await secondsRecorderApi.getStatus()
      setStatus(next)
    } catch (err) {
      console.error('Failed to fetch seconds recorder status', err)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void refreshStatus()
    const timer = window.setInterval(() => {
      void refreshStatus()
    }, 2000)
    return () => window.clearInterval(timer)
  }, [refreshStatus])

  // Close autocomplete on outside click
  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (searchBoxRef.current && !searchBoxRef.current.contains(e.target as Node)) {
        setShowHits(false)
      }
    }
    document.addEventListener('mousedown', handler)
    return () => document.removeEventListener('mousedown', handler)
  }, [])

  // Debounced symbol search
  useEffect(() => {
    const trimmed = query.trim()
    if (trimmed.length < 2) {
      setSearchHits([])
      setShowHits(false)
      return
    }
    const timer = window.setTimeout(async () => {
      try {
        const params = new URLSearchParams({ q: trimmed })
        if (exchange && exchange !== 'ALL') {
          params.set('exchange', exchange)
        }
        const res = await fetch(`/search/api/search?${params}`, { credentials: 'include' })
        const json = await res.json()
        setSearchHits((json.results || []).slice(0, 15))
        setShowHits(true)
      } catch {
        setSearchHits([])
      }
    }, 250)
    return () => window.clearTimeout(timer)
  }, [query, exchange])

  const patchConfig = async (patch: Partial<RecorderConfig>, toastMsg?: string) => {
    setBusy(true)
    try {
      await secondsRecorderApi.updateConfig(patch)
      await refreshStatus()
      if (toastMsg) showToast.success(toastMsg, 'historify')
    } catch {
      showToast.error('Failed to save recorder configuration', 'historify')
    } finally {
      setBusy(false)
    }
  }

  const toggleEntry = async (entryId: string, enabled: boolean) => {
    if (!status) return
    const nextSymbols = status.config.symbols.map((s) =>
      s.id === entryId ? { ...s, enabled } : s
    )
    await patchConfig({ symbols: nextSymbols })
  }

  const removeEntry = async (entryId: string) => {
    if (!status) return
    const nextSymbols = status.config.symbols.filter((s) => s.id !== entryId)
    await patchConfig({ symbols: nextSymbols }, 'Symbol removed')
  }

  const addSymbolEntry = async (symArg?: string, exchArg?: string) => {
    if (!status) return
    const sym = (symArg ?? query).trim().toUpperCase()
    let exch = (exchArg ?? exchange).trim().toUpperCase()
    if (!sym) {
      showToast.warning('Enter a symbol first', 'historify')
      return
    }
    if (exch === 'ALL') {
      const exactHit = searchHits.find((h) => h.symbol.toUpperCase() === sym)
      if (exactHit) {
        exch = exactHit.exchange.toUpperCase()
      } else if (/(FUT|CE|PE)$/.test(sym)) {
        exch = 'NFO'
      } else if (searchHits.length > 0) {
        exch = searchHits[0].exchange.toUpperCase()
      } else {
        showToast.warning('Select a contract from the search dropdown or choose an exchange', 'historify')
        return
      }
    }
    const duplicate = status.config.symbols.some(
      (s) => s.kind === 'symbol' && s.symbol.toUpperCase() === sym && s.exchange.toUpperCase() === exch
    )
    if (duplicate) {
      showToast.warning(`${exch}:${sym} is already in the list`, 'historify')
      return
    }
    const newEntry: RecorderEntry = {
      id: `${exch.toLowerCase()}-${sym.toLowerCase()}-${Date.now()}`,
      kind: 'symbol',
      symbol: sym,
      exchange: exch,
      label: sym,
      mode: 'Quote',
      enabled: true,
    }
    setQuery('')
    setShowHits(false)
    await patchConfig({ symbols: [...status.config.symbols, newEntry] }, `Added ${exch}:${sym}`)
  }

  const addDynamicOptionEntry = async () => {
    if (!status) return
    const exch = ['SENSEX', 'BANKEX', 'SENSEX50'].includes(optUnderlying) ? 'BFO' : 'NFO'
    const duplicate = status.config.symbols.some(
      (s) =>
        s.kind === 'auto_opt' &&
        s.underlying === optUnderlying &&
        s.offset === optOffset &&
        s.option_type === optType
    )
    if (duplicate) {
      showToast.warning(`${optUnderlying} ${optOffset} ${optType} is already in the list`, 'historify')
      return
    }
    const newEntry: RecorderEntry = {
      id: `${optUnderlying.toLowerCase()}-${optOffset.toLowerCase()}-${optType.toLowerCase()}-${Date.now()}`,
      kind: 'auto_opt',
      underlying: optUnderlying,
      offset: optOffset,
      option_type: optType,
      symbol: '',
      exchange: exch,
      label: `${optUnderlying} ${optOffset} ${optType === 'CE' ? 'Call' : 'Put'}`,
      mode: 'Quote',
      enabled: true,
    }
    await patchConfig(
      { symbols: [...status.config.symbols, newEntry] },
      `Added ${optUnderlying} ${optOffset} ${optType}`
    )
  }

  const handleAction = async (
    fn: () => Promise<RecorderStatus>,
    successMsg: string
  ) => {
    setBusy(true)
    try {
      const next = await fn()
      setStatus(next)
      showToast.success(successMsg, 'historify')
    } catch {
      showToast.error('Action failed', 'historify')
    } finally {
      setBusy(false)
    }
  }

  const openPopoutWindow = () => {
    window.open(
      '/historify/seconds-recorder',
      'OpenAlgoSecondsRecorder',
      'popup=yes,width=1200,height=820,resizable=yes,scrollbars=yes'
    )
  }

  const isPopup = Boolean(window.opener)
  const badge = stateBadgeVariant(status?.state ?? 'stopped')
  const cfg = status?.config
  const entries = status?.entries ?? []

  return (
    <div className="flex-1 min-h-0 overflow-y-auto bg-background text-foreground p-4 md:p-6">
      <div className="max-w-7xl mx-auto space-y-4">
        {/* Header */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border pb-4">
          <div className="flex items-center gap-3">
            {!isPopup && (
              <Link to="/historify">
                <Button variant="ghost" size="sm" className="h-8 px-2">
                  <ArrowLeft className="h-4 w-4 mr-1" />
                  Historify
                </Button>
              </Link>
            )}
            <div>
              <div className="flex items-center gap-2">
                <Activity className="h-5 w-5 text-emerald-500" />
                <h1 className="text-xl font-semibold tracking-tight">
                  Live Seconds Recorder (1s → DuckDB)
                </h1>
                <Badge variant="outline" className={badge.className}>
                  {badge.label}
                </Badge>
              </div>
              <p className="text-xs text-muted-foreground mt-0.5">
                {status?.state_reason ||
                  'Runs automatically inside the OpenAlgo server and stores 1s OHLCV + OI bars in Historify DuckDB.'}
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {!isPopup && (
              <Button variant="outline" size="sm" onClick={openPopoutWindow}>
                <ExternalLink className="h-4 w-4 mr-1.5" />
                Separate Window
              </Button>
            )}
            <Link to="/historify/charts">
              <Button variant="outline" size="sm">
                <LineChart className="h-4 w-4 mr-1.5" />
                Open Charts
              </Button>
            </Link>
            <Link to="/trading">
              <Button variant="outline" size="sm">
                Trading & Backtest
              </Button>
            </Link>
          </div>
        </div>

        {/* Summary KPI Cards */}
        <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
          <Card>
            <CardContent className="p-3.5">
              <div className="flex items-center justify-between text-xs text-muted-foreground">
                <span>WebSocket Feed</span>
                {status?.ws_connected ? (
                  <Wifi className="h-3.5 w-3.5 text-emerald-500" />
                ) : (
                  <WifiOff className="h-3.5 w-3.5 text-amber-500" />
                )}
              </div>
              <div className="text-lg font-semibold mt-1">
                {status?.ws_connected ? 'Connected' : 'Standby'}
              </div>
              <div className="text-[11px] text-muted-foreground mt-0.5">
                Broker: {(status?.broker || 'Not logged in').toUpperCase()}
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardContent className="p-3.5">
              <div className="flex items-center justify-between text-xs text-muted-foreground">
                <span>Subscribed Charts</span>
                <Database className="h-3.5 w-3.5 text-sky-400" />
              </div>
              <div className="text-lg font-semibold mt-1 tabular-nums">
                {status?.stats.enabled_count ?? 0} /{' '}
                {status?.broker_limits.max_quote_symbols?.toLocaleString() ?? '5,000'}
              </div>
              <div className="text-[11px] text-muted-foreground mt-0.5 truncate">
                {status?.broker_limits.note || 'API allows thousands of Quote streams'}
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardContent className="p-3.5">
              <div className="flex items-center justify-between text-xs text-muted-foreground">
                <span>Live Throughput</span>
                <Activity className="h-3.5 w-3.5 text-emerald-500" />
              </div>
              <div className="text-lg font-semibold mt-1 tabular-nums">
                {status?.stats.ticks_per_sec ?? 0} ticks/s
              </div>
              <div className="text-[11px] text-muted-foreground mt-0.5 tabular-nums">
                {(status?.stats.total_ticks ?? 0).toLocaleString()} ticks received
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardContent className="p-3.5">
              <div className="flex items-center justify-between text-xs text-muted-foreground">
                <span>1s Bars Saved</span>
                <Clock className="h-3.5 w-3.5 text-violet-400" />
              </div>
              <div className="text-lg font-semibold mt-1 tabular-nums">
                {(status?.stats.total_bars_written ?? 0).toLocaleString()}
              </div>
              <div className="text-[11px] text-muted-foreground mt-0.5">
                Last flush: {status?.stats.last_flush_at || 'Pending'}
              </div>
            </CardContent>
          </Card>
        </div>

        {/* Controls & Schedule */}
        <Card>
          <CardHeader className="pb-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <CardTitle className="text-base">Automatic Recording & Schedule</CardTitle>
                <CardDescription>
                  As long as the OpenAlgo server is running and broker login is active, enabled
                  instruments are saved automatically to DuckDB (`1s`).
                </CardDescription>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  size="sm"
                  onClick={() =>
                    void handleAction(secondsRecorderApi.start, 'Started recording immediately')
                  }
                  disabled={busy || status?.state === 'recording'}
                >
                  <Play className="h-3.5 w-3.5 mr-1.5" />
                  Start Now
                </Button>
                <Button
                  size="sm"
                  variant="destructive"
                  onClick={() =>
                    void handleAction(
                      secondsRecorderApi.stop,
                      'Stopped recording and flushed bars to DuckDB'
                    )
                  }
                  disabled={busy || status?.state === 'stopped'}
                >
                  <Square className="h-3.5 w-3.5 mr-1.5" />
                  Stop & Flush
                </Button>
                {status?.manual_override !== null && (
                  <Button
                    size="sm"
                    variant="outline"
                    onClick={() =>
                      void handleAction(
                        secondsRecorderApi.autoMode,
                        'Returned to automatic market-hours schedule'
                      )
                    }
                    disabled={busy}
                  >
                    Follow Auto Schedule
                  </Button>
                )}
              </div>
            </div>
          </CardHeader>
          <CardContent className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4 pt-1">
            <div className="flex items-center justify-between rounded-md border border-border px-3 py-2">
              <div>
                <Label className="text-sm font-medium">Auto-Record on Server Boot</Label>
                <p className="text-[11px] text-muted-foreground">
                  Starts without manual action
                </p>
              </div>
              <Switch
                checked={Boolean(cfg?.auto_enabled)}
                disabled={!cfg || busy}
                onCheckedChange={(checked) =>
                  void patchConfig({ auto_enabled: checked }, 'Updated auto-record setting')
                }
              />
            </div>

            <div className="flex items-center justify-between rounded-md border border-border px-3 py-2">
              <div className="space-y-1">
                <Label className="text-sm font-medium">Market Hours Window (IST)</Label>
                <div className="flex items-center gap-1.5">
                  <Input
                    type="time"
                    value={cfg?.market_start ?? '09:15'}
                    className="h-7 w-24 text-xs"
                    onChange={(e) => void patchConfig({ market_start: e.target.value })}
                  />
                  <span className="text-xs text-muted-foreground">to</span>
                  <Input
                    type="time"
                    value={cfg?.market_end ?? '15:30'}
                    className="h-7 w-24 text-xs"
                    onChange={(e) => void patchConfig({ market_end: e.target.value })}
                  />
                </div>
              </div>
              <Switch
                checked={Boolean(cfg?.market_hours_only)}
                disabled={!cfg || busy}
                onCheckedChange={(checked) => void patchConfig({ market_hours_only: checked })}
              />
            </div>

            <div className="flex items-center justify-between rounded-md border border-border px-3 py-2">
              <div>
                <Label className="text-sm font-medium">Fill Quiet Seconds</Label>
                <p className="text-[11px] text-muted-foreground">
                  Carry flat price when no tick arrives
                </p>
              </div>
              <Switch
                checked={Boolean(cfg?.fill_empty_seconds)}
                disabled={!cfg || busy}
                onCheckedChange={(checked) => void patchConfig({ fill_empty_seconds: checked })}
              />
            </div>

            <div className="flex items-center justify-between rounded-md border border-border px-3 py-2">
              <div>
                <Label className="text-sm font-medium">Raw Ticks Backup</Label>
                <p className="text-[11px] text-muted-foreground">
                  Also save JSONL in data/raw_ticks
                </p>
              </div>
              <Switch
                checked={Boolean(cfg?.save_raw_ticks)}
                disabled={!cfg || busy}
                onCheckedChange={(checked) => void patchConfig({ save_raw_ticks: checked })}
              />
            </div>
          </CardContent>
        </Card>

        {/* Symbols Selection & Live Table */}
        <Card>
          <CardHeader className="pb-3">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <CardTitle className="text-base">
                  Charts Selected for Seconds Data ({entries.filter((e) => e.enabled).length} active)
                </CardTitle>
                <CardDescription>
                  Spots, nearest futures, and fixed 100-pt NIFTY / 500-pt BANKNIFTY option ladders
                  (10 closest strikes, CE + PE) lock at market open and record all day.
                </CardDescription>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  disabled={busy}
                  onClick={() =>
                    void handleAction(
                      secondsRecorderApi.resolveNow,
                      'Refreshed futures & option strike ladders'
                    )
                  }
                >
                  <RefreshCw className="h-3.5 w-3.5 mr-1.5" />
                  Resolve Strikes Now
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  disabled={busy}
                  onClick={() =>
                    void handleAction(
                      secondsRecorderApi.resetDefaults,
                      'Loaded default 44-chart preset (Spot, Futures & 10-strike NIFTY/BANKNIFTY ladders)'
                    )
                  }
                >
                  <RotateCcw className="h-3.5 w-3.5 mr-1.5" />
                  Reset Default Preset
                </Button>
              </div>
            </div>

            {/* Add Custom Symbol */}
            <div className="flex flex-col sm:flex-row gap-2 pt-3">
              <div ref={searchBoxRef} className="relative flex-1">
                <Input
                  aria-label="Add symbol to record"
                  autoComplete="off"
                  name="record-symbol"
                  spellCheck={false}
                  placeholder="Add symbol to record (e.g., NIFTY, RELIANCE, NIFTY26DECFUT)…"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') void addSymbolEntry()
                  }}
                  className="h-9"
                />
                {showHits && searchHits.length > 0 && (
                  <div className="absolute top-full left-0 right-0 mt-1 bg-popover border border-border rounded-md shadow-lg z-50 max-h-60 overflow-auto">
                    {searchHits.map((hit) => (
                      <button
                        type="button"
                        key={`${hit.exchange}-${hit.symbol}`}
                        className="w-full text-left px-3 py-2 hover:bg-muted cursor-pointer"
                        onClick={() => void addSymbolEntry(hit.symbol, hit.exchange)}
                      >
                        <div className="font-medium text-sm">{hit.symbol}</div>
                        <div className="text-xs text-muted-foreground">
                          {hit.name} · {hit.exchange}
                        </div>
                      </button>
                    ))}
                  </div>
                )}
              </div>
              <Select value={exchange} onValueChange={setExchange}>
                <SelectTrigger className="w-full sm:w-36 h-9">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {EXCHANGES.map((ex) => (
                    <SelectItem key={ex} value={ex}>
                      {ex === 'ALL' ? 'All Exchanges' : ex}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <Button size="sm" className="h-9" onClick={() => void addSymbolEntry()} disabled={busy}>
                <Plus className="h-4 w-4 mr-1" />
                Add Chart
              </Button>
            </div>

            {/* Quick Add Dynamic ATM / Offset Option */}
            <div className="flex flex-wrap items-center gap-2 pt-2 text-xs">
              <span className="text-muted-foreground">Quick Add Auto Option:</span>
              <Select value={optUnderlying} onValueChange={setOptUnderlying}>
                <SelectTrigger className="w-32 h-8 text-xs">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {QUICK_UNDERLYINGS.map((u) => (
                    <SelectItem key={u} value={u}>
                      {u}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <Select value={optOffset} onValueChange={setOptOffset}>
                <SelectTrigger className="w-24 h-8 text-xs">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {QUICK_OFFSETS.map((off) => (
                    <SelectItem key={off} value={off}>
                      {off}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <Select value={optType} onValueChange={(v) => setOptType(v as 'CE' | 'PE')}>
                <SelectTrigger className="w-20 h-8 text-xs">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="CE">CE</SelectItem>
                  <SelectItem value="PE">PE</SelectItem>
                </SelectContent>
              </Select>
              <Button
                variant="outline"
                size="sm"
                className="h-8 text-xs"
                onClick={() => void addDynamicOptionEntry()}
                disabled={busy}
              >
                <Plus className="h-3.5 w-3.5 mr-1" />
                Add Option
              </Button>
            </div>
          </CardHeader>

          <CardContent className="p-0">
            <div className="overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-10 text-center">On</TableHead>
                    <TableHead>Chart / Role</TableHead>
                    <TableHead>Resolved Symbol</TableHead>
                    <TableHead>Exchange</TableHead>
                    <TableHead>Feed</TableHead>
                    <TableHead className="text-right">LTP</TableHead>
                    <TableHead className="text-right">Volume</TableHead>
                    <TableHead className="text-right">1s Bars</TableHead>
                    <TableHead className="text-right">Last Tick</TableHead>
                    <TableHead className="text-right w-28">Actions</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {loading ? (
                    <TableRow>
                      <TableCell colSpan={10} className="text-center py-8 text-muted-foreground">
                        Loading recorder state…
                      </TableCell>
                    </TableRow>
                  ) : entries.length === 0 ? (
                    <TableRow>
                      <TableCell colSpan={10} className="text-center py-8 text-muted-foreground">
                        No charts configured. Click "Reset Default Preset" or add a symbol above.
                      </TableCell>
                    </TableRow>
                  ) : (
                    entries.map((item) => {
                      const sym = item.resolved_symbol || item.symbol
                      return (
                        <TableRow key={item.id}>
                          <TableCell className="text-center">
                            <Checkbox
                              checked={item.enabled}
                              onCheckedChange={(checked) =>
                                void toggleEntry(item.id, Boolean(checked))
                              }
                            />
                          </TableCell>
                          <TableCell>
                            <div className="font-medium text-sm">
                              {item.label || sym || item.underlying}
                            </div>
                            <div className="text-[11px] text-muted-foreground">
                              {item.kind === 'auto_fut'
                                ? `Auto Nearest Future (${item.underlying})`
                                : item.kind === 'auto_strike'
                                  ? `Fixed ${item.strike_step}-pt Ladder #${(item.ladder_index ?? 0) + 1} ${item.option_type} (${item.underlying})`
                                  : item.kind === 'auto_opt'
                                    ? `Auto ${item.offset} ${item.option_type} (${item.underlying})`
                                    : 'Fixed Symbol'}
                            </div>
                          </TableCell>
                          <TableCell className="font-mono text-xs">
                            {sym ? (
                              <span>{sym}</span>
                            ) : (
                              <span className="text-amber-400">
                                {item.resolve_error || 'Pending resolution'}
                              </span>
                            )}
                          </TableCell>
                          <TableCell>
                            <Badge variant="outline" className="text-[10px]">
                              {item.exchange}
                            </Badge>
                          </TableCell>
                          <TableCell>
                            {item.subscribed ? (
                              <Badge
                                variant="outline"
                                className="bg-emerald-500/15 text-emerald-500 border-emerald-500/30 text-[10px]"
                              >
                                Live
                              </Badge>
                            ) : (
                              <Badge variant="outline" className="text-[10px] text-muted-foreground">
                                Idle
                              </Badge>
                            )}
                          </TableCell>
                          <TableCell className="text-right font-mono text-xs tabular-nums">
                            {item.last_ltp != null ? item.last_ltp.toFixed(2) : '-'}
                          </TableCell>
                          <TableCell className="text-right font-mono text-xs tabular-nums">
                            {item.last_volume != null ? item.last_volume.toLocaleString() : '-'}
                          </TableCell>
                          <TableCell className="text-right font-mono text-xs tabular-nums">
                            {(item.bars_written_today ?? 0).toLocaleString()}
                          </TableCell>
                          <TableCell className="text-right font-mono text-xs text-muted-foreground">
                            {item.last_tick_at || '-'}
                          </TableCell>
                          <TableCell className="text-right">
                            <div className="flex items-center justify-end gap-1">
                              {sym && (
                                <Link
                                  to={`/historify/charts/${encodeURIComponent(sym)}?exchange=${item.exchange}&interval=5s`}
                                  title="Open 5s chart in Historify Charts"
                                >
                                  <Button
                                    variant="ghost"
                                    size="icon"
                                    className="h-7 w-7"
                                    aria-label={`Open 5s chart for ${sym} in Historify`}
                                  >
                                    <LineChart className="h-3.5 w-3.5" />
                                  </Button>
                                </Link>
                              )}
                              <Button
                                variant="ghost"
                                size="icon"
                                className="h-7 w-7 text-destructive hover:text-destructive"
                                onClick={() => void removeEntry(item.id)}
                                title="Remove"
                                aria-label={`Remove ${sym || item.underlying} from recorder`}
                              >
                                <Trash2 className="h-3.5 w-3.5" />
                              </Button>
                            </div>
                          </TableCell>
                        </TableRow>
                      )
                    })
                  )}
                </TableBody>
              </Table>
            </div>
          </CardContent>
        </Card>
      </div>
    </div>
  )
}
