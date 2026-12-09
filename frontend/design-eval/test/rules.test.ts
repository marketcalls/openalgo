import { describe, expect, it } from 'vitest'
import { actionPrimary } from '../measure/actions.ts'
import { contrastNonText, contrastText } from '../measure/contrast.ts'
import { layoutAlign, layoutOverflow, layoutOverlap, layoutScroll } from '../measure/layout.ts'
import { iconSize, spaceScale } from '../measure/spacing.ts'
import { targetMin, targetTouch } from '../measure/targets.ts'
import { colourToken, layerScale, radiusScale, shadowScale } from '../measure/tokens.ts'
import { sizesPerView, typeFamily, typeLeading, typeSizes, typeWeight } from '../measure/type.ts'
import { box, INK, input, page, WHITE } from './snap.ts'

const rules = (violations: { rule: string }[]) => violations.map((item) => item.rule)

describe('tokens', () => {
  it('flags a colour that is no token', () => {
    const snap = page([
      { text: 'ok', s: { color: INK } },
      { text: 'green', s: { color: 'rgb(22, 163, 74)' } },
    ])
    const found = colourToken(input(snap))
    expect(found).toHaveLength(1)
    expect(found[0].sel).toBe('el2')
  })

  it('accepts radii on the scale and pills, not 10px', () => {
    const snap = page([
      { s: { radius: [8, 8, 8, 8] } },
      { box: box(0, 0, 60, 24), s: { radius: [33554400, 33554400, 33554400, 33554400] } },
      { box: box(0, 0, 100, 40), s: { radius: [10, 10, 10, 10] } },
    ])
    expect(radiusScale(input(snap)).map((item) => item.sel)).toEqual(['el3'])
  })

  it('accepts elevation layers and focus rings, not glows', () => {
    const snap = page([
      { s: { shadow: 'rgba(0, 0, 0, 0.1) 0px 1px 3px 0px, rgba(0, 0, 0, 0.1) 0px 1px 2px -1px' } },
      { s: { shadow: 'oklab(0.708 0 0 / 0.5) 0px 0px 0px 3px' } },
      { s: { shadow: 'rgba(59, 130, 246, 0.5) 0px 0px 20px 0px' } },
    ])
    expect(shadowScale(input(snap)).map((item) => item.sel)).toEqual(['el3'])
  })

  it('accepts layers on the scale only', () => {
    const snap = page([
      { s: { position: 'fixed', zIndex: 50 } },
      { s: { position: 'relative', zIndex: 9999 } },
      { inToaster: true, s: { position: 'fixed', zIndex: 999999 } },
    ])
    expect(layerScale(input(snap)).map((item) => item.sel)).toEqual(['el2'])
  })
})

describe('type', () => {
  it('flags sizes below 12px and off the scale', () => {
    const snap = page([
      { text: 'a', s: { fontSize: 14 } },
      { text: 'b', s: { fontSize: 10 } },
      { text: 'c', s: { fontSize: 13 } },
    ])
    expect(rules(typeSizes(input(snap)))).toEqual(['type.min', 'type.scale', 'type.scale'])
  })

  it('allows display sizes on public pages only', () => {
    const big = [{ text: 'Hero', s: { fontSize: 48, lineHeight: 48 } }]
    expect(typeSizes(input(page(big, { route: '/' })))).toHaveLength(0)
    expect(typeSizes(input(page(big, { route: '/dashboard' })))).toHaveLength(1)
  })

  it('counts the sizes in one view', () => {
    const sizes = [12, 14, 16, 18, 24, 30].map((fontSize) => ({ text: 'x', s: { fontSize } }))
    expect(sizesPerView(input(page(sizes)))).toHaveLength(1)
    expect(sizesPerView(input(page(sizes.slice(1))))).toHaveLength(0)
  })

  it('flags bold, tight wrapped text and other families', () => {
    const snap = page([
      { text: 'Title', s: { fontWeight: 700 } },
      { text: 'wrapped line', textBox: box(0, 0, 100, 40), s: { fontSize: 16, lineHeight: 20 } },
      { text: 'serif', s: { fontFamily: 'Georgia, serif' } },
      { text: 'mono', s: { fontFamily: 'ui-monospace, monospace' } },
    ])
    expect(typeWeight(input(snap)).map((item) => item.sel)).toEqual(['el1'])
    expect(typeLeading(input(snap)).map((item) => item.sel)).toEqual(['el2'])
    expect(typeFamily(input(snap)).map((item) => item.sel)).toEqual(['el3'])
  })
})

describe('spacing and icons', () => {
  it('flags padding, vertical margin and gaps off the 4px scale', () => {
    const snap = page([
      { s: { padding: [8, 16, 8, 16], display: 'flex', columnGap: 8, rowGap: 8 } },
      { s: { padding: [6, 12, 6, 12] } },
      { s: { margin: [0, 312, 10, 312] } },
      { s: { display: 'flex', columnGap: 6, rowGap: 6 } },
    ])
    expect(spaceScale(input(snap)).map((item) => item.sel)).toEqual(['el2', 'el3', 'el4'])
  })

  it('flags icons that are not 16, 20 or 24px', () => {
    const snap = page([
      { tag: 'svg', box: box(0, 0, 16, 16) },
      { tag: 'svg', box: box(0, 0, 14, 14) },
      { tag: 'svg', box: box(0, 0, 120, 40) },
    ])
    expect(iconSize(input(snap)).map((item) => item.sel)).toEqual(['el2'])
  })

  it('sizes a spinning icon by its CSS size, not its rotated box', () => {
    const snap = page([
      { tag: 'svg', box: box(0, 0, 22.6, 22.6), cssSize: { w: 16, h: 16 } },
      { tag: 'svg', box: box(0, 0, 45.2, 45.2), cssSize: { w: 32, h: 32 } },
    ])
    expect(iconSize(input(snap)).map((item) => item.detail)).toEqual(['32px icon'])
  })
})

describe('layout', () => {
  it('names the box that makes the page scroll sideways', () => {
    const snap = page([{ box: box(0, 100, 1600, 40) }], { docScrollWidth: 1600 })
    const found = layoutScroll(input(snap))
    expect(found).toHaveLength(1)
    expect(found[0].sel).toBe('el1')
    expect(layoutScroll(input(page([{ box: box(0, 0, 1200, 40) }])))).toHaveLength(0)
  })

  it('tells truncation with a title from clipping', () => {
    const cut = { overflowX: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }
    const snap = page([
      {
        text: 'BANKNIFTY30DEC2554000CE',
        box: box(0, 0, 80, 20),
        textBox: box(0, 0, 180, 20),
        title: 'BANKNIFTY30DEC2554000CE',
        s: cut,
      },
      {
        text: 'BANKNIFTY30DEC2554000CE',
        box: box(0, 30, 80, 20),
        textBox: box(0, 30, 180, 20),
        s: cut,
      },
      {
        text: 'Clipped words',
        box: box(0, 60, 80, 20),
        textBox: box(0, 60, 180, 20),
        s: { overflowX: 'hidden' },
      },
      { text: 'Spills over', box: box(0, 90, 80, 20), textBox: box(0, 90, 120, 20) },
    ])
    const found = layoutOverflow(input(snap))
    expect(found.map((item) => item.sel)).toEqual(['el2', 'el3', 'el4'])
  })

  it('lets a scrolling container cut its text', () => {
    const snap = page([
      { box: box(0, 0, 200, 100), s: { overflowY: 'auto', overflowX: 'auto' } },
      { p: 1, text: 'row 9', box: box(0, 90, 200, 20), textBox: box(0, 90, 40, 20) },
    ])
    expect(layoutOverflow(input(snap))).toHaveLength(0)
  })

  it('flags text drawn over text, not a badge on its anchor', () => {
    const snap = page([
      { text: 'NIFTY 24,812.35', textBox: box(10, 10, 120, 18) },
      { text: 'BANKNIFTY 53,912.10', textBox: box(20, 12, 140, 18) },
      {
        text: '3',
        s: { position: 'absolute' },
        box: box(100, 0, 16, 16),
        textBox: box(104, 0, 8, 16),
      },
      { text: 'Alone', textBox: box(400, 10, 60, 18) },
    ])
    const found = layoutOverlap(input(snap))
    expect(found).toHaveLength(1)
    expect(found[0].detail).toContain('NIFTY 24,812.35')
  })

  it('does not read the box of inline text that wraps as the place its glyphs are', () => {
    const snap = page([
      {
        tag: 'span',
        text: '"2026-12-07"',
        textBox: box(300, 10, 340, 36),
        textLines: 2,
        s: { display: 'inline' },
      },
      { tag: 'span', text: ',', textBox: box(320, 30, 6, 18), s: { display: 'inline' } },
    ])
    expect(layoutOverlap(input(snap))).toHaveLength(0)
  })

  it('flags cards in a row with different tops and a table offset from its card header', () => {
    const snap = page([
      { box: box(0, 0, 1000, 300), s: { display: 'grid' } },
      { p: 1, slot: 'card', box: box(0, 0, 300, 200) },
      { p: 1, slot: 'card', box: box(320, 8, 300, 200) },
      { slot: 'card', box: box(0, 400, 600, 300) },
      { p: 4, slot: 'card-header', box: box(0, 400, 600, 60), s: { padding: [24, 24, 0, 24] } },
      { p: 4, cell: 'th', text: 'Symbol', box: box(0, 480, 200, 36), s: { padding: [0, 8, 0, 8] } },
    ])
    expect(layoutAlign(input(snap)).map((item) => item.sel)).toEqual(['el3', 'el6'])
  })
})

describe('contrast', () => {
  it('measures text against the colour behind it', () => {
    const snap = page([
      { text: 'readable', s: { color: '#767676' } },
      { text: 'faint', s: { color: '#aaaaaa' } },
      { text: 'large', s: { color: '#8a8a8a', fontSize: 24, lineHeight: 32 } },
      { s: { bg: INK }, box: box(0, 100, 300, 40) },
      { p: 4, text: 'dark on dark', s: { color: 'oklch(0.3 0 0)' } },
    ])
    expect(contrastText(input(snap)).map((item) => item.sel)).toEqual(['el2', 'el5'])
  })

  it('exempts disabled controls', () => {
    const snap = page([
      { tag: 'button', interactive: true, disabled: true },
      { p: 1, text: 'Save', s: { color: '#cccccc' } },
    ])
    expect(contrastText(input(snap))).toHaveLength(0)
  })

  it('measures the edge of a field against the surface beside it', () => {
    const snap = page([
      {
        slot: 'input',
        s: { borderWidth: [1, 1, 1, 1], borderColor: ['#e5e5e5', '#e5e5e5', '#e5e5e5', '#e5e5e5'] },
      },
      {
        slot: 'input',
        s: { borderWidth: [1, 1, 1, 1], borderColor: ['#8a8a8a', '#8a8a8a', '#8a8a8a', '#8a8a8a'] },
      },
    ])
    expect(contrastNonText(input(snap)).map((item) => item.sel)).toEqual(['el1'])
  })
})

describe('targets', () => {
  it('lets a small target stand alone and flags one crowded by a neighbour', () => {
    const snap = page([
      { tag: 'button', interactive: true, box: box(0, 0, 16, 16) },
      { tag: 'button', interactive: true, box: box(18, 0, 16, 16) },
      { tag: 'button', interactive: true, box: box(200, 0, 16, 16) },
      { tag: 'button', interactive: true, box: box(400, 0, 36, 36) },
    ])
    expect(targetMin(input(snap)).map((item) => item.sel)).toEqual(['el1', 'el2'])
  })

  it('asks for 44px primary buttons below 768px only', () => {
    const buttons = [
      {
        tag: 'button',
        slot: 'button',
        variant: 'default',
        interactive: true,
        box: box(0, 0, 80, 36),
      },
      {
        tag: 'button',
        slot: 'button',
        variant: 'ghost',
        interactive: true,
        box: box(100, 0, 80, 36),
      },
    ]
    expect(targetTouch(input(page(buttons, { width: 390 }))).map((item) => item.sel)).toEqual([
      'el1',
    ])
    expect(targetTouch(input(page(buttons)))).toHaveLength(0)
  })
})

describe('action.primary', () => {
  it('allows one filled primary button per section', () => {
    const primary = { tag: 'button', slot: 'button', variant: 'default', interactive: true }
    const snap = page([
      { slot: 'card' },
      { ...primary, p: 1, text: 'Save' },
      { ...primary, p: 1, text: 'Apply' },
      { slot: 'card' },
      { ...primary, p: 4, text: 'Place order' },
    ])
    const found = actionPrimary(input(snap))
    expect(found.map((item) => item.sel)).toEqual(['el3'])
    expect(found[0].detail).toContain('"Save", "Apply"')
  })
})

describe('the white page fixture', () => {
  it('starts from a white body', () => {
    expect(page([]).elements[0].s.bg).toBe(WHITE)
  })
})
