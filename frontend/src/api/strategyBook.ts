import { webClient } from './client'

export type StrategyDeploymentMode = 'default' | 'live' | 'sandbox'
export type StrategyBookViewMode = 'all' | 'live' | 'sandbox' | 'current'
export type ExecutionMode = 'live' | 'sandbox'

export interface StrategySchedule {
  start: string
  stop: string
  days: string[]
}

export interface StrategySummaryRow {
  strategy: string
  order_tag: string
  source: 'python' | 'custom' | 'untagged'
  python_id: string | null
  file_name: string | null
  exchange: string | null
  deployed_on: string | null
  runtime_status: 'running' | 'scheduled' | 'stopped' | null
  schedule: StrategySchedule | null
  capital: number | null
  multiplier: number
  broker_label: string
  deployment_mode: StrategyDeploymentMode
  effective_mode: ExecutionMode
  open_positions: number
  total_positions: number
  open_orders: number
  total_orders: number
  total_trades: number
  total_value: number
  realized_pnl: number
  today_realized_pnl: number
  unrealized_pnl: number
  total_pnl: number
  today_total_pnl: number
  roi_percent: number | null
  modes_present: ExecutionMode[]
  live_open_positions: number
  sandbox_open_positions: number
  live_open_orders: number
  sandbox_open_orders: number
}

export interface StrategyPositionRow {
  strategy: string
  raw_strategy?: string
  mode: ExecutionMode
  symbol: string
  exchange: string
  product: string
  quantity: number
  average_price: number
  ltp: number | null
  value: number
  realized_pnl: number
  today_realized_pnl: number
  unrealized_pnl: number
  total_pnl: number
  today_total_pnl: number
}

export interface StrategyOrderRow {
  strategy: string
  raw_strategy?: string
  mode: ExecutionMode
  orderid: string
  symbol: string
  exchange: string
  action: string
  quantity: number | string
  price: number | string
  trigger_price?: number | string
  pricetype: string
  product: string
  order_status: string
  timestamp: string
}

export interface StrategyTradeRow {
  strategy: string
  raw_strategy?: string
  mode: ExecutionMode
  orderid: string
  symbol: string
  exchange: string
  product: string
  action: string
  quantity: number | string
  average_price: number | string
  trade_value: number | string
  timestamp: string
}

export interface StrategyBookSummary {
  total_strategies: number
  live_deployed_count: number
  sandbox_deployed_count: number
  open_positions: number
  open_orders: number
  total_orders: number
  total_trades: number
  realized_pnl: number
  unrealized_pnl: number
  total_pnl: number
}

export interface StrategyBookResponse {
  status: 'success' | 'error'
  message?: string
  broker?: string
  global_mode: ExecutionMode
  view_mode: ExecutionMode | 'all'
  strategies: StrategySummaryRow[]
  positions: StrategyPositionRow[]
  orders: StrategyOrderRow[]
  trades: StrategyTradeRow[]
  summary: StrategyBookSummary
  warnings: string[]
}

export interface DeploymentUpdatePayload {
  strategy: string
  mode: StrategyDeploymentMode
  capital?: number | null
  multiplier?: number
  order_tag?: string | null
  update_metadata?: boolean
}

export interface DeploymentUpdateResponse {
  status: 'success' | 'error'
  message?: string
  strategy?: string
  deployment_mode?: StrategyDeploymentMode
  effective_mode?: ExecutionMode
}

export interface StrategyActionResponse {
  status: 'success' | 'partial' | 'error'
  message?: string
  strategy?: string
  mode?: ExecutionMode
  closed?: number
  cancelled?: number
  failed?: number
}

export const strategyBookApi = {
  getData: async (
    mode: StrategyBookViewMode = 'all',
    strategy?: string
  ): Promise<StrategyBookResponse> => {
    const params: Record<string, string> = { mode }
    if (strategy) {
      params.strategy = strategy
    }
    const response = await webClient.get<StrategyBookResponse>('/api/strategy-book/data', {
      params,
    })
    return response.data
  },

  setDeployment: async (
    strategyOrPayload: string | DeploymentUpdatePayload,
    mode?: StrategyDeploymentMode
  ): Promise<DeploymentUpdateResponse> => {
    const payload: DeploymentUpdatePayload =
      typeof strategyOrPayload === 'string'
        ? { strategy: strategyOrPayload, mode: mode ?? 'default' }
        : strategyOrPayload
    const response = await webClient.post<DeploymentUpdateResponse>(
      '/api/strategy-book/deployment',
      payload
    )
    return response.data
  },

  deleteStrategy: async (strategy: string): Promise<StrategyActionResponse> => {
    const response = await webClient.post<StrategyActionResponse>('/api/strategy-book/delete', {
      strategy,
    })
    return response.data
  },

  closePositions: async (
    strategy: string,
    mode: ExecutionMode
  ): Promise<StrategyActionResponse> => {
    const response = await webClient.post<StrategyActionResponse>(
      '/api/strategy-book/close-positions',
      { strategy, mode }
    )
    return response.data
  },

  cancelOrders: async (strategy: string, mode: ExecutionMode): Promise<StrategyActionResponse> => {
    const response = await webClient.post<StrategyActionResponse>(
      '/api/strategy-book/cancel-orders',
      { strategy, mode }
    )
    return response.data
  },
}
