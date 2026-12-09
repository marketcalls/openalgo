import type { ElementSnap } from './snapshot.ts'
import { near, type RenderInput, readsAsText, type Violation, violation } from './violation.ts'

/** The first family of a computed `font-family`, unquoted. */
export function firstFamily(fontFamily: string): string {
  return (fontFamily.split(',')[0] ?? '').trim().replace(/^["']|["']$/g, '')
}

/** How many lines the element's own text occupies. */
export function lineCount(el: ElementSnap): number {
  if (!el.textBox) return 0
  const line = el.s.lineHeight ?? el.s.fontSize * 1.2
  return Math.max(1, Math.round(el.textBox.h / line))
}

function textElements({ snapshot }: RenderInput): ElementSnap[] {
  return snapshot.elements.filter(readsAsText)
}

/** [type.min] and [type.scale]: every text size is one of the six, and none is below 12px. */
export function typeSizes(input: RenderInput): Violation[] {
  const { standard, snapshot } = input
  const display = standard.displayRoutes.includes(snapshot.route)
  const found: Violation[] = []
  for (const el of textElements(input)) {
    const size = el.s.fontSize
    if (size < standard.minFontPx - 0.25) found.push(violation('type.min', el, `${size}px`))
    const onScale =
      near(size, standard.typeScalePx, 0.25) ||
      (display && near(size, standard.displaySizesPx, 0.25))
    if (!onScale) found.push(violation('type.scale', el, `${size}px`))
  }
  return found
}

/** [type.sizes-per-view] A view uses at most five of the six sizes. */
export function sizesPerView(input: RenderInput): Violation[] {
  const sizes = new Set(textElements(input).map((el) => Math.round(el.s.fontSize * 4) / 4))
  if (sizes.size <= input.standard.maxDistinctSizesPerView) return []
  const sorted = [...sizes].sort((a, b) => a - b)
  return [
    violation(
      'type.sizes-per-view',
      { sel: 'body', box: { x: 0, y: 0, w: input.snapshot.width, h: input.snapshot.height } },
      `${sizes.size} sizes: ${sorted.join(', ')}px`
    ),
  ]
}

/** [type.weight] Text is 400, 500 or 600. */
export function typeWeight(input: RenderInput): Violation[] {
  return textElements(input)
    .filter((el) => !input.standard.weights.includes(el.s.fontWeight))
    .map((el) => violation('type.weight', el, `weight ${el.s.fontWeight}`))
}

/** [type.leading] Line height is 1.0 to 1.75 times the size, and at least 1.4 on wrapped text. */
export function typeLeading(input: RenderInput): Violation[] {
  const { minRatio, maxRatio, proseMinRatio } = input.standard.lineHeight
  const found: Violation[] = []
  for (const el of textElements(input)) {
    if (el.s.lineHeight === null || el.s.fontSize === 0) continue
    const ratio = el.s.lineHeight / el.s.fontSize
    if (ratio < minRatio - 0.01 || ratio > maxRatio + 0.01) {
      found.push(violation('type.leading', el, `line height ${ratio.toFixed(2)}`))
    } else if (lineCount(el) >= 2 && ratio < proseMinRatio - 0.01) {
      found.push(violation('type.leading', el, `wrapped text at line height ${ratio.toFixed(2)}`))
    }
  }
  return found
}

/** [type.family] Text is set in the system sans or the system mono stack. */
export function typeFamily(input: RenderInput): Violation[] {
  const allowed = new Set([
    ...input.standard.fontFamilies.sans,
    ...input.standard.fontFamilies.mono,
  ])
  return textElements(input)
    .filter((el) => !allowed.has(firstFamily(el.s.fontFamily)))
    .map((el) => violation('type.family', el, firstFamily(el.s.fontFamily)))
}

const PROSE_TAGS = new Set(['p', 'li', 'blockquote', 'dd'])

/** [type.measure] A wrapped prose line is at most about 80 characters, taken as 0.5em each. */
export function typeMeasure(input: RenderInput): Violation[] {
  const limit = input.standard.proseMaxCh * 0.5
  return textElements(input)
    .filter(
      (el) =>
        PROSE_TAGS.has(el.tag) &&
        lineCount(el) >= 2 &&
        el.textBox &&
        el.textBox.w > limit * el.s.fontSize * 1.02
    )
    .map((el) =>
      violation(
        'type.measure',
        el,
        `line about ${Math.round(((el.textBox?.w ?? 0) / el.s.fontSize) * 2)} characters`
      )
    )
}
