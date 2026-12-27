import { useId, useState } from 'react'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'

/** Lines a long document shows before "Show all". */
const COLLAPSED_LINES = 12

function text(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function sentences(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === 'string')
    : []
}

function headline(tool: string, args: Record<string, unknown>): string {
  const filename = text(args.filename)
  if (tool === 'save_python_strategy') {
    return filename ? `Save the Python strategy ${filename}` : 'Save a Python strategy'
  }
  if (tool === 'save_openscript') {
    const verb = args.replace === true ? 'Replace' : 'Save'
    return filename ? `${verb} the OpenScript study ${filename}` : `${verb} an OpenScript study`
  }
  const name = text(args.name)
  return name ? `Save the flow: ${name}` : 'Save a flow'
}

function afterSaving(tool: string, replace: boolean): string {
  if (tool === 'save_python_strategy') {
    return 'Saved to strategies/scripts with the date and time added to its name. Nothing starts it: you start it from the Python strategies page.'
  }
  if (tool === 'save_openscript') {
    const kept = replace
      ? ' It replaces the script of that name, whose source is kept as a .bak file.'
      : ''
    return `Saved as source only: nothing compiles or runs it. You open it in the OpenScript editor on /trading.${kept}`
  }
  return 'Imported inactive: it does not run until you activate it in /flow.'
}

/** The whole document a save writes, folded to its first lines until the trader opens it. */
function WholeText({ value, what }: { value: string; what: string }) {
  const id = useId()
  const [open, setOpen] = useState(false)
  const lines = value.replace(/\n$/, '').split('\n').length
  const long = lines > COLLAPSED_LINES

  return (
    <>
      <p className="mt-2 text-[11px] text-muted-foreground">
        {`The whole ${what}, ${lines} ${lines === 1 ? 'line' : 'lines'}:`}
      </p>
      <pre
        id={id}
        className={cn(
          'mt-1 rounded-md border bg-muted p-2 font-mono text-[11px] leading-relaxed whitespace-pre-wrap wrap-anywhere',
          long && !open ? 'max-h-48 overflow-hidden' : 'max-h-[70vh] overflow-auto'
        )}
      >
        {value}
      </pre>
      {long ? (
        <Button
          type="button"
          variant="link"
          size="sm"
          className="h-auto px-0 text-xs"
          aria-controls={id}
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          {open ? 'Show fewer lines' : `Show all ${lines} lines`}
        </Button>
      ) : null}
    </>
  )
}

/**
 * One pending save: everything it writes, whole, as the server drew the card.
 * What the card could not show is named in the server's own sentences, and the
 * call lists it as missing, which keeps Approve off.
 */
export function SaveRequest({
  tool,
  args,
  missing,
}: {
  tool: string
  args: Record<string, unknown>
  missing: readonly string[]
}) {
  const flow = tool === 'save_flow'
  const field = flow ? 'workflow' : 'source'
  const body = text(args[field])
  const description = text(args.description)
  const hidden = sentences(args.hidden)

  return (
    <li className="rounded-md border border-amber-500/40 bg-background/60 p-2 dark:border-amber-600/40">
      <p className="text-xs font-medium text-foreground">{headline(tool, args)}</p>
      {description ? <p className="mt-1 text-xs break-words">{description}</p> : null}
      <p className="mt-1 text-xs text-muted-foreground">
        {afterSaving(tool, args.replace === true)}
      </p>
      {hidden.map((sentence) => (
        <p key={sentence} className="mt-1 text-xs text-amber-900 dark:text-amber-200">
          {sentence}
        </p>
      ))}
      {body ? <WholeText value={body} what={flow ? 'workflow' : 'source'} /> : null}
      {missing.length > 0 && hidden.length === 0 ? (
        <p className="mt-1 text-xs text-amber-900 dark:text-amber-200">
          Part of it did not arrive whole, so it cannot be approved.
        </p>
      ) : null}
    </li>
  )
}
