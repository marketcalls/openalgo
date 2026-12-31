import { describe, expect, it } from 'vitest'
import { putCallRatio } from './putCallRatio'

describe('putCallRatio', () => {
  it('divides puts by calls', () => {
    expect(putCallRatio(4_650_000, 8_700_000)).toBeCloseTo(0.5345, 4)
  })

  it('is 0 for calls with no puts, which is the ratio of that book', () => {
    expect(putCallRatio(0, 8_700_000)).toBe(0)
  })

  it('is null with no calls to divide by', () => {
    expect(putCallRatio(4_650_000, 0)).toBeNull()
    expect(putCallRatio(0, 0)).toBeNull()
  })
})
