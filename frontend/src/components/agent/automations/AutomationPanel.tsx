import { Loader2, Pause, Pencil, Play, RotateCcw, Trash2, X } from 'lucide-react'
import { useState } from 'react'
import type { Routine, RoutineOrderCall, RoutineRun } from '@/api/agent'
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
  checkLine,
  comesDueLine,
  comesDuePastLimit,
  durationLabel,
  istWhen,
  KIND_WORD,
  nextTimesLabel,
  orderLines,
  placesOrders,
  problemOf,
  reportLines,
  reportWords,
  runFailed,
  runLine,
  STATE_WORD,
  stateOf,
  tradesOnItsOwn,
  undoneFields,
  WAITING_LINE,
  waitsFor,
} from '@/lib/agent/automations'
import { reachedLimit, useRoutineRuns } from '@/lib/agent/routines'
import { cn } from '@/lib/utils'
import { CopyButton } from '../config/CopyButton'
import { GroupHeading, StatusMark } from './parts'

const RUNS_SHOWN = 10
const DEFAULT_TIME_LIMIT = 60

export interface PanelActions {
  /** Its switch, as asked while a change is on its way. */
  on: boolean
  switching: boolean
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

/** One automation's card: its rule, what runs, next runs, AI runs today, address, last output, recent runs and actions. */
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
          <Badge variant="outline">{KIND_WORD[routine.kind]}</Badge>
          {placesOrders(routine) ? <Badge variant="outline">Places orders</Badge> : null}
        </div>
        {routine.delivery_error ? (
          <p className="text-sm text-destructive">
            A result could not be sent on ({routine.delivery_error}). Its run still counts as done;
            fix the channel in the alert settings, or choose another in Edit.
          </p>
        ) : null}
        <When routine={routine} />
        {routine.kind === 'code' ? null : (
          <section aria-label="AI runs" className="space-y-1">
            <GroupHeading>AI runs</GroupHeading>
            <p className="text-sm tabular-nums">{aiRunsLine(routine)}</p>
            <AiRunsNote routine={routine} />
          </section>
        )}
        <Settings routine={routine} />
        {routine.trigger === 'webhook' ? (
          <AddressSection
            address={address}
            replacing={props.replacing}
            onDone={onAddressDone}
            onReplace={props.onReplaceAddress}
          />
        ) : null}
        <WhatRuns routine={routine} />
        {routine.kind === 'ai' ? null : <LastOutput run={routine.last_run} />}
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

function AiRunsNote({ routine }: { routine: Routine }) {
  if (reachedLimit(routine)) {
    return (
      <p className="text-xs text-destructive">
        It reached its limit today, so its other runs today are skipped. It runs again tomorrow.
      </p>
    )
  }
  if (routine.runs_per_day !== null && comesDuePastLimit(routine)) {
    return (
      <p className="text-xs text-muted-foreground">
        {`It ${comesDueLine(routine.runs_per_day, routine.ai_runs_per_day)}`}
      </p>
    )
  }
  if (routine.kind === 'check') {
    return (
      <p className="text-xs text-muted-foreground">
        Only runs where its check wakes the bot count; the check itself is free. Run now is not
        counted.
      </p>
    )
  }
  return <p className="text-xs text-muted-foreground">Run now is not counted.</p>
}

function CodeBlock({ code, wrap = false }: { code: string; wrap?: boolean }) {
  return (
    <pre
      className={cn(
        'max-h-60 overflow-auto rounded-lg border bg-muted p-3 font-mono text-xs leading-relaxed',
        wrap ? 'whitespace-pre-wrap break-words' : 'whitespace-pre'
      )}
    >
      {code}
    </pre>
  )
}

/** The code it runs, the check it makes, and what its bot is asked. */
function WhatRuns({ routine }: { routine: Routine }) {
  const task = routine.task ? (
    <p className="text-sm leading-relaxed break-words whitespace-pre-wrap">{routine.task}</p>
  ) : null
  if (routine.kind === 'code') {
    return (
      <section aria-label="Its code" className="space-y-2">
        <GroupHeading>Its code</GroupHeading>
        {task}
        <CodeBlock code={routine.code ?? ''} />
      </section>
    )
  }
  return (
    <>
      {routine.kind === 'check' ? (
        <section aria-label="Its check" className="space-y-2">
          <GroupHeading>Its check</GroupHeading>
          <p className="text-sm break-words">{checkLine(routine)}</p>
          {routine.check?.type === 'code' ? <CodeBlock code={routine.code ?? ''} /> : null}
        </section>
      ) : null}
      <section aria-label="Instructions" className="space-y-1">
        <GroupHeading>
          {routine.kind === 'check'
            ? 'When the check wakes it, the bot is asked'
            : 'Each run is asked'}
        </GroupHeading>
        {task}
      </section>
    </>
  )
}

function OrderList({ orders }: { orders: readonly RoutineOrderCall[] }) {
  return (
    <ul aria-label="Orders" className="space-y-1">
      {orderLines(orders).map(({ key, line, refused }) => (
        <li key={key} className={cn('text-xs break-words', refused && 'text-destructive')}>
          {line}
        </li>
      ))}
    </ul>
  )
}

/** What its newest run printed, wrote to stderr, took and ordered. */
function LastOutput({ run }: { run: RoutineRun | null }) {
  if (!run) return null
  if (!run.output && !run.errors && run.orders.length === 0 && run.duration_ms === null) return null
  const took = run.duration_ms === null ? '' : `, in ${durationLabel(run.duration_ms)}`
  return (
    <section aria-label="Last output" className="space-y-2">
      <GroupHeading>{`Last output, ${istWhen(run.scheduled_for)}${took}`}</GroupHeading>
      {run.output ? (
        <CodeBlock code={run.output} wrap />
      ) : (
        <p className="text-sm text-muted-foreground">It printed nothing.</p>
      )}
      {run.errors ? (
        <pre className="max-h-40 overflow-auto rounded-lg border p-3 font-mono text-xs leading-relaxed whitespace-pre-wrap text-destructive">
          {run.errors}
        </pre>
      ) : null}
      {run.orders.length > 0 ? <OrderList orders={run.orders} /> : null}
    </section>
  )
}

function When({ routine }: { routine: Routine }) {
  const ahead = routine.trigger === 'schedule' && !routine.done && !routine.waiting
  return (
    <section aria-label="When it runs" className="space-y-1">
      <GroupHeading>{ahead ? nextTimesLabel(routine) : 'When it runs'}</GroupHeading>
      <WhenBody routine={routine} />
    </section>
  )
}

function WhenBody({ routine }: { routine: Routine }) {
  if (routine.done) {
    return <p className="text-sm">Its time has passed. Edit it to pick a new time.</p>
  }
  if (routine.waiting) return <p className="text-sm">{WAITING_LINE}</p>
  if (routine.trigger !== 'schedule') return <p className="text-sm">{waitsFor(routine)}</p>
  return <NextTimes times={routine.next_runs} />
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

function settingWords(routine: Routine): string[] {
  const { options } = routine
  if (routine.kind === 'code') {
    return [
      ...(placesOrders(routine) ? [] : ['Places no orders']),
      `Stops after ${routine.time_limit ?? DEFAULT_TIME_LIMIT} s`,
      ...reportWords(routine),
    ]
  }
  return [
    options.web_search ? 'Searches the web' : 'No web search',
    options.trading_enabled ? 'May offer orders' : 'Offers no orders',
    ...(tradesOnItsOwn(routine) ? ['Trades on its own'] : []),
    ...reportWords(routine),
  ]
}

function Settings({ routine }: { routine: Routine }) {
  const shown = settingWords(routine)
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
              <li key={run.id} className="flex items-center justify-between gap-2 text-sm">
                <div className={cn('min-w-0', runFailed(run) && 'text-destructive')}>
                  {runLine(run)}
                  {run.outcome && run.status !== 'started' ? (
                    <span className="block text-xs text-muted-foreground">{run.outcome}</span>
                  ) : null}
                  {reportLines(run).map((line) => (
                    <span
                      key={line.text}
                      className={cn(
                        'block text-xs',
                        line.failed ? 'text-destructive' : 'text-muted-foreground'
                      )}
                    >
                      {line.text}
                    </span>
                  ))}
                  {run.orders.length > 0 ? <OrderList orders={run.orders} /> : null}
                </div>
                {chat !== null ? (
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    className="shrink-0"
                    onClick={() => onOpenChat(chat)}
                  >
                    See run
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
        <Button
          type="button"
          variant="outline"
          disabled={props.switching}
          onClick={() => props.onToggle(!props.on)}
        >
          {props.on ? <Pause aria-hidden /> : <Play aria-hidden />}
          {props.on ? 'Pause' : 'Resume'}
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
