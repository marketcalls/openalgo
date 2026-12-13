import { KIND_WORD } from '@/lib/agent/automations'

function text(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function count(value: unknown): number {
  return typeof value === 'number' && Number.isInteger(value) ? value : 0
}

function kindWord(kind: string): string {
  return kind === 'ai' || kind === 'check' || kind === 'code' ? KIND_WORD[kind] : kind
}

function headline(kind: string, routine: number, name: string): string {
  if (routine > 0) {
    return name
      ? `Replace the code of routine #${routine}: ${name}`
      : `Replace the code of routine #${routine}`
  }
  const what = kind === 'check' ? 'a new check' : 'a new code routine'
  return name ? `Save ${what}: ${name}` : `Save ${what}`
}

/** What saving leaves Places orders at: the server's words, or what new code always does. */
function ordersLine(orders: string, kind: string, routine: number): string {
  if (orders) return orders
  return kind === 'check' && routine === 0
    ? "A check's code places no orders."
    : 'It places no orders. Only you can turn that on, on the Automations page, after reading it; new code turns it off until you confirm again.'
}

function runsLine(when: string, event: string): string {
  if (when) return when
  if (event) return `On an event: ${event}`
  return 'Not given'
}

/**
 * One pending `routine_code` call: the whole code as it would be saved, and
 * what it would do. New code for a routine shows that routine as stored, which
 * is what the code runs with. Long lines wrap, so nothing hides past the edge.
 * Approve stays off while anything did not arrive whole.
 */
export function RoutineCodeRequest({
  args,
  missing,
}: {
  args: Record<string, unknown>
  missing: readonly string[]
}) {
  const code = text(args.code)
  const routine = count(args.routine)
  const kind = text(args.kind) || 'code'
  const name = text(args.name)
  const task = text(args.task)
  const lines = code ? code.replace(/\n$/, '').split('\n').length : 0

  return (
    <li className="rounded-md border border-amber-500/40 bg-background/60 p-2 dark:border-amber-600/40">
      <p className="text-xs font-medium text-foreground">{headline(kind, routine, name)}</p>
      {routine > 0 && missing.includes('routine') ? (
        <p className="mt-1 text-xs text-amber-900 dark:text-amber-200">
          No routine #{routine} of yours, so its code cannot be replaced from here.
        </p>
      ) : null}
      <dl className="mt-1 grid grid-cols-[auto_minmax(0,1fr)] gap-x-2 gap-y-0.5 text-xs">
        <dt className="text-muted-foreground">Kind</dt>
        <dd>{kindWord(kind)}</dd>
        <dt className="text-muted-foreground">Runs</dt>
        <dd className="break-words">{runsLine(text(args.when), text(args.event))}</dd>
        <dt className="text-muted-foreground">Time limit</dt>
        <dd>{count(args.time_limit)} seconds</dd>
        {task ? (
          <>
            <dt className="text-muted-foreground">Task</dt>
            <dd className="break-words">{task}</dd>
          </>
        ) : null}
        <dt className="text-muted-foreground">Orders</dt>
        <dd>{ordersLine(text(args.orders), kind, routine)}</dd>
      </dl>
      <p className="mt-2 text-xs font-medium text-foreground">
        This code runs on this computer with OpenAlgo's access.
      </p>
      <p className="mt-2 text-[11px] text-muted-foreground">
        {missing.includes('code')
          ? 'The code did not arrive whole, so it cannot be approved:'
          : `The whole code, ${lines} ${lines === 1 ? 'line' : 'lines'}:`}
      </p>
      <pre className="mt-1 max-h-80 overflow-auto rounded-md border bg-muted p-2 font-mono text-[11px] leading-relaxed whitespace-pre-wrap wrap-anywhere">
        {code}
      </pre>
    </li>
  )
}

/**
 * One pending `routine_resume` call: the routine as stored, how many AI runs a
 * day it may start, and that it places orders without asking once it runs again.
 */
export function RoutineResumeRequest({
  args,
  missing,
}: {
  args: Record<string, unknown>
  missing: readonly string[]
}) {
  const routine = count(args.routine)
  const name = text(args.name)
  const task = text(args.task)
  const aiRuns = count(args.ai_runs_per_day)
  const unread = missing.includes('routine')

  return (
    <li className="rounded-md border border-amber-500/40 bg-background/60 p-2 dark:border-amber-600/40">
      <p className="text-xs font-medium text-foreground">
        {name ? `Resume routine #${routine}: ${name}` : `Resume routine #${routine}`}
      </p>
      {unread ? (
        <p className="mt-1 text-xs text-amber-900 dark:text-amber-200">
          No routine #{routine} of yours, so it cannot be resumed from here.
        </p>
      ) : (
        <dl className="mt-1 grid grid-cols-[auto_minmax(0,1fr)] gap-x-2 gap-y-0.5 text-xs">
          <dt className="text-muted-foreground">Kind</dt>
          <dd>{kindWord(text(args.kind))}</dd>
          <dt className="text-muted-foreground">Runs</dt>
          <dd className="break-words">{text(args.when)}</dd>
          {task ? (
            <>
              <dt className="text-muted-foreground">Task</dt>
              <dd className="break-words">{task}</dd>
            </>
          ) : null}
          {aiRuns > 0 ? (
            <>
              <dt className="text-muted-foreground">AI runs</dt>
              <dd>At most {aiRuns} a day</dd>
            </>
          ) : null}
          <dt className="text-muted-foreground">Orders</dt>
          <dd className="font-medium text-foreground">{text(args.orders)}</dd>
        </dl>
      )}
    </li>
  )
}

/**
 * One pending `routine_delete` call: the routine as stored and whose bot it is,
 * since deleting it cannot be undone and takes its run history with it.
 */
export function RoutineDeleteRequest({
  args,
  missing,
}: {
  args: Record<string, unknown>
  missing: readonly string[]
}) {
  const routine = count(args.routine)
  const name = text(args.name)
  const bot = text(args.bot)
  const task = text(args.task)
  const unread = missing.includes('routine')

  return (
    <li className="rounded-md border border-amber-500/40 bg-background/60 p-2 dark:border-amber-600/40">
      <p className="text-xs font-medium text-foreground">
        {name ? `Delete routine #${routine}: ${name}` : `Delete routine #${routine}`}
      </p>
      {unread ? (
        <p className="mt-1 text-xs text-amber-900 dark:text-amber-200">
          No routine #{routine} of yours, so it cannot be deleted from here.
        </p>
      ) : (
        <>
          <dl className="mt-1 grid grid-cols-[auto_1fr] gap-x-2 gap-y-0.5 text-xs">
            {bot ? (
              <>
                <dt className="text-muted-foreground">Bot</dt>
                <dd className="break-words">{bot}</dd>
              </>
            ) : null}
            <dt className="text-muted-foreground">Kind</dt>
            <dd>{kindWord(text(args.kind))}</dd>
            <dt className="text-muted-foreground">Runs</dt>
            <dd className="break-words">{text(args.when)}</dd>
            {task ? (
              <>
                <dt className="text-muted-foreground">Task</dt>
                <dd className="break-words">{task}</dd>
              </>
            ) : null}
          </dl>
          <p className="mt-1 text-xs font-medium text-foreground">
            It stops running, and its run history goes with it.
          </p>
        </>
      )}
    </li>
  )
}
