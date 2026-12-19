// Formatting and look helpers the strategy detail tabs share.

import {
  LIVE_POLL_MS,
  type StrategyLiveState,
  type StrategyLiveStatus,
} from '@/api/strategy_module'
import { PHONE_QUERY } from '@/lib/breakpoints'
import type { Strategy } from '@/types/strategy_module'

/** Below 768 the detail tables become list rows and the header actions take the full width. */
export const PHONE = PHONE_QUERY

/**
 * One cell of a stat strip. Each cell draws its right and bottom hairline as a
 * border (dashed in Analyzer, which a shadow cannot be) and reaches 1px past
 * its track, so the strip's overflow-hidden clips the outer ones and a short
 * last row ends clean.
 */
export const STAT_CELL =
  'flex min-w-0 flex-col gap-1 p-3 xl:p-4 -mr-px -mb-px border-r border-b border-line [--tw-border-style:var(--rule-style)]'

/** A broker figure, or the word for one the broker did not send. */
export function brokerNumber(value: number | null, fractionDigits = 2): string {
  return value === null ? 'Unavailable' : value.toFixed(fractionDigits)
}

/** What the live badge means, spelled out for the tooltip. */
export function liveStatusHint(status: StrategyLiveStatus): string {
  switch (status) {
    case 'live':
      return 'Streaming from the strategy room on the shared connection.'
    case 'connecting':
      return 'Connected, waiting for the first snapshot.'
    case 'polling':
      return `Socket unavailable, so the checkpoint is being read every ${LIVE_POLL_MS / 1000}s instead. The numbers are current, just slower.`
    case 'error':
      return 'Could not subscribe to this strategy. The figures below may be stale.'
    default:
      return 'Not streaming: the strategy is not running.'
  }
}

/**
 * The live badge's word. Named for what it is: polling numbers are still
 * correct, just slower, and saying "live" while the socket is down is the
 * failure this badge exists to make visible.
 */
export function liveStatusLabel(status: StrategyLiveStatus): string {
  switch (status) {
    case 'live':
    case 'connecting':
    case 'polling':
    case 'error':
      return status
    default:
      return 'idle'
  }
}

/** The run whose broker book a tab reads, or null when there is none to read. */
export function brokerBookRunId(
  strategy: Strategy,
  live: StrategyLiveState,
  latestFinalizedRunId: number | null = null
): number | null {
  // A newly started run can be present in the strategy row before the first
  // socket/checkpoint frame replaces the prior run. While running, the store's
  // current owner wins so an old frame can never label the new broker book.
  if (strategy.status === 'running' && strategy.current_run_id !== null) {
    return strategy.current_run_id
  }
  // A stopped strategy has no current_run_id. Its newest durable run row is
  // authoritative over a socket/checkpoint value retained from before stop.
  if (strategy.status === 'stopped' && latestFinalizedRunId !== null) {
    return latestFinalizedRunId
  }
  return live.runId ?? strategy.current_run_id
}
