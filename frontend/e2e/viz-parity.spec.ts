import { expect, type Locator, test } from '@playwright/test'
import { CHART_CASES } from './viz-parity/cases'
import { DASHBOARD_CASES } from './viz-parity/dashboardCases'
import { VIEW_DASHBOARD_CASES } from './viz-parity/viewDashboardCases'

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
