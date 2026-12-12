/**
 * The `openalgo-charts` engine as a test sees it, for every test that renders
 * the agent's candle chart: `vi.mock('openalgo-charts', () =>
 * import('@/test/candleChartHarness'))`, then read `charts` from here.
 *
 * Only `createChart` is a stub. Each chart it makes records what the
 * component asked of it (series, indicators, primitives, the bar spacing and
 * visible ranges set, fits, destruction) and keeps the host it was drawn in.
 * The time scale and the visible range answer with the real API's shapes
 * (`TimeScale.getVisibleLogicalRange()` returns `{from, to}`), so a component
 * that reads them draws here as it does in the browser.
 */

import { vi } from 'vitest'

export interface SeriesStub {
  type: string
  options: Record<string, unknown>
  setData: ReturnType<typeof vi.fn>
  applyOptions: ReturnType<typeof vi.fn>
  priceScale: () => { setOptions: ReturnType<typeof vi.fn> }
}

export interface LogicalRange {
  from: number
  to: number
}

export interface ChartStub {
  host: HTMLElement
  options: Record<string, unknown>
  series: SeriesStub[]
  indicators: string[]
  primitives: Array<{ primitive: unknown; pane: number }>
  destroyed: number
  fitted: number
  /** Every bar spacing the component set, in order. */
  spacing: number[]
  /** Every visible range the component set, in order. */
  ranges: LogicalRange[]
  addSeries: (type: string, options?: Record<string, unknown>) => SeriesStub
  addPrimitive: (primitive: unknown, pane: number) => void
  addIndicator: (id: string) => void
  setTheme: ReturnType<typeof vi.fn>
  /** The price series' bars as drawn: what it was last fed, as no transform runs here. */
  primaryBars: () => unknown[]
  fitContent: () => void
  timeScale: {
    barSpacing: number
    setBarSpacing: (value: number) => void
    getVisibleLogicalRange: () => LogicalRange
  }
  setVisibleLogicalRange: (range: LogicalRange) => void
  takeScreenshot: () => { toDataURL: (type: string) => string }
  destroy: () => void
}

/** An indicator id the engine throws on, as it does on any id its registry lacks. */
export const UNKNOWN_INDICATOR = 'not-an-indicator'

/** Every chart made since the last `resetCharts`, in order. */
export const charts: ChartStub[] = []

/** What a transform formed from the bars, when a test stands one in. */
export const formed: { elements: unknown[] | null } = { elements: null }

/** The bar spacing a fit leaves: a fresh chart opens wide, as a one-bar range would leave it. */
export const fit = { spacing: 120 }

/** The visible range a fit leaves. */
export const FITTED_RANGE: LogicalRange = { from: -0.5, to: 59.5 }

export const createChart = vi.fn((host: HTMLElement, options: Record<string, unknown> = {}) => {
  const chart: ChartStub = {
    host,
    options,
    series: [],
    indicators: [],
    primitives: [],
    destroyed: 0,
    fitted: 0,
    spacing: [],
    ranges: [],
    timeScale: {
      barSpacing: fit.spacing,
      setBarSpacing: (value: number) => {
        chart.spacing.push(value)
        chart.timeScale.barSpacing = value
      },
      getVisibleLogicalRange: () => ({ ...FITTED_RANGE }),
    },
    setVisibleLogicalRange: (range: LogicalRange) => {
      chart.ranges.push(range)
    },
    addSeries: (type: string, seriesOptions?: Record<string, unknown>) => {
      const series: SeriesStub = {
        type,
        options: seriesOptions ?? {},
        setData: vi.fn(),
        applyOptions: vi.fn(),
        priceScale: () => ({ setOptions: vi.fn() }),
      }
      chart.series.push(series)
      return series
    },
    addPrimitive: (primitive: unknown, pane: number) => {
      chart.primitives.push({ primitive, pane })
    },
    setTheme: vi.fn(),
    addIndicator: (id: string) => {
      if (id === UNKNOWN_INDICATOR) throw new Error('unknown indicator')
      chart.indicators.push(id)
    },
    primaryBars: () =>
      formed.elements ?? (chart.series[0]?.setData.mock.calls.at(-1)?.[0] as unknown[]) ?? [],
    fitContent: () => {
      chart.fitted += 1
    },
    takeScreenshot: () => ({ toDataURL: (type: string) => `data:${type};base64,CANDLES` }),
    destroy: () => {
      chart.destroyed += 1
    },
  }
  charts.push(chart)
  return chart
})

/** The brand mark: a host-owned primitive, recorded with what it was constructed with. */
export class LogoWatermark {
  options: Record<string, unknown>
  constructor(options: Record<string, unknown>) {
    this.options = options
  }
}

export const isValidTimezone = (zone: string) => zone === 'Asia/Kolkata'
export const lightTheme = {}
export const darkTheme = {}

/** Forget every chart and put the fit back to a fresh chart's. */
export function resetCharts(): void {
  charts.length = 0
  createChart.mockClear()
  formed.elements = null
  fit.spacing = 120
}
