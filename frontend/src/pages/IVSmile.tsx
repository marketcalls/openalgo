import { Check, ChevronsUpDown } from 'lucide-react'
import type * as PlotlyTypes from 'plotly.js'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { type IVSmileDataResponse, ivSmileApi } from '@/api/iv-smile'
import { axisLook, baseLayout, MONO, plotlyLook, SANS } from '@/components/options-b/plotlyLook'
import {
  AutoToggle,
  BODY_ROW,
  ChartMessage,
  CONTROL,
  CURRENT_ROW,
  HEAD_ROW,
  PanelHeader,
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
import Plot from '@/lib/Plot2D'
import { serverSentence } from '@/lib/serverSentence'
import {
  formatIndian,
  formatPercent,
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

export default function IVSmile() {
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
  const [ivData, setIvData] = useState<IVSmileDataResponse | null>(null)
  const [isLoading, setIsLoading] = useState(false)
  const [autoRefresh, setAutoRefresh] = useState(false)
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
    setIvData(null)

    let cancelled = false
    const fetchUnderlyings = async () => {
      try {
        const response = await ivSmileApi.getUnderlyings(selectedExchange)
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
    setIvData(null)

    let cancelled = false
    const fetchExpiries = async () => {
      try {
        const response = await ivSmileApi.getExpiries(selectedExchange, selectedUnderlying)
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

  // Fetch IV Smile data
  const fetchIVSmileData = useCallback(async () => {
    if (!selectedExpiry) return
    const requestId = ++requestIdRef.current
    setIsLoading(true)
    try {
      const expiryForAPI = convertExpiryForAPI(selectedExpiry)
      const response = await ivSmileApi.getIVSmileData({
        underlying: selectedUnderlying,
        exchange: selectedExchange,
        expiry_date: expiryForAPI,
      })
      if (requestIdRef.current !== requestId) return
      if (response.status === 'success') {
        setIvData(response)
      } else {
        showToast.error(response.message || 'Failed to fetch IV Smile data')
      }
    } catch (error) {
      if (requestIdRef.current !== requestId) return
      showToast.error(serverSentence(error, 'Failed to fetch IV Smile data'))
    } finally {
      if (requestIdRef.current === requestId) setIsLoading(false)
    }
  }, [selectedUnderlying, selectedExpiry, selectedExchange])

  // biome-ignore lint/correctness/useExhaustiveDependencies: must fire only on selectedExpiry change; including fetchIVSmileData would re-run with mixed exchange/underlying params during an exchange switch and fire a stale IV Smile request
  useEffect(() => {
    if (selectedExpiry) {
      fetchIVSmileData()
    }
    // react-doctor-disable-next-line react-doctor/exhaustive-deps -- fires only on an expiry change; following fetchIVSmileData would refetch mid exchange switch with a mixed exchange and underlying, and its replies are ordered by requestIdRef
  }, [selectedExpiry])

  // Auto-refresh
  useEffect(() => {
    if (autoRefresh && selectedExpiry) {
      intervalRef.current = setInterval(fetchIVSmileData, AUTO_REFRESH_INTERVAL)
    }
    return () => {
      if (intervalRef.current) {
        clearInterval(intervalRef.current)
        intervalRef.current = null
      }
    }
  }, [autoRefresh, fetchIVSmileData, selectedExpiry])

  // Theme colors for Plotly: the app's tokens. Calls in profit and puts in loss,
  // as on the Option Chain; spot a quiet reference, the ATM strike in the accent.
  const themeColors = useMemo(() => {
    const look = plotlyLook(mode, appMode)
    return {
      look,
      text: look.text,
      callIV: look.profit,
      putIV: look.loss,
      spotLine: look.text,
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

  // Build IV Smile chart
  const ivSmilePlot = useMemo(() => {
    if (!ivData?.chain) return { data: [], layout: {} }

    const chain = ivData.chain
    const spotPrice = ivData.spot_price
    const atmStrike = ivData.atm_strike

    // Filter strikes with at least one valid IV
    const validChain = chain.filter((item) => item.ce_iv !== null || item.pe_iv !== null)

    if (validChain.length === 0) return { data: [], layout: {} }

    // Use actual strike values for x-axis (line chart)
    const strikes = validChain.map((item) => item.strike)
    const ceIVs = validChain.map((item) => item.ce_iv)
    const peIVs = validChain.map((item) => item.pe_iv)

    const data: PlotlyTypes.Data[] = [
      {
        x: strikes,
        y: ceIVs,
        type: 'scatter' as const,
        mode: 'lines+markers' as const,
        name: 'Call IV',
        line: { color: themeColors.callIV, width: 2 },
        marker: { size: 4, color: themeColors.callIV },
        hovertemplate: 'Strike: %{x:,}<br>Call IV: %{y:.2f}%<extra></extra>',
        connectgaps: true,
      },
      {
        x: strikes,
        y: peIVs,
        type: 'scatter' as const,
        mode: 'lines+markers' as const,
        name: 'Put IV',
        line: { color: themeColors.putIV, width: 2 },
        marker: { size: 4, color: themeColors.putIV },
        hovertemplate: 'Strike: %{x:,}<br>Put IV: %{y:.2f}%<extra></extra>',
        connectgaps: true,
      },
    ]

    const shapes: Partial<PlotlyTypes.Shape>[] = []
    const annotations: Partial<PlotlyTypes.Annotations>[] = []

    // Spot price vertical line
    if (spotPrice) {
      shapes.push({
        type: 'line' as const,
        x0: spotPrice,
        x1: spotPrice,
        y0: 0,
        y1: 1,
        yref: 'paper' as const,
        line: { color: themeColors.spotLine, width: 1, dash: 'dash' as const },
      })
      annotations.push({
        x: spotPrice,
        y: 1,
        yref: 'paper' as const,
        text: `Spot ${formatIndian(spotPrice, 2)}`,
        showarrow: false,
        font: { color: themeColors.text, size: 11, family: MONO },
        yanchor: 'bottom' as const,
      })
    }

    // ATM marker
    if (atmStrike && atmStrike !== spotPrice) {
      shapes.push({
        type: 'line' as const,
        x0: atmStrike,
        x1: atmStrike,
        y0: 0,
        y1: 1,
        yref: 'paper' as const,
        line: { color: themeColors.atmLine, width: 1, dash: 'dot' as const },
      })
    }

    // The title is drawn in the panel header above the figure. The series key
    // stays Plotly's own legend, so a click still hides a line and a double
    // click shows it alone, and a saved picture still names both lines.
    const layout: Partial<PlotlyTypes.Layout> = {
      ...baseLayout(themeColors.look),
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
      margin: { l: 60, r: 24, t: 28, b: 80 },
      xaxis: {
        ...axisLook(themeColors.look, 'Strike Price'),
        tickformat: ',',
        tickangle: -45,
      },
      yaxis: {
        ...axisLook(themeColors.look, 'Implied Volatility (%)'),
        ticksuffix: '%',
      },
      annotations,
      shapes,
    }

    return { data, layout }
  }, [ivData, themeColors])

  // IV data table - strikes near ATM
  const ivTable = useMemo(() => {
    if (!ivData?.chain || !ivData.atm_strike) return []

    const atm = ivData.atm_strike
    return ivData.chain
      .filter((item) => {
        const distance = Math.abs(item.strike - atm) / atm
        return distance <= 0.05 && (item.ce_iv !== null || item.pe_iv !== null)
      })
      .map((item) => ({
        strike: item.strike,
        ce_iv: item.ce_iv,
        pe_iv: item.pe_iv,
        diff: item.ce_iv !== null && item.pe_iv !== null ? item.pe_iv - item.ce_iv : null,
        isATM: item.strike === atm,
      }))
  }, [ivData])

  const signTone = (value: number) => (value >= 0 ? 'text-info' : 'text-warning')

  return (
    <div data-page-flush className="flex flex-col lg:min-h-[calc(100dvh-4.75rem)]">
      <h1 className="sr-only">IV Smile</h1>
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
        <Button onClick={fetchIVSmileData} disabled={isLoading} className={CONTROL}>
          {isLoading ? 'Loading...' : 'Refresh'}
        </Button>
      </ToolBand>

      {/* Readouts */}
      {ivData && ivData.status === 'success' && (
        <StatStrip
          sentences
          items={[
            { label: 'Spot', value: formatIndian(ivData.spot_price, 2) },
            { label: 'ATM', value: formatStrike(ivData.atm_strike) },
            ...(ivData.atm_iv !== null && ivData.atm_iv !== undefined
              ? [{ label: 'ATM IV', value: formatPercent(ivData.atm_iv, 2) }]
              : []),
            ...(ivData.skew !== null && ivData.skew !== undefined
              ? [
                  {
                    label: 'Skew (25d)',
                    value: `${ivData.skew > 0 ? '+' : ''}${formatPercent(ivData.skew, 2)}`,
                    tone: signTone(ivData.skew),
                  },
                ]
              : []),
          ]}
        />
      )}

      {/* The smile beside the table near ATM from 1024; stacked below */}
      <div
        className={`grid flex-1 grid-cols-1 ${ivTable.length > 0 ? 'lg:grid-cols-[minmax(0,1fr)_368px] xl:grid-cols-[minmax(0,1fr)_400px]' : ''}`}
      >
        {/* Chart */}
        <section className="flex min-h-0 flex-col">
          {ivSmilePlot.data.length > 0 && (
            <PanelHeader
              title={`${selectedUnderlying} ${convertExpiryForAPI(selectedExpiry)} - IV Smile`}
            />
          )}
          <div className="relative h-[400px] md:h-[460px] lg:h-auto lg:min-h-[420px] lg:flex-1">
            {isLoading && !ivData ? (
              <ChartMessage loading className="absolute inset-0">
                Loading IV Smile data...
              </ChartMessage>
            ) : ivSmilePlot.data.length > 0 ? (
              <div className="absolute inset-0">
                <Plot
                  data={ivSmilePlot.data}
                  layout={ivSmilePlot.layout}
                  config={plotConfig}
                  useResizeHandler
                  style={{ width: '100%', height: '100%' }}
                />
              </div>
            ) : (
              <ChartMessage className="absolute inset-0">
                {selectedExpiry
                  ? 'No IV data available'
                  : 'Select an underlying and expiry to view IV Smile'}
              </ChartMessage>
            )}
          </div>
        </section>

        {/* IV Table near ATM */}
        {ivTable.length > 0 && (
          <section
            className={`relative flex min-h-0 flex-col border-t border-line lg:border-t-0 lg:border-l ${RULE}`}
          >
            <PanelHeader title={<h3>IV Near ATM</h3>} />
            <div className="overflow-auto lg:absolute lg:inset-x-0 lg:top-10 lg:bottom-0">
              <table className="w-full text-sm">
                <thead className="sticky top-0 z-10 bg-raised">
                  <tr className={HEAD_ROW}>
                    <th>Strike</th>
                    <th className="text-right">Call IV</th>
                    <th className="text-right">Put IV</th>
                    <th className="text-right">Diff (PE-CE)</th>
                  </tr>
                </thead>
                <tbody>
                  {ivTable.map((row) => (
                    <tr
                      key={row.strike}
                      className={`${BODY_ROW} font-mono last:border-0 ${row.isATM ? `${CURRENT_ROW} font-medium` : ''}`}
                    >
                      <td>
                        {formatStrike(row.strike)}
                        {row.isATM && (
                          <span className="ml-1 font-sans text-xs text-text-3">(ATM)</span>
                        )}
                      </td>
                      <td className="text-right">
                        {row.ce_iv !== null ? formatPercent(row.ce_iv, 2) : '--'}
                      </td>
                      <td className="text-right">
                        {row.pe_iv !== null ? formatPercent(row.pe_iv, 2) : '--'}
                      </td>
                      <td
                        className={`text-right ${
                          row.diff === null
                            ? 'text-text-3'
                            : row.diff > 0
                              ? 'text-info'
                              : row.diff < 0
                                ? 'text-warning'
                                : 'text-text-2'
                        }`}
                      >
                        {row.diff !== null
                          ? `${row.diff > 0 ? '+' : ''}${formatPercent(row.diff, 2)}`
                          : '--'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )}
      </div>
    </div>
  )
}
