import { AlertTriangle, CircleAlert } from 'lucide-react'
import type { ReactNode } from 'react'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { cn } from '@/lib/utils'
import { MICRO, MISSING, RULE } from './bookStyles'

/*
 * The parts the four trading books share: Trading Dashboard, Positions,
 * Investor Summary and PnL Tracker. Each page keeps its own data and handlers;
 * these only draw.
 */

/**
 * The page band under the top bar. The page's own heading stays in the
 * document for screen readers and tests while the top bar shows the title.
 * On a phone the description takes the first line and the tag and actions
 * share the second. On a portrait tablet the actions drop to a second line
 * only when the whole band does not fit on one; from 1024 up it is one line.
 * The description wraps rather than being cut off.
 */
export function BookBand({
  title,
  description,
  tag,
  actions,
  actionsClassName,
}: {
  title: string
  description: string
  tag?: ReactNode
  actions?: ReactNode
  /** Overrides for the actions group, which sits at the right end by default. */
  actionsClassName?: string
}) {
  return (
    <div
      className={cn(
        'bg-surface flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-line px-3 py-3 md:min-h-14 md:py-2 lg:flex-nowrap xl:px-4',
        RULE
      )}
    >
      <h1 className="sr-only">{title}</h1>
      <p className="text-text-2 w-full text-sm leading-5 md:w-auto md:min-w-0">{description}</p>
      {tag}
      {actions ? (
        <div className={cn('ml-auto flex min-w-0 shrink-0 items-center gap-2', actionsClassName)}>
          {actions}
        </div>
      ) : null}
    </div>
  )
}

/** The feed state beside the description: Paused while the tab is hidden, Live while prices stream. */
export function FeedTag({ isLive, isPaused }: { isLive: boolean; isPaused: boolean }) {
  if (!isPaused && !isLive) return null
  return (
    <Badge
      variant="outline"
      className="text-foreground gap-1.5 font-normal max-md:h-7 max-md:px-2 max-md:text-sm"
    >
      <span
        aria-hidden="true"
        className={cn(
          'size-1.5 rounded-full',
          isPaused ? 'bg-warning' : 'bg-profit motion-safe:animate-pulse'
        )}
      />
      {isPaused ? 'Paused' : 'Live'}
    </Badge>
  )
}

/** The notice shown for a few seconds after the tab comes back from being hidden. */
export function StaleNotice() {
  return (
    <div className={cn('bg-surface border-b border-line px-3 py-3 xl:px-4', RULE)}>
      <Alert variant="warning">
        <AlertTriangle />
        <AlertDescription>Data is being refreshed after tab was inactive...</AlertDescription>
      </Alert>
    </div>
  )
}

/** A failed read: the server's sentence under a loss mark, no button. */
export function BookError({ message }: { message: string }) {
  return (
    <div className="flex flex-col items-center gap-3 px-6 py-12 text-center">
      <CircleAlert aria-hidden="true" className="text-loss size-5" />
      <p className="text-foreground text-sm leading-5">{message}</p>
    </div>
  )
}

const VALUE_SIZE = {
  // The figure the page is about: 28 on desktop and phone, 24 on tablet.
  hero: 'text-[28px] leading-9 md:text-2xl md:leading-8 xl:text-[28px] xl:leading-9',
  lg: 'text-xl leading-7 xl:text-[22px]',
  // A strip of equal figures that sits two by two on a phone.
  pair: 'text-xl leading-7 xl:text-[22px]',
  // Three figures abreast under a hero on a phone.
  trio: 'text-base leading-6 md:text-xl md:leading-7 xl:text-[22px]',
  // A figure that follows the hero on a phone at a smaller size and matches
  // it from 768 up; also the first of a pair strip.
  'pair-lead': 'text-xl leading-7 md:text-2xl md:leading-8 xl:text-[28px] xl:leading-9',
} as const

/**
 * One cell of a summary strip: a micro label, the figure in mono and an
 * optional quiet line under it. The cell draws its right and bottom hairlines;
 * the strip clips the last right one. Nothing in it is cut off: a figure
 * wider than its cell, a crore holding in a narrow column say, wraps onto a
 * second line rather than losing its last digits. The figure breaks between
 * any two characters, so the line fills before it breaks and a minus sign
 * never sits alone above its number, as it would at the break a hyphen allows.
 */
export function StatCell({
  label,
  value,
  caption,
  tone,
  size = 'lg',
  className,
}: {
  label: string
  value: ReactNode
  caption?: ReactNode
  /** A text colour class for the figure; ignored while it is missing. */
  tone?: string
  size?: keyof typeof VALUE_SIZE
  className?: string
}) {
  const missing = value === MISSING || value === null || value === undefined
  return (
    <div
      className={cn(
        'flex min-w-0 flex-col gap-1 border-r border-b border-line px-3 py-3 xl:px-4',
        RULE,
        className
      )}
    >
      <span className={cn(MICRO, '[overflow-wrap:anywhere]')}>{label}</span>
      <div
        className={cn(
          'min-w-0 font-mono font-medium tabular-nums break-all',
          VALUE_SIZE[size],
          missing ? 'text-text-3' : (tone ?? 'text-foreground')
        )}
      >
        {missing ? MISSING : value}
      </div>
      {caption ? (
        <div className="text-text-3 min-w-0 text-xs leading-4 [overflow-wrap:anywhere]">
          {caption}
        </div>
      ) : null}
    </div>
  )
}

/** The strip around StatCells: clips the last column's right hairline. */
export function StatStrip({ className, children }: { className: string; children: ReactNode }) {
  return (
    <div className="bg-surface overflow-hidden">
      <div className={cn('-mr-px grid', className)}>{children}</div>
    </div>
  )
}
