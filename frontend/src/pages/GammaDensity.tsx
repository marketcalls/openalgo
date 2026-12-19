import { Check, ChevronDown } from 'lucide-react'
import type * as PlotlyTypes from 'plotly.js'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  type ExpectedMoveBand,
  type GammaDensityResponse,
  gammaDensityApi,
} from '@/api/gamma-density'
import {
  TOOL_COMBOBOX,
  TOOL_COMBOBOX_VALUE,
  TOOL_PRIMARY,
  TOOL_SELECT,
  ToolChartState,
  ToolControlBand,
  ToolPanel,
} from '@/components/options-a/ToolControls'
import { ToolFigure, ToolFigureStrip } from '@/components/options-a/ToolFigures'
import { PLOT_SANS, plotAxis, plotFrame, toolPlotLook } from '@/components/options-a/toolPlotLook'
import { Badge } from '@/components/ui/badge'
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
import { formatDateTimeIst, formatIndian, PLOTLY_INDIAN_LOCALE } from '@/lib/trading/format'
import { cn } from '@/lib/utils'
import { useThemeStore } from '@/stores/themeStore'
import { showToast } from '@/utils/toast'

const AUTO_REFRESH_MS = 60_000
const GAUSSIAN_POINTS = 121

function convertExpiryForAPI(expiry: string): string {
  if (!expiry) return ''
  const parts = expiry.split('-')
  if (parts.length === 3) {
    return `${parts[0]}${parts[1].toUpperCase()}${parts[2].slice(-2)}`
  }
  return expiry.replace(/-/g, '').toUpperCase()
}

function formatNum(n: number | undefined | null, digits = 2): string {
  return formatIndian(n, digits) || '--'
}

export default function GammaDensity() {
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
  const [data, setData] = useState<GammaDensityResponse | null>(null)
  const [isLoading, setIsLoading] = useState(false)
  const [autoRefresh, setAutoRefresh] = useState(false)
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null)
  const requestIdRef = useRef(0)

  // Re-sync exchange when broker capabilities load asynchronously
  useEffect(() => {
    setSelectedExchange((prev) =>
      prev && fnoExchanges.some((ex) => ex.value === prev) ? prev : defaultFnoExchange
    )
  }, [defaultFnoExchange, fnoExchanges])

  // Fetch underlyings when exchange changes. The defaults are module constants
  // per exchange, so this reference changes only with the exchange or the
  // broker's capabilities.
  const exchangeDefaults = defaultUnderlyings[selectedExchange]
  useEffect(() => {
    const defaults = exchangeDefaults || []
    setUnderlyings(defaults)
    setSelectedUnderlying(defaults[0] || '')
    setExpiries([])
    setSelectedExpiry('')
    setData(null)

    let cancelled = false
    const fetchUnderlyings = async () => {
      try {
        const response = await gammaDensityApi.getUnderlyings(selectedExchange)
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
    setData(null)

    let cancelled = false
    const fetchExpiries = async () => {
      try {
        const response = await gammaDensityApi.getExpiries(selectedExchange, selectedUnderlying)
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

  const fetchData = useCallback(async () => {
    if (!selectedExpiry) return
    const requestId = ++requestIdRef.current
    setIsLoading(true)
    try {
      const response = await gammaDensityApi.getGammaDensity({
        underlying: selectedUnderlying,
        exchange: selectedExchange,
        expiry_date: convertExpiryForAPI(selectedExpiry),
      })
      if (requestIdRef.current !== requestId) return
      if (response.status === 'success') {
        setData(response)
        setLastUpdated(new Date())
      } else {
        showToast.error(response.message || 'Failed to fetch gamma density')
      }
    } catch (error) {
      if (requestIdRef.current !== requestId) return
      showToast.error(serverSentence(error, 'Failed to fetch gamma density'))
    } finally {
      if (requestIdRef.current === requestId) setIsLoading(false)
    }
  }, [selectedUnderlying, selectedExpiry, selectedExchange])

  // biome-ignore lint/correctness/useExhaustiveDependencies: fire only on expiry change to avoid stale mixed-param requests during exchange/underlying switches
  useEffect(() => {
    if (selectedExpiry) fetchData()
    // react-doctor-disable-next-line react-doctor/exhaustive-deps -- fires only on an expiry change: fetchData also changes on an exchange or underlying switch, and running it then would send a request mixing the new and the old selection
  }, [selectedExpiry])

  useEffect(() => {
    if (!autoRefresh || !selectedExpiry) return
    const id = window.setInterval(() => fetchData(), AUTO_REFRESH_MS)
    return () => window.clearInterval(id)
  }, [autoRefresh, selectedExpiry, fetchData])

  // The chart's colours, read from the theme tokens of the look that is on.
  const look = useMemo(() => toolPlotLook(mode, appMode), [mode, appMode])

  // Build one Plotly panel (Intraday or To Expiry)
  const buildPanel = useCallback(
    (
      densityKey: 'density_intraday' | 'density_expiry',
      band: ExpectedMoveBand | undefined
    ): { data: PlotlyTypes.Data[]; layout: Partial<PlotlyTypes.Layout> } => {
      const chain = data?.chain ?? []
      const spot = data?.spot_price
      if (chain.length === 0 || !spot) return { data: [], layout: {} }

      const strikes = chain.map((c) => c.strike)
      const minK = Math.min(...strikes)
      const maxK = Math.max(...strikes)

      // Density (Γ×OI), normalized to its own peak so it sits on a 0..1 axis
      const rawDensity = chain.map((c) => c[densityKey] || 0)
      const maxDensity = Math.max(...rawDensity, 1e-12)
      const density = rawDensity.map((d) => d / maxDensity)

      // Convexity zone — Gaussian centred on spot, width = 1σ expected move
      const sigma = band?.sigma_move && band.sigma_move > 0 ? band.sigma_move : 0
      const gx: number[] = []
      const gy: number[] = []
      if (sigma > 0) {
        const step = (maxK - minK) / (GAUSSIAN_POINTS - 1)
        for (let i = 0; i < GAUSSIAN_POINTS; i++) {
          const x = minK + i * step
          gx.push(x)
          gy.push(Math.exp(-0.5 * ((x - spot) / sigma) ** 2))
        }
      }

      const traces: PlotlyTypes.Data[] = [
        {
          x: gx,
          y: gy,
          type: 'scatter' as const,
          mode: 'lines' as const,
          name: 'Convexity Zone',
          line: { color: look.tick, width: 1 },
          fill: 'tozeroy' as const,
          fillcolor: look.quietFill,
          hovertemplate: 'Price %{x:,.0f}<extra>Convexity</extra>',
        },
        {
          x: strikes,
          y: density,
          type: 'scatter' as const,
          mode: 'lines+markers' as const,
          name: 'Density (Γ×OI)',
          line: { color: look.ink, width: 1.5, shape: 'linear' as const },
          marker: { color: look.ink, size: 3 },
          hovertemplate: 'Strike %{x:,.0f}<br>Density %{y:.2f}<extra></extra>',
        },
      ]

      const shapes: Partial<PlotlyTypes.Shape>[] = []
      const annotations: Partial<PlotlyTypes.Annotations>[] = []

      // ±1σ shaded expected-move band
      if (band && band.one_sigma_low < band.one_sigma_high) {
        shapes.push({
          type: 'rect' as const,
          xref: 'x' as const,
          yref: 'paper' as const,
          x0: band.one_sigma_low,
          x1: band.one_sigma_high,
          y0: 0,
          y1: 1,
          fillcolor: look.band,
          line: { width: 0 },
          layer: 'below' as const,
        })
      }

      // Spot vertical line
      shapes.push({
        type: 'line' as const,
        xref: 'x' as const,
        yref: 'paper' as const,
        x0: spot,
        x1: spot,
        y0: 0,
        y1: 1,
        line: { color: look.ink, width: 1, dash: 'dash' as const },
      })
      annotations.push({
        x: spot,
        y: 1,
        yref: 'paper' as const,
        text: 'Spot',
        showarrow: false,
        font: { family: PLOT_SANS, color: look.ink, size: 11 },
        bgcolor: look.band,
        borderpad: 3,
        yanchor: 'bottom' as const,
        yshift: 2,
      })

      const layout: Partial<PlotlyTypes.Layout> = {
        ...plotFrame(look),
        hovermode: 'x unified' as const,
        showlegend: true,
        legend: {
          orientation: 'h' as const,
          x: 0.5,
          xanchor: 'center' as const,
          y: 1,
          yref: 'container' as const,
          yanchor: 'top' as const,
          font: { family: PLOT_SANS, color: look.text, size: 12 },
        },
        margin: { l: 48, r: 16, t: 64, b: 48 },
        xaxis: {
          ...plotAxis(look, 'Strike / Price'),
          range: [minK, maxK],
          tickformat: ',',
          zeroline: false,
        },
        yaxis: {
          ...plotAxis(look),
          range: [0, 1.08],
        },
        shapes,
        annotations,
      }

      return { data: traces, layout }
    },
    [data, look]
  )

  const intradayPanel = useMemo(
    () => buildPanel('density_intraday', data?.intraday_band),
    [buildPanel, data]
  )
  const expiryPanel = useMemo(
    () => buildPanel('density_expiry', data?.expiry_band),
    [buildPanel, data]
  )

  const plotConfig: Partial<PlotlyTypes.Config> = useMemo(
    () => ({
      ...PLOTLY_INDIAN_LOCALE,
      displayModeBar: false,
      displaylogo: false,
      responsive: true,
    }),
    []
  )

  const hasData = data?.status === 'success' && (data.chain?.length ?? 0) > 0

  return (
    <div data-page-flush className="flex flex-col">
      {/* Header: the state tag and the page's own line */}
      <div className="border-line bg-surface flex min-h-8 flex-wrap items-center gap-x-2 gap-y-1 border-b px-3 py-1.5 [--tw-border-style:var(--rule-style)] xl:px-4">
        <h1 className="sr-only">Gamma Density</h1>
        {lastUpdated && (
          <Badge variant={autoRefresh ? 'default' : 'secondary'} className="uppercase">
            {autoRefresh ? 'Live' : 'Snapshot'}
          </Badge>
        )}
        <p className="text-text-2 text-xs leading-4">
          Γ×OI density and convexity zones — where hedging pressure concentrates
        </p>
      </div>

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
          <Button onClick={fetchData} disabled={isLoading} className={TOOL_PRIMARY}>
            {isLoading ? 'Loading...' : 'Refresh'}
          </Button>
        }
      >
        {/* Auto-refresh toggle: raised when on, outline when off */}
        <Button
          variant={autoRefresh ? 'secondary' : 'outline'}
          onClick={() => setAutoRefresh((v) => !v)}
          disabled={!selectedExpiry}
          className="max-md:h-11 max-md:px-[15px] md:ml-2"
        >
          Auto: {autoRefresh ? 'ON' : 'OFF'}
        </Button>
      </ToolControlBand>

      {/* Figures */}
      {hasData && (
        <ToolFigureStrip>
          <ToolFigure label="Spot" value={formatNum(data?.spot_price, 2)} />
          <ToolFigure label="ATM IV" value={`${formatNum(data?.atm_iv)}%`} />
          <ToolFigure
            label="Sigma Move"
            value={`±${formatNum(data?.sigma_move)}`}
            caption={`${formatNum(data?.dte_days, 1)}d to expiry`}
          />
          <ToolFigure label="1σ Low" value={formatNum(data?.one_sigma_low, 0)} />
          <ToolFigure label="1σ High" value={formatNum(data?.one_sigma_high, 0)} />
          <ToolFigure label="2σ Lower Tail" value={formatNum(data?.two_sigma_low, 0)} />
          <ToolFigure label="2σ Upper Tail" value={formatNum(data?.two_sigma_high, 0)} />
          <ToolFigure label="DTE" value={formatNum(data?.dte_days, 1)} caption="days" />
        </ToolFigureStrip>
      )}

      {/* Charts: two panels side by side on a hairline from 1024 up. The rule's
          style is set on the panels, which draw the divide's border. */}
      <div className="divide-line grid grid-cols-1 divide-y *:[--tw-border-style:var(--rule-style)] lg:grid-cols-2 lg:divide-x lg:divide-y-0">
        <ChartPanel
          title="Intraday"
          subtitle="1-day hedging pressure"
          isLoading={isLoading && !data}
          hasData={hasData && intradayPanel.data.length > 0}
          panel={intradayPanel}
          plotConfig={plotConfig}
          emptyText={selectedExpiry ? 'No gamma data available' : 'Select an underlying and expiry'}
        />
        <ChartPanel
          title="To Expiry"
          subtitle="Terminal pin / gravity"
          isLoading={isLoading && !data}
          hasData={hasData && expiryPanel.data.length > 0}
          panel={expiryPanel}
          plotConfig={plotConfig}
          emptyText={selectedExpiry ? 'No gamma data available' : 'Select an underlying and expiry'}
        />
      </div>

      <p className="border-line text-text-3 border-t px-3 py-2 text-xs leading-4 [--tw-border-style:var(--rule-style)] xl:px-4">
        Shaded band = ±1σ expected range. The density curve marks strikes where dealer Γ×OI is
        concentrated — spot gravitates to (long gamma) or accelerates away from (short gamma) these
        zones. Greeks use the Black-76 model (opengreeks).
        {lastUpdated && (
          <span className="ml-1">Last updated: {formatDateTimeIst(lastUpdated)} IST.</span>
        )}
      </p>
    </div>
  )
}

function ChartPanel({
  title,
  subtitle,
  isLoading,
  hasData,
  panel,
  plotConfig,
  emptyText,
}: {
  title: string
  subtitle: string
  isLoading: boolean
  hasData: boolean
  panel: { data: PlotlyTypes.Data[]; layout: Partial<PlotlyTypes.Layout> }
  plotConfig: Partial<PlotlyTypes.Config>
  emptyText: string
}) {
  return (
    <ToolPanel title={title} meta={subtitle}>
      <div className="h-[420px] min-w-0 lg:h-[max(360px,calc(100dvh-20rem))]">
        {isLoading ? (
          <ToolChartState loading>Loading…</ToolChartState>
        ) : hasData ? (
          <Plot
            data={panel.data}
            layout={panel.layout}
            config={plotConfig}
            useResizeHandler
            style={{ width: '100%', height: '100%' }}
          />
        ) : (
          <ToolChartState>{emptyText}</ToolChartState>
        )}
      </div>
    </ToolPanel>
  )
}
