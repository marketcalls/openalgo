import { type ComponentProps, useLayoutEffect, useRef } from 'react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { type HeaderDraft, MAX_HEADERS, newHeader } from './mcpHeaders'
import { gapSentence, type PasteGap } from './mcpPaste'

/**
 * A password input that never writes its value into the DOM as an attribute.
 * A controlled input mirrors its value into the `value` attribute, so this one
 * is uncontrolled and only fills the property once, on mount.
 */
/** A password field the page never renders a value into: what is typed goes to `onValue` only. */
export function SecretInput({
  initial,
  onValue,
  ...props
}: { initial: string; onValue: (value: string) => void } & Omit<
  ComponentProps<'input'>,
  'type' | 'value' | 'defaultValue' | 'onChange' | 'ref'
>) {
  const ref = useRef<HTMLInputElement>(null)
  const initialRef = useRef(initial)
  useLayoutEffect(() => {
    if (ref.current && initialRef.current) ref.current.value = initialRef.current
  }, [])
  return (
    <Input
      {...props}
      ref={ref}
      type="password"
      autoComplete="new-password"
      spellCheck={false}
      onChange={(event) => onValue(event.target.value)}
    />
  )
}

function aroundSentence(gap: PasteGap): string | null {
  const before = gap.before.trim()
  const after = gap.after.trim()
  if (before && after)
    return `It is sent with ${before} before what you type and ${after} after it.`
  if (before) return `It is sent as ${before} followed by what you type.`
  if (after) return `It is sent as what you type followed by ${after}.`
  return null
}

function RowHint({ row }: { row: HeaderDraft }) {
  const lines: string[] = []
  if (row.gap && !row.value.trim()) lines.push(gapSentence(row.gap))
  const around = row.gap ? aroundSentence(row.gap) : null
  if (around) lines.push(around)
  if (row.label && !row.saved) lines.push(`Enter your ${row.label}.`)
  if (row.help) lines.push(row.help)
  if (lines.length === 0) return null
  return <p className="text-xs text-muted-foreground">{lines.join(' ')}</p>
}

/** Header rows: a saved value shows as saved with its fingerprint, never its text. */
export function McpHeaderRows({
  rows,
  onChange,
  disabled = false,
}: {
  rows: HeaderDraft[]
  onChange: (rows: HeaderDraft[]) => void
  disabled?: boolean
}) {
  const update = (id: number, patch: Partial<HeaderDraft>) =>
    onChange(rows.map((row) => (row.id === id ? { ...row, ...patch } : row)))
  const remove = (id: number) => onChange(rows.filter((row) => row.id !== id))

  return (
    <div className="space-y-3">
      {rows.map((row) => {
        const name = row.name.trim()
        return (
          <div key={row.id} className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              {row.saved ? (
                <span className="min-w-0 flex-1 font-mono text-xs break-all sm:max-w-[40%]">
                  {name}
                </span>
              ) : (
                <Input
                  aria-label="Header name"
                  placeholder="X-Api-Key"
                  value={row.name}
                  spellCheck={false}
                  autoComplete="off"
                  disabled={disabled}
                  onChange={(event) => update(row.id, { name: event.target.value })}
                  className="min-w-0 flex-1 font-mono text-xs sm:max-w-[40%]"
                />
              )}
              <SecretInput
                initial={row.value}
                aria-label={
                  row.saved ? `New value for ${name}` : `Value for ${name || 'this header'}`
                }
                placeholder={row.saved ? 'Leave blank to keep the saved value' : 'Value'}
                disabled={disabled}
                onValue={(value) => update(row.id, { value })}
                className="min-w-0 flex-1 font-mono text-xs"
              />
              <Button
                type="button"
                size="sm"
                variant="ghost"
                disabled={disabled}
                onClick={() => remove(row.id)}
                aria-label={`Remove ${name || 'this header'}`}
              >
                Remove
              </Button>
            </div>
            {row.saved ? (
              <p className="text-xs text-muted-foreground">
                Value saved
                {row.fingerprint ? (
                  <>
                    {' '}
                    (<span className="font-mono">{row.fingerprint}</span>)
                  </>
                ) : null}
                . OpenAlgo never shows it again.
              </p>
            ) : null}
            <RowHint row={row} />
          </div>
        )
      })}
      <Button
        type="button"
        size="sm"
        variant="outline"
        disabled={disabled || rows.length >= MAX_HEADERS}
        onClick={() => onChange([...rows, newHeader()])}
      >
        Add header
      </Button>
    </div>
  )
}
