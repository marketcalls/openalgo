import { Renderer } from '@openuidev/react-lang'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { CHART_COLOURS } from '@/lib/agent/viewTokens'
import { agentViewLibrary } from './viewComponents'

vi.mock('@/lib/MarketDataManager', () => import('@/test/marketDataHarness'))

type Read = (args: Record<string, unknown>) => Promise<unknown>

function draw(
  markup: string,
  reads: Record<string, Read> = {},
  onError: (errors: unknown) => void = () => {}
) {
  return render(
    <Renderer response={markup} library={agentViewLibrary} toolProvider={reads} onError={onError} />
  )
}

function chartOf(container: HTMLElement): HTMLElement {
  const chart = container.querySelector<HTMLElement>('[data-chart]')
  if (!chart) throw new Error('no chart')
  return chart
}

const texts = (container: HTMLElement, selector: string) =>
  [...container.querySelectorAll(selector)].map((node) => node.textContent ?? '')

const xLabels = (container: HTMLElement) => texts(container, '[data-axis="x"]')
const yLabels = (container: HTMLElement) => texts(container, '[data-axis="y"]')
const yNumbers = (container: HTMLElement) =>
  yLabels(container).map((text) => Number(text.replace(/,/g, '')))

function legendOf(container: HTMLElement): string[] | null {
  const legend = within(container).queryByRole('list', { name: 'Legend' })
  return legend
    ? within(legend)
        .getAllByRole('listitem')
        .map((item) => item.textContent ?? '')
    : null
}

/** 09:15 IST on 11 Dec 2026, in epoch seconds. */
const OPEN = Date.UTC(2026, 11, 11, 3, 45) / 1000
const IST_MS = 330 * 60 * 1000

/** A straddle's combined premium every 5 minutes through one session, 270 to 397.5. */
const PREMIUM = Array.from({ length: 76 }, (_, index) => ({
  time: OPEN + index * 300,
  value: Math.round((270 + index * 1.7) * 100) / 100,
}))

const STRADDLE = [
  'root = Col([picker, chart])',
  '$interval = "5m"',
  'picker = SegmentedControl($interval, ["1m", "5m"])',
  'q = Query("combined_premium", {underlying: "NIFTY", interval: $interval}, {})',
  'chart = Chart("line", q.rows, "time", ["value"])',
].join('\n')

function rowsLiteral(rows: Array<Record<string, string | number>>): string {
  return `[${rows
    .map(
      (row) =>
        `{${Object.entries(row)
          .map(([key, value]) => `${key}: ${JSON.stringify(value)}`)
          .join(', ')}}`
    )
    .join(', ')}]`
}

/** Sixty weekday closes from 15 Sep 2026 as YYYY-MM-DD, three indices indexed to 100. */
function indexedCloses(): Array<Record<string, string | number>> {
  const rows: Array<Record<string, string | number>> = []
  for (let day = 0; rows.length < 60; day += 1) {
    const date = new Date(Date.UTC(2026, 8, 15 + day))
    if (date.getUTCDay() === 0 || date.getUTCDay() === 6) continue
    const step = rows.length
    rows.push({
      date: date.toISOString().slice(0, 10),
      NIFTY: 100 + step * 0.2,
      BANKNIFTY: 100 + step * 0.33,
      FINNIFTY: 95 + step * 0.4,
    })
  }
  return rows
}

describe('the x axis of a view chart', () => {
  it("names a Query's epoch seconds on the Indian clock, as HH:mm within a day", async () => {
    const { container } = draw(STRADDLE, {
      combined_premium: async () => ({ rows: PREMIUM }),
    })

    await waitFor(() => expect(xLabels(container).length).toBeGreaterThan(2))
    const labels = xLabels(container)
    expect(labels[0]).toBe('09:15')
    for (const label of labels) expect(label).toMatch(/^\d{2}:\d{2}$/)
    for (const text of texts(container, 'svg text')) expect(text).not.toMatch(/\d{5,}/)
  })

  it('names typed epoch milliseconds as dd MMM across days and MMM yy across years', () => {
    const days = Array.from({ length: 8 }, (_, index) => ({
      date: Date.UTC(2026, 8, 15 + index) - IST_MS,
      v: 10 + index,
    }))
    const daily = draw(`root = Col([c])\nc = Chart("bar", ${rowsLiteral(days)}, "date", ["v"])`)
    expect(xLabels(daily.container)[0]).toBe('15 Sep')
    for (const label of xLabels(daily.container)) expect(label).toMatch(/^\d{2} [A-Z][a-z]{2}$/)
    daily.unmount()

    const months = Array.from({ length: 30 }, (_, index) => ({
      ts: Date.UTC(2024, index, 1) - IST_MS,
      v: 10 + index,
    }))
    const monthly = draw(`root = Col([c])\nc = Chart("line", ${rowsLiteral(months)}, "ts", ["v"])`)
    expect(xLabels(monthly.container)[0]).toBe('Jan 24')
    for (const label of xLabels(monthly.container)) expect(label).toMatch(/^[A-Z][a-z]{2} \d{2}$/)
  })

  it('thins date strings to whole, short labels instead of cutting every one', () => {
    const { container } = draw(
      `root = Col([c])\nc = Chart("line", ${rowsLiteral(indexedCloses())}, "date", ["NIFTY", "BANKNIFTY", "FINNIFTY"])`
    )

    const labels = xLabels(container)
    expect(labels.length).toBeGreaterThanOrEqual(3)
    expect(labels.length).toBeLessThan(60)
    expect(labels[0]).toBe('15 Sep')
    for (const label of labels) expect(label).toMatch(/^\d{2} [A-Z][a-z]{2}$/)
    expect(chartOf(container).textContent).not.toMatch(/…|2026-/)
  })

  it('names typed epoch seconds and milliseconds in fields t and dt on the Indian clock', () => {
    for (const [field, unit] of [
      ['t', 1],
      ['dt', 1],
      ['t', 1000],
      ['dt', 1000],
    ] as const) {
      const rows = Array.from({ length: 4 }, (_, index) => ({
        [field]: (OPEN + index * 300) * unit,
        v: 270 + index,
      }))
      const { container, unmount } = draw(
        `root = Col([c])\nc = Chart("line", ${rowsLiteral(rows)}, "${field}", ["v"])`
      )
      expect(xLabels(container)[0]).toBe('09:15')
      for (const label of xLabels(container)) expect(label).toMatch(/^\d{2}:\d{2}$/)
      unmount()
    }
  })

  it('keeps market caps and turnover in rupees as numbers, not dates', () => {
    const caps = rowsLiteral([
      { market_cap: 1.2e12, pe: 18 },
      { market_cap: 4.5e12, pe: 24 },
      { market_cap: 9.8e12, pe: 31 },
    ])
    const { container } = draw(
      `root = Col([c])\nc = Chart("scatter", ${caps}, "market_cap", ["pe"])`
    )

    expect(xLabels(container).length).toBeGreaterThan(1)
    for (const label of xLabels(container)) expect(label).toMatch(/^[\d,.]+Cr$/)
  })

  it('names the days of an intraday series once each', () => {
    const twoDays = [...PREMIUM, ...PREMIUM.map((row) => ({ ...row, time: row.time + 86_400 }))]
    const { container } = draw(
      `root = Col([c])\nc = Chart("line", ${rowsLiteral(twoDays)}, "time", ["value"])`
    )

    expect(xLabels(container)).toEqual(['11 Dec', '12 Dec'])
  })
})

describe('the value axis of a view chart', () => {
  it('fits a line and an area to their data, with some room', async () => {
    const line = draw(STRADDLE, { combined_premium: async () => ({ rows: PREMIUM }) })
    await waitFor(() => expect(yLabels(line.container).length).toBeGreaterThan(1))
    const ticks = yNumbers(line.container)
    expect(Math.min(...ticks)).toBeGreaterThanOrEqual(250)
    expect(Math.max(...ticks)).toBeLessThanOrEqual(420)
    expect(yLabels(line.container)).not.toContain('0')
    line.unmount()

    const area = draw(
      `root = Col([c])\nc = Chart("area", ${rowsLiteral(indexedCloses())}, "date", ["NIFTY", "FINNIFTY"])`
    )
    expect(Math.min(...yNumbers(area.container))).toBeGreaterThanOrEqual(90)
  })

  it('keeps a bar chart on its zero baseline', () => {
    const { container } = draw(
      'root = Col([c])\nc = Chart("bar", [{k: "Mon", v: 270}, {k: "Tue", v: 400}], "k", ["v"])'
    )

    expect(yLabels(container)).toContain('0')
  })

  it('writes axis numbers in Indian grouping, and lakh or crore, never K or M', () => {
    const crore = draw(
      'root = Col([c])\nc = Chart("bar", [{y: "FY25", v: 80000}, {y: "FY26", v: 14000}], "y", ["v"])'
    )
    expect(yLabels(crore.container)).toContain('80,000')
    crore.unmount()

    const oi = draw(
      'root = Col([c])\nc = Chart("bar", [{s: "24000", v: 1200000}, {s: "24100", v: 5000000}], "s", ["v"])'
    )
    expect(yLabels(oi.container)).toContain('50L')
    oi.unmount()

    const value = draw(
      'root = Col([c])\nc = Chart("line", [{d: "Mon", v: 12000000}, {d: "Tue", v: 15000000}], "d", ["v"])'
    )
    expect(yLabels(value.container)).toContain('1.5Cr')

    for (const label of yLabels(value.container)) expect(label).not.toMatch(/[KMB]$/)
  })
})

describe('the marks and the legend of a view chart', () => {
  const HOLDERS = rowsLiteral([
    { holder: 'Promoters', p: 50.1 },
    { holder: 'FIIs', p: 19.2 },
    { holder: 'DIIs', p: 17.5 },
    { holder: 'Public', p: 13.2 },
  ])

  it('fills each donut and pie slice with its colour', () => {
    for (const type of ['donut', 'pie']) {
      const { container, unmount } = draw(
        `root = Col([c])\nc = Chart("${type}", ${HOLDERS}, "holder", ["p"], "percent")`
      )
      const slices = [...container.querySelectorAll('path[data-slice]')]
      expect(slices.map((slice) => slice.getAttribute('data-slice'))).toEqual([
        'Promoters',
        'FIIs',
        'DIIs',
        'Public',
      ])
      expect(slices.map((slice) => slice.getAttribute('fill'))).toEqual(CHART_COLOURS.slice(0, 4))
      expect(container.innerHTML).not.toMatch(/sunk/)
      expect(legendOf(container)).toEqual([
        'Promoters50.1%',
        'FIIs19.2%',
        'DIIs17.5%',
        'Public13.2%',
      ])
      unmount()
    }
  })

  it('keeps the largest slices and folds the smallest into Other, in any row order', () => {
    const holders = rowsLiteral([
      { holder: 'DIIs', p: 10.2 },
      { holder: 'FIIs', p: 15.4 },
      { holder: 'Govt', p: 1.1 },
      { holder: 'MFs', p: 8.3 },
      { holder: 'Others', p: 2.4 },
      { holder: 'Promoters', p: 50.1 },
      { holder: 'Public', p: 12.5 },
    ])
    const { container } = draw(
      `root = Col([c])\nc = Chart("donut", ${holders}, "holder", ["p"], "percent")`
    )

    const slices = [...container.querySelectorAll('path[data-slice]')]
    expect(slices.map((slice) => slice.getAttribute('data-slice'))).toEqual([
      'Promoters',
      'FIIs',
      'Public',
      'DIIs',
      'MFs',
      'Other',
    ])
    expect(legendOf(container)?.at(-1)).toBe('Other3.5%')
  })

  it('folds slices past the sixth into Other, so no colour repeats', () => {
    const sectors = rowsLiteral(
      ['Banks', 'IT', 'Energy', 'Autos', 'FMCG', 'Pharma', 'Metals', 'Realty'].map(
        (sector, index) => ({ sector, w: 30 - index * 3 })
      )
    )
    const { container } = draw(`root = Col([c])\nc = Chart("pie", ${sectors}, "sector", ["w"])`)

    const slices = [...container.querySelectorAll('path[data-slice]')]
    expect(slices.map((slice) => slice.getAttribute('data-slice'))).toEqual([
      'Banks',
      'IT',
      'Energy',
      'Autos',
      'FMCG',
      'Other',
    ])
    expect(new Set(slices.map((slice) => slice.getAttribute('fill'))).size).toBe(6)
    expect(legendOf(container)?.at(-1)).toBe('Other36')
  })

  it("names series by the view's labels, or else by their fields in words", () => {
    const rows = rowsLiteral([
      { strike: '24000', call_oi: 1200, put_oi: 900 },
      { strike: '24100', call_oi: 800, put_oi: 1500 },
    ])
    const named = draw(
      `root = Col([c])\nc = Chart("bar", ${rows}, "strike", ["call_oi", "put_oi"], null, null, null, ["Calls", "Puts"])`
    )
    expect(legendOf(named.container)).toEqual(['Calls', 'Puts'])
    named.unmount()

    const fields = draw(
      `root = Col([c])\nc = Chart("bar", ${rows}, "strike", ["call_oi", "put_oi"])`
    )
    expect(legendOf(fields.container)).toEqual(['Call OI', 'Put OI'])
  })

  it('draws no legend for a single series', () => {
    const { container } = draw(
      'root = Col([c])\nc = Chart("line", [{t: "Mon", p: 270}, {t: "Tue", p: 290}], "t", ["p"])'
    )

    expect(container.querySelector('[data-chart] svg')).not.toBeNull()
    expect(legendOf(container)).toBeNull()
  })

  it('reads out the full Indian time and the value under the pointer', async () => {
    const { container } = draw(STRADDLE, {
      combined_premium: async () => ({ rows: PREMIUM }),
    })
    await waitFor(() => expect(xLabels(container).length).toBeGreaterThan(2))

    fireEvent.pointerMove(chartOf(container).querySelector('svg') as SVGSVGElement, {
      clientX: 10_000,
    })

    const readout = container.querySelector('[data-chart-readout]')
    expect(readout?.textContent).toBe('11 Dec 2026, 15:30397.50Value')
  })
})

describe('a view chart of degenerate data', () => {
  const drawn = (chart: string) => {
    const { container } = draw(`root = Col([c])\nc = ${chart}`)
    expect(container.querySelector('[data-chart] svg')).not.toBeNull()
    expect(container.innerHTML).not.toMatch(/NaN|Infinity/)
    return container
  }

  it('draws an all-zero line and area on a 0 to 1 axis', () => {
    for (const type of ['line', 'area']) {
      const container = drawn(`Chart("${type}", [{t: "Mon", v: 0}, {t: "Tue", v: 0}], "t", ["v"])`)
      expect(yLabels(container)[0]).toBe('0')
      expect(yLabels(container).at(-1)).toBe('1.0')
      expect(container.querySelector('[data-series] path')?.getAttribute('d')).toMatch(/^M/)
    }
  })

  it('draws a scatter whose x or y column is all zero, or all one moment', () => {
    const flatX = drawn('Chart("scatter", [{x: 0, y: 1}, {x: 0, y: 2}], "x", ["y"])')
    expect(flatX.querySelectorAll('circle')).toHaveLength(2)
    const flatY = drawn('Chart("scatter", [{x: 1, y: 0}, {x: 2, y: 0}], "x", ["y"])')
    expect(flatY.querySelectorAll('circle')).toHaveLength(2)
    const instant = drawn(
      `Chart("scatter", [{time: ${OPEN}, v: 1}, {time: ${OPEN}, v: 2}], "time", ["v"])`
    )
    expect(instant.querySelectorAll('circle')).toHaveLength(2)
    for (const label of xLabels(instant)) expect(label).toMatch(/^(08|09|10):\d{2}$/)
  })

  it('draws a single-row time series as a dot at its time', () => {
    for (const type of ['line', 'area']) {
      const container = drawn(`Chart("${type}", [{time: ${OPEN}, value: 300}], "time", ["value"])`)
      expect(xLabels(container)).toEqual(['09:15'])
      expect(container.querySelectorAll('[data-series] circle')).toHaveLength(1)
    }
  })

  it('draws values that differ only by float noise as one flat line', () => {
    for (const [first, second] of [
      ['0.3', '0.30000000000000004'],
      ['100', '100.00000000000001'],
      ['24000', '24000.000000000004'],
    ]) {
      const container = drawn(
        `Chart("line", [{d: "Mon", v: ${first}}, {d: "Tue", v: ${second}}], "d", ["v"])`
      )
      expect(yLabels(container).length).toBeGreaterThan(1)
    }
  })

  it('draws bars of values too small to tell from 0 on a 0 to 1 axis', async () => {
    const { container } = draw(
      'root = Col([c])\nq = Query("rows", {}, {})\nc = Chart("bar", q.rows, "d", ["v"])',
      {
        rows: async () => ({
          rows: [
            { d: 'Mon', v: 0 },
            { d: 'Tue', v: 5e-324 },
          ],
        }),
      }
    )
    await waitFor(() => expect(xLabels(container)).toEqual(['Mon', 'Tue']))
    expect(container.innerHTML).not.toMatch(/NaN|Infinity/)
    expect(yLabels(container)[0]).toBe('0')
  })

  it('leaves out a value too large to draw', async () => {
    const charts = [
      ['bar', [{ d: 'Mon', v: 1.7e308 }]],
      [
        'line',
        [
          { d: 'Mon', v: 0 },
          { d: 'Tue', v: 1.7e308 },
        ],
      ],
    ] as const
    for (const [type, rows] of charts) {
      const { container, unmount } = draw(
        `root = Col([c])\nq = Query("rows", {}, {})\nc = Chart("${type}", q.rows, "d", ["v"])`,
        { rows: async () => ({ rows }) }
      )
      await waitFor(() => expect(xLabels(container).length).toBeGreaterThan(0))
      expect(container.innerHTML).not.toMatch(/NaN|Infinity/)
      unmount()
    }
  })

  it('draws an empty frame for a column with no numbers', () => {
    const container = drawn(
      'Chart("line", [{t: "Mon", v: "n/a"}, {t: "Tue", v: "n/a"}], "t", ["v"])'
    )
    expect(xLabels(container)).toEqual(['Mon', 'Tue'])
  })
})

describe('a view chart whose rows change under the pointer', () => {
  const pairs = (type: string) =>
    [
      'root = Col([picker, chart])',
      '$view = "both"',
      'picker = SegmentedControl($view, ["both", "one"])',
      'q = Query("pairs", {view: $view}, {})',
      `chart = Chart("${type}", q.rows, "x", [])`,
    ].join('\n')

  it('drops the hover of a series the new rows no longer have', async () => {
    const reads = vi.fn<Read>(async (args) => ({
      rows:
        args.view === 'one'
          ? [
              { x: 1, a: 10 },
              { x: 2, a: 12 },
            ]
          : [
              { x: 1, a: 10, b: 20 },
              { x: 2, a: 12, b: 22 },
            ],
    }))
    const errors = vi.fn()
    const user = userEvent.setup()
    const { container } = draw(pairs('scatter'), { pairs: reads }, errors)
    await waitFor(() => expect(container.querySelectorAll('[data-chart] circle')).toHaveLength(4))

    const dot = container.querySelector(`circle[fill="${CHART_COLOURS[1]}"]`) as SVGCircleElement
    fireEvent.pointerMove(chartOf(container).querySelector('svg') as SVGSVGElement, {
      clientX: Number(dot.getAttribute('cx')),
      clientY: Number(dot.getAttribute('cy')),
    })
    expect(container.querySelector('[data-chart-readout]')?.textContent).toMatch(/B$/)

    await user.click(screen.getByRole('radio', { name: 'one' }))

    await waitFor(() => expect(container.querySelectorAll('[data-chart] circle')).toHaveLength(2))
    expect(container.querySelector('[data-chart-readout]')).toBeNull()
    expect(JSON.stringify(errors.mock.calls)).not.toMatch(/render-error/)
  })

  it('drops the hover of a row the new rows no longer have', async () => {
    const reads = vi.fn<Read>(async (args) => ({
      rows: [
        { x: 'Mon', v: 10 },
        { x: 'Tue', v: 12 },
        ...(args.view === 'one' ? [] : [{ x: 'Wed', v: 14 }]),
      ],
    }))
    const user = userEvent.setup()
    const { container } = draw(pairs('line'), { pairs: reads })
    await waitFor(() => expect(xLabels(container)).toEqual(['Mon', 'Tue', 'Wed']))

    fireEvent.pointerMove(chartOf(container).querySelector('svg') as SVGSVGElement, {
      clientX: 10_000,
    })
    expect(container.querySelector('[data-chart-readout]')?.textContent).toBe('Wed14V')

    await user.click(screen.getByRole('radio', { name: 'one' }))

    await waitFor(() => expect(xLabels(container)).toEqual(['Mon', 'Tue']))
    expect(container.querySelector('[data-chart-readout]')).toBeNull()
  })
})

describe('a view chart while its Query reads again', () => {
  it('keeps its frame, dimmed, until the new rows arrive', async () => {
    let release: (value: unknown) => void = () => {}
    const reads = vi.fn<Read>(async (args) => {
      if (args.interval === '5m') return { rows: PREMIUM }
      return new Promise((resolve) => {
        release = resolve
      })
    })
    const user = userEvent.setup()
    const { container } = draw(STRADDLE, { combined_premium: reads })
    await waitFor(() => expect(xLabels(container).length).toBeGreaterThan(2))
    expect(chartOf(container).getAttribute('aria-busy')).toBeNull()

    await user.click(screen.getByRole('radio', { name: '1m' }))

    await waitFor(() => expect(chartOf(container).getAttribute('aria-busy')).toBe('true'))
    expect(chartOf(container).style.opacity).toBe('0.5')
    expect(xLabels(container)[0]).toBe('09:15')

    await act(async () => release({ rows: PREMIUM.slice(0, 10) }))

    await waitFor(() => expect(chartOf(container).getAttribute('aria-busy')).toBeNull())
    expect(chartOf(container).style.opacity).toBe('1')
  })
})
