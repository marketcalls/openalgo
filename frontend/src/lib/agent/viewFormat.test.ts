/**
 * Numbers in a view are written the Indian way, and a view's icons come from
 * one small map.
 */

import { render, screen } from '@testing-library/react'
import { createElement } from 'react'
import { describe, expect, it } from 'vitest'
import { agentViewLibrary } from '@/components/agent/viz/viewComponents'
import { columnDecimals, IndianFormat, indianCompact, indianNumber } from './viewFormat'
import icons from './viewIcons'
import { VIEW_ICON_NAMES } from './viewIconNames'

const format = (value: number, kind?: string, decimals?: number, currency?: string) =>
  (IndianFormat.fn as (args: Record<string, unknown>) => string)({
    value,
    kind,
    decimals,
    currency,
  })

describe('@Format', () => {
  it('groups in lakhs and crores, in rupees unless told otherwise', () => {
    expect(format(1234567.5)).toBe('12,34,567.50')
    expect(format(3071.2)).toBe('3,071.20')
    expect(format(1.0025)).toBe('1.0025')
    expect(format(1500)).toBe('1,500')
    expect(format(1234567.5, 'number', 0)).toBe('12,34,568')
    expect(format(1234567.5, 'currency')).toBe('₹12,34,567.50')
    expect(format(-2500, 'currency', 0)).toBe('-₹2,500')
    expect(format(99.5, 'currency', 2, 'usd')).toBe('USD 99.50')
    expect(format(45, 'percent')).toBe('45.00%')
    expect(format(-0.4, 'percent')).toBe('-0.40%')
    expect(format(12.346, 'percent', 2)).toBe('12.35%')
  })

  it('writes compact amounts in lakh and crore, and smaller ones in full', () => {
    expect(format(85000, 'compact')).toBe('85,000')
    expect(format(1234567, 'compact')).toBe('12.3L')
    expect(format(12345678, 'compact')).toBe('1.2Cr')
    expect(format(-2500000, 'compact', 1, 'INR')).toBe('-₹25L')
    expect(indianCompact(9_996_000)).toBe('1Cr')
  })

  it('never writes a negative zero', () => {
    expect(indianNumber(-0.001)).toBe('0')
  })
})

describe('Table', () => {
  function table(columns: string[], rows: unknown[][]) {
    const Table = agentViewLibrary.components.Table.component as (props: {
      props: Record<string, unknown>
      renderNode: (value: unknown) => unknown
    }) => ReturnType<typeof createElement>
    return render(createElement(Table, { props: { columns, rows }, renderNode: () => null }))
  }

  it('writes a column of prices with one number of decimals, at least two, even when they end in zero', () => {
    table(
      ['Symbol', 'LTP', 'Change %', 'Qty', 'Strike'],
      [
        ['SBIN', 3071.2, 1.5, 100, 24000],
        ['INFY', 2921.75, -0.4, 25, 24050],
        ['NIFTY', 24000, 0, 75, 24100],
      ]
    )
    for (const text of [
      '3,071.20',
      '2,921.75',
      '24,000.00',
      '1.50',
      '-0.40',
      '0.00',
      '100',
      '25',
    ]) {
      expect(screen.getByText(text)).toBeInTheDocument()
    }
    expect(screen.getByText('24,050')).toBeInTheDocument()
    expect(screen.queryByText('3,071.2')).toBeNull()
  })

  it('writes number cells in Indian grouping', () => {
    const Table = agentViewLibrary.components.Table.component as (props: {
      props: Record<string, unknown>
      renderNode: (value: unknown) => unknown
    }) => ReturnType<typeof createElement>
    render(
      createElement(Table, {
        props: { columns: ['Symbol', 'Value'], rows: [['SBIN', 1234567.8]] },
        renderNode: () => null,
      })
    )
    expect(screen.getByText('12,34,567.80')).toBeInTheDocument()
  })
})

describe('a Table column', () => {
  it('keeps no decimals for counts, two for percentages, and the most it was given for prices', () => {
    expect(columnDecimals('Qty', [100, 25])).toBe(0)
    expect(columnDecimals('Call OI', [1250000])).toBe(0)
    expect(columnDecimals('Change %', [1.234, 2])).toBe(2)
    expect(columnDecimals('LTP', [3071.2, 2921.75])).toBe(2)
    expect(columnDecimals('LTP', [24000])).toBe(2)
    expect(columnDecimals('USDINR', [83.1225, 83.12])).toBe(4)
    expect(columnDecimals('Strike', [24000, 24050])).toBe(0)
    expect(columnDecimals('Strike', [1252.5, 1260])).toBe(2)
    expect(columnDecimals('Total', [0.1 + 0.2])).toBe(2)
  })
})

describe('the icon map', () => {
  it('holds exactly the names a view may use, each loading at once', async () => {
    expect(Object.keys(icons).sort()).toEqual([...VIEW_ICON_NAMES].sort())
    expect(icons).toHaveProperty('circle')
    expect(icons).toHaveProperty('circle-dot')
    const loaded = await icons['trending-up']()
    expect(loaded.default).toBeTruthy()
  })
})
