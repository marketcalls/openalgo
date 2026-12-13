import type { ForwardSource } from '@/types/option-chain'
import { webClient } from './client'

export interface VolSurfaceExpiry {
  date: string
  dte: number
  /** Forward this expiry's IVs were solved off */
  forward_price?: number
  /** Where `forward_price` came from; `underlying` when no pair near the money was priced */
  forward_source?: ForwardSource
}

export interface VolSurfaceData {
  underlying: string
  underlying_ltp: number
  atm_strike: number
  strikes: number[]
  expiries: VolSurfaceExpiry[]
  surface: (number | null)[][]
}

export interface VolSurfaceResponse {
  status: 'success' | 'error'
  /** The error, or on success the expiries the surface leaves out and why. */
  message?: string
  data?: VolSurfaceData
}

export const volSurfaceApi = {
  getSurfaceData: async (params: {
    underlying: string
    exchange: string
    expiry_dates: string[]
    strike_count?: number
  }): Promise<VolSurfaceResponse> => {
    const response = await webClient.post<VolSurfaceResponse>(
      '/volsurface/api/surface-data',
      params
    )
    return response.data
  },
}
