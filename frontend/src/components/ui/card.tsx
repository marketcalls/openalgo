import type * as React from 'react'

import { cn } from '@/lib/utils'

/*
 * The panel inset lives in --card-pad so a page's own padding class (pt-6, p-0)
 * still wins at every width. A responsive class such as xl:p-4 would beat it
 * at desktop sizes because media rules are emitted after plain ones.
 *
 * Hairlines set --tw-border-style rather than border-style, so they turn
 * dashed in Analyzer while a page's own border-dashed still wins.
 */
const RULE = '[--tw-border-style:var(--rule-style)]'

function Card({ className, ...props }: React.ComponentProps<'div'>) {
  return (
    <div
      data-slot="card"
      className={cn(
        'bg-card text-card-foreground flex flex-col border border-line',
        RULE,
        '[--card-pad:12px] xl:[--card-pad:16px]',
        className
      )}
      {...props}
    />
  )
}

function CardHeader({ className, ...props }: React.ComponentProps<'div'>) {
  return (
    <div
      data-slot="card-header"
      className={cn(
        '@container/card-header grid min-h-10 auto-rows-min grid-rows-[auto_auto] content-center items-start gap-1 px-(--card-pad) py-2 has-data-[slot=card-action]:grid-cols-[1fr_auto]',
        // A header that is the whole card reads as a stat tile, so it takes the full inset.
        'last:py-(--card-pad)',
        // The band's hairline only when a body follows it.
        'not-last:border-b not-last:border-line',
        RULE,
        className
      )}
      {...props}
    />
  )
}

function CardTitle({ className, ...props }: React.ComponentProps<'div'>) {
  return (
    <div
      data-slot="card-title"
      className={cn('text-foreground text-sm leading-5 font-semibold', className)}
      {...props}
    />
  )
}

function CardDescription({ className, ...props }: React.ComponentProps<'div'>) {
  return (
    <div
      data-slot="card-description"
      className={cn('text-text-2 text-sm leading-5', className)}
      {...props}
    />
  )
}

function CardAction({ className, ...props }: React.ComponentProps<'div'>) {
  return (
    <div
      data-slot="card-action"
      className={cn(
        'col-start-2 row-span-2 row-start-1 flex items-center gap-1 self-center justify-self-end',
        className
      )}
      {...props}
    />
  )
}

function CardContent({ className, ...props }: React.ComponentProps<'div'>) {
  return <div data-slot="card-content" className={cn('p-(--card-pad)', className)} {...props} />
}

function CardFooter({ className, ...props }: React.ComponentProps<'div'>) {
  return (
    <div
      data-slot="card-footer"
      className={cn(
        'flex items-center gap-2 px-(--card-pad) pb-(--card-pad) [.border-t]:pt-(--card-pad)',
        RULE,
        className
      )}
      {...props}
    />
  )
}

export { Card, CardHeader, CardFooter, CardTitle, CardAction, CardDescription, CardContent }
