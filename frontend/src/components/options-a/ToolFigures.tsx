import type * as React from 'react'
import { Skeleton } from '@/components/ui/skeleton'
import { cn } from '@/lib/utils'

/**
 * The figures band under an options tool's controls: one row of cells on
 * hairlines. On a phone it scrolls sideways rather than wrapping. From the
 * tablet up every figure stays on screen: the cells share the width, and a
 * strip too long for one row wraps to a second rather than hiding its end.
 */
export function ToolFigureStrip({ className, children, ...props }: React.ComponentProps<'div'>) {
  return (
    <div
      data-slot="tool-figures"
      className={cn(
        'border-line bg-surface flex w-full min-w-0 overflow-x-auto border-b [--tw-border-style:var(--rule-style)] md:flex-wrap md:overflow-hidden',
        className
      )}
      {...props}
    >
      {children}
    </div>
  )
}

// From the tablet up each cell draws its right and bottom hairline and sits 1px
// into the next, so wrapped rows are ruled too; the strip clips the outer edge,
// which leaves its own bottom rule to close the band.
const CELL =
  'border-line flex flex-auto shrink-0 flex-col justify-center gap-0.5 border-r px-3 py-2 [--tw-border-style:var(--rule-style)] max-md:min-w-36 max-md:last:border-r-0 md:-mr-px md:-mb-px md:border-b xl:px-4'

const LABEL = 'text-text-3 text-[11px] leading-4 font-normal tracking-[0.06em] uppercase'

type ToolFigureProps = {
  label: string
  value: React.ReactNode
  /**
   * The page writes this figure as one phrase, "Spot: 26,012.45". Label and
   * value then stay one element, with the label set on its first line, so the
   * phrase reads and is found as the page has always written it.
   */
  joined?: boolean
  /** A line under the value in text-3, such as "Prev Close: 25,863.50". */
  caption?: React.ReactNode
  /** lg gives the one figure a page is about its weight, as Max Pain is. */
  size?: 'md' | 'lg'
  valueClassName?: string
  className?: string
}

/** A figure's place while its page loads: label, value and caption as skeleton blocks. */
export function ToolFigureSkeleton({
  size = 'md',
  caption = false,
}: Pick<ToolFigureProps, 'size'> & { caption?: boolean }) {
  return (
    <div
      data-slot="tool-figure"
      aria-hidden="true"
      className={cn(CELL, size === 'lg' && 'max-md:min-w-40')}
    >
      <Skeleton className="h-3 w-16" />
      <Skeleton className={size === 'lg' ? 'h-6 w-28 md:h-7' : 'h-5 w-20'} />
      {caption ? <Skeleton className="h-3 w-24" /> : null}
    </div>
  )
}

/** One figure in a ToolFigureStrip: a micro label over a mono value. */
export function ToolFigure({
  label,
  value,
  joined = false,
  caption,
  size = 'md',
  valueClassName,
  className,
}: ToolFigureProps) {
  const valueSize =
    size === 'lg' ? 'text-lg leading-6 md:text-2xl md:leading-7' : 'text-base leading-5'
  // Chrome sizes a block with a ::first-line style as if every line were set in
  // the first line's 11px font, so a joined figure would claim too little room
  // and its value would run past the cell. The value's own length in the mono
  // ch of its line keeps the cell wide enough for it.
  const joinedMinWidth =
    joined && (typeof value === 'string' || typeof value === 'number')
      ? { minWidth: `${String(value).length}ch` }
      : undefined
  return (
    <div
      data-slot="tool-figure"
      className={cn(CELL, size === 'lg' && 'max-md:min-w-40', className)}
    >
      {joined ? (
        <div
          className={cn(
            'text-foreground font-mono whitespace-nowrap',
            valueSize,
            'first-line:font-sans first-line:text-[11px] first-line:leading-4 first-line:font-normal first-line:tracking-[0.06em] first-line:text-text-3 first-line:uppercase',
            valueClassName
          )}
          style={joinedMinWidth}
        >
          {label}: <br />
          {value}
        </div>
      ) : (
        <>
          <div className={LABEL}>{label}</div>
          <div
            className={cn('text-foreground font-mono whitespace-nowrap', valueSize, valueClassName)}
          >
            {value}
          </div>
        </>
      )}
      {caption ? (
        <div className="text-text-3 text-xs leading-4 [overflow-wrap:anywhere]">{caption}</div>
      ) : null}
    </div>
  )
}
