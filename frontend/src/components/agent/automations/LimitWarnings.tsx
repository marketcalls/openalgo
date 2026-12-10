import { Pencil } from 'lucide-react'
import type { Routine } from '@/api/agent'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { limitWarnings } from '@/lib/agent/automations'

interface LimitWarningsProps {
  routines: readonly Routine[]
  onEdit: (routine: Routine) => void
}

/** One line per routine its daily limit on AI runs holds back, each opening its editor. */
export function LimitWarnings({ routines, onEdit }: LimitWarningsProps) {
  const warnings = limitWarnings(routines)
  if (warnings.length === 0) return null
  return (
    <section aria-label="Limits" className="space-y-2">
      {warnings.map(({ routine, message }) => (
        <Alert key={routine.id} variant="warning">
          <AlertDescription className="flex flex-wrap items-center gap-x-4 gap-y-2">
            <span className="min-w-0 flex-1 text-sm">{message}</span>
            <Button
              type="button"
              size="sm"
              variant="outline"
              aria-label={`Edit ${routine.name}`}
              onClick={() => onEdit(routine)}
            >
              <Pencil aria-hidden />
              Edit
            </Button>
          </AlertDescription>
        </Alert>
      ))}
    </section>
  )
}
