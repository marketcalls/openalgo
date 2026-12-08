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
import { CandleViz } from './CandleViz'

interface SeriesStub {
  type: string
  options: Record<string, unknown>
  setData: ReturnType<typeof vi.fn>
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
  /** The price series' bars as drawn: what it was last fed, as no transform runs here. */
  primaryBars: () => unknown[]
  fitContent: () => void
  timeScale: { barSpacing: number; setBarSpacing: (value: number) => void }
  takeScreenshot: () => { toDataURL: (type: string) => string }
  destroy: () => void
}

const harness = vi.hoisted(() => {
  const charts: ChartStub[] = []
  // What a transform formed from the bars, when a test stands one in: the
  // stub runs no transform of its own.
  const formed: { elements: unknown[] | null } = { elements: null }
  const createChart = vi.fn((_host: HTMLElement, options: Record<string, unknown>) => {
    const chart: ChartStub = {
      options,
      series: [],
      indicators: [],
      primitives: [],
      destroyed: 0,
      fitted: 0,
      spacing: [],
      // A fresh chart opens wide, which is what a one-bar range would leave it
      // at and what the bar-spacing cap exists to pull back.
      timeScale: {
        barSpacing: 120,
        setBarSpacing: (value: number) => {
          chart.spacing.push(value)
          chart.timeScale.barSpacing = value
        },
      },
      addSeries: (type: string, options?: Record<string, unknown>) => {
        const series: SeriesStub = {
          type,
          options: options ?? {},
          setData: vi.fn(),
          priceScale: () => ({ setOptions: vi.fn() }),
        }
        chart.series.push(series)
        return series
      },
      addPrimitive: (primitive: unknown, pane: number) => {
        chart.primitives.push({ primitive, pane })
      },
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
  return { charts, createChart, LogoWatermark, formed }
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
    expect(screen.getByText('1 bar')).toBeInTheDocument()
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
