import { AlertTriangle, Check, Hourglass } from 'lucide-react'
import { type ReactNode, useId } from 'react'
import { Label } from '@/components/ui/label'
import { type AutomationState, STATE_WORD } from '@/lib/agent/automations'
import { cn } from '@/lib/utils'

/** On: a filled dot. Paused: a hollow one. Waiting: an hourglass. Done: a check. Needs you: a warning sign. */
export function StatusMark({ state, className }: { state: AutomationState; className?: string }) {
  const word = STATE_WORD[state]
  if (state === 'waiting') {
    return <Hourglass aria-label={word} className={cn('size-4 text-foreground', className)} />
  }
  if (state === 'done') {
    return <Check aria-label={word} className={cn('size-4 text-muted-foreground', className)} />
  }
  if (state === 'needs-you') {
    return <AlertTriangle aria-label={word} className={cn('size-4 text-destructive', className)} />
  }
  return (
    <span
      role="img"
      aria-label={word}
      className={cn('flex size-4 items-center justify-center', className)}
    >
      <span
        className={cn(
          'size-2 rounded-full',
          state === 'on' ? 'bg-primary' : 'border border-muted-foreground'
        )}
      />
    </span>
  )
}

/** A label above its control, joined by id. */
export function Field({
  label,
  hint,
  className,
  children,
}: {
  label: string
  hint?: string
  className?: string
  children: (id: string) => ReactNode
}) {
  const id = useId()
  return (
    <div className={cn('min-w-0 flex-1 space-y-2', className)}>
      <Label htmlFor={id}>{label}</Label>
      {children(id)}
      {hint ? <p className="text-xs text-muted-foreground">{hint}</p> : null}
    </div>
  )
}

/** A small heading over a group in a panel or dialog. */
export function GroupHeading({ children }: { children: ReactNode }) {
  return <h3 className="text-xs font-medium text-muted-foreground">{children}</h3>
}
