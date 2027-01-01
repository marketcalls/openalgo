import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { MarketDataManager, type SymbolData } from '@/lib/MarketDataManager'
import { useMarketData } from './useMarketData'

const symbols = [{ symbol: 'INFY', exchange: 'NSE' }]

describe('useMarketData', () => {
  let tick: (ltp: number) => void

  beforeEach(() => {
    vi.useFakeTimers()
    const manager = MarketDataManager.getInstance()
    vi.spyOn(manager, 'connect').mockResolvedValue()
    vi.spyOn(manager, 'subscribe').mockImplementation((symbol, exchange, _mode, callback) => {
      tick = (ltp) => callback({ symbol, exchange, data: { ltp } } as SymbolData)
      return () => {}
    })
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
    MarketDataManager.resetInstance()
  })

  function setup(throttleMs?: number) {
    const { result } = renderHook(() => useMarketData({ symbols, throttleMs }))
    return () => result.current.data.get('NSE:INFY')?.data.ltp
  }

  const advance = (ms: number) => act(() => void vi.advanceTimersByTime(ms))

  it('publishes the newest of a burst from a timer, never from the tick callback', () => {
    const ltp = setup()
    act(() => {
      tick(1)
      tick(2)
    })
    expect(ltp()).toBeUndefined()
    advance(0)
    expect(ltp()).toBe(2)
  })

  it('holds later ticks until the throttle window has passed', () => {
    const ltp = setup()
    act(() => tick(1))
    advance(0)
    act(() => tick(2))
    advance(249)
    expect(ltp()).toBe(1)
    advance(1)
    expect(ltp()).toBe(2)
  })

  it('publishes each tick on the next timer turn when the throttle is off', () => {
    const ltp = setup(0)
    for (const price of [1, 2, 3]) {
      act(() => tick(price))
      advance(0)
      expect(ltp()).toBe(price)
    }
  })
})
