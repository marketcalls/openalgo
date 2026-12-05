import { webClient } from './client'

export type RecorderEntryKind = 'symbol' | 'auto_fut' | 'auto_opt' | 'auto_strike'

export interface RecorderEntry {
  id: string
  kind: RecorderEntryKind
  symbol: string
  exchange: string
  label?: string
  mode?: 'LTP' | 'Quote' | 'Depth'
  enabled: boolean
  underlying?: string
  offset?: string
  option_type?: 'CE' | 'PE'
  strike_step?: number
  ladder_count?: number
  ladder_index?: number
  // Live status fields returned by /status
  resolved_symbol?: string
  subscribed?: boolean
  resolve_error?: string | null
  last_ltp?: number | null
  last_volume?: number | null
  last_oi?: number | null
  last_tick_at?: string | null
  ticks_today?: number
  bars_written_today?: number
}

export interface RecorderConfig {
  auto_enabled: boolean
  market_hours_only: boolean
  market_start: string
  market_end: string
  fill_empty_seconds: boolean
  save_raw_ticks: boolean
  symbols: RecorderEntry[]
  updated_at?: string | null
}

export interface RecorderStatus {
  running: boolean
  state: 'recording' | 'armed' | 'waiting_auth' | 'outside_hours' | 'stopped' | 'error'
  state_reason: string
  manual_override: boolean | null
  broker: string | null
  has_api_key: boolean
  ws_connected: boolean
  broker_limits: {
    max_quote_symbols: number
    max_per_request: number
    note: string
  }
  config: RecorderConfig
  entries: RecorderEntry[]
  stats: {
    total_ticks: number
    total_bars_written: number
    pending_bars: number
    ticks_per_sec: number
    subscribed_count: number
    enabled_count: number
    last_flush_at: string | null
    started_at: string | null
    flush_errors: number
    last_error: string | null
  }
}

interface Envelope<T> {
  status: 'success' | 'error'
  data: T
  message?: string
}

export const secondsRecorderApi = {
  getStatus: async (): Promise<RecorderStatus> => {
    const res = await webClient.get<Envelope<RecorderStatus>>(
      '/historify/api/seconds-recorder/status'
    )
    return res.data.data
  },

  updateConfig: async (patch: Partial<RecorderConfig>): Promise<RecorderConfig> => {
    const res = await webClient.post<Envelope<RecorderConfig>>(
      '/historify/api/seconds-recorder/config',
      patch
    )
    return res.data.data
  },

  start: async (): Promise<RecorderStatus> => {
    const res = await webClient.post<Envelope<RecorderStatus>>(
      '/historify/api/seconds-recorder/start'
    )
    return res.data.data
  },

  stop: async (): Promise<RecorderStatus> => {
    const res = await webClient.post<Envelope<RecorderStatus>>(
      '/historify/api/seconds-recorder/stop'
    )
    return res.data.data
  },

  autoMode: async (): Promise<RecorderStatus> => {
    const res = await webClient.post<Envelope<RecorderStatus>>(
      '/historify/api/seconds-recorder/auto'
    )
    return res.data.data
  },

  resetDefaults: async (): Promise<RecorderStatus> => {
    const res = await webClient.post<Envelope<RecorderStatus>>(
      '/historify/api/seconds-recorder/defaults'
    )
    return res.data.data
  },

  resolveNow: async (): Promise<RecorderStatus> => {
    const res = await webClient.post<Envelope<RecorderStatus>>(
      '/historify/api/seconds-recorder/resolve'
    )
    return res.data.data
  },
}
