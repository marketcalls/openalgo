import { webClient } from './client'

export interface NiftyOptionsConfig {
  strategy_name: string
  script_file: string
  script_inputs: Record<string, string | number | boolean>
  underlying: string
  underlying_exchange: string
  option_exchange: string
  interval: '1s' | '2s' | '3s' | '5s' | '10s' | '15s' | '1m' | '3m' | '5m' | '15m'
  lots: number
  product: 'MIS' | 'NRML'
  expiry_rank: 'current_week' | 'next_week' | 'monthly'
  ce_offset: string
  pe_offset: string
  trade_direction: 'BOTH' | 'CE_ONLY' | 'PE_ONLY'
  entry_window: string
  eod_squareoff_time: string
  pause_new_entries: boolean
  option_sl_pct: number | null
  option_target_pct: number | null
  option_trail_activate_pct: number | null
  option_trail_step_pct: number | null
  max_trades_per_day: number
  daily_max_loss_inr: number | null
  cooldown_seconds: number
  poll_seconds: number
  history_days: number
  updated_at: string | null
}

export interface ActiveOptionLeg {
  direction: 'CE' | 'PE'
  symbol: string
  exchange: string
  action: 'BUY'
  quantity: number
  lots: number
  lotsize: number
  product: string
  entry_price: number
  entry_order_id: string
  entered_at: string
  highest_ltp: number
}

export interface NiftyOptionsState {
  trade_date: string
  mode: 'analyze' | 'live' | null
  active_leg: ActiveOptionLeg | null
  trades_today: number
  realized_pnl_today: number
  last_bar_time: number | null
  eod_squared_off_date: string | null
  halted_reason: string | null
  last_signal: string | null
  updated_at: string | null
}

export interface LogFileSummary {
  name: string
  size_kb: number
  modified_at: string
}

export interface NiftyOptionsStatus {
  running: boolean
  busy: boolean
  pid: number | null
  started_at: string | null
  log_file: string | null
  mode: 'analyze' | 'live'
  config: NiftyOptionsConfig
  state: NiftyOptionsState
  logs: LogFileSummary[]
}

export interface CompiledScriptInput {
  name?: string
  key?: string
  label?: string
  type?: 'bool' | 'number' | 'string'
  kind?: 'bool' | 'number' | 'string'
  default?: unknown
  min?: number | null
  max?: number | null
  step?: number | null
  options?: unknown[] | null
  group?: string
  tooltip?: string | null
}

export interface CompiledStrategySummary {
  file: string
  title: string
  inputs: CompiledScriptInput[]
}

export interface NiftyBacktestRequest {
  script_file: string
  script_inputs?: Record<string, string | number | boolean>
  interval: '1s' | '2s' | '3s' | '5s' | '10s' | '15s' | '1m' | '3m' | '5m' | '15m'
  start_date: string
  end_date: string
  lots: number
  trade_direction: 'BOTH' | 'CE_ONLY' | 'PE_ONLY'
  ce_offset: string
  pe_offset: string
  option_mode: 'spot_only' | 'recorded_or_synthetic'
  initial_capital?: number
}

export interface NiftyBacktestTrade {
  direction: 'CE' | 'PE'
  strike: number
  entry_time: number
  exit_time: number
  entry_price: number
  exit_price: number
  quantity: number
  pnl: number
  price_source: string
}

export interface NiftyBacktestResult {
  summary: {
    initial_capital: number
    final_equity: number
    net_profit: number
    total_trades: number
    winning_trades: number
    win_rate_pct: number
    max_drawdown_pct: number
    bar_count: number
    lots: number
    quantity: number
    option_mode: string
  }
  data_coverage: {
    spot_bars: number
    recorded_option_trades: number
    synthetic_option_trades: number
  }
  trades: NiftyBacktestTrade[]
  equity: Array<{ time: number; equity: number }>
}

export const niftyOptionsApi = {
  async getStatus(): Promise<NiftyOptionsStatus> {
    const { data } = await webClient.get('/nifty-options/api/status')
    return data
  },

  async getScripts(): Promise<CompiledStrategySummary[]> {
    const { data } = await webClient.get('/nifty-options/api/scripts')
    return data.scripts ?? []
  },

  async updateConfig(patch: Partial<NiftyOptionsConfig>): Promise<NiftyOptionsConfig> {
    const { data } = await webClient.put('/nifty-options/api/config', patch)
    return data.config
  },

  async start(): Promise<{ status: string; pid?: number; message?: string }> {
    const { data } = await webClient.post('/nifty-options/api/start')
    return data
  },

  async pause(): Promise<{ status: string; message?: string }> {
    const { data } = await webClient.post('/nifty-options/api/pause')
    return data
  },

  async stop(): Promise<{ status: string; message?: string }> {
    const { data } = await webClient.post('/nifty-options/api/stop')
    return data
  },

  async squareOff(): Promise<{ status: string; message?: string }> {
    const { data } = await webClient.post('/nifty-options/api/squareoff')
    return data
  },

  async getLogContent(filename: string): Promise<string> {
    const { data } = await webClient.get(`/nifty-options/api/logs/${encodeURIComponent(filename)}`)
    return data.content ?? ''
  },

  async runBacktest(payload: NiftyBacktestRequest): Promise<NiftyBacktestResult> {
    const { data } = await webClient.post('/nifty-options/api/backtest', payload)
    return data
  },
}
