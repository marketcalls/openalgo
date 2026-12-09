import type { Box, ElementSnap } from './snapshot.ts'
import { area, intersect, type Tree } from './tree.ts'
import { type RenderInput, readsAsText, type Violation, violation, wholePage } from './violation.ts'

const SCROLLS = new Set(['auto', 'scroll'])
const MIN_OVERLAP_PX = 4
const MIN_OVERLAP_SHARE = 0.15
const BADGE_MAX_PX = 24

/** [layout.scroll] The page never scrolls sideways; the boxes that stick out are named. */
export function layoutScroll({ snapshot, tree }: RenderInput): Violation[] {
  const limit = snapshot.docClientWidth
  if (snapshot.docScrollWidth <= limit + 1) return []
  const sticking = snapshot.elements.filter((el) => {
    const visible = tree.visibleBox(el)
    return visible !== undefined && visible.x + visible.w > limit + 1 && !el.fixed
  })
  const outermost = sticking.filter((el) => !sticking.some((other) => other.i === el.p))
  const culprits = outermost.length > 0 ? outermost.slice(0, 3) : []
  const detail = `page is ${snapshot.docScrollWidth}px wide in a ${limit}px window`
  if (culprits.length === 0) {
    return [
      violation(
        'layout.scroll',
        {
          ...wholePage(snapshot),
          sel: 'html',
          box: { x: 0, y: 0, w: snapshot.docScrollWidth, h: snapshot.height },
        },
        detail
      ),
    ]
  }
  return culprits.map((el) =>
    violation(
      'layout.scroll',
      el,
      `${detail}; this box ends at ${Math.round(el.box.x + el.box.w)}px`
    )
  )
}

/** The nearest ancestor (or the element) whose overflow cuts the element's text, if any. */
function cutter(el: ElementSnap, text: Box, tree: Tree): ElementSnap | undefined {
  return tree.closest(el, (node) => {
    const cutsX =
      node.s.overflowX !== 'visible' &&
      (text.x < node.box.x - 1 || text.x + text.w > node.box.x + node.box.w + 1)
    const cutsY =
      node.s.overflowY !== 'visible' &&
      (text.y < node.box.y - 1 || text.y + text.h > node.box.y + node.box.h + 1)
    return cutsX || cutsY
  })
}

/**
 * [layout.overflow] No text is clipped or spills out of its box. Text cut by a
 * scrolling container can be scrolled to; text cut with an ellipsis must carry
 * its full text in a `title`; text cut any other way is lost.
 */
export function layoutOverflow({ snapshot, tree }: RenderInput): Violation[] {
  const found: Violation[] = []
  for (const el of snapshot.elements) {
    if (!readsAsText(el) || !el.textBox) continue
    const visible = tree.visibleText(el)
    const text = el.textBox
    if (visible && (visible.w < text.w - 1 || visible.h < text.h - 1)) {
      const by = cutter(el, text, tree)
      if (by && (SCROLLS.has(by.s.overflowX) || SCROLLS.has(by.s.overflowY))) continue
      const ellipsis = el.s.textOverflow === 'ellipsis' || by?.s.textOverflow === 'ellipsis'
      if (ellipsis && !el.title) {
        found.push(
          violation(
            'layout.overflow',
            el,
            `"${el.text?.slice(0, 40)}" is truncated without a title`
          )
        )
      } else if (!ellipsis) {
        found.push(
          violation(
            'layout.overflow',
            el,
            `"${el.text?.slice(0, 40)}" is clipped by ${by?.sel ?? 'an ancestor'}`
          )
        )
      }
      continue
    }
    const block =
      !el.s.display.startsWith('inline') ||
      el.s.display === 'inline-block' ||
      el.s.display === 'inline-flex'
    if (block && el.s.overflowX === 'visible' && text.x + text.w > el.box.x + el.box.w + 1) {
      found.push(
        violation(
          'layout.overflow',
          el,
          `"${el.text?.slice(0, 40)}" runs ${Math.round(text.x + text.w - el.box.x - el.box.w)}px out of its box`
        )
      )
    }
  }
  return found
}

interface Piece {
  el: ElementSnap
  box: Box
}

/** Inline text that wraps has a bounding box across both lines, which is not where its glyphs are. */
function wrapsInline(el: ElementSnap): boolean {
  return (el.textLines ?? 1) > 1 && el.s.display.startsWith('inline')
}

function isBadge(el: ElementSnap): boolean {
  return el.s.position === 'absolute' && el.box.w <= BADGE_MAX_PX && el.box.h <= BADGE_MAX_PX
}

/** [layout.overlap] No two pieces of text or controls overlap, except a small badge on its anchor. */
export function layoutOverlap({ snapshot, tree }: RenderInput): Violation[] {
  const pieces: Piece[] = []
  for (const el of snapshot.elements) {
    if (el.fixed || el.inChart || el.inToaster || isBadge(el) || wrapsInline(el)) continue
    const box = readsAsText(el)
      ? tree.visibleText(el)
      : el.interactive
        ? tree.visibleBox(el)
        : undefined
    if (box && box.w >= 2 && box.h >= 2) pieces.push({ el, box })
  }
  pieces.sort((a, b) => a.box.x - b.box.x)
  const found: Violation[] = []
  const reported = new Set<string>()
  for (let a = 0; a < pieces.length; a += 1) {
    const first = pieces[a]
    for (let b = a + 1; b < pieces.length && pieces[b].box.x < first.box.x + first.box.w; b += 1) {
      const second = pieces[b]
      const shared = intersect(first.box, second.box)
      if (!shared || shared.w < MIN_OVERLAP_PX || shared.h < MIN_OVERLAP_PX) continue
      if (area(shared) < MIN_OVERLAP_SHARE * Math.min(area(first.box), area(second.box))) continue
      if (tree.isAncestor(first.el, second.el) || tree.isAncestor(second.el, first.el)) continue
      const pair = `${first.el.i}:${second.el.i}`
      if (reported.has(pair)) continue
      reported.add(pair)
      found.push({
        rule: 'layout.overlap',
        sel: first.el.sel,
        owners: first.el.owners,
        box: shared,
        detail: `${describe(first.el)} overlaps ${describe(second.el)}`,
      })
    }
  }
  return found
}

function describe(el: ElementSnap): string {
  return el.text ? `"${el.text.slice(0, 30)}"` : el.label ? `[${el.label}]` : el.sel
}

const BLOCK_SLOTS = new Set(['card'])

/**
 * [layout.align] Cards side by side share their top edge, and a table inside a
 * card starts its text where the card's header does.
 */
export function layoutAlign({ snapshot, tree }: RenderInput): Violation[] {
  const found: Violation[] = []
  for (const container of snapshot.elements) {
    const display = container.s.display
    if (
      !display.includes('grid') &&
      !(display.includes('flex') && !container.s.flexDirection.startsWith('column'))
    )
      continue
    const cards = tree.children(container).filter((child) => BLOCK_SLOTS.has(child.slot ?? ''))
    for (let i = 0; i < cards.length; i += 1) {
      for (let j = i + 1; j < cards.length; j += 1) {
        const [a, b] = [cards[i], cards[j]]
        const sameRow = a.box.y < b.box.y + b.box.h && b.box.y < a.box.y + a.box.h
        if (sameRow && Math.abs(a.box.y - b.box.y) > 1) {
          found.push(
            violation(
              'layout.align',
              b,
              `top ${Math.round(b.box.y)} beside a card at ${Math.round(a.box.y)}`
            )
          )
        }
      }
    }
  }
  for (const card of snapshot.elements.filter((el) => el.slot === 'card')) {
    const inside = tree.descendants(card).sort((a, b) => a.i - b.i)
    const header = inside.find((el) => el.slot === 'card-header')
    const heads = inside.filter((el) => el.cell === 'th')
    const head = heads.sort((a, b) => a.box.x - b.box.x)[0]
    if (!header || !head) continue
    const headerEdge = header.box.x + header.s.padding[3]
    const tableEdge = head.box.x + head.s.padding[3]
    if (Math.abs(headerEdge - tableEdge) > 1) {
      found.push(
        violation(
          'layout.align',
          head,
          `table text starts ${Math.round(tableEdge - headerEdge)}px from the card header's`
        )
      )
    }
  }
  return found
}
