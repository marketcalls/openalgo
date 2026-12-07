import { describe, expect, it } from 'vitest'
import { formatPageTitle } from './usePageTitle'

describe('formatPageTitle', () => {
  it('produces distinct Edge/browser window titles for routes and dynamic views', () => {
    expect(formatPageTitle('Charts')).toBe('Charts | OpenAlgo')
    expect(formatPageTitle('NIFTY08DEC2625650PE (1m) · Charts')).toBe(
      'NIFTY08DEC2625650PE (1m) · Charts | OpenAlgo'
    )
    expect(formatPageTitle('Backtest Archive')).toBe('Backtest Archive | OpenAlgo')
    expect(formatPageTitle('Stress Testing')).toBe('Stress Testing | OpenAlgo')
    expect(formatPageTitle('OpenAlgo')).toBe('OpenAlgo')
  })
})
