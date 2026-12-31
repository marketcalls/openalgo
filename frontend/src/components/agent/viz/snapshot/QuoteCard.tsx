import { useMemo } from 'react'
import { compact, RangeBar, Stat, TONE } from '../cards'
import { Unreadable } from '../live'
import { nearMonthHeading } from '../nearMonth'
import {
  ChangeChip,
  type GoLive,
  Note,
  Notices,
  priceFormat,
  type SnapshotCardBodyProps,
  SnapshotFrame,
} from './parts'
import { dayMove, readQuoteData } from './snapshotSpec'

/**
 * One instrument's quote at the moment it was read: the last price and the
 * day's change, the day's range, the session's figures and the top of book.
 */
export function QuoteCard({ snapshot, title, source, className, onGoLive }: SnapshotCardBodyProps) {
  const data = useMemo(() => readQuoteData(snapshot), [snapshot])
  if (!data) return <Unreadable label={title || 'Quote'} what="quote card" />

  const quote = data.quote ?? {}
  const ltp = quote.ltp
  const price = priceFormat(data.exchange, ltp)
  const { change, changePercent } = dayMove(data.quote)
  const { low, high } = quote
  const range = ltp && low !== undefined && high !== undefined && high > low ? { low, high } : null

  const stats: Array<{ label: string; value: string; className?: string }> = []
  if (quote.open !== undefined) stats.push({ label: 'Open', value: price(quote.open) })
  if (high !== undefined) stats.push({ label: 'High', value: price(high) })
  if (low !== undefined) stats.push({ label: 'Low', value: price(low) })
  if (quote.prevClose !== undefined)
    stats.push({ label: 'Prev close', value: price(quote.prevClose) })
  if (quote.bid !== undefined)
    stats.push({ label: 'Bid', value: price(quote.bid), className: TONE.up })
  if (quote.ask !== undefined)
    stats.push({ label: 'Ask', value: price(quote.ask), className: TONE.down })
  if (quote.volume !== undefined) stats.push({ label: 'Volume', value: compact(quote.volume) })
  if (quote.oi !== undefined) stats.push({ label: 'Open interest', value: compact(quote.oi) })

  const goLive: GoLive | undefined = onGoLive ? { what: data.symbol, onClick: onGoLive } : undefined
  const label = [
    `${data.symbol} ${data.exchange} quote`,
    ltp ? `last ${price(ltp)}` : null,
    source ? `data from ${source}` : null,
  ]
    .filter(Boolean)
    .join(', ')

  return (
    <SnapshotFrame
      label={label}
      heading={nearMonthHeading(snapshot.nearMonths, data.symbol, data.exchange)}
      symbol
      chips={[data.exchange]}
      analyze={snapshot.analyze}
      takenAt={snapshot.takenAt}
      source={source}
      goLive={goLive}
      className={className}
    >
      {ltp === undefined ? (
        <Note>
          No quote came back for {data.symbol} on {data.exchange}.
        </Note>
      ) : (
        <>
          <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-1 px-3 pb-2.5">
            {ltp === 0 ? (
              <span
                className="text-[13px] text-muted-foreground"
                title="The last traded price is zero, so nothing has printed on this instrument yet."
              >
                No trade yet
              </span>
            ) : (
              <span className="font-mono text-2xl leading-none font-semibold tabular-nums text-foreground">
                {price(ltp)}
              </span>
            )}
            <ChangeChip change={change} changePercent={changePercent} format={price} />
          </div>

          {range && (
            <div className="border-t border-border px-3 py-2.5">
              <RangeBar
                label="Day range"
                low={range.low}
                high={range.high}
                value={ltp}
                format={price}
              />
            </div>
          )}

          {stats.length > 0 && (
            <div className="grid grid-cols-2 gap-x-3 gap-y-2 border-t border-border px-3 py-2.5 @xs:grid-cols-3 @md:grid-cols-4">
              {stats.map((stat) => (
                <Stat
                  key={stat.label}
                  label={stat.label}
                  value={stat.value}
                  className={stat.className}
                />
              ))}
            </div>
          )}
        </>
      )}
      <Notices notices={data.notices} />
    </SnapshotFrame>
  )
}
