/**
 * Quick entry on a chart: type a letter for the symbol search, a digit for the
 * interval box. See `lib/trading/quickEntry.ts` for which keys count.
 */
import { useEffect, useId, useInsertionEffect, useRef, useState } from 'react'
import {
  parseQuickInterval,
  type QuickEntryKind,
  quickEntryKind,
  SEARCH_INPUT_ATTR,
} from '@/lib/trading/quickEntry'

interface QuickEntryOptions {
  /** Whether this chart owns typed keys right now: selected, built and with nothing open. */
  enabled: boolean
  onStart(kind: QuickEntryKind, text: string): void
}

/**
 * Listen for a key that starts quick entry on this chart.
 *
 * Bubble phase on the window, so anything nearer the key that claims it first
 * (a dialog, a field, the chart's own shortcuts) has already said so by
 * calling `preventDefault`, which `quickEntryKind` honours.
 */
export function useQuickEntry({ enabled, onStart }: QuickEntryOptions): void {
  const start = useRef(onStart)
  // Updated after each commit, ahead of every effect, rather than during render,
  // which React may throw away before it reaches the screen.
  useInsertionEffect(() => {
    start.current = onStart
  })
  useEffect(() => {
    if (!enabled) return
    const onKey = (e: KeyboardEvent) => {
      const kind = quickEntryKind(e)
      if (!kind) return
      e.preventDefault()
      start.current(kind, e.key)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [enabled])
}

/**
 * Keep keys typed while the symbol search is still opening.
 *
 * The search is fetched on demand and its box takes focus a moment after it
 * appears. A trader typing RELIANCE straight off the chart would otherwise lose
 * every letter between the R and the box being ready. While `active`, those
 * keys are added to the seed instead, and the box picks the seed up as its
 * starting text. The moment the box has focus, keys go to it as normal and
 * `onSettled` says the seed is final, so nothing typed later can replace what
 * is in the box.
 */
export function useSeedBuffer(
  active: boolean,
  onType: (update: (seed: string) => string) => void,
  onSettled: () => void
) {
  const type = useRef(onType)
  const settled = useRef(onSettled)
  useInsertionEffect(() => {
    type.current = onType
    settled.current = onSettled
  })
  useEffect(() => {
    if (!active) return
    const onKey = (e: KeyboardEvent) => {
      const focused = document.activeElement
      if (focused?.hasAttribute?.(SEARCH_INPUT_ATTR)) {
        settled.current()
        return
      }
      if (e.ctrlKey || e.metaKey || e.altKey || e.isComposing) return
      if (e.key === 'Backspace') {
        e.preventDefault()
        type.current((seed) => seed.slice(0, -1))
      } else if (e.key.length === 1) {
        e.preventDefault()
        type.current((seed) => seed + e.key)
      }
    }
    const onFocus = (e: FocusEvent) => {
      if ((e.target as Element | null)?.hasAttribute?.(SEARCH_INPUT_ATTR)) settled.current()
    }
    window.addEventListener('keydown', onKey, { capture: true })
    document.addEventListener('focusin', onFocus)
    return () => {
      window.removeEventListener('keydown', onKey, { capture: true })
      document.removeEventListener('focusin', onFocus)
    }
  }, [active])
}

interface IntervalBoxProps {
  /** What the trader typed to open it. */
  initial: string
  /** The broker's intervals, the only ones accepted. */
  available: readonly string[]
  canSelectInterval?: (code: string) => boolean
  onApply(code: string): void
  onClose(): void
}

/**
 * The interval box a digit opens. Enter applies, Escape or a click away closes.
 *
 * Drawn over the chart, never beside it, so it costs the plot nothing: it is
 * there for the two seconds it takes to type `15` and press Enter.
 */
export function QuickIntervalBox({
  initial,
  available,
  canSelectInterval,
  onApply,
  onClose,
}: IntervalBoxProps) {
  const id = useId()
  const [text, setText] = useState(initial)
  const [error, setError] = useState('')
  const input = useRef<HTMLInputElement>(null)
  useEffect(() => {
    const node = input.current
    if (!node) return
    node.focus()
    node.setSelectionRange(node.value.length, node.value.length)
  }, [])
  return (
    <div
      role="dialog"
      aria-label="Change interval"
      className="pointer-events-auto absolute left-1/2 top-1/3 z-40 w-60 max-w-[calc(100%-24px)] -translate-x-1/2 rounded-lg border border-line bg-overlay p-3 text-foreground shadow-overlay"
    >
      <label htmlFor={id} className="mb-2 block text-xs font-medium text-text-2">
        Interval
      </label>
      <input
        ref={input}
        id={id}
        value={text}
        autoComplete="off"
        spellCheck={false}
        aria-invalid={error ? true : undefined}
        aria-describedby={`${id}-hint`}
        onChange={(e) => {
          setText(e.target.value)
          setError('')
        }}
        onBlur={onClose}
        onKeyDown={(e) => {
          if (e.key === 'Escape') {
            e.preventDefault()
            e.stopPropagation()
            onClose()
            return
          }
          if (e.key !== 'Enter' || e.nativeEvent.isComposing) return
          e.preventDefault()
          const result = parseQuickInterval(text, available, canSelectInterval)
          if (result.code === undefined) setError(result.error)
          else onApply(result.code)
        }}
        // An interval code is data, so the mono; the accent edge and the 2px
        // ring outside it say where the keys go, as the app's fields do, and a
        // refused code turns the edge to the loss tone.
        className="h-8 w-full rounded-md border border-edge bg-raised px-[9px] font-mono text-sm text-foreground outline-none focus:border-brand focus-visible:outline-solid focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring aria-invalid:border-loss"
      />
      <p
        id={`${id}-hint`}
        role={error ? 'alert' : undefined}
        className={error ? 'mt-2 text-xs text-loss' : 'mt-2 text-xs text-text-3'}
      >
        {error || 'Enter to apply: 5 is 5 minutes, or type 1h, D, W'}
      </p>
    </div>
  )
}
