import { Check, ChevronsUpDown } from 'lucide-react'
import type * as PlotlyTypes from 'plotly.js'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { type GEXDataResponse, gexApi } from '@/api/gex'
import {
  axisLook,
  baseLayout,
  MONO,
  plotlyLook,
  SANS,
  softBar,
  TITLE,
  withAlpha,
} from '@/components/options-b/plotlyLook'
import {
  AutoToggle,
  BODY_ROW,
  ChartMessage,
  CONTROL,
  CURRENT_ROW,
  HEAD_ROW,
  INSET,
  PanelHeader,
  PhoneTabs,
  RULE,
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
import { useThemeStore } from '@/stores/themeStore'
import { showToast } from '@/utils/toast'

// FNO_EXCHANGES and DEFAULT_UNDERLYINGS are now provided by useSupportedExchanges() hook

const AUTO_REFRESH_INTERVAL = 30000

function convertExpiryForAPI(expiry: string): string {
  if (!expiry) return ''
  const parts = expiry.split('-')
  if (parts.length === 3) {
    return `${parts[0]}${parts[1].toUpperCase()}${parts[2].slice(-2)}`
  }
  return expiry.replace(/-/g, '').toUpperCase()
}

export default function GEXDashboard() {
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
  const [gexData, setGexData] = useState<GEXDataResponse | null>(null)
  const [isLoading, setIsLoading] = useState(false)
  const [autoRefresh, setAutoRefresh] = useState(false)
  // Which chart a phone shows; from 768 both are on the page
  const [phoneChart, setPhoneChart] = useState('oi')
  const requestIdRef = useRef(0)
  const intervalRef = useRef<ReturnType<typeof setInterval> | null>(null)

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
    setGexData(null)

    let cancelled = false
    const fetchUnderlyings = async () => {
      try {
        const response = await gexApi.getUnderlyings(selectedExchange)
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
    setGexData(null)

    let cancelled = false
    const fetchExpiries = async () => {
      try {
        const response = await gexApi.getExpiries(selectedExchange, selectedUnderlying)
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

  // Fetch GEX data
  const fetchGEXData = useCallback(async () => {
    if (!selectedExpiry) return
    const requestId = ++requestIdRef.current
    setIsLoading(true)
    try {
      const expiryForAPI = convertExpiryForAPI(selectedExpiry)
      const response = await gexApi.getGEXData({
        underlying: selectedUnderlying,
        exchange: selectedExchange,
        expiry_date: expiryForAPI,
      })
      if (requestIdRef.current !== requestId) return
      if (response.status === 'success') {
        setGexData(response)
      } else {
        showToast.error(response.message || 'Failed to fetch GEX data')
      }
    } catch (error) {
      if (requestIdRef.current !== requestId) return
      showToast.error(serverSentence(error, 'Failed to fetch GEX data'))
    } finally {
      if (requestIdRef.current === requestId) setIsLoading(false)
    }
  }, [selectedUnderlying, selectedExpiry, selectedExchange])

  // biome-ignore lint/correctness/useExhaustiveDependencies: must fire only on selectedExpiry change; including fetchGEXData would re-run with mixed exchange/underlying params during an exchange switch and fire a stale GEX request
  useEffect(() => {
    if (selectedExpiry) {
      fetchGEXData()
    }
    // react-doctor-disable-next-line react-doctor/exhaustive-deps -- fires on a new expiry only: fetchGEXData changes with the exchange and underlying first, and firing then would request a stale expiry for the new pair
  }, [selectedExpiry])

  // Auto-refresh
  useEffect(() => {
    if (autoRefresh && selectedExpiry) {
      intervalRef.current = setInterval(fetchGEXData, AUTO_REFRESH_INTERVAL)
    }
    return () => {
      if (intervalRef.current) {
        clearInterval(intervalRef.current)
        intervalRef.current = null
      }
    }
  }, [autoRefresh, fetchGEXData, selectedExpiry])

  // Theme colors for Plotly: the app's tokens. Calls in profit and puts in loss,
  // as on the Option Chain; a net exposure's sign in info and warning, since it
  // is not money; the current strike in the accent.
  const themeColors = useMemo(() => {
    const look = plotlyLook(mode, appMode)
    return {
      look,
      text: look.text,
      ink: look.ink,
      grid: look.grid,
      ceBar: look.profit,
      peBar: look.loss,
      positiveGex: look.info,
      negativeGex: look.warning,
      atmLine: look.accent,
    }
  }, [mode, appMode])

  // Plotly config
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

  // Build OI Walls chart
  const oiWallsPlot = useMemo(() => {
    if (!gexData?.chain) return { data: [], layout: {} }

    const atmStrike = gexData.atm_strike
    const chain = gexData.chain

    const xIndices = chain.map((_, i) => i)
    const tickLabels = chain.map((item) => formatStrike(item.strike))
    const ceOILots = chain.map((item) =>
      openInterestInLots(item.ce_oi, gexData.lot_size, gexData.oi_unit)
    )
    const peOILots = chain.map((item) =>
      openInterestInLots(item.pe_oi, gexData.lot_size, gexData.oi_unit)
    )

    const tickStep = Math.max(1, Math.floor(chain.length / 15))
    const tickVals = xIndices.filter((_, i) => i % tickStep === 0)
    const tickText = tickLabels.filter((_, i) => i % tickStep === 0)

    const data: PlotlyTypes.Data[] = [
      {
        x: xIndices,
        y: ceOILots,
        type: 'bar' as const,
        name: 'Call OI (lots)',
        marker: softBar(themeColors.ceBar),
        hovertemplate: 'Strike %{text}<br>CE OI: %{y:,}<extra></extra>',
        text: tickLabels,
        textposition: 'none' as const,
      },
      {
        x: xIndices,
        y: peOILots,
        type: 'bar' as const,
        name: 'Put OI (lots)',
        marker: softBar(themeColors.peBar),
        hovertemplate: 'Strike %{text}<br>PE OI: %{y:,}<extra></extra>',
        text: tickLabels,
        textposition: 'none' as const,
      },
    ]

    const atmIndex = atmStrike ? chain.findIndex((item) => item.strike === atmStrike) : -1

    const annotations: Partial<PlotlyTypes.Annotations>[] =
      atmIndex >= 0
        ? [
            {
              x: atmIndex,
              y: 1,
              yref: 'paper' as const,
              text: `ATM ${formatStrike(atmStrike)}`,
              showarrow: false,
              font: { color: themeColors.atmLine, size: 11, family: MONO },
              yanchor: 'bottom' as const,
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
              line: { color: themeColors.atmLine, width: 1, dash: 'dash' as const },
            },
          ]
        : []

    const expiryLabel = convertExpiryForAPI(selectedExpiry)

    const layout: Partial<PlotlyTypes.Layout> = {
      ...baseLayout(themeColors.look),
      title: {
        text: `${selectedUnderlying} ${expiryLabel} - OI Walls`,
        ...TITLE,
        font: { ...TITLE.font, color: themeColors.ink },
      },
      barmode: 'group' as const,
      bargap: 0.15,
      hovermode: 'x unified' as const,
      showlegend: true,
      legend: {
        orientation: 'h' as const,
        x: 0.5,
        xanchor: 'center' as const,
        yref: 'container' as const,
        y: 0,
        yanchor: 'bottom' as const,
        font: { color: themeColors.text, size: 11, family: SANS },
      },
      margin: { l: 60, r: 16, t: 52, b: 80 },
      xaxis: {
        tickmode: 'array' as const,
        tickvals: tickVals,
        ticktext: tickText,
        ...axisLook(themeColors.look, 'Strike Price'),
        tickangle: -45,
      },
      yaxis: {
        ...axisLook(themeColors.look, 'Open Interest (lots)'),
        tickformat: ',',
      },
      annotations,
      shapes,
    }

    return { data, layout }
  }, [gexData, themeColors, selectedExpiry, selectedUnderlying])

  // Build Net GEX chart
  const netGexPlot = useMemo(() => {
    if (!gexData?.chain) return { data: [], layout: {} }

    const atmStrike = gexData.atm_strike
    const chain = gexData.chain

    const xIndices = chain.map((_, i) => i)
    const tickLabels = chain.map((item) => formatStrike(item.strike))
    const netGexValues = chain.map((item) => item.net_gex)

    // Color bars based on positive/negative
    const barColors = netGexValues.map((v) =>
      v >= 0 ? themeColors.positiveGex : themeColors.negativeGex
    )

    const tickStep = Math.max(1, Math.floor(chain.length / 15))
    const tickVals = xIndices.filter((_, i) => i % tickStep === 0)
    const tickText = tickLabels.filter((_, i) => i % tickStep === 0)

    const data: PlotlyTypes.Data[] = [
      {
        x: xIndices,
        y: netGexValues,
        type: 'bar' as const,
        name: 'Net GEX',
        // The soft fill on its strong outline, as the OI Walls are drawn
        marker: {
          color: barColors.map((c) => withAlpha(c, 0.35)),
          line: { color: barColors, width: 1 },
        },
        hovertemplate: 'Strike %{text}<br>Net GEX: %{y:,.2f}<extra></extra>',
        text: tickLabels,
        textposition: 'none' as const,
        showlegend: false,
      },
    ]

    const atmIndex = atmStrike ? chain.findIndex((item) => item.strike === atmStrike) : -1

    const annotations: Partial<PlotlyTypes.Annotations>[] =
      atmIndex >= 0
        ? [
            {
              x: atmIndex,
              y: 1,
              yref: 'paper' as const,
              text: `ATM ${formatStrike(atmStrike)}`,
              showarrow: false,
              font: { color: themeColors.atmLine, size: 11, family: MONO },
              yanchor: 'bottom' as const,
            },
          ]
        : []

    const shapes: Partial<PlotlyTypes.Shape>[] = [
      // Zero line
      {
        type: 'line' as const,
        x0: 0,
        x1: 1,
        xref: 'paper' as const,
        y0: 0,
        y1: 0,
        line: { color: themeColors.look.line, width: 1 },
      },
    ]

    if (atmIndex >= 0) {
      shapes.push({
        type: 'line' as const,
        x0: atmIndex,
        x1: atmIndex,
        y0: 0,
        y1: 1,
        yref: 'paper' as const,
        line: { color: themeColors.atmLine, width: 1, dash: 'dash' as const },
      })
    }

    const expiryLabel = convertExpiryForAPI(selectedExpiry)

    const layout: Partial<PlotlyTypes.Layout> = {
      ...baseLayout(themeColors.look),
      title: {
        text: `${selectedUnderlying} ${expiryLabel} - Net GEX Walls`,
        ...TITLE,
        font: { ...TITLE.font, color: themeColors.ink },
      },
      hovermode: 'x unified' as const,
      showlegend: false,
      margin: { l: 60, r: 16, t: 52, b: 80 },
      xaxis: {
        tickmode: 'array' as const,
        tickvals: tickVals,
        ticktext: tickText,
        ...axisLook(themeColors.look, 'Strike Price'),
        tickangle: -45,
      },
      yaxis: {
        ...axisLook(themeColors.look, 'Net GEX (gamma x open interest in units)'),
        tickformat: ',',
      },
      annotations,
      shapes,
    }

    return { data, layout }
  }, [gexData, themeColors, selectedExpiry, selectedUnderlying])

  // Find top GEX strikes
  const topStrikes = useMemo(() => {
    if (!gexData?.chain) return { topCallOI: [], topPutOI: [], topNetGex: [] }

    const chain = [...gexData.chain]
    const inLots = (oi: number) => openInterestInLots(oi, gexData.lot_size, gexData.oi_unit)

    const topCallOI = [...chain]
      .sort((a, b) => b.ce_oi - a.ce_oi)
      .slice(0, 5)
      .map((item) => ({ strike: item.strike, value: inLots(item.ce_oi) }))

    const topPutOI = [...chain]
      .sort((a, b) => b.pe_oi - a.pe_oi)
      .slice(0, 5)
      .map((item) => ({ strike: item.strike, value: inLots(item.pe_oi) }))

    const topNetGex = [...chain]
      .sort((a, b) => Math.abs(b.net_gex) - Math.abs(a.net_gex))
      .slice(0, 5)
      .map((item) => ({ strike: item.strike, value: item.net_gex }))

    return { topCallOI, topPutOI, topNetGex }
  }, [gexData])

  const hasChain = Boolean(gexData?.chain && gexData.chain.length > 0)
  const netTone = (value: number) => (value >= 0 ? 'text-info' : 'text-warning')

  return (
    <div data-page-flush className="flex flex-col">
      <h1 className="sr-only">GEX Dashboard</h1>
      <ToolBand>
        {/* Exchange selector */}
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

        {/* Underlying selector */}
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

        {/* Expiry selector */}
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

        {/* Auto-refresh toggle */}
        <AutoToggle
          on={autoRefresh}
          onClick={() => setAutoRefresh(!autoRefresh)}
          className="col-start-2 md:ml-auto"
        />

        {/* Refresh */}
        <Button onClick={fetchGEXData} disabled={isLoading} className={CONTROL}>
          {isLoading ? 'Loading...' : 'Refresh'}
        </Button>
      </ToolBand>

      {/* Readouts */}
      {gexData && gexData.status === 'success' && (
        <StatStrip
          sentences
          items={[
            { label: 'Spot', value: formatIndian(gexData.spot_price, 2) },
            ...(gexData.futures_price
              ? [{ label: 'Futures', value: formatIndian(gexData.futures_price, 2) }]
              : []),
            { label: 'Lot Size', value: formatIndian(gexData.lot_size, 0) },
            { label: 'PCR', value: formatRatio(gexData.pcr_oi) },
            { label: 'ATM', value: formatStrike(gexData.atm_strike) },
            {
              label: 'Net GEX',
              value: compactIndian(gexData.total_net_gex || 0),
              tone: netTone(gexData.total_net_gex || 0),
            },
          ]}
        />
      )}

      {/* One chart at a time on a phone */}
      {hasChain && (
        <PhoneTabs
          label="GEX charts"
          tabs={[
            { value: 'oi', label: 'OI Walls' },
            { value: 'net', label: 'Net GEX Walls' },
          ]}
          value={phoneChart}
          onChange={setPhoneChart}
        />
      )}

      {/* Charts: side by side from 1024. On a phone with a chain they share one
          cell and the hidden one keeps its size; before one, both sentences stack. */}
      <div className="grid grid-cols-1 lg:grid-cols-2">
        {/* OI Walls Chart */}
        <section
          className={`h-[380px] border-b border-line md:h-[420px] xl:h-[450px] ${RULE} ${hasChain ? `max-md:[grid-area:1/1] ${phoneChart !== 'oi' ? 'max-md:invisible' : ''}` : ''}`}
        >
          {isLoading && !gexData ? (
            <ChartMessage loading className="h-full">
              Loading GEX data...
            </ChartMessage>
          ) : gexData?.chain && gexData.chain.length > 0 ? (
            <Plot
              data={oiWallsPlot.data}
              layout={oiWallsPlot.layout}
              config={plotConfig}
              useResizeHandler
              style={{ width: '100%', height: '100%' }}
            />
          ) : (
            <ChartMessage className="h-full">
              {selectedExpiry
                ? 'No OI data available'
                : 'Select an underlying and expiry to view OI Walls'}
            </ChartMessage>
          )}
        </section>

        {/* Net GEX Chart */}
        <section
          className={`h-[380px] border-b border-line md:h-[420px] lg:border-l xl:h-[450px] ${RULE} ${hasChain ? `max-md:[grid-area:1/1] ${phoneChart !== 'net' ? 'max-md:invisible' : ''}` : ''}`}
        >
          {isLoading && !gexData ? (
            <ChartMessage loading className="h-full">
              Loading GEX data...
            </ChartMessage>
          ) : gexData?.chain && gexData.chain.length > 0 ? (
            <Plot
              data={netGexPlot.data}
              layout={netGexPlot.layout}
              config={plotConfig}
              useResizeHandler
              style={{ width: '100%', height: '100%' }}
            />
          ) : (
            <ChartMessage className="h-full">
              {selectedExpiry
                ? 'No GEX data available'
                : 'Select an underlying and expiry to view Net GEX'}
            </ChartMessage>
          )}
        </section>
      </div>

      {/* Top Strikes Tables */}
      {gexData?.chain && gexData.chain.length > 0 && (
        <div className="grid grid-cols-1 md:grid-cols-3">
          {(
            [
              ['Top Call OI (Resistance)', topStrikes.topCallOI, false],
              ['Top Put OI (Support)', topStrikes.topPutOI, false],
              ['Top Net GEX Strikes', topStrikes.topNetGex, true],
            ] as const
          ).map(([title, rows, signed], column) => (
            <section
              key={title}
              className={`border-b border-line ${column > 0 ? 'md:border-l' : ''} ${RULE}`}
            >
              <PanelHeader title={<h3>{title}</h3>} />
              <ol className={`py-1 ${INSET}`}>
                {rows.map((item, idx) => (
                  <li
                    key={item.strike}
                    className="flex h-8 items-center justify-between gap-3 border-b border-grid text-sm last:border-0"
                  >
                    <span className="font-mono text-text-2">
                      {idx + 1}. {formatStrike(item.strike)}
                    </span>
                    <span
                      className={`font-mono ${signed ? netTone(item.value) : 'text-foreground'}`}
                    >
                      {signed && item.value >= 0 ? '+' : ''}
                      {compactIndian(item.value)}
                    </span>
                  </li>
                ))}
              </ol>
            </section>
          ))}
        </div>
      )}

      {/* GEX Data Table */}
      {gexData?.chain && gexData.chain.length > 0 && (
        <section>
          <PanelHeader title={<h3>GEX Table</h3>} />
          <div className="max-h-[500px] overflow-auto">
            <table className="w-full text-sm">
              <thead className="sticky top-0 z-10 bg-raised">
                <tr className={HEAD_ROW}>
                  <th>Strike</th>
                  <th className="text-right">Call GEX</th>
                  <th className="text-right">Put GEX</th>
                  <th className="text-right">Net GEX</th>
                </tr>
              </thead>
              <tbody>
                {gexData.chain.map((item) => {
                  const isATM = item.strike === gexData.atm_strike
                  return (
                    <tr
                      key={item.strike}
                      className={`${BODY_ROW} font-mono ${isATM ? `${CURRENT_ROW} font-semibold` : 'hover:bg-raised'}`}
                    >
                      <td>
                        {formatStrike(item.strike)}
                        {isATM && (
                          <span className="ml-2 font-sans text-xs font-medium text-brand">ATM</span>
                        )}
                      </td>
                      <td className="text-right">{formatIndian(item.ce_gex, 2)}</td>
                      <td className="text-right">{formatIndian(item.pe_gex, 2)}</td>
                      <td className={`text-right ${netTone(item.net_gex)}`}>
                        {item.net_gex >= 0 ? '+' : ''}
                        {formatIndian(item.net_gex, 2)}
                      </td>
                    </tr>
                  )
                })}
              </tbody>
              <tfoot className={`sticky bottom-0 border-t border-line bg-raised ${RULE}`}>
                <tr className={`${BODY_ROW} border-b-0 font-mono font-semibold`}>
                  <td className="font-sans">Total</td>
                  <td className="text-right">{formatIndian(gexData.total_ce_gex || 0, 2)}</td>
                  <td className="text-right">{formatIndian(gexData.total_pe_gex || 0, 2)}</td>
                  <td className={`text-right ${netTone(gexData.total_net_gex || 0)}`}>
                    {(gexData.total_net_gex || 0) >= 0 ? '+' : ''}
                    {formatIndian(gexData.total_net_gex || 0, 2)}
                  </td>
                </tr>
              </tfoot>
            </table>
          </div>
        </section>
      )}
    </div>
  )
}
