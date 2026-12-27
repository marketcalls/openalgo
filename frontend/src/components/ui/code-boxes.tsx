import { type ClipboardEvent, Fragment, type SyntheticEvent, useState } from 'react'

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
 * or pasted is dropped.
 *
 * The input's caret is hidden, so it stays after the last character, in the
 * highlighted box: a key fills that box and Backspace empties the one before.
 * Only a selection of the whole code is kept, and the first box is highlighted
 * then, as typing replaces it all. A pasted whole code replaces what the boxes
 * held instead of adding to it.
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
  const [wholeSelected, setWholeSelected] = useState(false)
  const active = !focused ? -1 : wholeSelected ? 0 : Math.min(value.length, length - 1)
  const positions = Array.from({ length }, (_, position) => position)

  const pasteWholeCode = (event: ClipboardEvent<HTMLInputElement>) => {
    const pasted = keep(event.clipboardData.getData('text'))
    if (pasted.length < length) return
    event.preventDefault()
    onChange(pasted)
  }

  const holdCaretAtEnd = (event: SyntheticEvent<HTMLInputElement>) => {
    const input = event.currentTarget
    const end = input.value.length
    const whole = end > 0 && input.selectionStart === 0 && input.selectionEnd === end
    setWholeSelected(whole)
    if (!whole && (input.selectionStart !== end || input.selectionEnd !== end)) {
      input.setSelectionRange(end, end)
    }
  }

  return (
    <div className="relative w-full">
      <div className="flex items-center justify-start gap-1 sm:gap-2" aria-hidden="true">
        {positions.map((position) => (
          <Fragment key={position}>
            {groupSize && position > 0 && position % groupSize === 0 ? (
              <span className="w-3 shrink-0 text-center font-mono text-lg text-text-3">-</span>
            ) : null}
            <div
              data-slot="code-box"
              data-active={position === active}
              className="flex h-11 min-w-0 max-w-11 flex-1 items-center justify-center rounded-md border border-edge bg-raised font-mono text-lg font-medium text-foreground transition-colors data-[active=true]:border-brand data-[active=true]:outline-2 data-[active=true]:outline-offset-2 data-[active=true]:outline-brand sm:h-12"
            >
              {value[position] ?? ''}
              {/* The input's own caret is hidden, so the empty box that takes the next key draws one. */}
              {position === active && value[position] === undefined ? (
                <span className="h-5 w-px bg-foreground" />
              ) : null}
            </div>
          </Fragment>
        ))}
      </div>
      <input
        id={id}
        aria-labelledby={labelledBy}
        value={value}
        onChange={(event) => {
          setWholeSelected(false)
          onChange(keep(event.target.value))
        }}
        onPaste={pasteWholeCode}
        onSelect={holdCaretAtEnd}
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
