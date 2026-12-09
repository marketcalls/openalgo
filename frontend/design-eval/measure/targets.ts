import type { Box, ElementSnap } from './snapshot.ts'
import { type RenderInput, type Violation, violation } from './violation.ts'

interface Target {
  el: ElementSnap
  box: Box
}

const centre = (box: Box) => ({ x: box.x + box.w / 2, y: box.y + box.h / 2 })

function distanceToBox(point: { x: number; y: number }, box: Box): number {
  const dx = Math.max(box.x - point.x, 0, point.x - (box.x + box.w))
  const dy = Math.max(box.y - point.y, 0, point.y - (box.y + box.h))
  return Math.hypot(dx, dy)
}

function targetsOf({ snapshot, tree }: RenderInput): Target[] {
  const found: Target[] = []
  for (const el of snapshot.elements) {
    if (!el.interactive || el.inlineLink || el.disabled || el.inChart) continue
    const box = tree.visibleBox(el)
    if (box && box.w >= 2 && box.h >= 2) found.push({ el, box })
  }
  return found
}

/**
 * [target.min] A pointer target is at least 24 x 24px, or a 24px circle on its
 * centre touches no other target and no other small target's circle (WCAG 2.2 2.5.8).
 */
export function targetMin(input: RenderInput): Violation[] {
  const minimum = input.standard.targets.minPx
  const radius = minimum / 2
  const targets = targetsOf(input)
  const small = (target: Target) => target.box.w < minimum - 0.5 || target.box.h < minimum - 0.5
  const found: Violation[] = []
  for (const target of targets.filter(small)) {
    const middle = centre(target.box)
    const crowded = targets.some((other) => {
      if (other === target) return false
      if (input.tree.isAncestor(other.el, target.el) || input.tree.isAncestor(target.el, other.el))
        return false
      if (distanceToBox(middle, other.box) < radius) return true
      if (!small(other)) return false
      const there = centre(other.box)
      return Math.hypot(middle.x - there.x, middle.y - there.y) < minimum
    })
    if (crowded) {
      found.push(
        violation(
          'target.min',
          target.el,
          `${Math.round(target.box.w)} x ${Math.round(target.box.h)}px with a neighbour too close`
        )
      )
    }
  }
  return found
}

function isTouchPrimary(el: ElementSnap, input: RenderInput): boolean {
  if (el.slot === 'button' && ['default', 'buy', 'sell'].includes(el.variant ?? '')) return true
  if (/menu/i.test(el.label ?? '')) return true
  const bar = input.tree.closest(el, (node) => node.s.position === 'fixed', false)
  return (
    bar !== undefined &&
    bar.box.y > input.snapshot.height / 2 &&
    bar.box.y + bar.box.h >= input.snapshot.height - 1
  )
}

/** [target.touch] Below 768px, primary and order buttons, the bottom bar and the menu button are 44 x 44px. */
export function targetTouch(input: RenderInput): Violation[] {
  if (input.snapshot.width > input.standard.touchMaxWidth) return []
  const size = input.standard.targets.touchPrimaryPx
  return targetsOf(input)
    .filter((target) => isTouchPrimary(target.el, input))
    .filter((target) => target.box.w < size - 0.5 || target.box.h < size - 0.5)
    .map((target) =>
      violation(
        'target.touch',
        target.el,
        `${Math.round(target.box.w)} x ${Math.round(target.box.h)}px, needs ${size} x ${size}`
      )
    )
}
