import { expect, type Locator, test } from '@playwright/test'
import { CHART_CASES } from './viz-parity/cases'
import { DASHBOARD_CASES } from './viz-parity/dashboardCases'
import { ROW_CHART_CASES, VIEW_DASHBOARD_CASES } from './viz-parity/viewDashboardCases'

/**
 * A view's Chart against the OpenUI reference, in a browser.
 *
 * The parity page (`viz-parity/`) draws each program twice: with the
 * Intelligent UI library as OpenUI ships it, and the way a view draws it in
 * OpenAlgo. The two must plot the same marks in the same colours, in light
 * and dark. Only OpenAlgo's own names may differ: a series named in words,
 * lakh and crore, and dates on the Indian clock. The surfaces behind the marks
 * follow OpenAlgo's theme, so the hover band behind a bar is left out.
 *
 * With PARITY_SHOTS set to a folder, each pair is also saved there as a
 * picture, named by case and mode.
 */

interface Mark {
  kind: string
  shape: string
  colour: string
}

const SHAPE_ATTRIBUTES = ['d', 'x', 'y', 'width', 'height', 'cx', 'cy', 'r', 'x1', 'y1', 'x2', 'y2', 'points']

async function marksOf(side: Locator): Promise<Mark[]> {
  return side.evaluate((node, attributes) => {
    const round = (text: string) => text.replace(/-?\d+\.\d+/g, (n) => Number(n).toFixed(1))
    const paint = (value: string) => {
      const id = /^url\("?#([^")]+)"?\)$/.exec(value)?.[1]
      if (!id) return value
      const stops = document.getElementById(id)?.querySelectorAll('stop') ?? []
      return [...stops]
        .map((stop) => `${getComputedStyle(stop).stopColor}@${getComputedStyle(stop).stopOpacity}`)
        .join(',')
    }
    return [...node.querySelectorAll('svg path, svg rect, svg circle, svg line, svg polygon')]
      .filter((element) => !element.closest('defs, clipPath'))
      .map((element) => {
        const kind = (element.getAttribute('class') ?? '')
          .split(/\s+/)
          .filter((name) => name.startsWith('openui-'))
          .join(' ')
        const style = getComputedStyle(element)
        const surface = kind.includes('hover-highlight')
        return {
          kind,
          shape: attributes
            .map((name) => `${name}=${round(element.getAttribute(name) ?? '')}`)
            .join(' '),
          colour: surface ? '' : `${paint(style.fill)} ${paint(style.stroke)} ${style.fillOpacity}`,
        }
      })
  }, SHAPE_ATTRIBUTES)
}

for (const mode of ['light', 'dark'] as const) {
  test(`every Chart kind plots the reference's marks in ${mode}`, async ({ page }) => {
    await page.setViewportSize({ width: 1250, height: 900 })
    await page.goto(`/e2e/viz-parity/index.html?mode=${mode}`)
    for (const item of CHART_CASES) {
      const pair = page.locator(`[data-case="${item.name}"]`)
      const reference = pair.locator('[data-side="reference"]')
      const openalgo = pair.locator('[data-side="openalgo"]')
      await expect(reference.locator('svg').first()).toBeVisible()
      await expect(openalgo.locator('svg').first()).toBeVisible()

      const expected = await marksOf(reference)
      const drawn = await marksOf(openalgo)
      expect(expected.length, item.name).toBeGreaterThan(0)
      if (item.same === 'shapes') {
        expect(drawn, item.name).toEqual(expected)
      } else {
        expect(drawn.map(({ kind, colour }) => ({ kind, colour })), item.name).toEqual(
          expected.map(({ kind, colour }) => ({ kind, colour }))
        )
      }
      if (process.env.PARITY_SHOTS) {
        await pair.screenshot({ path: `${process.env.PARITY_SHOTS}/${item.name}-${mode}.png` })
      }
    }
  })
}

/**
 * A data view against the dashboard library, in a browser: the same Card,
 * with its title, subtitle, padding, corner, border and shadow, holding the
 * same number of marks or rows, and every mark in the library's own palette.
 * Only the surfaces and text follow OpenAlgo's theme.
 */
interface Chrome {
  title: string
  subtitle: string
  card: string[]
  titleFont: string
  marks: number
  rows: number
  stat: string
}

async function chromeOf(side: Locator): Promise<Chrome> {
  return side.evaluate((node) => {
    const card = node.querySelector('.openui-dashboard-card')
    if (!card) throw new Error('no library Card')
    const style = getComputedStyle(card)
    const title = card.querySelector('.openui-dashboard-card-title')
    return {
      title: title?.textContent ?? '',
      subtitle: card.querySelector('.openui-dashboard-card-subtitle')?.textContent ?? '',
      card: [
        style.paddingTop,
        style.paddingLeft,
        style.borderTopLeftRadius,
        style.borderTopWidth,
        style.borderTopStyle,
        style.boxShadow === 'none' ? 'flat' : 'raised',
      ],
      titleFont: title ? `${getComputedStyle(title).fontSize} ${getComputedStyle(title).fontWeight}` : '',
      marks: card.querySelectorAll('svg path, svg rect, svg circle').length,
      rows: card.querySelectorAll('tbody tr').length,
      stat: card.querySelector('.openui-dashboard-stat')?.textContent ?? '',
    }
  })
}

interface MarkPaint {
  at: string
  reference: string
  openalgo: string
}

/**
 * Every colour the reference paints from one of the library's mark tokens
 * (series, Other, ramps, good, bad), beside the colour of the same element
 * and property in OpenAlgo's card. Both cards are drawn from the same markup,
 * so their elements line up one for one.
 */
async function markPaints(pair: Locator): Promise<MarkPaint[]> {
  return pair.evaluate((node) => {
    const [reference, openalgo] = ['reference', 'openalgo'].map((side) =>
      node.querySelector(`[data-side="${side}"] .openui-dashboard-card`)
    )
    if (!reference || !openalgo) throw new Error('no library Card')
    const holder = node.querySelector<HTMLElement>('[data-side="reference"] [data-dashboard-mode]')
    const probe = document.createElement('span')
    document.body.append(probe)
    const marks = new Set<string>()
    for (let at = 0; holder && at < holder.style.length; at++) {
      const name = holder.style.item(at)
      if (!/-(series-\d|muted-mark|seq-\d|div-\d|good|good-mark|bad|bad-mark|warning-mark)$/.test(name)) continue
      probe.style.color = holder.style.getPropertyValue(name)
      marks.add(getComputedStyle(probe).color)
    }
    probe.remove()
    const paints = (element: Element) => {
      const style = getComputedStyle(element)
      return { fill: style.fill, stroke: style.stroke, background: style.backgroundColor }
    }
    const ours = [...openalgo.querySelectorAll('*')]
    return [...reference.querySelectorAll('*')].flatMap((element, index) => {
      const theirs = paints(element)
      const mine = ours[index] ? paints(ours[index]) : null
      return (Object.keys(theirs) as (keyof typeof theirs)[])
        .filter((property) => marks.has(theirs[property]))
        .map((property) => ({
          at: `${element.tagName.toLowerCase()}.${element.getAttribute('class') ?? ''} ${property}`,
          reference: theirs[property],
          openalgo: mine ? mine[property] : 'missing',
        }))
    })
  })
}

for (const mode of ['light', 'dark', 'analyzer'] as const) {
  test(`every data view is the dashboard library's own Card in ${mode}`, async ({ page }) => {
    await page.setViewportSize({ width: 1250, height: 900 })
    await page.goto(`/e2e/viz-parity/index.html?set=dashboard&mode=${mode}`)
    for (const item of DASHBOARD_CASES) {
      const pair = page.locator(`[data-case="${item.name}"]`)
      const reference = pair.locator('[data-side="reference"]')
      const openalgo = pair.locator('[data-side="openalgo"]')
      await expect(reference.locator('.openui-dashboard-card')).toBeVisible()
      await expect(openalgo.locator('.openui-dashboard-card')).toBeVisible()

      const expected = await chromeOf(reference)
      expect(expected.title, item.name).toBe(item.title)
      expect(await chromeOf(openalgo), item.name).toEqual(expected)
      const paints = await markPaints(pair)
      if (item.marked) expect(paints.length, `${item.name} marks`).toBeGreaterThan(0)
      expect(
        paints.filter((paint) => paint.openalgo !== paint.reference),
        `${item.name} mark colours`
      ).toEqual([])
      if (process.env.PARITY_SHOTS) {
        await pair.screenshot({ path: `${process.env.PARITY_SHOTS}/${item.name}-${mode}.png` })
      }
    }
  })
}

interface CardDrawn {
  title: string
  marks: number
  rows: number
}

async function cardsOf(side: Locator): Promise<CardDrawn[]> {
  return side.evaluate((node) =>
    [...node.querySelectorAll('.openui-dashboard-card')].map((card) => ({
      title: card.querySelector('.openui-dashboard-card-title')?.textContent ?? '',
      marks: card.querySelectorAll('svg path, svg rect, svg circle').length,
      rows: card.querySelectorAll('tbody tr').length,
    }))
  )
}

/**
 * A `render_ui` program rooted at Dashboard against the dashboard library as
 * OpenUI ships it: the same Cards, titles, marks and rows, every mark in the
 * library's own palette, and the label saying whose figures they are.
 */
for (const mode of ['light', 'dark'] as const) {
  test(`every Dashboard view is drawn by the dashboard library in ${mode}`, async ({ page }) => {
    await page.setViewportSize({ width: 1250, height: 900 })
    await page.goto(`/e2e/viz-parity/index.html?set=views&mode=${mode}`)
    for (const item of VIEW_DASHBOARD_CASES) {
      const pair = page.locator(`[data-case="${item.name}"]`)
      const reference = pair.locator('[data-side="reference"]')
      const openalgo = pair.locator('[data-side="openalgo"]')
      await expect(reference.locator('.openui-dashboard-card').first()).toBeVisible()
      await expect(openalgo.locator('.openui-dashboard-card').first()).toBeVisible()
      await expect(openalgo.getByText('Numbers typed by the assistant')).toBeVisible()

      expect(await cardsOf(openalgo), item.name).toEqual(await cardsOf(reference))
      expect(
        (await markPaints(pair)).filter((paint) => paint.openalgo !== paint.reference),
        `${item.name} mark colours`
      ).toEqual([])
      if (process.env.PARITY_SHOTS) {
        await pair.screenshot({ path: `${process.env.PARITY_SHOTS}/${item.name}-${mode}.png` })
      }
    }
  })
}

interface RowChart {
  /** The narrowest track its points sit on. */
  track: number
  /** The least room between two axis numbers, less than nothing when they overlap. */
  axisGap: number
  /** Whether a part of the chart has to be scrolled to. */
  scrolls: boolean
  /** Each value, marker label, mark or axis number that is not wholly on screen, with the pixels lost. */
  hidden: string[]
  /** How much of the hovered row's tooltip is cut, or stands out of the message's sides. */
  tooltip: number
}

async function rowChartOf(view: Locator): Promise<RowChart> {
  await view.locator('.openui-dashboard-hrow').first().hover({ position: { x: 150, y: 8 } })
  await view.locator('.openui-dashboard-rowtip').waitFor()
  return view.evaluate((node) => {
    const chart = node.querySelector('.openui-dashboard-rowchart')
    const tip = chart?.querySelector('.openui-dashboard-rowtip')
    if (!chart || !tip) throw new Error('no row chart')
    const clips = (element: Element) => getComputedStyle(element).overflowX !== 'visible'
    const card = node.querySelector('.openui-dashboard-card')
    const lost = (box: DOMRect, from: Element, frame: Element | null) => {
      let most = 0
      for (let at: Element | null = from; at && node.contains(at); at = at.parentElement) {
        if (!clips(at) && at !== frame) continue
        const edge = at.getBoundingClientRect()
        most = Math.max(most, edge.left - box.left, box.right - edge.right, edge.top - box.top)
        most = Math.max(most, box.bottom - edge.bottom)
      }
      return Math.floor(most)
    }
    const textBox = (element: Element) => {
      const text = document.createRange()
      text.selectNodeContents(element)
      return text.getBoundingClientRect()
    }
    const rows = [...chart.querySelectorAll('.openui-dashboard-hrow')]
    const ticks = [...(chart.lastElementChild?.querySelectorAll('span') ?? [])]
      .filter((tick) => tick.textContent && tick.getClientRects().length > 0)
      .sort((a, b) => a.getBoundingClientRect().left - b.getBoundingClientRect().left)
    const texts = [
      ...rows.flatMap((row) => [row.children[0], row.children[2]]),
      ...chart.querySelectorAll('.openui-dashboard-row-chip'),
      ...ticks,
    ].map((element) => ({
      what: element.textContent ?? '',
      px: Math.max(
        lost(textBox(element), element, card),
        clips(element) ? element.scrollWidth - element.clientWidth : 0
      ),
    }))
    const marks = rows.flatMap((row) =>
      [...row.children[1].children].map((mark) => ({
        what: `a mark of ${row.children[0].textContent}`,
        px: lost(mark.getBoundingClientRect(), mark, card),
      }))
    )
    const right = (tick: Element) => tick.getBoundingClientRect().right
    return {
      scrolls: clips(chart) || chart.scrollWidth > node.clientWidth,
      tooltip: Math.max(
        lost(tip.getBoundingClientRect(), tip, null),
        node.getBoundingClientRect().left - tip.getBoundingClientRect().left,
        tip.getBoundingClientRect().right - node.getBoundingClientRect().right
      ),
      hidden: [...texts, ...marks]
        .filter(({ px }) => px > 0)
        .map(({ what, px }) => `${what}: ${px}px`),
      track: Math.min(...rows.map((row) => row.children[1].getBoundingClientRect().width)),
      axisGap: Math.min(
        ...ticks.slice(1).map((tick, at) => tick.getBoundingClientRect().left - right(ticks[at]))
      ),
    }
  })
}

for (const width of [720, 480, 400, 336, 300]) {
  for (const mode of ['light', 'dark'] as const) {
    test(`row charts are readable ${width}px wide in ${mode}`, async ({ page }) => {
      await page.goto(`/e2e/viz-parity/index.html?set=narrow&mode=${mode}&width=${width}`)
      for (const { name } of [...ROW_CHART_CASES, VIEW_DASHBOARD_CASES[0], { name: 'data-card' }]) {
        const view = page.locator(`[data-case="${name}"]`)
        await expect(view.locator('.openui-dashboard-card').first()).toBeVisible()
        if (process.env.PARITY_SHOTS) {
          await view.screenshot({ path: `${process.env.PARITY_SHOTS}/${name}-${width}-${mode}.png` })
        }
        const wider = await view.evaluate((node) => node.scrollWidth - node.clientWidth)
        expect.soft(wider, `${name} stays in its message`).toBeLessThanOrEqual(0)
        if (!ROW_CHART_CASES.some((item) => item.name === name)) continue
        const drawn = await rowChartOf(view)
        expect.soft(drawn.hidden, `${name} hides nothing`).toEqual([])
        expect.soft(drawn.scrolls, `${name} scrolls`).toBe(false)
        expect.soft(drawn.track, `${name} track`).toBeGreaterThanOrEqual(200)
        expect.soft(drawn.axisGap, `${name} axis numbers`).toBeGreaterThanOrEqual(8)
        expect.soft(drawn.tooltip, `${name} tooltip`).toBeLessThanOrEqual(0)
      }
    })
  }
}

/** Where a row chart's names, plots, values and axis numbers stand across the chart. */
async function columnsOf(side: Locator): Promise<number[][]> {
  return side.evaluate((node) => {
    const chart = node.querySelector('.openui-dashboard-rowchart')
    if (!chart) throw new Error('no row chart')
    const left = chart.getBoundingClientRect().left
    const across = (element: Element) => {
      const box = element.getBoundingClientRect()
      return [Math.round(box.left - left), Math.round(box.width)]
    }
    return [
      ...[...chart.querySelectorAll('.openui-dashboard-hrow')].map((row) =>
        [...row.children].flatMap(across)
      ),
      [...(chart.lastElementChild?.children ?? [])].flatMap(across),
    ]
  })
}

test('a wide row chart keeps the columns the dashboard library gives it', async ({ page }) => {
  await page.setViewportSize({ width: 1600, height: 900 })
  await page.goto('/e2e/viz-parity/index.html?set=rows&width=720')
  for (const { name } of ROW_CHART_CASES) {
    const pair = page.locator(`[data-case="${name}"]`)
    const sides = ['reference', 'openalgo'].map((side) => pair.locator(`[data-side="${side}"]`))
    for (const side of sides) {
      await expect(side.locator('.openui-dashboard-hrow').first()).toBeVisible()
    }
    const [reference, openalgo] = sides

    expect(await columnsOf(openalgo), name).toEqual(await columnsOf(reference))
  }
})

test('a dashboard view and a data card are written in the font the app ships', async ({ page }) => {
  await page.goto('/e2e/viz-parity/index.html?set=narrow&width=560')
  const fontOf = (name: string, part: string) =>
    page
      .locator(`[data-case="${name}"] ${part}`)
      .first()
      .evaluate((node) => getComputedStyle(node).fontFamily)

  for (const part of ['.openui-dashboard-card-title', '[data-view-sources]']) {
    expect(await fontOf('dashboard-shareholding-donut', part), part).toMatch(/^"?Mona Sans/)
  }
  expect(await fontOf('dashboard-shareholding-donut', '.openui-dashboard-card-title')).toBe(
    await fontOf('data-card', '.openui-dashboard-card-title')
  )
})
