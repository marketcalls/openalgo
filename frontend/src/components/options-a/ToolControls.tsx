import { ChartColumn } from 'lucide-react'
import type * as React from 'react'
import { Spinner } from '@/components/ui/page-loader'
import { cn } from '@/lib/utils'

/**
 * A selector in an options tool's control band: 32 high from the tablet up and
 * 44 on a phone, where it takes its share of the row, with the value in mono.
 * A placeholder is set in sans, and on a phone wraps to a second line rather
 * than being cut short. Pass it to a SelectTrigger.
 */
export const TOOL_SELECT =
  'font-mono data-[placeholder]:font-sans max-md:w-full max-md:data-[size=default]:h-11 max-md:text-sm max-md:data-[placeholder]:whitespace-normal max-md:data-[placeholder]:*:data-[slot=select-value]:line-clamp-2 max-md:data-[placeholder]:*:data-[slot=select-value]:leading-4'

/** The underlying combobox, drawn as a SelectTrigger: raised fill and a 1px edge. */
export const TOOL_COMBOBOX =
  'border-edge bg-raised hover:bg-raised font-mono justify-between pr-[7px] pl-[9px] font-normal aria-expanded:border-brand max-md:h-11 max-md:w-full'

/**
 * The underlying's name inside TOOL_COMBOBOX. A name is never cut short: in a
 * phone's third of the row a long one wraps to a second line instead.
 */
export const TOOL_COMBOBOX_VALUE =
  'min-w-0 text-left leading-4 whitespace-normal [overflow-wrap:anywhere]'

/** The page's one primary, Refresh: ink, 44 on a phone. */
export const TOOL_PRIMARY = 'max-md:h-11 max-md:px-[15px]'

type ToolControlBandProps = Omit<React.ComponentProps<'div'>, 'children'> & {
  /** Exchange, Underlying and Expiry in that order: one row of three on a phone. */
  selectors: React.ReactNode
  /** The page's other controls, after the selectors (a second row on a phone). */
  children?: React.ReactNode
  /** The page's one primary and anything that sits with it, at the right end. */
  actions?: React.ReactNode
}

/**
 * The band at the top of every options tool: the selectors at the left in the
 * source's order, the page's own toggles next, and Refresh at the far right.
 */
export function ToolControlBand({
  selectors,
  children,
  actions,
  className,
  ...props
}: ToolControlBandProps) {
  return (
    <div
      data-slot="tool-controls"
      className={cn(
        'border-line bg-surface flex flex-col gap-2 border-b px-3 py-2 [--tw-border-style:var(--rule-style)] md:min-h-12 md:flex-row md:flex-wrap md:items-center xl:px-4',
        className
      )}
      {...props}
    >
      <div className="grid grid-cols-3 gap-2 md:flex md:flex-wrap md:items-center">{selectors}</div>
      {/* From the tablet up this group keeps its content's width, so a band too
          full for one row moves it to a second row rather than cut it off. */}
      <div className="flex flex-1 flex-wrap items-center gap-2 max-md:min-w-0">
        {children}
        {actions ? <div className="ml-auto flex items-center gap-2">{actions}</div> : null}
      </div>
    </div>
  )
}

type ToolPanelProps = React.ComponentProps<'section'> & {
  /** The panel's own words at the left of its 40 header. */
  title?: React.ReactNode
  /** A quieter line after the title, such as "1-day hedging pressure". */
  meta?: React.ReactNode
  /** Anything at the right end of the header. */
  actions?: React.ReactNode
}

/** A panel on the surface with a 40 header on a hairline, for one chart. */
export function ToolPanel({ title, meta, actions, className, children, ...props }: ToolPanelProps) {
  return (
    <section
      data-slot="tool-panel"
      className={cn('bg-surface flex min-w-0 flex-col', className)}
      {...props}
    >
      {title || actions ? (
        <div className="border-line flex min-h-10 flex-wrap items-center gap-x-2 gap-y-0.5 border-b px-3 py-2 [--tw-border-style:var(--rule-style)] xl:px-4">
          {title ? (
            <div className="text-foreground text-sm leading-5 font-semibold">{title}</div>
          ) : null}
          {meta ? <div className="text-text-3 text-xs leading-4">{meta}</div> : null}
          {actions ? <div className="ml-auto flex items-center gap-2">{actions}</div> : null}
        </div>
      ) : null}
      {children}
    </section>
  )
}

type ToolChartStateProps = Omit<React.ComponentProps<'div'>, 'children'> & {
  /** The source's own sentence, kept word for word. */
  children: React.ReactNode
  /** A 16 spinner before the sentence while the page loads. */
  loading?: boolean
}

/**
 * The loading, empty and select-first sentence, centred where the chart goes.
 * Loading is the spinner and the sentence in a quiet row; an empty or
 * select-first state stacks a quiet chart glyph over the sentence in ink.
 */
export function ToolChartState({
  children,
  loading = false,
  className,
  ...props
}: ToolChartStateProps) {
  return (
    <div
      data-slot="tool-chart-state"
      className={cn(
        'flex h-full items-center justify-center gap-2 px-4 text-center text-sm leading-5',
        loading ? 'text-text-2' : 'text-foreground flex-col font-medium',
        className
      )}
      {...props}
    >
      {loading ? <Spinner /> : <ChartColumn className="text-text-3 size-5" aria-hidden="true" />}
      {children}
    </div>
  )
}
