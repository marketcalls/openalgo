import { MoreHorizontal, Pause, Pencil, Play, Trash2 } from 'lucide-react'
import { useState } from 'react'
import type { Routine } from '@/api/agent'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { Switch } from '@/components/ui/switch'
import { problemOf, ruleLine, stateOf, statusLine } from '@/lib/agent/automations'
import { cn } from '@/lib/utils'
import { DeleteAutomationDialog, QueuedLine, StatusMark } from './parts'

const SWITCH_LABEL: Record<Routine['trigger'], string> = {
  schedule: 'on its schedule',
  webhook: 'when its address is called',
  event: 'when its event happens',
}

export interface AutomationRowActions {
  onRun: (routine: Routine) => void
  onEdit: (routine: Routine) => void
  onDelete: (routine: Routine) => void
}

interface AutomationListProps extends AutomationRowActions {
  routines: readonly Routine[]
  openId: number | null
  refusals: Readonly<Record<number, string>>
  switchOf: (routine: Routine) => boolean
  switching: (routine: Routine) => boolean
  onOpen: (routine: Routine) => void
  onToggle: (routine: Routine, enabled: boolean) => void
  /** Names the list for assistive tech; "Automations" unless given. */
  label?: string
}

/** Each automation: its state, name, rule in words and status, with its switch, its menu and why the server refused it. */
export function AutomationList({
  routines,
  openId,
  refusals,
  switchOf,
  switching,
  onOpen,
  onToggle,
  label = 'Automations',
  ...actions
}: AutomationListProps) {
  return (
    <ul aria-label={label} className="divide-y overflow-hidden rounded-xl border bg-card">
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
              <p className="text-sm text-foreground">{ruleLine(routine)}</p>
              <p className="text-xs text-muted-foreground">{statusLine(routine)}</p>
              <QueuedLine routine={routine} className="text-xs" />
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
            <RowMenu
              routine={routine}
              on={state === 'done' ? null : switchOf(routine)}
              switching={switching(routine)}
              onToggle={(enabled) => onToggle(routine, enabled)}
              {...actions}
            />
          </li>
        )
      })}
    </ul>
  )
}

interface RowMenuProps extends AutomationRowActions {
  routine: Routine
  /** Whether it runs now; null when it has nothing left to pause or resume. */
  on: boolean | null
  switching: boolean
  onToggle: (enabled: boolean) => void
}

function RowMenu({ routine, on, switching, onToggle, onRun, onEdit, onDelete }: RowMenuProps) {
  const [deleting, setDeleting] = useState(false)
  const label = `Actions for ${routine.name}`
  return (
    <>
      <DropdownMenu modal={false}>
        <DropdownMenuTrigger
          aria-label={label}
          title={label}
          className="relative z-10 -my-1 flex size-7 shrink-0 items-center justify-center rounded-md text-muted-foreground outline-none hover:bg-muted hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring data-[state=open]:bg-muted data-[state=open]:text-foreground"
        >
          <MoreHorizontal className="size-4" aria-hidden />
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="min-w-[160px]">
          <DropdownMenuItem onSelect={() => onRun(routine)}>
            <Play aria-hidden />
            {routine.trigger === 'schedule' ? 'Run now' : 'Test run'}
          </DropdownMenuItem>
          {on === null ? null : (
            <DropdownMenuItem disabled={switching} onSelect={() => onToggle(!on)}>
              {on ? <Pause aria-hidden /> : <Play aria-hidden />}
              {on ? 'Pause' : 'Resume'}
            </DropdownMenuItem>
          )}
          <DropdownMenuItem onSelect={() => onEdit(routine)}>
            <Pencil aria-hidden />
            Edit
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem variant="destructive" onSelect={() => setDeleting(true)}>
            <Trash2 aria-hidden />
            Delete
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <DeleteAutomationDialog
        routine={routine}
        open={deleting}
        onOpenChange={setDeleting}
        onDelete={() => onDelete(routine)}
      />
    </>
  )
}
