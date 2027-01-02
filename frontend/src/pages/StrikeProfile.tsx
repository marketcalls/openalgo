import { Check, ChevronsUpDown, Copy } from 'lucide-react'
import type * as PlotlyTypes from 'plotly.js'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { type StrikeProfileResponse, strikeProfileApi } from '@/api/strike-profile'
import {
  AutoToggle,
  ChartMessage,
  CONTROL,
  INSET,
  RULE,
  ToolBand,
  TRIGGER,
} from '@/components/options-b/ToolParts'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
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
import { PLOT_MONO, type PlotLook, plotAxis, plotFrame, plotLook, withAlpha } from '@/lib/plotLook'
import { serverSentence } from '@/lib/serverSentence'
import {
  cellValue,
  columnTotal,
  expiryHeading,
  expiryPeaks,
  exposureScale,
  formatExposure,
  formatExposureWithUnit,
  type Metric,
  maxMagnitude,
  nearestStrikeIndex,
  type PeakMode,
  RANGES,
  rangeCovered,
  type StrikeRange,
  shadeStrength,
  shortExpiryLabel,
  toApiExpiry,
  visibleStrikeIndexes,
} from '@/lib/strikeProfile'
import {
  formatDateTimeIst,
  formatIndian,
  formatStrike,
  PLOTLY_INDIAN_LOCALE,
} from '@/lib/trading/format'
import { useThemeStore } from '@/stores/themeStore'
import { showToast } from '@/utils/toast'

const AUTO_REFRESH_INTERVAL = 60000
const DEFAULT_EXPIRY_COUNT = 6
const MAX_EXPIRIES = 20
const FETCH_FALLBACK = 'Failed to fetch strike profile'

type View = 'table' | 'chart'
type Scale = 'global' | 'expiry'

const METRIC_LABEL: Record<Metric, string> = { gex: 'GEX', dex: 'DEX' }

/**
 * Positive and negative colours. An exposure is not money, so its sign is
 * info and warning rather than profit and loss, for GEX and DEX alike.
 */
function metricColors(look: PlotLook): { pos: string; neg: string } {
  return { pos: look.info, neg: look.warning }
}

function formatLevel(value: number | null | undefined): string {
  if (value === null || value === undefined) return 'n/a'
  return formatIndian(value, 0)
}

function formatTime(epochSeconds: number | undefined): string {
  if (!epochSeconds) return ''
  return formatDateTimeIst(epochSeconds * 1000)
}

interface SegmentedProps<T extends string | number | null> {
  label: string
  value: T
  options: { value: T; label: string }[]
  onChange: (value: T) => void
}

function Segmented<T extends string | number | null>({
  label,
  value,
  options,
  onChange,
}: SegmentedProps<T>) {
  return (
    <fieldset className="flex items-center gap-1.5">
      <legend className="sr-only">{label}</legend>
      <span className="text-xs text-text-2" aria-hidden="true">
        {label}
      </span>
      <div className="inline-flex gap-0.5">
        {options.map((option) => (
          <button
            key={String(option.value)}
            type="button"
            aria-pressed={option.value === value}
            onClick={() => onChange(option.value)}
            className={`inline-flex h-11 min-w-8 items-center justify-center rounded-sm px-2 text-xs transition-colors md:h-9 xl:h-6 ${
              option.value === value
                ? 'bg-pressed font-medium text-foreground'
                : 'text-text-2 hover:bg-raised hover:text-foreground'
            }`}
          >
            {option.label}
          </button>
        ))}
      </div>
    </fieldset>
  )
}

interface PaneProps {
  data: StrikeProfileResponse
  initialMetric: Metric
  loadedRange: StrikeRange
  onRequestRange: (range: StrikeRange) => void
  look: PlotLook
  isLoading: boolean
}

function ProfilePane({
  data,
  initialMetric,
  loadedRange,
  onRequestRange,
  look,
  isLoading,
}: PaneProps) {
  const [metric, setMetric] = useState<Metric>(initialMetric)
  const [view, setView] = useState<View>('table')
  const [peaks, setPeaks] = useState<PeakMode>('all')
  const [range, setRange] = useState<StrikeRange>(2)
  const [scale, setScale] = useState<Scale>('global')

  // Memoised so a reply without them does not hand every memo below a new
  // empty array on each render.
  const strikes = useMemo(() => data.strikes ?? [], [data.strikes])
  const expiries = useMemo(() => data.expiries ?? [], [data.expiries])
  const spot = data.spot_price ?? 0
  const colors = metricColors(look)
  const label = METRIC_LABEL[metric]

  // A range wider than the loaded window shows every loaded strike until the
  // wider window arrives.
  const shownRange = rangeCovered(range, loadedRange) ? range : loadedRange

  const rows = useMemo(
    () => visibleStrikeIndexes(strikes, spot, shownRange),
    [strikes, spot, shownRange]
  )
  const atmIndex = useMemo(() => nearestStrikeIndex(strikes, spot), [strikes, spot])

  const columns = useMemo(
    () =>
      expiries.map((expiry) => {
        const values = expiry.cells.map((cell) => cellValue(cell, metric))
        const shown = rows.map((i) => values[i])
        return {
          expiry,
          heading: expiryHeading(expiry),
          values,
          peaks: expiryPeaks(values, rows, peaks),
          total: columnTotal(values, rows),
          max: maxMagnitude(shown),
        }
      }),
    [expiries, metric, rows, peaks]
  )

  const globalMax = useMemo(
    () => maxMagnitude(columns.flatMap((c) => rows.map((i) => c.values[i]))),
    [columns, rows]
  )

  const nearest = columns.find((c) => c.expiry.available && c.total !== null)

  const copyTable = useCallback(async () => {
    const header = ['Strike', ...columns.map((c) => `${c.heading.dte} ${c.heading.date}`)]
    const lines = [header.join('\t')]
    for (const i of rows) {
      lines.push(
        [
          String(strikes[i]),
          ...columns.map((c) => (c.values[i] === null ? '' : c.values[i]?.toFixed(2))),
        ].join('\t')
      )
    }
    lines.push(
      [`Net ${label}`, ...columns.map((c) => (c.total === null ? '' : c.total.toFixed(2)))].join(
        '\t'
      )
    )
    try {
      await navigator.clipboard.writeText(lines.join('\n'))
      showToast.success('Table copied')
    } catch {
      showToast.error('Could not copy the table. Your browser blocked clipboard access.')
    }
  }, [columns, rows, strikes, label])

  const chart = useMemo(() => {
    const ys: number[] = []
    const xs: number[] = []
    const hover: [string, string][] = []
    for (const i of rows) {
      let total = 0
      const parts: string[] = []
      for (const c of columns) {
        const v = c.values[i]
        if (v === null || v === undefined) continue
        total += v
        if (v !== 0) parts.push(`${c.heading.dte}: ${formatExposureWithUnit(v)}`)
      }
      ys.push(strikes[i])
      xs.push(total)
      hover.push([formatExposureWithUnit(total), parts.slice(0, 10).join('<br>') || 'No exposure'])
    }
    const scale = exposureScale(maxMagnitude(xs))
    const text = look.text
    const plotData: PlotlyTypes.Data[] = [
      {
        type: 'bar',
        orientation: 'h',
        x: xs.map((value) => value * scale.multiplier),
        y: ys,
        marker: {
          color: xs.map((v) => withAlpha(v >= 0 ? colors.pos : colors.neg, 0.55)),
          line: { color: xs.map((v) => (v >= 0 ? colors.pos : colors.neg)), width: 1 },
        },
        customdata: hover,
        hovertemplate: `Strike %{y:,}<br>Net ${label} %{customdata[0]}<br><br>%{customdata[1]}<extra></extra>`,
      },
    ]
    const shapes: Partial<PlotlyTypes.Shape>[] = [
      {
        type: 'line',
        xref: 'paper',
        x0: 0,
        x1: 1,
        y0: spot,
        y1: spot,
        line: { color: look.ink, width: 1, dash: 'dash' },
      },
    ]
    const annotations: Partial<PlotlyTypes.Annotations>[] = [
      {
        xref: 'paper',
        x: 1,
        y: spot,
        xanchor: 'right',
        yanchor: 'bottom',
        text: `Spot ${formatIndian(spot, 2)}`,
        showarrow: false,
        font: { color: text, size: 11, family: PLOT_MONO },
      },
    ]
    if (data.flip !== null && data.flip !== undefined) {
      shapes.push({
        type: 'line',
        xref: 'paper',
        x0: 0,
        x1: 1,
        y0: data.flip,
        y1: data.flip,
        line: { color: look.ink, width: 1, dash: 'dot' },
      })
      annotations.push({
        xref: 'paper',
        x: 0,
        y: data.flip,
        xanchor: 'left',
        yanchor: 'bottom',
        text: `Flip ${formatLevel(data.flip)}`,
        showarrow: false,
        font: { color: text, size: 11, family: PLOT_MONO },
      })
    }
    const layout: Partial<PlotlyTypes.Layout> = {
      ...plotFrame(look),
      margin: { l: 64, r: 16, t: 16, b: 48 },
      bargap: 0.25,
      showlegend: false,
      xaxis: {
        ...plotAxis(look, `Net ${label} (₹ ${scale.unit}), sum of ${columns.length} expiries`),
        ticksuffix: ` ${scale.unit}`,
      },
      yaxis: { ...plotAxis(look), tickformat: ',' },
      shapes,
      annotations,
    }
    return { plotData, layout, height: Math.max(380, rows.length * 18 + 80) }
  }, [rows, columns, strikes, colors, label, spot, data.flip, look])

  return (
    <section className="flex min-h-0 min-w-0 flex-1 flex-col">
      {/* Two control rows: what is shown, then how the table is drawn */}
      <div className={`flex flex-col gap-1 border-b border-line py-1.5 ${INSET} ${RULE}`}>
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
          <Segmented<Metric>
            label="Exposure"
            value={metric}
            onChange={setMetric}
            options={[
              { value: 'gex', label: 'GEX' },
              { value: 'dex', label: 'DEX' },
            ]}
          />
          <Segmented<View>
            label="View"
            value={view}
            onChange={setView}
            options={[
              { value: 'table', label: 'Table' },
              { value: 'chart', label: 'Chart' },
            ]}
          />
          <div className="md:ml-auto">
            <Segmented<StrikeRange>
              label="Range"
              value={range}
              onChange={(next) => {
                setRange(next)
                onRequestRange(next)
              }}
              options={RANGES.map((r) => ({ value: r, label: r === null ? 'All' : `±${r}%` }))}
            />
          </div>
        </div>
        {view === 'table' && (
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
            <Segmented<PeakMode>
              label="Peaks"
              value={peaks}
              onChange={setPeaks}
              options={[
                { value: 'all', label: 'All' },
                { value: 'max', label: 'Max' },
                { value: 'off', label: 'Off' },
              ]}
            />
            <Segmented<Scale>
              label="Shade"
              value={scale}
              onChange={setScale}
              options={[
                { value: 'global', label: 'Global' },
                { value: 'expiry', label: 'Per expiry' },
              ]}
            />
            <Button
              variant="ghost"
              size="icon"
              className="ml-auto size-11 text-text-2 md:size-9 xl:size-7"
              onClick={copyTable}
              aria-label="Copy table"
              title="Copy table"
            >
              <Copy className="size-3.5" />
            </Button>
          </div>
        )}
      </div>

      {/* Readouts */}
      <div
        className={`flex flex-wrap items-baseline gap-x-4 gap-y-1 border-b border-line py-2 text-xs leading-4 font-medium tracking-[0.06em] text-text-2 uppercase font-stretch-[90%] ${INSET} ${RULE}`}
      >
        <span>
          Net {label}{' '}
          <span
            className="font-mono text-sm tracking-normal normal-case"
            style={{
              color: nearest && (nearest.total ?? 0) < 0 ? colors.neg : colors.pos,
            }}
          >
            {nearest?.total !== null && nearest?.total !== undefined
              ? formatExposureWithUnit(nearest.total)
              : 'n/a'}
          </span>
          {nearest && (
            <span className="font-mono tracking-normal normal-case">
              {' '}
              {shortExpiryLabel(nearest.expiry.expiry)}
            </span>
          )}
        </span>
        <span>
          Flip{' '}
          <span className="font-mono text-sm tracking-normal text-foreground">
            {formatLevel(data.flip)}
          </span>
        </span>
        <span>
          C wall{' '}
          <span className="font-mono text-sm tracking-normal text-foreground">
            {formatLevel(data.call_wall)}
          </span>
        </span>
        <span>
          P wall{' '}
          <span className="font-mono text-sm tracking-normal text-foreground">
            {formatLevel(data.put_wall)}
          </span>
        </span>
      </div>

      {rows.length === 0 ? (
        <ChartMessage className="h-[300px]">No strikes in this range</ChartMessage>
      ) : view === 'chart' ? (
        // From 1280 the pane has the page's height, so the chart keeps its 18 per
        // strike and scrolls inside the pane, as the table does.
        <div className="xl:min-h-0 xl:flex-1 xl:overflow-y-auto">
          <Plot
            data={chart.plotData}
            layout={chart.layout}
            config={{
              ...PLOTLY_INDIAN_LOCALE,
              displaylogo: false,
              responsive: true,
              displayModeBar: false,
            }}
            useResizeHandler
            style={{ width: '100%', height: `${chart.height}px` }}
          />
        </div>
      ) : (
        <div
          className={`max-h-[70vh] overflow-auto xl:max-h-none xl:min-h-0 xl:flex-1 ${isLoading ? 'opacity-70' : ''}`}
        >
          <table className="w-full border-separate border-spacing-0 font-mono text-xs tabular-nums">
            <caption className="sr-only">Net {label} in rupees crore by strike and expiry</caption>
            <thead>
              <tr>
                <th
                  scope="col"
                  className={`sticky top-0 left-0 z-30 border-b border-line bg-raised py-2 pr-1 pl-3 text-left font-sans text-xs font-medium tracking-[0.06em] text-text-3 uppercase font-stretch-[90%] md:pr-2 xl:pl-4 ${RULE}`}
                >
                  Strike
                </th>
                {columns.map((c) => (
                  <th
                    key={c.expiry.expiry}
                    scope="col"
                    className={`sticky top-0 z-20 border-b border-line bg-raised px-1 py-1.5 text-right font-semibold whitespace-nowrap text-foreground md:px-2 ${RULE}`}
                  >
                    <div>{c.heading.dte}</div>
                    <div className="font-normal text-text-2">{c.heading.date}</div>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((i) => {
                const isAtm = i === atmIndex
                // The ATM row: dashed accent rules above and below, and the
                // accent's 2px current rule at its start.
                const rowBorder = isAtm ? 'border-y border-dashed border-brand' : ''
                return (
                  <tr key={strikes[i]}>
                    <th
                      scope="row"
                      className={`sticky left-0 z-10 bg-surface py-1.5 pr-1 pl-3 text-left whitespace-nowrap md:pr-2 xl:pl-4 ${rowBorder} ${
                        isAtm
                          ? 'font-bold text-foreground shadow-[inset_2px_0_0_0_var(--color-brand)]'
                          : 'font-normal text-text-2'
                      }`}
                    >
                      {formatStrike(strikes[i])}
                    </th>
                    {columns.map((c) => {
                      const cell = c.expiry.cells[i]
                      const v = c.values[i]
                      if (!c.expiry.available || v === null || v === undefined) {
                        return (
                          <td
                            key={c.expiry.expiry}
                            className={`px-1 py-1.5 text-right text-text-3 md:px-2 ${rowBorder}`}
                          />
                        )
                      }
                      const color = v >= 0 ? colors.pos : colors.neg
                      const isPeak = c.peaks.has(i)
                      const strength = shadeStrength(v, scale === 'expiry' ? c.max : globalMax)
                      const tip = [
                        `${formatStrike(strikes[i])} ${c.heading.dte} (${c.heading.date})`,
                        `Net ${label}: ${formatExposureWithUnit(v)}`,
                        `Call ${label}: ${formatExposureWithUnit(metric === 'gex' ? (cell?.ce_gex ?? 0) : (cell?.ce_dex ?? 0))}, OI ${formatIndian(cell?.ce_oi ?? 0, 0)}`,
                        `Put ${label}: ${formatExposureWithUnit(metric === 'gex' ? (cell?.pe_gex ?? 0) : (cell?.pe_dex ?? 0))}, OI ${formatIndian(cell?.pe_oi ?? 0, 0)}`,
                        cell?.unpriced ? 'Some open interest could not be priced' : '',
                      ]
                        .filter(Boolean)
                        .join('\n')
                      // A peak is the solid token with on-fill text; every
                      // other cell an alpha step of it, by size.
                      const style = isPeak
                        ? { backgroundColor: color, color: 'var(--on-fill)' }
                        : { backgroundColor: withAlpha(color, 0.04 + 0.6 * strength) }
                      return (
                        <td
                          key={c.expiry.expiry}
                          title={tip}
                          style={style}
                          className={`px-1 py-1.5 text-right whitespace-nowrap md:px-2 ${rowBorder} ${
                            isPeak
                              ? 'relative z-[1] font-semibold'
                              : strength > 0.4
                                ? 'text-foreground'
                                : 'text-text-2'
                          }`}
                        >
                          {cell?.unpriced && v === 0 ? 'n/a' : formatExposure(v)}
                        </td>
                      )
                    })}
                  </tr>
                )
              })}
            </tbody>
            <tfoot>
              <tr>
                <th
                  scope="row"
                  className={`sticky bottom-0 left-0 z-30 border-t border-line bg-raised py-2 pr-1 pl-3 text-left font-sans font-medium whitespace-nowrap text-text-2 md:pr-2 xl:pl-4 ${RULE}`}
                  title="Sum of the strikes shown"
                >
                  Net {label}
                </th>
                {columns.map((c) => (
                  <td
                    key={c.expiry.expiry}
                    className={`sticky bottom-0 z-20 border-t border-line bg-raised px-1 py-2 text-right font-semibold md:px-2 ${RULE}`}
                    style={{
                      color: c.total === null ? undefined : c.total >= 0 ? colors.pos : colors.neg,
                    }}
                  >
                    {c.expiry.available
                      ? c.total === null
                        ? '0'
                        : formatExposure(c.total)
                      : 'n/a'}
                  </td>
                ))}
              </tr>
            </tfoot>
          </table>
        </div>
      )}
    </section>
  )
}

export default function StrikeProfile() {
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
  const [selectedExpiries, setSelectedExpiries] = useState<string[]>([])
  const [expiryOpen, setExpiryOpen] = useState(false)
  const [draftExpiries, setDraftExpiries] = useState<string[]>([])
  const [loadedRange, setLoadedRange] = useState<StrikeRange>(5)
  const [paneCount, setPaneCount] = useState<1 | 2>(2)
  const [data, setData] = useState<StrikeProfileResponse | null>(null)
  const [isLoading, setIsLoading] = useState(false)
  const [autoRefresh, setAutoRefresh] = useState(false)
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
    setSelectedExpiries([])
    setData(null)

    let cancelled = false
    const fetchUnderlyings = async () => {
      try {
        const response = await strikeProfileApi.getUnderlyings(selectedExchange)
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

  // Fetch expiries when underlying changes; the nearest few are selected
  useEffect(() => {
    if (!selectedUnderlying) return
    setExpiries([])
    setSelectedExpiries([])
    setData(null)

    let cancelled = false
    const fetchExpiries = async () => {
      try {
        const response = await strikeProfileApi.getExpiries(selectedExchange, selectedUnderlying)
        if (cancelled) return
        if (response.status === 'success' && response.expiries.length > 0) {
          setExpiries(response.expiries)
          setSelectedExpiries(response.expiries.slice(0, DEFAULT_EXPIRY_COUNT))
        }
      } catch {
        if (cancelled) return
        setExpiries([])
      }
    }
    fetchExpiries()
    return () => {
      cancelled = true
    }
  }, [selectedUnderlying, selectedExchange])

  const fetchProfile = useCallback(async () => {
    if (selectedExpiries.length === 0) return
    const requestId = ++requestIdRef.current
    setIsLoading(true)
    try {
      const response = await strikeProfileApi.getProfileData({
        underlying: selectedUnderlying,
        exchange: selectedExchange,
        expiry_dates: selectedExpiries.map(toApiExpiry),
        range_pct: loadedRange,
      })
      if (requestIdRef.current !== requestId) return
      if (response.status === 'success') {
        setData(response)
      } else {
        showToast.error(response.message || FETCH_FALLBACK)
      }
    } catch (error) {
      if (requestIdRef.current !== requestId) return
      showToast.error(serverSentence(error, FETCH_FALLBACK))
    } finally {
      if (requestIdRef.current === requestId) setIsLoading(false)
    }
  }, [selectedUnderlying, selectedExchange, selectedExpiries, loadedRange])

  const selectionKey = selectedExpiries.join(',')

  // biome-ignore lint/correctness/useExhaustiveDependencies: must fire only when the expiry selection or the loaded range changes; keying on fetchProfile would fire a stale request with mixed exchange/underlying params during an exchange switch
  useEffect(() => {
    if (selectionKey) fetchProfile()
    // react-doctor-disable-next-line react-doctor/exhaustive-deps -- each run calls this render's fetchProfile, which already holds the current underlying and exchange; re-running on its identity would fetch mid-switch with mixed exchange and underlying
  }, [selectionKey, loadedRange])

  useEffect(() => {
    if (!autoRefresh || selectedExpiries.length === 0) return
    const id = setInterval(fetchProfile, AUTO_REFRESH_INTERVAL)
    return () => clearInterval(id)
  }, [autoRefresh, fetchProfile, selectedExpiries.length])

  const requestRange = useCallback((range: StrikeRange) => {
    setLoadedRange((loaded) => (rangeCovered(range, loaded) ? loaded : range))
  }, [])

  const applyExpiries = () => {
    const ordered = expiries.filter((e) => draftExpiries.includes(e))
    setExpiryOpen(false)
    if (ordered.length === 0) return
    if (ordered.join(',') !== selectionKey) setSelectedExpiries(ordered)
  }

  const expiryButtonLabel =
    selectedExpiries.length === 0
      ? 'Expiries'
      : selectedExpiries.length === expiries.length
        ? `All ${expiries.length} expiries`
        : `${selectedExpiries.length} of ${expiries.length} expiries`

  const look = useMemo(() => plotLook(mode, appMode), [mode, appMode])

  return (
    // From 1280 the panes fill the page down to the status strip (the space the frame
    // leaves, --frame-h) and their tables scroll inside
    <div data-page-flush className="flex flex-col xl:h-[calc(100dvh-var(--frame-h))]">
      <h1 className="sr-only">Strike Profile</h1>
      {/* On a phone the controls pair up in DOM order, so the expiry count reads whole */}
      <ToolBand className="grid-cols-2">
        <Select value={selectedExchange} onValueChange={setSelectedExchange}>
          <SelectTrigger className={`w-full font-mono md:w-24 ${TRIGGER}`} aria-label="Exchange">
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

        <Popover
          open={expiryOpen}
          onOpenChange={(open) => {
            if (open) setDraftExpiries(selectedExpiries)
            setExpiryOpen(open)
          }}
        >
          <PopoverTrigger asChild>
            <Button
              variant="outline"
              className={`w-full justify-between border-edge bg-raised px-2.5 font-normal md:w-44 ${CONTROL}`}
              disabled={expiries.length === 0}
            >
              <span className="min-w-0 text-left leading-4 whitespace-normal [overflow-wrap:anywhere]">
                {expiryButtonLabel}
              </span>
              <ChevronsUpDown className="size-4 shrink-0 text-text-3" />
            </Button>
          </PopoverTrigger>
          <PopoverContent className="w-64 p-0" align="start">
            <div
              className={`flex items-center justify-between gap-2 border-b border-line p-2 text-xs ${RULE}`}
            >
              <Button
                variant="ghost"
                size="sm"
                className="h-11 px-2 md:h-7"
                onClick={() => setDraftExpiries(expiries.slice(0, MAX_EXPIRIES))}
              >
                {expiries.length > MAX_EXPIRIES ? `Nearest ${MAX_EXPIRIES}` : 'All'}
              </Button>
              <Button
                variant="ghost"
                size="sm"
                className="h-11 px-2 md:h-7"
                onClick={() => setDraftExpiries(expiries.slice(0, DEFAULT_EXPIRY_COUNT))}
              >
                Nearest {DEFAULT_EXPIRY_COUNT}
              </Button>
              <Button
                variant="ghost"
                size="sm"
                className="h-11 px-2 md:h-7"
                onClick={() => setDraftExpiries(expiries.slice(0, 1))}
              >
                Nearest
              </Button>
            </div>
            <div className="max-h-72 space-y-0.5 overflow-y-auto p-2">
              {expiries.map((e) => {
                const checked = draftExpiries.includes(e)
                const full = !checked && draftExpiries.length >= MAX_EXPIRIES
                const id = `strike-profile-expiry-${e}`
                return (
                  <label
                    key={e}
                    htmlFor={id}
                    className={`flex min-h-11 items-center gap-2 rounded-sm px-1.5 font-mono text-sm md:min-h-8 ${full ? 'opacity-50' : 'cursor-pointer hover:bg-raised'}`}
                  >
                    <Checkbox
                      id={id}
                      checked={checked}
                      disabled={full}
                      onCheckedChange={(value) =>
                        setDraftExpiries((prev) =>
                          value ? [...prev, e] : prev.filter((x) => x !== e)
                        )
                      }
                    />
                    {e}
                  </label>
                )
              })}
            </div>
            <div
              className={`flex items-center justify-between gap-2 border-t border-line p-2 ${RULE}`}
            >
              <span className="text-xs text-text-2">{draftExpiries.length} selected</span>
              <Button
                size="sm"
                className="h-11 md:h-8"
                onClick={applyExpiries}
                disabled={draftExpiries.length === 0}
              >
                Apply
              </Button>
            </div>
          </PopoverContent>
        </Popover>

        <div>
          <Segmented<1 | 2>
            label="Panes"
            value={paneCount}
            onChange={setPaneCount}
            options={[
              { value: 1, label: '1' },
              { value: 2, label: '2' },
            ]}
          />
        </div>

        <AutoToggle
          on={autoRefresh}
          onClick={() => setAutoRefresh(!autoRefresh)}
          className="md:ml-auto"
        />

        <Button onClick={fetchProfile} disabled={isLoading} className={CONTROL}>
          {isLoading ? 'Loading...' : 'Refresh'}
        </Button>
      </ToolBand>

      {/* What was loaded, and what the figures are */}
      <div className={`flex flex-col gap-1 border-b border-line py-2 ${INSET} ${RULE}`}>
        {data?.status === 'success' && (
          <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-text-2">
            <span>
              {data.underlying} spot{' '}
              <span className="font-mono text-sm font-medium text-foreground">
                {formatIndian(data.spot_price, 2)}
              </span>
            </span>
            <span>As of {formatTime(data.as_of)} IST</span>
            <span>
              {(data.expiries ?? []).filter((e) => e.available).length} of{' '}
              {(data.expiries ?? []).length} expiries loaded
            </span>
          </div>
        )}
        <p className="text-xs text-text-3">
          Gamma and delta exposure by strike and expiry, in rupees crore. GEX is per 1% move in the
          underlying; DEX is delta-weighted open interest.
        </p>
      </div>

      {!data ? (
        <ChartMessage loading={isLoading} className="h-[400px]">
          {isLoading
            ? `Loading ${selectedExpiries.length} expiries. Each expiry is one option chain, so this can take a few seconds.`
            : selectedExpiries.length > 0
              ? 'No strike profile loaded'
              : 'Select an underlying and expiries to view the strike profile'}
        </ChartMessage>
      ) : (
        <div
          className={`grid xl:min-h-0 xl:flex-1 ${paneCount === 2 ? 'grid-cols-1 xl:grid-cols-2' : 'xl:flex xl:flex-col'}`}
        >
          <ProfilePane
            data={data}
            initialMetric="gex"
            loadedRange={loadedRange}
            onRequestRange={requestRange}
            look={look}
            isLoading={isLoading}
          />
          {paneCount === 2 && (
            <div
              className={`flex min-h-0 flex-col border-t border-line xl:border-t-0 xl:border-l ${RULE}`}
            >
              <ProfilePane
                data={data}
                initialMetric="dex"
                loadedRange={loadedRange}
                onRequestRange={requestRange}
                look={look}
                isLoading={isLoading}
              />
            </div>
          )}
        </div>
      )}
    </div>
  )
}
