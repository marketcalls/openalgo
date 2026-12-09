import { webClient } from './client'
import type {
  HomeworkCandleTuple,
  HomeworkOrderTuple,
  HomeworkSessionRecord,
  PsychologyNoteInput,
} from '@/lib/homework/types'

interface SessionsEnvelope {
  status: 'success' | 'error'
  data?: Array<{
    id: string
    symbol: string
    exchange?: string
    dateISO: string
    dateLabel?: string
    currencySymbol?: string
    lotSize?: number
    orders?: HomeworkOrderTuple[]
    psychologyNotes?: PsychologyNoteInput[]
    updatedAt?: number
  }>
  count?: number
  message?: string
}

interface CandlesEnvelope {
  status: 'success' | 'error'
  source?: 'historify' | 'auto_downloaded'
  message?: string | null
  symbol: string
  resolved_symbol: string
  exchange: string
  date: string
  start_date?: string
  end_date?: string
  dates?: string[]
  days?: Record<string, HomeworkCandleTuple[]>
  candles: HomeworkCandleTuple[]
  count: number
}

export interface HomeworkSymbolOption {
  symbol: string
  exchange: string
  label: string
  source: 'preset' | 'historify' | 'watchlist' | 'atm'
  intervals?: string[]
  first_date?: string
  last_date?: string
  is_atm?: boolean
  expiry?: string
}

export interface TodayTradeGroup {
  symbol: string
  exchange: string
  dateISO: string
  lotSize: number
  orders: HomeworkOrderTuple[]
  execCount: number
  cancCount: number
}

interface TodayTradesEnvelope {
  status: 'success' | 'error'
  dateISO?: string
  mode?: 'live' | 'analyze'
  totalOrders?: number
  groups?: TodayTradeGroup[]
  message?: string
}

export const homeworkApi = {
  listSessions: async (): Promise<SessionsEnvelope['data']> => {
    const res = await webClient.get<SessionsEnvelope>('/homework/api/sessions')
    return res.data.data ?? []
  },

  saveSession: async (record: HomeworkSessionRecord): Promise<void> => {
    await webClient.post('/homework/api/sessions', {
      id: record.id,
      symbol: record.symbol,
      exchange: record.exchange || 'NSE_INDEX',
      dateISO: record.dateISO,
      dateLabel: record.dateLabel,
      currencySymbol: record.currencySymbol || '₹',
      lotSize: record.lotSize || 65,
      orders: record.orders || [],
      psychologyNotes: record.psychologyNotes || [],
      updatedAt: record.updatedAt || Date.now(),
    })
  },

  bulkSaveSessions: async (records: HomeworkSessionRecord[]): Promise<void> => {
    if (!records.length) return
    await webClient.post('/homework/api/sessions/bulk', {
      sessions: records.map((r) => ({
        id: r.id,
        symbol: r.symbol,
        exchange: r.exchange || 'NSE_INDEX',
        dateISO: r.dateISO,
        dateLabel: r.dateLabel,
        currencySymbol: r.currencySymbol || '₹',
        lotSize: r.lotSize || 65,
        orders: r.orders || [],
        psychologyNotes: r.psychologyNotes || [],
        updatedAt: r.updatedAt || Date.now(),
      })),
    })
  },

  deleteSession: async (sessionId: string): Promise<void> => {
    await webClient.delete(`/homework/api/sessions/${encodeURIComponent(sessionId)}`)
  },

  clearSessions: async (): Promise<void> => {
    await webClient.post('/homework/api/sessions/clear', {})
  },

  listSymbols: async (): Promise<HomeworkSymbolOption[]> => {
    const res = await webClient.get<{ status: string; data?: HomeworkSymbolOption[] }>(
      '/homework/api/symbols'
    )
    return res.data.data ?? []
  },

  getOrDownloadCandles: async (params: {
    symbol: string
    exchange?: string
    interval?: string
    date?: string
    startDate?: string
    endDate?: string
    autoDownload?: boolean
    forceRefresh?: boolean
  }): Promise<CandlesEnvelope> => {
    const startDate = params.startDate || params.date || ''
    const endDate = params.endDate || startDate
    const res = await webClient.get<CandlesEnvelope>('/homework/api/candles', {
      params: {
        symbol: params.symbol,
        exchange: params.exchange || '',
        ...(params.interval ? { interval: params.interval } : {}),
        date: params.date || endDate,
        start_date: startDate,
        end_date: endDate,
        auto_download: params.autoDownload === false ? '0' : '1',
        force_refresh: params.forceRefresh ? '1' : '0',
      },
    })
    return res.data
  },

  syncTodayTrades: async (): Promise<TodayTradesEnvelope> => {
    const res = await webClient.get<TodayTradesEnvelope>('/homework/api/trades/today')
    return res.data
  },
}
