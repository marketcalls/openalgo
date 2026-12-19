import { Check, ChevronDown } from 'lucide-react'
import type * as PlotlyTypes from 'plotly.js'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { type MaxPainResponse, oiTrackerApi } from '@/api/oi-tracker'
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
import Plot from '@/lib/Plot2D'
import { serverSentence } from '@/lib/serverSentence'
import { formatIndian, formatRatio, formatStrike, PLOTLY_INDIAN_LOCALE } from '@/lib/trading/format'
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

export default function MaxPain() {
  const { mode, appMode } = useThemeStore()
  const { toolsFnoExchanges, defaultToolsFnoExchange, defaultUnderlyings } = useSupportedExchanges()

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
  const [maxPainData, setMaxPainData] = useState<MaxPainResponse | null>(null)
  const [isLoading, setIsLoading] = useState(false)
  const requestIdRef = useRef(0)

  // Re-sync exchange when broker capabilities load asynchronously
  useEffect(() => {
    setSelectedExchange((prev) =>
      prev && toolsFnoExchanges.some((ex) => ex.value === prev) ? prev : defaultToolsFnoExchange
    )
  }, [defaultToolsFnoExchange, toolsFnoExchanges])

  // Fetch underlyings when exchange changes
  useEffect(() => {
    const defaults = defaultUnderlyings[selectedExchange] || []
    setUnderlyings(defaults)
    setSelectedUnderlying(defaults[0] || '')
    setExpiries([])
    setSelectedExpiry('')
    setMaxPainData(null)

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
  }, [selectedExchange, defaultUnderlyings])

  // Fetch expiries when underlying changes
  useEffect(() => {
    if (!selectedUnderlying) return
    setExpiries([])
    setSelectedExpiry('')
    setMaxPainData(null)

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

  // Fetch max pain data - uses requestIdRef to discard stale responses
  const fetchMaxPain = useCallback(async () => {
    if (!selectedExpiry) return
    const requestId = ++requestIdRef.current
    setIsLoading(true)
    try {
      const expiryForAPI = convertExpiryForAPI(selectedExpiry)
      const response = await oiTrackerApi.getMaxPain({
        underlying: selectedUnderlying,
        exchange: selectedExchange,
        expiry_date: expiryForAPI,
      })
      if (requestIdRef.current !== requestId) return
      if (response.status === 'success') {
        setMaxPainData(response)
      } else {
        showToast.error(response.message || 'Failed to calculate Max Pain')
      }
    } catch (error) {
      if (requestIdRef.current !== requestId) return
      showToast.error(serverSentence(error, 'Failed to calculate Max Pain'))
    } finally {
      if (requestIdRef.current === requestId) setIsLoading(false)
    }
  }, [selectedUnderlying, selectedExpiry, selectedExchange])

  // Only trigger on expiry change - not on fetchMaxPain identity change,
  // which would cause a stale request with mixed params during exchange switch.
  // biome-ignore lint/correctness/useExhaustiveDependencies: must fire only on selectedExpiry change; including fetchMaxPain would re-run with mixed exchange/underlying params during an exchange switch and fire a stale Max Pain request
  useEffect(() => {
    if (selectedExpiry) {
      fetchMaxPain()
    }
    // react-doctor-disable-next-line react-doctor/exhaustive-deps -- fires only on an expiry change: fetchMaxPain also changes on an exchange switch, and running it then would send a request with the new exchange and the old underlying
  }, [selectedExpiry])

  // The chart's colours, read from the theme tokens of the look that is on.
  const look = useMemo(() => toolPlotLook(mode, appMode), [mode, appMode])

  // Build Plotly chart data
  const plotData = useMemo(() => {
    if (!maxPainData?.pain_data) return { data: [], layout: {} }

    const maxPainStrike = maxPainData.max_pain_strike
    const painData = maxPainData.pain_data

    // Use integer indices for x-axis to force even spacing
    const xIndices = painData.map((_, i) => i)
    const tickLabels = painData.map((item) => formatStrike(item.strike))
    const totalPainCr = painData.map((item) => item.total_pain_cr)

    // Show every Nth tick to avoid label overlap
    const tickStep = Math.max(1, Math.floor(painData.length / 15))
    const tickVals = xIndices.filter((_, i) => i % tickStep === 0)
    const tickText = tickLabels.filter((_, i) => i % tickStep === 0)

    // Color each bar - highlight max pain strike differently
    const barColors = painData.map((item) =>
      item.strike === maxPainStrike ? look.ink : look.quiet
    )

    const data: PlotlyTypes.Data[] = [
      {
        x: xIndices,
        y: totalPainCr,
        type: 'bar' as const,
        name: 'Max Pain',
        marker: { color: barColors },
        hovertemplate: 'Strike %{text}<br>MaxPain: %{y:,.2f} Crs.<extra></extra>',
        text: tickLabels,
        textposition: 'none' as const,
      },
    ]

    // Find max pain index in the chain for annotation/shape positioning
    const maxPainIndex = maxPainStrike
      ? painData.findIndex((item) => item.strike === maxPainStrike)
      : -1

    const annotations: Partial<PlotlyTypes.Annotations>[] =
      maxPainIndex >= 0
        ? [
            {
              x: maxPainIndex,
              y: 1,
              yref: 'paper' as const,
              text: `Max Pain ${formatStrike(maxPainStrike)}`,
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
      maxPainIndex >= 0
        ? [
            {
              type: 'line' as const,
              x0: maxPainIndex,
              x1: maxPainIndex,
              y0: 0,
              y1: 1,
              yref: 'paper' as const,
              line: { color: look.ink, width: 1, dash: 'dash' as const },
            },
          ]
        : []

    // The trace's one word, set where a panel header puts its title. The
    // swatch before it is hidden by the chart host's class, and the entry is
    // pulled left into the room it leaves (indentation here, the last 9px by
    // the host) to the 16px inset of the band above. Plotly 3 reads
    // legend.indentation; the bundled types predate it.
    const legend: Partial<PlotlyTypes.Legend> & { indentation: number } = {
      indentation: -15,
      orientation: 'h' as const,
      x: 0,
      xref: 'container' as const,
      xanchor: 'left' as const,
      y: 1,
      yref: 'container' as const,
      yanchor: 'top' as const,
      font: { family: PLOT_SANS, color: look.ink, size: 14, weight: 600 },
    }

    const layout: Partial<PlotlyTypes.Layout> = {
      ...plotFrame(look),
      bargap: 0.15,
      showlegend: true,
      legend,
      margin: { l: 64, r: 16, t: 64, b: 56 },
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
        ...plotAxis(look, 'Max-Pain (Crs.)'),
        tickformat: ',',
      },
      annotations,
      shapes,
    }

    return { data, layout }
  }, [maxPainData, look])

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
      <h1 className="sr-only">Max Pain</h1>
      <ToolControlBand
        selectors={
          <>
            {/* Exchange selector */}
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
          <Button onClick={fetchMaxPain} disabled={isLoading} className={TOOL_PRIMARY}>
            {isLoading ? 'Loading...' : 'Refresh'}
          </Button>
        }
      />

      {/* Figures, Max Pain given its weight */}
      {maxPainData && maxPainData.status === 'success' && (
        <ToolFigureStrip>
          <ToolFigure joined label="Spot" value={formatIndian(maxPainData.spot_price, 2)} />
          {maxPainData.futures_price && (
            <ToolFigure joined label="Futures" value={formatIndian(maxPainData.futures_price, 2)} />
          )}
          <ToolFigure joined label="Lot Size" value={formatIndian(maxPainData.lot_size, 0)} />
          <ToolFigure joined label="PCR (OI)" value={formatRatio(maxPainData.pcr_oi)} />
          <ToolFigure joined label="PCR (Vol)" value={formatRatio(maxPainData.pcr_volume)} />
          <ToolFigure
            joined
            size="lg"
            label="Max Pain"
            value={formatStrike(maxPainData.max_pain_strike)}
            valueClassName="font-semibold"
          />
          <ToolFigure joined label="ATM" value={formatStrike(maxPainData.atm_strike)} />
        </ToolFigureStrip>
      )}

      {/* Chart: the legend's one word sits in the panel's header, drawn here as a hairline. */}
      <div
        className={cn(
          'relative h-[460px] min-w-0 md:h-[max(26rem,calc(100dvh-12.25rem))] [&_.legend]:-translate-x-[9px] [&_.legendsymbols]:hidden',
          PLOT_MODEBAR
        )}
        style={PLOT_MODEBAR_GLYPHS}
      >
        {isLoading && !maxPainData ? (
          <ToolChartState loading>Calculating Max Pain...</ToolChartState>
        ) : maxPainData?.pain_data && maxPainData.pain_data.length > 0 ? (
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
              ? 'No data available for Max Pain calculation'
              : 'Select an underlying and expiry to view Max Pain'}
          </ToolChartState>
        )}
      </div>
    </div>
  )
}
