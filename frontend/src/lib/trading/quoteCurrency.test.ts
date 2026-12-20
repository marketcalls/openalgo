import { describe, expect, it } from 'vitest'
import { currencySign } from './quoteCurrency'

describe('currencySign', () => {
  it('is the rupee on every Indian exchange', () => {
    expect(currencySign('NSE', 'RELIANCE')).toBe('₹')
    expect(currencySign('NFO', 'NIFTY28MAR2420800CE')).toBe('₹')
    expect(currencySign('MCX', 'GOLDM05JAN27FUT')).toBe('₹')
  })

  it('is the rupee on a crypto pair quoted in rupees and the dollar on every other', () => {
    expect(currencySign('CRYPTO', 'BTCINR')).toBe('₹')
    expect(currencySign('CRYPTO', 'BTCUSDFUT')).toBe('$')
    expect(currencySign('CRYPTO', 'BTCUSDT')).toBe('$')
    expect(currencySign('CRYPTO', 'BTC26DEC2698000CE')).toBe('$')
  })
})
