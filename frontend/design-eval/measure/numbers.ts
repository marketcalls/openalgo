import { colourOf, type Rgba, sameRgb, toOklch } from './colour.ts'
import type { ElementSnap } from './snapshot.ts'
import { type RenderInput, readsAsText, type Violation, violation } from './violation.ts'

export interface Figure {
  sign: '+' | '-' | ''
  value: number
  decimals: number
  currency: boolean
  unit: string
}

const FIGURE =
  /^([+\-−]?)\s*(₹?)\s*([+\-−]?)\s*(\d{1,3}(?:,\d{2,3})+|\d+)(?:\.(\d+))?\s*(%|L|Cr|K|x)?$/

/** Reads a displayed figure such as `+₹1,23,456.50`, `-2.35%` or `4.4L`; undefined when the text is not one. */
export function parseFigure(text: string): Figure | undefined {
  const match = FIGURE.exec(text.trim())
  if (!match) return undefined
  const [, leading, currency, inner, digits, fraction = '', unit = ''] = match
  if (leading && inner) return undefined
  const rawSign = leading || inner
  const sign = rawSign === '+' ? '+' : rawSign ? '-' : ''
  const magnitude = Number(`${digits.replaceAll(',', '')}.${fraction || '0'}`)
  return {
    sign,
    value: sign === '-' ? -magnitude : magnitude,
    decimals: fraction.length,
    currency: currency === '₹',
    unit,
  }
}

export type SignHue = 'green' | 'red' | 'neutral'

/** Whether a colour reads as a gain (green), a loss (red) or neither. */
export function signHue(colour: Rgba): SignHue {
  const { c, h } = toOklch(colour)
  if (c < 0.06) return 'neutral'
  if (h >= 115 && h <= 175) return 'green'
  if (h <= 35 || h >= 330) return 'red'
  return 'neutral'
}

function hasTabularFigures(el: ElementSnap): boolean {
  return el.s.fontVariantNumeric.includes('tabular-nums') || /"tnum"/.test(el.s.fontFeatureSettings)
}

function figures(input: RenderInput): { el: ElementSnap; figure: Figure }[] {
  const found: { el: ElementSnap; figure: Figure }[] = []
  for (const el of input.snapshot.elements) {
    if (!readsAsText(el) || !el.text) continue
    const figure = parseFigure(el.text)
    if (figure) found.push({ el, figure })
  }
  return found
}

/** [number.tabular] Figures in tables and KPI tiles use tabular figures. */
export function numberTabular(input: RenderInput): Violation[] {
  return figures(input)
    .filter(({ el }) => input.tree.cellOf(el) !== undefined || el.s.fontSize >= 24)
    .filter(({ el }) => !hasTabularFigures(el))
    .map(({ el }) => violation('number.tabular', el, `"${el.text}" without tabular figures`))
}

function contentRight(el: ElementSnap): number {
  return el.box.x + el.box.w - el.s.padding[1] - el.s.borderWidth[1]
}

/** [number.align] Numeric columns are right-aligned, their header included. */
export function numberAlign(input: RenderInput): Violation[] {
  const found: Violation[] = []
  const numericColumns = new Map<string, number>()
  for (const { el } of figures(input)) {
    const cell = input.tree.cellOf(el)
    if (!cell || cell.cell !== 'td' || !el.textBox) continue
    const table = input.tree.closest(
      cell,
      (node) => node.tag === 'table' || node.role === 'table' || node.role === 'grid'
    )
    numericColumns.set(`${table?.i ?? -1}:${Math.round(cell.box.x)}`, cell.box.w)
    if (contentRight(cell) - (el.textBox.x + el.textBox.w) > 2) {
      found.push(violation('number.align', el, `"${el.text}" is not right-aligned in its column`))
    }
  }
  for (const head of input.snapshot.elements.filter((el) => el.cell === 'th')) {
    const table = input.tree.closest(
      head,
      (node) => node.tag === 'table' || node.role === 'table' || node.role === 'grid'
    )
    if (!numericColumns.has(`${table?.i ?? -1}:${Math.round(head.box.x)}`)) continue
    const label = [head, ...input.tree.descendants(head)]
      .filter((node) => node.textBox)
      .sort((a, b) => b.i - a.i)[0]
    if (label?.textBox && contentRight(head) - (label.textBox.x + label.textBox.w) > 2) {
      found.push(
        violation(
          'number.align',
          head,
          `header "${label.text}" of a numeric column is not right-aligned`
        )
      )
    }
  }
  return found
}

function signBeside(el: ElementSnap, input: RenderInput): '+' | '-' | '' {
  const parent = input.tree.parent(el)
  if (!parent) return ''
  for (const sibling of input.tree.children(parent)) {
    if (sibling === el || !sibling.text || sibling.box.x >= el.box.x) continue
    if (sibling.text === '+') return '+'
    if (sibling.text === '-' || sibling.text === '−') return '-'
  }
  return ''
}

/**
 * [pnl.sign] A figure coloured as a gain or a loss carries its sign, uses the
 * `profit` or `loss` token, and a zero is not coloured at all.
 */
export function pnlSign(input: RenderInput): Violation[] {
  const profit = input.snapshot.tokens.profit ? colourOf(input.snapshot.tokens.profit) : undefined
  const loss = input.snapshot.tokens.loss ? colourOf(input.snapshot.tokens.loss) : undefined
  const found: Violation[] = []
  for (const { el, figure } of figures(input)) {
    const colour = colourOf(el.s.color)
    if (!colour) continue
    const hue = signHue(colour)
    if (hue === 'neutral') continue
    const sign = figure.sign || signBeside(el, input)
    const problems: string[] = []
    if (figure.value === 0) problems.push('a zero is coloured')
    else if (hue === 'green' && sign !== '+') problems.push('a gain without its + sign')
    else if (hue === 'red' && sign !== '-') problems.push('a loss without its - sign')
    const token = hue === 'green' ? profit : loss
    if (!token) problems.push(`no ${hue === 'green' ? 'profit' : 'loss'} token to colour it with`)
    else if (!sameRgb(colour, token))
      problems.push(`colour is not the ${hue === 'green' ? 'profit' : 'loss'} token`)
    if (problems.length > 0)
      found.push(violation('pnl.sign', el, `"${el.text}": ${problems.join(', ')}`))
  }
  return found
}

/** [density.rows] At 1440 x 900 a trading table shows its minimum of rows without scrolling the page. */
export function densityRows(input: RenderInput, minimum: number): Violation[] {
  const { snapshot } = input
  const bodies = snapshot.elements.filter((el) => el.tag === 'tbody' || el.slot === 'table-body')
  const rows = snapshot.elements.filter(
    (el) =>
      (el.tag === 'tr' || el.role === 'row') &&
      bodies.some((body) => input.tree.isAncestor(body, el))
  )
  const visible = rows.filter((row) => row.box.y + row.box.h <= snapshot.height + 0.5).length
  if (visible >= minimum) return []
  const first = rows[0] ?? {
    sel: 'main',
    box: { x: 0, y: 0, w: snapshot.width, h: snapshot.height },
  }
  return [
    violation(
      'density.rows',
      first,
      `${visible} of ${rows.length} rows visible at ${snapshot.width} x ${snapshot.height}, needs ${minimum}`
    ),
  ]
}
