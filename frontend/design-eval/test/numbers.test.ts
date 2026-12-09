import { describe, expect, it } from 'vitest'
import { parseColour } from '../measure/colour.ts'
import {
  densityRows,
  numberAlign,
  numberTabular,
  parseFigure,
  pnlSign,
  signHue,
} from '../measure/numbers.ts'
import { box, input, page } from './snap.ts'

const PROFIT = 'oklch(0.52 0.15 150)'
const LOSS = 'oklch(0.55 0.21 27)'
const tokens = { background: 'oklch(1 0 0)', profit: PROFIT, loss: LOSS }

describe('parseFigure', () => {
  it('reads rupees, Indian grouping, percentages and abbreviations', () => {
    expect(parseFigure('+₹1,23,45,678.50')).toEqual({
      sign: '+',
      value: 12345678.5,
      decimals: 2,
      currency: true,
      unit: '',
    })
    expect(parseFigure('₹-4,812.35')?.value).toBe(-4812.35)
    expect(parseFigure('−2.35%')).toMatchObject({ sign: '-', value: -2.35, unit: '%' })
    expect(parseFigure('4.4Cr')).toMatchObject({ value: 4.4, unit: 'Cr' })
    expect(parseFigure('0.00')).toMatchObject({ sign: '', value: 0 })
  })

  it('refuses words, symbols and dates', () => {
    expect(parseFigure('BANKNIFTY30DEC2554000CE')).toBeUndefined()
    expect(parseFigure('2026-12-07')).toBeUndefined()
    expect(parseFigure('+-5')).toBeUndefined()
  })
})

describe('signHue', () => {
  it('reads the profit and loss tokens and grey', () => {
    const hue = (value: string) => signHue(parseColour(value) ?? { r: 0, g: 0, b: 0, a: 1 })
    expect(hue(PROFIT)).toBe('green')
    expect(hue('rgb(22, 163, 74)')).toBe('green')
    expect(hue(LOSS)).toBe('red')
    expect(hue('rgb(220, 38, 38)')).toBe('red')
    expect(hue('oklch(0.556 0 0)')).toBe('neutral')
    expect(hue('rgb(37, 99, 235)')).toBe('neutral')
  })
})

describe('pnl.sign', () => {
  it('passes signed figures in the token colours and an uncoloured zero', () => {
    const snap = page(
      [
        { text: '+₹4,812.35', s: { color: PROFIT } },
        { text: '-₹1,20,000.00', s: { color: LOSS } },
        { text: '₹0.00' },
      ],
      { tokens }
    )
    expect(pnlSign(input(snap))).toHaveLength(0)
  })

  it('flags colour without a sign, a coloured zero and a raw green (#1908)', () => {
    const snap = page(
      [
        { text: '₹4,812.35', s: { color: PROFIT } },
        { text: '0.00', s: { color: LOSS } },
        { text: '+2.4L', s: { color: 'rgb(22, 163, 74)' } },
      ],
      { tokens }
    )
    const found = pnlSign(input(snap))
    expect(found.map((item) => item.sel)).toEqual(['el1', 'el2', 'el3'])
    expect(found[0].detail).toContain('without its + sign')
    expect(found[1].detail).toContain('a zero is coloured')
    expect(found[2].detail).toContain('is not the profit token')
  })

  it('accepts the sign in a sibling span', () => {
    const snap = page(
      [
        { tag: 'span' },
        { p: 1, text: '-', box: box(0, 0, 6, 20) },
        { p: 1, text: '₹812.00', box: box(6, 0, 60, 20), s: { color: LOSS } },
      ],
      { tokens }
    )
    expect(pnlSign(input(snap))).toHaveLength(0)
  })

  it('says when the theme has no profit token', () => {
    const snap = page([{ text: '+₹10.00', s: { color: PROFIT } }], {
      tokens: { profit: null, loss: null },
    })
    expect(pnlSign(input(snap))[0].detail).toContain('no profit token')
  })
})

describe('number columns', () => {
  const table = (align: 'left' | 'right', tabular: boolean) => {
    const x = align === 'right' ? 140 : 8
    return page([
      { tag: 'table', box: box(0, 0, 400, 80) },
      { p: 1, tag: 'tr', box: box(0, 0, 400, 40) },
      { p: 2, tag: 'th', cell: 'th', box: box(0, 0, 200, 40), s: { padding: [0, 8, 0, 8] } },
      { p: 3, tag: 'span', text: 'LTP', box: box(x, 10, 52, 20), textBox: box(x, 10, 52, 20) },
      { p: 1, tag: 'tr', box: box(0, 40, 400, 40) },
      { p: 5, tag: 'td', cell: 'td', box: box(0, 40, 200, 40), s: { padding: [0, 8, 0, 8] } },
      {
        p: 6,
        tag: 'span',
        text: '24,812.35',
        box: box(x, 50, 52, 20),
        textBox: box(x, 50, 52, 20),
        s: { fontVariantNumeric: tabular ? 'tabular-nums' : 'normal' },
      },
    ])
  }

  it('passes right-aligned tabular figures', () => {
    expect(numberAlign(input(table('right', true)))).toHaveLength(0)
    expect(numberTabular(input(table('right', true)))).toHaveLength(0)
  })

  it('flags a left-aligned column and its header, and proportional figures', () => {
    expect(numberAlign(input(table('left', true))).map((item) => item.sel)).toEqual(['el7', 'el3'])
    expect(numberTabular(input(table('right', false))).map((item) => item.sel)).toEqual(['el7'])
  })

  it('asks for tabular figures on a large KPI outside tables', () => {
    const snap = page([
      { text: '₹12,48,312.00', s: { fontSize: 30 } },
      { text: '42', s: { fontSize: 14 } },
    ])
    expect(numberTabular(input(snap)).map((item) => item.sel)).toEqual(['el1'])
  })
})

describe('density.rows', () => {
  it('counts the table rows inside the viewport', () => {
    const rows = Array.from({ length: 20 }, (_, index) => ({
      p: 1,
      tag: 'tr',
      box: box(0, 300 + index * 48, 800, 48),
    }))
    const snap = page([{ tag: 'tbody', box: box(0, 300, 800, 960) }, ...rows])
    expect(densityRows(input(snap), 12)).toHaveLength(0)
    const found = densityRows(input(snap), 15)
    expect(found).toHaveLength(1)
    expect(found[0].detail).toContain('12 of 20 rows')
  })
})
