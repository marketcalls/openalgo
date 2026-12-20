import { CircleAlert, Info, TriangleAlert } from 'lucide-react'
import type { ReactNode } from 'react'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Label } from '@/components/ui/label'
import { cn } from '@/lib/utils'
import { INSET, MICRO, RULE } from './strategyLook'

/*
 * The parts the four strategy-module pages share: Strategies, New strategy,
 * Strategy detail and Edit strategy. Each page keeps its own data and
 * handlers; these only draw.
 */

/**
 * The page band under the top bar: the page's sentence and its actions. The
 * top bar already shows the page's title, so the heading here is for screen
 * readers only. On a phone the actions take the full width under the sentence.
 */
export function StratBand({
  title,
  description,
  actions,
}: {
  title: ReactNode
  description?: ReactNode
  actions?: ReactNode
}) {
  return (
    <div
      className={cn(
        'bg-surface flex flex-col gap-3 border-b border-line py-3 md:flex-row md:items-center md:gap-4 xl:py-4',
        INSET,
        RULE
      )}
    >
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <h1 className="sr-only">{title}</h1>
        {description ? <p className="text-text-2 text-sm leading-5">{description}</p> : null}
      </div>
      {actions ? (
        <div className="flex shrink-0 items-center gap-2 max-md:[&>*]:flex-1">{actions}</div>
      ) : null}
    </div>
  )
}

/**
 * A section on hairlines: a 40 header with the title, its sentence beside it
 * from 768 up (under it on a phone, never cut short) and the actions at the
 * right end. It is a Card underneath, so the page tests find its card and
 * card-header slots.
 */
export function StratPanel({
  title,
  meta,
  actions,
  children,
  className,
  headerClassName,
  contentClassName,
}: {
  title: ReactNode
  meta?: ReactNode
  actions?: ReactNode
  children?: ReactNode
  className?: string
  headerClassName?: string
  contentClassName?: string
}) {
  return (
    <Card className={cn('rounded-none border-x-0 border-t-0', className)}>
      <CardHeader
        className={cn('flex min-h-10 flex-wrap items-center gap-x-3 gap-y-1', headerClassName)}
      >
        <div className="flex min-w-0 flex-1 flex-col gap-0.5 md:flex-row md:items-baseline md:gap-2">
          <CardTitle className="shrink-0">{title}</CardTitle>
          {meta ? <CardDescription className="text-xs leading-4">{meta}</CardDescription> : null}
        </div>
        {actions ? <div className="flex shrink-0 items-center gap-2">{actions}</div> : null}
      </CardHeader>
      {children !== undefined ? (
        <CardContent className={contentClassName}>{children}</CardContent>
      ) : null}
    </Card>
  )
}

const NOTE_TONE = {
  neutral: { box: 'bg-raised border-line', icon: 'text-text-2', Icon: Info },
  info: { box: 'bg-info/16 border-info/40', icon: 'text-info', Icon: Info },
  warning: { box: 'bg-warning-soft border-warning/40', icon: 'text-warning', Icon: TriangleAlert },
  loss: { box: 'bg-loss-soft border-loss/40', icon: 'text-loss', Icon: CircleAlert },
} as const

/**
 * A notice inside a page, drawn like the Alert primitive but without its alert
 * role: these sentences are guidance or state, and announcing each one as an
 * alert would change what a screen reader says. `as` keeps the element the
 * page already used, such as an `output`.
 */
export function Note({
  tone = 'neutral',
  as: Element = 'div',
  className,
  children,
}: {
  tone?: keyof typeof NOTE_TONE
  as?: 'div' | 'output' | 'p'
  className?: string
  children: ReactNode
}) {
  const look = NOTE_TONE[tone]
  const Icon = look.Icon
  return (
    <Element
      className={cn(
        'text-foreground flex gap-2 rounded-md border p-3 text-sm leading-5',
        look.box,
        className
      )}
    >
      <Icon aria-hidden="true" className={cn('mt-0.5 size-4 shrink-0', look.icon)} />
      <span className="min-w-0">{children}</span>
    </Element>
  )
}

/**
 * The per-strategy gate, never the app's mode plate: LIVE-enabled in the
 * warning tone, because a live run reaches the broker even in Analyze mode.
 */
export function ModeTag({ liveEnabled, className }: { liveEnabled: boolean; className?: string }) {
  return (
    <Badge variant={liveEnabled ? 'warning' : 'secondary'} className={cn('font-mono', className)}>
      {liveEnabled ? 'LIVE-enabled' : 'SANDBOX-only'}
    </Badge>
  )
}

/** A labelled figure on a phone row ("Qty 75", "Realized +0.00"), drawn as the books draw it. */
export { RowFigure } from '@/components/books-a/BookPhoneRows'

/**
 * A page state shown in place of the strategy or its form (loading, failed to
 * load, or running and so not to be edited), centred on the surface band.
 */
export function PageState({ children }: { children: ReactNode }) {
  return (
    <div data-page-flush className="flex min-w-0 flex-col">
      <div
        className={cn(
          'bg-surface flex flex-col items-center gap-3 border-b border-line px-6 py-10 text-center',
          RULE
        )}
      >
        {children}
      </div>
    </div>
  )
}

/** A form field with its small uppercase label over it. */
export function Field({
  label,
  htmlFor,
  className,
  children,
}: {
  label: ReactNode
  htmlFor?: string
  className?: string
  children: ReactNode
}) {
  return (
    <div className={cn('flex min-w-0 flex-col gap-1.5', className)}>
      <Label htmlFor={htmlFor} className={MICRO}>
        {label}
      </Label>
      {children}
    </div>
  )
}

/** The radio mark on a choice tile; the tile itself is the button. */
export function RadioMark({ selected }: { selected: boolean }) {
  return (
    <span
      aria-hidden="true"
      className={cn(
        'mt-0.5 flex size-4 shrink-0 items-center justify-center rounded-full border',
        selected ? 'border-brand' : 'border-edge'
      )}
    >
      {selected && <span className="bg-brand size-2 rounded-full" />}
    </span>
  )
}
