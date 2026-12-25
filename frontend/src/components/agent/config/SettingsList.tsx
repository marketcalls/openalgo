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
    // A panel on hairlines, edge to edge in the section: a 40 band naming the
    // group, its rows divided by rules, the footnote under them.
    <section
      aria-labelledby={labelId}
      className="border-b border-line [--tw-border-style:var(--rule-style)]"
    >
      <div className="flex min-h-10 items-center justify-between gap-3 border-b border-line px-3 py-1.5 [--tw-border-style:var(--rule-style)] md:px-4">
        <h2 id={labelId} className="text-sm font-semibold text-foreground">
          {label}
        </h2>
        {actions ? <div className="flex shrink-0 items-center gap-2">{actions}</div> : null}
      </div>
      {/* Each row carries the rule style: the dividers are the rows' own borders,
          and --tw-border-style does not inherit. */}
      <div className="divide-y divide-line *:[--tw-border-style:var(--rule-style)]">{children}</div>
      {footnote ? (
        <p className="border-t border-line px-3 py-3 text-xs leading-relaxed text-text-3 [--tw-border-style:var(--rule-style)] md:px-4">
          {footnote}
        </p>
      ) : null}
    </section>
  )
}

/**
 * The done dot before a passed test's sentence. A pass is a state, not money,
 * so the box stays quiet and only the dot carries the tone, as StatusLine's does.
 */
export const PASSED_DOT =
  'before:mr-1.5 before:inline-block before:size-1.5 before:rounded-full before:bg-profit before:align-middle'

export function StatusLine({ status, id }: { status: RowStatus; id?: string }) {
  return (
    <span
      id={id}
      data-settings-status=""
      className="text-xs leading-[18px] break-words text-text-2"
    >
      {status.tone ? (
        <span
          aria-hidden="true"
          className={cn(
            'mr-1.5 inline-block size-1.5 rounded-full align-middle',
            // Ready is a good state, attention waits on you: the status dots, not money colours.
            status.tone === 'ready' ? 'bg-profit' : 'bg-warning'
          )}
        />
      ) : null}
      {status.text}
    </span>
  )
}

function Chevron({ open }: { open: boolean }) {
  return (
    <span
      aria-hidden="true"
      className={cn(
        'inline-block size-1.5 shrink-0 border-t border-r border-current transition-transform motion-reduce:transition-none',
        open ? 'rotate-[135deg]' : 'rotate-45'
      )}
    />
  )
}

/**
 * One row. With `action`, its button opens `children` under the row and reads
 * Close while they show; `control` (a switch) sits beside it. A `heading` row
 * is a section named by its title, for a list of things such as engines. With
 * `onAction` the title opens and closes the row too, and the button of a closed
 * row does that instead of only opening it.
 */
export function SettingsItem({
  title,
  status,
  leading,
  control,
  action,
  open = false,
  onToggle,
  onAction,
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
  onAction?: () => void
  heading?: boolean
  children?: ReactNode
}) {
  const titleId = useId()
  const foldId = useId()
  const statusId = useId()
  const Title = heading ? 'h3' : 'span'
  const Row = heading ? 'section' : 'div'
  return (
    <Row aria-labelledby={heading ? titleId : undefined}>
      <div className="flex min-h-16 flex-wrap items-center gap-x-3 gap-y-2 px-3 py-3 md:flex-nowrap md:px-4">
        {leading ? (
          <span aria-hidden="true" className="flex size-8 shrink-0 items-center justify-center">
            {leading}
          </span>
        ) : null}
        <div className="flex min-w-0 flex-1 basis-48 flex-col gap-0.5">
          <Title id={titleId} className="text-sm leading-5 font-normal break-words text-foreground">
            {onAction && onToggle ? (
              <button
                type="button"
                aria-expanded={open}
                aria-controls={foldId}
                onClick={onToggle}
                className="inline-flex max-w-full items-center gap-2 rounded-sm text-left hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring max-md:-my-3 max-md:py-3"
              >
                <span className="min-w-0 break-words">{title}</span>
                <Chevron open={open} />
              </button>
            ) : (
              title
            )}
          </Title>
          {status ? <StatusLine id={statusId} status={status} /> : null}
        </div>
        {control}
        {action && onToggle ? (
          <Button
            type="button"
            size="sm"
            variant="outline"
            className="shrink-0 max-md:ml-auto max-md:h-11 max-md:px-[15px] max-md:text-sm"
            aria-expanded={onAction ? undefined : open}
            aria-controls={onAction ? undefined : foldId}
            aria-describedby={onAction && status && !open ? statusId : undefined}
            onClick={open ? onToggle : (onAction ?? onToggle)}
          >
            {open ? 'Close' : action}
          </Button>
        ) : null}
      </div>
      {open && children ? (
        <div id={foldId} className="space-y-4 px-3 pt-1 pb-4 md:px-4">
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
        className="flex min-h-11 w-full items-center gap-3 px-3 py-3 text-left text-sm text-foreground transition-colors duration-120 hover:bg-raised focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring motion-reduce:transition-none md:px-4"
      >
        <span className="min-w-0 flex-1">{title}</span>
        <span className="flex shrink-0 items-center gap-2 text-xs text-text-2">
          {value}
          <Chevron open={open} />
        </span>
      </button>
      {open ? children : null}
    </>
  )
}

/** The one line a group shows while it has nothing in it. */
export function SettingsEmptyRow({ children }: { children: ReactNode }) {
  return (
    <div className="flex min-h-11 items-center px-3 py-3 text-sm text-text-2 md:px-4">
      {children}
    </div>
  )
}
