import type { Routine } from '@/api/agent'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { limitWarnings } from '@/lib/agent/automations'
import { MAX_AI_RUNS_PER_DAY } from '@/lib/agent/routines'

interface LimitWarningsProps {
  routines: readonly Routine[]
  /** Why the server refused a change to a routine, by its id. */
  refusals: Readonly<Record<number, string>>
  /** Raise a routine's daily limit on AI runs. */
  onRaise: (routine: Routine, limit: number) => void
  saving: boolean
}

/** One line per routine its daily limit on AI runs holds back, each with the one fix. */
export function LimitWarnings({ routines, refusals, onRaise, saving }: LimitWarningsProps) {
  const warnings = limitWarnings(routines, MAX_AI_RUNS_PER_DAY)
  if (warnings.length === 0) return null
  return (
    <section aria-label="Limits" className="space-y-2">
      {warnings.map(({ routine, message, raiseTo }) => (
        <Alert key={routine.id} variant="warning">
          <AlertDescription className="flex flex-wrap items-center gap-x-4 gap-y-2">
            <span className="min-w-0 flex-1 text-sm">{message}</span>
            {raiseTo !== null ? (
              <Button
                type="button"
                size="sm"
                variant="outline"
                disabled={saving}
                onClick={() => onRaise(routine, raiseTo)}
              >
                {`Raise the limit to ${raiseTo}`}
              </Button>
            ) : null}
            {refusals[routine.id] ? (
              <span role="alert" className="basis-full text-sm text-destructive">
                {refusals[routine.id]}
              </span>
            ) : null}
          </AlertDescription>
        </Alert>
      ))}
    </section>
  )
}
