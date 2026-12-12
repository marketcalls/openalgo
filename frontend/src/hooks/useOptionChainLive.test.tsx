import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mergeOptionChainMarketData, useOptionChainLive } from './useOptionChainLive'

const marketDataCapture = vi.hoisted(() => ({
  symbols: [] as Array<{ symbol: string; exchange: string }>,
  data: new Map(),
  isConnected: false,
  isAuthenticated: false,
  isPaused: false,
  connectionEpoch: 0,
}))

vi.mock('./useMarketData', () => ({
  useMarketData: ({ symbols }: { symbols: Array<{ symbol: string; exchange: string }> }) => {
    marketDataCapture.symbols = symbols
    return {
      data: marketDataCapture.data,
      isConnected: marketDataCapture.isConnected,
      isAuthenticated: marketDataCapture.isAuthenticated,
      isPaused: marketDataCapture.isPaused,
      connectionEpoch: marketDataCapture.connectionEpoch,
    }
  },
}))

let lastOptionChainBody: Record<string, unknown> = {}

function optionChainResponse() {
  return {
    status: 'success' as const,
    underlying: 'BTC',
    underlying_symbol: 'BTCUSD',
    underlying_exchange: 'CRYPTO',
    underlying_ltp: 100000,
    underlying_prev_close: 99000,
    expiry_date: '28AUG26',
    expiry_ts: 1797897600,
    server_ts: 1796000000,
    atm_strike: 100000,
    forward_price: 100100,
    chain: [],
  }
}

function option(symbol: string, ltp: number) {
  return {
    symbol,
    label: symbol,
    ltp,
    bid: ltp - 1,
    ask: ltp + 1,
    bid_qty: 10,
    ask_qty: 10,
    open: ltp,
    high: ltp + 5,
    low: ltp - 5,
    prev_close: ltp - 2,
    volume: 100,
    oi: 200,
    lotsize: 1,
    tick_size: 0.5,
  }
}

describe('mergeOptionChainMarketData', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('keeps the settled Greeks the server sent once the expiry cut-off has passed', () => {
    const cutoff = Date.parse('2026-12-29T15:30:00+05:30')
    vi.spyOn(Date, 'now').mockReturnValue(Date.parse('2026-12-29T15:35:00+05:30'))
    const settled = { delta: 1, gamma: 0, theta: 0, vega: 0 }
    const polled = {
      ...optionChainResponse(),
      underlying: 'RELIANCE',
      underlying_symbol: 'RELIANCE',
      underlying_exchange: 'NSE',
      underlying_ltp: 1310,
      expiry_date: '29DEC26',
      expiry_ts: cutoff / 1000,
      server_ts: cutoff / 1000 + 300,
      atm_strike: 1300,
      forward_price: 1310,
      chain: [
        {
          strike: 1300,
          ce: { ...option('RELIANCE29DEC261300CE', 10.4), ...settled },
          pe: { ...option('RELIANCE29DEC261300PE', 0.05), ...settled, delta: 0 },
        },
      ],
    }
    const ticks = new Map([
      [
        'NFO:RELIANCE29DEC261300CE',
        { exchange: 'NFO', symbol: 'RELIANCE29DEC261300CE', data: { ltp: 10.5 } },
      ],
    ])

    const merged = mergeOptionChainMarketData(polled, 'NFO', ticks, 0)

    expect(merged.chain[0].ce).toMatchObject({ ltp: 10.5, ...settled })
    expect(merged.chain[0].ce?.implied_volatility).toBeUndefined()
    expect(merged.chain[0].pe).toMatchObject({ delta: 0, gamma: 0, theta: 0, vega: 0 })
  })
})

describe('useOptionChainLive', () => {
  beforeEach(() => {
    Object.defineProperty(document, 'visibilityState', { configurable: true, value: 'visible' })
    marketDataCapture.symbols = []
    marketDataCapture.data = new Map()
    marketDataCapture.isConnected = false
    marketDataCapture.isAuthenticated = false
    marketDataCapture.isPaused = false
    marketDataCapture.connectionEpoch = 0
    lastOptionChainBody = {}
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
        lastOptionChainBody = JSON.parse(String(init?.body))
        return new Response(JSON.stringify(optionChainResponse()), { status: 200 })
      })
    )
  })

  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('requests Greeks and subscribes to the backend-resolved reference', async () => {
    const { result } = renderHook(() =>
      useOptionChainLive('key', 'BTC', 'CRYPTO', 'CRYPTO', '28AUG26', 20, { enabled: true })
    )

    await waitFor(() => expect(result.current.data).not.toBeNull())

    expect(marketDataCapture.symbols).toContainEqual({ exchange: 'CRYPTO', symbol: 'BTCUSD' })
    expect(lastOptionChainBody.with_greeks).toBe(true)
    expect(result.current.forwardPrice).toBe(100100)
    expect(result.current.clockOffsetMs).toEqual(expect.any(Number))
    expect(result.current.dataIdentity).toEqual({
      exchange: 'CRYPTO',
      underlying: 'BTC',
      expiry: '28AUG26',
    })
    expect(result.current.lastStreamUpdate).toBeNull()
  })

  it('clears stream freshness when live updates are disabled for the same identity', async () => {
    const response = {
      ...optionChainResponse(),
      chain: [
        {
          strike: 100_000,
          ce: option('BTC28AUG26100000CE', 2_500),
          pe: option('BTC28AUG26100000PE', 2_400),
        },
      ],
    }
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify(response), { status: 200 }))
    )
    const now = 1_796_000_000_100
    const { result, rerender } = renderHook(
      ({ enabled }) =>
        useOptionChainLive('key', 'BTC', 'CRYPTO', 'CRYPTO', '28AUG26', 20, { enabled }),
      { initialProps: { enabled: true } }
    )
    await waitFor(() => expect(result.current.data).not.toBeNull())

    marketDataCapture.isConnected = true
    marketDataCapture.isAuthenticated = true
    marketDataCapture.connectionEpoch = 1
    marketDataCapture.data = new Map([
      [
        'CRYPTO:BTC28AUG26100000CE',
        {
          updateSource: 'websocket',
          connectionEpoch: 1,
          lastUpdate: now,
          data: { ltp: 2_600 },
        },
      ],
    ])
    rerender({ enabled: true })
    await waitFor(() => expect(result.current.lastStreamUpdate?.getTime()).toBe(now))

    rerender({ enabled: false })
    await waitFor(() => expect(result.current.lastStreamUpdate).toBeNull())
    expect(result.current.isStreaming).toBe(false)
  })

  it('derives stream freshness only from symbols in the current option chain', async () => {
    const response = {
      ...optionChainResponse(),
      chain: [
        {
          strike: 100_000,
          ce: option('BTC28AUG26100000CE', 2_500),
          pe: null,
        },
      ],
    }
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify(response), { status: 200 }))
    )
    marketDataCapture.isConnected = true
    marketDataCapture.isAuthenticated = true
    marketDataCapture.connectionEpoch = 1
    marketDataCapture.data = new Map([
      [
        'CRYPTO:OLD_EXPIRY_CONTRACT',
        {
          updateSource: 'websocket',
          connectionEpoch: 1,
          lastUpdate: 1_796_000_000_900,
          data: { ltp: 999 },
        },
      ],
      [
        'CRYPTO:BTC28AUG26100000CE',
        {
          updateSource: 'websocket',
          connectionEpoch: 1,
          lastUpdate: 1_796_000_000_100,
          data: { ltp: 2_600 },
        },
      ],
    ])

    const { result } = renderHook(() =>
      useOptionChainLive('key', 'BTC', 'CRYPTO', 'CRYPTO', '28AUG26', 20, { enabled: true })
    )

    await waitFor(() => expect(result.current.lastStreamUpdate?.getTime()).toBe(1_796_000_000_100))
  })

  it('recalculates two different strikes independently from their WebSocket ticks', async () => {
    vi.spyOn(Date, 'now').mockReturnValue(1_796_000_000_000)
    const response = {
      ...optionChainResponse(),
      chain: [
        {
          strike: 100_000,
          ce: option('BTC28AUG26100000CE', 2_500),
          pe: option('BTC28AUG26100000PE', 2_400),
        },
        {
          strike: 101_000,
          ce: option('BTC28AUG26101000CE', 2_050),
          pe: option('BTC28AUG26101000PE', 2_950),
        },
      ],
    }
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify(response), { status: 200 }))
    )

    const { result, rerender } = renderHook(() =>
      useOptionChainLive('key', 'BTC', 'CRYPTO', 'CRYPTO', '28AUG26', 20, { enabled: true })
    )
    await waitFor(() => expect(result.current.data?.chain[1].ce?.delta).toEqual(expect.any(Number)))
    const initial = result.current.data?.chain.map((row) => ({
      iv: row.ce?.implied_volatility,
      delta: row.ce?.delta,
      gamma: row.ce?.gamma,
      theta: row.ce?.theta,
      vega: row.ce?.vega,
    }))

    marketDataCapture.isConnected = true
    marketDataCapture.isAuthenticated = true
    marketDataCapture.connectionEpoch = 1
    marketDataCapture.data = new Map([
      [
        'CRYPTO:BTC28AUG26101000CE',
        {
          exchange: 'CRYPTO',
          symbol: 'BTC28AUG26101000CE',
          lastUpdate: 1_796_000_000_100,
          updateSource: 'websocket',
          connectionEpoch: 1,
          data: { ltp: 2_250, depth: { buy: [{ price: 2_240 }], sell: [{ price: 2_260 }] } },
        },
      ],
    ])
    rerender()

    await waitFor(() => expect(result.current.data?.chain[1].ce?.ltp).toBe(2_250))
    const updated = result.current.data?.chain.map((row) => ({
      iv: row.ce?.implied_volatility,
      delta: row.ce?.delta,
      gamma: row.ce?.gamma,
      theta: row.ce?.theta,
      vega: row.ce?.vega,
    }))
    expect(marketDataCapture.symbols).toEqual(
      expect.arrayContaining([
        { exchange: 'CRYPTO', symbol: 'BTC28AUG26100000CE' },
        { exchange: 'CRYPTO', symbol: 'BTC28AUG26101000CE' },
      ])
    )
    expect(updated?.[0]).toEqual(initial?.[0])
    expect(updated?.[1]).not.toEqual(initial?.[1])
    expect(updated?.[0]).not.toEqual(updated?.[1])

    marketDataCapture.data = new Map([
      ...marketDataCapture.data,
      [
        'CRYPTO:BTC28AUG26100000CE',
        {
          exchange: 'CRYPTO',
          symbol: 'BTC28AUG26100000CE',
          lastUpdate: 1_796_000_000_101,
          updateSource: 'websocket' as const,
          connectionEpoch: 1,
          data: { ltp: 2_700, depth: { buy: [{ price: 2_690 }], sell: [{ price: 2_710 }] } },
        },
      ],
      [
        'CRYPTO:BTC28AUG26100000PE',
        {
          exchange: 'CRYPTO',
          symbol: 'BTC28AUG26100000PE',
          lastUpdate: 1_796_000_000_101,
          updateSource: 'websocket' as const,
          connectionEpoch: 1,
          data: { ltp: 2_300, depth: { buy: [{ price: 2_290 }], sell: [{ price: 2_310 }] } },
        },
      ],
    ])
    rerender()
    await waitFor(() => expect(result.current.data?.chain[0].ce?.ltp).toBe(2_700))
    const parityUpdated = result.current.data?.chain.map((row) => ({
      iv: row.ce?.implied_volatility,
      delta: row.ce?.delta,
      gamma: row.ce?.gamma,
      theta: row.ce?.theta,
      vega: row.ce?.vega,
    }))
    expect(parityUpdated?.[0]).not.toEqual(initial?.[0])
  })

  it('binds data to the derivative exchange that initiated its poll', async () => {
    const requestBodies: Record<string, unknown>[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
        requestBodies.push(JSON.parse(String(init?.body)))
        return new Response(JSON.stringify(optionChainResponse()), { status: 200 })
      })
    )

    const { result, rerender } = renderHook(
      ({ optionExchange }) =>
        useOptionChainLive('key', 'BTC', 'CRYPTO', optionExchange, '28AUG26', 20, {
          enabled: true,
        }),
      { initialProps: { optionExchange: 'NFO' } }
    )
    await waitFor(() => expect(result.current.dataIdentity?.exchange).toBe('NFO'))

    rerender({ optionExchange: 'BFO' })

    await waitFor(() => expect(requestBodies).toHaveLength(2))
    await waitFor(() => expect(result.current.dataIdentity?.exchange).toBe('BFO'))
  })

  it('tracks only WebSocket provenance as stream freshness', async () => {
    marketDataCapture.isConnected = true
    marketDataCapture.isAuthenticated = true
    marketDataCapture.connectionEpoch = 1
    marketDataCapture.data = new Map([
      [
        'CRYPTO:BTCUSD',
        {
          exchange: 'CRYPTO',
          symbol: 'BTCUSD',
          lastUpdate: 1_796_000_000_000,
          updateSource: 'rest',
          data: { ltp: 100_050 },
        },
      ],
    ])

    const { result, rerender } = renderHook(() =>
      useOptionChainLive('key', 'BTC', 'CRYPTO', 'CRYPTO', '28AUG26', 20, { enabled: true })
    )
    await waitFor(() => expect(result.current.data).not.toBeNull())

    expect(result.current.isStreaming).toBe(true)
    expect(result.current.lastStreamUpdate).toBeNull()
    expect(result.current.data?.underlying_ltp).toBe(100_000)

    marketDataCapture.data = new Map([
      [
        'CRYPTO:BTCUSD',
        {
          exchange: 'CRYPTO',
          symbol: 'BTCUSD',
          lastUpdate: 1_796_000_000_001,
          updateSource: 'websocket',
          connectionEpoch: 1,
          data: { ltp: 100_075 },
        },
      ],
    ])
    rerender()

    await waitFor(() => expect(result.current.lastStreamUpdate?.getTime()).toBe(1_796_000_000_001))
    expect(result.current.data?.underlying_ltp).toBe(100_075)
  })

  it('requires a WebSocket tick from the current authentication epoch', async () => {
    marketDataCapture.isConnected = true
    marketDataCapture.isAuthenticated = true
    marketDataCapture.connectionEpoch = 1
    marketDataCapture.data = new Map([
      [
        'CRYPTO:BTCUSD',
        {
          exchange: 'CRYPTO',
          symbol: 'BTCUSD',
          lastUpdate: 1_796_000_000_010,
          updateSource: 'websocket',
          connectionEpoch: 1,
          data: { ltp: 100_080 },
        },
      ],
    ])

    const { result, rerender } = renderHook(() =>
      useOptionChainLive('key', 'BTC', 'CRYPTO', 'CRYPTO', '28AUG26', 20, { enabled: true })
    )
    await waitFor(() => expect(result.current.lastStreamUpdate?.getTime()).toBe(1_796_000_000_010))

    marketDataCapture.isConnected = false
    marketDataCapture.isAuthenticated = false
    rerender()
    await waitFor(() => expect(result.current.lastStreamUpdate).toBeNull())

    marketDataCapture.isConnected = true
    marketDataCapture.isAuthenticated = true
    marketDataCapture.connectionEpoch = 2
    rerender()
    expect(result.current.lastStreamUpdate).toBeNull()
    await waitFor(() => expect(result.current.data?.underlying_ltp).toBe(100_000))

    marketDataCapture.data = new Map([
      [
        'CRYPTO:BTCUSD',
        {
          exchange: 'CRYPTO',
          symbol: 'BTCUSD',
          lastUpdate: 1_796_000_000_020,
          updateSource: 'websocket',
          connectionEpoch: 2,
          data: { ltp: 100_090 },
        },
      ],
    ])
    rerender()
    await waitFor(() => expect(result.current.lastStreamUpdate?.getTime()).toBe(1_796_000_000_020))
  })

  it('resyncs the server clock immediately after visibility is restored', async () => {
    let requestCount = 0
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        requestCount += 1
        return new Response(
          JSON.stringify({ ...optionChainResponse(), server_ts: 1_796_000_000 + requestCount }),
          { status: 200 }
        )
      })
    )

    const { result } = renderHook(() =>
      useOptionChainLive('key', 'BTC', 'CRYPTO', 'CRYPTO', '28AUG26', 20, { enabled: true })
    )
    await waitFor(() => expect(requestCount).toBe(1))
    const firstOffset = result.current.clockOffsetMs

    Object.defineProperty(document, 'visibilityState', { configurable: true, value: 'hidden' })
    await act(async () => {
      document.dispatchEvent(new Event('visibilitychange'))
      await new Promise((resolve) => setTimeout(resolve, 0))
    })
    Object.defineProperty(document, 'visibilityState', { configurable: true, value: 'visible' })
    await act(async () => {
      document.dispatchEvent(new Event('visibilitychange'))
      await new Promise((resolve) => setTimeout(resolve, 0))
    })

    await waitFor(() => expect(requestCount).toBe(2))
    await waitFor(() => expect(result.current.clockOffsetMs).not.toBe(firstOffset))
  })
})

describe('mergeOptionChainMarketData', () => {
  function strike(value: number, call: number, put: number) {
    return { strike: value, ce: option(`BTC${value}CE`, call), pe: option(`BTC${value}PE`, put) }
  }

  it('names the forward the page reprices off, not the one the server sent', () => {
    // 24000 + 1130 - 140 is 24990, against 24030 at the strike each side.
    const polled = {
      ...optionChainResponse(),
      underlying_ltp: 24000,
      atm_strike: 24000,
      expiry_ts: Math.floor(Date.now() / 1000) + 7 * 86400,
      forward_price: 24990,
      forward_source: 'atm_pair' as const,
      chain: [strike(23950, 280, 200), strike(24000, 1130, 140), strike(24050, 182, 202)],
    }
    const ticks = new Map([
      ['CRYPTO:BTCUSD', { symbol: 'BTCUSD', exchange: 'CRYPTO', data: { ltp: 24000 } }],
    ])

    const merged = mergeOptionChainMarketData(polled, 'CRYPTO', ticks, 0)

    expect(merged.forward_price).toBe(24030)
    expect(merged.forward_source).toBe('strikes_around_atm')
  })

  it('judges carry by the time left to the expiry of the chain', () => {
    // 24000 + 2044.2 - 724.2 is 25320, 5.5% over spot: a year of carry, or 5.5% unexplained.
    const chain = [strike(24000, 2044.2, 724.2)]
    const ticks = new Map([
      ['CRYPTO:BTCUSD', { symbol: 'BTCUSD', exchange: 'CRYPTO', data: { ltp: 24000 } }],
    ])
    const expiring = (days: number) => ({
      ...optionChainResponse(),
      underlying_ltp: 24000,
      atm_strike: 24000,
      expiry_ts: Math.floor(Date.now() / 1000) + days * 86400,
      chain,
    })

    const yearOut = mergeOptionChainMarketData(expiring(365), 'CRYPTO', ticks, 0)
    const weekOut = mergeOptionChainMarketData(expiring(7), 'CRYPTO', ticks, 0)

    expect(yearOut.forward_price).toBeCloseTo(25320, 8)
    expect(yearOut.forward_source).toBe('atm_pair')
    expect(weekOut.forward_price).toBeCloseTo(25320, 8)
    expect(weekOut.forward_source).toBe('atm_pair_unconfirmed')
  })

  it('keeps the server forward and its source until a tick arrives', () => {
    const polled = {
      ...optionChainResponse(),
      underlying_ltp: 24000,
      atm_strike: 24000,
      expiry_ts: Math.floor(Date.now() / 1000) + 7 * 86400,
      forward_price: 24990,
      forward_source: 'atm_pair_unconfirmed' as const,
      chain: [strike(23950, 280, 200), strike(24000, 1130, 140), strike(24050, 182, 202)],
    }

    const merged = mergeOptionChainMarketData(polled, 'CRYPTO', new Map(), 0)

    expect(merged.forward_price).toBe(24990)
    expect(merged.forward_source).toBe('atm_pair_unconfirmed')
  })
})
