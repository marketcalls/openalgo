import { useCallback, useEffect, useRef, useState } from 'react'
import { tradingApi } from '@/api/trading'
import { MANUAL, pageHolder, strategyHolder } from '@/lib/positionStrategies'
import type { BookMode, OrderStrategies } from '@/types/trading'

/** A row of the Order Book or the Trade Book, as far as its strategy is concerned. */
interface OrderRow {
  orderid: string
}

export interface Senders {
  state: 'loading' | 'ready' | 'failed'
  mode: BookMode | null
  /** False when the broker's trades do not say which order they are of. */
  matched: boolean
  /** Who sent each order, by order id, as `lib/positionStrategies` writes holders. */
  byOrder: ReadonlyMap<string, string>
}

const NOTHING_READ: Senders = { state: 'loading', mode: null, matched: true, byOrder: new Map() }

/** OpenAlgo writes down who sent an order a moment after the broker has taken it. */
const ASK_AGAIN_AFTER = 2000

// Some brokers number their orders and send the number itself.
const idOf = ({ orderid }: OrderRow) => String(orderid ?? '')

/** Who sent the order of a row, or null while that is not known. */
export function senderOf(row: OrderRow, { state, matched, byOrder }: Senders): string | null {
  const id = idOf(row)
  if (id === '' && state === 'ready' && matched) return MANUAL
  return byOrder.get(id) ?? null
}

async function answerFor(
  mode: BookMode,
  orderids: string[],
  trades: boolean
): Promise<OrderStrategies | null> {
  try {
    const answer = await tradingApi.getOrderStrategies(mode, orderids, trades)
    const readable =
      answer.status === 'success' && answer.mode === mode && Array.isArray(answer.orders)
    return readable ? answer : null
  } catch {
    // The page says in words that the strategies could not be read, and the orders stay.
    return null
  }
}

/**
 * Which strategy sent each order, read beside the book and never in its way.
 *
 * `read` takes the rows just shown and the mode their answer carried. What is known about that mode
 * stays on screen until the new answer comes; what is known about the other mode goes at once. Only
 * the latest request may answer.
 *
 * An order that appears while the page is open and has no strategy is asked for once more before it
 * is called Manual, because it may be on screen before OpenAlgo has written down who sent it.
 */
export function useOrderStrategies(book: 'orders' | 'trades') {
  const [senders, setSenders] = useState<Senders>(NOTHING_READ)
  const latest = useRef<{ mode: BookMode; rows: OrderRow[] } | null>(null)
  const answered = useRef<{ mode: BookMode; ids: Set<string> } | null>(null)
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)

  const read = useCallback(
    async (mode: BookMode, rows: OrderRow[]) => {
      const request = { mode, rows }
      latest.current = request
      setSenders((shown) => (shown.mode === mode ? shown : { ...NOTHING_READ, mode }))

      const ids = [...new Set(rows.map(idOf).filter(Boolean))]
      const answer = await answerFor(mode, ids, book === 'trades')
      if (latest.current !== request) return
      if (!answer) {
        setSenders((shown) => ({ ...shown, state: 'failed' }))
        return
      }

      const byOrder = new Map(
        answer.orders.map(({ orderid, name, manual }) => [
          orderid,
          manual ? pageHolder(name) : strategyHolder(name),
        ])
      )
      const before = answered.current?.mode === mode ? answered.current.ids : null
      let asksAgain = false
      for (const id of answer.matched ? ids : []) {
        if (byOrder.has(id)) continue
        const isNew = !before?.has(id)
        asksAgain ||= isNew
        if (!isNew || !before) byOrder.set(id, MANUAL)
      }
      answered.current = { mode, ids: new Set(ids) }
      setSenders({ state: 'ready', mode, matched: answer.matched, byOrder })
      if (asksAgain) {
        clearTimeout(timer.current)
        timer.current = setTimeout(() => {
          if (latest.current) read(latest.current.mode, latest.current.rows)
        }, ASK_AGAIN_AFTER)
      }
    },
    [book]
  )

  useEffect(
    () => () => {
      latest.current = null
      clearTimeout(timer.current)
    },
    []
  )

  return { senders, read }
}
