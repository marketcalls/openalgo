import { Check, ChevronDown } from 'lucide-react'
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
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { useSupportedExchanges } from '@/hooks/useSupportedExchanges'
import { openInterestInLots } from '@/lib/openInterestLots'
import Plot from '@/lib/Plot2D'
import { serverSentence } from '@/lib/serverSentence'
import {
  compactIndian,
  formatIndian,
  formatRatio,
  formatStrike,
  PLOTLY_INDIAN_LOCALE,
} from '@/lib/trading/format'
import { cn } from '@/lib/utils'
import { useThemeStore } from '@/stores/themeStore'
import { showToast } from '@/utils/toast'

// FNO_EXCHANGES and DEFAULT_UNDERLYINGS are now provided by useSupportedExchanges() hook

function convertExpiryForAPI(expiry: string): string {
  if (!expiry) return ''
  const parts = expiry.split('-')
  if (parts.length === 3) {
    return `${parts[0]}${parts[1].toUpperCase()}${parts[2].slice(-2)}`
  }
  return expiry.replace(/-/g, '').toUpperCase()
}

export default function OITracker() {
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

  // Re-sync exchange when broker capabilities load asynchronously
  useEffect(() => {
    setSelectedExchange((prev) =>
      prev && fnoExchanges.some((ex) => ex.value === prev) ? prev : defaultFnoExchange
    )
  }, [defaultFnoExchange, fnoExchanges])

  // Fetch underlyings when exchange changes
  const exchangeDefaults = defaultUnderlyings[selectedExchange]
  useEffect(() => {
    const defaults = exchangeDefaults || []
    setUnderlyings(defaults)
    setSelectedUnderlying(defaults[0] || '')
    setExpiries([])
    setSelectedExpiry('')
    setOiData(null)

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
    // react-doctor-disable-next-line react-doctor/exhaustive-deps -- fires on a new expiry only: fetchOIData changes with the exchange and underlying first, and firing then would request a stale expiry for the new pair
  }, [selectedExpiry])

  // The chart's colours, read from the theme tokens of the look that is on.
  const look = useMemo(() => toolPlotLook(mode, appMode), [mode, appMode])

  // Build Plotly data
  const plotData = useMemo(() => {
    if (!oiData?.chain) return { data: [], layout: {} }

    const atmStrike = oiData.atm_strike
    const chain = oiData.chain

    // Use integer indices for x-axis to force even spacing
    const xIndices = chain.map((_, i) => i)
    const tickLabels = chain.map((item) => formatStrike(item.strike))
    const ceOILots = chain.map((item) =>
      openInterestInLots(item.ce_oi, oiData.lot_size, oiData.oi_unit)
    )
    const peOILots = chain.map((item) =>
      openInterestInLots(item.pe_oi, oiData.lot_size, oiData.oi_unit)
    )

    // Show every Nth tick to avoid label overlap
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

    // Find ATM index in the chain for annotation/shape positioning
    const atmIndex = atmStrike ? chain.findIndex((item) => item.strike === atmStrike) : -1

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

    const layout: Partial<PlotlyTypes.Layout> = {
      ...plotFrame(look),
      title: plotHeaderTitle(look, `${selectedUnderlying} ${expiryLabel} - current`),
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
  }, [oiData, look, selectedExpiry, selectedUnderlying])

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

  return (
    <div data-page-flush className="flex flex-col">
      <h1 className="sr-only">OI Tracker</h1>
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
      />

      {/* Figures */}
      {oiData && oiData.status === 'success' && (
        <ToolFigureStrip>
          <ToolFigure joined label="Spot" value={formatIndian(oiData.spot_price, 2)} />
          {oiData.futures_price && (
            <ToolFigure joined label="Futures" value={formatIndian(oiData.futures_price, 2)} />
          )}
          <ToolFigure joined label="Lot Size" value={formatIndian(oiData.lot_size, 0)} />
          <ToolFigure joined label="PCR (OI)" value={formatRatio(oiData.pcr_oi)} />
          <ToolFigure joined label="PCR (Vol)" value={formatRatio(oiData.pcr_volume)} />
          <ToolFigure joined label="ATM" value={formatStrike(oiData.atm_strike)} />
          <ToolFigure joined label="Total CE OI" value={compactIndian(oiData.total_ce_oi || 0)} />
          <ToolFigure joined label="Total PE OI" value={compactIndian(oiData.total_pe_oi || 0)} />
        </ToolFigureStrip>
      )}

      {/* Chart: Plotly sets the title in the panel's 40 header, drawn here as a hairline. */}
      <div
        className={cn(
          'relative h-[440px] min-w-0 md:h-[max(26rem,calc(100dvh-11.75rem))]',
          PLOT_MODEBAR
        )}
        style={PLOT_MODEBAR_GLYPHS}
      >
        {isLoading && !oiData ? (
          <ToolChartState loading>Loading OI data...</ToolChartState>
        ) : oiData?.chain && oiData.chain.length > 0 ? (
          <>
            <div
              aria-hidden="true"
              className="border-line pointer-events-none absolute inset-x-0 top-10 border-b [--tw-border-style:var(--rule-style)]"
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
              ? 'No OI data available'
              : 'Select an underlying and expiry to view OI data'}
          </ToolChartState>
        )}
      </div>
    </div>
  )
}
