/**
 * The look the terminal's working panels share: alerts, the data window,
 * scripts, backtest, strategies and the agent.
 *
 * Each of them used to carry its own copy of "a small outlined button" and "a
 * muted uppercase label", in sizes that had drifted a pixel apart from one
 * panel to the next. They are written once here, from the same tokens the app's
 * primitives use, so the six panels read as one surface beside the chart and a
 * restyle is an edit in one file.
 *
 * Buttons and tags come from the primitives' own variant functions, applied to
 * the panels' existing elements, so a panel button is the app's button without
 * the element under it changing.
 */
import { badgeVariants } from '@/components/ui/badge'
import { buttonVariants } from '@/components/ui/button'
import { cn } from '@/lib/utils'

/** The focus mark every control carries: the 2px accent outline at a 2px offset. */
export const FOCUS =
  'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring'

/**
 * A boundary between bands inside a panel. Solid in Live and dashed in
 * Analyzer, like every hairline between the terminal's bands; put it on the
 * element that draws the border.
 */
export const RULE = 'border-line [--tw-border-style:var(--rule-style)]'

/** The micro label: section headings and field labels in a dense form. */
export const MICRO =
  'text-xs leading-4 font-medium uppercase tracking-[0.06em] font-stretch-[90%] text-text-3'

/** A panel's name in its header band. */
export const TITLE = 'shrink-0 text-sm font-medium text-foreground'

/** The line beside the name that says which pane or chart the panel reads. */
export const SUBTITLE = 'min-w-0 truncate text-xs text-text-3'

/** A sentence of help under a control or at the foot of a panel. */
export const HELP = 'text-xs leading-4 text-text-2'

/** A quieter sentence: the long notes that explain rather than instruct. */
export const NOTE = 'text-xs leading-4 text-text-3'

/** A glyph-only control in a header band: 28 square, quiet until pointed at. */
export const ICON_BTN = cn(
  'inline-flex size-7 shrink-0 items-center justify-center rounded-md text-text-2 transition-colors duration-120 ease-out',
  'hover:bg-raised hover:text-foreground active:bg-pressed data-[state=open]:bg-pressed data-[state=open]:text-foreground',
  'disabled:pointer-events-none disabled:opacity-50 motion-reduce:transition-none',
  FOCUS
)

/** A glyph-only action on a row: 24 square and always shown, never hover-only. */
export const ROW_BTN = cn(
  'inline-flex size-6 shrink-0 items-center justify-center rounded-sm text-text-2 transition-colors duration-120 ease-out',
  'hover:bg-raised hover:text-foreground active:bg-pressed disabled:pointer-events-none disabled:opacity-50 motion-reduce:transition-none',
  FOCUS
)

/**
 * A native input or select in a panel form, drawn as the app's input. The
 * outline-solid on focus is what lets FOCUS draw at all: outline-none at rest
 * sets the outline style that outline-2 reads to none, as the app's input notes.
 */
export const FIELD = cn(
  'h-8 min-w-0 rounded-md border border-edge bg-raised px-[9px] text-xs text-foreground outline-none transition-colors',
  'placeholder:text-text-3 disabled:cursor-not-allowed disabled:opacity-50',
  'focus-visible:border-brand focus-visible:outline-solid',
  FOCUS
)

/** The same at 28, for the rows of a form that sits inside a list. */
export const FIELD_SM = cn(FIELD, 'h-7 px-[7px]')

/**
 * For a panel button whose title says why it is disabled. The app's button
 * stops taking the pointer when disabled, which would hide that title; this
 * gives the pointer back so the reason still shows on hover. Layer it after
 * the button's own classes.
 */
export const TITLED_WHEN_DISABLED = 'disabled:pointer-events-auto disabled:cursor-not-allowed'

type ButtonLook = 'default' | 'secondary' | 'outline' | 'ghost' | 'danger-outline' | 'destructive'

/** A panel button: the app's button at 24, 28 or 32, on the panel's existing element. */
export function panelButton(
  look: ButtonLook,
  size: 'xs' | 'sm' | 'default' = 'sm',
  className?: string
) {
  return cn(buttonVariants({ variant: look, size }), className)
}

/**
 * A neutral tag: a code such as a symbol and interval, on the raised ground.
 * In Analyzer it also takes the dashed rule, as every outline there does, so a
 * tag reads as part of the rehearsal rather than a live account's.
 */
export const TAG = cn(
  badgeVariants({ variant: 'secondary' }),
  'font-mono font-normal [.analyzer_&]:border-line [.analyzer_&]:border-dashed'
)

/** The count beside a tab's name. */
export const COUNT = badgeVariants({ variant: 'count' })

/** Tones for the small tags and figures that carry meaning. */
export const TONE = {
  profit: 'text-profit',
  loss: 'text-loss',
  buy: 'text-buy',
  sell: 'text-sell',
  warning: 'text-warning',
} as const

/**
 * The mode plate: solid ink in Live, a dashed accent outline on the soft
 * accent in Analyzer, the same plate the toolbar's account controls draw.
 */
export function modePlate(live: boolean) {
  return cn(
    'inline-flex h-5 shrink-0 items-center rounded-sm border px-1.5 font-mono text-xs leading-4 font-medium tracking-[0.06em] whitespace-nowrap uppercase',
    live ? 'border-ink bg-ink text-on-ink' : 'border-dashed border-brand bg-brand-soft text-brand'
  )
}

/**
 * An underline tab in a panel's tab band: 12 / 500, the current one in text
 * colour over a 2px accent rule that sits on the band's own hairline.
 */
export function underlineTab(active: boolean) {
  return cn(
    '-mb-px inline-flex h-8 items-center gap-1.5 border-b-2 px-2 text-xs font-medium transition-colors duration-120 ease-out motion-reduce:transition-none',
    FOCUS,
    'focus-visible:-outline-offset-2',
    active ? 'border-brand text-foreground' : 'border-transparent text-text-2 hover:text-foreground'
  )
}

/**
 * A segment of an inline switcher such as Equity, Drawdown, Trades: the
 * chosen one on the pressed ground, the others quiet.
 */
export function segment(active: boolean) {
  return cn(
    'inline-flex h-6 items-center rounded-md px-2 text-xs transition-colors duration-120 ease-out motion-reduce:transition-none',
    FOCUS,
    active
      ? 'bg-pressed font-medium text-foreground'
      : 'text-text-2 hover:bg-raised hover:text-foreground'
  )
}
