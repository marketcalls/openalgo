import { describe, expect, it } from 'vitest'
import {
  columnTotal,
  croreAxisUnit,
  expiryPeaks,
  formatCrore,
  formatExposure,
  nearestStrikeIndex,
  rangeCovered,
  shadeStrength,
  shortExpiryLabel,
  toApiExpiry,
  visibleStrikeIndexes,
} from './strikeProfile'

describe('formatExposure', () => {
  it('writes values the way the grid reads', () => {
    expect(formatExposure(5234)).toBe('5.2K')
    expect(formatExposure(808.4)).toBe('808')
    expect(formatExposure(88.64)).toBe('88.6')
    expect(formatExposure(0.5)).toBe('0.5')
    expect(formatExposure(-3012)).toBe('-3.0K')
    expect(formatExposure(-34.6)).toBe('-34.6')
  })

  it('adds a plus only when asked, and never signs a zero', () => {
    expect(formatExposure(4200, true)).toBe('+4.2K')
    expect(formatExposure(-4200, true)).toBe('-4.2K')
    expect(formatExposure(0.01, true)).toBe('0.0')
    expect(formatExposure(-0.01)).toBe('0.0')
  })
})

describe('formatCrore', () => {
  it('keeps crore values in the grid notation with their unit', () => {
    expect(formatCrore(1.26, true)).toBe('+1.3 Cr')
    expect(formatCrore(2400, true)).toBe('+2.4K Cr')
    expect(formatCrore(-88.64)).toBe('-88.6 Cr')
  })

  it('writes values under one crore in lakh rupees', () => {
    expect(formatCrore(0.9, true)).toBe('+90.0 L')
    expect(formatCrore(0.1, true)).toBe('+10.0 L')
    expect(formatCrore(-0.9)).toBe('-90.0 L')
    expect(formatCrore(0.01)).toBe('1.0 L')
  })

  it('writes values under one lakh in thousand rupees', () => {
    expect(formatCrore(0.00452, true)).toBe('+45.2 K')
    expect(formatCrore(-0.00452, true)).toBe('-45.2 K')
  })

  it('moves to the next unit instead of rounding up to 100', () => {
    expect(formatCrore(0.99999, true)).toBe('+1.0 Cr')
    expect(formatCrore(0.0099996, true)).toBe('+1.0 L')
  })

  it('never signs a zero and ignores values that are not numbers', () => {
    expect(formatCrore(0, true)).toBe('0.0 Cr')
    expect(formatCrore(1e-7, true)).toBe('0.0 K')
    expect(formatCrore(Number.NaN)).toBe('')
    expect(formatCrore(Number.POSITIVE_INFINITY)).toBe('')
  })
})

describe('croreAxisUnit', () => {
  it('keeps crore for a chart with a bar of one crore or more', () => {
    expect(croreAxisUnit(1)).toEqual({ factor: 1, name: 'crore' })
    expect(croreAxisUnit(250)).toEqual({ factor: 1, name: 'crore' })
  })

  it('reads in lakh or thousand rupees when every bar is under one crore', () => {
    expect(croreAxisUnit(0.9)).toEqual({ factor: 100, name: 'lakh' })
    expect(croreAxisUnit(0.005)).toEqual({ factor: 10000, name: 'thousand' })
  })

  it('changes unit at the same rounded values as formatCrore', () => {
    expect(formatCrore(0.9996)).toBe('1.0 Cr')
    expect(croreAxisUnit(0.9996).name).toBe('crore')
    expect(formatCrore(0.0099996)).toBe('1.0 L')
    expect(croreAxisUnit(0.0099996).name).toBe('lakh')
    expect(formatCrore(0.0099)).toBe('99.0 K')
    expect(croreAxisUnit(0.0099).name).toBe('thousand')
  })

  it('keeps crore for an empty or flat chart', () => {
    expect(croreAxisUnit(0).name).toBe('crore')
    expect(croreAxisUnit(Number.NaN).name).toBe('crore')
  })
})

describe('expiry codes', () => {
  it('converts the listing format to the API format', () => {
    expect(toApiExpiry('28-AUG-2026')).toBe('28AUG26')
    expect(toApiExpiry('28-aug-26')).toBe('28AUG26')
  })

  it('labels a column with day and month', () => {
    expect(shortExpiryLabel('03NOV26')).toBe('3 Nov')
    expect(shortExpiryLabel('bad')).toBe('bad')
  })
})

describe('strike rows', () => {
  const strikes = [22800, 22900, 23000, 23100, 23200, 23300, 23400, 23500, 23600]

  it('keeps strikes inside the range, highest first', () => {
    const rows = visibleStrikeIndexes(strikes, 23150, 1)
    expect(rows.map((i) => strikes[i])).toEqual([23300, 23200, 23100, 23000])
  })

  it('shows every strike for the All range', () => {
    expect(visibleStrikeIndexes(strikes, 23150, null)).toHaveLength(strikes.length)
  })

  it('finds the strike nearest spot', () => {
    expect(strikes[nearestStrikeIndex(strikes, 23160)]).toBe(23200)
    expect(nearestStrikeIndex([], 23160)).toBe(-1)
  })

  it('knows when the loaded window already covers a range', () => {
    expect(rangeCovered(2, 5)).toBe(true)
    expect(rangeCovered(10, 5)).toBe(false)
    expect(rangeCovered(null, 10)).toBe(false)
    expect(rangeCovered(10, null)).toBe(true)
  })
})

describe('expiryPeaks', () => {
  const values = [12, -80, 300, null, -50, 90]
  const rows = [0, 1, 2, 3, 4, 5]

  it('marks the highest and the most negative cell for All', () => {
    expect([...expiryPeaks(values, rows, 'all')].sort()).toEqual([1, 2])
  })

  it('leaves out a weak opposite side for All', () => {
    // -50 is under a fifth of 300, so only the positive peak is marked
    expect([...expiryPeaks([12, -50, 300], [0, 1, 2], 'all')]).toEqual([2])
    // the rule is symmetric: a strong negative column drops a weak positive
    expect([...expiryPeaks([10, -300, 70], [0, 1, 2], 'all')].sort()).toEqual([1, 2])
    expect([...expiryPeaks([10, -300, 50], [0, 1, 2], 'all')]).toEqual([1])
  })

  it('marks only the larger magnitude for Max', () => {
    expect([...expiryPeaks(values, rows, 'max')]).toEqual([2])
    expect([...expiryPeaks([10, -50], [0, 1], 'max')]).toEqual([1])
  })

  it('marks nothing for Off, and only looks at the rows shown', () => {
    expect(expiryPeaks(values, rows, 'off').size).toBe(0)
    expect([...expiryPeaks(values, [4, 5], 'all')].sort()).toEqual([4, 5])
  })

  it('marks a one-sided column once', () => {
    expect([...expiryPeaks([1, 2, 3], [0, 1, 2], 'all')]).toEqual([2])
  })
})

describe('columnTotal and shading', () => {
  it('sums the rows shown and returns null when the expiry lists none of them', () => {
    expect(columnTotal([1, 2, null, 4], [0, 1, 2])).toBe(3)
    expect(columnTotal([null, null], [0, 1])).toBeNull()
  })

  it('shades by the square root of the share of the maximum', () => {
    expect(shadeStrength(25, 100)).toBeCloseTo(0.5)
    expect(shadeStrength(-100, 100)).toBe(1)
    expect(shadeStrength(500, 100)).toBe(1)
  })
})
