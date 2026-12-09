import { colourOf, composite, contrastRatio, type Rgba } from './colour.ts'
import type { Box } from './snapshot.ts'
import type { Standard } from './standard.ts'
import { paintedLayers } from './tokens.ts'
import { type Violation, violation } from './violation.ts'

/** The parts of an element's computed style a focus indicator can change. */
export interface FocusLook {
  outlineStyle: string
  outlineWidth: number
  outlineColor: string
  shadow: string
  borderColor: string
  bg: string
}

/** One Tab stop: the element's look before it had focus and with keyboard focus, and the surface it sits on. */
export interface FocusStep {
  sel: string
  owners?: string[]
  box: Box
  before: FocusLook
  after: FocusLook
  surface: string
}

function onSurface(colour: Rgba | undefined, surface: Rgba): Rgba | undefined {
  return colour ? composite(colour, surface) : undefined
}

/** The contrast of each change keyboard focus made, against the surface or the unfocused look. */
export function indicatorContrasts(step: FocusStep): number[] {
  const surface = colourOf(step.surface) ?? { r: 1, g: 1, b: 1, a: 1 }
  const { before, after } = step
  const found: number[] = []
  const outlineNow = after.outlineStyle !== 'none' && after.outlineWidth >= 1
  const outlineChanged =
    before.outlineStyle !== after.outlineStyle ||
    before.outlineWidth !== after.outlineWidth ||
    before.outlineColor !== after.outlineColor
  if (outlineNow && outlineChanged) {
    const colour = onSurface(colourOf(after.outlineColor), surface)
    if (colour) found.push(contrastRatio(colour, surface))
  }
  const earlier = new Set(paintedLayers(before.shadow).map((layer) => JSON.stringify(layer)))
  for (const layer of paintedLayers(after.shadow)) {
    if (earlier.has(JSON.stringify(layer)) || layer.spread <= 0) continue
    const colour = onSurface(layer.colour, surface)
    if (colour) found.push(contrastRatio(colour, surface))
  }
  if (before.borderColor !== after.borderColor) {
    const colour = onSurface(colourOf(after.borderColor), surface)
    if (colour) found.push(contrastRatio(colour, surface))
  }
  if (before.bg !== after.bg) {
    const was = onSurface(colourOf(before.bg), surface)
    const now = onSurface(colourOf(after.bg), surface)
    if (was && now) found.push(contrastRatio(was, now))
  }
  return found
}

/** [focus.visible] Keyboard focus changes the element's look, and the change clears 3:1. */
export function focusVisible(steps: FocusStep[], standard: Standard): Violation[] {
  const needed = standard.contrast.focus
  const found: Violation[] = []
  for (const step of steps) {
    const contrasts = indicatorContrasts(step)
    if (contrasts.length === 0) {
      found.push(violation('focus.visible', step, 'keyboard focus changes nothing visible'))
      continue
    }
    const best = Math.max(...contrasts)
    if (best < needed - 0.005)
      found.push(
        violation('focus.visible', step, `focus indicator ${best.toFixed(2)}:1, needs ${needed}:1`)
      )
  }
  return found
}
