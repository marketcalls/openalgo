import { Check, ChevronsUpDown } from 'lucide-react'
import type * as PlotlyTypes from 'plotly.js'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { oiProfileApi } from '@/api/oi-profile'
import { type VolSurfaceData, volSurfaceApi } from '@/api/vol-surface'
import {
  ChartMessage,
  CONTROL,
  INSET,
  RULE,
  ToolBand,
  TRIGGER,
} from '@/components/options-b/ToolParts'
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
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { useSupportedExchanges } from '@/hooks/useSupportedExchanges'
import Plot from '@/lib/Plot3D'
import {
  PLOT_MODEBAR,
  PLOT_MODEBAR_GLYPHS,
  PLOT_MONO,
  PLOT_SANS,
  plotFrame,
  plotLook,
} from '@/lib/plotLook'
import { serverSentence } from '@/lib/serverSentence'
import { useThemeStore } from '@/stores/themeStore'
import { showToast } from '@/utils/toast'

// FNO_EXCHANGES and DEFAULT_UNDERLYINGS are now provided by useSupportedExchanges() hook

const STRIKE_COUNTS = [
  { value: '10', label: '10' },
  { value: '15', label: '15' },
  { value: '20', label: '20' },
  { value: '25', label: '25' },
  { value: '30', label: '30' },
  { value: '35', label: '35' },
  { value: '40', label: '40' },
]

function convertExpiryForAPI(expiry: string): string {
  if (!expiry) return ''
  const parts = expiry.split('-')
  if (parts.length === 3) {
    return `${parts[0]}${parts[1].toUpperCase()}${parts[2].slice(-2)}`
  }
  return expiry.replace(/-/g, '').toUpperCase()
}

export default function VolSurface() {
  const { mode, appMode } = useThemeStore()
  const { toolsFnoExchanges, defaultToolsFnoExchange, defaultUnderlyings } = useSupportedExchanges()
  const isAnalyzer = appMode === 'analyzer'
  const isDark = mode === 'dark' || isAnalyzer
  // From 768 the IV % bar stands at the right; a phone lays it flat under the
  // surface, so the surface keeps the full width.
  const wide = useMediaQuery('(min-width: 48rem)')

  const [selectedExchange, setSelectedExchange] = useState(defaultToolsFnoExchange)
  const [underlyings, setUnderlyings] = useState<string[]>(
    defaultUnderlyings[defaultToolsFnoExchange] || []
  )
  const [underlyingOpen, setUnderlyingOpen] = useState(false)
  const [selectedUnderlying, setSelectedUnderlying] = useState(
    defaultUnderlyings[defaultToolsFnoExchange]?.[0] || ''
  )
  const [expiries, setExpiries] = useState<string[]>([])
  const [selectedExpiries, setSelectedExpiries] = useState<string[]>([])
  const [strikeCount, setStrikeCount] = useState('40')
  const [surfaceData, setSurfaceData] = useState<VolSurfaceData | null>(null)
  const [isLoading, setIsLoading] = useState(false)
  const requestIdRef = useRef(0)

  // Re-sync exchange when broker capabilities load asynchronously
  useEffect(() => {
    setSelectedExchange((prev) =>
      prev && toolsFnoExchanges.some((ex) => ex.value === prev) ? prev : defaultToolsFnoExchange
    )
  }, [defaultToolsFnoExchange, toolsFnoExchanges])

  // Send NFO/BFO directly — backend resolves correct exchange for index vs stock

  // Theme colors: the app's tokens, and Plotly's own ramp for the surface in each look
  const themeColors = useMemo(() => {
    const look = plotLook(mode, appMode)
    return {
      look,
      text: look.text,
      tick: look.tick,
      grid: look.grid,
      colorscale: isAnalyzer ? 'Plasma' : isDark ? 'Viridis' : 'YlOrRd',
    }
  }, [mode, appMode, isDark, isAnalyzer])

  // Fetch underlyings when exchange changes
  const exchangeDefaults = defaultUnderlyings[selectedExchange]
  useEffect(() => {
    const defaults = exchangeDefaults || []
    setUnderlyings(defaults)
    setSelectedUnderlying(defaults[0] || '')
    setExpiries([])
    setSelectedExpiries([])
    setSurfaceData(null)

    let cancelled = false
    const fetchUnderlyings = async () => {
      try {
        const response = await oiProfileApi.getUnderlyings(selectedExchange)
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
    setSelectedExpiries([])
    setSurfaceData(null)

    let cancelled = false
    const fetchExpiries = async () => {
      try {
        const response = await oiProfileApi.getExpiries(selectedExchange, selectedUnderlying)
        if (cancelled) return
        if (response.status === 'success' && response.expiries.length > 0) {
          setExpiries(response.expiries)
          // Auto-select first 4 expiries
          setSelectedExpiries(response.expiries.slice(0, 4))
        }
      } catch (error) {
        if (cancelled) return
        showToast.error(serverSentence(error, 'Failed to fetch expiry dates'))
      }
    }
    fetchExpiries()
    return () => {
      cancelled = true
    }
  }, [selectedUnderlying, selectedExchange])

  // Toggle an expiry selection
  const toggleExpiry = useCallback((expiry: string) => {
    setSelectedExpiries((prev) => {
      if (prev.includes(expiry)) {
        return prev.filter((e) => e !== expiry)
      }
      if (prev.length >= 8) return prev
      return [...prev, expiry]
    })
  }, [])

  // Load surface data
  const loadData = useCallback(async () => {
    if (selectedExpiries.length === 0) return
    const requestId = ++requestIdRef.current
    setIsLoading(true)
    try {
      const res = await volSurfaceApi.getSurfaceData({
        underlying: selectedUnderlying,
        exchange: selectedExchange,
        expiry_dates: selectedExpiries.map(convertExpiryForAPI),
        strike_count: parseInt(strikeCount, 10),
      })
      if (requestIdRef.current !== requestId) return
      if (res.status === 'success' && res.data) {
        setSurfaceData(res.data)
        if (res.message) showToast.warning(res.message)
      } else {
        showToast.error(res.message || 'Failed to load vol surface')
      }
    } catch (error) {
      if (requestIdRef.current !== requestId) return
      showToast.error(serverSentence(error, 'Failed to fetch vol surface data'))
    } finally {
      if (requestIdRef.current === requestId) setIsLoading(false)
    }
  }, [selectedExpiries, strikeCount, selectedUnderlying, selectedExchange])

  // Build Plotly data
  const plotData = useMemo(() => {
    if (!surfaceData) return { data: [], layout: {} }

    const { strikes, expiries: expiryInfo, surface } = surfaceData

    // X = strikes, Y = expiry indices (labels via ticktext), Z = IV matrix
    const yIndices = expiryInfo.map((_, i) => i)
    const expiryLabels = expiryInfo.map((e) => e.date)

    // Build customdata for hover: 2D array matching surface shape [expiry_idx][strike_idx]
    const customdata = surface.map((_, i) => Array(strikes.length).fill(expiryLabels[i]))

    const data: PlotlyTypes.Data[] = [
      {
        type: 'surface' as const,
        x: strikes,
        y: yIndices,
        z: surface,
        customdata: customdata as unknown as PlotlyTypes.Datum[][],
        colorscale: themeColors.colorscale as PlotlyTypes.ColorScale,
        hovertemplate: 'Strike: %{x}<br>Expiry: %{customdata}<br>IV: %{z:.2f}%<extra></extra>',
        colorbar: {
          title: { text: 'IV %', font: { color: themeColors.text, size: 12, family: PLOT_SANS } },
          tickfont: { color: themeColors.tick, size: 11, family: PLOT_MONO },
          outlinewidth: 0,
          ...(wide
            ? { len: 0.6 }
            : {
                orientation: 'h' as const,
                x: 0.5,
                xanchor: 'center' as const,
                y: 0,
                yanchor: 'bottom' as const,
                len: 0.9,
                thickness: 10,
              }),
        },
        opacity: 0.95,
      },
    ]

    const layout: Partial<PlotlyTypes.Layout> = {
      ...plotFrame(themeColors.look),
      autosize: true,
      margin: { l: 0, r: 0, t: 0, b: 0 },
      scene: {
        aspectmode: 'manual' as const,
        aspectratio: { x: 2, y: 1.2, z: 0.8 },
        domain: { x: [0, 1], y: wide ? [0, 1] : [0.14, 1] },
        xaxis: {
          title: {
            text: 'Strike Price',
            font: { color: themeColors.text, size: 12, family: PLOT_SANS },
          },
          tickfont: { color: themeColors.tick, size: 11, family: PLOT_MONO },
          gridcolor: themeColors.grid,
          backgroundcolor: 'rgba(0,0,0,0)',
        },
        yaxis: {
          title: { text: 'Expiry', font: { color: themeColors.text, size: 12, family: PLOT_SANS } },
          tickfont: { color: themeColors.tick, size: 11, family: PLOT_MONO },
          tickvals: yIndices,
          ticktext: expiryLabels,
          gridcolor: themeColors.grid,
          backgroundcolor: 'rgba(0,0,0,0)',
        },
        zaxis: {
          title: {
            text: 'Implied Volatility',
            font: { color: themeColors.text, size: 12, family: PLOT_SANS },
          },
          tickfont: { color: themeColors.tick, size: 11, family: PLOT_MONO },
          gridcolor: themeColors.grid,
          backgroundcolor: 'rgba(0,0,0,0)',
        },
        // A phone's narrow frame would cut the wide box at both sides, so the
        // camera stands further back there.
        camera: {
          eye: wide ? { x: 1.6, y: -1.6, z: 0.7 } : { x: 2.8, y: -2.8, z: 1.2 },
        },
        bgcolor: 'rgba(0,0,0,0)',
      },
      showlegend: false,
    }

    return { data, layout }
  }, [surfaceData, themeColors, wide])

  const plotConfig: Partial<PlotlyTypes.Config> = useMemo(
    () => ({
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
    <div
      data-page-flush
      className="flex min-h-[calc(100dvh-7.25rem-env(safe-area-inset-bottom))] flex-col md:min-h-[calc(100dvh-4.75rem)]"
    >
      <h1 className="sr-only">Vol Surface</h1>
      <ToolBand>
        <Select value={selectedExchange} onValueChange={setSelectedExchange}>
          <SelectTrigger className={`w-full font-mono md:w-24 ${TRIGGER}`}>
            <SelectValue placeholder="Exchange" />
          </SelectTrigger>
          <SelectContent>
            {toolsFnoExchanges.map((ex) => (
              <SelectItem key={ex.value} value={ex.value} className="font-mono">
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
              className={`w-full justify-between border-edge bg-raised px-2.5 font-mono font-normal max-md:px-2 md:w-[140px] ${CONTROL}`}
            >
              <span className="min-w-0 text-left leading-4 whitespace-normal [overflow-wrap:anywhere]">
                {selectedUnderlying || 'Underlying'}
              </span>
              <ChevronsUpDown className="size-4 shrink-0 text-text-3" />
            </Button>
          </PopoverTrigger>
          <PopoverContent className="w-60 p-0" align="start">
            <Command>
              <CommandInput placeholder="Search underlying..." />
              <CommandList>
                <CommandEmpty>No underlying found</CommandEmpty>
                <CommandGroup>
                  {underlyings.map((u) => (
                    <CommandItem
                      key={u}
                      value={u}
                      className="font-mono"
                      onSelect={() => {
                        setSelectedUnderlying(u)
                        setUnderlyingOpen(false)
                      }}
                    >
                      <Check
                        className={`size-4 ${selectedUnderlying === u ? 'opacity-100' : 'opacity-0'}`}
                      />
                      {u}
                    </CommandItem>
                  ))}
                </CommandGroup>
              </CommandList>
            </Command>
          </PopoverContent>
        </Popover>

        <Select value={strikeCount} onValueChange={setStrikeCount}>
          <SelectTrigger className={`w-full font-mono max-md:font-sans md:w-[136px] ${TRIGGER}`}>
            <SelectValue placeholder="Strikes" />
          </SelectTrigger>
          <SelectContent>
            {STRIKE_COUNTS.map((s) => (
              <SelectItem key={s.value} value={s.value} className="font-mono">
                {s.label} Strikes
              </SelectItem>
            ))}
          </SelectContent>
        </Select>

        <div aria-hidden="true" className="hidden md:block md:flex-1" />

        {/* Readouts: their own row above the button on a phone, beside it from 768 */}
        {surfaceData && <Readouts data={surfaceData} />}

        <Button
          onClick={loadData}
          disabled={isLoading || selectedExpiries.length === 0}
          className={`col-span-3 ${CONTROL}`}
        >
          {isLoading ? 'Loading...' : 'Load Surface'}
        </Button>
      </ToolBand>

      {/* Expiry selection: one scrolling row on a phone, wrapping from 768 */}
      {expiries.length > 0 && (
        <div
          className={`flex items-center gap-2 overflow-x-auto border-b border-line bg-surface py-2 md:flex-wrap ${INSET} ${RULE}`}
        >
          <span className="shrink-0 text-xs text-text-2">Expiries:</span>
          <ExpiryChips expiries={expiries} selected={selectedExpiries} onToggle={toggleExpiry} />
        </div>
      )}

      {/* Chart: fills the page down to the status strip */}
      <div className="relative min-h-[420px] flex-1">
        {isLoading && !surfaceData ? (
          <ChartMessage loading className="absolute inset-0">
            Computing volatility surface...
          </ChartMessage>
        ) : surfaceData ? (
          <div className={`absolute inset-0 ${PLOT_MODEBAR}`} style={PLOT_MODEBAR_GLYPHS}>
            <Plot
              data={plotData.data}
              layout={plotData.layout}
              config={plotConfig}
              useResizeHandler
              style={{ width: '100%', height: '100%' }}
            />
          </div>
        ) : (
          <ChartMessage className="absolute inset-0">
            {expiries.length > 0
              ? 'Select expiries and click "Load Surface" to view the volatility surface'
              : 'Select an underlying to begin'}
          </ChartMessage>
        )}
      </div>
    </div>
  )
}

/**
 * Each readout keeps its sentence ("Spot: 26012.45") for a screen reader and
 * shows as a label beside a figure, the way every readout on the tools reads.
 * A figure the server did not send reads `--`, and none is clipped.
 */
function Readouts({ data }: { data: VolSurfaceData }) {
  const items = [
    { label: 'Spot', value: data.underlying_ltp?.toFixed(2) },
    { label: 'ATM', value: data.atm_strike },
    { label: 'Expiries', value: data.expiries.length },
    { label: 'Strikes', value: data.strikes.length },
  ]
  return (
    <dl className="col-span-3 grid grid-cols-4 gap-2 md:flex md:items-baseline md:gap-4">
      {items.map((r) => (
        <div
          key={r.label}
          className="flex min-w-0 flex-col md:flex-row md:items-baseline md:gap-1.5"
        >
          <dt className="sr-only">{`${r.label}: ${r.value ?? '--'}`}</dt>
          <dt
            aria-hidden="true"
            className="text-[11px] leading-4 font-medium tracking-[0.06em] text-text-2 uppercase font-stretch-[90%]"
          >
            {r.label}
          </dt>
          <dd
            aria-hidden="true"
            className="font-mono text-sm [overflow-wrap:anywhere] text-foreground"
          >
            {r.value ?? '--'}
          </dd>
        </div>
      ))}
    </dl>
  )
}

/** The expiries to draw, each a toggle: the accent on its soft ground while chosen. */
function ExpiryChips({
  expiries,
  selected,
  onToggle,
}: {
  expiries: string[]
  selected: string[]
  onToggle: (expiry: string) => void
}) {
  const chosen = new Set(selected)
  return expiries.map((exp) => (
    <button
      key={exp}
      type="button"
      onClick={() => onToggle(exp)}
      aria-pressed={chosen.has(exp)}
      className={`h-11 shrink-0 rounded-md border px-2 font-mono text-xs transition-colors md:h-8 xl:h-7 ${
        chosen.has(exp)
          ? 'border-brand bg-brand-soft text-brand'
          : 'border-transparent bg-raised text-text-2 hover:bg-pressed hover:text-foreground'
      }`}
    >
      {exp}
    </button>
  ))
}
