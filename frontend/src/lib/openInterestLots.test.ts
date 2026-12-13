import { describe, expect, it } from 'vitest'
import { openInterestInLots } from './openInterestLots'

describe('openInterestInLots', () => {
  it('reads MCX open interest, published in lots, as it arrives', () => {
    expect(openInterestInLots(391, 100, 'lots')).toBe(391)
  })

  it('divides NFO open interest, published in units, by the lot size', () => {
    expect(openInterestInLots(600000, 75, 'units')).toBe(8000)
  })

  it('divides by the lot size when the server does not say what the figure counts', () => {
    expect(openInterestInLots(600000, 75, undefined)).toBe(8000)
  })

  it('divides by the lot size where the unit is not known', () => {
    expect(openInterestInLots(600000, 75, null)).toBe(8000)
  })

  it('treats a missing lot size as one', () => {
    expect(openInterestInLots(1234, undefined, 'units')).toBe(1234)
  })
})
