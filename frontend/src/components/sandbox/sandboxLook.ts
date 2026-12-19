// Class lists the four Sandbox pages share, so the section reads as one place.

/** A panel hairline: dashed in Analyzer, solid in Live. */
export const RULE = 'border-line [--tw-border-style:var(--rule-style)]'

/** The micro label over a group of figures or rows. */
export const MICRO =
  'text-text-3 text-xs leading-4 font-medium tracking-[0.06em] uppercase font-stretch-[90%]'

/** The inset every band and panel shares: 12 below 1280, 16 from there. */
export const INSET = 'px-3 xl:px-4'

/** Controls are 44 on a phone and 32 from 768. */
export const CONTROL = 'h-11 md:h-8'

/** A figure: mono with even digits, so columns of money line up. */
export const FIGURE = 'font-mono tabular-nums'

/**
 * Real tabs drawn as a segmented control, for the in-page views. The pages
 * and their tests read them as tabs, so only the look changes. 44 on a phone,
 * where the track stretches; 28 from 768.
 */
export const SEGMENTED_LIST =
  'h-11 w-full gap-0.5 rounded-md border-0 bg-raised p-0.5 md:h-7 md:w-fit'
export const SEGMENTED_TRIGGER =
  'h-full flex-1 rounded-sm border border-transparent px-[7px] text-sm text-text-2 after:hidden data-[state=active]:border-line data-[state=active]:bg-surface data-[state=active]:text-foreground md:flex-none md:text-xs'
