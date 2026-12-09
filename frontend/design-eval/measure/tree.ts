import { colourOf, composite, type Rgba } from './colour.ts'
import type { Box, ElementSnap } from './snapshot.ts'

const WHITE: Rgba = { r: 1, g: 1, b: 1, a: 1 }

export function intersect(a: Box, b: Box): Box | undefined {
  const x = Math.max(a.x, b.x)
  const y = Math.max(a.y, b.y)
  const right = Math.min(a.x + a.w, b.x + b.w)
  const bottom = Math.min(a.y + a.h, b.y + b.h)
  if (right <= x || bottom <= y) return undefined
  return { x, y, w: right - x, h: bottom - y }
}

export function area(box: Box): number {
  return box.w * box.h
}

const clips = (overflow: string): boolean => overflow !== 'visible'

/**
 * Derived facts about one render's element list that several rules need:
 * ancestry, the visible part of each box after every clipping ancestor, and
 * the colour actually painted behind each element.
 */
export class Tree {
  readonly elements: ElementSnap[]
  private readonly clipCache = new Map<number, Box | null>()
  private readonly backgroundCache = new Map<number, Rgba | null>()
  private childIndex?: Map<number, ElementSnap[]>

  constructor(elements: ElementSnap[]) {
    this.elements = elements
  }

  parent(el: ElementSnap): ElementSnap | undefined {
    return el.p >= 0 ? this.elements[el.p] : undefined
  }

  *ancestors(el: ElementSnap): Generator<ElementSnap> {
    let node = this.parent(el)
    while (node) {
      yield node
      node = this.parent(node)
    }
  }

  isAncestor(ancestor: ElementSnap, el: ElementSnap): boolean {
    for (const node of this.ancestors(el)) if (node.i === ancestor.i) return true
    return false
  }

  closest(
    el: ElementSnap,
    predicate: (node: ElementSnap) => boolean,
    includeSelf = true
  ): ElementSnap | undefined {
    if (includeSelf && predicate(el)) return el
    for (const node of this.ancestors(el)) if (predicate(node)) return node
    return undefined
  }

  children(el: ElementSnap): ElementSnap[] {
    if (!this.childIndex) {
      this.childIndex = new Map()
      for (const item of this.elements) {
        const list = this.childIndex.get(item.p) ?? []
        list.push(item)
        this.childIndex.set(item.p, list)
      }
    }
    return this.childIndex.get(el.i) ?? []
  }

  descendants(el: ElementSnap): ElementSnap[] {
    const found: ElementSnap[] = []
    const stack = [...this.children(el)]
    while (stack.length > 0) {
      const node = stack.pop() as ElementSnap
      found.push(node)
      stack.push(...this.children(node))
    }
    return found
  }

  /** The area the element's ancestors let it paint into; null when they clip it away entirely. */
  clipOf(el: ElementSnap): Box | null {
    const cached = this.clipCache.get(el.i)
    if (cached !== undefined) return cached
    const parent = this.parent(el)
    let clip: Box | null = { x: -1e7, y: -1e7, w: 2e7, h: 2e7 }
    if (parent && !(el.s.position === 'fixed')) {
      const outer = this.clipOf(parent)
      if (outer === null) clip = null
      else {
        clip = outer
        const box = parent.box
        if (clips(parent.s.overflowX))
          clip = intersect(clip, { x: box.x, y: clip.y, w: box.w, h: clip.h }) ?? null
        if (clip && clips(parent.s.overflowY))
          clip = intersect(clip, { x: clip.x, y: box.y, w: clip.w, h: box.h }) ?? null
      }
    }
    this.clipCache.set(el.i, clip)
    return clip
  }

  /** The visible part of the element's box. */
  visibleBox(el: ElementSnap): Box | undefined {
    const clip = this.clipOf(el)
    return clip ? intersect(el.box, clip) : undefined
  }

  /** The visible part of the element's own text, clipped by its own overflow too. */
  visibleText(el: ElementSnap): Box | undefined {
    if (!el.textBox) return undefined
    let clip = this.clipOf(el) ?? undefined
    if (!clip) return undefined
    if (clips(el.s.overflowX))
      clip = intersect(clip, { x: el.box.x, y: clip.y, w: el.box.w, h: clip.h })
    if (clip && clips(el.s.overflowY))
      clip = intersect(clip, { x: clip.x, y: el.box.y, w: clip.w, h: el.box.h })
    return clip ? intersect(el.textBox, clip) : undefined
  }

  /** The opaque colour painted behind the element's content; undefined over an image or gradient. */
  background(el: ElementSnap): Rgba | undefined {
    const cached = this.backgroundCache.get(el.i)
    if (cached !== undefined) return cached ?? undefined
    let result: Rgba | null
    if (el.s.bgImage) result = null
    else {
      const own = colourOf(el.s.bg)
      const parent = this.parent(el)
      const below = parent ? this.background(parent) : WHITE
      if (own && own.a >= 0.999) result = { ...own, a: 1 }
      else if (!below) result = null
      else result = own && own.a > 0 ? composite(own, below) : below
    }
    this.backgroundCache.set(el.i, result)
    return result ?? undefined
  }

  /** The background behind the element, not counting its own fill: the surface it sits on. */
  surface(el: ElementSnap): Rgba | undefined {
    const parent = this.parent(el)
    return parent ? this.background(parent) : WHITE
  }

  /** Whether the element is part of a disabled control, which the contrast rules exempt. */
  inDisabled(el: ElementSnap): boolean {
    return this.closest(el, (node) => node.disabled) !== undefined
  }

  cellOf(el: ElementSnap): ElementSnap | undefined {
    return this.closest(el, (node) => node.cell !== undefined)
  }
}
