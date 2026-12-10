import { Loader2, Pause, Pencil, Play, RotateCcw, Trash2, X } from 'lucide-react'
import { useState } from 'react'
import type { Routine } from '@/api/agent'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Badge } from '@/components/ui/badge'
import { Button, buttonVariants } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import {
  aiRunsLine,
  istWhen,
  nextTimes,
  nextTimesLabel,
  problemOf,
  runFailed,
  runLine,
  STATE_WORD,
  stateOf,
  waitsFor,
} from '@/lib/agent/automations'
import { reachedLimit, useRoutineRuns, useStoredSchedulePreview } from '@/lib/agent/routines'
import { cn } from '@/lib/utils'
import { CopyButton } from '../config/CopyButton'
import { GroupHeading, StatusMark } from './parts'

const RUNS_SHOWN = 10

const UNDONE_FIELD: Record<string, string> = {
  name: 'name',
  task: 'instructions',
  schedule: 'schedule',
  event: 'event',
  enabled: 'switch',
  options: 'settings',
  ai_runs_per_day: 'AI run limit',
}

/** What undo puts back, in words: `its schedule and name`. */
export function undoneFields(fields: readonly string[]): string {
  const words = fields.flatMap((field) => UNDONE_FIELD[field] ?? [])
  if (words.length === 0) return 'its last change'
  const listed =
    words.length === 1 ? words[0] : `${words.slice(0, -1).join(', ')} and ${words.at(-1)}`
  return `its ${listed}`
}

export interface PanelActions {
  starting: boolean
  undoing: boolean
  replacing: boolean
  refusal: string | null
  onRun: () => void
  onToggle: (enabled: boolean) => void
  onEdit: () => void
  onUndo: () => void
  onDelete: () => void
  onReplaceAddress: () => void
  onOpenChat: (conversationId: number) => void
}

interface AutomationPanelProps extends PanelActions {
  routine: Routine
  /** A webhook address, the one time it is shown. */
  address: string | null
  onAddressDone: () => void
  /** Closes the panel where it sits beside the list; a sheet has its own close. */
  onClose?: () => void
}

/** One automation's card: its rule, next runs, AI runs today, address, recent runs and actions. */
export function AutomationPanel(props: AutomationPanelProps) {
  const { routine, address, onAddressDone, onClose } = props
  const state = stateOf(routine)
  const problem = problemOf(routine)
  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex items-start gap-3 border-b px-4 py-4">
        <div className="min-w-0 flex-1">
          <h2 className="text-lg font-semibold break-words">{routine.name}</h2>
          <p className="text-sm text-muted-foreground">{routine.described}</p>
        </div>
        {onClose ? (
          <Button type="button" variant="ghost" size="icon-sm" aria-label="Close" onClick={onClose}>
            <X aria-hidden />
          </Button>
        ) : null}
      </div>
      <div className="min-h-0 flex-1 space-y-6 overflow-y-auto px-4 py-4">
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <StatusMark state={state} />
          <span className="font-medium">{STATE_WORD[state]}</span>
          {problem ? <span className="text-destructive">{problem}</span> : null}
        </div>
        <When routine={routine} />
        <section aria-label="AI runs" className="space-y-1">
          <GroupHeading>AI runs</GroupHeading>
          <p className="text-sm tabular-nums">{aiRunsLine(routine)}</p>
          {reachedLimit(routine) ? (
            <p className="text-xs text-destructive">
              It reached its limit today, so its other runs today are skipped. It runs again
              tomorrow.
            </p>
          ) : (
            <p className="text-xs text-muted-foreground">Run now is not counted.</p>
          )}
        </section>
        <Settings routine={routine} />
        {routine.trigger === 'webhook' ? (
          <AddressSection
            address={address}
            replacing={props.replacing}
            onDone={onAddressDone}
            onReplace={props.onReplaceAddress}
          />
        ) : null}
        <section aria-label="Instructions" className="space-y-1">
          <GroupHeading>Each run is asked</GroupHeading>
          <p className="text-sm leading-relaxed break-words whitespace-pre-wrap">{routine.task}</p>
        </section>
        <RecentRuns routineId={routine.id} onOpenChat={props.onOpenChat} />
        {props.refusal ? (
          <p role="alert" className="text-sm text-destructive">
            {props.refusal}
          </p>
        ) : null}
      </div>
      <Actions {...props} state={state} />
    </div>
  )
}

function When({ routine }: { routine: Routine }) {
  const scheduled = routine.trigger === 'schedule' && !routine.done
  const preview = useStoredSchedulePreview(scheduled ? routine.schedule : null)
  return (
    <section aria-label="When it runs" className="space-y-1">
      <GroupHeading>{scheduled ? nextTimesLabel(routine) : 'When it runs'}</GroupHeading>
      {routine.done ? (
        <p className="text-sm">Its time has passed. Edit it to pick a new time.</p>
      ) : !scheduled ? (
        <p className="text-sm">{waitsFor(routine)}</p>
      ) : preview.state === 'refused' ? (
        <p className="text-sm text-destructive">{preview.message}</p>
      ) : preview.state === 'idle' ? (
        <div className="space-y-1">
          <Skeleton className="h-5 w-48" />
          <Skeleton className="h-5 w-48" />
        </div>
      ) : (
        <NextTimes times={nextTimes(routine, preview.preview.next)} />
      )}
    </section>
  )
}

function NextTimes({ times }: { times: readonly string[] }) {
  if (times.length === 0) return <p className="text-sm">Nothing ahead.</p>
  return (
    <ol aria-label="Next runs" className="space-y-1">
      {times.map((time) => (
        <li key={time} className="text-sm tabular-nums">
          {istWhen(time)}
        </li>
      ))}
    </ol>
  )
}

function Settings({ routine }: { routine: Routine }) {
  const { options } = routine
  const shown = [
    options.web_search ? 'Searches the web' : 'No web search',
    options.trading_enabled ? 'May offer orders' : 'Offers no orders',
    ...(options.may_trade ? ['Trades on its own'] : []),
  ]
  return (
    <section aria-label="Settings" className="space-y-2">
      <GroupHeading>Settings</GroupHeading>
      <div className="flex flex-wrap gap-2">
        {shown.map((label) => (
          <Badge key={label} variant="secondary">
            {label}
          </Badge>
        ))}
      </div>
    </section>
  )
}

function AddressSection({
  address,
  replacing,
  onDone,
  onReplace,
}: {
  address: string | null
  replacing: boolean
  onDone: () => void
  onReplace: () => void
}) {
  const [confirming, setConfirming] = useState(false)
  return (
    <section aria-label="Webhook address" className="space-y-2">
      <GroupHeading>Its address</GroupHeading>
      {address ? (
        <div className="space-y-2 rounded-lg border bg-muted p-3">
          <p className="text-sm font-medium">Copy this address now: it is shown only this once.</p>
          <Input
            readOnly
            value={address}
            aria-label="Webhook address"
            className="font-mono text-xs"
            onFocus={(event) => event.currentTarget.select()}
          />
          <p className="text-xs text-muted-foreground">
            Paste it into TradingView, Chartink or any app that sends webhooks. Anyone who has it
            can start this automation, so keep it private.
          </p>
          <div className="flex items-center gap-2">
            <CopyButton text={address} label="Copy address" />
            <Button type="button" size="sm" variant="ghost" onClick={onDone}>
              Done
            </Button>
          </div>
        </div>
      ) : (
        <p className="text-sm text-muted-foreground">
          The address was shown once, when it was made. Replace it to get a new one.
        </p>
      )}
      <Button
        type="button"
        size="sm"
        variant="outline"
        disabled={replacing}
        onClick={() => setConfirming(true)}
      >
        {replacing ? <Loader2 className="animate-spin" aria-hidden /> : null}
        Replace address
      </Button>
      <AlertDialog open={confirming} onOpenChange={setConfirming}>
        <AlertDialogContent role="alertdialog">
          <AlertDialogHeader>
            <AlertDialogTitle>Replace its address?</AlertDialogTitle>
            <AlertDialogDescription>
              The old address stops working at once. Paste the new one into every app that calls it.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Keep it</AlertDialogCancel>
            <AlertDialogAction onClick={onReplace}>Replace address</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  )
}

function RecentRuns({
  routineId,
  onOpenChat,
}: {
  routineId: number
  onOpenChat: (conversationId: number) => void
}) {
  const { runs, loading, error } = useRoutineRuns(routineId)
  return (
    <section aria-label="Recent runs" className="space-y-2">
      <GroupHeading>Recent runs</GroupHeading>
      {loading ? (
        <Skeleton className="h-5 w-full" />
      ) : error ? (
        <p className="text-sm text-destructive">{error}</p>
      ) : runs.length === 0 ? (
        <p className="text-sm text-muted-foreground">It has not run yet.</p>
      ) : (
        <ul className="space-y-2">
          {runs.slice(0, RUNS_SHOWN).map((run) => {
            const chat = run.conversation_id
            return (
              <li key={run.id} className="flex items-start justify-between gap-2 text-sm">
                <span className={cn('min-w-0', runFailed(run) && 'text-destructive')}>
                  {runLine(run)}
                  {run.outcome && run.status !== 'started' ? (
                    <span className="block text-xs text-muted-foreground">{run.outcome}</span>
                  ) : null}
                </span>
                {chat !== null ? (
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    className="shrink-0"
                    onClick={() => onOpenChat(chat)}
                  >
                    Open chat
                  </Button>
                ) : null}
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}

function Actions(props: AutomationPanelProps & { state: ReturnType<typeof stateOf> }) {
  const { routine, state } = props
  const [deleting, setDeleting] = useState(false)
  const undoable = routine.undo !== null
  return (
    <div className="grid grid-cols-2 gap-2 border-t px-4 py-3">
      <Button type="button" disabled={props.starting} onClick={props.onRun}>
        {props.starting ? <Loader2 className="animate-spin" aria-hidden /> : <Play aria-hidden />}
        {routine.trigger === 'schedule' ? 'Run now' : 'Test run'}
      </Button>
      {state === 'done' ? null : (
        <Button type="button" variant="outline" onClick={() => props.onToggle(!routine.enabled)}>
          {routine.enabled ? <Pause aria-hidden /> : <Play aria-hidden />}
          {routine.enabled ? 'Pause' : 'Resume'}
        </Button>
      )}
      <Button type="button" variant="outline" onClick={props.onEdit}>
        <Pencil aria-hidden />
        Edit
      </Button>
      <Button
        type="button"
        variant="outline"
        disabled={!undoable || props.undoing}
        title={
          undoable
            ? `Puts back ${undoneFields(routine.undo ?? [])} as it was before your last change here.`
            : 'Nothing to undo: its last change was not made on this page.'
        }
        onClick={props.onUndo}
      >
        {props.undoing ? (
          <Loader2 className="animate-spin" aria-hidden />
        ) : (
          <RotateCcw aria-hidden />
        )}
        Undo
      </Button>
      <Button
        type="button"
        variant="ghost"
        className="col-span-2 text-destructive hover:text-destructive"
        onClick={() => setDeleting(true)}
      >
        <Trash2 aria-hidden />
        Delete
      </Button>
      <AlertDialog open={deleting} onOpenChange={setDeleting}>
        <AlertDialogContent role="alertdialog">
          <AlertDialogHeader>
            <AlertDialogTitle>{`Delete ${routine.name}?`}</AlertDialogTitle>
            <AlertDialogDescription>
              It stops running, and its run history goes with it. The chats its runs opened stay.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Keep it</AlertDialogCancel>
            <AlertDialogAction
              className={buttonVariants({ variant: 'destructive' })}
              onClick={props.onDelete}
            >
              Delete
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}
