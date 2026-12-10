import type { Routine } from '@/api/agent'
import { Button } from '@/components/ui/button'
import { Switch } from '@/components/ui/switch'
import { problemOf, stateOf, statusLine } from '@/lib/agent/automations'
import { cn } from '@/lib/utils'
import { StatusMark } from './parts'

const SWITCH_LABEL: Record<Routine['trigger'], string> = {
  schedule: 'on its schedule',
  webhook: 'when its address is called',
  event: 'when its event happens',
}

interface AutomationListProps {
  routines: readonly Routine[]
  openId: number | null
  refusals: Readonly<Record<number, string>>
  switchOf: (routine: Routine) => boolean
  switching: (routine: Routine) => boolean
  onOpen: (routine: Routine) => void
  onToggle: (routine: Routine, enabled: boolean) => void
}

/** Each automation: its state, name, rule in words and status, with its switch and why the server refused it. */
export function AutomationList({
  routines,
  openId,
  refusals,
  switchOf,
  switching,
  onOpen,
  onToggle,
}: AutomationListProps) {
  return (
    <ul aria-label="Automations" className="divide-y overflow-hidden rounded-xl border bg-card">
      {routines.map((routine) => {
        const state = stateOf(routine)
        const problem = problemOf(routine)
        const refusal = refusals[routine.id]
        return (
          <li
            key={routine.id}
            data-automation-state={state}
            className={cn(
              'relative flex items-start gap-3 px-4 py-3',
              openId === routine.id && 'bg-muted'
            )}
          >
            <StatusMark state={state} className="mt-0.5 shrink-0" />
            <div className="min-w-0 flex-1">
              <Button
                type="button"
                variant="link"
                aria-label={`Open ${routine.name}`}
                onClick={() => onOpen(routine)}
                className="h-auto max-w-full justify-start p-0 text-left text-sm font-medium text-foreground after:absolute after:inset-0"
              >
                <span className="truncate" title={routine.name}>
                  {routine.name}
                </span>
              </Button>
              <p className="text-sm text-foreground">
                {routine.options.may_trade
                  ? `${routine.described}. Trades on its own`
                  : routine.described}
              </p>
              <p className="text-xs text-muted-foreground">{statusLine(routine)}</p>
              {problem ? <p className="mt-1 text-xs text-destructive">{problem}</p> : null}
              {refusal ? (
                <p role="alert" className="relative z-10 mt-1 text-xs text-destructive">
                  {refusal}
                </p>
              ) : null}
            </div>
            {state === 'done' ? null : (
              <Switch
                checked={switchOf(routine)}
                disabled={switching(routine)}
                aria-label={`Run ${routine.name} ${SWITCH_LABEL[routine.trigger]}`}
                onCheckedChange={(enabled) => onToggle(routine, enabled)}
                className="relative z-10 mt-0.5"
              />
            )}
          </li>
        )
      })}
    </ul>
  )
}
