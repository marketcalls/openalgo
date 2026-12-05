import { describe, expect, it } from 'vitest'
import {
  canonicalHomeworkSymbol,
  mergeHomeworkSessionRecords,
  normalizeTradesOnlyBatch,
} from './parser'
import type { HomeworkSessionRecord } from './types'

describe('normalizeTradesOnlyBatch', () => {
  it('splits multi-day session arrays without letting fallback date override item dates', () => {
    const payload = [
      {
        symbol: 'NIFTY',
        exchange: 'NSE_INDEX',
        date: '2026-11-25',
        lotSize: 65,
        orders: [
          [1, '09:52', '09:52 AM', 'BUY', 'Market', '25800 CE', 65, 1, 225.3, 'LE', 'EXECUTED'],
        ],
        psychologyNotes: [],
      },
      {
        symbol: 'NIFTY',
        exchange: 'NSE_INDEX',
        date: '2026-11-26',
        lotSize: 65,
        orders: [
          [1, '09:15', '09:15 AM', 'BUY', 'Market', '25800 CE', 130, 2, 209.05, 'LE', 'EXECUTED'],
          [2, '09:16', '09:16 AM', 'SELL', 'Market', '25800 CE', 130, 2, 217.35, 'LX', 'EXECUTED'],
        ],
        psychologyNotes: [],
      },
      {
        symbol: 'NIFTY',
        exchange: 'NSE_INDEX',
        date: '2026-11-27',
        lotSize: 65,
        orders: [
          [1, '12:35', '12:35 PM', 'BUY', 'Market', '25700 CE', 130, 2, 162.0, 'LE', 'EXECUTED'],
        ],
        psychologyNotes: [],
      },
    ]

    const result = normalizeTradesOnlyBatch(payload, {
      symbol: 'BANKNIFTY',
      exchange: 'BSE_INDEX',
      dateISO: '2026-11-29',
      lotSize: 30,
    })

    expect(result).toHaveLength(3)
    expect(result.map((r) => r.dateISO)).toEqual(['2026-11-25', '2026-11-26', '2026-11-27'])
    expect(result.every((r) => r.symbol === 'NIFTY' && r.exchange === 'NSE_INDEX')).toBe(true)
    expect(result[0].orders[0][5]).toBe('25800 CE')
    expect(result[1].orders).toHaveLength(2)
    expect(result[2].orders[0][8]).toBe(162.0)
  })

  it('uses fallbacks when parsing a raw array of order tuples without metadata', () => {
    const rawOrders = [
      [1, '09:24', '09:24 AM', 'BUY', 'Limit', '25850 CE', 130, 2, 182.5, 'LE', 'EXECUTED'],
    ]

    const result = normalizeTradesOnlyBatch(rawOrders, {
      symbol: 'NIFTY',
      exchange: 'NSE_INDEX',
      dateISO: '2026-11-29',
      lotSize: 65,
    })

    expect(result).toHaveLength(1)
    expect(result[0].dateISO).toBe('2026-11-29')
    expect(result[0].symbol).toBe('NIFTY')
    expect(result[0].orders).toHaveLength(1)
  })
})

describe('canonicalHomeworkSymbol & mergeHomeworkSessionRecords', () => {
  it('normalizes Nifty / NIFTY 50 aliases to WebSocket symbol NIFTY while preserving demo label', () => {
    expect(canonicalHomeworkSymbol('Nifty')).toBe('NIFTY')
    expect(canonicalHomeworkSymbol('NIFTY 50')).toBe('NIFTY')
    expect(canonicalHomeworkSymbol('Nifty 50')).toBe('NIFTY')
    expect(canonicalHomeworkSymbol('NIFTY50')).toBe('NIFTY')
    expect(canonicalHomeworkSymbol('NIFTY 50 (DEMO)')).toBe('NIFTY 50 (DEMO)')
  })

  it('merges NIFTY candles with NIFTY 50 orders and psychology notes without double counting', () => {
    const niftyCandlesOnly: HomeworkSessionRecord = {
      id: 'NIFTY::2026-11-26',
      symbol: 'NIFTY',
      exchange: 'NSE_INDEX',
      dateISO: '2026-11-26',
      dateLabel: 'Thu, 26 Nov 2026',
      currencySymbol: '₹',
      lotSize: 65,
      hasRawCandles: true,
      candles: [['09:15', 24100, 24120, 24090, 24110, 100]],
      orders: [],
      psychologyNotes: [],
      updatedAt: 100,
    }
    const nifty50Trades: HomeworkSessionRecord = {
      id: 'NIFTY 50::2026-11-26',
      symbol: 'NIFTY 50',
      exchange: 'NSE_INDEX',
      dateISO: '2026-11-26',
      dateLabel: 'Thu, 26 Nov 2026',
      currencySymbol: '₹',
      lotSize: 65,
      hasRawCandles: false,
      candles: [],
      orders: [[1, '09:15', '09:15 AM', 'BUY', 'Market', '25800 CE', 130, 2, 209.05, 'LE', 'EXECUTED']],
      psychologyNotes: [
        {
          id: 'n1',
          tag: 'Disciplined',
          tone: 'green',
          title: 'Good entry',
          startTime: '09:15',
          endTime: '09:30',
          body: 'Waited for confirmation.',
        },
      ],
      updatedAt: 200,
    }

    const merged = mergeHomeworkSessionRecords(niftyCandlesOnly, nifty50Trades, 'NIFTY')
    expect(merged.id).toBe('NIFTY::2026-11-26')
    expect(merged.symbol).toBe('NIFTY')
    expect(merged.candles).toHaveLength(1)
    expect(merged.orders).toHaveLength(1)
    expect(merged.psychologyNotes).toHaveLength(1)
  })
})
