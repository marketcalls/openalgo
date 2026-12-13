import { commandLines, commandSize, engineLabel } from '@/lib/agent/commands'

function text(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

/** The command exactly as it would run: numbered lines, with every character that would hide
 *  or reorder text written as an escape, so no part of it can pass unseen. */
function CommandText({ command }: { command: string }) {
  const lines = commandLines(command).map((pieces, index) => ({ number: index + 1, pieces }))
  const escaped = lines.some((line) => line.pieces.some((piece) => piece.escaped))
  return (
    <>
      <p className="mb-1 text-[11px] text-muted-foreground" data-command-size>
        {commandSize(lines.length, command.length)}
      </p>
      <pre
        dir="ltr"
        className="max-h-72 overflow-auto rounded bg-muted/70 p-2 font-mono text-[12px] leading-relaxed whitespace-pre-wrap break-words text-foreground"
      >
        {lines.map((line) => (
          <span key={line.number} className="flex" data-command-line>
            {lines.length > 1 ? (
              <span className="w-7 shrink-0 select-none pr-2 text-right text-muted-foreground">
                {line.number}
              </span>
            ) : null}
            <span className="min-w-0 flex-1">
              {line.pieces.map((piece) =>
                piece.escaped ? (
                  <mark
                    key={piece.at}
                    className="rounded bg-amber-500/25 px-0.5 text-amber-900 dark:text-amber-100"
                  >
                    {piece.text}
                  </mark>
                ) : (
                  <span key={piece.at}>{piece.text}</span>
                )
              )}
            </span>
          </span>
        ))}
      </pre>
      {escaped ? (
        <p className="mt-1 text-[11px] text-amber-800 dark:text-amber-200">
          The marked codes are characters that are invisible or change how text is shown.
        </p>
      ) : null}
    </>
  )
}

/** What a command card asks: the command exactly as it would run, where, and for which bot. */
export function CommandRequest({ args }: { args: Record<string, unknown> }) {
  const command = text(args.command)
  const folder = text(args.folder)
  const bot = text(args.bot)
  const engine = engineLabel(text(args.engine))
  const savable = args.may_save === true
  const refusal = savable ? '' : text(args.save_refusal)
  const note = savable ? text(args.save_note) : ''
  return (
    <li className="rounded-md border border-amber-500/40 bg-background/60 p-2 dark:border-amber-600/40">
      {command ? (
        <CommandText command={command} />
      ) : (
        <pre className="rounded bg-muted/70 p-2 font-mono text-[12px]">
          The command did not arrive.
        </pre>
      )}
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
      {note ? <p className="mt-1.5 text-[11px] text-muted-foreground">{note}</p> : null}
    </li>
  )
}
