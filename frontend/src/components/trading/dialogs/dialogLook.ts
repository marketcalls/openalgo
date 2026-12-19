/**
 * The look the chart's own short forms share: chart settings, the Renko and
 * point and figure form, a study's settings, the study picker and the chart
 * data download.
 *
 * They are drawn over the pane they belong to rather than portalled, so each
 * brings its own scrim, panel, header, tab strip and footer. Written once here
 * so the five read as one family, and so a change to that family is an edit
 * in one place. Every colour is a theme token, so the three looks follow.
 * The two drawn parts, the close button and the select caret, are in
 * `DialogParts.tsx`, so this file holds class strings only.
 *
 * Below 768 every control a finger presses reaches 44, the terminal's touch
 * height, while the drawn size on a desktop stays the dense one.
 */
import { cn } from '@/lib/utils'

/** A hairline that turns dashed in Analyzer. Add the border side on the element. */
export const RULE = 'border-line [--tw-border-style:var(--rule-style)]'

/** A micro label: 12px spaced capitals at 90% width, in the quietest text. */
export const MICRO =
  'text-xs leading-4 font-medium tracking-[0.06em] uppercase font-stretch-[90%] text-text-3 whitespace-nowrap'

/** The layer over the pane that centres the panel, without a ground of its own. */
export const SCRIM_BARE = 'absolute inset-0 z-40 flex items-center justify-center'

/** The scrim over the pane. Pressing it closes the form, as before. */
export const SCRIM = `${SCRIM_BARE} bg-[var(--scrim)]`

/**
 * The floating panel: overlay ground, a hairline, radius 12 and the one shadow.
 * It is a size container, so a form can tighten its columns when the pane it
 * sits over is narrow, as on a phone, whatever the window's width.
 */
export const PANEL =
  '@container flex max-h-[92%] max-w-[calc(100%-24px)] flex-col rounded-xl border border-line bg-overlay text-foreground shadow-overlay'

/**
 * The label and control columns of a dense form. Under 320 of panel the
 * control column narrows to 120 so a label keeps room for a word.
 */
export const FORM_COLUMNS =
  'grid grid-cols-[minmax(0,1fr)_150px] items-center gap-x-5 @max-xs:grid-cols-[minmax(0,1fr)_120px] @max-xs:gap-x-3'

/** Title row: the title at the left, the close button at the right. */
export const HEADER = 'flex shrink-0 items-center justify-between gap-3 pt-4 pr-4 pb-2 pl-5'

/**
 * The dialog's title. It wraps rather than cuts, so a long study or script
 * name in a study's settings reads in full.
 */
export const TITLE = 'min-w-0 break-words text-base leading-6 font-semibold text-foreground'

/** The scrolling body under the title or the tabs. */
export const BODY = 'min-h-0 flex-1 overflow-y-auto px-5 pt-4 pb-5'

/** What a pressable row or control grows to below 768. */
export const TOUCH = 'max-md:min-h-11'

/** A footer button's size below 768, the Button primitive's touch size. */
export const TOUCH_BUTTON = 'max-md:h-11 max-md:px-[15px]'

/**
 * The hairline under the tab strip. It sits on a wrapper round the strip, and
 * the strip reaches 1 into it, so the current tab's accent rule lies over the
 * hairline instead of above it. The strip itself cannot carry the hairline:
 * it scrolls, and a scrolling box clips whatever a tab pushes past its edge.
 */
export const TAB_RULE = `shrink-0 border-b ${RULE}`

/**
 * The underline tab strip, inside TAB_RULE: 36 high with the hairline. It
 * scrolls sideways rather than wrapping, so moving between tabs never changes
 * the height.
 */
export const TAB_STRIP =
  'relative -mb-px flex h-9 shrink-0 items-stretch gap-4 overflow-x-auto no-scrollbar px-5 max-md:h-11'

/**
 * One tab. The current one is in the text colour over a 2px accent rule. The
 * focus ring is drawn inside the tab, because the strip clips what overflows.
 */
export function tabClass(current: boolean): string {
  return cn(
    'flex shrink-0 items-center border-y-2 border-transparent text-sm leading-5 font-medium whitespace-nowrap transition-colors duration-120 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring',
    current ? 'border-b-brand text-foreground' : 'text-text-2 hover:text-foreground'
  )
}

/**
 * The footer: the secondary action at the left, Cancel and the confirming
 * action at the right. When the three do not fit, the pair wraps under the
 * secondary action and keeps to the right.
 */
export const FOOTER = `flex shrink-0 flex-wrap items-center justify-between gap-2 border-t px-5 py-3 ${RULE}`

/** The group of Cancel and the confirming action inside the footer. */
export const FOOTER_ACTIONS = 'ml-auto flex items-center gap-2'

/**
 * A field box in the dense forms: 28 high on the raised ground with the edge
 * outline, and the accent outline while it has the keyboard. Below 768 it
 * reaches 44 with 16px text, since a phone browser zooms the page into a smaller field.
 */
export const FIELD =
  'h-7 rounded-md border border-edge bg-raised px-[7px] text-xs text-foreground outline-none transition-colors duration-120 placeholder:text-text-3 focus-visible:border-brand focus-visible:outline-solid focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:cursor-not-allowed disabled:opacity-50 aria-invalid:border-loss max-md:h-11 max-md:text-base'

/**
 * A native colour input drawn as the swatch the boards show: a 28 square on
 * the raised ground holding a 20 chip of the colour, 44 below 768.
 */
export const SWATCH =
  'size-7 max-md:size-11 shrink-0 cursor-pointer rounded-md border border-edge bg-raised p-0 transition-colors duration-120 hover:border-text-2 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:cursor-not-allowed disabled:opacity-50 [&::-moz-color-swatch]:rounded-sm [&::-moz-color-swatch]:border-0 [&::-webkit-color-swatch-wrapper]:p-[3px] [&::-webkit-color-swatch]:rounded-sm [&::-webkit-color-swatch]:border-0'

/**
 * A native radio drawn as the boards' circle: edge outline on the raised
 * ground, and an accent ring round a dot of the text on the accent when on.
 */
export const RADIO =
  'size-4 shrink-0 cursor-pointer appearance-none rounded-full border border-edge bg-raised transition-colors duration-120 checked:border-[5px] checked:border-brand checked:bg-on-brand focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:cursor-not-allowed disabled:opacity-50'
