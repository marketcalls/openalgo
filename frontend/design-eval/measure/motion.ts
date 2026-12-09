import type { RunningAnimation } from './snapshot.ts'
import { type RenderInput, type Violation, violation } from './violation.ts'

/**
 * [motion.duration] A transition or a one-off animation lasts 100 to 300ms.
 * Continuous indicators (a spinner, a live dot, a skeleton's pulse) repeat
 * forever and are exempt.
 */
export function motionDuration({ snapshot, standard }: RenderInput): Violation[] {
  const { min, max } = standard.motionMs
  const off = (ms: number) => ms > 0 && (ms < min - 0.5 || ms > max + 0.5)
  const found: Violation[] = []
  for (const el of snapshot.elements) {
    if (el.inChart) continue
    const bad: string[] = []
    const properties = el.s.transitionProperty.split(',').map((item) => item.trim())
    el.s.transitionDuration.forEach((ms, index) => {
      if (off(ms)) bad.push(`transition ${properties[index % properties.length]} ${ms}ms`)
    })
    if (el.s.animationName !== 'none' && el.s.animationIterationCount !== 'infinite') {
      for (const ms of el.s.animationDuration)
        if (off(ms)) bad.push(`animation ${el.s.animationName} ${ms}ms`)
    }
    if (bad.length > 0) found.push(violation('motion.duration', el, [...new Set(bad)].join(', ')))
  }
  return found
}

const FADE = new Set(['opacity'])

/** Why one animation running under `prefers-reduced-motion: reduce` breaks the rule, or undefined. */
export function reducedMotionProblem(
  animation: RunningAnimation,
  fadeMaxMs: number
): string | undefined {
  if (animation.infinite) return `${animation.name} keeps moving`
  const moving = animation.properties.filter((property) => !FADE.has(property))
  if (moving.length > 0) return `${animation.name} animates ${moving.join(', ')}`
  if (animation.durationMs > fadeMaxMs + 0.5)
    return `${animation.name} fades for ${animation.durationMs}ms`
  return undefined
}

/** [motion.reduced] Under reduced motion nothing moves; only fades of at most 150ms remain. */
export function motionReduced(animations: RunningAnimation[], fadeMaxMs: number): Violation[] {
  const found: Violation[] = []
  for (const animation of animations) {
    const problem = reducedMotionProblem(animation, fadeMaxMs)
    if (problem) found.push(violation('motion.reduced', animation, problem))
  }
  return found
}
