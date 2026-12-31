import type { ReactNode } from 'react'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { INSET, PRE, RULE } from '../parts/styles'
import { copyToClipboard } from './guideCode'

/**
 * One section of the guide: a 40 high header with the title and its meta,
 * then the body. Sections sit on hairlines rather than in cards.
 */
export function GuideSection({
  title,
  meta,
  className,
  bodyClassName,
  flush = false,
  children,
}: {
  title: ReactNode
  meta?: ReactNode
  className?: string
  bodyClassName?: string
  /** The body runs to the section's edges, for a list that draws its own rows. */
  flush?: boolean
  children: ReactNode
}) {
  return (
    <section className={cn('bg-surface min-w-0 border-b border-line', RULE, className)}>
      <div
        className={cn(
          'flex flex-col gap-0.5 border-b border-line py-2.5 md:min-h-10 md:flex-row md:items-baseline md:gap-2 md:pt-[11px] md:pb-2',
          INSET,
          RULE
        )}
      >
        <h2 className="text-foreground shrink-0 text-sm leading-5 font-semibold">{title}</h2>
        {meta ? <p className="text-text-2 min-w-0 text-xs leading-4">{meta}</p> : null}
      </div>
      <div
        className={cn(
          // A long path or call in running text breaks rather than widening the page.
          'text-foreground text-sm leading-5 [&_code]:break-words',
          flush ? INSET : 'p-3 xl:p-4',
          bodyClassName
        )}
      >
        {children}
      </div>
    </section>
  )
}

/** A code block with its Copy action in the top right corner: 44 on a phone, 24 from 768. */
export function CodeBlock({ code, className }: { code: string; className?: string }) {
  return (
    <div className="relative">
      <Button
        variant="outline"
        size="xs"
        className="bg-surface absolute top-2 right-2 z-10 h-11 px-4 text-sm md:h-6 md:px-[7px] md:text-xs"
        onClick={() => copyToClipboard(code)}
      >
        Copy
      </Button>
      <pre className={cn(PRE, 'pt-14 md:pt-10', className)}>
        <code>{code}</code>
      </pre>
    </div>
  )
}

/** The number of a Quick Start step. */
export function StepNumber({ children }: { children: ReactNode }) {
  return (
    <span className="bg-raised text-text-2 flex size-6 shrink-0 items-center justify-center rounded-full font-mono text-xs leading-4">
      {children}
    </span>
  )
}
