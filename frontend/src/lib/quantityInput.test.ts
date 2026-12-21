import { describe, expect, it } from 'vitest'
import { parsePositiveIntInput } from './quantityInput'

describe('parsePositiveIntInput', () => {
  it('keeps an empty draft while normalizing the underlying count to 1', () => {
    expect(parsePositiveIntInput('')).toEqual({ value: 1, draft: '' })
    expect(parsePositiveIntInput('   ')).toEqual({ value: 1, draft: '   ' })
  })

  it('accepts multi-digit positive integers without a draft override', () => {
    expect(parsePositiveIntInput('1')).toEqual({ value: 1, draft: null })
    expect(parsePositiveIntInput('50')).toEqual({ value: 50, draft: null })
    expect(parsePositiveIntInput('15', 20)).toEqual({ value: 15, draft: null })
    expect(parsePositiveIntInput('20', 20)).toEqual({ value: 20, draft: null })
  })

  it('clamps values past max immediately and drops the out-of-range draft', () => {
    expect(parsePositiveIntInput('21', 20)).toEqual({ value: 20, draft: null })
    expect(parsePositiveIntInput('999', 20)).toEqual({ value: 20, draft: null })
  })

  it('normalizes zero, negative, and fractional text while preserving the draft until blur', () => {
    expect(parsePositiveIntInput('0')).toEqual({ value: 1, draft: '0' })
    expect(parsePositiveIntInput('-5')).toEqual({ value: 1, draft: '-5' })
    expect(parsePositiveIntInput('3.7')).toEqual({ value: 3, draft: '3.7' })
    expect(parsePositiveIntInput('05')).toEqual({ value: 5, draft: '05' })
  })
})
