import { engineLabel } from '@/lib/agent/commands'

function text(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

/** What a command card asks: the command exactly as it would run, where, and for which bot. */
export function CommandRequest({ args }: { args: Record<string, unknown> }) {
  const command = text(args.command)
  const folder = text(args.folder)
  const bot = text(args.bot)
  const engine = engineLabel(text(args.engine))
  const refusal = args.may_save === true ? '' : text(args.save_refusal)
  return (
    <li className="rounded-md border border-amber-500/40 bg-background/60 p-2 dark:border-amber-600/40">
      <pre
        dir="ltr"
        className="max-h-48 overflow-auto rounded bg-muted/70 p-2 font-mono text-[12px] leading-relaxed whitespace-pre-wrap break-words text-foreground"
      >
        {command || 'The command did not arrive.'}
      </pre>
      <dl className="mt-1.5 grid grid-cols-[auto_1fr] gap-x-2 gap-y-0.5 text-xs">
        <dt className="text-muted-foreground">Folder</dt>
        <dd dir="ltr" className="font-mono break-all">
          {folder || 'not named'}
        </dd>
        <dt className="text-muted-foreground">Bot</dt>
        <dd className="break-words">{bot || 'not named'}</dd>
        {engine ? (
          <>
            <dt className="text-muted-foreground">Model</dt>
            <dd>{engine}</dd>
          </>
        ) : null}
      </dl>
      {refusal ? <p className="mt-1.5 text-[11px] text-muted-foreground">{refusal}</p> : null}
    </li>
  )
}
