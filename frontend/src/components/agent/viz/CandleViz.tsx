/**
 * A price chart inside one agent answer.
 *
 * The engine is `openalgo-charts` 1.9.2, the one the `/trading` terminal draws
 * with, and it is driven the way the terminal drives it: `createChart` on a
 * host div, one price series taken from the shared `CHART_TYPES` map, a volume
 * histogram on a hidden overlay scale, and the app's own theme tokens through
 * `buildChartTheme`. Nothing here is a second way to drive the library, and
 * nothing here is a copy of a helper the terminal already owns.
 *
 * A chat chart is not the terminal, and four things follow from that.
 *
 * **It is read-only and it is inline.** No trade layer, no drawings, no
 * history paging, no keyboard shortcuts. The composer owns the keyboard on this
 * page, so `shortcuts: false` is not a preference: a chart that claims a chord
 * eats a keystroke the operator meant for their message. The hover zoom rail is
 * off for the same reason a compact card carries no chrome it does not need.
 * Panning, zooming and the crosshair stay, because reading a chart is the point.
 *
 * **It disposes its instance.** A thread grows and never reloads, so every
 * chart in it holds a canvas, a `ResizeObserver` and a frame loop until it is
 * destroyed. The effect creates exactly one instance and its cleanup destroys
 * it, including on the path where the component unmounts while the engine is
 * still being imported.
 *
 * **The engine is imported on demand.** A conversation that never asks for a
 * chart must not pay for the charting bundle, so the core, the theme bridge,
 * the chart-type map and the indicator tier are all dynamic imports inside the
 * effect, exactly as `terminal.ts` loads its own tiers.
 *
 * **A malformed frame renders a sentence, never an exception.** The spec
 * arrives as JSON off the wire, so it is parsed rather than trusted: every
 * field is read defensively, a bar missing a time or a close is dropped, and a
 * spec with nothing drawable renders a plain message. An indicator id this
 * build does not know is skipped rather than thrown, so a newer backend cannot
 * break a chart mid-answer. The imperative work sits inside try/catch because
 * an exception thrown from an effect unmounts the tree above it, which in this
 * component would take the whole conversation down with one bad frame.
 */

import type {
  Bar,
  Chart,
  ChartTheme,
  LogoWatermarkOptions,
  SeriesApi,
  SeriesType,
} from 'openalgo-charts'
import { type ReactNode, useEffect, useMemo, useRef, useState } from 'react'
import { useIsDarkTheme } from '@/hooks/useIsDarkTheme'
import { useCardSnapshots } from '@/lib/agent/cardImage'
import { fmtShownPrice, quoteTick } from '@/lib/trading/format'
import { returnColors, returnStyle, returnTag, returnTone } from '@/lib/trading/returnTone'
import { cn } from '@/lib/utils'
import { useThemeStore } from '@/stores/themeStore'
import { type NearMonth, nearMonthHeading, readNearMonths } from './nearMonth'
import { asNumber, asRecord, asText, parseBars } from './spec'

/** Most overlays one chart draws. The backend caps at six; this is the guard. */
const MAX_OVERLAYS = 8

/** Most notices shown under a chart before the rest are dropped. */
const MAX_NOTICES = 4

/**
 * Widest one bar may draw, in media px.
 *
 * `fitContent` spreads whatever it was given across the full width, so a
 * single candle becomes a block the width of the card and three candles become
 * three of them. Capping the spacing keeps a short range looking like a chart.
 */
const MAX_BAR_SPACING = 24

/** Room left of the first bar, so the date label centred on it is not cut at the card's edge. */
const FIRST_LABEL_ROOM_PX = 28

/** A price on this chart's axis, tag and footer: Indian grouping, the instrument's decimals. */
function chartPrice(spec: CandleChartSpec, price: number, reference: number): string {
  return fmtShownPrice(price, spec.tick ?? quoteTick(spec.exchange), reference || price)
}

// ---------------------------------------------------------------------------
// Reading the frame
// ---------------------------------------------------------------------------
//
// `asRecord`, `asText`, `asNumber` and `parseBars` live in `./spec`: the
// instrument card reads the same four things out of its own payload, and a
// second copy of them here is how the two would drift.

/** One entry of the spec's `indicators` list. */
interface CandleOverlay {
  /** An `openalgo-charts` indicator id, e.g. `ema`. */
  id: string
  /** That indicator's own input keys, e.g. `{ length: 20 }`. */
  inputs: Record<string, unknown>
}

/** The drawable part of a `kind: "candles"` spec, after parsing. */
interface CandleChartSpec {
  bars: Bar[]
  chartType: string
  overlays: CandleOverlay[]
  symbol: string | null
  exchange: string | null
  /** The master contract's tick, when the spec carries one. */
  tick: number | undefined
  interval: string | null
  timezone: string | null
  startDate: string | null
  endDate: string | null
  /** The price the chart's colour compares the last close with. */
  reference: number
  /** Where `reference` came from: the spec's `reference_source`, or `first_bar`. */
  referenceSource: string
  notices: string[]
  nearMonths: NearMonth[]
}

type CandleParse =
  | { ok: true; spec: CandleChartSpec }
  | { ok: false; reason: 'unreadable' | 'empty' }

function parseOverlays(value: unknown): CandleOverlay[] {
  if (!Array.isArray(value)) return []
  const overlays: CandleOverlay[] = []
  for (const entry of value) {
    if (overlays.length >= MAX_OVERLAYS) break
    const row = asRecord(entry)
    const id = row ? asText(row.id) : null
    if (!row || !id) continue
    overlays.push({ id: id.toLowerCase(), inputs: asRecord(row.inputs) ?? {} })
  }
  return overlays
}

function parseNotices(value: unknown): string[] {
  if (!Array.isArray(value)) return []
  const notices: string[] = []
  for (const entry of value) {
    if (notices.length >= MAX_NOTICES) break
    const text = asText(entry)
    if (text) notices.push(text)
  }
  return notices
}

/**
 * Read a `kind: "candles"` spec.
 *
 * Args:
 *   value: The frame's `spec`, exactly as it came off the wire.
 *
 * Returns:
 *   The drawable spec, or why there is nothing to draw: `empty` when the tool
 *   answered with no candles, `unreadable` when the shape is not one this
 *   renderer knows.
 */
function parseCandleSpec(value: unknown): CandleParse {
  const root = asRecord(value)
  if (!root) return { ok: false, reason: 'unreadable' }
  const bars = parseBars(root.bars)
  if (bars.length === 0) {
    // An empty list is the tool saying the range held nothing. A list that had
    // entries and yielded no bar is a shape this renderer does not know, and
    // saying "no candles came back" about it would be wrong.
    const empty = Array.isArray(root.bars) && root.bars.length === 0
    return { ok: false, reason: empty ? 'empty' : 'unreadable' }
  }
  const given = asNumber(root.reference_close)
  const reference = given !== null && given > 0 ? given : bars[0].close
  const tick = asNumber(root.tick_size)
  return {
    ok: true,
    spec: {
      bars,
      chartType: (asText(root.chart_type) ?? 'candlestick').toLowerCase(),
      overlays: parseOverlays(root.indicators),
      symbol: asText(root.symbol),
      exchange: asText(root.exchange),
      tick: tick !== null && tick > 0 ? tick : undefined,
      interval: asText(root.interval),
      timezone: asText(root.timezone),
      startDate: asText(root.start_date),
      endDate: asText(root.end_date),
      reference,
      nearMonths: readNearMonths(root.resolved),
      referenceSource:
        given !== null && given > 0 ? (asText(root.reference_source) ?? '') : 'first_bar',
      notices: parseNotices(root.notices),
    },
  }
}

// ---------------------------------------------------------------------------
// Labels
// ---------------------------------------------------------------------------

function overlayLabel(overlay: CandleOverlay): string {
  const values = Object.values(overlay.inputs)
    .filter(
      (input): input is number | string => typeof input === 'number' || typeof input === 'string'
    )
    .map((input) => String(input))
  return values.length ? `${overlay.id}(${values.join(', ')})` : overlay.id
}

function changeLabel(percent: number): string {
  const sign = percent > 0 ? '+' : ''
  return `${sign}${percent.toFixed(2)}%`
}

/** How the chart is coloured, in the footer's words: by return for a line, bar by bar otherwise. */
function colourLabel(spec: CandleChartSpec, series: string): string {
  if (!returnStyle(series, 'up', spec.reference, false)) return 'Coloured bar by bar'
  const price = chartPrice(spec, spec.reference, spec.reference)
  return spec.referenceSource === 'previous_close'
    ? `Coloured against the previous close ${price}`
    : `Coloured against the first close ${price}`
}

/** The screen-reader description of the whole figure. */
function chartLabel(spec: CandleChartSpec | null, title?: string, source?: string): string {
  const fallback = asText(title) ?? 'Price chart'
  if (!spec) return fallback
  const named = [spec.symbol, spec.exchange, spec.interval].filter(
    (part): part is string => part !== null
  )
  const head = named.length ? named.join(' ') : fallback
  const range = spec.startDate && spec.endDate ? ` from ${spec.startDate} to ${spec.endDate}` : ''
  const provenance = asText(source) ? `, data from ${asText(source)}` : ''
  return `${head} ${spec.chartType} chart, ${spec.bars.length} bars${range}${provenance}`
}

// ---------------------------------------------------------------------------
// The component
// ---------------------------------------------------------------------------

export interface CandleVizProps {
  /**
   * The `spec` object of a `kind: "candles"` viz frame, unvalidated. It is read
   * defensively here, so an incomplete or malformed one renders a message
   * rather than throwing.
   *
   * Pass the frame's own object. Its identity is what decides whether the chart
   * is rebuilt, so a fresh object literal on every render of the thread would
   * tear the chart down and build it again on every streamed token.
   */
  spec: unknown
  /**
   * The frame's `title`, e.g. `RELIANCE NSE D`. Used only when the spec names
   * no symbol; the header is otherwise built from the spec itself, so this
   * component needs no chrome wrapped around it.
   */
  title?: string
  /** The frame's `source`, e.g. `history_service`. Reported to screen readers. */
  source?: string
  /**
   * How much of the card this draws.
   *
   * `figure`, the default, is the standalone block a `candles` frame renders
   * as: its own border, a caption naming the instrument, and a footer counting
   * the bars. `inline` is the same chart with all of that removed and a
   * shorter height, for a host that has already said what the instrument is.
   * The instrument card is that host, and this prop is why it drives no second
   * copy of the engine: the chart, its disposal, its theme and its handling of
   * a malformed payload are this component's, once.
   */
  variant?: 'figure' | 'inline'
  /** Extra classes on the figure, for a host that needs to adjust its margins. */
  className?: string
  /**
   * The live price, for a chart whose host takes ticks. It decides the colour
   * in place of the last bar's close, and a change recolours the series
   * without rebuilding the chart.
   */
  last?: number | null
}

/**
 * Draw one price chart from a viz frame.
 *
 * Args:
 *   spec: The frame's `spec`.
 *   title: The frame's `title`.
 *   source: The frame's `source`.
 *   variant: `figure` for the standalone block, `inline` for a chart inside a
 *     host that supplies its own header.
 *   className: Extra classes on the figure.
 */
function brandMark(inline: boolean, isDark: boolean): LogoWatermarkOptions {
  // The brand mark, through the engine's own branding rather than as a
  // primitive added on top of it. The engine draws one by default, so a
  // host that adds its own gets two marks stacked in the corner. This
  // configures the one that is already there.
  //
  // The glyph, not the app icon: that asset is a full-bleed plate whose
  // mark fills under half of it, so scaling it up scales the padding too.
  // Sized proportionally to the card, because a mark sized for a full
  // screen would sit on the candles rather than under them.
  return {
    src: '/images/openalgo-glyph.svg',
    position: 'bottom-left',
    height: inline ? 15 : 22,
    padding: 3,
    margin: 8,
    opacity: 0.8,
    // Mark alone at rest; the wording unrolls to its right on hover, so
    // it names itself when looked at without occupying the corner always.
    label: 'OpenAlgo Charts',
    labelColor: isDark ? '#e4e8f4' : '#3c4354',
    href: 'https://openalgo.in',
  }
}

interface PricePaint {
  chart: Chart
  series: SeriesApi
  type: string
  theme: ChartTheme
}

/**
 * The chart's tone against its reference, and the recolouring when a live
 * price crosses it: the series and its last-price tag change in place.
 */
function useReturnColour(
  chartSpec: CandleChartSpec | null,
  last: number | null | undefined,
  isDark: boolean
) {
  const lastClose =
    typeof last === 'number' && Number.isFinite(last) && last > 0
      ? last
      : (chartSpec?.bars[chartSpec.bars.length - 1].close ?? null)
  const tone = chartSpec && lastClose !== null ? returnTone(lastClose, chartSpec.reference) : 'up'
  const toneRef = useRef(tone)
  const priceRef = useRef<PricePaint | null>(null)

  // The chart is built after its imports resolve; it starts in the latest tone.
  useEffect(() => {
    toneRef.current = tone
    const price = priceRef.current
    if (!price || !chartSpec) return
    const style = returnStyle(price.type, tone, chartSpec.reference, isDark)
    const tag = returnTag(price.type, tone, isDark)
    if (style) price.series.applyOptions(style)
    if (tag) price.chart.setTheme({ ...price.theme, ...tag })
  }, [tone, chartSpec, isDark])

  const changePercent =
    chartSpec && lastClose !== null
      ? ((lastClose - chartSpec.reference) / chartSpec.reference) * 100
      : null
  return { tone, toneRef, priceRef, changePercent }
}

export function CandleViz({
  spec,
  title,
  source,
  variant = 'figure',
  className,
  last,
}: CandleVizProps) {
  const inline = variant === 'inline'
  const mode = useThemeStore((state) => state.mode)
  const appMode = useThemeStore((state) => state.appMode)
  const isDark = useIsDarkTheme()
  const hostRef = useRef<HTMLDivElement | null>(null)
  const [failed, setFailed] = useState(false)
  const snapshots = useCardSnapshots()

  const parsed = useMemo(() => parseCandleSpec(spec), [spec])
  const chartSpec = parsed.ok ? parsed.spec : null
  const label = useMemo(() => chartLabel(chartSpec, title, source), [chartSpec, title, source])
  const { toneRef, priceRef, changePercent, tone } = useReturnColour(chartSpec, last, isDark)

  useEffect(() => {
    const host = hostRef.current
    if (!chartSpec || !host) return

    let instance: Chart | null = null
    let disposed = false
    const release = snapshots?.register(
      host,
      async () => instance?.takeScreenshot().toDataURL('image/png') ?? null
    )

    const build = async () => {
      // Every one of these is dynamic so a chat with no chart never loads the
      // charting engine. `chartTheme` and `chartTypes` both import the library
      // themselves, so importing either statically would pull it in anyway.
      // `chartTypes` also registers the transforms its chart types name.
      const [core, theme, types] = await Promise.all([
        import('openalgo-charts'),
        import('@/lib/trading/chartTheme'),
        import('@/lib/trading/chartTypes'),
      ])
      if (disposed) return

      // The library throws on a zone it does not recognise, and the frame's is
      // whatever the backend put there.
      const zone = chartSpec.timezone
      const timezone = zone && core.isValidTimezone(zone) ? zone : undefined

      const definition = types.CHART_TYPES[chartSpec.chartType] ?? types.CHART_TYPES.candlestick
      const chartTheme = theme.buildChartTheme(mode, appMode)
      const tag = returnTag(definition.series, toneRef.current, isDark)

      const created = core.createChart(host, {
        theme: tag ? { ...chartTheme, ...tag } : chartTheme,
        priceAxisWidth: 72,
        priceFormatter: (value: number) => chartPrice(chartSpec, value, chartSpec.reference),
        ariaLabel: label,
        // See the module docstring: the composer owns the keyboard, and a
        // compact card carries no hover rail.
        shortcuts: false,
        timeNavigator: false,
        ...(timezone ? { timezone } : {}),
        branding: brandMark(inline, isDark),
      })
      instance = created
      // The component can unmount inside the awaits above, in which case the
      // cleanup has already run and this instance is the one nobody would
      // destroy.
      if (disposed) {
        created.destroy()
        instance = null
        return
      }

      // Only Heikin Ashi is reachable from the backend's list and it ignores
      // the box size, but the movement-driven types share one signature, so
      // one is computed rather than the map being read a second way. The chart
      // applies it to the bars it is fed, as `/trading` does.
      const transform = definition.transform?.(boxSize(chartSpec.bars))

      const style =
        returnStyle(definition.series, toneRef.current, chartSpec.reference, isDark) ?? {}
      const price = created.addSeries(definition.series as SeriesType, {
        style,
        ...(transform ? { transform } : {}),
      })
      price.setData(chartSpec.bars)
      priceRef.current = {
        chart: created,
        series: price,
        type: definition.series,
        theme: chartTheme,
      }
      // What the chart draws: the transform's elements, or the bars as given.
      // Under a transform the volume is the raw bars' summed onto the element
      // they formed, as on `/trading`: a brick carries no volume of its own
      // and a Kagi line keeps its thickness there.
      const elements = created.primaryBars()
      const bars = transform
        ? types
            .volumeUnderElements(elements, chartSpec.bars)
            .map((under, i) => ({ ...elements[i], volume: under.close }))
        : elements

      // Volume rides an overlay scale inside the price pane, as it does on
      // `/trading`: it autoscales on its own and draws no second axis, so the
      // card keeps one price ladder. Bars with no traded volume draw none.
      addVolume(created, bars, theme.volumeColor(mode, appMode))

      // The frame is a finished range rather than a live feed, so the whole of
      // it is the view. A flat range (one bar, or a high that equals its low)
      // is the engine's problem and it widens it to something drawable.
      created.fitContent()
      if (created.timeScale.barSpacing > MAX_BAR_SPACING) {
        created.timeScale.setBarSpacing(MAX_BAR_SPACING)
      } else {
        const fitted = created.timeScale.getVisibleLogicalRange()
        created.setVisibleLogicalRange({
          from: fitted.from - FIRST_LABEL_ROOM_PX / created.timeScale.barSpacing,
          to: fitted.to,
        })
      }

      if (chartSpec.overlays.length === 0) return
      await import('openalgo-charts/indicators')
      if (disposed || instance !== created) return
      for (const overlay of chartSpec.overlays) {
        try {
          created.addIndicator(overlay.id, overlay.inputs)
        } catch {
          // The backend validates an indicator's shape, not its id against
          // this build's registry. Skipping an id this client does not know is
          // what stops a newer backend breaking the chart it asked for.
        }
      }
    }

    build().catch((error) => {
      // An exception out of an effect unmounts the tree above it, so it is
      // caught here and shown as a sentence in the card instead.
      console.error('[agent viz] candles', error)
      try {
        instance?.destroy()
      } catch {
        /* already gone */
      }
      instance = null
      if (!disposed) setFailed(true)
    })

    return () => {
      disposed = true
      priceRef.current = null
      release?.()
      try {
        instance?.destroy()
      } catch {
        /* already gone */
      }
      instance = null
      // `destroy` releases the engine's own listeners; clearing the host is
      // what guarantees a rebuild (a theme switch) starts on an empty div
      // rather than stacking a second canvas on the first.
      host.innerHTML = ''
    }
  }, [chartSpec, label, mode, appMode, isDark, inline, snapshots, toneRef, priceRef])

  const heading = chartSpec?.symbol
    ? nearMonthHeading(chartSpec.nearMonths, chartSpec.symbol, chartSpec.exchange)
    : (asText(title) ?? 'Price chart')
  const overlayText = chartSpec?.overlays.map(overlayLabel).join(', ') ?? ''

  let body: ReactNode
  if (!parsed.ok) {
    body = (
      <p
        className={cn(
          'text-center text-[12px] text-muted-foreground',
          inline ? 'px-3 py-6' : 'px-3 py-8'
        )}
      >
        {parsed.reason === 'empty'
          ? 'No candles came back for this range, so there is nothing to draw.'
          : 'This chart could not be drawn: the price data did not arrive in a shape this page can read.'}
      </p>
    )
  } else if (failed) {
    body = (
      <p
        className={cn(
          'text-center text-[12px] text-muted-foreground',
          inline ? 'px-3 py-6' : 'px-3 py-8'
        )}
      >
        This chart could not be drawn. The answer above still stands.
      </p>
    )
  } else {
    // A definite height, because the engine measures its host. Compact enough
    // that several charts read as one thread rather than one page each.
    body = (
      <div
        ref={hostRef}
        className={cn('w-full', inline ? 'h-[150px] sm:h-[180px]' : 'h-[280px] sm:h-[340px]')}
      />
    )
  }

  // The host has already named the instrument and framed the block, so an
  // inline chart is the drawing and nothing else.
  if (inline) {
    return <div className={cn('min-w-0', className)}>{body}</div>
  }

  return (
    <figure
      className={cn(
        'my-3 min-w-0 overflow-hidden rounded-lg border border-border bg-card',
        className
      )}
      aria-label={label}
    >
      <figcaption className="flex items-center gap-2 border-b border-border bg-muted/50 px-3 py-1.5">
        <span
          className="min-w-0 truncate font-mono text-[11px] font-medium text-foreground"
          title={heading}
        >
          {heading}
        </span>
        {chartSpec?.exchange && (
          <span className="text-[11px] text-muted-foreground">{chartSpec.exchange}</span>
        )}
        {chartSpec?.interval && (
          <span className="text-[11px] text-muted-foreground">{chartSpec.interval}</span>
        )}
        {changePercent !== null && (
          <span
            className="ml-auto shrink-0 font-mono text-[11px] font-medium"
            style={{ color: returnColors(isDark)[tone] }}
            data-tone={tone}
          >
            {changeLabel(changePercent)}
          </span>
        )}
      </figcaption>

      {body}

      {chartSpec && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 border-t border-border px-3 py-1.5 text-[11px] text-muted-foreground">
          <span>
            {chartSpec.bars.length} {chartSpec.bars.length === 1 ? 'bar' : 'bars'}
          </span>
          {chartSpec.startDate && chartSpec.endDate && (
            <span>
              {chartSpec.startDate} to {chartSpec.endDate}
            </span>
          )}
          {overlayText && <span className="truncate">{overlayText}</span>}
          <span>{colourLabel(chartSpec, chartSpec.chartType)}</span>
        </div>
      )}

      {chartSpec?.notices.map((notice) => (
        <p
          key={notice}
          className="border-t border-border px-3 py-1.5 text-[11px] text-muted-foreground"
        >
          {notice}
        </p>
      ))}
    </figure>
  )
}

/**
 * A box size for the movement-driven chart types.
 *
 * Only Heikin Ashi can reach this from the agent's own vocabulary and it
 * ignores the value, so this is the safety net for a type added later: 0.15
 * percent of the last close, which is what the terminal's own box size works
 * out to before it snaps the result to the instrument's tick.
 */
function addVolume(chart: Chart, bars: readonly Bar[], color: string): void {
  if (!bars.some((bar) => typeof bar.volume === 'number' && bar.volume > 0)) return
  const volume = chart.addSeries('histogram', {
    paneIndex: 0,
    priceScaleId: '',
    style: { color },
    priceFormat: { type: 'volume' },
  })
  volume.setData(
    bars.map((bar) => ({
      time: bar.time,
      open: 0,
      high: bar.volume ?? 0,
      low: 0,
      close: bar.volume ?? 0,
    }))
  )
  volume.priceScale().setOptions({ marginTop: 0.82, marginBottom: 0 })
}

function boxSize(bars: readonly Bar[]): number {
  const last = bars.length ? bars[bars.length - 1].close : 0
  return Math.max(Math.abs(last) * 0.0015, 0.01)
}
