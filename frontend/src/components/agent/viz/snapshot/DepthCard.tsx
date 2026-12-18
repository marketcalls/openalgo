import { useMemo } from 'react'
import { cn } from '@/lib/utils'
import { Stat, TONE, TONE_FILL, TONE_FLASH, whole } from '../cards'
import { Unreadable } from '../live'
import { nearMonthHeading } from '../nearMonth'
import type { DepthRow } from '../spec'
import {
  ChangeChip,
  Note,
  Notices,
  orMissing,
  priceFormat,
  type SnapshotCardBodyProps,
  SnapshotFrame,
} from './parts'
import { dayMove, readDepthData, withIds } from './snapshotSpec'

/** The spread as a percent of the mid price, with enough decimals to be more than zero. */
export function spreadPercentText(spread: number, mid: number): string {
  const value = (spread / mid) * 100
  return `${value.toFixed(value >= 0.1 ? 2 : 3)}%`
}

/** The best bid and ask, the spread between them and the mid, when the book has both sides. */
export function bookTop(bids: DepthRow[], asks: DepthRow[]) {
  const bid = bids[0]?.price
  const ask = asks[0]?.price
  if (bid === undefined || ask === undefined || ask < bid) return { bid, ask }
  return { bid, ask, spread: ask - bid, mid: (bid + ask) / 2 }
}

function Side({
  side,
  rows,
  largest,
  price,
}: {
  side: 'bid' | 'ask'
  rows: DepthRow[]
  largest: number
  price: (value: number) => string
}) {
  const tone = side === 'bid' ? 'up' : 'down'
  const title = side === 'bid' ? 'Bids' : 'Asks'
  return (
    <div className="min-w-0">
      <div
        className={cn(
          'flex justify-between gap-2 px-1 text-[10px] leading-4 tracking-wide text-muted-foreground uppercase',
          side === 'ask' && 'flex-row-reverse'
        )}
      >
        <span>Qty</span>
        <span>{title}</span>
      </div>
      {rows.length === 0 ? (
        <p className="mt-1 px-1 text-[11px] text-muted-foreground">No resting orders.</p>
      ) : (
        <ol aria-label={`${title}, best first`} className="mt-1 space-y-px">
          {withIds(rows, (row) => `${row.price ?? ''}:${row.quantity ?? ''}`).map((row, index) => {
            const best = index === 0
            const width = ((row.quantity ?? 0) / largest) * 100
            return (
              <li
                key={row.id}
                data-best={best ? side : undefined}
                className={cn(
                  'relative flex justify-between gap-2 rounded-sm px-1 py-px font-mono text-[11px] tabular-nums',
                  side === 'ask' && 'flex-row-reverse',
                  best && cn('font-semibold', TONE_FILL[tone])
                )}
              >
                <span
                  aria-hidden
                  className={cn(
                    'absolute inset-y-0 rounded-sm',
                    side === 'bid' ? 'right-0' : 'left-0',
                    best ? TONE_FLASH[tone] : TONE_FILL[tone]
                  )}
                  style={{ width: `${width}%` }}
                />
                <span className="relative text-muted-foreground">
                  {row.quantity === undefined ? '' : whole(row.quantity)}
                </span>
                <span className={cn('relative', TONE[tone])}>
                  {row.price === undefined ? '' : price(row.price)}
                </span>
              </li>
            )
          })}
        </ol>
      )}
    </div>
  )
}

/** Total resting bid quantity against ask quantity, as one split bar and both numbers. */
export function Imbalance({ buy, sell }: { buy: number; sell: number }) {
  const share = (buy / (buy + sell)) * 100
  const bidShare = `${share.toFixed(1)}%`
  const askShare = `${(100 - share).toFixed(1)}%`
  return (
    <div className="min-w-0">
      <div className="flex justify-between gap-2 text-[10px] leading-4 tracking-wide text-muted-foreground uppercase">
        <span>Total bid qty</span>
        <span>Total ask qty</span>
      </div>
      <div
        className="mt-1 flex h-1.5 overflow-hidden rounded-full"
        role="img"
        aria-label={`Total bid quantity ${whole(buy)} against ask quantity ${whole(sell)}: ${bidShare} bids, ${askShare} asks`}
      >
        <div className={cn('bg-current', TONE.up)} style={{ width: `${share}%` }} />
        <div className={cn('flex-1 bg-current', TONE.down)} />
      </div>
      <div className="mt-1 flex justify-between gap-2 font-mono text-[11px] tabular-nums">
        <span className={cn('truncate', TONE.up)}>
          {whole(buy)} ({bidShare})
        </span>
        <span className={cn('truncate', TONE.down)}>
          {whole(sell)} ({askShare})
        </span>
      </div>
    </div>
  )
}

/**
 * One instrument's order book at the moment it was read: bids on the left and
 * asks on the right with a bar behind each level sized by its quantity, the
 * best of each side marked, the spread, and the total bid against ask.
 */
export function DepthCard({ snapshot, title, source, className, onGoLive }: SnapshotCardBodyProps) {
  const data = useMemo(() => readDepthData(snapshot), [snapshot])
  if (!data) return <Unreadable label={title || 'Market depth'} what="depth card" />

  const { quote, bids, asks } = data
  const ltp = quote.ltp
  const reference = ltp || bids[0]?.price || asks[0]?.price
  const price = priceFormat(data.exchange, reference)
  const { change, changePercent } = dayMove(quote)
  const top = bookTop(bids, asks)
  const largest = Math.max(1, ...[...bids, ...asks].map((row) => row.quantity ?? 0))
  const hasBook = bids.length > 0 || asks.length > 0
  const totals =
    data.totalBuy !== undefined && data.totalSell !== undefined
      ? { buy: data.totalBuy, sell: data.totalSell }
      : null

  const label = [
    `${data.symbol} ${data.exchange} market depth`,
    top.bid !== undefined ? `best bid ${price(top.bid)}` : null,
    top.ask !== undefined ? `best ask ${price(top.ask)}` : null,
    source ? `data from ${source}` : null,
  ]
    .filter(Boolean)
    .join(', ')

  return (
    <SnapshotFrame
      label={label}
      heading={nearMonthHeading(snapshot.nearMonths, data.symbol, data.exchange)}
      symbol
      chips={[data.exchange, 'Depth']}
      analyze={snapshot.analyze}
      takenAt={snapshot.takenAt}
      source={source}
      goLive={onGoLive ? { what: `the ${data.symbol} order book`, onClick: onGoLive } : undefined}
      className={className}
    >
      {ltp !== undefined && ltp !== 0 && (
        <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-1 px-3 pb-2.5">
          <span className="font-mono text-[15px] leading-none font-semibold tabular-nums text-foreground">
            {price(ltp)}
          </span>
          <ChangeChip change={change} changePercent={changePercent} format={price} />
        </div>
      )}

      {hasBook ? (
        <>
          <div className="grid grid-cols-2 gap-x-3 gap-y-2 border-t border-border px-3 py-2.5 @md:grid-cols-4">
            <Stat
              label="Best bid"
              value={orMissing(
                top.bid === undefined ? undefined : price(top.bid),
                'No bid is resting.'
              )}
              className={TONE.up}
            />
            <Stat
              label="Best ask"
              value={orMissing(
                top.ask === undefined ? undefined : price(top.ask),
                'No ask is resting.'
              )}
              className={TONE.down}
            />
            <Stat
              label="Spread"
              value={orMissing(
                top.spread === undefined ? undefined : price(top.spread),
                'The spread needs a bid below an ask.'
              )}
            />
            <Stat
              label="Spread % of mid"
              value={orMissing(
                top.spread === undefined || top.mid === undefined
                  ? undefined
                  : spreadPercentText(top.spread, top.mid),
                'The spread needs a bid below an ask.'
              )}
            />
          </div>

          <div className="grid grid-cols-2 gap-x-3 border-t border-border px-3 py-2.5">
            <Side side="bid" rows={bids} largest={largest} price={price} />
            <Side side="ask" rows={asks} largest={largest} price={price} />
          </div>
        </>
      ) : (
        <Note>
          No order book came back for {data.symbol} on {data.exchange}.
        </Note>
      )}

      {totals && (
        <div className="border-t border-border px-3 py-2.5">
          <Imbalance buy={totals.buy} sell={totals.sell} />
        </div>
      )}
      <Notices notices={data.notices} />
    </SnapshotFrame>
  )
}
