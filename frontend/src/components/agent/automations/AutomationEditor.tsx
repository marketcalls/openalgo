import { Loader2 } from 'lucide-react'
import { type FormEvent, useId, useState } from 'react'
import type { Routine, RoutineTrigger, RoutineValues } from '@/api/agent'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Textarea } from '@/components/ui/textarea'
import {
  type AutomationDraft,
  draftOf,
  LAST_DAY,
  MONTHS,
  newDraft,
  ON_TIME_MINUTES,
  ORDER_CALLS,
  PRESETS,
  type RunKind,
  recurs,
  saveStep,
  scheduleOf,
  skipsShortMonths,
  toggledDay,
  tradesAlone,
  triggerOf,
} from '@/lib/agent/automationDraft'
import {
  CHANNEL_LABELS,
  comesDueLine,
  istWhen,
  overLimit,
  REPORT_CHANNELS,
  runsPerDayLine,
} from '@/lib/agent/automations'
import {
  DAYS,
  EVENTS,
  MAX_AI_RUNS_PER_DAY,
  MAX_EVERY,
  MAX_REPEAT,
  MIN_EVERY,
  SCHEDULE_TEXT_CHARS,
  useReportChannels,
  useSchedulePreview,
} from '@/lib/agent/routines'
import { CheckFields, CodeFields, ConfirmCodeDialog, KindChoice } from './KindFields'
import { Field, GroupHeading } from './parts'

const NAME_CHARS = 80
const TASK_CHARS = 2000
const SYMBOL_CHARS = 40
const MONTH_DAYS = Array.from({ length: 31 }, (_, index) => String(index + 1))
const TRIGGERS: { trigger: RoutineTrigger; label: string }[] = [
  { trigger: 'schedule', label: 'Schedule' },
  { trigger: 'webhook', label: 'Webhook' },
  { trigger: 'event', label: 'Event' },
]

type SetDraft = <K extends keyof AutomationDraft>(key: K, value: AutomationDraft[K]) => void

function introOf(kind: RunKind, botName: string): string {
  if (kind === 'code')
    return 'Its Python runs on its own, with no AI and no AI runs used. Times are IST.'
  if (kind === 'check') {
    return `A free check runs each time; ${botName} wakes in a new chat only when it finds something. Times are IST.`
  }
  return `Each run is a turn of ${botName} in a new chat of its own. Times are IST.`
}

interface AutomationEditorProps {
  /** The routine being changed; null to make one. */
  routine: Routine | null
  botName: string
  saving: boolean
  onSave: (values: RoutineValues, onError: (message: string) => void) => void
  onClose: () => void
}

/** Makes or changes an automation: what it does, when, and what each run may do. */
export function AutomationEditor({
  routine,
  botName,
  saving,
  onSave,
  onClose,
}: AutomationEditorProps) {
  const [draft, setDraft] = useState<AutomationDraft>(() =>
    routine ? draftOf(routine) : newDraft()
  )
  const [error, setError] = useState<string | null>(null)
  const [confirming, setConfirming] = useState<RoutineValues | null>(null)
  const set: SetDraft = (key, value) => setDraft((current) => ({ ...current, [key]: value }))
  const submit = (event: FormEvent) => {
    event.preventDefault()
    const step = saveStep(routine, draft)
    setError(step.step === 'refuse' ? step.message : null)
    if (step.step === 'nothing') onClose()
    if (step.step === 'confirm') setConfirming(step.values)
    if (step.step === 'save') onSave(step.values, setError)
  }
  const confirmed = () => {
    if (confirming) onSave({ ...confirming, confirm_code: draft.code }, setError)
    setConfirming(null)
  }
  const title = routine ? `Edit ${routine.name}` : 'New automation'

  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent className="flex max-h-[90dvh] flex-col gap-0 overflow-hidden p-0 sm:max-w-xl">
        <DialogHeader className="border-b px-6 py-4">
          <DialogTitle className="text-lg">{title}</DialogTitle>
          <DialogDescription>{introOf(draft.runKind, botName)}</DialogDescription>
        </DialogHeader>
        <form aria-label={title} onSubmit={submit} className="flex min-h-0 flex-1 flex-col">
          <div className="min-h-0 flex-1 space-y-6 overflow-y-auto px-6 py-4">
            <EditorFields draft={draft} set={set} creating={routine === null} />
            {error ? (
              <Alert variant="destructive">
                <AlertDescription>{error}</AlertDescription>
              </Alert>
            ) : null}
          </div>
          <DialogFooter className="border-t px-6 py-4">
            <Button type="button" variant="outline" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={saving}>
              {saving ? <Loader2 className="animate-spin" aria-hidden /> : null}
              {routine ? 'Save' : 'Add automation'}
            </Button>
          </DialogFooter>
        </form>
        <ConfirmCodeDialog
          code={draft.code}
          open={confirming !== null}
          onConfirm={confirmed}
          onCancel={() => setConfirming(null)}
        />
      </DialogContent>
    </Dialog>
  )
}

/** Every field of the form, for the kind chosen; a stored routine keeps its kind and trigger. */
function EditorFields({
  draft,
  set,
  creating,
}: {
  draft: AutomationDraft
  set: SetDraft
  creating: boolean
}) {
  const startedBy = triggerOf(draft)
  const code = draft.runKind === 'code'
  return (
    <>
      {creating ? (
        <KindChoice value={draft.runKind} onChange={(kind) => set('runKind', kind)} />
      ) : null}
      <WhatItDoes draft={draft} set={set} />
      {code ? <CodeFields draft={draft} set={set} /> : null}
      {draft.runKind === 'check' ? <CheckFields draft={draft} set={set} fixed={!creating} /> : null}
      {creating && draft.runKind !== 'check' ? <StartedBy draft={draft} set={set} /> : null}
      {startedBy === 'schedule' ? <ScheduleSection draft={draft} set={set} /> : null}
      {startedBy === 'event' ? <EventSection draft={draft} set={set} /> : null}
      {startedBy === 'webhook' && creating ? (
        <p className="text-sm text-muted-foreground">{WEBHOOK_NOTE[draft.runKind]}</p>
      ) : null}
      {code ? null : <AiRunLimit draft={draft} set={set} />}
      {code ? <CodeOrders draft={draft} set={set} /> : <RunSwitches draft={draft} set={set} />}
      <ResultsSection draft={draft} set={set} />
    </>
  )
}

/** Where its results go: the chat they report into, and the channels they also go to. */
function ResultsSection({ draft, set }: { draft: AutomationDraft; set: SetDraft }) {
  const reading = useReportChannels()
  const setUp = new Set(reading.channels)
  const chosen = new Set(draft.sendTo)
  const offered = REPORT_CHANNELS.filter((channel) => setUp.has(channel) || chosen.has(channel))
  const scheduled = triggerOf(draft) === 'schedule'
  return (
    <section aria-label="Where results go" className="space-y-4">
      <GroupHeading>Where results go</GroupHeading>
      {scheduled ? (
        <Field
          label="Report to"
          hint="A routine that runs more often than every 15 minutes reports to its own results chat."
        >
          {(id) => (
            <Select
              value={String(draft.reportTo)}
              onValueChange={(value) =>
                set('reportTo', value === 'main' || value === 'results' ? value : Number(value))
              }
            >
              <SelectTrigger id={id}>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="main">The bot's chat</SelectItem>
                <SelectItem value="results">Its own results chat</SelectItem>
                {typeof draft.reportTo === 'number' ? (
                  <SelectItem value={String(draft.reportTo)}>The chat it was made in</SelectItem>
                ) : null}
              </SelectContent>
            </Select>
          )}
        </Field>
      ) : (
        <p className="text-xs text-muted-foreground">
          Its results go to its own results chat, so calls and events never interrupt a chat you
          work in.
        </p>
      )}
      {reading.loading ? (
        <output className="block text-xs text-muted-foreground">
          Reading which alert channels are set up
        </output>
      ) : reading.error ? (
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <p role="alert" className="text-loss">
            {reading.error}
          </p>
          <Button type="button" size="sm" variant="outline" onClick={reading.retry}>
            Retry
          </Button>
        </div>
      ) : offered.length === 0 ? (
        <p className="text-xs text-muted-foreground">
          Set up Telegram, WhatsApp, Slack or Discord in the alert settings to send results there
          too.
        </p>
      ) : (
        offered.map((channel) => (
          <SwitchField
            key={channel}
            label={`Also send to ${CHANNEL_LABELS[channel]}`}
            hint={
              setUp.has(channel)
                ? undefined
                : `${CHANNEL_LABELS[channel]} is not set up now, so nothing reaches it.`
            }
            checked={chosen.has(channel)}
            onChange={(on) =>
              set(
                'sendTo',
                REPORT_CHANNELS.filter((name) => (name === channel ? on : chosen.has(name)))
              )
            }
          />
        ))
      )}
    </section>
  )
}

const WEBHOOK_NOTE: Record<RunKind, string> = {
  ai: 'Its address is shown once you add it. Whatever the caller sends reaches the bot as information only: the instructions above are always yours.',
  check: '',
  code: 'Its address is shown once you add it. What the caller sends reaches your code as openalgo_routine.call.',
}

function StartedBy({ draft, set }: { draft: AutomationDraft; set: SetDraft }) {
  return (
    <div className="space-y-2">
      <p className="text-sm font-medium">Started by</p>
      <Tabs
        value={draft.trigger}
        onValueChange={(value) => {
          const chosen = TRIGGERS.find(({ trigger }) => trigger === value)
          if (chosen) set('trigger', chosen.trigger)
        }}
      >
        <TabsList aria-label="Started by" className="w-full">
          {TRIGGERS.map(({ trigger, label }) => (
            <TabsTrigger key={trigger} value={trigger}>
              {label}
            </TabsTrigger>
          ))}
        </TabsList>
      </Tabs>
    </div>
  )
}

function AiRunLimit({ draft, set }: { draft: AutomationDraft; set: SetDraft }) {
  return (
    <Field
      label="AI runs a day, at most"
      hint={
        draft.runKind === 'check'
          ? 'Only runs where the check wakes the bot count; the check itself is free. Run now is not counted.'
          : 'Run now is not counted.'
      }
    >
      {(id) => (
        <Input
          id={id}
          type="number"
          inputMode="numeric"
          min={1}
          max={MAX_AI_RUNS_PER_DAY}
          value={draft.aiRunsPerDay}
          required
          className="w-32"
          onChange={(event) => set('aiRunsPerDay', Number(event.target.value))}
        />
      )}
    </Field>
  )
}

const TASK_FIELD: Record<RunKind, { label: string; placeholder: string; rows: number }> = {
  ai: {
    label: 'What to do each run',
    placeholder: 'Check my open positions and tell me which are down more than 2%.',
    rows: 3,
  },
  code: {
    label: 'What it is for (optional)',
    placeholder: 'Sends my open positions at 9:20.',
    rows: 2,
  },
  check: {
    label: 'What the bot does when the check wakes it',
    placeholder: 'Read what changed and tell me if it matters for my positions.',
    rows: 3,
  },
}

/** The name, and the instructions a run's bot is given. */
function WhatItDoes({ draft, set }: { draft: AutomationDraft; set: SetDraft }) {
  const task = TASK_FIELD[draft.runKind]
  return (
    <div className="space-y-4">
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
      <Field label={task.label}>
        {(id) => (
          <Textarea
            id={id}
            value={draft.task}
            rows={task.rows}
            maxLength={TASK_CHARS}
            required={draft.runKind !== 'code'}
            placeholder={task.placeholder}
            onChange={(event) => set('task', event.target.value)}
          />
        )}
      </Field>
    </div>
  )
}

function TimeField({
  label,
  value,
  onChange,
}: {
  label: string
  value: string
  onChange: (value: string) => void
}) {
  return (
    <Field label={label}>
      {(id) => (
        <Input
          id={id}
          type="time"
          value={value}
          required
          onChange={(event) => onChange(event.target.value)}
        />
      )}
    </Field>
  )
}

function DayButtons({ draft, set }: { draft: AutomationDraft; set: SetDraft }) {
  return (
    <fieldset className="space-y-2">
      <legend className="text-sm font-medium">Days</legend>
      <div className="grid grid-cols-7 gap-1">
        {DAYS.map(({ day, name }) => {
          const on = draft.days.includes(day)
          return (
            <Button
              key={day}
              type="button"
              size="sm"
              variant={on ? 'secondary' : 'outline'}
              aria-pressed={on}
              onClick={() => set('days', toggledDay(draft.days, day))}
            >
              {name}
            </Button>
          )
        })}
      </div>
    </fieldset>
  )
}

function MonthDaySelect({ draft, set }: { draft: AutomationDraft; set: SetDraft }) {
  return (
    <Field label="Day of the month">
      {(id) => (
        <Select value={draft.monthDay} onValueChange={(value) => set('monthDay', value)}>
          <SelectTrigger id={id}>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {MONTH_DAYS.map((day) => (
              <SelectItem key={day} value={day}>
                {day}
              </SelectItem>
            ))}
            <SelectItem value={LAST_DAY}>Last day</SelectItem>
          </SelectContent>
        </Select>
      )}
    </Field>
  )
}

function PresetFields({ draft, set }: { draft: AutomationDraft; set: SetDraft }) {
  const at = (value: string) => set('time', value)
  switch (draft.preset) {
    case 'interval':
      return (
        <>
          <Field label="Every, in minutes">
            {(id) => (
              <Input
                id={id}
                type="number"
                inputMode="numeric"
                min={MIN_EVERY}
                max={MAX_EVERY}
                value={draft.everyMinutes}
                required
                className="w-32"
                onChange={(event) => set('everyMinutes', Number(event.target.value))}
              />
            )}
          </Field>
          <div className="flex gap-4">
            <TimeField label="From" value={draft.time} onChange={at} />
            <TimeField label="To" value={draft.until} onChange={(value) => set('until', value)} />
          </div>
          <DayButtons draft={draft} set={set} />
        </>
      )
    case 'daily':
      return <TimeField label="Time" value={draft.time} onChange={at} />
    case 'weekly':
      return (
        <>
          <TimeField label="Time" value={draft.time} onChange={at} />
          <DayButtons draft={draft} set={set} />
        </>
      )
    case 'monthly':
      return (
        <>
          <div className="flex gap-4">
            <MonthDaySelect draft={draft} set={set} />
            <TimeField label="Time" value={draft.time} onChange={at} />
          </div>
          {skipsShortMonths(draft) ? (
            <p className="text-xs text-muted-foreground">
              {`Months without day ${draft.monthDay} are skipped. Choose Last day for the end of every month.`}
            </p>
          ) : null}
        </>
      )
    case 'yearly':
      return (
        <div className="flex flex-wrap gap-4">
          <Field label="Month">
            {(id) => (
              <Select
                value={String(draft.month)}
                onValueChange={(value) => set('month', Number(value))}
              >
                <SelectTrigger id={id}>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {MONTHS.map((name, index) => (
                    <SelectItem key={name} value={String(index + 1)}>
                      {name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            )}
          </Field>
          <MonthDaySelect draft={draft} set={set} />
          <TimeField label="Time" value={draft.time} onChange={at} />
        </div>
      )
    case 'once':
      return (
        <div className="flex gap-4">
          <Field label="Date">
            {(id) => (
              <Input
                id={id}
                type="date"
                value={draft.date}
                required
                onChange={(event) => set('date', event.target.value)}
              />
            )}
          </Field>
          <TimeField label="Time" value={draft.time} onChange={at} />
        </div>
      )
    case 'custom':
      return (
        <Field
          label="When, in words or cron"
          hint={
            'Like "every 15m", "weekdays at 9:15", "every monday 9am", "in 30m", "2026-12-15 09:15" or a cron line "0 8 * * MON-FRI". L in the day of the month is its last day.'
          }
        >
          {(id) => (
            <Input
              id={id}
              value={draft.text}
              maxLength={SCHEDULE_TEXT_CHARS}
              required
              placeholder="every minute from 9:15 to 15:30"
              onChange={(event) => set('text', event.target.value)}
            />
          )}
        </Field>
      )
  }
}

function ScheduleSection({ draft, set }: { draft: AutomationDraft; set: SetDraft }) {
  return (
    <section aria-label="When" className="space-y-4">
      <Field label="Repeats">
        {(id) => (
          <Select
            value={draft.preset}
            onValueChange={(value) => {
              const chosen = PRESETS.find(({ preset }) => preset === value)
              if (chosen) set('preset', chosen.preset)
            }}
          >
            <SelectTrigger id={id} className="w-full sm:w-56">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {PRESETS.map(({ preset, label }) => (
                <SelectItem key={preset} value={preset}>
                  {label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        )}
      </Field>
      <PresetFields draft={draft} set={set} />
      {recurs(draft.preset) ? (
        <>
          <SwitchField
            label="Only on trading days"
            hint="Skips the days NSE is closed. A monthly or yearly date that falls on one is skipped, not moved."
            checked={draft.tradingDays}
            onChange={(on) => set('tradingDays', on)}
          />
          <Field label="Stop after this many runs" hint="Leave it at 0 to keep it running.">
            {(id) => (
              <Input
                id={id}
                type="number"
                inputMode="numeric"
                min={0}
                max={MAX_REPEAT}
                value={draft.repeat}
                className="w-32"
                onChange={(event) => set('repeat', Number(event.target.value))}
              />
            )}
          </Field>
        </>
      ) : null}
      <SchedulePreviewNote draft={draft} />
    </section>
  )
}

function SchedulePreviewNote({ draft }: { draft: AutomationDraft }) {
  const empty = draft.preset === 'custom' && !draft.text.trim()
  const shown = useSchedulePreview(empty ? null : scheduleOf(draft))
  if (shown.state === 'refused') {
    return (
      <p role="alert" className="text-sm text-loss">
        {shown.message}
      </p>
    )
  }
  if (shown.state === 'idle') return null
  const { preview } = shown
  const once = preview.schedule.kind === 'once'
  const over = draft.runKind === 'ai' && overLimit(preview.runs_per_day, once, draft.aiRunsPerDay)
  return (
    <div className="space-y-2">
      <output
        aria-label="When it runs"
        className="block space-y-1 rounded-md border border-line bg-raised p-3"
      >
        <span className="block text-sm font-medium">{preview.described}</span>
        <GroupHeading>Next runs</GroupHeading>
        {preview.next.length > 0 ? (
          <ol className="text-sm tabular-nums">
            {preview.next.map((time) => (
              <li key={time}>{istWhen(time)}</li>
            ))}
          </ol>
        ) : (
          <span className="block text-sm">Nothing ahead.</span>
        )}
        <span className="block text-xs text-muted-foreground">
          {runsPerDayLine(preview.runs_per_day, once)}
        </span>
      </output>
      {over ? (
        <Alert variant="warning">
          <AlertDescription className="text-sm">
            {`It ${comesDueLine(preview.runs_per_day, draft.aiRunsPerDay)} Choose fewer runs, or a higher limit below.`}
          </AlertDescription>
        </Alert>
      ) : null}
    </div>
  )
}

function EventSection({ draft, set }: { draft: AutomationDraft; set: SetDraft }) {
  return (
    <section aria-label="Event" className="space-y-4">
      <Field label="When">
        {(id) => (
          <Select
            value={draft.eventOn}
            onValueChange={(value) => {
              const chosen = EVENTS.find(({ on }) => on === value)
              if (chosen) set('eventOn', chosen.on)
            }}
          >
            <SelectTrigger id={id}>
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {EVENTS.map(({ on, label }) => (
                <SelectItem key={on} value={on}>
                  {label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        )}
      </Field>
      <Field label="Only for this symbol" hint="The orders your bots place never start it.">
        {(id) => (
          <Input
            id={id}
            value={draft.symbol}
            maxLength={SYMBOL_CHARS}
            placeholder="Every symbol"
            onChange={(event) => set('symbol', event.target.value.toUpperCase())}
          />
        )}
      </Field>
    </section>
  )
}

function SwitchField({
  label,
  hint,
  checked,
  onChange,
}: {
  label: string
  hint?: string
  checked: boolean
  onChange: (checked: boolean) => void
}) {
  const id = useId()
  return (
    <div className="flex items-start justify-between gap-4">
      <div className="min-w-0 space-y-1">
        <Label htmlFor={id}>{label}</Label>
        {hint ? <p className="text-xs text-muted-foreground">{hint}</p> : null}
      </div>
      <Switch id={id} checked={checked} onCheckedChange={onChange} />
    </div>
  )
}

function RunSwitches({ draft, set }: { draft: AutomationDraft; set: SetDraft }) {
  return (
    <section aria-label="What each run may do" className="space-y-4">
      <SwitchField
        label="May search the web"
        checked={draft.webSearch}
        onChange={(on) => set('webSearch', on)}
      />
      <SwitchField
        label="May offer orders"
        hint={
          tradesAlone(draft)
            ? 'Run now still asks you to approve each one.'
            : 'Every order still waits for you to approve it.'
        }
        checked={draft.trading}
        onChange={(on) => set('trading', on)}
      />
      {draft.runKind === 'ai' && triggerOf(draft) === 'schedule' && draft.trading ? (
        <SwitchField
          label="May trade on its own"
          hint={`Its scheduled runs place, change and cancel orders without asking you, up to ${ORDER_CALLS} a run. A run that starts more than ${ON_TIME_MINUTES} minutes late asks you for each one. Your risk limits still apply.`}
          checked={draft.tradesAlone}
          onChange={(on) => set('tradesAlone', on)}
        />
      ) : null}
    </section>
  )
}

/** A code routine's one trading switch, for its scheduled runs. */
function CodeOrders({ draft, set }: { draft: AutomationDraft; set: SetDraft }) {
  return (
    <section aria-label="What each run may do" className="space-y-4">
      {draft.trigger === 'schedule' ? (
        <SwitchField
          label="Places orders"
          hint={`Its scheduled runs may place, change and cancel orders once you read and confirm its code: up to ${ORDER_CALLS} order calls a run, each leg of a basket counted as one, and none from a run that starts more than ${ON_TIME_MINUTES} minutes late. Agent trading, the bot's May place orders, the agent's order limits, Semi-Auto and the Analyzer still apply.`}
          checked={draft.placesOrders}
          onChange={(on) => set('placesOrders', on)}
        />
      ) : (
        <p className="text-xs text-muted-foreground">
          Only scheduled code places orders: the order calls of a webhook's or an event's runs are
          refused.
        </p>
      )}
    </section>
  )
}
