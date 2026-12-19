/**
 * The vocabulary of the terminal's toolbar row, written once.
 *
 * The row used to be a run of outlined pills, each control in its own box,
 * which made thirty controls read as thirty separate things. A control here is
 * its glyph and its label on the bar's own surface: a fill appears under the
 * pointer, a soft tint of the mode's accent marks a toggle that is on, and the
 * groups are told apart by hairline dividers rather than by boxes. Every
 * control is 28px tall, or the size the terminal's band sets on a tablet
 * (`--tb-size`), so the row reads as one band whatever is in it.
 *
 * ChartPane, the workspace controls on the page and the menus that bring their
 * own trigger (Compare, Workspaces, Templates) all read these, so restyling the
 * row is an edit here rather than a sweep through five files.
 */
import { ChromeIcon } from '@/lib/trading/glyphs'
import { cn } from '@/lib/utils'

/**
 * The invisible padding that takes a 28px control's hit area to 36 on a
 * tablet and 44 on a phone, while the band keeps its drawn height. The layer
 * is the control's own, so a press on it is a press on the control, and it
 * sits under the control's content (the control is its own stacking context),
 * so a switch inside a labelled control still takes its own pointer. Inside
 * the scrolling part of the band the scroller clips the layer at the band's
 * 40px.
 */
export const TB_HIT =
  "relative isolate before:absolute before:inset-0 before:-z-10 before:content-[''] max-xl:before:-inset-y-1 max-md:before:-inset-y-2"

/**
 * TB_HIT for a 28px field, which cannot carry a layer of its own: the layer
 * goes on the field's label and spans the box that holds the two, which is
 * `relative isolate`. A press on the layer is a press on the label, which
 * focuses the field, and the field sits above the layer, so it keeps its own
 * pointer and caret.
 */
export const TB_FIELD_HIT =
  "before:absolute before:inset-0 before:-z-10 before:content-[''] max-xl:before:-inset-y-1 max-md:before:-inset-y-2"

/**
 * A toolbar control at rest: label and glyph only, a fill on hover. The band
 * is the canvas ground, so the hover fill is the surface one step up from it,
 * and an open menu's trigger stays on the pressed ground. It carries TB_HIT's
 * hit area, written out so the export stays a plain string. Its height is the
 * band's `--tb-size` where the terminal's band sets one (on a tablet), and 28
 * everywhere else.
 */
export const TB_BTN =
  "relative isolate inline-flex h-[var(--tb-size,1.75rem)] shrink-0 select-none items-center justify-center gap-1 whitespace-nowrap rounded-md px-1.5 text-xs font-medium leading-4 text-text-2 transition-colors duration-120 ease-out before:absolute before:inset-0 before:-z-10 before:content-[''] hover:bg-surface hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring active:bg-pressed active:text-foreground disabled:pointer-events-none disabled:opacity-50 data-[state=open]:bg-pressed data-[state=open]:text-foreground max-xl:before:-inset-y-1 max-md:before:-inset-y-2 motion-reduce:transition-none [&_svg]:shrink-0"

/** Layered onto TB_BTN for a square, glyph-only control, square at the band's tablet sizes too. */
export const TB_ICON = 'w-[var(--tb-size,1.75rem)] px-0'

/**
 * Layered onto TB_BTN while a toggle is on or a mode is running: the soft
 * ground of the current mode's accent under the accent glyph. The accent is
 * the trader's Live accent, and the cyan in Analyze.
 */
export const TB_ON =
  'bg-brand-soft text-brand hover:bg-brand-soft hover:text-brand active:bg-brand-soft data-[state=open]:bg-brand-soft data-[state=open]:text-brand'

/**
 * A label for the two chart actions reached most, shown from 1680: there the
 * row holds them in Live and Analyze, a crypto contract's longer row included.
 * Below it the label gives way to its glyph, which leaves room for the chart
 * credit's words from 1536; the button keeps an aria-label.
 */
export const TB_LABEL_MID = 'hidden min-[1680px]:inline'

/**
 * A label for the less used controls, shown only where the row has room for
 * all of them in every look: from 1800 the mode plate at the row's end spells
 * out its mode, and with these labels as well the row fits in Analyze only
 * from 1920.
 */
export const TB_LABEL_WIDE = 'hidden min-[1920px]:inline'

/** The count pill Indicators and Compare wear: a quiet figure, never the accent. */
export const TB_COUNT =
  'inline-flex h-[18px] min-w-[18px] items-center justify-center rounded-full bg-raised px-[5px] font-mono text-xs font-medium leading-4 text-text-2 tabular-nums'

/** A hairline between groups: shorter than the controls, centred on them. */
export function ToolbarDivider({ className }: { className?: string }) {
  return (
    <div aria-hidden="true" className={cn('h-[18px] w-px shrink-0 bg-line-strong', className)} />
  )
}

/**
 * The small caret after a control that opens a list rather than acting at
 * once, so the two kinds of control can be told apart before either is pressed.
 */
export function MenuChevron() {
  return (
    <ChromeIcon
      id="chevron-down"
      size={12}
      className="-ml-0.5 text-text-3 [[data-state=open]>&]:text-foreground"
    />
  )
}
