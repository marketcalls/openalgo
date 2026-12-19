import { Check, ChevronDown, Minus, Plus, RotateCcw } from 'lucide-react'
import type * as PlotlyTypes from 'plotly.js'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { type OIDataResponse, oiTrackerApi } from '@/api/oi-tracker'
import {
  TOOL_COMBOBOX,
  TOOL_COMBOBOX_VALUE,
  TOOL_PRIMARY,
  TOOL_SELECT,
  ToolChartState,
  ToolControlBand,
} from '@/components/options-a/ToolControls'
import { ToolFigure, ToolFigureStrip } from '@/components/options-a/ToolFigures'
import {
  PLOT_MODEBAR,
  PLOT_MODEBAR_GLYPHS,
  PLOT_SANS,
  plotAxis,
  plotFrame,
  plotHeaderTitle,
  plotLegendBelow,
  toolPlotLook,
} from '@/components/options-a/toolPlotLook'
import { Button } from '@/components/ui/button'
import {
  Command,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from '@/components/ui/command'
import { Input } from '@/components/ui/input'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { useSupportedExchanges } from '@/hooks/useSupportedExchanges'
import { openInterestInLots } from '@/lib/openInterestLots'
import Plot from '@/lib/Plot2D'
import { putCallRatio } from '@/lib/putCallRatio'
import { serverSentence } from '@/lib/serverSentence'
import {
  compactIndian,
  formatDateTimeIst,
  formatIndian,
  formatRatio,
  formatStrike,
  PLOTLY_INDIAN_LOCALE,
} from '@/lib/trading/format'
import { cn } from '@/lib/utils'
import { useThemeStore } from '@/stores/themeStore'
import { showToast } from '@/utils/toast'

// Default number of strikes shown above and below ATM when the page first loads
// or the range is reset. The OI endpoint fetches 23 strikes each side, so the
// quick selectors are capped at what is actually available.
const DEFAULT_AROUND = 10
const AROUND_OPTIONS = [5, 10, 15, 20] as const
const AUTO_REFRESH_MS = 60_000

const RANGE_LABEL =
  'text-text-3 text-[11px] leading-4 tracking-[0.06em] whitespace-nowrap uppercase'
// A number field with its minus and plus joined to it, 32 high, 44 on a phone.
const STEPPER =
  'border-edge bg-raised flex h-8 items-stretch overflow-hidden rounded-md border has-[input:focus-visible]:border-brand max-md:h-11'
const STEPPER_BUTTON = 'h-full w-8 shrink-0 rounded-none max-md:w-11'
const STEPPER_INPUT =
  'h-full w-24 min-w-0 rounded-none border-0 border-x text-center font-mono focus-visible:outline-none max-md:flex-1 max-md:text-base'

function convertExpiryForAPI(expiry: string): string {
  if (!expiry) return ''
  const parts = expiry.split('-')
  if (parts.length === 3) {
    return `${parts[0]}${parts[1].toUpperCase()}${parts[2].slice(-2)}`
  }
  return expiry.replace(/-/g, '').toUpperCase()
}

export default function OIRange() {
  const { mode, appMode } = useThemeStore()
  const {
    toolsFnoExchanges: fnoExchanges,
    defaultToolsFnoExchange: defaultFnoExchange,
    defaultUnderlyings,
  } = useSupportedExchanges()

  const [selectedExchange, setSelectedExchange] = useState(defaultFnoExchange)
  const [underlyings, setUnderlyings] = useState<string[]>(
    defaultUnderlyings[defaultFnoExchange] || []
  )
  const [underlyingOpen, setUnderlyingOpen] = useState(false)
  const [selectedUnderlying, setSelectedUnderlying] = useState(
    defaultUnderlyings[defaultFnoExchange]?.[0] || ''
  )
  const [expiries, setExpiries] = useState<string[]>([])
  const [selectedExpiry, setSelectedExpiry] = useState('')
  const [oiData, setOiData] = useState<OIDataResponse | null>(null)
  const [isLoading, setIsLoading] = useState(false)
  const requestIdRef = useRef(0)

  // Strike-range filter (client-side over the fetched chain)
  const [minStrike, setMinStrike] = useState<number | null>(null)
  const [maxStrike, setMaxStrike] = useState<number | null>(null)

  // Auto-refresh — OFF by default. When on, refetches every 1 minute.
  const [autoRefresh, setAutoRefresh] = useState(false)
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null)

  // Re-sync exchange when broker capabilities load asynchronously
  useEffect(() => {
    setSelectedExchange((prev) =>
      prev && fnoExchanges.some((ex) => ex.value === prev) ? prev : defaultFnoExchange
    )
  }, [defaultFnoExchange, fnoExchanges])

  // Fetch underlyings when exchange changes. Keyed on this exchange's own
  // default list, so a list that arrives later refills the picker.
  const exchangeDefaults = defaultUnderlyings[selectedExchange]
  useEffect(() => {
    const defaults = exchangeDefaults || []
    setUnderlyings(defaults)
    setSelectedUnderlying(defaults[0] || '')
    setExpiries([])
    setSelectedExpiry('')
    setOiData(null)
    setMinStrike(null)
    setMaxStrike(null)

    let cancelled = false
    const fetchUnderlyings = async () => {
      try {
        const response = await oiTrackerApi.getUnderlyings(selectedExchange)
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
  }, [selectedExchange, exchangeDefaults])

  // Fetch expiries when underlying changes
  useEffect(() => {
    if (!selectedUnderlying) return
    setExpiries([])
    setSelectedExpiry('')
    setOiData(null)
    setMinStrike(null)
    setMaxStrike(null)

    let cancelled = false
    const fetchExpiries = async () => {
      try {
        const response = await oiTrackerApi.getExpiries(selectedExchange, selectedUnderlying)
        if (cancelled) return
        if (response.status === 'success' && response.expiries.length > 0) {
          setExpiries(response.expiries)
          setSelectedExpiry(response.expiries[0])
        } else {
          setExpiries([])
          setSelectedExpiry('')
        }
      } catch {
        if (cancelled) return
        setExpiries([])
        setSelectedExpiry('')
      }
    }
    fetchExpiries()
    return () => {
      cancelled = true
    }
  }, [selectedUnderlying, selectedExchange])

  // Fetch OI data - uses requestIdRef to discard stale responses
  const fetchOIData = useCallback(async () => {
    if (!selectedExpiry) return
    const requestId = ++requestIdRef.current
    setIsLoading(true)
    try {
      const expiryForAPI = convertExpiryForAPI(selectedExpiry)
      const response = await oiTrackerApi.getOIData({
        underlying: selectedUnderlying,
        exchange: selectedExchange,
        expiry_date: expiryForAPI,
      })
      if (requestIdRef.current !== requestId) return
      if (response.status === 'success') {
        setOiData(response)
        setLastUpdated(new Date())
      } else {
        showToast.error(response.message || 'Failed to fetch OI data')
      }
    } catch (error) {
      if (requestIdRef.current !== requestId) return
      showToast.error(serverSentence(error, 'Failed to fetch OI data'))
    } finally {
      if (requestIdRef.current === requestId) setIsLoading(false)
    }
  }, [selectedUnderlying, selectedExpiry, selectedExchange])

  // Only trigger on expiry change - not on fetchOIData identity change,
  // which would cause a stale request with mixed params during exchange switch.
  // biome-ignore lint/correctness/useExhaustiveDependencies: must fire only when selectedExpiry changes; adding fetchOIData would refire on underlying/exchange changes mid-switch and issue a stale request with mixed params
  useEffect(() => {
    if (selectedExpiry) {
      fetchOIData()
    }
    // react-doctor-disable-next-line react-doctor/exhaustive-deps -- each run calls this render's fetchOIData, which already holds the current underlying and exchange; re-running on its identity would fetch mid-switch with the new underlying and the old expiry
  }, [selectedExpiry])

  // Auto-refresh every 1 minute while enabled. The interval is rebound whenever
  // fetchOIData changes (i.e. underlying/exchange/expiry), so it always fetches
  // the current selection, and is cleared on unmount / toggle-off.
  useEffect(() => {
    if (!autoRefresh || !selectedExpiry) return
    const id = window.setInterval(() => {
      fetchOIData()
    }, AUTO_REFRESH_MS)
    return () => window.clearInterval(id)
  }, [autoRefresh, selectedExpiry, fetchOIData])

  // Sorted strikes + the most common strike interval, derived from the chain
  const sortedStrikes = useMemo(
    () => (oiData?.chain ?? []).map((c) => c.strike).sort((a, b) => a - b),
    [oiData]
  )

  const strikeStep = useMemo(() => {
    if (sortedStrikes.length < 2) return 0
    const counts = new Map<number, number>()
    for (let i = 1; i < sortedStrikes.length; i++) {
      const gap = Math.round((sortedStrikes[i] - sortedStrikes[i - 1]) * 100) / 100
      counts.set(gap, (counts.get(gap) ?? 0) + 1)
    }
    let best = 0
    let bestCount = -1
    for (const [gap, count] of counts) {
      if (count > bestCount) {
        bestCount = count
        best = gap
      }
    }
    return best
  }, [sortedStrikes])

  // Initialise the range to DEFAULT_AROUND strikes either side of ATM on first
  // load, and clamp the existing range to the available strikes on refresh.
  useEffect(() => {
    if (sortedStrikes.length === 0) return
    const lo = sortedStrikes[0]
    const hi = sortedStrikes[sortedStrikes.length - 1]
    const atm = oiData?.atm_strike
    let atmIdx = atm != null ? sortedStrikes.indexOf(atm) : -1
    if (atmIdx < 0) atmIdx = Math.floor(sortedStrikes.length / 2)

    setMinStrike((prev) =>
      prev == null
        ? sortedStrikes[Math.max(0, atmIdx - DEFAULT_AROUND)]
        : Math.min(Math.max(prev, lo), hi)
    )
    setMaxStrike((prev) =>
      prev == null
        ? sortedStrikes[Math.min(sortedStrikes.length - 1, atmIdx + DEFAULT_AROUND)]
        : Math.min(Math.max(prev, lo), hi)
    )
  }, [sortedStrikes, oiData?.atm_strike])

  // Quick selector: N strikes above and below ATM ('all' = full fetched chain)
  const applyAround = useCallback(
    (n: number | 'all') => {
      if (sortedStrikes.length === 0) return
      if (n === 'all') {
        setMinStrike(sortedStrikes[0])
        setMaxStrike(sortedStrikes[sortedStrikes.length - 1])
        return
      }
      const atm = oiData?.atm_strike
      let atmIdx = atm != null ? sortedStrikes.indexOf(atm) : -1
      if (atmIdx < 0) atmIdx = Math.floor(sortedStrikes.length / 2)
      setMinStrike(sortedStrikes[Math.max(0, atmIdx - n)])
      setMaxStrike(sortedStrikes[Math.min(sortedStrikes.length - 1, atmIdx + n)])
    },
    [sortedStrikes, oiData?.atm_strike]
  )

  const adjustMin = useCallback(
    (deltaSteps: number) => {
      if (!strikeStep || sortedStrikes.length === 0) return
      const lo = sortedStrikes[0]
      setMinStrike((prev) => {
        if (prev == null) return prev
        const cap = maxStrike ?? sortedStrikes[sortedStrikes.length - 1]
        return Math.min(Math.max(prev + deltaSteps * strikeStep, lo), cap)
      })
    },
    [strikeStep, sortedStrikes, maxStrike]
  )

  const adjustMax = useCallback(
    (deltaSteps: number) => {
      if (!strikeStep || sortedStrikes.length === 0) return
      const hi = sortedStrikes[sortedStrikes.length - 1]
      setMaxStrike((prev) => {
        if (prev == null) return prev
        const floor = minStrike ?? sortedStrikes[0]
        return Math.max(Math.min(prev + deltaSteps * strikeStep, hi), floor)
      })
    },
    [strikeStep, sortedStrikes, minStrike]
  )

  // Chain filtered to the selected strike range
  const visibleChain = useMemo(() => {
    const chain = oiData?.chain ?? []
    if (minStrike == null || maxStrike == null) return chain
    const lo = Math.min(minStrike, maxStrike)
    const hi = Math.max(minStrike, maxStrike)
    return chain.filter((c) => c.strike >= lo && c.strike <= hi)
  }, [oiData, minStrike, maxStrike])

  // Range-specific totals and PCR (recomputed over the visible strikes only)
  const rangeStats = useMemo(() => {
    let ce = 0
    let pe = 0
    for (const c of visibleChain) {
      ce += c.ce_oi || 0
      pe += c.pe_oi || 0
    }
    return { totalCe: ce, totalPe: pe, pcr: putCallRatio(pe, ce) }
  }, [visibleChain])

  // The chart's colours, read from the theme tokens of the look that is on.
  const look = useMemo(() => toolPlotLook(mode, appMode), [mode, appMode])

  // Build Plotly data from the visible (range-filtered) chain
  const plotData = useMemo(() => {
    if (visibleChain.length === 0) return { data: [], layout: {} }

    const atmStrike = oiData?.atm_strike
    const chain = visibleChain

    const xIndices = chain.map((_, i) => i)
    const tickLabels = chain.map((item) => formatStrike(item.strike))
    const ceOILots = chain.map((item) =>
      openInterestInLots(item.ce_oi, oiData?.lot_size, oiData?.oi_unit)
    )
    const peOILots = chain.map((item) =>
      openInterestInLots(item.pe_oi, oiData?.lot_size, oiData?.oi_unit)
    )

    const tickStep = Math.max(1, Math.floor(chain.length / 15))
    const tickVals = xIndices.filter((_, i) => i % tickStep === 0)
    const tickText = tickLabels.filter((_, i) => i % tickStep === 0)

    const data: PlotlyTypes.Data[] = [
      {
        x: xIndices,
        y: ceOILots,
        type: 'bar' as const,
        name: 'Call Options OI (lots)',
        marker: { color: look.profit },
        hovertemplate: 'Strike %{text}<br>CE OI: %{y:,}<extra></extra>',
        text: tickLabels,
        textposition: 'none' as const,
      },
      {
        x: xIndices,
        y: peOILots,
        type: 'bar' as const,
        name: 'Put Options OI (lots)',
        marker: { color: look.loss },
        hovertemplate: 'Strike %{text}<br>PE OI: %{y:,}<extra></extra>',
        text: tickLabels,
        textposition: 'none' as const,
      },
    ]

    const expiryLabel = convertExpiryForAPI(selectedExpiry)

    // ATM marker only when the ATM strike is within the visible range
    const atmIndex = atmStrike != null ? chain.findIndex((item) => item.strike === atmStrike) : -1

    const annotations: Partial<PlotlyTypes.Annotations>[] =
      atmIndex >= 0
        ? [
            {
              x: atmIndex,
              y: 1,
              yref: 'paper' as const,
              text: `${selectedUnderlying} ATM Strike ${formatStrike(atmStrike)}`,
              showarrow: false,
              font: { family: PLOT_SANS, color: look.ink, size: 12 },
              bgcolor: look.band,
              borderpad: 4,
              yanchor: 'bottom' as const,
              yshift: 4,
            },
          ]
        : []

    const shapes: Partial<PlotlyTypes.Shape>[] =
      atmIndex >= 0
        ? [
            {
              type: 'line' as const,
              x0: atmIndex,
              x1: atmIndex,
              y0: 0,
              y1: 1,
              yref: 'paper' as const,
              line: { color: look.ink, width: 1, dash: 'dash' as const },
            },
          ]
        : []

    const rangeLabel =
      minStrike != null && maxStrike != null
        ? ` (${formatStrike(minStrike)} - ${formatStrike(maxStrike)})`
        : ''

    const layout: Partial<PlotlyTypes.Layout> = {
      ...plotFrame(look),
      title: plotHeaderTitle(look, `${selectedUnderlying} ${expiryLabel}${rangeLabel}`),
      barmode: 'group' as const,
      bargap: 0.15,
      bargroupgap: 0.08,
      hovermode: 'x unified' as const,
      showlegend: true,
      legend: plotLegendBelow(look),
      margin: { l: 64, r: 16, t: 76, b: 84 },
      xaxis: {
        ...plotAxis(look, 'Strike Price'),
        tickmode: 'array' as const,
        tickvals: tickVals,
        ticktext: tickText,
        tickangle: 'auto',
        zeroline: false,
        showgrid: false,
      },
      yaxis: {
        ...plotAxis(look, 'Open Interest'),
        tickformat: ',',
      },
      annotations,
      shapes,
    }

    return { data, layout }
  }, [visibleChain, oiData, look, selectedExpiry, selectedUnderlying, minStrike, maxStrike])

  const plotConfig: Partial<PlotlyTypes.Config> = useMemo(
    () => ({
      ...PLOTLY_INDIAN_LOCALE,
      displayModeBar: true,
      displaylogo: false,
      modeBarButtonsToRemove: [
        'pan2d',
        'select2d',
        'lasso2d',
        'autoScale2d',
        'toggleSpikelines',
      ] as PlotlyTypes.ModeBarDefaultButtons[],
      responsive: true,
    }),
    []
  )

  const hasData = oiData?.status === 'success' && (oiData.chain?.length ?? 0) > 0

  return (
    <div data-page-flush className="flex flex-col">
      <h1 className="sr-only">OI Range</h1>
      <ToolControlBand
        selectors={
          <>
            {/* Exchange selector */}
            <Select value={selectedExchange} onValueChange={setSelectedExchange}>
              <SelectTrigger className={cn('w-24', TOOL_SELECT)}>
                <SelectValue placeholder="Exchange" />
              </SelectTrigger>
              <SelectContent>
                {fnoExchanges.map((ex) => (
                  <SelectItem key={ex.value} value={ex.value}>
                    {ex.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>

            {/* Underlying selector */}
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

            {/* Expiry selector */}
            <Select
              value={selectedExpiry}
              onValueChange={setSelectedExpiry}
              disabled={expiries.length === 0}
            >
              <SelectTrigger className={cn('w-38', TOOL_SELECT)}>
                <SelectValue placeholder="Expiry" />
              </SelectTrigger>
              <SelectContent>
                {expiries.map((e) => (
                  <SelectItem key={e} value={e}>
                    {e}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </>
        }
        actions={
          <Button onClick={fetchOIData} disabled={isLoading} className={TOOL_PRIMARY}>
            {isLoading ? 'Loading...' : 'Refresh'}
          </Button>
        }
      >
        {/* Auto-refresh toggle (off by default) */}
        <div className="flex min-h-11 items-center gap-2 md:ml-2 md:min-h-8">
          <Switch
            id="auto-refresh"
            checked={autoRefresh}
            onCheckedChange={setAutoRefresh}
            disabled={!selectedExpiry}
          />
          <label
            htmlFor="auto-refresh"
            className="text-foreground cursor-pointer text-sm whitespace-nowrap"
          >
            Auto-refresh (1m)
          </label>
        </div>
      </ToolControlBand>

      {/* Strike range controls */}
      <div className="border-line bg-surface grid grid-cols-2 items-end gap-x-3 gap-y-3 border-b px-3 py-2 [--tw-border-style:var(--rule-style)] md:flex md:flex-wrap md:items-center md:gap-x-6 md:gap-y-2 xl:px-4">
        {/* Min strike */}
        <div className="flex min-w-0 flex-col gap-1 md:flex-row md:items-center md:gap-2">
          <span className={RANGE_LABEL}>Min Strike</span>
          <div className={STEPPER}>
            <Button
              variant="ghost"
              size="icon"
              className={STEPPER_BUTTON}
              onClick={() => adjustMin(-1)}
              disabled={!hasData}
              aria-label="Decrease min strike"
            >
              <Minus className="h-4 w-4" />
            </Button>
            <Input
              type="number"
              className={STEPPER_INPUT}
              value={minStrike ?? ''}
              onChange={(e) => {
                const v = e.target.value === '' ? null : Number(e.target.value)
                setMinStrike(v != null && Number.isFinite(v) ? v : null)
              }}
              disabled={!hasData}
            />
            <Button
              variant="ghost"
              size="icon"
              className={STEPPER_BUTTON}
              onClick={() => adjustMin(1)}
              disabled={!hasData}
              aria-label="Increase min strike"
            >
              <Plus className="h-4 w-4" />
            </Button>
          </div>
        </div>

        {/* Max strike */}
        <div className="flex min-w-0 flex-col gap-1 md:flex-row md:items-center md:gap-2">
          <span className={RANGE_LABEL}>Max Strike</span>
          <div className={STEPPER}>
            <Button
              variant="ghost"
              size="icon"
              className={STEPPER_BUTTON}
              onClick={() => adjustMax(-1)}
              disabled={!hasData}
              aria-label="Decrease max strike"
            >
              <Minus className="h-4 w-4" />
            </Button>
            <Input
              type="number"
              className={STEPPER_INPUT}
              value={maxStrike ?? ''}
              onChange={(e) => {
                const v = e.target.value === '' ? null : Number(e.target.value)
                setMaxStrike(v != null && Number.isFinite(v) ? v : null)
              }}
              disabled={!hasData}
            />
            <Button
              variant="ghost"
              size="icon"
              className={STEPPER_BUTTON}
              onClick={() => adjustMax(1)}
              disabled={!hasData}
              aria-label="Increase max strike"
            >
              <Plus className="h-4 w-4" />
            </Button>
          </div>
        </div>

        {/* Strikes above/below ATM quick selectors */}
        <div className="col-span-2 flex min-w-0 flex-col gap-1 md:flex-row md:items-center md:gap-2">
          <span className={RANGE_LABEL}>Strikes above & below ATM</span>
          <div className="flex flex-wrap items-center gap-1.5">
            {AROUND_OPTIONS.map((n) => (
              <Button
                key={n}
                variant="outline"
                size="sm"
                className="min-w-7 font-mono max-md:h-11 max-md:min-w-10 max-md:px-2"
                onClick={() => applyAround(n)}
                disabled={!hasData}
              >
                {n}
              </Button>
            ))}
            <Button
              variant="outline"
              size="sm"
              className="max-md:h-11 max-md:px-3 max-md:text-sm"
              onClick={() => applyAround('all')}
              disabled={!hasData}
            >
              Show All
            </Button>
            <Button
              variant="ghost"
              size="sm"
              className="max-md:h-11 max-md:px-3 max-md:text-sm"
              onClick={() => applyAround(DEFAULT_AROUND)}
              disabled={!hasData}
            >
              <RotateCcw className="h-3.5 w-3.5" />
              Reset
            </Button>
          </div>
        </div>
      </div>

      {/* Figures for the strikes in range */}
      {hasData && (
        <ToolFigureStrip>
          <ToolFigure joined label="Spot" value={formatIndian(oiData?.spot_price, 2)} />
          {oiData?.futures_price && (
            <ToolFigure joined label="Futures" value={formatIndian(oiData.futures_price, 2)} />
          )}
          <ToolFigure joined label="Lot Size" value={formatIndian(oiData?.lot_size, 0)} />
          <ToolFigure joined label="ATM" value={formatStrike(oiData?.atm_strike)} />
          <ToolFigure joined label="Strikes in range" value={String(visibleChain.length)} />
          <ToolFigure joined label="PCR (range)" value={formatRatio(rangeStats.pcr)} />
          <ToolFigure joined label="Total CE OI" value={compactIndian(rangeStats.totalCe)} />
          <ToolFigure joined label="Total PE OI" value={compactIndian(rangeStats.totalPe)} />
        </ToolFigureStrip>
      )}

      {/* Chart: Plotly sets the title in the panel's header, drawn here as a hairline.
          Below 1400 the range band takes two rows, so the chart leaves room for both. */}
      <div
        className={cn(
          'relative h-[460px] min-w-0 md:h-[max(26rem,calc(100dvh-16.5rem))] min-[1400px]:h-[max(26rem,calc(100dvh-14.75rem))]',
          PLOT_MODEBAR
        )}
        style={PLOT_MODEBAR_GLYPHS}
      >
        {hasData && lastUpdated && (
          <span className="text-text-3 absolute top-8 left-4 z-10 font-mono text-xs leading-4 whitespace-nowrap md:top-3 md:right-44 md:left-auto">
            Last updated: {formatDateTimeIst(lastUpdated)} IST
          </span>
        )}
        {isLoading && !oiData ? (
          <ToolChartState loading>Loading OI data...</ToolChartState>
        ) : visibleChain.length > 0 ? (
          <>
            <div
              aria-hidden="true"
              className="border-line pointer-events-none absolute inset-x-0 top-14 border-b [--tw-border-style:var(--rule-style)] md:top-10"
            />
            <Plot
              data={plotData.data}
              layout={plotData.layout}
              config={plotConfig}
              useResizeHandler
              style={{ width: '100%', height: '100%' }}
            />
          </>
        ) : (
          <ToolChartState>
            {selectedExpiry
              ? hasData
                ? 'No strikes in the selected range'
                : 'No OI data available'
              : 'Select an underlying and expiry to view OI data'}
          </ToolChartState>
        )}
      </div>
    </div>
  )
}
