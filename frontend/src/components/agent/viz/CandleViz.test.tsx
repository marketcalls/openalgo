/**
 * What this pins.
 *
 * The engine is stubbed, not the wiring around it: the real `CHART_TYPES` map
 * and the real `buildChartTheme` bridge run, so a chart type or a theme token
 * that stopped resolving would fail here. Only `createChart` itself is a stub,
 * because the assertions are about what this component asks the engine to do.
 *
 * The one that matters most is disposal. A chart per message that never
 * destroys is a leak in a thread that only grows, and it is invisible until an
 * afternoon of conversation has a canvas and a frame loop per answer.
 */

import { render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { CardSnapshotContext, CardSnapshots } from '@/lib/agent/cardImage'
import { fade, RETURN_COLORS } from '@/lib/trading/returnTone'
import { useThemeStore } from '@/stores/themeStore'
import { CandleViz } from './CandleViz'

interface SeriesStub {
  type: string
  options: Record<string, unknown>
  setData: ReturnType<typeof vi.fn>
  applyOptions: ReturnType<typeof vi.fn>
  priceScale: () => { setOptions: ReturnType<typeof vi.fn> }
}

interface ChartStub {
  options: Record<string, unknown>
  series: SeriesStub[]
  indicators: string[]
  primitives: Array<{ primitive: unknown; pane: number }>
  destroyed: number
  fitted: number
  spacing: number[]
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
    getVisibleLogicalRange: () => { from: number; to: number }
  }
  /** Every range the card asked for, in order. */
  ranges: Array<{ from: number; to: number }>
  setVisibleLogicalRange: (range: { from: number; to: number }) => void
  takeScreenshot: () => { toDataURL: (type: string) => string }
  destroy: () => void
}

const harness = vi.hoisted(() => {
  const charts: ChartStub[] = []
  // What a transform formed from the bars, when a test stands one in: the
  // stub runs no transform of its own.
  const formed: { elements: unknown[] | null } = { elements: null }
  /** The bar spacing a fit leaves: a fresh chart opens wide, as a one-bar range would leave it. */
  const fit = { spacing: 120 }
  const createChart = vi.fn((_host: HTMLElement, options: Record<string, unknown>) => {
    const chart: ChartStub = {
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
        getVisibleLogicalRange: () => ({ from: -0.5, to: 59.5 }),
      },
      setVisibleLogicalRange: (range: { from: number; to: number }) => {
        chart.ranges.push(range)
      },
      addSeries: (type: string, options?: Record<string, unknown>) => {
        const series: SeriesStub = {
          type,
          options: options ?? {},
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
        // An id this build does not know is exactly what the engine throws on.
        if (id === 'not-an-indicator') throw new Error('unknown indicator')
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
  // The brand mark is a host-owned primitive, so the stub records what it was
  // constructed with; the test below asserts the asset and the corner rather
  // than merely that something was added.
  class LogoWatermark {
    options: Record<string, unknown>
    constructor(options: Record<string, unknown>) {
      this.options = options
    }
  }
  return { charts, createChart, LogoWatermark, formed, fit }
})

vi.mock('openalgo-charts', () => ({
  createChart: harness.createChart,
  isValidTimezone: (zone: string) => zone === 'Asia/Kolkata',
  lightTheme: {},
  darkTheme: {},
  LogoWatermark: harness.LogoWatermark,
}))

// Imported for its registration only: the chart applies a transform itself.
vi.mock('openalgo-charts/transform', () => ({}))

vi.mock('openalgo-charts/indicators', () => ({}))

function bar(time: number, close: number, volume = 1000) {
  return { time, open: close, high: close, low: close, close, volume }
}

const SPEC = {
  symbol: 'RELIANCE',
  exchange: 'NSE',
  interval: 'D',
  chart_type: 'candlestick',
  start_date: '2026-06-03',
  end_date: '2026-09-03',
  source: 'api',
  timezone: 'Asia/Kolkata',
  bar_count: 3,
  bars: [bar(1780444800, 1315), bar(1780531200, 1320), bar(1780617600, 1309)],
  indicators: [{ id: 'ema', inputs: { length: 20 } }],
  summary: { change_percent: -0.4563 },
}

beforeEach(() => {
  harness.charts.length = 0
  harness.createChart.mockClear()
  harness.formed.elements = null
  harness.fit.spacing = 120
  useThemeStore.setState({ mode: 'light', appMode: 'live' })
})

describe('CandleViz', () => {
  it('draws the bars it was given and destroys the chart on unmount', async () => {
    const view = render(<CandleViz spec={SPEC} title="RELIANCE NSE D" source="history_service" />)

    await waitFor(() => expect(harness.charts).toHaveLength(1))
    const chart = harness.charts[0]

    expect(chart.options.shortcuts).toBe(false)
    expect(chart.options.timeNavigator).toBe(false)
    expect(chart.options.timezone).toBe('Asia/Kolkata')
    expect(chart.series[0].type).toBe('candlestick')
    expect(chart.series[0].setData).toHaveBeenCalledWith(SPEC.bars)
    // Volume rides an overlay scale in the price pane, as it does on /trading.
    expect(chart.series[1].type).toBe('histogram')
    await waitFor(() => expect(chart.indicators).toEqual(['ema']))

    expect(screen.getByText('RELIANCE')).toBeInTheDocument()
    expect(screen.getByText('-0.46%')).toBeInTheDocument()
    expect(screen.getByText('3 bars')).toBeInTheDocument()
    expect(screen.getByText('ema(20)')).toBeInTheDocument()

    expect(chart.destroyed).toBe(0)
    view.unmount()
    expect(chart.destroyed).toBe(1)
  })

  it('keeps one candle readable rather than filling the card with it', async () => {
    const single = { ...SPEC, bar_count: 1, bars: [bar(1780444800, 1315)], indicators: [] }
    render(<CandleViz spec={single} />)

    await waitFor(() => expect(harness.charts).toHaveLength(1))
    const chart = harness.charts[0]
    expect(chart.fitted).toBe(1)
    expect(chart.spacing).toEqual([24])
    expect(chart.ranges).toEqual([])
    expect(screen.getByText('1 bar')).toBeInTheDocument()
  })

  it('leaves room left of the first bar so its date label is not cut at the edge', async () => {
    harness.fit.spacing = 7
    render(<CandleViz spec={SPEC} />)

    await waitFor(() => expect(harness.charts).toHaveLength(1))
    expect(harness.charts[0].ranges).toEqual([{ from: -0.5 - 28 / 7, to: 59.5 }])
  })

  it('prints axis prices with Indian grouping and the instrument decimals', async () => {
    render(<CandleViz spec={{ ...SPEC, exchange: 'NSE' }} />)
    await waitFor(() => expect(harness.charts).toHaveLength(1))
    const format = harness.charts[0].options.priceFormatter as (price: number) => string
    expect(format(24191)).toBe('24,191.00')
    expect(format(1234567.5)).toBe('12,34,567.50')
    expect(format(1315.05)).toBe('1,315.05')
  })

  it('keeps four decimals on a currency pair', async () => {
    render(<CandleViz spec={{ ...SPEC, exchange: 'CDS' }} />)
    await waitFor(() => expect(harness.charts).toHaveLength(1))
    const format = harness.charts[0].options.priceFormatter as (price: number) => string
    expect(format(83.2525)).toBe('83.2525')
    expect(format(84)).toBe('84.0000')
  })

  it('draws a range whose high equals its low', async () => {
    const flat = {
      ...SPEC,
      bars: [
        { time: 1780444800, open: 100, high: 100, low: 100, close: 100 },
        { time: 1780531200, open: 100, high: 100, low: 100, close: 100 },
      ],
      indicators: [],
    }
    render(<CandleViz spec={flat} />)

    await waitFor(() => expect(harness.charts).toHaveLength(1))
    // No volume series: not one bar carried any.
    expect(harness.charts[0].series).toHaveLength(1)
    expect(screen.getByText('2 bars')).toBeInTheDocument()
  })

  it('draws the traded volume under each brick of a transformed chart', async () => {
    // Renko bricks carry no volume of their own. The first brick is formed by
    // the first two bars, the second by the third.
    harness.formed.elements = [
      { time: 1780531200, open: 1300, high: 1320, low: 1300, close: 1320 },
      { time: 1780617600, open: 1320, high: 1340, low: 1320, close: 1340 },
    ]
    const renko = {
      ...SPEC,
      chart_type: 'renko',
      indicators: [],
      bars: [bar(1780444800, 1315, 1000), bar(1780531200, 1320, 2000), bar(1780617600, 1340, 4000)],
    }
    render(<CandleViz spec={renko} />)

    await waitFor(() => expect(harness.charts).toHaveLength(1))
    const [, volume] = harness.charts[0].series
    expect(volume?.type).toBe('histogram')
    const drawn = volume.setData.mock.calls[0][0] as { time: number; close: number }[]
    expect(drawn.map((row) => [row.time, row.close])).toEqual([
      [1780531200, 3000],
      [1780617600, 4000],
    ])
  })

  it('drops a bar with no usable time or close, and orders what is left', async () => {
    const messy = {
      ...SPEC,
      indicators: [],
      bars: [
        bar(1780531200, 1320),
        { open: 1, high: 1, low: 1, close: 1 },
        { time: 1780617600, open: 2, high: 2, low: 2 },
        bar(1780444800, 1315),
      ],
    }
    render(<CandleViz spec={messy} />)

    await waitFor(() => expect(harness.charts).toHaveLength(1))
    const drawn = harness.charts[0].series[0].setData.mock.calls[0][0] as { time: number }[]
    expect(drawn.map((row) => row.time)).toEqual([1780444800, 1780531200])
    expect(screen.getByText('2 bars')).toBeInTheDocument()
  })

  it('skips an indicator id this build does not know', async () => {
    const unknown = {
      ...SPEC,
      indicators: [
        { id: 'not-an-indicator', inputs: {} },
        { id: 'rsi', inputs: { length: 14 } },
      ],
    }
    render(<CandleViz spec={unknown} />)

    await waitFor(() => expect(harness.charts).toHaveLength(1))
    await waitFor(() => expect(harness.charts[0].indicators).toEqual(['rsi']))
    expect(screen.getByText('3 bars')).toBeInTheDocument()
  })

  it('says so when the tool drew no candles', async () => {
    render(<CandleViz spec={{ ...SPEC, bar_count: 0, bars: [] }} />)

    expect(await screen.findByText(/No candles came back/)).toBeInTheDocument()
    expect(harness.createChart).not.toHaveBeenCalled()
  })

  it.each([
    ['null', null],
    ['a string', 'RELIANCE'],
    ['an object with no bars', { symbol: 'RELIANCE' }],
    ['bars that are not a list', { symbol: 'RELIANCE', bars: 42 }],
    ['bars that are all unusable', { symbol: 'RELIANCE', bars: [1, 'x', {}] }],
  ])('renders a message rather than throwing for %s', async (_name, spec) => {
    render(<CandleViz spec={spec} title="RELIANCE NSE D" />)

    expect(await screen.findByText(/could not be drawn/)).toBeInTheDocument()
    expect(harness.createChart).not.toHaveBeenCalled()
  })

  it('carries exactly one OpenAlgo mark, the one the engine draws', async () => {
    // The engine draws a corner mark by default. A host that adds its own as a
    // primitive on top of it gets two, stacked in the same corner, which is
    // what this card did. Configuring the one that is already there is the fix
    // and this is what pins it: the branding option carries the asset and the
    // corner, and nothing is added beside it.
    render(<CandleViz spec={SPEC} title="RELIANCE NSE D" />)
    await waitFor(() => expect(harness.charts).toHaveLength(1))

    const chart = harness.charts[0]
    const branding = chart.options.branding as Record<string, unknown>
    expect(branding.src).toBe('/images/openalgo-glyph.svg')
    expect(branding.position).toBe('bottom-left')
    expect(branding.label).toBe('OpenAlgo Charts')
    // No second mark, which is the whole point.
    expect(chart.primitives).toHaveLength(0)
  })

  it('offers its card a picture taken by the engine, withdrawn when it goes', async () => {
    const snapshots = new CardSnapshots()
    const view = render(
      <CardSnapshotContext.Provider value={snapshots}>
        <CandleViz spec={SPEC} title="RELIANCE NSE D" />
      </CardSnapshotContext.Provider>
    )
    await waitFor(() => expect(harness.charts).toHaveLength(1))

    const [[, snapshot]] = snapshots.within(view.container)
    await expect(snapshot()).resolves.toBe('data:image/png;base64,CANDLES')

    view.unmount()
    expect(snapshots.within(document.body)).toEqual([])
  })
})

describe('CandleViz colour by return', () => {
  const INTRADAY = {
    ...SPEC,
    interval: '5m',
    chart_type: 'area',
    indicators: [],
    bars: [bar(1780633800, 1310), bar(1780634100, 1316), bar(1780634400, 1322)],
  }

  async function priceStyle(spec: unknown, last?: number) {
    render(<CandleViz spec={spec} title="RELIANCE NSE 5m" last={last} />)
    await waitFor(() => expect(harness.charts).toHaveLength(1))
    return harness.charts[0].series[0].options.style as Record<string, unknown>
  }

  it('draws an up day green, with a green fill fading to nothing', async () => {
    const { up } = RETURN_COLORS.light
    const style = await priceStyle({
      ...INTRADAY,
      reference_close: 1300,
      reference_source: 'previous_close',
    })
    expect(style).toEqual({
      color: up,
      areaTopColor: fade(up, 0.22),
      areaBottomColor: fade(up, 0),
    })
    expect(harness.charts[0].options.theme).toMatchObject({ lastPriceUp: up, lastPriceDown: up })
    expect(screen.getByText('+1.69%')).toHaveAttribute('data-tone', 'up')
    expect(screen.getByText('Coloured against the previous close 1,300.00')).toBeInTheDocument()
  })

  it('draws a down day red against the previous close, even when the day rose from its open', async () => {
    const style = await priceStyle({
      ...INTRADAY,
      reference_close: 1330,
      reference_source: 'previous_close',
    })
    expect(style.color).toBe(RETURN_COLORS.light.down)
    expect(screen.getByText('-0.60%')).toHaveAttribute('data-tone', 'down')
  })

  it('counts a flat day as up', async () => {
    const style = await priceStyle({ ...INTRADAY, chart_type: 'line', reference_close: 1322 })
    expect(style).toEqual({ color: RETURN_COLORS.light.up })
  })

  it('measures against the first close when the spec carries no reference', async () => {
    const style = await priceStyle({ ...SPEC, chart_type: 'line' })
    expect(style).toEqual({ color: RETURN_COLORS.light.down })
    expect(screen.getByText('Coloured against the first close 1,315.00')).toBeInTheDocument()
  })

  it('splits a baseline at the reference', async () => {
    const style = await priceStyle({ ...INTRADAY, chart_type: 'baseline', reference_close: 1318.5 })
    expect(style.baseValue).toBe(1318.5)
    expect(style.topColor).toBe(RETURN_COLORS.light.up)
    expect(style.bottomColor).toBe(RETURN_COLORS.light.down)
  })

  it('leaves candles coloured bar by bar, and says so', async () => {
    const style = await priceStyle({ ...INTRADAY, chart_type: 'candlestick', reference_close: 1 })
    expect(style).toEqual({})
    expect(screen.getByText('Coloured bar by bar')).toBeInTheDocument()
    expect(screen.queryByText(/against the/)).toBeNull()
  })

  it('flips the colour in place when a live price crosses the reference', async () => {
    const spec = { ...INTRADAY, reference_close: 1320, reference_source: 'previous_close' }
    const view = render(<CandleViz spec={spec} title="RELIANCE NSE 5m" last={1325} />)
    await waitFor(() => expect(harness.charts).toHaveLength(1))
    const price = harness.charts[0].series[0]
    expect((price.options.style as Record<string, unknown>).color).toBe(RETURN_COLORS.light.up)

    view.rerender(<CandleViz spec={spec} title="RELIANCE NSE 5m" last={1312} />)

    await waitFor(() =>
      expect(price.applyOptions).toHaveBeenLastCalledWith(
        expect.objectContaining({ color: RETURN_COLORS.light.down })
      )
    )
    expect(harness.createChart).toHaveBeenCalledTimes(1)
    expect(harness.charts[0].setTheme).toHaveBeenLastCalledWith(
      expect.objectContaining({
        lastPriceUp: RETURN_COLORS.light.down,
        lastPriceDown: RETURN_COLORS.light.down,
      })
    )
    expect(screen.getByText('-0.61%')).toHaveAttribute('data-tone', 'down')

    view.rerender(<CandleViz spec={spec} title="RELIANCE NSE 5m" last={1320} />)
    await waitFor(() =>
      expect(price.applyOptions).toHaveBeenLastCalledWith(
        expect.objectContaining({ color: RETURN_COLORS.light.up })
      )
    )
    expect(harness.createChart).toHaveBeenCalledTimes(1)
  })

  it.each([
    ['dark', { mode: 'dark', appMode: 'live' }, RETURN_COLORS.dark.up],
    ['the analyzer', { mode: 'light', appMode: 'analyzer' }, RETURN_COLORS.dark.up],
    ['light', { mode: 'light', appMode: 'live' }, RETURN_COLORS.light.up],
  ] as const)('takes the theme pair in %s', async (_name, theme, up) => {
    useThemeStore.setState(theme)
    const style = await priceStyle({ ...INTRADAY, chart_type: 'line', reference_close: 1300 })
    expect(style.color).toBe(up)
  })
})
