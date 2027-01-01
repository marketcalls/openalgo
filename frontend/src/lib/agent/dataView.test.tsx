import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import path from 'node:path'
import { library, ThemeProvider } from '@openuidev/dashboard-library'
import { Renderer } from '@openuidev/react-lang'
import { render } from '@testing-library/react'
import { describe, expect, it, onTestFinished, vi } from 'vitest'
import { IST_MODULES, istDates, LOCAL_ZONE_READS } from '../../../vite/dashboardDates'
import {
  DASHBOARD_FORMAT_MODULE,
  INDIAN_NUMBERS,
  indianNumbers,
  US_NUMBERS,
} from '../../../vite/dashboardNumbers'
import { columnFormatter, type DataChart, dashboardMarkup, readDataView } from './dataView'

const TABLE_FILE = path.join(
  path.dirname(createRequire(import.meta.url).resolve('@openuidev/dashboard-library')),
  'components',
  'tables',
  'Table',
  'Table.mjs'
)

const FORMAT_FILE = path.join(
  path.dirname(createRequire(import.meta.url).resolve('@openuidev/dashboard-library')),
  'shared',
  'format.mjs'
)

/** The library leaves out the current year, and reads today in IST whatever the machine's zone. */
const year = new Intl.DateTimeFormat('en-US', { timeZone: 'Asia/Kolkata', year: 'numeric' }).format(
  new Date()
)

describe('the dashboard library writes Indian figures', () => {
  it('finds exactly one number locale in the installed format module', () => {
    const code = readFileSync(FORMAT_FILE, 'utf-8')
    expect(DASHBOARD_FORMAT_MODULE.test(FORMAT_FILE)).toBe(true)

    const changed = indianNumbers(code, FORMAT_FILE)

    expect(changed?.split(INDIAN_NUMBERS)).toHaveLength(2)
    expect(changed).not.toContain(US_NUMBERS)
  })

  it.each([
    ['none', 'const f = new Intl.NumberFormat(locale, options)'],
    ['two', `${US_NUMBERS}, a); ${US_NUMBERS}, b)`],
  ])('refuses a format module with %s', (_count, code) => {
    expect(() => indianNumbers(code, FORMAT_FILE)).toThrow(/not 1/)
  })

  it('leaves every other module alone', () => {
    expect(indianNumbers(`${US_NUMBERS})`, '/x/node_modules/other/format.mjs')).toBeNull()
  })

  it('draws lakh and crore in the test run as in the build', () => {
    const { container } = draw(
      dashboardMarkup({
        view: 'rank_bars',
        labels: ['SBIN', 'TCS'],
        values: [12345678.5, 800.25],
        valueLabel: 'Value',
        format: 'number',
      }) ?? ''
    )

    expect(container.textContent).toContain('1,23,45,678.50')
  })
})

function draw(markup: string) {
  const errors: unknown[] = []
  const drawn = render(
    <ThemeProvider mode="light">
      <Renderer response={markup} library={library} onError={(found) => errors.push(...found)} />
    </ThemeProvider>
  )
  return { ...drawn, errors }
}

const CHARTS: DataChart[] = [
  { view: 'rank_bars', labels: ['A', 'B'], values: [3, 1.5], valueLabel: 'P&L', format: 'money' },
  {
    view: 'diverging_bars',
    labels: ['A', 'B "quoted"'],
    values: [2.5, -1.25],
    valueLabel: 'Change',
    format: 'percent',
  },
  {
    view: 'donut',
    labels: ['Cash', 'Other'],
    values: [60, 40],
    total: 100,
    valueLabel: 'Funds',
    format: 'money',
  },
  {
    view: 'stacked_bars',
    labels: ['Jan', 'Feb'],
    series: [
      { name: 'Equity', values: [1, 2] },
      { name: 'F&O', values: [3, null] },
    ],
    format: 'number',
  },
  {
    view: 'lines',
    labels: ['Jan', 'Feb'],
    series: [
      { name: 'SBIN', values: [100, 105.5] },
      { name: 'TCS', values: [100, 1e-7] },
    ],
    rebased: true,
    indexedAt: 'Jan',
    format: 'number',
  },
  { view: 'bars', labels: ['A', 'B'], values: [2, -1], valueLabel: 'PE', format: 'number' },
  {
    view: 'lines',
    labels: ['2026-12-16', '2026-12-17'],
    series: [{ name: 'Volume', values: [10, 4] }],
    rebased: false,
    indexedAt: null,
    format: 'money',
    currency: 'INR',
    type: 'area',
    forecastFrom: '2026-12-17',
  },
  {
    view: 'stacked_bars',
    labels: ['2026-11', '2026-12'],
    series: [
      { name: 'FII', values: [40, 42] },
      { name: 'DII', values: [60, 58] },
    ],
    format: 'percent',
    stacked: 'percent',
  },
  {
    view: 'stacked_bars',
    labels: ['Mon 14', 'Tue 15', 'Wed 16'],
    series: [
      { name: 'Billed per token', values: [0, 923, 1000] },
      { name: 'On your plan', values: [557, 940, 0] },
    ],
    format: 'count',
    type: 'area',
    stacked: true,
    curve: 'linear',
  },
  {
    view: 'small_multiples',
    labels: ['2026-12-01', '2026-12-02'],
    series: [
      { name: 'A', values: [1, 2] },
      { name: 'B', values: [2, 3] },
    ],
    format: 'number',
    type: 'area',
  },
  {
    view: 'dumbbell',
    labels: ['A'],
    before: [1],
    after: [3],
    beforeLabel: 'Open',
    afterLabel: 'Close',
    format: 'number',
  },
]

describe('every library view draws without an error', () => {
  it.each(CHARTS.map((chart) => [chart.view, chart] as const))('%s', (_view, chart) => {
    for (const segmented of [false, true]) {
      const markup = dashboardMarkup(chart, segmented)
      expect(markup).toMatch(/^root = Dashboard\(/)
      expect(markup).not.toMatch(/\de-\d/)

      const { errors, unmount } = draw(markup ?? '')

      expect(errors).toEqual([])
      unmount()
    }
  })

  it('writes a label as a string, whatever it holds', () => {
    const markup = dashboardMarkup({
      view: 'rank_bars',
      labels: ['") , Stat(1) //', 'B\nC'],
      values: [1, 2],
      valueLabel: '',
      format: 'number',
    })
    const { errors, container } = draw(markup ?? '')

    expect(errors).toEqual([])
    expect(container.textContent).toContain('") , Stat(1) //')
  })

  it('leaves the views it does not draw to the card', () => {
    expect(dashboardMarkup({ view: 'hero', value: 1, valueLabel: '', format: 'number' })).toBeNull()
  })
})

const TABLE = {
  columns: [
    { key: 'symbol', label: 'Symbol', kind: 'text', format: 'number' },
    { key: 'pnl', label: 'P&L', kind: 'number', format: 'money' },
  ],
  rows: [
    ['SBIN', 1250.5],
    ['TCS', -300],
  ],
  dropped: 0,
}

describe('reading a data view frame', () => {
  it('reads a chart and its table', () => {
    const view = readDataView({
      view: 'rank_bars',
      asked: 'auto',
      reason: null,
      chart: {
        labels: ['SBIN', 'TCS'],
        values: [1250.5, -300],
        value_label: 'P&L',
        format: 'money',
      },
      table: TABLE,
      sources: [{ label: 'r1-kqd', tool: 'get_positions', name: 'positions' }],
    })

    expect(view?.view).toBe('rank_bars')
    expect(view?.chart).toMatchObject({ labels: ['SBIN', 'TCS'], values: [1250.5, -300] })
    expect(view?.sources[0].label).toBe('r1-kqd')
  })

  it.each([
    ['a value that is text', { labels: ['A'], values: ['1'] }],
    ['fewer values than labels', { labels: ['A', 'B'], values: [1] }],
    ['a value that is not finite', { labels: ['A'], values: [Number.NaN] }],
    ['no chart', null],
  ])('shows the table for a chart with %s', (_why, chart) => {
    const view = readDataView({ view: 'rank_bars', chart, table: TABLE })

    expect(view?.view).toBe('table')
    expect(view?.chart).toBeNull()
    expect(view?.table.rows).toHaveLength(2)
  })

  it('refuses a frame whose table it cannot read', () => {
    expect(
      readDataView({ view: 'table', table: { columns: [{ key: 'a' }], rows: [[1, 2]] } })
    ).toBeNull()
    expect(readDataView('nothing')).toBeNull()
  })

  it('keeps a meter whose value lies inside its range only', () => {
    const chart = { value: 5, low: 1, high: 10 }
    expect(readDataView({ view: 'meter', chart, table: TABLE })?.view).toBe('meter')
    expect(
      readDataView({ view: 'meter', chart: { ...chart, value: 11 }, table: TABLE })?.view
    ).toBe('table')
  })
})

describe('figures in a column', () => {
  it('groups in lakh and crore with the decimals the column was stored with', () => {
    const format = columnFormatter({ format: 'number' }, [12345678.5, 2.25])

    expect(format(12345678.5)).toBe('1,23,45,678.50')
    expect(format(2.25)).toBe('2.25')
  })

  it('writes money with two decimals and a percentage with its sign', () => {
    expect(columnFormatter({ format: 'money' }, [1250])(1250)).toBe('1,250.00')
    expect(columnFormatter({ format: 'percent' }, [1.5])(1.5)).toBe('1.50%')
  })
})

const EIGHT = ['P0', 'P1', 'P2', 'P3', 'P4', 'P5', 'P6', 'P7']
const listed = (items: (string | number)[]) =>
  `[${items.map((item) => (typeof item === 'string' ? JSON.stringify(item) : item)).join(', ')}]`

describe("the view is written by the dashboard library's own rules", () => {
  it('passes eight parts in the order they were read', () => {
    const values = [3, 8, 1, 6, 2, 7, 4, 5]
    const markup = dashboardMarkup({
      view: 'donut',
      labels: EIGHT,
      values,
      total: 36,
      valueLabel: 'Value',
      format: 'number',
    })

    expect(markup).toContain(`Donut(${listed(EIGHT)}, ${listed(values)}, `)
  })

  it('draws a volume over time as an area', () => {
    const markup = dashboardMarkup({
      view: 'lines',
      labels: ['2026-12-01', '2026-12-02'],
      series: [{ name: 'Volume', values: [10, 12] }],
      rebased: false,
      indexedAt: null,
      format: 'count',
      type: 'area',
    })

    expect(markup).toContain('[Series("Volume", [10, 12])], "area", ')
  })

  it('stacks shares over time to percent', () => {
    const markup = dashboardMarkup({
      view: 'stacked_bars',
      labels: ['2026-01', '2026-02'],
      series: [
        { name: 'FII', values: [40, 42] },
        { name: 'DII', values: [60, 58] },
      ],
      format: 'percent',
      type: 'bar',
      stacked: 'percent',
    })

    expect(markup).toContain('"bar", {"type": "percent", "decimals": 2}, "percent")')
  })

  it('marks a period still in progress for the library to draw dashed', () => {
    const markup = dashboardMarkup({
      view: 'lines',
      labels: ['2026-12-16', '2026-12-17'],
      series: [{ name: 'Volume', values: [10, 4] }],
      rebased: false,
      indexedAt: null,
      format: 'count',
      type: 'area',
      forecastFrom: '2026-12-17',
    })

    expect(markup).toContain(
      '"area", {"type": "number", "decimals": 0}, false, null, null, null, null, "2026-12-17")'
    )
  })

  it('passes a ranking whole with the top N as the Leaderboard limit', () => {
    const markup = dashboardMarkup({
      view: 'rank_bars',
      labels: EIGHT,
      values: [8, 7, 6, 5, 4, 3, 2, 1],
      valueLabel: 'Volume',
      format: 'count',
      limit: 5,
    })

    expect(markup).toContain(
      `Leaderboard(${listed(EIGHT)}, [8, 7, 6, 5, 4, 3, 2, 1], {"type": "number", "decimals": 0}, null, null, 5)`
    )
  })

  it('draws values across categories as plain horizontal bars', () => {
    const markup = dashboardMarkup({
      view: 'bars',
      labels: ['Banks', 'IT'],
      values: [14.2, 27.9],
      valueLabel: 'PE',
      format: 'number',
    })

    expect(markup).toContain(
      'Bars(["Banks", "IT"], [Series("PE", [14.2, 27.9])], {"type": "number", "decimals": 2}, "horizontal")'
    )
  })

  it('draws more series than one chart tells apart as small multiples', () => {
    const markup = dashboardMarkup({
      view: 'small_multiples',
      labels: ['2026-12-01', '2026-12-02'],
      series: EIGHT.concat('P8').map((name) => ({ name, values: [1, 2] })),
      format: 'number',
      type: 'line',
    })

    expect(markup).toContain('SmallMultiples(["2026-12-01", "2026-12-02"], [Series("P0", [1, 2]), ')
    expect(markup).toContain('], "line", {"type": "number", "decimals": 2})')
  })

  it('writes rupees with their sign, and money of no known currency as a plain number', () => {
    const chart = {
      view: 'rank_bars',
      labels: ['SBIN', 'TCS'],
      values: [1234567.5, 800.25],
      valueLabel: 'P&L',
      format: 'money',
    } as const
    const rupees = dashboardMarkup({ ...chart, currency: 'INR' }) ?? ''
    const unknown = dashboardMarkup({ ...chart, currency: null }) ?? ''

    expect(rupees).toContain('{"type": "currency", "currency": "INR", "decimals": 2}')
    expect(unknown).toContain('{"type": "number", "decimals": 2}')
    expect(draw(rupees).container.textContent).toContain('₹12,34,567.50')
    expect(draw(unknown).container.textContent).not.toContain('₹')
  })

  it('leaves a part at or below zero for the library to name', () => {
    const { container, errors } = draw(
      dashboardMarkup({
        view: 'donut',
        labels: ['Equity', 'Hedge', 'Cash'],
        values: [60, -5, 40],
        total: 100,
        valueLabel: 'Value',
        format: 'number',
      }) ?? ''
    )

    expect(errors).toEqual([])
    expect(container.textContent).toContain('1 part not drawn, zero or below: Hedge')
  })

  it.each([
    ['a month', ['2025-10', '2025-11'], ['Oct 2025', 'Nov 2025']],
    ['a day', [`${year}-12-07`, `${year}-12-08`], ['Dec 7', 'Dec 8']],
  ])('writes %s on the time axis as the library reads dates', (_what, labels, shown) => {
    const read = axisTicks(labels)

    expect(read).toContain(shown[1])
    expect(read.filter((tick) => labels.includes(tick))).toEqual([])
  })
})

describe('the dashboard library shows dates and times in IST in every zone', () => {
  it('reads every date of the installed format module in IST', () => {
    const code = readFileSync(FORMAT_FILE, 'utf-8')

    const changed = istDates(code, FORMAT_FILE) ?? ''

    for (const read of LOCAL_ZONE_READS) expect(changed).not.toMatch(read)
    expect(changed.split('timeZone: IST_ZONE')).toHaveLength(5)
  })

  it("reads the Table's machine dates in IST", () => {
    const code = readFileSync(TABLE_FILE, 'utf-8')

    const changed = istDates(code, TABLE_FILE) ?? ''

    for (const read of LOCAL_ZONE_READS) expect(changed).not.toMatch(read)
    expect(changed).toContain('india.getUTCFullYear()')
  })

  const files = [FORMAT_FILE, TABLE_FILE]
  it.each(
    IST_MODULES.flatMap(({ module, patches }) => {
      const file = files.find((each) => module.test(each)) ?? ''
      return patches.map((patch) => [path.basename(file), patch.find, file])
    })
  )('refuses a %s without %s', (_name, find, file) => {
    const code = readFileSync(file, 'utf-8').split(find).join('changed()')

    expect(() => istDates(code, file)).toThrow(/check its dates/)
  })

  it.each([
    ['a local getter', 'const hour = now.getHours();'],
    ['toLocaleString with no zone', 'const text = now.toLocaleString();'],
    ['toLocaleDateString with no zone', 'const text = now.toLocaleDateString("en-IN");'],
    [
      'a DateTimeFormat with no zone',
      'const f = new Intl.DateTimeFormat("en-US", { month: "short" });',
    ],
    ['toDateString', 'const text = now.toDateString();'],
    ['toTimeString', 'const text = now.toTimeString();'],
  ])('refuses a format module that still reads the local zone through %s', (_what, line) => {
    const code = `${readFileSync(FORMAT_FILE, 'utf-8')}\n${line}`

    expect(() => istDates(code, FORMAT_FILE)).toThrow(/local zone/)
  })

  it('takes a DateTimeFormat that names its zone', () => {
    const line = 'const f = new Intl.DateTimeFormat("en-US", { timeZone: IST_ZONE });'
    const code = `${readFileSync(FORMAT_FILE, 'utf-8')}\n${line}`

    expect(istDates(code, FORMAT_FILE)).toContain(line)
  })

  it('leaves every other module alone', () => {
    expect(istDates('day.getHours()', '/x/node_modules/other/format.mjs')).toBeNull()
  })

  it.each([
    'UTC',
    'America/Los_Angeles',
    'Pacific/Kiritimati',
  ])('reads 09:20 IST as 9:20 AM in %s', (zone) => {
    inZone(zone)

    const read = axisTicks([`${year}-12-16T09:15:00+05:30`, `${year}-12-16T09:20:00+05:30`])

    expect(read).toContain('Dec 16, 9:20 AM')
  })

  it.each([
    'UTC',
    'America/Los_Angeles',
    'Pacific/Kiritimati',
  ])('reads a day and a month as they are written in %s', (zone) => {
    inZone(zone)

    expect(axisTicks([`${year}-12-07`, `${year}-12-08`])).toContain('Dec 8')
    expect(axisTicks(['2025-10', '2025-11'])).toContain('Nov 2025')
  })
})

function inZone(zone: string) {
  const before = process.env.TZ
  process.env.TZ = zone
  onTestFinished(() => {
    if (before === undefined) delete process.env.TZ
    else process.env.TZ = before
  })
}

/** The x-axis ticks a TimeSeries of `labels` draws, at a size jsdom does not lay out itself. */
function axisTicks(labels: string[]): string[] {
  const box = { width: 640, height: 320, top: 0, left: 0, right: 640, bottom: 320, x: 0, y: 0 }
  const sized = [
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({
      ...box,
      toJSON: () => box,
    }),
    vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockReturnValue(box.width),
    vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(box.height),
    vi.spyOn(HTMLElement.prototype, 'offsetWidth', 'get').mockReturnValue(box.width),
    vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(box.height),
  ]
  try {
    const { container, unmount } = draw(
      dashboardMarkup({
        view: 'lines',
        labels,
        series: [{ name: 'Close', values: [1, 2] }],
        rebased: false,
        indexedAt: null,
        format: 'number',
        type: 'line',
      }) ?? ''
    )
    const read = [...container.querySelectorAll('svg text')].map((tick) =>
      [...tick.querySelectorAll('tspan')].map((line) => line.textContent).join(' ')
    )
    unmount()
    return read
  } finally {
    for (const spy of sized) spy.mockRestore()
  }
}

describe('reading what the chooser sends', () => {
  it('reads the currency, limit, mark, stack, period in progress and notes', () => {
    const view = readDataView({
      view: 'stacked_bars',
      chart: {
        labels: ['2026-11', '2026-12'],
        series: [{ name: 'FII', values: [40, 42] }],
        format: 'percent',
        type: 'area',
        stacked: 'percent',
        forecast_from: '2026-12',
        currency: null,
        notes: ['Dec 2026 to date, so it is drawn dashed.'],
      },
      table: TABLE,
    })

    expect(view?.chart).toMatchObject({ type: 'area', stacked: 'percent', forecastFrom: '2026-12' })
    expect(view?.notes).toEqual(['Dec 2026 to date, so it is drawn dashed.'])
  })

  it('reads a ranking limit and a money currency, and refuses a currency that is no code', () => {
    const chart = { labels: ['A', 'B'], values: [2, 1], format: 'money', limit: 1 }
    const rupees = readDataView({
      view: 'rank_bars',
      chart: { ...chart, currency: 'INR' },
      table: TABLE,
    })
    const words = readDataView({
      view: 'rank_bars',
      chart: { ...chart, currency: 'rupees' },
      table: TABLE,
    })

    expect(rupees?.chart).toMatchObject({ limit: 1, currency: 'INR' })
    expect(words?.chart).toMatchObject({ currency: null })
  })

  it('reads plain bars and small multiples', () => {
    const bars = readDataView({
      view: 'bars',
      chart: { labels: ['A', 'B'], values: [2, 1], format: 'number', value_label: 'PE' },
      table: TABLE,
    })
    const panels = readDataView({
      view: 'small_multiples',
      chart: {
        labels: ['2026-12-01', '2026-12-02'],
        series: [{ name: 'A', values: [1, 2] }],
        format: 'number',
        type: 'line',
      },
      table: TABLE,
    })

    expect(bars?.view).toBe('bars')
    expect(panels?.view).toBe('small_multiples')
  })
})
