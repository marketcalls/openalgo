/*
 * Class strings and tone maps the four strategy-module pages share. Kept apart
 * from the components so a component file exports components only.
 */
import type { StrategyLiveStatus } from '@/api/strategy_module'
import type { StrategyStatus } from '@/types/strategy_module'

// Panel hairlines turn dashed in Analyzer; row lines inside a list stay solid.
export const RULE = '[--tw-border-style:var(--rule-style)]'

/** The small uppercase label over a field, a stat or a group. */
export const MICRO =
  'text-xs leading-4 font-medium tracking-[0.06em] text-text-3 uppercase font-stretch-[90%]'

/** Page and panel insets: 12 below 1280, 16 above. */
export const INSET = 'px-3 xl:px-4'

/** A native select drawn like the Input primitive, 44 high on a phone. */
export const SELECT_CLASS =
  'bg-raised border-edge text-foreground h-8 w-full min-w-0 rounded-md border px-[9px] text-sm outline-none transition-colors focus-visible:border-brand focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:cursor-not-allowed disabled:opacity-50 max-md:h-11 max-md:text-base'

/** Fields grow to the 44 touch height below 768. */
export const FIELD_TOUCH = 'max-md:h-11'

/** The frame of a row of native buttons that pick one of a few values. */
export const SEG_GROUP =
  'bg-raised border-line flex h-8 min-w-0 gap-0.5 rounded-md border p-0.5 max-md:h-11'

/** One button inside SEG_GROUP; the chosen one sits raised on the surface. */
export function segItem(selected: boolean, extra?: string): string {
  return [
    'flex-1 rounded-sm px-2 text-sm font-medium whitespace-nowrap transition-colors disabled:cursor-not-allowed disabled:opacity-40 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring',
    selected
      ? 'bg-surface text-foreground shadow-[0_0_0_1px_var(--color-line)]'
      : 'text-text-2 hover:text-foreground',
    extra ?? '',
  ].join(' ')
}

/** The chosen B or S segment takes its side's hue: buy blue, sell orange. */
export function positionSegItem(position: 'B' | 'S', selected: boolean): string {
  if (!selected) return segItem(false)
  return segItem(
    true,
    position === 'B'
      ? '!bg-buy-soft !text-buy !shadow-[0_0_0_1px_var(--color-buy)]'
      : '!bg-sell-soft !text-sell !shadow-[0_0_0_1px_var(--color-sell)]'
  )
}

type PillVariant =
  | 'status-working'
  | 'status-done'
  | 'status-failed'
  | 'status-warning'
  | 'status-off'
  | 'status-unknown'

/** A strategy's status as a dot and its own word: running works, stopped is off. */
export function strategyStatusPill(status: StrategyStatus): PillVariant {
  switch (status) {
    case 'running':
      return 'status-working'
    case 'errored':
      return 'status-failed'
    case 'paused':
      return 'status-unknown'
    default:
      return 'status-off'
  }
}

/** A local order's status: complete is done, rejected failed, cancelled off. */
export function orderStatusPill(status: string): PillVariant {
  if (status === 'complete') return 'status-done'
  if (status === 'rejected') return 'status-failed'
  if (status === 'cancelled') return 'status-off'
  return 'status-working'
}

/** The live feed's state: polling is still current but slower, so it is not "working". */
export function liveStatusPill(status: StrategyLiveStatus): PillVariant {
  switch (status) {
    case 'live':
    case 'connecting':
      return 'status-working'
    case 'polling':
      return 'status-unknown'
    case 'error':
      return 'status-failed'
    default:
      return 'status-off'
  }
}

/** A leg's state: open works, closed is done, rejected failed, configured off. */
export function legStatePill(state: string): PillVariant {
  if (state === 'open') return 'status-working'
  if (state === 'closed') return 'status-done'
  if (state === 'rejected') return 'status-failed'
  return 'status-off'
}

/** A side or position word: buy hues for long and B, sell hues for short and S. */
export function sideBadge(side: string | null | undefined): 'buy' | 'sell' | 'secondary' {
  if (side === 'B' || side === 'long' || side === 'BUY') return 'buy'
  if (side === 'S' || side === 'short' || side === 'SELL') return 'sell'
  return 'secondary'
}

/** Event severity is a state, not money: critical in loss, warn in warning, info quiet. */
export function severityBadge(severity: string): 'loss' | 'warning' | 'secondary' {
  if (severity === 'critical') return 'loss'
  if (severity === 'warn') return 'warning'
  return 'secondary'
}

/** The line under a field: quiet by default; a problem adds text-warning or text-loss. */
export const HINT = 'text-xs leading-4 text-text-3'

/** A native checkbox in the accent hue. */
export const CHECKBOX = 'accent-brand size-4 shrink-0'

/** A choice drawn as a tile with a radio mark; the chosen one takes the accent edge. */
export function choiceTile(selected: boolean, unavailable: boolean): string {
  return [
    'flex min-w-0 gap-2.5 rounded-md border p-3 text-left transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring',
    selected
      ? 'border-brand bg-brand-soft shadow-[inset_0_0_0_1px_var(--color-brand)]'
      : 'border-line bg-surface hover:bg-raised',
    unavailable ? 'cursor-not-allowed opacity-40' : '',
  ].join(' ')
}
