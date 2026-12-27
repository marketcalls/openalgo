/**
 * How a backtest card in the `/trading` Assistant panel reaches the chart beside it.
 *
 * The panel provides it and the chat page does not, so "Show trades on chart"
 * is offered only where there is a chart, and only for a run on that chart's
 * own instrument and interval.
 */

import { createContext, useContext } from 'react'
import type { ChartMarker } from '@/lib/trading/backtestMarkers'

export interface BacktestOnChart {
  /** The chart's instrument and interval as they are now, or `null` when no chart is up. */
  chart: () => { symbol: string; exchange: string; interval: string } | null
  /** Draw a run's trades on that chart, as the chart's own backtest does; false when none took them. */
  mark: (markers: ChartMarker[]) => boolean
}

export const BacktestOnChartContext = createContext<BacktestOnChart | null>(null)

/** The chart a backtest card may mark, or `null` off the `/trading` panel. */
export function useBacktestOnChart(): BacktestOnChart | null {
  return useContext(BacktestOnChartContext)
}
