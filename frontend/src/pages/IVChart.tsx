/**
 * Option Greeks: the ATM call's and put's IV, Delta, Theta, Vega and Gamma over
 * the session, one tab per metric, the call beside the put.
 *
 * Drawn by openalgo-charts, the engine /trading uses, driven the way the other
 * read-only charts drive it (`BacktestChart`, `CandleViz`): `createChart` on a
 * host div per panel, the app's theme tokens through `buildChartTheme`, and a
 * theme change applied with `setTheme` rather than by rebuilding ten charts.
 *
 * The call is drawn in the theme's up colour and the put in its down colour,
 * the green and red the panel headings and the info bar already use for them.
 *
 * Times arrive from the backend as real UTC seconds and are handed over as
 * they are: the engine labels them in IST itself, which is its default zone,
 * and switches from clock to date at a day boundary on a multi-day range.
 */

import { Check, ChevronDown } from 'lucide-react'
import { type Chart, createChart, type SeriesApi } from 'openalgo-charts'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { type IVChartData, ivChartApi } from '@/api/iv-chart'
import {
  TOOL_COMBOBOX,
  TOOL_COMBOBOX_VALUE,
  TOOL_PRIMARY,
  TOOL_SELECT,
  ToolControlBand,
} from '@/components/options-a/ToolControls'
import { Button } from '@/components/ui/button'
import {
  Command,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from '@/components/ui/command'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useSupportedExchanges } from '@/hooks/useSupportedExchanges'
import { serverSentence } from '@/lib/serverSentence'
import { buildChartTheme } from '@/lib/trading/chartTheme'
import { formatIndian, formatPercent, formatStrike } from '@/lib/trading/format'
import { cn } from '@/lib/utils'
import { type AppMode, type ThemeMode, useThemeStore } from '@/stores/themeStore'
import { showToast } from '@/utils/toast'

// FNO_EXCHANGES and DEFAULT_UNDERLYINGS are now provided by useSupportedExchanges() hook

const METRICS = ['iv', 'delta', 'theta', 'vega', 'gamma'] as const
type MetricKey = (typeof METRICS)[number]

const METRIC_CONFIG: Record<
  MetricKey,
  { label: string; ceTitle: string; peTitle: string; formatter: (v: number) => string }
> = {
  iv: {
    label: 'IV',
    ceTitle: 'CE IV',
    peTitle: 'PE IV',
    formatter: (v) => formatPercent(v, 2),
  },
  delta: {
    label: 'Delta',
    ceTitle: 'CE Delta',
    peTitle: 'PE Delta',
    formatter: (v) => formatIndian(v, 4),
  },
  theta: {
    label: 'Theta',
    ceTitle: 'CE Theta',
    peTitle: 'PE Theta',
    formatter: (v) => formatIndian(v, 4),
  },
  vega: {
    label: 'Vega',
    ceTitle: 'CE Vega',
    peTitle: 'PE Vega',
    formatter: (v) => formatIndian(v, 4),
  },
  gamma: {
    label: 'Gamma',
    ceTitle: 'CE Gamma',
    peTitle: 'PE Gamma',
    formatter: (v) => formatIndian(v, 6),
  },
}

// Each chart's host: 350 high on a phone, and from the tablet up the height
// the frame (--frame-h) and the page's bands leave. The engine follows the
// host's size itself.
const CHART_HOST =
  'relative h-[350px] w-full md:h-[max(350px,calc(100dvh-var(--frame-h)-10rem))] xl:h-[max(350px,calc(100dvh-var(--frame-h)-9.75rem))]'

function convertExpiryForAPI(expiry: string): string {
  if (!expiry) return ''
  const parts = expiry.split('-')
  if (parts.length === 3) {
    return `${parts[0]}${parts[1].toUpperCase()}${parts[2].slice(-2)}`
  }
  return expiry.replace(/-/g, '').toUpperCase()
}

const SIDES = ['ce', 'pe'] as const
type Side = (typeof SIDES)[number]

interface ChartInstance {
  chart: Chart
  series: SeriesApi
  side: Side
}

/**
 * One panel's palette: the app's theme, with the side's colour as its line and
 * its current-value tag. The tag would otherwise turn green or red with the
 * last move, which on a put drawn in red reads as a second, unrelated signal.
 */
function sideTheme(mode: ThemeMode, appMode: AppMode, side: Side) {
  const theme = buildChartTheme(mode, appMode)
  const color = side === 'ce' ? theme.upColor : theme.downColor
  return { theme: { ...theme, lastPriceUp: color, lastPriceDown: color }, color }
}

export default function IVChart() {
  const mode = useThemeStore((state) => state.mode)
  const appMode = useThemeStore((state) => state.appMode)
  const { toolsFnoExchanges, defaultToolsFnoExchange, defaultUnderlyings } = useSupportedExchanges()

  // Control state
  const [isLoading, setIsLoading] = useState(false)
  const requestIdRef = useRef(0)
  const [activeTab, setActiveTab] = useState<MetricKey>('iv')
  const [selectedExchange, setSelectedExchange] = useState(defaultToolsFnoExchange)
  const [underlyings, setUnderlyings] = useState<string[]>(
    defaultUnderlyings[defaultToolsFnoExchange] || []
  )
  const [underlyingOpen, setUnderlyingOpen] = useState(false)
  const [selectedUnderlying, setSelectedUnderlying] = useState(
    defaultUnderlyings[defaultToolsFnoExchange]?.[0] || ''
  )
  const [expiries, setExpiries] = useState<string[]>([])
  const [selectedExpiry, setSelectedExpiry] = useState('')
  const [intervals, setIntervals] = useState<string[]>([])
  const [selectedInterval, setSelectedInterval] = useState('5m')
  const [selectedDays, setSelectedDays] = useState('1')
  const [chartData, setChartData] = useState<IVChartData | null>(null)

  // Re-sync exchange when broker capabilities load asynchronously
  useEffect(() => {
    setSelectedExchange((prev) =>
      prev && toolsFnoExchanges.some((ex) => ex.value === prev) ? prev : defaultToolsFnoExchange
    )
  }, [defaultToolsFnoExchange, toolsFnoExchanges])

  // Chart refs
  const containerRefs = useRef<Map<string, HTMLDivElement>>(new Map())
  const chartsRef = useRef<Map<string, ChartInstance>>(new Map())
  const chartDataRef = useRef<IVChartData | null>(null)

  // Send NFO/BFO directly — backend resolves correct exchange for index vs stock

  // Stable ref callbacks - one per chart container, never recreated
  const refCallbacks = useMemo(() => {
    const cbs: Record<string, (el: HTMLDivElement | null) => void> = {}
    for (const metric of METRICS) {
      for (const type of ['ce', 'pe']) {
        const key = `${metric}-${type}`
        cbs[key] = (el: HTMLDivElement | null) => {
          if (el) containerRefs.current.set(key, el)
          else containerRefs.current.delete(key)
        }
      }
    }
    return cbs
  }, [])

  // ── Data update ─────────────────────────────────────────────────

  const updateAllCharts = useCallback((data: IVChartData) => {
    for (const metric of METRICS) {
      for (const optType of ['CE', 'PE'] as const) {
        const key = `${metric}-${optType.toLowerCase()}`
        const inst = chartsRef.current.get(key)
        if (!inst) continue

        const seriesData = data.series.find((s) => s.option_type === optType)
        if (!seriesData) continue

        // Real UTC seconds, handed over as they are: see the module docstring.
        const points = seriesData.iv_data
          .filter((p) => p[metric] !== null)
          .map((p) => ({ time: p.time, value: p[metric] as number }))
          .sort((a, b) => a.time - b.time)

        inst.series.setData(points)
        inst.chart.fitContent()
      }
    }
  }, [])

  // ── Chart initialization (all 10 charts) ────────────────────────

  // Built once. The engine tracks each container's size itself, so a window
  // resize or a tab switch needs nothing from here, and a theme change is the
  // effect below: the theme is read here for the first paint only.
  // biome-ignore lint/correctness/useExhaustiveDependencies: theme excluded; handled by the re-theme effect
  useEffect(() => {
    const built = chartsRef.current
    const hosts: HTMLDivElement[] = []

    for (const metric of METRICS) {
      for (const side of SIDES) {
        const key = `${metric}-${side}`
        const container = containerRefs.current.get(key)
        if (!container) continue

        const cfg = METRIC_CONFIG[metric]
        const title = side === 'ce' ? cfg.ceTitle : cfg.peTitle
        const { theme, color } = sideTheme(mode, appMode, side)

        const chart = createChart(container, {
          theme,
          ariaLabel: `${title} chart`,
          // A read-only study: the keyboard belongs to the page, and the hover
          // zoom rail is more chrome than a half-width panel has room for.
          shortcuts: false,
          timeNavigator: false,
        })
        const series = chart.addSeries('line', {
          priceScaleId: 'right',
          style: { color, lineWidth: 2, title },
          priceFormat: { type: 'custom', formatter: cfg.formatter },
        })
        series.priceScale().setOptions({ marginTop: 0.1, marginBottom: 0.1 })

        built.set(key, { chart, series, side })
        hosts.push(container)
      }
    }

    // Re-apply data to newly created charts
    if (chartDataRef.current) updateAllCharts(chartDataRef.current)

    return () => {
      for (const [, inst] of built) inst.chart.destroy()
      built.clear()
      // `destroy` releases the engine's listeners; clearing the host is what
      // guarantees a remount starts on an empty div rather than stacking a
      // second canvas on the first.
      for (const host of hosts) host.innerHTML = ''
    }
    // react-doctor-disable-next-line react-doctor/exhaustive-deps -- the theme is read for the first paint only; the re-theme effect below restyles the built charts in place, where rebuilding them would drop their data
  }, [updateAllCharts])

  // ── Theme ───────────────────────────────────────────────────────

  // Re-theme every chart in place, and recolour each line with its side.
  useEffect(() => {
    for (const [, inst] of chartsRef.current) {
      const { theme, color } = sideTheme(mode, appMode, inst.side)
      inst.chart.setTheme(theme)
      inst.series.applyOptions({ color })
    }
  }, [mode, appMode])

  // ── Data fetching ───────────────────────────────────────────────

  // Run once on mount to load the available interval list. The selection is
  // checked against it as it stands when the list arrives, not as it was at
  // mount, so a choice the trader made meanwhile is kept if the list offers it.
  useEffect(() => {
    const fetchIntervals = async () => {
      try {
        const res = await ivChartApi.getIntervals()
        if (res.status === 'success' && res.data) {
          const all = [
            ...(res.data.seconds || []),
            ...(res.data.minutes || []),
            ...(res.data.hours || []),
          ]
          setIntervals(all.length > 0 ? all : ['1m', '3m', '5m', '10m', '15m', '30m', '1h'])
          if (all.length > 0) {
            setSelectedInterval((current) =>
              all.includes(current) ? current : all.includes('5m') ? '5m' : all[0]
            )
          }
        }
      } catch {
        setIntervals(['1m', '3m', '5m', '10m', '15m', '30m', '1h'])
      }
    }
    fetchIntervals()
  }, [])

  // Fetch underlyings when exchange changes
  useEffect(() => {
    const defaults = defaultUnderlyings[selectedExchange] || []
    setUnderlyings(defaults)
    setSelectedUnderlying(defaults[0] || '')
    setExpiries([])
    setSelectedExpiry('')
    setChartData(null)
    chartDataRef.current = null

    let cancelled = false
    const fetchUnderlyings = async () => {
      try {
        const response = await ivChartApi.getUnderlyings(selectedExchange)
        if (cancelled) return
        if (response.status === 'success' && response.underlyings.length > 0) {
          setUnderlyings(response.underlyings)
          if (!response.underlyings.includes(defaults[0])) {
            setSelectedUnderlying(response.underlyings[0])
          }
        }
      } catch {
        // Keep defaults
      }
    }
    fetchUnderlyings()
    return () => {
      cancelled = true
    }
  }, [selectedExchange, defaultUnderlyings])

  // Fetch expiries when underlying changes
  useEffect(() => {
    // An answer still on its way belongs to the previous underlying.
    requestIdRef.current++
    setIsLoading(false)
    if (!selectedUnderlying) return
    setExpiries([])
    setSelectedExpiry('')
    setChartData(null)
    chartDataRef.current = null

    let cancelled = false
    const fetchExpiries = async () => {
      try {
        const response = await ivChartApi.getExpiries(selectedExchange, selectedUnderlying)
        if (cancelled) return
        if (response.status === 'success' && response.expiries.length > 0) {
          setExpiries(response.expiries)
          setSelectedExpiry(response.expiries[0])
        } else {
          setExpiries([])
          setSelectedExpiry('')
        }
      } catch (error) {
        if (cancelled) return
        showToast.error(serverSentence(error, 'Failed to fetch expiry dates'), 'positions')
      }
    }
    fetchExpiries()
    return () => {
      cancelled = true
    }
  }, [selectedUnderlying, selectedExchange])

  // ── Load IV + Greeks data ───────────────────────────────────────

  const loadData = useCallback(async () => {
    if (!selectedExpiry) return
    const requestId = ++requestIdRef.current
    setIsLoading(true)
    try {
      const res = await ivChartApi.getIVData({
        underlying: selectedUnderlying,
        exchange: selectedExchange,
        expiry_date: convertExpiryForAPI(selectedExpiry),
        interval: selectedInterval,
        days: parseInt(selectedDays, 10),
      })
      if (requestIdRef.current !== requestId) return
      if (res.status === 'success' && res.data) {
        chartDataRef.current = res.data
        setChartData(res.data)
        updateAllCharts(res.data)
      } else {
        showToast.error(res.message || 'Failed to load data', 'positions')
      }
    } catch (error) {
      if (requestIdRef.current !== requestId) return
      showToast.error(serverSentence(error, 'Failed to fetch data'), 'positions')
    } finally {
      if (requestIdRef.current === requestId) setIsLoading(false)
    }
  }, [
    selectedExpiry,
    selectedInterval,
    selectedDays,
    selectedUnderlying,
    selectedExchange,
    updateAllCharts,
  ])

  // biome-ignore lint/correctness/useExhaustiveDependencies: loadData also changes with the exchange and underlying, before the expiry is cleared; firing then would request the old expiry for the new underlying
  useEffect(() => {
    loadData()
    // react-doctor-disable-next-line react-doctor/exhaustive-deps -- loadData also changes with the exchange and underlying, before the expiry is cleared; firing then would request the old expiry for the new underlying
  }, [selectedExpiry, selectedInterval, selectedDays])

  // ── Tab change with resize ──────────────────────────────────────

  // The engine follows its container's size on its own. Fitting the tab that
  // has just come into view keeps the whole range in it, as it always has.
  const handleTabChange = (value: string) => {
    setActiveTab(value as MetricKey)
    requestAnimationFrame(() => {
      for (const side of SIDES) {
        chartsRef.current.get(`${value}-${side}`)?.chart.fitContent()
      }
    })
  }

  // ── Display helpers ─────────────────────────────────────────────

  const getLatestValue = (type: 'CE' | 'PE', metric: MetricKey): string => {
    if (!chartData) return '--'
    const s = chartData.series.find((x) => x.option_type === type)
    if (!s) return '--'
    const valid = s.iv_data.filter((p) => p[metric] !== null)
    if (valid.length === 0) return '--'
    const v = valid[valid.length - 1][metric]
    if (v === null) return '--'
    return METRIC_CONFIG[metric].formatter(v)
  }

  // ── Render ──────────────────────────────────────────────────────

  return (
    <div data-page-flush className="flex flex-col">
      <h1 className="sr-only">Option Greeks</h1>
      {/* Controls */}
      <ToolControlBand
        selectors={
          <>
            <Select value={selectedExchange} onValueChange={setSelectedExchange}>
              <SelectTrigger className={cn('w-24', TOOL_SELECT)}>
                <SelectValue placeholder="Exchange" />
              </SelectTrigger>
              <SelectContent>
                {toolsFnoExchanges.map((ex) => (
                  <SelectItem key={ex.value} value={ex.value}>
                    {ex.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>

            <Popover open={underlyingOpen} onOpenChange={setUnderlyingOpen}>
              <PopoverTrigger asChild>
                <Button
                  variant="outline"
                  role="combobox"
                  aria-expanded={underlyingOpen}
                  className={cn('w-38', TOOL_COMBOBOX)}
                >
                  <span className={TOOL_COMBOBOX_VALUE}>{selectedUnderlying || 'Underlying'}</span>
                  <ChevronDown className="text-text-3 size-4 shrink-0" />
                </Button>
              </PopoverTrigger>
              <PopoverContent className="w-48 p-0" align="start">
                <Command>
                  <CommandInput placeholder="Search underlying..." />
                  <CommandList>
                    <CommandEmpty>No underlying found</CommandEmpty>
                    <CommandGroup>
                      {underlyings.map((u) => (
                        <CommandItem
                          key={u}
                          value={u}
                          onSelect={() => {
                            setSelectedUnderlying(u)
                            setUnderlyingOpen(false)
                          }}
                        >
                          <Check
                            className={`mr-2 h-4 w-4 ${selectedUnderlying === u ? 'opacity-100' : 'opacity-0'}`}
                          />
                          {u}
                        </CommandItem>
                      ))}
                    </CommandGroup>
                  </CommandList>
                </Command>
              </PopoverContent>
            </Popover>

            <Select value={selectedExpiry} onValueChange={setSelectedExpiry}>
              <SelectTrigger className={cn('w-34', TOOL_SELECT)}>
                <SelectValue placeholder="Expiry" />
              </SelectTrigger>
              <SelectContent>
                {expiries.map((exp) => (
                  <SelectItem key={exp} value={exp}>
                    {exp}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </>
        }
        actions={
          <Button onClick={loadData} disabled={isLoading} className={TOOL_PRIMARY}>
            {isLoading ? 'Loading...' : 'Refresh'}
          </Button>
        }
      >
        <Select value={selectedInterval} onValueChange={setSelectedInterval}>
          <SelectTrigger className={cn('w-20', TOOL_SELECT, 'max-md:w-auto max-md:min-w-24')}>
            <SelectValue placeholder="Interval" />
          </SelectTrigger>
          <SelectContent>
            {intervals.map((intv) => (
              <SelectItem key={intv} value={intv}>
                {intv}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>

        <Select value={selectedDays} onValueChange={setSelectedDays}>
          <SelectTrigger className={cn('w-24', TOOL_SELECT, 'max-md:w-auto max-md:min-w-24')}>
            <SelectValue placeholder="Days" />
          </SelectTrigger>
          <SelectContent>
            {['1', '5', '10', '15'].map((d) => (
              <SelectItem key={d} value={d}>
                {d} {d === '1' ? 'Day' : 'Days'}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </ToolControlBand>

      {/* Metric tabs, with the info bar at their right from 1280 up and on its own row below that */}
      <div className="border-line flex flex-col border-b [--tw-border-style:var(--rule-style)] xl:flex-row xl:items-center xl:justify-between xl:gap-4 xl:pr-4">
        <Tabs value={activeTab} onValueChange={handleTabChange} className="min-w-0">
          <TabsList className="w-full overflow-x-auto border-b-0 px-1 max-md:h-11 md:w-fit">
            {METRICS.map((m) => (
              <TabsTrigger key={m} value={m} className="flex-none max-md:flex-1">
                {METRIC_CONFIG[m].label}
              </TabsTrigger>
            ))}
          </TabsList>
        </Tabs>

        {/* Info bar */}
        {chartData && (
          <div className="border-line text-text-2 flex flex-wrap items-center gap-x-4 gap-y-1 border-t px-3 py-2 text-xs leading-4 [--tw-border-style:var(--rule-style)] xl:justify-end xl:border-t-0 xl:px-0 xl:py-1">
            <div>
              <span className="text-text-3">ATM Strike: </span>
              <span className="text-foreground font-mono">
                {formatStrike(chartData.atm_strike)}
              </span>
            </div>
            <div>
              <span className="text-text-3">LTP: </span>
              <span className="text-foreground font-mono">
                {formatIndian(chartData.underlying_ltp, 2)}
              </span>
            </div>
            <div className="flex min-w-0 items-center gap-1.5">
              <span className="bg-profit inline-block size-1.5 shrink-0 rounded-full" />
              <span className="text-text-3">CE: </span>
              <span className="text-foreground font-mono [overflow-wrap:anywhere]">
                {chartData.ce_symbol}
              </span>
              <span className="text-profit font-mono">{getLatestValue('CE', 'iv')}</span>
            </div>
            <div className="flex min-w-0 items-center gap-1.5">
              <span className="bg-loss inline-block size-1.5 shrink-0 rounded-full" />
              <span className="text-text-3">PE: </span>
              <span className="text-foreground font-mono [overflow-wrap:anywhere]">
                {chartData.pe_symbol}
              </span>
              <span className="text-loss font-mono">{getLatestValue('PE', 'iv')}</span>
            </div>
          </div>
        )}
      </div>

      {/* Chart panels — all 10 rendered, only active tab visible */}
      <div>
        {METRICS.map((metric) => (
          <div
            key={metric}
            className={activeTab !== metric ? 'h-0 overflow-hidden pointer-events-none' : ''}
          >
            {/* The rule's style is set on the panels, which draw the divide's border */}
            <div className="divide-line grid grid-cols-1 divide-y *:[--tw-border-style:var(--rule-style)] md:grid-cols-2 md:divide-x md:divide-y-0">
              {/* CE chart */}
              <div className="min-w-0">
                <div className="border-line flex min-h-10 items-center justify-between gap-3 border-b px-3 py-2 [--tw-border-style:var(--rule-style)] xl:px-4">
                  <span className="text-profit min-w-0 text-sm leading-5 font-medium [overflow-wrap:anywhere]">
                    {chartData?.ce_symbol || 'CE'} {METRIC_CONFIG[metric].label}
                  </span>
                  <span className="text-foreground shrink-0 font-mono text-base leading-5">
                    {getLatestValue('CE', metric)}
                  </span>
                </div>
                <div ref={refCallbacks[`${metric}-ce`]} className={CHART_HOST} />
              </div>
              {/* PE chart */}
              <div className="min-w-0">
                <div className="border-line flex min-h-10 items-center justify-between gap-3 border-b px-3 py-2 [--tw-border-style:var(--rule-style)] xl:px-4">
                  <span className="text-loss min-w-0 text-sm leading-5 font-medium [overflow-wrap:anywhere]">
                    {chartData?.pe_symbol || 'PE'} {METRIC_CONFIG[metric].label}
                  </span>
                  <span className="text-foreground shrink-0 font-mono text-base leading-5">
                    {getLatestValue('PE', metric)}
                  </span>
                </div>
                <div ref={refCallbacks[`${metric}-pe`]} className={CHART_HOST} />
              </div>
            </div>
          </div>
        ))}
      </div>
    </div>
  )
}
