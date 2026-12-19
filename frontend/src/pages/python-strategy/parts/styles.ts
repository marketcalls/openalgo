import { cn } from '@/lib/utils'

/*
 * Class strings the Python strategy pages share. Kept apart from the
 * components so a component file exports components only.
 */

// Panel hairlines turn dashed in Analyzer; row lines inside a list stay solid.
export const RULE = '[--tw-border-style:var(--rule-style)]'

export const MICRO =
  'text-xs leading-4 font-medium tracking-[0.06em] text-text-3 uppercase font-stretch-[90%]'

/** The inset of a band, panel header or row: 12 below 1280, 16 from there. */
export const INSET = 'px-3 xl:px-4'

/** A page action in a band: 44 on a phone, 36 on a tablet, 32 on desktop. */
export const BAND_BUTTON = 'h-11 px-3 md:h-9 xl:h-8 xl:px-[11px]'

/** A field: 44 on a phone, where every tap target reaches 44, and 36 from 768. */
export const FIELD = 'h-11 md:h-9'

/*
 * The exchange control stays the native select the tests and the operating
 * system's picker read; it takes the SelectTrigger look and a drawn chevron.
 */
export const NATIVE_SELECT =
  'border-edge bg-raised text-foreground h-11 w-full min-w-0 appearance-none truncate rounded-md border pr-8 pl-[9px] text-base transition-colors outline-none md:h-9 md:text-sm focus-visible:border-brand focus-visible:outline-solid focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring'

/** The chevron drawn over the native select's right end. */
export const SELECT_CHEVRON =
  'text-text-3 pointer-events-none absolute top-1/2 right-2 size-4 -translate-y-1/2'

export const FIELD_HINT = 'text-text-2 text-xs leading-4'

export const FIELD_ERROR = 'text-loss text-xs leading-4'

/** An inline link in running text: underlined in the text colour, never the accent. */
export const LINK =
  'text-foreground underline decoration-line-strong underline-offset-2 hover:decoration-foreground'

/** The guide's reference tables on the data-table anatomy: micro labels over hairline rows. */
export const TABLE_WRAP = 'border-line overflow-x-auto rounded-md border'

export const TABLE = cn(
  'w-full border-collapse text-sm leading-5',
  '[&_th]:bg-raised [&_th]:h-8 [&_th]:px-3 [&_th]:text-left [&_th]:align-middle [&_th]:text-xs [&_th]:leading-4 [&_th]:font-medium [&_th]:tracking-[0.06em] [&_th]:text-text-3 [&_th]:uppercase [&_th]:font-stretch-[90%]',
  '[&_td]:text-text-2 [&_td]:px-3 [&_td]:py-2 [&_td]:align-top',
  '[&_tr]:border-grid [&_tr]:border-b [&_thead_tr]:border-line [&_tbody_tr:last-child]:border-b-0',
  '[&_code]:text-foreground [&_code]:text-xs',
  // On a phone a long variable name breaks inside its cell instead of pushing the table wide.
  'max-md:[&_code]:[overflow-wrap:anywhere]'
)

/** A block of code: mono 12/20 on the raised ground. */
export const PRE =
  'bg-raised border-line text-foreground overflow-x-auto rounded-md border p-3 font-mono text-xs leading-5 md:p-4'
