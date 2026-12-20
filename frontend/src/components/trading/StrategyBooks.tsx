/**
 * What one strategy has done: its orders, its fills, the contracts it holds.
 *
 * **The columns are chosen, not discovered.** A broker's book carries whatever
 * fields that broker puts on it, and rendering all of them in a 400px panel
 * gives a table nobody can read. So each book names the few a trader scans for,
 * and a row missing one shows a dash rather than being dropped: a row that is
 * there is a real order, and hiding it because a column is absent would be
 * answering "this strategy did nothing" on a strategy that traded.
 *
 * **A failing book says so in place.** The service refuses for reasons a trader
 * can act on, and each tab carries its own refusal rather than the panel
 * failing as a whole, because one unreadable book must not hide the two that
 * would have answered.
 *
 * **Positions carry their caveat on screen.** A position row is per contract
 * and holds no strategy, so it is narrowed to the contracts this strategy
 * traded and may include size somebody else opened. A trader reading a number
 * and acting on it has to be told that, not have it left in a docstring.
 */

import { useCallback, useEffect, useRef, useState } from 'react'
import {
  type StrategyBook,
  strategyOrderbook,
  strategyPositions,
  strategyTradebook,
} from '@/api/openscriptRunner'
import { useOrderEventRefresh } from '@/hooks/useOrderEventRefresh'
import { cn } from '@/lib/utils'
import { MICRO, NOTE, panelButton, segment } from './panels/panelStyles'

type Tab = 'orders' | 'trades' | 'positions'

interface Column {
  /** The keys to try, in order. Brokers spell the same fact differently. */
  keys: string[]
  label: string
  align?: 'right'
  /** Colour by sign, for a money column. */
  signed?: boolean
}

const COLUMNS: Record<Tab, Column[]> = {
  orders: [
    { keys: ['symbol', 'tradingsymbol'], label: 'Symbol' },
    { keys: ['action', 'transaction_type', 'side'], label: 'Side' },
    { keys: ['quantity', 'qty'], label: 'Qty', align: 'right' },
    { keys: ['price', 'average_price', 'avgprice'], label: 'Price', align: 'right' },
    { keys: ['order_status', 'status'], label: 'Status' },
  ],
  trades: [
    { keys: ['symbol', 'tradingsymbol'], label: 'Symbol' },
    { keys: ['action', 'transaction_type', 'side'], label: 'Side' },
    { keys: ['quantity', 'qty', 'fillsize'], label: 'Qty', align: 'right' },
    { keys: ['average_price', 'price', 'fillprice'], label: 'Price', align: 'right' },
    { keys: ['timestamp', 'fill_timestamp', 'trade_time'], label: 'At' },
  ],
  positions: [
    { keys: ['symbol', 'tradingsymbol'], label: 'Symbol' },
    { keys: ['quantity', 'netqty', 'net_quantity'], label: 'Net', align: 'right', signed: true },
    { keys: ['average_price', 'avgprice', 'buy_price'], label: 'Avg', align: 'right' },
    { keys: ['pnl', 'unrealised', 'unrealized_pnl'], label: 'P&L', align: 'right', signed: true },
  ],
}

const LABEL: Record<Tab, string> = { orders: 'Orders', trades: 'Trades', positions: 'Positions' }

const READ: Record<Tab, (deployment: string, signal?: AbortSignal) => Promise<StrategyBook>> = {
  orders: strategyOrderbook,
  trades: strategyTradebook,
  positions: strategyPositions,
}

/** The first key a row actually carries, or nothing. */
function cellOf(row: Record<string, unknown>, column: Column): unknown {
  for (const key of column.keys) {
    const held = row[key]
    if (held !== undefined && held !== null && held !== '') return held
  }
  return null
}

function shown(value: unknown): string {
  if (value === null) return '--'
  if (typeof value === 'number') {
    return Number.isInteger(value) ? String(value) : value.toFixed(2)
  }
  const text = String(value)
  // A timestamp is the longest thing a broker puts in a cell and the part that
  // matters in a panel this wide is the time, not the date.
  return text.length > 19 && text.includes(' ') ? text.split(' ').slice(-1)[0] : text
}

function sign(value: unknown): number {
  const n = Number(value)
  return Number.isFinite(n) ? Math.sign(n) : 0
}

interface Props {
  /**
   * The deployment whose book this is, not the script it runs.
   *
   * One script is deployed on several instruments at once and each order
   * carries the deployment's own id, which is the whole of the attribution. A
   * book asked for by file name showed a run on one instrument the orders a
   * second run of the same file had placed on another, and nothing on the
   * screen said which position the rows belonged to.
   */
  deployment: string
  /** Bumped by the panel when a run starts or stops, so the books refetch. */
  revision?: number
}

export function StrategyBooks({ deployment, revision = 0 }: Props) {
  const [tab, setTab] = useState<Tab>('orders')
  const [book, setBook] = useState<StrategyBook | null>(null)
  const [loading, setLoading] = useState(false)
  const inflight = useRef<AbortController | null>(null)

  const load = useCallback(
    async (which: Tab) => {
      inflight.current?.abort()
      const controller = new AbortController()
      inflight.current = controller
      setLoading(true)
      try {
        const answered = await READ[which](deployment, controller.signal)
        if (!controller.signal.aborted) setBook(answered)
      } finally {
        // react-doctor-disable-next-line react-doctor/no-loading-flag-reset-outside-finally -- the reset is in finally; it skips only a load that a newer one aborted, whose spinner belongs to the newer load
        if (!controller.signal.aborted) setLoading(false)
      }
    },
    [deployment]
  )

  // biome-ignore lint/correctness/useExhaustiveDependencies: revision is a refetch signal, not a value this reads
  useEffect(() => {
    void load(tab)
    return () => inflight.current?.abort()
  }, [load, tab, revision])

  // **Read again when an order happens, rather than on a timer.** These books
  // change for exactly one reason, an order moving, and the platform already
  // says so: every surface that places one broadcasts it. A poll asks a
  // question nobody has an answer to for minutes at a time and then misses the
  // moment by up to its own interval, which on a book a trader is watching is
  // the moment that mattered.
  //
  // The small delay is the hook's own and is the right shape: the event is sent
  // when an order is accepted, and the book that records it is written a beat
  // later, so reading on the instant of the event reads the book from before.
  const reload = useCallback(() => {
    void load(tab)
  }, [load, tab])

  useOrderEventRefresh(reload, {
    events: [
      'order_event',
      'close_position_event',
      'cancel_order_event',
      'modify_order_event',
      // Where orders go changes what book they are in, so the books are read
      // again rather than left showing the other destination's.
      'analyzer_update',
    ],
  })

  const columns = COLUMNS[tab]

  return (
    <div className="flex flex-col gap-2 rounded-md bg-raised p-2">
      <div className="flex items-center gap-1">
        {(['orders', 'trades', 'positions'] as const).map((one) => (
          <button
            key={one}
            type="button"
            className={segment(tab === one)}
            onClick={() => setTab(one)}
          >
            {LABEL[one]}
          </button>
        ))}
        <button
          type="button"
          className={panelButton('ghost', 'xs', 'ml-auto text-text-2')}
          onClick={() => void load(tab)}
        >
          {loading ? 'Reading' : 'Refresh'}
        </button>
      </div>

      {book?.problem && <p className="px-1 py-1 text-xs text-loss">{book.problem}</p>}

      {!book?.problem && book && book.rows.length === 0 && (
        <p className="px-1 py-1 text-xs text-text-3">
          {tab === 'positions'
            ? 'No contracts from this strategy.'
            : `No ${LABEL[tab].toLowerCase()} from this strategy yet.`}
        </p>
      )}

      {!book?.problem && book && book.rows.length > 0 && (
        <div className="max-h-48 overflow-auto rounded-md border border-line bg-background">
          <table className="w-full text-xs">
            <thead className={cn('sticky top-0 bg-raised', MICRO)}>
              <tr className="h-7">
                {columns.map((column) => (
                  <th
                    key={column.label}
                    className={cn(
                      'px-2 font-medium whitespace-nowrap',
                      column.align === 'right' ? 'text-right' : 'text-left'
                    )}
                  >
                    {column.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="font-mono tabular-nums text-foreground">
              {book.rows.map((row, at) => (
                <tr
                  // The broker's own reference where there is one. Falling back
                  // to the index keeps a book renderable from a source that
                  // numbers nothing, which is better than refusing to draw it.
                  key={String(row.orderid ?? row.tradeid ?? `${row.symbol}-${at}`)}
                  className="h-7 border-t border-grid hover:bg-raised"
                >
                  {columns.map((column) => {
                    const value = cellOf(row, column)
                    const way = column.signed ? sign(value) : 0
                    return (
                      <td
                        key={column.label}
                        className={cn(
                          'px-2',
                          column.align === 'right' ? 'text-right' : 'text-left',
                          way > 0 && 'text-profit',
                          way < 0 && 'text-loss'
                        )}
                      >
                        {shown(value)}
                      </td>
                    )
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {tab === 'positions' && book && book.rows.length > 0 && (
        <p className={cn(NOTE, 'px-1')}>
          A position is held per contract and carries no strategy, so a row here may include size
          another strategy or a manual order opened. This says what you are in because of this
          strategy, not what the strategy is worth.
        </p>
      )}
    </div>
  )
}
