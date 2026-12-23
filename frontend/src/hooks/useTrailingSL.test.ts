import { act, renderHook, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({ getSLStates: vi.fn(), saveSL: vi.fn(), deleteSL: vi.fn() }))
const toasts = vi.hoisted(() => ({ error: vi.fn(), dismiss: vi.fn() }))
vi.mock('@/api/scalping', () => ({ scalpingApi: api }))
vi.mock('sonner', () => ({ toast: toasts }))
vi.mock('./useOrderEventRefresh', () => ({ useOrderEventRefresh: () => {} }))

import { evaluateTrail, type SLState, slKey, useTrailingSL } from './useTrailingSL'

const sl = (o: Partial<SLState>): SLState => ({
  symbol: 'NIFTY16JUN2623600CE',
  exchange: 'NFO',
  product: 'NRML',
  side: 'BUY',
  entry: 100,
  quantity: 65,
  initialSl: 90,
  trailingEnabled: false,
  trailingStep: 0,
  highestPrice: 100,
  lowestPrice: 100,
  currentSl: 90,
  target: 0,
  active: true,
  ...o,
})

describe('evaluateTrail', () => {
  describe('stop-loss', () => {
    it('long breaches at/below the stop', () => {
      expect(evaluateTrail(sl({ currentSl: 95 }), 95).reason).toBe('sl')
      expect(evaluateTrail(sl({ currentSl: 95 }), 94).breached).toBe(true)
    })
    it('long holds above the stop', () => {
      expect(evaluateTrail(sl({ currentSl: 95 }), 96).breached).toBe(false)
    })
    it('short breaches at/above the stop', () => {
      const r = evaluateTrail(sl({ side: 'SELL', currentSl: 105, initialSl: 105 }), 106)
      expect(r.breached).toBe(true)
      expect(r.reason).toBe('sl')
    })
  })

  describe('target', () => {
    it('long target breaches at/above', () => {
      const r = evaluateTrail(sl({ target: 120 }), 120)
      expect(r.breached).toBe(true)
      expect(r.reason).toBe('target')
    })
    it('short target breaches at/below', () => {
      const r = evaluateTrail(sl({ side: 'SELL', currentSl: 200, initialSl: 200, target: 80 }), 80)
      expect(r.breached).toBe(true)
      expect(r.reason).toBe('target')
    })
  })

  describe('trailing', () => {
    it('long trail raises the stop and does not breach', () => {
      const r = evaluateTrail(sl({ trailingEnabled: true, trailingStep: 3, currentSl: 90 }), 110)
      expect(r.breached).toBe(false)
      expect(r.next.currentSl).toBe(107) // highest(110) - step(3)
    })
    it('long trailed stop then breaches on pullback', () => {
      const s = sl({ trailingEnabled: true, trailingStep: 3, currentSl: 90 })
      const r1 = evaluateTrail(s, 110)
      const r2 = evaluateTrail(r1.next, 106.9)
      expect(r2.breached).toBe(true)
      expect(r2.reason).toBe('sl')
    })
    it('long trail only ratchets up (never loosens)', () => {
      const s = sl({ trailingEnabled: true, trailingStep: 3, currentSl: 107, highestPrice: 110 })
      const r = evaluateTrail(s, 108) // pullback but above stop
      expect(r.next.currentSl).toBe(107)
    })
    it('short trail lowers the stop', () => {
      const r = evaluateTrail(
        sl({ side: 'SELL', currentSl: 110, trailingEnabled: true, trailingStep: 3 }),
        90
      )
      expect(r.breached).toBe(false)
      expect(r.next.currentSl).toBe(93) // lowest(90) + step(3)
    })
  })
})

describe('a change of a stop that the server does not take', () => {
  const LEG = { symbol: 'NIFTY16JUN2623600CE', exchange: 'NFO', product: 'NRML' as const }
  const KEY = slKey(LEG.symbol, LEG.exchange, LEG.product)
  const STORED = { ...LEG, side: 'BUY', quantity: 65, entry_price: 100, initial_sl: 90 }
  const refusal = { response: { data: { message: 'Database is busy' } } }

  const open = async (stored: object[]) => {
    api.getSLStates.mockResolvedValue({ status: 'success', data: stored })
    const { result } = renderHook(() => useTrailingSL())
    await waitFor(() => expect(Object.keys(result.current.slMap)).toHaveLength(stored.length))
    return result
  }

  beforeEach(() => {
    for (const mock of [...Object.values(api), ...Object.values(toasts)]) mock.mockReset()
  })

  it.each([
    { name: 'a refusal', answer: () => Promise.reject(refusal), why: 'Database is busy' },
    {
      name: 'no network',
      answer: () => Promise.reject(new Error('Network Error')),
      why: 'Network Error',
    },
    {
      name: 'an error in a 200',
      answer: async () => ({ status: 'error', message: 'Flat' }),
      why: 'Flat',
    },
  ])('shows no stop where there is none after $name', async ({ answer, why }) => {
    const result = await open([])
    api.saveSL.mockImplementation(answer)
    act(() => result.current.setSL(sl({ currentSl: 95 })))
    expect(result.current.slMap[KEY].currentSl).toBe(95)

    await waitFor(() => expect(result.current.slMap).toEqual({}))
    expect(toasts.error).toHaveBeenCalledExactlyOnceWith(
      `${LEG.symbol}: The stop could not be saved: ${why}. The row shows what OpenAlgo has.`,
      expect.objectContaining({ duration: Number.POSITIVE_INFINITY, closeButton: true })
    )
  })

  it('shows the old level again, also when the stops cannot be read', async () => {
    const result = await open([STORED])
    api.getSLStates.mockRejectedValue(new Error('Network Error'))
    api.saveSL.mockRejectedValue(refusal)
    act(() => result.current.setSL(sl({ currentSl: 95 })))
    expect(result.current.slMap[KEY].currentSl).toBe(95)
    await waitFor(() => expect(result.current.slMap[KEY].currentSl).toBe(90))
  })

  it('shows a stop again that could not be removed', async () => {
    const result = await open([STORED])
    const message = 'The database could not be written, so the stop is still on. Try it again.'
    api.deleteSL.mockRejectedValue({ response: { data: { message } } })
    act(() => result.current.clearSL(LEG.symbol, LEG.exchange, LEG.product))
    expect(result.current.slMap).toEqual({})
    await waitFor(() => expect(result.current.slMap[KEY].currentSl).toBe(90))
    expect(toasts.error.mock.lastCall?.[0]).toBe(
      `${LEG.symbol}: The stop could not be removed: ${message} The row shows what OpenAlgo has.`
    )
  })

  it('keeps a newer change, and takes the error away once a change is taken', async () => {
    const result = await open([STORED])
    let refuse = (_reason: unknown) => {}
    api.saveSL.mockReturnValueOnce(
      new Promise((_resolve, reject) => {
        refuse = reject
      })
    )
    api.saveSL.mockResolvedValue({ status: 'success' })
    act(() => result.current.setSL(sl({ currentSl: 95 })))
    api.getSLStates.mockReturnValue(new Promise(() => {}))
    await act(async () => result.current.setSL(sl({ currentSl: 97 })))
    await act(async () => refuse(refusal))
    expect(result.current.slMap[KEY].currentSl).toBe(97)
    expect(toasts.dismiss).toHaveBeenCalledWith(`stop-change:${KEY}`)
  })
})
