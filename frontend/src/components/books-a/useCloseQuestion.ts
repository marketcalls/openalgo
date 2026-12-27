import { useEffect, useState } from 'react'
import { type ContractSplit, contractKey, contractQuantities } from '@/lib/positionStrategies'
import type { BookMode, Position } from '@/types/trading'
import { toast } from '@/utils/toast'

/** The broker's book as the page last read it. */
export interface PositionBook {
  /** Null after a switch of mode, until the positions of the new one are read. */
  mode: BookMode | null
  positions: Position[]
  /** The last refresh failed, so neither the mode nor the quantities are certain any more. */
  failed: boolean
}

interface Asked {
  mode: BookMode
}

/** What Close asks about: one contract, as it was when it was pressed. */
export interface CloseOne extends Asked {
  position: Position
  /** The whole quantity of the contract at the broker. */
  quantity: number
  /** Null when the holders were not known yet. */
  split: ContractSplit | null
  /** Whose part it was pressed on, or null for the whole position. */
  holder: string | null
}

/** What Close All asks about: every open position, as it was when it was pressed. */
export interface CloseAll extends Asked {
  positions: Position[]
  /** How many of them the filters hide, in whole or in part. */
  hidden: number
}

const quantityOf = ({ mode, position }: Omit<CloseOne, 'quantity'>, positions: Position[]) =>
  contractQuantities(positions, mode).get(contractKey(position, mode)) ?? 0

export const askClose = (question: Omit<CloseOne, 'quantity'>, book: PositionBook): CloseOne => ({
  ...question,
  quantity: quantityOf(question, book.positions),
})

export function whyOneChanged(asked: CloseOne, positions: Position[]): string | null {
  const now = quantityOf(asked, positions)
  const { symbol } = asked.position
  if (now === asked.quantity) return null
  if (now === 0) return `${symbol} is already closed. Nothing more was sent.`
  return `${symbol} changed from ${asked.quantity} to ${now}, so nothing was closed. Press Close again to close it as it is now.`
}

export function whyAllChanged(asked: CloseAll, positions: Position[]): string | null {
  const before = contractQuantities(asked.positions, asked.mode)
  const now = contractQuantities(positions, asked.mode)
  const same = [...new Set([...before.keys(), ...now.keys()])].every(
    (key) => (before.get(key) ?? 0) === (now.get(key) ?? 0)
  )
  return same
    ? null
    : 'Your positions changed, so nothing was closed. Press Close All again to see them as they are now.'
}

function whyWithdrawn<T extends Asked>(
  asked: T,
  book: PositionBook,
  whyChanged: (asked: T, positions: Position[]) => string | null
): string | null {
  if (book.failed) return 'The positions could not be refreshed, so nothing was closed.'
  if (book.mode !== asked.mode) {
    const change = book.mode ? `changed to ${MODE_NAMES[book.mode]}` : 'changed mode'
    return `OpenAlgo ${change} while you were asked about ${MODE_NAMES[asked.mode]}, so nothing was closed.`
  }
  return whyChanged(asked, book.positions)
}

export const MODE_NAMES: Record<BookMode, string> = { live: 'Live', sandbox: 'Sandbox' }

/**
 * A question before Close. The server closes whatever is open in the mode it is in when the answer
 * reaches it, so the question keeps the words it was asked with, and is withdrawn with the reason
 * once the mode or a quantity in it is another.
 */
export function useCloseQuestion<T extends Asked>(
  book: PositionBook,
  whyChanged: (asked: T, positions: Position[]) => string | null
) {
  const [asked, setAsked] = useState<T | null>(null)
  const [open, setOpen] = useState(false)
  const [withdrawn, setWithdrawn] = useState<{ why: string } | null>(null)

  // Set while rendering, so that no frame shows a question the book has moved away from.
  const why = open && asked ? whyWithdrawn(asked, book, whyChanged) : null
  if (why) {
    setOpen(false)
    setWithdrawn({ why })
  }

  useEffect(() => {
    // Not showToast: its messages can be switched off, and this one says that nothing was closed.
    if (withdrawn) toast.warning(withdrawn.why)
  }, [withdrawn])

  return {
    /** The question, kept while its dialog fades out. */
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
