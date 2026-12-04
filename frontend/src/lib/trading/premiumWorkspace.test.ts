import { describe, expect, it } from 'vitest'
import {
  adoptPremiumChartPreferences,
  carryPremiumChartPreferences,
  choosePremiumExpiry,
  contractParts,
  expiryClose,
  makePremiumPair,
  migratePremiumWorkspace,
  shiftPremiumPair,
} from './premiumWorkspace'

describe('premium workspace contracts', () => {
  it('carries studies, styling and timeframe without copying contracts, drawings or recordings', () => {
    localStorage.clear()
    const from = 'oa-trading-base-SENSEX-0-',
      to = 'oa-trading-base-NIFTY-0-'
    const indicators = JSON.stringify({
      version: 2,
      indicators: [{ indicatorId: 'openscript:custom', settings: { length: 21 } }],
    })
    for (const [key, value] of Object.entries({
      indicators,
      chartsettings: '{"background":"black"}',
      interval: '3m',
      grid: '00',
      vol: '0',
    })) {
      localStorage.setItem(from + key, value)
    }
    localStorage.setItem(`${from}symbol`, 'SENSEX')
    localStorage.setItem(`${from}drawings:SENSEX`, 'levels')
    localStorage.setItem(`${from}observed-bars`, 'prices')
    localStorage.setItem(`${to}symbol`, 'NIFTY')
    localStorage.setItem(`${to}drawings:NIFTY`, 'nifty levels')
    carryPremiumChartPreferences(localStorage, 'base', 'SENSEX', 'NIFTY')
    expect(localStorage.getItem(`${to}indicators`)).toBe(indicators)
    expect(localStorage.getItem(`${to}interval`)).toBe('3m')
    expect(localStorage.getItem(`${to}grid`)).toBe('00')
    expect(localStorage.getItem(`${to}symbol`)).toBe('NIFTY')
    expect(localStorage.getItem(`${to}drawings:NIFTY`)).toBe('nifty levels')
    expect(localStorage.getItem(`${to}drawings:SENSEX`)).toBeNull()
    expect(localStorage.getItem(`${to}observed-bars`)).toBeNull()
    localStorage.setItem(`${to}indicators`, '{"version":2,"indicators":[]}')
    carryPremiumChartPreferences(localStorage, 'base', 'NIFTY', 'SENSEX')
    expect(localStorage.getItem(`${from}indicators`)).toBe('{"version":2,"indicators":[]}')
  })
  it('recovers existing customized Sensex settings when the old default Nifty view is open', () => {
    localStorage.clear()
    localStorage.setItem(
      'oa-trading-base-SENSEX-0-indicators',
      '{"version":2,"indicators":[{"indicatorId":"vwap"}]}'
    )
    localStorage.setItem('oa-trading-base-SENSEX-0-grid', '00')
    localStorage.setItem('oa-trading-base-NIFTY-0-indicators', '{"version":2,"indicators":[]}')
    localStorage.setItem('oa-trading-base-NIFTY-0-grid', '11')
    adoptPremiumChartPreferences(localStorage, 'base', 'NIFTY')
    expect(localStorage.getItem('oa-trading-base-NIFTY-0-grid')).toBe('00')
    expect(localStorage.getItem('oa-trading-base-NIFTY-0-indicators')).toContain('vwap')
    localStorage.setItem('oa-trading-base-NIFTY-0-indicators', '{"version":2,"indicators":[]}')
    adoptPremiumChartPreferences(localStorage, 'base', 'NIFTY')
    expect(localStorage.getItem('oa-trading-base-NIFTY-0-indicators')).not.toContain('vwap')
  })
  it('shifts uneven strike groups and preserves strangle widths', () => {
    const shifted = [82800, 83000, 83200, 83500, 83700].map((n) =>
      shiftPremiumPair(makePremiumPair('SENSEX', '03DEC26', n), 200)
    )
    expect(shifted.map((p) => contractParts(p.ce).strike)).toEqual([
      83000, 83200, 83400, 83700, 83900,
    ])
    const strangle = shiftPremiumPair(makePremiumPair('NIFTY', '08DEC26', 26000, 25800), -100)
    expect(contractParts(strangle.ce).strike - contractParts(strangle.pe).strike).toBe(200)
  })
  it('keeps expiry through its session and rolls to the next actual listed date after close', () => {
    const close = expiryClose('03DEC26')
    const listed = ['10-DEC-26', '03-DEC-26', '17-DEC-26']
    expect(choosePremiumExpiry('03DEC26', listed, close - 1)).toBe('03DEC26')
    expect(choosePremiumExpiry('03DEC26', listed, close)).toBe('10DEC26')
    expect(choosePremiumExpiry('03DEC26', ['09-DEC-26', '17-DEC-26'], close)).toBe('09DEC26')
    expect(() => choosePremiumExpiry('10DEC26', ['17-DEC-26'], close)).toThrow('absent')
  })
  it('adopts legacy settings only into their index and preserves originals', () => {
    localStorage.clear()
    localStorage.setItem('base-0-pair', JSON.stringify(makePremiumPair('SENSEX', '03DEC26', 83000)))
    localStorage.setItem('oa-trading-base-0-interval', '3m')
    migratePremiumWorkspace(localStorage, 'base', 'NIFTY')
    expect(localStorage.getItem('base-NIFTY-0-pair')).toBeNull()
    migratePremiumWorkspace(localStorage, 'base', 'SENSEX')
    expect(localStorage.getItem('oa-trading-base-SENSEX-0-interval')).toBe('3m')
    expect(localStorage.getItem('base-0-pair')).not.toBeNull()
  })
})
