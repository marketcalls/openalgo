import { FileCode, type LucideIcon, Radar, Sparkles } from 'lucide-react'
import { lazy, Suspense, useId } from 'react'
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
import { Input } from '@/components/ui/input'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import {
  type AutomationDraft,
  type CheckType,
  MAX_TIME_LIMIT,
  MIN_TIME_LIMIT,
  ON_TIME_MINUTES,
  ORDER_CALLS,
  RUN_KINDS,
  type RunKind,
  runsCode,
  TIME_LIMIT,
} from '@/lib/agent/automationDraft'
import { cn } from '@/lib/utils'
import { Field } from './parts'

const PythonEditor = lazy(() =>
  import('@/components/ui/python-editor').then((module) => ({ default: module.PythonEditor }))
)

const URL_CHARS = 2000
const KIND_ICON: Record<RunKind, LucideIcon> = { code: FileCode, ai: Sparkles, check: Radar }
const CHECK_TYPES: { type: CheckType; label: string }[] = [
  { type: 'url', label: 'Watch a page' },
  { type: 'code', label: 'Run code' },
]
const CODE_PLACEHOLDER = `import openalgo_routine

client = openalgo_routine.client()
print(client.funds())`
const CHECK_PLACEHOLDER = `import json
# The last line decides: wake the bot with what was found, or not.
print(json.dumps({"wake": True, "context": "NIFTY crossed 24,000"}))`

type SetDraft = <K extends keyof AutomationDraft>(key: K, value: AutomationDraft[K]) => void

/** Code, AI, or Check then AI: one bordered row each. */
export function KindChoice({
  value,
  onChange,
}: {
  value: RunKind
  onChange: (kind: RunKind) => void
}) {
  const id = useId()
  return (
    <div className="space-y-2">
      <p id={id} className="text-sm font-medium">
        What runs
      </p>
      <div role="radiogroup" aria-labelledby={id} className="space-y-2">
        {RUN_KINDS.map(({ kind, label, hint }) => {
          const Icon = KIND_ICON[kind]
          const chosen = value === kind
          return (
            <label
              key={kind}
              className={cn(
                'flex cursor-pointer items-start gap-3 rounded-md border border-line px-3.5 py-3 transition-colors has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-ring motion-reduce:transition-none',
                chosen ? 'border-brand bg-brand-soft' : 'hover:bg-raised'
              )}
            >
              <input
                type="radio"
                name={`${id}-kind`}
                value={kind}
                checked={chosen}
                aria-labelledby={`${id}-${kind}`}
                aria-describedby={`${id}-${kind}-hint`}
                onChange={() => onChange(kind)}
                className="sr-only"
              />
              <Icon aria-hidden className="mt-0.5 size-4 shrink-0" />
              <span className="min-w-0">
                <span id={`${id}-${kind}`} className="block text-sm font-medium">
                  {label}
                </span>
                <span id={`${id}-${kind}-hint`} className="block text-xs text-muted-foreground">
                  {hint}
                </span>
              </span>
            </label>
          )
        })}
      </div>
    </div>
  )
}

/** The strategy pages' Python editor, loaded when a form first needs it. */
export function CodeField({
  label,
  hint,
  code,
  placeholder,
  onChange,
}: {
  label: string
  hint: string
  code: string
  placeholder: string
  onChange: (code: string) => void
}) {
  const id = useId()
  return (
    <div className="space-y-2">
      <p id={id} className="text-sm font-medium">
        {label}
      </p>
      <div className="h-60 overflow-hidden rounded-md border border-input">
        <Suspense fallback={<Skeleton className="h-full w-full rounded-none" />}>
          <PythonEditor value={code} onChange={onChange} label={label} placeholder={placeholder} />
        </Suspense>
      </div>
      <p className="text-xs text-muted-foreground">{hint}</p>
    </div>
  )
}

/** The Python a code routine runs, or a check's: its editor and its time limit. */
export function CodeFields({ draft, set }: { draft: AutomationDraft; set: SetDraft }) {
  if (!runsCode(draft)) return null
  const check = draft.runKind === 'check'
  return (
    <>
      <CodeField
        label={check ? 'Check code' : 'Code'}
        hint={
          check
            ? 'Its last printed line decides: {"wake": true, "context": "..."} wakes the bot with the context, {"wake": false} does not. Printing nothing wakes nobody.'
            : 'What it prints is sent to you; printing nothing sends nothing. openalgo_routine.client() reads OpenAlgo with a key that works only while the run lasts.'
        }
        code={draft.code}
        placeholder={check ? CHECK_PLACEHOLDER : CODE_PLACEHOLDER}
        onChange={(code) => set('code', code)}
      />
      <Field
        label="Time limit, in seconds"
        hint={`It is stopped after this long, or once it prints 1 MB. However it ends, everything it started ends with it. ${MIN_TIME_LIMIT} to ${MAX_TIME_LIMIT}.`}
      >
        {(id) => (
          <Input
            id={id}
            type="number"
            inputMode="numeric"
            min={MIN_TIME_LIMIT}
            max={MAX_TIME_LIMIT}
            value={draft.timeLimit > 0 ? draft.timeLimit : ''}
            placeholder={String(TIME_LIMIT)}
            className="w-32"
            onChange={(event) => set('timeLimit', Number(event.target.value) || 0)}
          />
        )}
      </Field>
    </>
  )
}

/** What a check runs before the bot wakes: a page it watches, or Python. */
export function CheckFields({
  draft,
  set,
  fixed,
}: {
  draft: AutomationDraft
  set: SetDraft
  /** A stored check keeps its type; its address or code can change. */
  fixed: boolean
}) {
  return (
    <section aria-label="The check" className="space-y-4">
      {fixed ? null : (
        <div className="space-y-2">
          <p className="text-sm font-medium">The check</p>
          <Tabs
            value={draft.checkType}
            onValueChange={(value) => {
              const chosen = CHECK_TYPES.find(({ type }) => type === value)
              if (chosen) set('checkType', chosen.type)
            }}
          >
            <TabsList aria-label="The check" className="w-full">
              {CHECK_TYPES.map(({ type, label }) => (
                <TabsTrigger key={type} value={type}>
                  {label}
                </TabsTrigger>
              ))}
            </TabsList>
          </Tabs>
        </div>
      )}
      {draft.checkType === 'url' ? (
        <Field
          label="Page to watch"
          hint="It reads the page's words each run and wakes the bot only when they change, with what changed. The first read is kept quietly. Public pages only."
        >
          {(id) => (
            <Input
              id={id}
              type="url"
              value={draft.url}
              maxLength={URL_CHARS}
              required
              placeholder="https://www.nseindia.com/companies-listing/corporate-filings-announcements"
              onChange={(event) => set('url', event.target.value)}
            />
          )}
        </Field>
      ) : (
        <CodeFields draft={draft} set={set} />
      )}
    </section>
  )
}

/** Asks the trader to read the code before its scheduled runs may place orders. */
export function ConfirmCodeDialog({
  code,
  open,
  onConfirm,
  onCancel,
}: {
  code: string
  open: boolean
  onConfirm: () => void
  onCancel: () => void
}) {
  return (
    <AlertDialog open={open} onOpenChange={(next) => (next ? null : onCancel())}>
      <AlertDialogContent role="alertdialog" className="sm:max-w-2xl">
        <AlertDialogHeader>
          <AlertDialogTitle>Let this code place orders?</AlertDialogTitle>
          <AlertDialogDescription>
            Its scheduled runs place orders through the same checks as every order the bot places:
            agent trading must be on and the bot allowed to place orders, the agent's order limits
            apply, Semi-Auto holds each one for your approval, and the Analyzer keeps them in the
            Sandbox. Up to {ORDER_CALLS} order calls a run, each leg of a basket counted as one, and
            none from a run that starts more than {ON_TIME_MINUTES} minutes late. Any change to the
            code turns this off until you confirm again. This code runs on this computer with
            OpenAlgo's access.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <pre className="max-h-80 overflow-auto rounded-md border bg-muted p-3 font-mono text-xs leading-relaxed whitespace-pre">
          {code}
        </pre>
        <AlertDialogFooter>
          <AlertDialogCancel>Not now</AlertDialogCancel>
          <AlertDialogAction onClick={onConfirm}>I read it: it may place orders</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}
