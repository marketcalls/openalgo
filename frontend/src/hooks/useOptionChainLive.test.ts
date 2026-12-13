import { describe, expect, it } from 'vitest'
import { mergeOptionChainMarketData } from './useOptionChainLive'
import type { OptionChainResponse } from '@/types/option-chain'
import type { SymbolData } from '@/lib/MarketDataManager'

const baseResponse: OptionChainResponse = {
  status: 'success',
  underlying: 'TEST',
  underlying_symbol: 'TEST',
  underlying_exchange: 'NSE',
  underlying_ltp: 100.12345678,
  underlying_tick_size: 0.0001,
  underlying_prev_close: 100,
  expiry_date: '30DEC26',
  expiry_ts: 1893456000,
  atm_strike: 100,
  chain: [
    {
      strike: 100,
      ce: {
        symbol: 'TESTCE', label: 'ATM', ltp: 0.123456, bid: 0.123455,
        ask: 0.123457, bid_qty: 1, ask_qty: 1, open: 0, high: 0, low: 0,
        prev_close: 0, volume: 0, oi: 0, lotsize: 1, tick_size: 0.000001,
      },
      pe: null,
    },
  ],
}

const websocket = (ltp: number): SymbolData => ({
  data: { ltp },
  updateSource: 'websocket',
  connectionEpoch: 1,
} as unknown as SymbolData)

describe('option-chain WebSocket merge', () => {
  it('snaps option LTP, bid and ask with the contract tick', () => {
    const market = new Map<string, SymbolData>([
      ['NFO:TESTCE', {
        ...websocket(0.1234567),
        data: {
          ltp: 0.1234567,
          depth: { buy: [{ price: 0.1234554, quantity: 2 }], sell: [{ price: 0.1234576, quantity: 3 }] },
        },
      } as unknown as SymbolData],
    ])
    const result = mergeOptionChainMarketData(baseResponse, 'NFO', market, 0)
    expect(result.chain[0].ce?.ltp).toBe(0.123457)
    expect(result.chain[0].ce?.bid).toBe(0.123455)
    expect(result.chain[0].ce?.ask).toBe(0.123458)
  })

  it('preserves raw underlying LTP and underlying tick metadata through merging', () => {
    const rawUnderlying = 100.12345678
    const response = { ...baseResponse, underlying_ltp: rawUnderlying }
    const market = new Map<string, SymbolData>([['NSE:TEST', websocket(rawUnderlying)]])
    const result = mergeOptionChainMarketData(response, 'NFO', market, 0)
    expect(result.underlying_ltp).toBe(rawUnderlying)
    expect(result.underlying_tick_size).toBe(0.0001)
  })

  it('snaps option LTP to a 0.0001 contract tick', () => {
    const response = {
      ...baseResponse,
      chain: [{
        strike: 100,
        ce: { ...baseResponse.chain[0].ce!, tick_size: 0.0001, ltp: 12.3456 },
        pe: null,
      }],
    }
    const market = new Map<string, SymbolData>([['NFO:TESTCE', websocket(12.34567)]])
    const result = mergeOptionChainMarketData(response, 'NFO', market, 0)
    expect(result.chain[0].ce?.ltp).toBe(12.3457)
  })

  it('leaves option market prices unchanged without tick metadata', () => {
    const response = {
      ...baseResponse,
      chain: [{
        strike: 100,
        ce: { ...baseResponse.chain[0].ce!, tick_size: undefined, ltp: 0.12345678 },
        pe: null,
      }],
    }
    const market = new Map<string, SymbolData>([['NFO:TESTCE', websocket(0.12345679)]])
    const result = mergeOptionChainMarketData(response, 'NFO', market, 0)
    expect(result.chain[0].ce?.ltp).toBe(0.12345679)
  })
})
