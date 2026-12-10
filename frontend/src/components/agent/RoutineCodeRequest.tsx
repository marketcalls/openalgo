import { KIND_WORD } from '@/lib/agent/automations'

function text(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function count(value: unknown): number {
  return typeof value === 'number' && Number.isInteger(value) ? value : 0
}

function headline(kind: string, routine: number, name: string): string {
  if (routine > 0) return `Replace the code of routine #${routine}`
  const what = kind === 'check' ? 'a new check' : 'a new code routine'
  return name ? `Save ${what}: ${name}` : `Save ${what}`
}

function runsLine(when: string, event: string, routine: number): string {
  if (when) return when
  if (event) return `On an event: ${event}`
  return routine > 0 ? 'As it does now' : 'Not given'
}

/**
 * One pending `routine_code` call: the whole code as it would be saved, and
 * what it would do. Approve stays off while anything did not arrive whole.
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
  const kindWord = kind === 'check' || kind === 'code' ? KIND_WORD[kind] : kind

  return (
    <li className="rounded-md border border-amber-500/40 bg-background/60 p-2 dark:border-amber-600/40">
      <p className="text-xs font-medium text-foreground">{headline(kind, routine, name)}</p>
      <dl className="mt-1 grid grid-cols-[auto_1fr] gap-x-2 gap-y-0.5 text-xs">
        {routine > 0 ? null : (
          <>
            <dt className="text-muted-foreground">Kind</dt>
            <dd>{kindWord}</dd>
          </>
        )}
        <dt className="text-muted-foreground">Runs</dt>
        <dd className="break-words">{runsLine(text(args.when), text(args.event), routine)}</dd>
        <dt className="text-muted-foreground">Time limit</dt>
        <dd>{count(args.time_limit)} seconds</dd>
        {task ? (
          <>
            <dt className="text-muted-foreground">Task</dt>
            <dd className="break-words">{task}</dd>
          </>
        ) : null}
        <dt className="text-muted-foreground">Orders</dt>
        <dd>
          {kind === 'check' && routine === 0
            ? "A check's code places no orders."
            : 'It places no orders. Only you can turn that on, on the Automations page, after reading it; new code turns it off until you confirm again.'}
        </dd>
      </dl>
      <p className="mt-2 text-xs font-medium text-foreground">
        This code runs on this computer with OpenAlgo's access.
      </p>
      <p className="mt-2 text-[11px] text-muted-foreground">
        {missing.includes('code')
          ? 'The code did not arrive whole, so it cannot be approved:'
          : `The whole code, ${lines} ${lines === 1 ? 'line' : 'lines'}:`}
      </p>
      <pre className="mt-1 max-h-80 overflow-auto rounded-md border bg-muted p-2 font-mono text-[11px] leading-relaxed whitespace-pre">
        {code}
      </pre>
    </li>
  )
}
