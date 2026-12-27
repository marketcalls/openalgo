import { useEffect, useState } from 'react'
import { contractKey } from '@/lib/positionStrategies'
import type { BookMode, Position } from '@/types/trading'
import { toast } from '@/utils/toast'
import { isOpen } from './usePositionRows'

/** The broker's book as the page last read it. */
export interface PositionBook {
  /** The mode of the positions, or the header's until they are read in it. */
  mode: BookMode
  positions: Position[]
  /** Whether the positions were read since the page opened or the mode changed. */
  read: boolean
  /** When they were last read, or when the page opened or the mode changed. In ms. */
  since: number
  /** The last refresh failed, so the positions are those of `since`. */
  failed: boolean
}

export interface Asked {
  mode: BookMode
}

/** What Close asks about: one contract, whatever its quantity is by the time of the answer. */
export interface CloseOne extends Asked {
  position: Position
  /** Whose part it was pressed on, or null for the whole position. */
  holder: string | null
}

export function whyClosed({ mode, position }: CloseOne, positions: Position[]): string | null {
  const key = contractKey(position, mode)
  return positions.some((each) => contractKey(each, mode) === key && isOpen(each.quantity))
    ? null
    : `${position.symbol} is already closed. Nothing more was sent.`
}

export const MODE_NAMES: Record<BookMode, string> = { live: 'Live', sandbox: 'Sandbox' }

/** Why the positions a question names may not be what is open now, or null when they are fresh. */
export function whyUnsure({ mode, read, since, failed }: PositionBook): string | null {
  if (failed) {
    const time = new Date(since).toLocaleTimeString('en-IN', {
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
    })
    return `The positions could not be refreshed since ${time}.`
  }
  return read ? null : `The positions in ${MODE_NAMES[mode]} are not read yet.`
}

/**
 * A question before Close. It stays open and follows the book, because Close ends whatever is open
 * by then and an exit must not wait for the fills to stop. Only another mode, or a reason that
 * `whyGone` gives, withdraws it.
 */
export function useCloseQuestion<T extends Asked>(
  book: PositionBook,
  whyGone?: (asked: T, positions: Position[]) => string | null
) {
  const [asked, setAsked] = useState<T | null>(null)
  const [open, setOpen] = useState(false)
  const [withdrawn, setWithdrawn] = useState<{ why: string } | null>(null)

  let why: string | null = null
  if (open && asked) {
    why =
      book.mode === asked.mode
        ? (whyGone?.(asked, book.positions) ?? null)
        : `OpenAlgo changed to ${MODE_NAMES[book.mode]} while you were asked about ${MODE_NAMES[asked.mode]}, so nothing was closed.`
  }
  // Set while rendering, so that no frame asks about one mode with the positions of the other.
  if (why) {
    setOpen(false)
    setWithdrawn({ why })
  }

  useEffect(() => {
    // Not showToast: its messages can be switched off, and this one says that nothing was closed.
    if (withdrawn) toast.warning(withdrawn.why)
  }, [withdrawn])

  return {
    asked,
    open,
    ask: (question: T) => {
      setAsked(question)
      setOpen(true)
    },
    dismiss: () => setOpen(false),
    /** Runs `close` once. A dialog that is fading out can still be pressed. */
    confirm: (close: (asked: T) => void) => {
      if (!open || !asked) return
      setOpen(false)
      close(asked)
    },
  }
}
