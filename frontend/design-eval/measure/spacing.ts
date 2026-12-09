import { near, type RenderInput, type Violation, violation } from './violation.ts'

const SIDES = ['top', 'right', 'bottom', 'left'] as const

/**
 * [space.scale] Every padding, vertical margin and gap is on the 4px scale.
 *
 * Horizontal margins are left out: a computed `auto` margin (centring,
 * `ml-auto`) reads as its used pixel value and cannot be told from a set one.
 */
export function spaceScale({ snapshot, standard }: RenderInput): Violation[] {
  const found: Violation[] = []
  const onScale = (value: number) => near(Math.abs(value), standard.spacingPx)
  for (const el of snapshot.elements) {
    if (el.inChart || el.tag === 'html' || el.tag === 'body') continue
    const bad: string[] = []
    el.s.padding.forEach((value, side) => {
      if (!onScale(value)) bad.push(`padding-${SIDES[side]} ${value}px`)
    })
    for (const side of [0, 2]) {
      const value = el.s.margin[side]
      if (!onScale(value)) bad.push(`margin-${SIDES[side]} ${value}px`)
    }
    const layout = el.s.display.includes('flex') || el.s.display.includes('grid')
    if (layout && el.s.rowGap !== null && !onScale(el.s.rowGap))
      bad.push(`row-gap ${el.s.rowGap}px`)
    if (layout && el.s.columnGap !== null && !onScale(el.s.columnGap))
      bad.push(`column-gap ${el.s.columnGap}px`)
    if (bad.length > 0) found.push(violation('space.scale', el, bad.join(', ')))
  }
  return found
}

/** [icon.size] Icons are 16, 20 or 24px; square marks larger than 48px are illustrations, not icons. */
export function iconSize({ snapshot, standard }: RenderInput): Violation[] {
  return snapshot.elements
    .filter((el) => el.tag === 'svg' && !el.inChart)
    .map((el) => ({ el, size: el.cssSize ?? el.box }))
    .filter(({ size }) => Math.abs(size.w - size.h) <= 0.5 && size.w <= 48)
    .filter(({ size }) => !near(size.w, standard.iconSizesPx))
    .map(({ el, size }) => violation('icon.size', el, `${size.w}px icon`))
}
