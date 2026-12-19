import { cn } from '@/lib/utils'

/*
 * Shared looks for the Strategy Builder family. Sides take the buy and sell
 * hues and nothing else; outcomes take profit and loss; codes (CE, PE, FUT)
 * and moneyness past ATM are neutral mono tags.
 */

/** Moneyness tag: ATM in the warning tone, as the source's amber; ITM and OTM neutral. */
export function moneynessTagClass(kind: 'ATM' | 'ITM' | 'OTM'): string {
  return cn(
    'inline-flex shrink-0 items-center rounded-sm px-1 font-mono text-[11px] leading-4 font-normal tracking-normal normal-case',
    kind === 'ATM' ? 'bg-warning-soft text-warning' : 'bg-raised text-text-2'
  )
}

/** The B or S chip: solid side hue. */
export function sideChipClass(side: 'BUY' | 'SELL'): string {
  return cn(
    'inline-flex shrink-0 items-center justify-center rounded-sm font-mono text-[11px] leading-4 font-medium',
    side === 'BUY' ? 'bg-buy text-on-fill' : 'bg-sell text-on-fill'
  )
}

/** A neutral mono code tag: CE, PE, FUT, an expiry, a lot count. */
export const CODE_TAG =
  'inline-flex shrink-0 items-center rounded-sm bg-raised px-1 font-mono text-[11px] leading-4 text-text-2'

/** Micro label over a field or a figure. */
export const MICRO_LABEL =
  'text-[11px] leading-4 font-medium tracking-[0.06em] text-text-3 uppercase'

/** A panel hairline that turns dashed in Analyzer. */
export const RULE = 'border-line [--tw-border-style:var(--rule-style)]'

/**
 * A notice inside a panel: the Alert primitive's grounds without its alert
 * role, so a notice that was a plain line before is not announced now.
 */
export function noticeClass(tone: 'loss' | 'warning' | 'info'): string {
  return cn(
    'rounded-md border px-3 py-1.5 text-xs leading-4 text-foreground',
    tone === 'loss' && 'border-loss/40 bg-loss-soft',
    tone === 'warning' && 'border-warning/40 bg-warning-soft',
    tone === 'info' && 'border-info/40 bg-info/16'
  )
}

/** A segmented track: two or three choices on a raised ground. 44px on a phone. */
export const SEGMENT_TRACK =
  'inline-flex h-11 w-full min-w-0 items-stretch rounded-md border-0 bg-raised p-0.5 md:h-8'

/** One choice in a segmented track; the chosen one lifts onto the surface. */
export function segmentClass(selected: boolean, mono = false): string {
  return cn(
    // A fieldset's content box does not take the fieldset's height, so a stretch
    // inside one stops at the text: the minimum height fills the track instead.
    'inline-flex min-h-10 flex-1 items-center justify-center rounded-sm border border-transparent text-xs md:min-h-7 font-medium text-text-2 transition-colors outline-none hover:text-foreground focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring disabled:pointer-events-none disabled:opacity-50',
    mono && 'font-mono',
    selected && 'border-line bg-surface text-foreground'
  )
}

/** The same hairline for the rows of a divide-y list: the rule is drawn by each child. */
export const DIVIDE_RULE = 'divide-line [&>*]:[--tw-border-style:var(--rule-style)]'

/**
 * A dialog below 768: a bottom sheet the full width of the screen, rounded on
 * top only, with room for the home indicator. Centred from 768 up. The
 * primitives cap the width from 640 (sm:max-w-lg, sm:max-w-[400px]), and a
 * plain max-md: width loses to that cap, so 640 to 767 lifts it again.
 */
export const PHONE_SHEET =
  'max-md:top-auto max-md:bottom-0 max-md:left-0 max-md:max-h-[90dvh] max-md:max-w-none sm:max-md:max-w-none max-md:translate-x-0 max-md:translate-y-0 max-md:overflow-y-auto max-md:rounded-b-none max-md:p-4 max-md:pb-[calc(1rem+env(safe-area-inset-bottom))]'

/** A dialog footer button: a 44 touch target below 768. */
export const SHEET_BUTTON = 'max-md:h-11'
