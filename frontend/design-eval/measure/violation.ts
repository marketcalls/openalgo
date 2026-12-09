import type { Box, ElementSnap, Snapshot } from './snapshot.ts'
import type { Rule, Standard } from './standard.ts'
import type { Tree } from './tree.ts'

/** One element breaking one rule in one render. */
export interface Violation {
  rule: Rule
  sel: string
  box: Box
  detail: string
}

/** What every per-render measurement is handed. */
export interface RenderInput {
  snapshot: Snapshot
  tree: Tree
  standard: Standard
}

export function violation(
  rule: Rule,
  el: Pick<ElementSnap, 'sel' | 'box'>,
  detail: string
): Violation {
  return { rule, sel: el.sel, box: el.box, detail }
}

/** An element that carries text a trader reads, outside the exempt layers. */
export function readsAsText(el: ElementSnap): boolean {
  return el.text !== undefined && !el.inChart && !el.inToaster
}

export const near = (value: number, allowed: readonly number[], tolerance = 0.5): boolean =>
  allowed.some((item) => Math.abs(item - value) <= tolerance)
