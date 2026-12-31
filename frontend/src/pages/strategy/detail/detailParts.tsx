import type { ReactNode } from 'react'
import { MICRO, RULE } from '@/components/strategy-module/strategyLook'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { cn } from '@/lib/utils'
import { STAT_CELL } from './detailFormat'

/**
 * One record as a list row below 768, standing in for a table row. The first
 * line carries the name and its tags at the left and the figure that matters at
 * the right; the lines under it carry every other column, so nothing the table
 * showed is lost on a phone.
 */
export function PhoneRow({
  title,
  aside,
  children,
}: {
  title: ReactNode
  aside?: ReactNode
  children?: ReactNode
}) {
  return (
    <li className="border-grid flex flex-col gap-1.5 border-b px-3 py-3 last:border-b-0">
      <div className="flex items-start justify-between gap-3">
        <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">{title}</div>
        {aside ? <div className="flex shrink-0 items-center gap-2">{aside}</div> : null}
      </div>
      {children}
    </li>
  )
}

/** A line of figures under a phone row's first line; it wraps figure by figure. */
export function PhoneLine({ className, children }: { className?: string; children: ReactNode }) {
  return (
    <div
      className={cn(
        'text-text-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs leading-4',
        className
      )}
    >
      {children}
    </div>
  )
}

/** A symbol on a phone row: mono, and wrapped where it must be rather than cut short. */
export function RowSymbol({ children }: { children: ReactNode }) {
  return (
    <span className="text-foreground min-w-0 font-mono text-sm leading-5 font-medium [overflow-wrap:anywhere]">
      {children}
    </span>
  )
}

/** A labelled value on a hairline: the label at the left, the value in mono at the right. */
export function RiskRow({ label, value }: { label: string; value: string }) {
  return (
    <div
      className={cn(
        'border-grid flex min-h-9 items-center justify-between gap-4 border-b py-2 text-sm last:border-b-0',
        RULE
      )}
    >
      <span className="text-text-2">{label}</span>
      <span className="text-foreground min-w-0 text-right font-mono break-words">{value}</span>
    </div>
  )
}

/**
 * Stat cells sit on hairlines: each cell draws its right and bottom line and
 * the strip clips the outer ones, so a short last row ends clean.
 */
export function StatStrip({ className, children }: { className?: string; children: ReactNode }) {
  return <div className={cn('grid overflow-hidden', className)}>{children}</div>
}

export function Stat({
  label,
  value,
  tone,
  bold,
  className,
}: {
  label: string
  value: string
  tone?: 'good' | 'bad' | 'warn' | 'neutral'
  bold?: boolean
  className?: string
}) {
  return (
    <div className={cn(STAT_CELL, className)}>
      <p className={MICRO}>{label}</p>
      <p
        className={cn(
          'text-foreground font-mono font-semibold tabular-nums',
          bold ? 'text-xl leading-7' : 'text-lg leading-6',
          tone === 'good' && 'text-profit',
          tone === 'bad' && 'text-loss',
          tone === 'warn' && 'text-warning'
        )}
      >
        {value}
      </p>
    </div>
  )
}

/**
 * A confirmation for an action that moves money or destroys history.
 *
 * Kept as its own component so the verb on the button is always the verb of the
 * action: "Stop run", "Close all", "KILL". A dialog whose button says OK makes
 * the operator reconstruct what they are agreeing to from the prose above it.
 */
export function ConfirmDialog({
  open,
  onOpenChange,
  title,
  description,
  confirmLabel = 'Confirm',
  cancelLabel = 'Cancel',
  destructive = false,
  loading = false,
  onConfirm,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  title: string
  description?: string
  confirmLabel?: string
  cancelLabel?: string
  destructive?: boolean
  loading?: boolean
  onConfirm: () => void
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-sm">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          {description && <DialogDescription>{description}</DialogDescription>}
        </DialogHeader>
        <DialogFooter>
          <Button
            variant="outline"
            className="max-sm:h-11"
            onClick={() => onOpenChange(false)}
            disabled={loading}
          >
            {cancelLabel}
          </Button>
          <Button
            variant={destructive ? 'destructive' : 'default'}
            onClick={onConfirm}
            disabled={loading}
            className={cn('max-sm:h-11', destructive && 'min-w-[120px]')}
          >
            {loading ? 'Working…' : confirmLabel}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
