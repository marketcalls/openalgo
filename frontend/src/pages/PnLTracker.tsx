/**
 * The intraday P&L tracker: the day's MTM curve with its drawdown beneath it,
 * the four summary cards above, and a screenshot of the lot.
 *
 * Drawn by openalgo-charts, the engine /trading uses, driven the way the other
 * read-only charts drive it (`BacktestChart`, `CandleViz`): `createChart` on a
 * host div, the app's theme tokens through `buildChartTheme`, and a theme
 * change applied with `setTheme` rather than by rebuilding the chart.
 *
 * Times arrive from the backend as real UTC milliseconds. They become real UTC
 * seconds here and nothing more: the engine labels them in IST itself, which
 * is its default zone.
 */

// Use html2canvas-pro which has native oklch color support
import html2canvas from 'html2canvas-pro'
import { Camera, RefreshCw } from 'lucide-react'
import {
  type Chart,
  createChart,
  type PriceLine,
  type SeriesApi,
  type SeriesStyle,
  withAlpha,
} from 'openalgo-charts'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { fetchCSRFToken } from '@/api/client'
import { BookBand, StatCell, StatStrip } from '@/components/books-a/BookParts'
import { MISSING, RULE, signTone } from '@/components/books-a/bookStyles'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/page-loader'
import { buildChartTheme } from '@/lib/trading/chartTheme'
import { cn, makeFormatCurrency } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'
import { type AppMode, type ThemeMode, useThemeStore } from '@/stores/themeStore'
import { showToast } from '@/utils/toast'

// PnL and drawdown are plotted in separate panes rather than sharing one price
// scale. Drawdown is always <= 0 and usually an order of magnitude smaller than
// MTM, so overlaying the two flattened both. Split 3:1 in favour of the PnL
// curve, which is the one being read closely.
const PNL_PANE_WEIGHT = 3
const DRAWDOWN_PANE_WEIGHT = 1

// Drawdown keeps the amber of the Max Drawdown card above the chart, so the
// card points at the series it summarises. The theme has no token for it: its
// colours that carry a meaning are profit and loss, and those are what the MTM
// curve wears. Tailwind's yellow-500, as hex because the canvas cannot parse
// the oklch the card's class resolves to.
const COLOR_DRAWDOWN = '#eab308'

/**
 * The chart's palette and the MTM curve's colours for the current theme.
 *
 * The MTM curve is split at break-even in the theme's profit and loss colours,
 * so the colour itself says whether the day is green or red and the crossing
 * is obvious. Its value tag says where the day stands, green at or above zero
 * and red below, not which way the last minute moved; the engine colours that
 * tag from the theme's last-price pair, so the pair is set to the one colour.
 */
function chartLook(mode: ThemeMode, appMode: AppMode, lastPnl: number | null) {
  const base = buildChartTheme(mode, appMode)
  const standing = lastPnl !== null && lastPnl < 0 ? base.downColor : base.upColor
  const pnl: SeriesStyle = {
    baseValue: 0,
    topColor: base.upColor,
    bottomColor: base.downColor,
    areaTopColor: withAlpha(base.upColor, 0.28),
    areaBottomColor: withAlpha(base.downColor, 0.28),
    lineWidth: 2,
  }
  return { theme: { ...base, lastPriceUp: standing, lastPriceDown: standing }, pnl }
}

// Drawdown is also baselined at zero so the fill hangs from break-even down to
// the curve, which reads as depth rather than as a line floating in the middle
// of the pane. It is never positive, so the top half is defined but unused.
//
// Its own value tag is off: the engine colours a series' tag from the theme's
// last-price pair, which here means the MTM curve's green or red, and a green
// tag on the drawdown would read as a profit. The current drawdown is marked
// instead by an amber price line, `DRAWDOWN_LINE_ID`, kept at the last value.
const DRAWDOWN_STYLE: SeriesStyle = {
  baseValue: 0,
  topColor: COLOR_DRAWDOWN,
  bottomColor: COLOR_DRAWDOWN,
  areaTopColor: withAlpha(COLOR_DRAWDOWN, 0),
  areaBottomColor: withAlpha(COLOR_DRAWDOWN, 0.3),
  lineWidth: 2,
  lastValueVisible: false,
  priceLineVisible: false,
}
const DRAWDOWN_LINE_ID = 'pnl-drawdown-now'

interface PnLDataPoint {
  time: number
  value: number
}

interface PnLData {
  current_mtm: number
  max_mtm: number
  max_mtm_time: string
  min_mtm: number
  min_mtm_time: string
  max_drawdown: number
  pnl_series: PnLDataPoint[]
  drawdown_series: PnLDataPoint[]
}

export default function PnLTracker() {
  const mode = useThemeStore((state) => state.mode)
  const appMode = useThemeStore((state) => state.appMode)
  const { user } = useAuthStore()
  const formatCurrency = useMemo(() => makeFormatCurrency(user?.broker), [user?.broker])

  // State
  const [isLoading, setIsLoading] = useState(false)
  const [isCapturing, setIsCapturing] = useState(false)
  // Whether the day's first load has ended: the figures read -- until then.
  const [firstLoad, setFirstLoad] = useState<'waiting' | 'running' | 'done'>('waiting')
  const [metrics, setMetrics] = useState({
    currentMtm: 0,
    maxMtm: 0,
    maxMtmTime: '--:--',
    minMtm: 0,
    minMtmTime: '--:--',
    maxDrawdown: 0,
  })

  // Refs
  const chartContainerRef = useRef<HTMLDivElement>(null)
  const screenshotContainerRef = useRef<HTMLDivElement>(null)
  const chartRef = useRef<Chart | null>(null)
  const pnlSeriesRef = useRef<SeriesApi | null>(null)
  const drawdownSeriesRef = useRef<SeriesApi | null>(null)
  // The last MTM drawn, which decides the colour of its value tag.
  const lastPnlRef = useRef<number | null>(null)
  // The amber mark at the current drawdown, made with the first data.
  const drawdownLineRef = useRef<PriceLine | null>(null)
  // Stable ref for formatCurrency: always holds the latest function without
  // being a useCallback/useEffect dependency. The chart price formatter reads
  // from this ref so it always uses the current broker format, while the chart
  // is built once and never rebuilt for a change of broker.
  const formatCurrencyRef = useRef(formatCurrency)
  useEffect(() => {
    formatCurrencyRef.current = formatCurrency
  }, [formatCurrency])

  // Apply the current theme, and the MTM curve's colours, to the live chart.
  // Reads the store rather than taking the theme as an argument, so the data
  // loader can call it without depending on the theme and refetching on a
  // theme switch.
  const applyLook = useCallback(() => {
    const chart = chartRef.current
    const pnlSeries = pnlSeriesRef.current
    if (!chart || !pnlSeries) return
    const { mode: m, appMode: a } = useThemeStore.getState()
    const look = chartLook(m, a, lastPnlRef.current)
    chart.setTheme(look.theme)
    pnlSeries.applyOptions(look.pnl)
  }, [])

  // Built once. The engine tracks its container's size itself, so there is no
  // resize listener, and a theme change is the effect below: the theme is read
  // here for the first paint only.
  // biome-ignore lint/correctness/useExhaustiveDependencies: theme excluded; handled by the re-theme effect
  useEffect(() => {
    const container = chartContainerRef.current
    if (!container) return

    const look = chartLook(mode, appMode, lastPnlRef.current)
    const chart = createChart(container, {
      theme: look.theme,
      ariaLabel: 'Intraday PnL curve and drawdown',
      // A read-only report: the keyboard belongs to the page, and the hover
      // zoom rail is chrome this chart does not need.
      shortcuts: false,
      timeNavigator: false,
    })
    const money = (price: number) => formatCurrencyRef.current(price)

    // PnL in the upper pane, split at break-even.
    const pnlSeries = chart.addSeries('baseline', {
      paneIndex: 0,
      priceScaleId: 'right',
      style: look.pnl,
      priceFormat: { type: 'custom', formatter: money },
    })
    pnlSeries.priceScale().setOptions({ marginTop: 0.1, marginBottom: 0.1 })

    // Drawdown in its own pane, under the curve it measures.
    const drawdownSeries = chart.addSeries('baseline', {
      paneIndex: 1,
      priceScaleId: 'right',
      style: DRAWDOWN_STYLE,
      priceFormat: { type: 'custom', formatter: money },
    })
    drawdownSeries.priceScale().setOptions({ marginTop: 0.1, marginBottom: 0.1 })

    // Adding the series creates the second pane; size them 3:1 now that it exists.
    chart.setPaneWeight(0, PNL_PANE_WEIGHT)
    chart.setPaneWeight(1, DRAWDOWN_PANE_WEIGHT)

    chartRef.current = chart
    pnlSeriesRef.current = pnlSeries
    drawdownSeriesRef.current = drawdownSeries

    return () => {
      chart.destroy()
      // `destroy` releases the engine's listeners; clearing the host is what
      // guarantees a remount starts on an empty div rather than stacking a
      // second canvas on the first.
      container.innerHTML = ''
      chartRef.current = null
      pnlSeriesRef.current = null
      drawdownSeriesRef.current = null
      drawdownLineRef.current = null
    }
    // react-doctor-disable-next-line react-doctor/exhaustive-deps -- the theme only seeds the first colours; the re-theme effect below applies mode and appMode in place, so rebuilding the chart for them would drop its data
  }, [])

  // Re-theme the chart in place. No rebuild and no refetch: the data is the
  // same whichever theme it is drawn in.
  // biome-ignore lint/correctness/useExhaustiveDependencies: applyLook reads the theme from the store; mode and appMode are the trigger
  useEffect(() => {
    applyLook()
  }, [mode, appMode, applyLook])

  // Load PnL data
  const loadPnLData = useCallback(async () => {
    setIsLoading(true)
    try {
      const csrfToken = await fetchCSRFToken()

      const response = await fetch('/pnltracker/api/pnl', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': csrfToken,
        },
        credentials: 'include',
      })

      if (!response.ok) throw new Error('Failed to fetch PnL data')

      const result = await response.json()

      if (result.status === 'success') {
        const data: PnLData = result.data

        // Update metrics
        setMetrics({
          currentMtm: data.current_mtm,
          maxMtm: data.max_mtm,
          maxMtmTime: data.max_mtm_time || '--:--',
          minMtm: data.min_mtm,
          minMtmTime: data.min_mtm_time || '--:--',
          maxDrawdown: data.max_drawdown,
        })

        // Update chart. Milliseconds to seconds, still real UTC: see the
        // module docstring.
        if (pnlSeriesRef.current && data.pnl_series && Array.isArray(data.pnl_series)) {
          const pnlData = data.pnl_series
            .map((point) => ({ time: Math.floor(point.time / 1000), value: point.value }))
            .sort((a, b) => a.time - b.time)

          if (pnlData.length > 0) {
            pnlSeriesRef.current.setData(pnlData)
            lastPnlRef.current = pnlData[pnlData.length - 1].value
            // The value tag follows where the day now stands.
            applyLook()
          }
        }

        if (
          drawdownSeriesRef.current &&
          data.drawdown_series &&
          Array.isArray(data.drawdown_series)
        ) {
          const drawdownData = data.drawdown_series
            .map((point) => ({ time: Math.floor(point.time / 1000), value: point.value }))
            .sort((a, b) => a.time - b.time)

          if (drawdownData.length > 0) {
            drawdownSeriesRef.current.setData(drawdownData)
            // The current drawdown, marked in amber on its own axis.
            const now = drawdownData[drawdownData.length - 1].value
            const label = formatCurrencyRef.current(now)
            if (drawdownLineRef.current) {
              drawdownLineRef.current.setOptions({ price: now, label })
            } else if (chartRef.current) {
              drawdownLineRef.current = chartRef.current.addPriceLine(
                {
                  id: DRAWDOWN_LINE_ID,
                  price: now,
                  color: COLOR_DRAWDOWN,
                  lineWidth: 1,
                  dashed: true,
                  label,
                },
                1
              )
            }
          }
        }

        if (chartRef.current) {
          chartRef.current.fitContent()
        }
      } else {
        showToast.error(result.message || 'Failed to load PnL data', 'positions')
      }
    } catch (_error) {
      showToast.error('Failed to load PnL data. Please try again.', 'positions')
    } finally {
      setIsLoading(false)
    }
  }, [applyLook])

  // Take screenshot - html2canvas-pro supports oklch colors natively
  const takeScreenshot = async () => {
    if (!screenshotContainerRef.current) return

    setIsCapturing(true)

    // html2canvas-pro clones every canvas on the page and reads each one back
    // with getImageData, but builds those contexts without willReadFrequently,
    // so Chrome logs a performance warning per canvas on every capture. Opt the
    // clones in for the duration of the capture only.
    //
    // The isConnected guard is what makes this safe: html2canvas' clones are
    // detached when it asks for their context, while the live chart canvases are
    // in the document. Without the guard we would also flag the chart's own
    // context, which pins it to software rendering for the rest of the session.
    const originalGetContext = HTMLCanvasElement.prototype.getContext
    HTMLCanvasElement.prototype.getContext = function patchedGetContext(
      this: HTMLCanvasElement,
      contextId: string,
      options?: unknown
    ) {
      if (contextId === '2d' && !this.isConnected) {
        return originalGetContext.call(this, contextId, {
          ...(options as CanvasRenderingContext2DSettings),
          willReadFrequently: true,
        })
      }
      return originalGetContext.call(this, contextId, options as never)
    } as typeof HTMLCanvasElement.prototype.getContext

    try {
      // Match the page's own background instead of a hardcoded slate, so the
      // exported PNG does not sit on a colour the app never shows. Reading the
      // computed style also keeps it correct for any future theme.
      const pageBackground =
        getComputedStyle(document.body).backgroundColor || (mode === 'dark' ? '#1f2937' : '#ffffff')

      // The chart goes into the image as the engine's own export of itself,
      // not as html2canvas' copy of its canvases. html2canvas copies a canvas
      // by reading its pixels back, and the chart's canvases live for the whole
      // visit, so from the second capture on Chrome flags every one of them
      // for repeated readback. The engine's export is one fresh canvas per
      // capture, with the axes and the corner mark already in it.
      const chartHost = chartContainerRef.current
      const chartImage = chartRef.current?.takeScreenshot().toDataURL('image/png') ?? null

      const canvas = await html2canvas(screenshotContainerRef.current, {
        backgroundColor: pageBackground,
        scale: 2,
        logging: false,
        useCORS: true,
        ignoreElements: (element) =>
          chartImage !== null &&
          element instanceof HTMLCanvasElement &&
          chartHost?.contains(element) === true,
        onclone: (clonedDocument) => {
          if (chartImage === null) return
          const clonedHost = clonedDocument.querySelector('[data-pnl-chart]')
          if (!clonedHost) return
          const image = clonedDocument.createElement('img')
          image.src = chartImage
          image.alt = ''
          image.style.cssText = 'position:absolute;inset:0;width:100%;height:100%'
          clonedHost.appendChild(image)
        },
      })

      canvas.toBlob(
        (blob) => {
          if (!blob) return
          const url = URL.createObjectURL(blob)
          const link = document.createElement('a')
          const timestamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, -5)
          link.download = `PnL_Tracker_${timestamp}.png`
          link.href = url
          document.body.appendChild(link)
          link.click()
          document.body.removeChild(link)
          URL.revokeObjectURL(url)

          showToast.success('Screenshot saved successfully!', 'positions')
        },
        'image/png',
        1.0
      )
    } catch (_error) {
      showToast.error('Failed to capture screenshot', 'positions')
    } finally {
      // Always restore, including on the error path — a leaked prototype patch
      // would outlive this page and affect every canvas in the app.
      HTMLCanvasElement.prototype.getContext = originalGetContext
      setIsCapturing(false)
    }
  }

  // Load the day once the chart above exists to take it.
  useEffect(() => {
    loadPnLData()
  }, [loadPnLData])

  // Until the day's first figures arrive they are missing, not zero (decision
  // 12); a zero the server sends once loaded is a real 0.00. A Refresh keeps
  // the figures already shown under its loading layer, as the source did.
  if (firstLoad === 'waiting' && isLoading) setFirstLoad('running')
  else if (firstLoad === 'running' && !isLoading) setFirstLoad('done')
  const figuresMissing = firstLoad !== 'done'
  const figure = (value: string) => (figuresMissing ? MISSING : value)

  return (
    <div data-page-flush className="flex min-w-0 flex-col">
      <BookBand
        title="PnL Tracker"
        description="Monitor your intraday profit and loss"
        actionsClassName="max-md:ml-0 max-md:w-full"
        actions={
          <>
            <Button
              variant="secondary"
              className="h-11 max-md:flex-1 md:h-9 xl:h-8"
              onClick={takeScreenshot}
              disabled={isCapturing}
            >
              {isCapturing ? (
                <>
                  <Spinner />
                  Capturing...
                </>
              ) : (
                <>
                  <Camera />
                  Screenshot
                </>
              )}
            </Button>
            <Button
              className="h-11 max-md:flex-1 md:h-9 xl:h-8"
              onClick={loadPnLData}
              disabled={isLoading}
            >
              {isLoading ? (
                <>
                  <Spinner />
                  Loading...
                </>
              ) : (
                <>
                  <RefreshCw />
                  Refresh
                </>
              )}
            </Button>
          </>
        }
      />

      {/* Screenshot Container */}
      <div ref={screenshotContainerRef} className="bg-surface flex min-w-0 flex-col">
        {/* Metrics: Current MTM leads. Below 1024 it takes the first row, so
            the three after it have room for six-figure amounts. */}
        <StatStrip className="grid-cols-3 lg:grid-cols-[minmax(0,4fr)_repeat(3,minmax(0,3fr))]">
          <StatCell
            label="Current MTM"
            value={figure(formatCurrency(metrics.currentMtm))}
            tone={signTone(metrics.currentMtm)}
            size="hero"
            className="col-span-3 lg:col-span-1"
            caption={
              figuresMissing ? (
                MISSING
              ) : (
                <span className={cn('font-mono', signTone(metrics.currentMtm))}>
                  {metrics.currentMtm >= 0 ? '+' : ''}
                  {((metrics.currentMtm / 100000) * 100).toFixed(2)}%
                </span>
              )
            }
          />
          <StatCell
            label="Max MTM"
            size="trio"
            value={figure(formatCurrency(metrics.maxMtm))}
            tone="text-profit"
            caption={`at ${metrics.maxMtmTime}`}
          />
          <StatCell
            label="Min MTM"
            size="trio"
            value={figure(formatCurrency(metrics.minMtm))}
            tone="text-loss"
            caption={`at ${metrics.minMtmTime}`}
          />
          <StatCell
            label="Max Drawdown"
            size="trio"
            value={figure(formatCurrency(Math.abs(metrics.maxDrawdown)))}
            tone="text-warning"
            caption="Peak to trough"
          />
        </StatStrip>

        {/* Chart Container */}
        <section aria-labelledby="pnl-curve-heading" className="flex min-w-0 flex-col">
          <div
            className={cn(
              'flex flex-wrap items-center justify-between gap-2 border-b border-line px-3 py-2 xl:px-4',
              RULE
            )}
          >
            <h2 id="pnl-curve-heading" className="text-sm leading-5 font-semibold">
              Intraday PnL Curve
            </h2>
            <div className="text-text-2 flex items-center gap-4 text-xs leading-4 max-md:text-sm">
              <span className="flex items-center gap-1.5">
                {/* Split swatch: the MTM curve is green above break-even, red below */}
                <span
                  aria-hidden="true"
                  className="inline-flex size-2.5 overflow-hidden rounded-full"
                >
                  <span className="bg-profit h-full w-1/2" />
                  <span className="bg-loss h-full w-1/2" />
                </span>
                MTM PnL
              </span>
              <span className="flex items-center gap-1.5">
                {/* The drawdown series' own colour, so the key matches the curve. */}
                <span
                  aria-hidden="true"
                  className="inline-block size-2.5 rounded-full"
                  style={{ backgroundColor: COLOR_DRAWDOWN }}
                />
                Drawdown
              </span>
            </div>
          </div>
          {/* The chart fills what the frame (--frame-h) leaves below the band
              and figures, never shorter than 420 from 768 up; 320 on a phone.
              Below 1024 the figures take two rows, so the chart gives up the second. */}
          <div
            ref={chartContainerRef}
            data-pnl-chart=""
            className="relative h-80 md:h-[max(420px,calc(100dvh-var(--frame-h)-301px))] lg:h-[max(420px,calc(100dvh-var(--frame-h)-208px))]"
          />
        </section>
      </div>

      {/* Loading Overlay */}
      {isLoading && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-[var(--scrim)]">
          <div className="bg-overlay border-line shadow-overlay flex items-center gap-3 rounded-xl border px-8 py-6">
            <Spinner size={20} />
            <span className="text-base">Loading PnL data...</span>
          </div>
        </div>
      )}
    </div>
  )
}
