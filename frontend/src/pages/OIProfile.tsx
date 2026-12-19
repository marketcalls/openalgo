import { Check, ChevronsUpDown } from 'lucide-react'
import type * as PlotlyTypes from 'plotly.js'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { type CandleData, type OIProfileDataResponse, oiProfileApi } from '@/api/oi-profile'
import {
  ChartMessage,
  CONTROL,
  PanelHeader,
  PhoneTabs,
  StatStrip,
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
import Plot from '@/lib/Plot2D'
import {
  lakhCroreTicks,
  PLOT_MODEBAR,
  PLOT_MODEBAR_GLYPHS,
  PLOT_MONO,
  plotAxis,
  plotFrame,
  plotLook,
  softBar,
  withAlpha,
} from '@/lib/plotLook'
import { serverSentence } from '@/lib/serverSentence'
import { PLOTLY_INDIAN_LOCALE } from '@/lib/trading/format'
import { useThemeStore } from '@/stores/themeStore'
import { showToast } from '@/utils/toast'

// FNO_EXCHANGES and DEFAULT_UNDERLYINGS are now provided by useSupportedExchanges() hook

const INTERVAL_DAYS: Record<string, number> = {
  '1m': 1,
  '5m': 5,
  '15m': 7,
}

function convertExpiryForAPI(expiry: string): string {
  if (!expiry) return ''
  const parts = expiry.split('-')
  if (parts.length === 3) {
    return `${parts[0]}${parts[1].toUpperCase()}${parts[2].slice(-2)}`
  }
  return expiry.replace(/-/g, '').toUpperCase()
}

function formatCandleTime(candle: CandleData): string {
  const raw = candle.timestamp ?? candle.time
  if (!raw) return ''
  if (typeof raw === 'number') {
    const ms = raw > 1e12 ? raw : raw * 1000
    const d = new Date(ms)
    const dd = String(d.getDate()).padStart(2, '0')
    const mon = d.toLocaleString('en', { month: 'short' })
    const hh = String(d.getHours()).padStart(2, '0')
    const mm = String(d.getMinutes()).padStart(2, '0')
    return `${dd}-${mon} ${hh}:${mm}`
  }
  const s = String(raw)
  try {
    const d = new Date(s)
    if (!Number.isNaN(d.getTime())) {
      const dd = String(d.getDate()).padStart(2, '0')
      const mon = d.toLocaleString('en', { month: 'short' })
      const hh = String(d.getHours()).padStart(2, '0')
      const mm = String(d.getMinutes()).padStart(2, '0')
      return `${dd}-${mon} ${hh}:${mm}`
    }
  } catch {
    /* use raw */
  }
  return s
}

export default function OIProfile() {
  const { mode, appMode } = useThemeStore()
  const { toolsFnoExchanges, defaultToolsFnoExchange, defaultUnderlyings, isCrypto } =
    useSupportedExchanges()
  // Indian exchanges group the price scale the Indian way and count open
  // interest in lakh and crore; crypto keeps Plotly's own K and M.
  const indianFigures = !isCrypto
  // From 768 the three panes sit side by side; a phone shows one at a time
  const wide = useMediaQuery('(min-width: 48rem)')
  const [phonePane, setPhonePane] = useState('futures')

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
  const [intervals, setIntervals] = useState<string[]>(['5m'])
  const [selectedInterval, setSelectedInterval] = useState('5m')
  const [profileData, setProfileData] = useState<OIProfileDataResponse | null>(null)
  const [isLoading, setIsLoading] = useState(false)
  const requestIdRef = useRef(0)

  // Re-sync exchange when broker capabilities load asynchronously
  useEffect(() => {
    setSelectedExchange((prev) =>
      prev && toolsFnoExchanges.some((ex) => ex.value === prev) ? prev : defaultToolsFnoExchange
    )
  }, [defaultToolsFnoExchange, toolsFnoExchanges])

  // Fetch supported intervals on mount. The selection is checked against them
  // as it stands when they arrive, not as it was at mount.
  useEffect(() => {
    const fetchIntervals = async () => {
      try {
        const response = await oiProfileApi.getIntervals()
        if (response.status === 'success' && response.data?.intervals.length) {
          const offered = response.data.intervals
          setIntervals(offered)
          setSelectedInterval((current) => (offered.includes(current) ? current : offered[0]))
        }
      } catch {
        // Keep defaults
      }
    }
    fetchIntervals()
  }, [])

  // Fetch underlyings when exchange changes
  const exchangeDefaults = defaultUnderlyings[selectedExchange]
  useEffect(() => {
    const defaults = exchangeDefaults || []
    setUnderlyings(defaults)
    setSelectedUnderlying(defaults[0] || '')
    setExpiries([])
    setSelectedExpiry('')
    setProfileData(null)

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
    setSelectedExpiry('')
    setProfileData(null)

    let cancelled = false
    const fetchExpiries = async () => {
      try {
        const response = await oiProfileApi.getExpiries(selectedExchange, selectedUnderlying)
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

  // Fetch profile data
  const fetchProfileData = useCallback(async () => {
    if (!selectedExpiry) return
    const requestId = ++requestIdRef.current
    setIsLoading(true)
    try {
      const expiryForAPI = convertExpiryForAPI(selectedExpiry)
      const days = INTERVAL_DAYS[selectedInterval] || 5
      const response = await oiProfileApi.getProfileData({
        underlying: selectedUnderlying,
        exchange: selectedExchange,
        expiry_date: expiryForAPI,
        interval: selectedInterval,
        days,
      })
      if (requestIdRef.current !== requestId) return
      if (response.status === 'success') {
        setProfileData(response)
        // A success can still carry a note, when the daily OI change covers
        // only some contracts because loading the rest took too long.
        if (response.message) showToast.warning(response.message)
      } else {
        showToast.error(response.message || 'Failed to fetch OI Profile data')
      }
    } catch (error) {
      if (requestIdRef.current !== requestId) return
      showToast.error(serverSentence(error, 'Failed to fetch OI Profile data'))
    } finally {
      if (requestIdRef.current === requestId) setIsLoading(false)
    }
  }, [selectedUnderlying, selectedExpiry, selectedExchange, selectedInterval])

  useEffect(() => {
    if (selectedExpiry) {
      fetchProfileData()
    }
  }, [selectedExpiry, fetchProfileData])

  // Theme colors: the app's tokens. Candles rise in profit and fall in loss;
  // calls in profit and puts in loss, as on the Option Chain, the day's change a
  // lighter step of the same; the ATM strike in the accent.
  const themeColors = useMemo(() => {
    const look = plotLook(mode, appMode)
    return {
      look,
      text: look.text,
      ceOI: softBar(look.profit, 0.55),
      peOI: softBar(look.loss, 0.55),
      ceChange: softBar(withAlpha(look.profit, 0.6), 0.25),
      peChange: softBar(withAlpha(look.loss, 0.6), 0.25),
      atmLine: look.accent,
      increasing: look.profit,
      decreasing: look.loss,
    }
  }, [mode, appMode])

  // Plotly config
  const plotConfig: Partial<PlotlyTypes.Config> = useMemo(
    () => ({
      ...(indianFigures ? PLOTLY_INDIAN_LOCALE : {}),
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
    [indianFigures]
  )

  // Build the 3-column plot
  const profilePlot = useMemo(() => {
    if (!profileData?.oi_chain || !profileData.candles?.length) return { data: [], layout: {} }

    const candles = profileData.candles
    const oiChain = profileData.oi_chain
    const atmStrike = profileData.atm_strike

    // Futures candle time labels (category x-axis)
    const candleTimes = candles.map(formatCandleTime)
    const opens = candles.map((c) => c.open)
    const highs = candles.map((c) => c.high)
    const lows = candles.map((c) => c.low)
    const closes = candles.map((c) => c.close)

    // OI data
    const strikes = oiChain.map((item) => item.strike)
    const ceOI = oiChain.map((item) => item.ce_oi)
    const peOI = oiChain.map((item) => -item.pe_oi) // negative for left side
    const ceOIChange = oiChain.map((item) => item.ce_oi_change)
    const peOIChange = oiChain.map((item) => -item.pe_oi_change)

    // Custom data for hover on PE (show absolute values)
    const peOIAbs = oiChain.map((item) => item.pe_oi)
    const peOIChangeAbs = oiChain.map((item) => item.pe_oi_change)

    // Tick labels for candle x-axis (show every Nth)
    const total = candleTimes.length
    const tickStep = Math.max(1, Math.floor(total / 10))
    const candleTickVals = candleTimes.filter((_, i) => i % tickStep === 0)

    const data: PlotlyTypes.Data[] = [
      // Column 1: Futures candlestick
      {
        x: candleTimes,
        open: opens,
        high: highs,
        low: lows,
        close: closes,
        type: 'candlestick' as const,
        name: profileData.futures_symbol || 'Futures',
        xaxis: 'x',
        yaxis: 'y',
        increasing: { line: { color: themeColors.increasing } },
        decreasing: { line: { color: themeColors.decreasing } },
        showlegend: false,
      },
      // Column 2: CE OI (right side - positive)
      {
        y: strikes,
        x: ceOI,
        type: 'bar' as const,
        orientation: 'h' as const,
        name: 'CE OI',
        marker: themeColors.ceOI,
        xaxis: 'x2',
        yaxis: 'y',
        hovertemplate: '<b>%{y} CE</b><br>OI: %{x:,.0f}<extra></extra>',
        showlegend: false,
      },
      // Column 2: PE OI (left side - negative)
      {
        y: strikes,
        x: peOI,
        type: 'bar' as const,
        orientation: 'h' as const,
        name: 'PE OI',
        marker: themeColors.peOI,
        xaxis: 'x2',
        yaxis: 'y',
        customdata: peOIAbs,
        hovertemplate: '<b>%{y} PE</b><br>OI: %{customdata:,.0f}<extra></extra>',
        showlegend: false,
      },
      // Column 3: CE OI Change (right side)
      {
        y: strikes,
        x: ceOIChange,
        type: 'bar' as const,
        orientation: 'h' as const,
        name: 'CE Change',
        marker: themeColors.ceChange,
        xaxis: 'x3',
        yaxis: 'y',
        hovertemplate: '<b>%{y} CE</b><br>Change: %{x:,.0f}<extra></extra>',
        showlegend: false,
      },
      // Column 3: PE OI Change (left side - negative)
      {
        y: strikes,
        x: peOIChange,
        type: 'bar' as const,
        orientation: 'h' as const,
        name: 'PE Change',
        marker: themeColors.peChange,
        xaxis: 'x3',
        yaxis: 'y',
        customdata: peOIChangeAbs,
        hovertemplate: '<b>%{y} PE</b><br>Change: %{customdata:,.0f}<extra></extra>',
        showlegend: false,
      },
    ]

    // ATM horizontal line
    const shapes: Partial<PlotlyTypes.Shape>[] = atmStrike
      ? [
          {
            type: 'line' as const,
            x0: 0,
            x1: 1,
            xref: 'paper' as const,
            y0: atmStrike,
            y1: atmStrike,
            line: { color: themeColors.atmLine, width: 1, dash: 'dash' as const },
          },
        ]
      : []

    const annotations: Partial<PlotlyTypes.Annotations>[] = atmStrike
      ? [
          {
            x: 0,
            xref: 'paper' as const,
            y: atmStrike,
            text: `ATM ${atmStrike}`,
            showarrow: false,
            font: { color: themeColors.atmLine, size: 11, family: PLOT_MONO },
            xanchor: 'left' as const,
            yanchor: 'bottom' as const,
          },
        ]
      : []

    // A phone shows the pane its tab names across the full width; the other two
    // panes' axes and traces are hidden, so the strike axis stays shared.
    const pane = (key: string, domain: number[]) =>
      wide ? { domain } : { domain: [0, 1], visible: phonePane === key }
    const paneOf = ['futures', 'oi', 'oi', 'change', 'change']
    for (const [i, trace] of data.entries()) {
      if (!wide && paneOf[i] !== phonePane) (trace as { visible?: boolean }).visible = false
    }

    // The title is drawn in the panel header above the figure; the shared
    // price scale runs down the figure's right edge.
    const layout: Partial<PlotlyTypes.Layout> = {
      ...plotFrame(themeColors.look),
      barmode: 'overlay' as const,
      bargap: 0.1,
      showlegend: false,
      margin: { l: 16, r: 60, t: 32, b: 56 },
      // Column 1: Futures candles
      xaxis: {
        ...plotAxis(themeColors.look, 'Time'),
        ...pane('futures', [0, 0.48]),
        type: 'category' as const,
        tickmode: 'array' as const,
        tickvals: candleTickVals,
        tickangle: -45,
        rangeslider: { visible: false },
      },
      // Column 2: Current OI
      xaxis2: {
        ...plotAxis(themeColors.look, 'CE <-> PE OI'),
        ...(indianFigures ? lakhCroreTicks([...ceOI, ...peOI]) : {}),
        ...pane('oi', [0.5, 0.74]),
        anchor: 'y' as const,
        zeroline: true,
      },
      // Column 3: OI Change
      xaxis3: {
        ...plotAxis(themeColors.look, 'CE <-> PE Change (D)'),
        ...(indianFigures ? lakhCroreTicks([...ceOIChange, ...peOIChange]) : {}),
        ...pane('change', [0.76, 1]),
        anchor: 'y' as const,
        zeroline: true,
      },
      // Shared Y-axis (price/strike)
      yaxis: {
        ...plotAxis(themeColors.look, 'Price / Strike'),
        ...(indianFigures ? { tickformat: ',' } : {}),
        side: 'right' as const,
        anchor: 'free' as const,
        position: 1,
        showgrid: true,
      },
      shapes,
      annotations,
    }

    return { data, layout }
  }, [profileData, themeColors, wide, phonePane, indianFigures])

  return (
    <div
      data-page-flush
      className="flex min-h-[calc(100dvh-7.25rem-env(safe-area-inset-bottom))] flex-col md:min-h-[calc(100dvh-4.75rem)]"
    >
      <h1 className="sr-only">OI Profile</h1>
      <ToolBand>
        {/* Exchange */}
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

        {/* Underlying */}
        <Popover open={underlyingOpen} onOpenChange={setUnderlyingOpen}>
          <PopoverTrigger asChild>
            <Button
              variant="outline"
              role="combobox"
              aria-expanded={underlyingOpen}
              className={`w-full justify-between border-edge bg-raised px-2.5 font-mono font-normal max-md:px-2 md:w-40 ${CONTROL}`}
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

        {/* Expiry */}
        <Select
          value={selectedExpiry}
          onValueChange={setSelectedExpiry}
          disabled={expiries.length === 0}
        >
          <SelectTrigger className={`w-full font-mono md:w-40 ${TRIGGER}`}>
            <SelectValue placeholder="Expiry" />
          </SelectTrigger>
          <SelectContent>
            {expiries.map((e) => (
              <SelectItem key={e} value={e} className="font-mono">
                {e}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>

        {/* Interval */}
        <Select value={selectedInterval} onValueChange={setSelectedInterval}>
          <SelectTrigger className={`w-full font-mono md:w-24 ${TRIGGER}`}>
            <SelectValue placeholder="Interval" />
          </SelectTrigger>
          <SelectContent>
            {intervals.map((i) => (
              <SelectItem key={i} value={i} className="font-mono">
                {i}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>

        {/* Refresh */}
        <Button
          onClick={fetchProfileData}
          disabled={isLoading}
          className={`col-start-3 md:ml-auto ${CONTROL}`}
        >
          {isLoading ? 'Loading...' : 'Refresh'}
        </Button>
      </ToolBand>

      {/* Readouts */}
      {profileData && profileData.status === 'success' && (
        <StatStrip
          sentences
          items={[
            { label: 'Spot', value: profileData.spot_price?.toFixed(1) },
            { label: 'ATM', value: profileData.atm_strike },
            { label: 'Lot Size', value: profileData.lot_size },
            ...(profileData.futures_symbol
              ? [{ label: 'Futures', value: profileData.futures_symbol, wide: true }]
              : []),
            { label: 'Interval', value: profileData.interval },
            { label: 'Candles', value: profileData.candles?.length || 0 },
          ]}
        />
      )}

      {/* Chart */}
      {profilePlot.data.length > 0 && (
        <>
          <PanelHeader
            title={`${selectedUnderlying} ${convertExpiryForAPI(selectedExpiry)} - Futures with OI Profile`}
          />
          <PhoneTabs
            label="OI Profile panes"
            tabs={[
              { value: 'futures', label: 'Futures' },
              { value: 'oi', label: 'CE <-> PE OI' },
              { value: 'change', label: 'CE <-> PE Change (D)' },
            ]}
            value={phonePane}
            onChange={setPhonePane}
          />
        </>
      )}
      <div className="relative min-h-[480px] flex-1">
        {isLoading && !profileData ? (
          <ChartMessage loading className="absolute inset-0">
            Loading OI Profile data...
          </ChartMessage>
        ) : profilePlot.data.length > 0 ? (
          <div className={`absolute inset-0 ${PLOT_MODEBAR}`} style={PLOT_MODEBAR_GLYPHS}>
            <Plot
              data={profilePlot.data}
              layout={profilePlot.layout}
              config={plotConfig}
              useResizeHandler
              style={{ width: '100%', height: '100%' }}
            />
          </div>
        ) : (
          <ChartMessage className="absolute inset-0">
            {selectedExpiry
              ? 'No data available'
              : 'Select an underlying and expiry to view OI Profile'}
          </ChartMessage>
        )}
      </div>
    </div>
  )
}
