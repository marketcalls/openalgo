import { segmentTrack, segmentVariants } from '@/components/ui/segmented'
import { cn } from '@/lib/utils'

/*
 * Shared looks for the Strategy Builder family. Sides take the buy and sell
 * hues and nothing else; outcomes take profit and loss; codes (CE, PE, FUT)
 * and moneyness past ATM are neutral mono tags.
 */

/** Moneyness tag: ATM in the warning tone; ITM and OTM neutral. */
export function moneynessTagClass(kind: 'ATM' | 'ITM' | 'OTM'): string {
  return cn(
    'inline-flex shrink-0 items-center rounded-sm px-1 font-mono text-xs leading-4 font-normal tracking-normal normal-case',
    kind === 'ATM' ? 'bg-warning-soft text-warning' : 'bg-raised text-text-2'
  )
}

/** The B or S chip: solid side hue. */
export function sideChipClass(side: 'BUY' | 'SELL'): string {
  return cn(
    'inline-flex shrink-0 items-center justify-center rounded-sm font-mono text-xs leading-4 font-medium',
    side === 'BUY' ? 'bg-buy text-on-fill' : 'bg-sell text-on-fill'
  )
}

/** A neutral mono code tag: CE, PE, FUT, an expiry, a lot count. */
export const CODE_TAG =
  'inline-flex shrink-0 items-center rounded-sm bg-raised px-1 font-mono text-xs leading-4 text-text-2'

/** Micro label over a field or a figure. */
export const MICRO_LABEL = 'text-xs leading-4 font-medium tracking-[0.06em] text-text-3 uppercase'

/** The feed tag: an outline pill with a dot, as on the books. */
export const FEED_TAG =
  'inline-flex items-center gap-1.5 rounded-full border border-line px-2 text-xs leading-5 text-text-2'

/** A panel hairline that turns dashed in Analyzer. */
export { RULE_LINE as RULE } from '@/lib/classes'

/**
 * A segmented track on a fieldset of two or three choices, full width and 44px
 * on a phone. The fieldset's own border is cleared.
 */
export const SEGMENT_TRACK = cn('inline-flex h-11 w-full min-w-0 border-0 md:h-8', segmentTrack)

/** One choice in a segmented track; the chosen one lifts onto the surface. */
export function segmentClass(selected: boolean, mono = false): string {
  return cn(
    segmentVariants({ chosen: selected }),
    // A fieldset's content box does not take the fieldset's height, so a stretch
    // inside one stops at the text: the minimum height fills the track instead.
    'min-h-10 flex-1 outline-none focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring disabled:pointer-events-none disabled:opacity-50 md:min-h-7',
    mono && 'font-mono'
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
