import { type ClipboardEvent, Fragment, useState } from 'react'
import { cn } from '@/lib/utils'

interface CodeBoxesProps {
  id: string
  /** The id of the element that names the code, such as its label. */
  labelledBy: string
  /** How many characters the code has: one box each. */
  length: number
  value: string
  /** Called with what the boxes hold after a key, a paste or an autofill. */
  onChange: (value: string) => void
  /** The characters of a raw entry the boxes keep, at most `length` of them. */
  keep: (raw: string) => string
  /** Boxes in a group; a dash stands between groups. */
  groupSize?: number
  inputMode?: 'numeric' | 'text'
  autoComplete?: string
  required?: boolean
}

/**
 * A code typed into one box a character, as a one-time code is.
 *
 * One real input lies over the boxes, so typing, deleting, pasting, a phone's
 * autofill and a screen reader all work as on any text field; the boxes only
 * show what it holds. The dash between groups is drawn, never typed: one typed
 * or pasted is dropped. A pasted whole code replaces what the boxes held, since
 * the caret is invisible and a browser would add the paste after it.
 */
export function CodeBoxes({
  id,
  labelledBy,
  length,
  value,
  onChange,
  keep,
  groupSize,
  inputMode = 'text',
  autoComplete = 'off',
  required,
}: CodeBoxesProps) {
  const [focused, setFocused] = useState(false)
  const active = focused ? Math.min(value.length, length - 1) : -1
  const positions = Array.from({ length }, (_, position) => position)

  const pasteWholeCode = (event: ClipboardEvent<HTMLInputElement>) => {
    const pasted = keep(event.clipboardData.getData('text'))
    if (pasted.length < length) return
    event.preventDefault()
    onChange(pasted)
  }

  return (
    <div className="relative w-full">
      <div className="flex items-center justify-center gap-1 sm:gap-2" aria-hidden="true">
        {positions.map((position) => (
          <Fragment key={position}>
            {groupSize && position > 0 && position % groupSize === 0 ? (
              <span className="shrink-0 text-muted-foreground">-</span>
            ) : null}
            <div
              data-slot="code-box"
              className={cn(
                'flex h-11 min-w-0 max-w-10 flex-1 items-center justify-center rounded-md border border-input bg-transparent font-mono text-lg font-semibold shadow-xs transition-[color,box-shadow] dark:bg-input/30 sm:h-12 sm:text-xl',
                position === active && 'border-ring ring-[3px] ring-ring/50'
              )}
            >
              {value[position] ?? ''}
            </div>
          </Fragment>
        ))}
      </div>
      <input
        id={id}
        aria-labelledby={labelledBy}
        value={value}
        onChange={(event) => onChange(keep(event.target.value))}
        onPaste={pasteWholeCode}
        onFocus={() => setFocused(true)}
        onBlur={() => setFocused(false)}
        inputMode={inputMode}
        autoComplete={autoComplete}
        autoCapitalize="characters"
        autoCorrect="off"
        spellCheck={false}
        required={required}
        className="absolute inset-0 h-full w-full cursor-text bg-transparent text-transparent caret-transparent outline-none selection:bg-transparent"
      />
    </div>
  )
}
