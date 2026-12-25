/**
 * The bands the options tools (straddles, surfaces, exposure, arbitrage) are
 * built from: a control band, a readout strip, panel headers, series toggles
 * and the chart's own state line. Layout only: every page keeps its own state,
 * requests, timers and toasts, and hands these the words it already shows.
 */
import type * as React from 'react'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/page-loader'
import { INSET, MISSING, RULE } from '@/lib/classes'
import { cn } from '@/lib/utils'

/** A hairline that turns dashed in Analyzer. */
export { RULE }

/** Touch heights: 44 on a phone, 36 on a tablet, 32 from 1280. */
export const CONTROL = 'h-11 md:h-9 xl:h-8'

/** The same heights for a SelectTrigger, whose own size rule outranks a plain height. */
export const TRIGGER =
  'data-[size=default]:h-11 md:data-[size=default]:h-9 xl:data-[size=default]:h-8'

/** The inset every band and panel shares: 12 up to 1280, 16 from there. */
export { INSET }

/**
 * A data table's header row: 32 high, micro labels in text 3 on the raised
 * ground, on a rule that turns dashed in Analyzer. Cells take the band inset
 * at the row's ends. For tables that scroll inside a panel, where the shared
 * Table's own scroll box would keep the header from sticking.
 */
export const HEAD_ROW =
  'border-b border-line text-left text-xs leading-4 text-text-3 uppercase tracking-[0.06em] font-stretch-[90%] [--tw-border-style:var(--rule-style)] [&>th]:h-8 [&>th]:px-2 [&>th]:font-medium [&>th]:whitespace-nowrap [&>th:first-child]:pl-3 xl:[&>th:first-child]:pl-4 [&>th:last-child]:pr-3 xl:[&>th:last-child]:pr-4'

/** A body row: 32 high on the grid hairline, figures right-aligned by each cell. */
export const BODY_ROW =
  'border-b border-grid [&>td]:h-8 [&>td]:px-2 [&>td]:whitespace-nowrap [&>td:first-child]:pl-3 xl:[&>td:first-child]:pl-4 [&>td:last-child]:pr-3 xl:[&>td:last-child]:pr-4'

/** The current strike's row: the pressed ground and a 2px accent rule at its start. */
export const CURRENT_ROW =
  'bg-pressed [&>td:first-child]:shadow-[inset_2px_0_0_0_var(--color-brand)]'

/**
 * The tone of a signed figure that is not money (net exposure, skew, the gap
 * between put and call IV): info above zero, warning below, text 2 at zero,
 * which leans neither way. Profit and loss stay for money.
 */
export function netTone(value: number): string {
  if (value > 0) return 'text-info'
  if (value < 0) return 'text-warning'
  return 'text-text-2'
}

/**
 * The band of controls at the top of a tool. On a phone the controls sit in a
 * three-column grid; from 768 they run in one wrapping row, and the page's
 * actions (each given `md:ml-auto` on the first) take the right end.
 */
export function ToolBand({ className, ...props }: React.ComponentProps<'div'>) {
  return (
    <div
      data-slot="tool-band"
      className={cn(
        'grid grid-cols-3 items-center gap-2 border-b border-line bg-surface py-2 md:flex md:flex-wrap',
        INSET,
        RULE,
        className
      )}
      {...props}
    />
  )
}

export type StatItem = {
  label: string
  /** The figure; one the server did not send (null, undefined or empty) reads `--`. */
  value: React.ReactNode
  /** A text colour class for the value; the value is ink otherwise. */
  tone?: string
  /** Words rather than a figure, set in the text face. */
  sans?: boolean
  /**
   * A long code such as a contract name: about two cells wide, so it reads on
   * one line where it can. On a phone the strip then runs four cells to a row.
   */
  wide?: boolean
  key?: string
}

function shownValue(value: React.ReactNode): React.ReactNode {
  return value === null || value === undefined || value === '' ? MISSING : value
}

/**
 * The readouts under the control band, one cell each on a hairline. Cells wrap
 * three to a row on a phone and the last row's cells share its width. A value
 * never clips: a figure or code too long for its cell wraps inside it.
 * With `sentences`, labels and values must be plain text.
 */
export function StatStrip({
  items,
  sentences = false,
  className,
}: {
  items: StatItem[]
  /**
   * Also write each readout as the page's own sentence ("Spot: 26,012.45") for
   * a screen reader, with the label and figure shown beside it hidden from one.
   */
  sentences?: boolean
  className?: string
}) {
  // With a wide cell the phone rows run 3 then 4 (the wide one and two more);
  // from 768 every cell shares the row and the wide one takes two shares.
  const hasWide = items.some((item) => item.wide)
  return (
    <div
      data-slot="stat-strip"
      className={cn('overflow-hidden border-b border-line bg-surface', RULE, className)}
    >
      <dl className="-mr-px -mb-px flex flex-wrap">
        {items.map((item) => {
          const value = shownValue(item.value)
          return (
            <div
              key={item.key ?? item.label}
              className={cn(
                'flex min-w-0 flex-1 flex-col gap-0.5 border-r border-b border-line py-2.5 md:basis-0',
                item.wide ? 'basis-[45%] md:grow-[2]' : hasWide ? 'basis-[25%]' : 'basis-[30%]',
                INSET,
                RULE
              )}
            >
              {sentences ? <dt className="sr-only">{`${item.label}: ${value}`}</dt> : null}
              <dt
                aria-hidden={sentences || undefined}
                className="text-xs leading-4 font-medium tracking-[0.06em] [overflow-wrap:anywhere] text-text-2 uppercase font-stretch-[90%]"
              >
                {item.label}
              </dt>
              <dd
                aria-hidden={sentences || undefined}
                className={cn(
                  'text-base leading-6 [overflow-wrap:anywhere]',
                  item.sans ? 'font-sans' : 'font-mono',
                  item.tone ?? 'text-foreground'
                )}
              >
                {value}
              </dd>
            </div>
          )
        })}
      </dl>
    </div>
  )
}

/** A panel's 40 header: its title at the left and its own controls or key at the right. */
export function PanelHeader({
  title,
  actions,
  className,
  children,
}: {
  title?: React.ReactNode
  actions?: React.ReactNode
  className?: string
  children?: React.ReactNode
}) {
  return (
    <div
      data-slot="panel-header"
      className={cn(
        'flex min-h-10 flex-wrap items-center justify-between gap-x-3 gap-y-1 border-b border-line bg-surface py-1.5',
        INSET,
        RULE,
        className
      )}
    >
      {title ? (
        <div className="min-w-0 text-sm leading-5 font-semibold text-foreground">{title}</div>
      ) : null}
      {children}
      {actions ? (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">{actions}</div>
      ) : null}
    </div>
  )
}

/**
 * A series switched on and off from the chart's header: the swatch and the
 * series name. On, it sits on the pressed ground; off, it steps back to text 3.
 */
export function SeriesToggle({
  on,
  swatch,
  className,
  children,
  ...props
}: React.ComponentProps<'button'> & { on: boolean; swatch: React.ReactNode }) {
  return (
    <button
      type="button"
      className={cn(
        'inline-flex h-11 items-center gap-2 rounded-md px-2.5 text-sm transition-colors md:h-9 xl:h-7 xl:text-xs',
        'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring',
        on
          ? 'bg-pressed font-medium text-foreground'
          : 'text-text-3 hover:text-foreground [&>[data-swatch]]:opacity-40',
        className
      )}
      {...props}
    >
      {swatch}
      {children}
    </button>
  )
}

/** A 20 x 2 line swatch, solid or dashed, in a series colour. */
export function LineSwatch({ color, dashed = false }: { color: string; dashed?: boolean }) {
  return (
    <span
      data-swatch=""
      aria-hidden="true"
      className={cn('inline-block w-5 shrink-0', dashed ? 'border-t-2 border-dashed' : 'h-0.5')}
      style={dashed ? { borderColor: color } : { backgroundColor: color }}
    />
  )
}

/**
 * Auto refresh as a toggle, not an action: outline while off, and the accent
 * on its soft ground while on, because the accent marks what is on.
 */
export function AutoToggle({
  on,
  className,
  ...props
}: Omit<React.ComponentProps<typeof Button>, 'variant' | 'children'> & { on: boolean }) {
  return (
    <Button
      variant="outline"
      className={cn(
        CONTROL,
        on && 'border-brand bg-brand-soft text-brand hover:bg-brand-soft',
        className
      )}
      {...props}
    >
      {on ? 'Auto: ON' : 'Auto: OFF'}
    </Button>
  )
}

/**
 * Tab-styled buttons that pick one of a page's charts on a phone, where the
 * charts stack in one place; from 768 every chart is on the page and the row is
 * gone. They are pressed buttons in a labelled group rather than ARIA tabs,
 * because a pick can redraw one figure in place, leaving no panel per tab to
 * point at; the group is a fieldset named by its legend. Each is 44 high, the current one on the accent underline.
 */
export function PhoneTabs({
  label,
  tabs,
  value,
  onChange,
}: {
  label: string
  tabs: Array<{ value: string; label: string }>
  value: string
  onChange: (value: string) => void
}) {
  return (
    <fieldset
      className={cn(
        'flex min-w-0 overflow-x-auto border-b border-line bg-surface md:hidden',
        INSET,
        RULE
      )}
    >
      <legend className="sr-only">{label}</legend>
      {tabs.map((tab) => (
        <button
          key={tab.value}
          type="button"
          aria-pressed={tab.value === value}
          onClick={() => onChange(tab.value)}
          className={cn(
            'relative inline-flex h-11 flex-auto items-center justify-center px-2 text-sm leading-5 font-medium whitespace-nowrap transition-colors',
            'after:pointer-events-none after:absolute after:inset-x-0 after:-bottom-px after:h-0.5',
            'focus-visible:outline-2 focus-visible:-outline-offset-4 focus-visible:outline-ring',
            tab.value === value
              ? 'text-foreground after:bg-brand'
              : 'text-text-2 hover:text-foreground'
          )}
        >
          {tab.label}
        </button>
      ))}
    </fieldset>
  )
}

/** A chart's own state sentence, centred in the chart box, with a spinner while loading. */
export function ChartMessage({
  loading = false,
  className,
  children,
}: {
  loading?: boolean
  className?: string
  children: React.ReactNode
}) {
  return (
    <div
      className={cn(
        'flex items-center justify-center gap-2 px-4 text-center text-sm leading-5 text-text-2',
        className
      )}
    >
      {loading ? <Spinner size={16} className="shrink-0" /> : null}
      <span>{children}</span>
    </div>
  )
}

/** The veil laid over a chart while it reloads: the last picture stays under it. */
export function LoadingVeil({ children }: { children: React.ReactNode }) {
  return (
    <div className="absolute inset-0 z-10 flex items-center justify-center bg-surface/60">
      <ChartMessage loading>{children}</ChartMessage>
    </div>
  )
}
