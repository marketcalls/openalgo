import { type ReactNode, useId } from 'react'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import type { RowStatus } from './settingsStatus'

/**
 * The rows the agent settings page is made of: a labelled group holding one
 * card, each row a name, a one-line status and one button that opens the row's
 * details in place. Nothing here draws an icon, so engine and sign-in rows can
 * use it.
 */

export function SettingsGroup({
  label,
  actions,
  footnote,
  children,
}: {
  label: string
  actions?: ReactNode
  footnote?: ReactNode
  children: ReactNode
}) {
  const labelId = useId()
  return (
    <section aria-labelledby={labelId} className="space-y-2">
      <div className="flex min-h-8 items-center justify-between gap-3 px-1">
        <h2 id={labelId} className="text-sm font-medium">
          {label}
        </h2>
        {actions ? <div className="flex shrink-0 items-center gap-2">{actions}</div> : null}
      </div>
      <div className="divide-y divide-border overflow-hidden rounded-xl border border-border bg-card">
        {children}
      </div>
      {footnote ? <p className="px-1 text-xs text-muted-foreground">{footnote}</p> : null}
    </section>
  )
}

export function StatusLine({ status }: { status: RowStatus }) {
  return (
    <span data-settings-status="" className="text-[13px] leading-[18px] text-muted-foreground">
      {status.tone ? (
        <span
          aria-hidden="true"
          className={cn(
            'mr-1.5 inline-block size-1.5 rounded-full align-middle',
            status.tone === 'ready' ? 'bg-emerald-500' : 'bg-amber-500'
          )}
        />
      ) : null}
      {status.text}
    </span>
  )
}

/**
 * One row. With `action`, its button opens `children` under the row and reads
 * Close while they show; `control` (a switch) sits beside it. A `heading` row
 * is a section named by its title, for a list of things such as engines.
 */
export function SettingsItem({
  title,
  status,
  leading,
  control,
  action,
  open = false,
  onToggle,
  heading = false,
  children,
}: {
  title: ReactNode
  status?: RowStatus
  leading?: ReactNode
  control?: ReactNode
  action?: string
  open?: boolean
  onToggle?: () => void
  heading?: boolean
  children?: ReactNode
}) {
  const titleId = useId()
  const foldId = useId()
  const Title = heading ? 'h3' : 'span'
  const Row = heading ? 'section' : 'div'
  return (
    <Row aria-labelledby={heading ? titleId : undefined}>
      <div className="flex min-h-16 items-center gap-3 px-4 py-3">
        {leading ? (
          <span aria-hidden="true" className="flex size-8 shrink-0 items-center justify-center">
            {leading}
          </span>
        ) : null}
        <div className="flex min-w-0 flex-1 flex-col gap-0.5">
          <Title id={titleId} className="text-sm leading-5 font-normal break-words">
            {title}
          </Title>
          {status ? <StatusLine status={status} /> : null}
        </div>
        {control}
        {action && onToggle ? (
          <Button
            type="button"
            size="sm"
            variant="outline"
            className="shrink-0"
            aria-expanded={open}
            aria-controls={foldId}
            onClick={onToggle}
          >
            {open ? 'Close' : action}
          </Button>
        ) : null}
      </div>
      {open && children ? (
        <div id={foldId} className="space-y-4 px-4 pt-1 pb-4">
          {children}
        </div>
      ) : null}
    </Row>
  )
}

/** A row that opens more rows into the same card, such as the providers nobody has set up. */
export function SettingsFold({
  title,
  value,
  open,
  onToggle,
  children,
}: {
  title: string
  value?: ReactNode
  open: boolean
  onToggle: () => void
  children: ReactNode
}) {
  return (
    <>
      <button
        type="button"
        aria-expanded={open}
        onClick={onToggle}
        className="flex min-h-11 w-full items-center gap-3 px-4 py-3 text-left text-sm transition-colors hover:bg-muted/50 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring motion-reduce:transition-none"
      >
        <span className="min-w-0 flex-1">{title}</span>
        <span className="flex shrink-0 items-center gap-2 text-[13px] text-muted-foreground">
          {value}
          <span
            aria-hidden="true"
            className={cn(
              'inline-block size-1.5 border-t border-r border-current transition-transform motion-reduce:transition-none',
              open ? 'rotate-[135deg]' : 'rotate-45'
            )}
          />
        </span>
      </button>
      {open ? children : null}
    </>
  )
}

/** The one line a group shows while it has nothing in it. */
export function SettingsEmptyRow({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-h-11 items-center px-4 py-3 text-[13px] text-muted-foreground">
      {children}
    </div>
  )
}
