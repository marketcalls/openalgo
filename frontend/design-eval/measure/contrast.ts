import { colourOf, composite, contrastRatio, type Rgba } from './colour.ts'
import type { ElementSnap } from './snapshot.ts'
import type { Standard } from './standard.ts'
import type { Tree } from './tree.ts'
import { type RenderInput, readsAsText, type Violation, violation } from './violation.ts'

export function isLargeText(el: ElementSnap, standard: Standard): boolean {
  const { regular, bold, boldWeight } = standard.largeTextPx
  return (
    el.s.fontSize >= regular - 0.01 ||
    (el.s.fontSize >= bold - 0.01 && el.s.fontWeight >= boldWeight)
  )
}

/** The colour a foreground paints over `bg` once its alpha and the element's opacity are applied. */
export function painted(foreground: Rgba, bg: Rgba, opacity: number): Rgba {
  return composite({ ...foreground, a: foreground.a * opacity }, bg)
}

/** [contrast.text] Text and placeholders clear 4.5:1, large text 3:1, against what is behind them. */
export function contrastText({ snapshot, tree, standard }: RenderInput): Violation[] {
  const found: Violation[] = []
  for (const el of snapshot.elements) {
    if (tree.inDisabled(el)) continue
    const bg = tree.background(el)
    if (!bg) continue
    if (readsAsText(el)) {
      const fg = colourOf(el.s.color)
      if (fg) {
        const ratio = contrastRatio(painted(fg, bg, el.s.opacity), bg)
        const needed = isLargeText(el, standard)
          ? standard.contrast.largeText
          : standard.contrast.text
        if (ratio < needed - 0.005) {
          found.push(
            violation(
              'contrast.text',
              el,
              `"${el.text?.slice(0, 30)}" ${ratio.toFixed(2)}:1, needs ${needed}:1`
            )
          )
        }
      }
    }
    if (el.placeholder) {
      const fg = colourOf(el.placeholder)
      if (fg) {
        const ratio = contrastRatio(painted(fg, bg, el.s.opacity), bg)
        if (ratio < standard.contrast.text - 0.005) {
          found.push(
            violation(
              'contrast.text',
              el,
              `placeholder ${ratio.toFixed(2)}:1, needs ${standard.contrast.text}:1`
            )
          )
        }
      }
    }
  }
  return found
}

const EDGED_SLOTS = new Set(['input', 'textarea', 'select-trigger', 'checkbox', 'switch'])

function isEdgedControl(el: ElementSnap): boolean {
  if (EDGED_SLOTS.has(el.slot ?? '')) return true
  if (el.slot === 'button' && el.variant === 'outline') return true
  if (el.tag === 'select' || el.tag === 'textarea') return true
  return el.tag === 'input' && !el.slot
}

/** The strongest contrast the control's edge or fill makes against the surface beside it. */
function edgeContrast(el: ElementSnap, surface: Rgba): number {
  let best = 1
  el.s.borderWidth.forEach((width, side) => {
    if (width <= 0) return
    const colour = colourOf(el.s.borderColor[side])
    if (colour)
      best = Math.max(best, contrastRatio(painted(colour, surface, el.s.opacity), surface))
  })
  const fill = colourOf(el.s.bg)
  if (fill && fill.a > 0 && !el.s.bgImage)
    best = Math.max(best, contrastRatio(painted(fill, surface, el.s.opacity), surface))
  return best
}

function iconOnlyControl(el: ElementSnap, tree: Tree): ElementSnap | undefined {
  const control = tree.closest(el, (node) => node.interactive, false)
  if (!control || control.text) return undefined
  return tree.descendants(control).some((node) => node.text) ? undefined : control
}

/**
 * [contrast.non-text] The edges of fields, checkboxes, switches and outline
 * buttons, and the icons of icon-only controls, clear 3:1 against the surface beside them.
 */
export function contrastNonText({ snapshot, tree, standard }: RenderInput): Violation[] {
  const needed = standard.contrast.nonText
  const found: Violation[] = []
  for (const el of snapshot.elements) {
    if (el.inChart || tree.inDisabled(el)) continue
    if (isEdgedControl(el)) {
      const surface = tree.surface(el)
      if (!surface) continue
      const ratio = edgeContrast(el, surface)
      if (ratio < needed - 0.005)
        found.push(
          violation('contrast.non-text', el, `edge ${ratio.toFixed(2)}:1, needs ${needed}:1`)
        )
    } else if (el.tag === 'svg' && iconOnlyControl(el, tree)) {
      const bg = tree.background(el)
      const fg = colourOf(el.s.color)
      if (!bg || !fg) continue
      const ratio = contrastRatio(painted(fg, bg, el.s.opacity), bg)
      if (ratio < needed - 0.005)
        found.push(
          violation('contrast.non-text', el, `icon ${ratio.toFixed(2)}:1, needs ${needed}:1`)
        )
    }
  }
  return found
}
