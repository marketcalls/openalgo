import { Loader2, Play, Plus, Repeat2 } from 'lucide-react'
import { type FormEvent, type ReactNode, useId, useState } from 'react'
import type { Routine, RoutineBotRef, RoutineKind, RoutineRun, RoutineValues } from '@/api/agent'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Textarea } from '@/components/ui/textarea'
import { istTime } from '@/lib/agent/istTime'
import {
  DAYS,
  draftOf,
  idleLabel,
  MAX_EVERY,
  MIN_EVERY,
  newDraft,
  RUN_STATUS,
  type RoutineDraft,
  toggledDay,
  useRoutines,
  valuesOf,
} from '@/lib/agent/routines'
import { cn } from '@/lib/utils'
import { BotSwitch, Card, ROW, SwitchRow } from './rows'

const NAME_CHARS = 80
const TASK_CHARS = 2000
const FAILURES_BEFORE_SPACING = 3
const KINDS: { kind: RoutineKind; label: string }[] = [
  { kind: 'daily', label: 'Daily' },
  { kind: 'interval', label: 'Repeating' },
  { kind: 'once', label: 'Once' },
]
const CARD = 'rounded-xl bg-card p-3.5 ring-1 ring-inset ring-foreground/[0.06]'
const QUIET = 'text-[13px] text-muted-foreground'
const CHIPS = 'm-0 flex min-w-0 gap-1 border-0 p-0'

interface RoutinesPageProps {
  bot: RoutineBotRef
  botName: string
  color: string | null
  onOpenChat: (conversationId: number) => void
}

export function RoutinesPage({ bot, botName, color, onOpenChat }: RoutinesPageProps) {
  const routines = useRoutines(bot)
  const [editing, setEditing] = useState<Routine | 'new' | null>(null)
  const close = () => setEditing(null)
  const save =
    (routine: Routine | null) => (values: RoutineValues, onError: (message: string) => void) =>
      routines.save(routine, values, { onSaved: close, onError })
  const sorted = [...routines.items].sort(
    (a, b) =>
      Number(b.enabled) - Number(a.enabled) ||
      (a.next_at ?? '￿').localeCompare(b.next_at ?? '￿') ||
      a.name.localeCompare(b.name)
  )

  return (
    <div className="space-y-3">
      {routines.error ? (
        <p role="alert" className="mx-1 text-[13px] text-destructive">
          {routines.error}
        </p>
      ) : null}
      {routines.loading ? (
        <output className={cn('mx-1 flex items-center gap-2', QUIET)}>
          <Loader2 className="size-3.5 animate-spin" aria-hidden />
          Loading routines
        </output>
      ) : null}
      {!routines.loading && sorted.length === 0 && editing === null ? (
        <div className="rounded-xl border border-dashed border-foreground/10 p-5 text-center text-[13px] text-muted-foreground">
          <Repeat2 className="mx-auto mb-2 size-5 opacity-60" aria-hidden />
          Tasks {botName} does on a schedule, each run in a new chat, like a look at your positions
          every morning.
        </div>
      ) : null}
      {sorted.map((routine) =>
        editing !== 'new' && editing?.id === routine.id ? (
          <RoutineEditor
            key={routine.id}
            routine={routine}
            color={color}
            saving={routines.saving}
            onSave={save(routine)}
            onCancel={close}
            onDelete={() => routines.remove(routine, close)}
          />
        ) : (
          <RoutineCard
            key={routine.id}
            routine={routine}
            color={color}
            starting={routines.running === routine.id}
            onEdit={() => setEditing(routine)}
            onToggle={(enabled) => routines.setEnabled(routine, enabled)}
            onRun={() =>
              routines.runNow(routine, (run) => {
                if (run.conversation_id !== null) onOpenChat(run.conversation_id)
              })
            }
            onOpenChat={onOpenChat}
          />
        )
      )}
      {editing === 'new' ? (
        <RoutineEditor
          routine={null}
          color={color}
          saving={routines.saving}
          onSave={save(null)}
          onCancel={close}
        />
      ) : (
        <Card>
          <button
            type="button"
            onClick={() => setEditing('new')}
            className={cn(
              ROW,
              'w-full text-left text-[14px] font-medium hover:bg-foreground/[0.03]'
            )}
          >
            <Plus className="size-4 shrink-0 text-muted-foreground" aria-hidden />
            Add a routine
          </button>
        </Card>
      )}
      <p className={cn('mx-1 leading-normal', QUIET)}>
        {`Or ask ${botName} in a chat: "every weekday at 9:20, check my positions".`}
      </p>
    </div>
  )
}

interface RoutineCardProps {
  routine: Routine
  color: string | null
  starting: boolean
  onEdit: () => void
  onToggle: (enabled: boolean) => void
  onRun: () => void
  onOpenChat: (conversationId: number) => void
}

function RoutineCard({
  routine,
  color,
  starting,
  onEdit,
  onToggle,
  onRun,
  onOpenChat,
}: RoutineCardProps) {
  return (
    <article aria-label={routine.name} className={CARD}>
      <div className="flex items-start gap-2">
        <button
          type="button"
          onClick={onEdit}
          aria-label={`Edit ${routine.name}`}
          className="min-w-0 flex-1 rounded-md text-left hover:opacity-80"
        >
          <span className="block truncate text-[14px] font-medium">{routine.name}</span>
          <span className={cn('mt-0.5 block', QUIET)}>{routine.described}</span>
        </button>
        <BotSwitch
          tint={color}
          checked={routine.enabled}
          aria-label={`Run ${routine.name} on its schedule`}
          onCheckedChange={onToggle}
        />
      </div>
      <p className={cn('mt-2', QUIET)}>
        {routine.next_at ? `Next: ${istTime(routine.next_at)}` : idleLabel(routine)}
      </p>
      <LastRun run={routine.last_run} onOpenChat={onOpenChat} />
      {routine.failures >= FAILURES_BEFORE_SPACING ? (
        <p className="mt-1 text-[13px] text-destructive">
          {`Could not start ${routine.failures} times in a row, so it now waits longer between tries.`}
        </p>
      ) : null}
      <Button
        type="button"
        size="sm"
        variant="ghost"
        className="mt-1.5 -ml-2 h-7 gap-1.5 px-2 text-[13px]"
        disabled={starting}
        onClick={onRun}
      >
        {starting ? (
          <Loader2 className="size-3.5 animate-spin" aria-hidden />
        ) : (
          <Play className="size-3.5" aria-hidden />
        )}
        Run now
      </Button>
    </article>
  )
}

function LastRun({
  run,
  onOpenChat,
}: {
  run: RoutineRun | null
  onOpenChat: (conversationId: number) => void
}) {
  if (!run) return <p className={cn('mt-0.5', QUIET)}>Not run yet</p>
  const chat = run.conversation_id
  const failed = run.status === 'failed' || run.status === 'missed'
  return (
    <div className="mt-0.5 flex items-start justify-between gap-2 text-[13px]">
      <span className={cn('min-w-0', failed ? 'text-destructive' : 'text-muted-foreground')}>
        {`Last: ${RUN_STATUS[run.status]}, ${istTime(run.scheduled_for)}${run.manual ? ', by hand' : ''}`}
        {run.status === 'failed' && run.outcome ? (
          <span className="block">{run.outcome}</span>
        ) : null}
      </span>
      {chat !== null ? (
        <button
          type="button"
          onClick={() => onOpenChat(chat)}
          className="shrink-0 rounded-md text-[13px] font-medium text-foreground hover:underline"
        >
          Open chat
        </button>
      ) : null}
    </div>
  )
}

interface RoutineEditorProps {
  routine: Routine | null
  color: string | null
  saving: boolean
  onSave: (values: RoutineValues, onError: (message: string) => void) => void
  onCancel: () => void
  onDelete?: () => void
}

function RoutineEditor({ routine, color, saving, onSave, onCancel, onDelete }: RoutineEditorProps) {
  const [draft, setDraft] = useState<RoutineDraft>(() => (routine ? draftOf(routine) : newDraft()))
  const [error, setError] = useState<string | null>(null)
  const [deleting, setDeleting] = useState(false)
  const set: SetDraft = (key, value) => setDraft((current) => ({ ...current, [key]: value }))
  const submit = (event: FormEvent) => {
    event.preventDefault()
    setError(null)
    onSave(valuesOf(draft), setError)
  }

  return (
    <form
      onSubmit={submit}
      aria-label={routine ? `Edit ${routine.name}` : 'New routine'}
      className={cn(CARD, 'space-y-3')}
    >
      <Field label="Name">
        {(id) => (
          <Input
            id={id}
            value={draft.name}
            maxLength={NAME_CHARS}
            required
            placeholder="Morning positions"
            onChange={(event) => set('name', event.target.value)}
          />
        )}
      </Field>
      <Field label="What to do each run">
        {(id) => (
          <Textarea
            id={id}
            value={draft.task}
            rows={3}
            maxLength={TASK_CHARS}
            required
            placeholder="Check my open positions and tell me which are down more than 2%."
            onChange={(event) => set('task', event.target.value)}
          />
        )}
      </Field>
      <fieldset aria-label="How often" className={CHIPS}>
        {KINDS.map(({ kind, label }) => (
          <Chip key={kind} on={draft.kind === kind} onClick={() => set('kind', kind)}>
            {label}
          </Chip>
        ))}
      </fieldset>
      <When draft={draft} set={set} />
      <div className="-mx-3.5">
        {draft.kind === 'once' ? null : (
          <SwitchRow
            title="Only on trading days"
            hint="Skips the days NSE is closed"
            checked={draft.tradingDays}
            color={color}
            onChange={(on) => set('tradingDays', on)}
          />
        )}
        <SwitchRow
          title="May search the web"
          checked={draft.webSearch}
          color={color}
          onChange={(on) => set('webSearch', on)}
        />
        <SwitchRow
          title="May offer orders"
          hint="Every order still waits for you to approve it"
          checked={draft.trading}
          color={color}
          onChange={(on) => set('trading', on)}
        />
      </div>
      {error ? (
        <p role="alert" className="text-[13px] text-destructive">
          {error}
        </p>
      ) : null}
      {deleting && onDelete ? (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[13px]">Delete this routine for good?</span>
          <Button type="button" size="sm" variant="destructive" onClick={onDelete}>
            Delete
          </Button>
          <Button type="button" size="sm" variant="ghost" onClick={() => setDeleting(false)}>
            Keep it
          </Button>
        </div>
      ) : (
        <div className="flex items-center gap-2">
          <Button type="submit" size="sm" disabled={saving}>
            {routine ? 'Save' : 'Add routine'}
          </Button>
          <Button type="button" size="sm" variant="ghost" onClick={onCancel}>
            Cancel
          </Button>
          {onDelete ? (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              className="ml-auto text-destructive hover:text-destructive"
              onClick={() => setDeleting(true)}
            >
              Delete
            </Button>
          ) : null}
        </div>
      )}
    </form>
  )
}

type SetDraft = <K extends keyof RoutineDraft>(key: K, value: RoutineDraft[K]) => void

function When({ draft, set }: { draft: RoutineDraft; set: SetDraft }) {
  return (
    <div className="space-y-2">
      {draft.kind === 'once' ? (
        <div className="flex gap-2">
          <Field label="Date">
            {(id) => (
              <Input
                id={id}
                type="date"
                value={draft.date}
                required
                onChange={(e) => set('date', e.target.value)}
              />
            )}
          </Field>
          <Field label="Time, IST">
            {(id) => (
              <Input
                id={id}
                type="time"
                value={draft.time}
                required
                onChange={(e) => set('time', e.target.value)}
              />
            )}
          </Field>
        </div>
      ) : null}
      {draft.kind === 'daily' ? (
        <Field label="Time, IST">
          {(id) => (
            <Input
              id={id}
              type="time"
              value={draft.time}
              required
              onChange={(e) => set('time', e.target.value)}
            />
          )}
        </Field>
      ) : null}
      {draft.kind === 'interval' ? (
        <>
          <Field label="Every, in minutes">
            {(id) => (
              <Input
                id={id}
                type="number"
                min={MIN_EVERY}
                max={MAX_EVERY}
                value={draft.everyMinutes}
                required
                onChange={(e) => set('everyMinutes', Number(e.target.value))}
              />
            )}
          </Field>
          <div className="flex gap-2">
            <Field label="From, IST">
              {(id) => (
                <Input
                  id={id}
                  type="time"
                  value={draft.time}
                  required
                  onChange={(e) => set('time', e.target.value)}
                />
              )}
            </Field>
            <Field label="Until, IST">
              {(id) => (
                <Input
                  id={id}
                  type="time"
                  value={draft.until}
                  required
                  onChange={(e) => set('until', e.target.value)}
                />
              )}
            </Field>
          </div>
        </>
      ) : null}
      {draft.kind === 'once' ? null : (
        <fieldset aria-label="Days" className={CHIPS}>
          {DAYS.map(({ day, name }) => (
            <Chip
              key={day}
              on={draft.days.includes(day)}
              onClick={() => set('days', toggledDay(draft.days, day))}
            >
              {name}
            </Chip>
          ))}
        </fieldset>
      )}
    </div>
  )
}

function Field({ label, children }: { label: string; children: (id: string) => ReactNode }) {
  const id = useId()
  return (
    <div className="min-w-0 flex-1 space-y-1">
      <label htmlFor={id} className="block text-[13px] font-medium">
        {label}
      </label>
      {children(id)}
    </div>
  )
}

function Chip({
  on,
  onClick,
  children,
}: {
  on: boolean
  onClick: () => void
  children: ReactNode
}) {
  return (
    <button
      type="button"
      aria-pressed={on}
      onClick={onClick}
      className={cn(
        'h-8 min-w-0 flex-1 rounded-md text-[12px] font-medium transition-colors',
        on
          ? 'bg-foreground text-background'
          : 'bg-muted text-muted-foreground hover:text-foreground'
      )}
    >
      {children}
    </button>
  )
}
