import { useMemo, useRef, useState } from 'react'
import { useViewHost } from '@/lib/agent/viewScope'
import { TrendLine, Unreadable, useOnScreen } from '../live'
import { nearMonthLine } from '../nearMonth'
import { useIntradaySeries } from './intraday'
import {
  ChangeChip,
  counted,
  MiniRange,
  Note,
  Notices,
  priceFormat,
  type SnapshotCardBodyProps,
  SnapshotFrame,
} from './parts'
import { dayMove, readWatchlist, type WatchRow } from './snapshotSpec'

/** Most rows of one card that read an intraday series. */
export const MAX_TRENDS = 12

function IntradayTrend({
  conversationId,
  symbol,
  exchange,
  day,
  active,
}: {
  conversationId: number
  symbol: string
  exchange: string
  day: number
  active: boolean
}) {
  const { data } = useIntradaySeries(conversationId, symbol, exchange, day, active)
  if (!data) return null
  return (
    <TrendLine
      values={data.closes}
      reference={data.reference}
      label={`${symbol} today: ${data.closes.length} five minute closes`}
    />
  )
}

function Row({
  row,
  conversationId,
  day,
  active,
}: {
  row: WatchRow
  conversationId: number | null
  day: number
  active: boolean
}) {
  const quote = row.quote ?? {}
  const ltp = quote.ltp
  const price = priceFormat(row.exchange, ltp)
  const { change, changePercent } = dayMove(row.quote)
  const { low, high } = quote
  const range = ltp && low !== undefined && high !== undefined && high > low ? { low, high } : null
  const quoted = row.quote !== null && row.error === undefined

  return (
    <li
      className="grid grid-cols-[minmax(0,1fr)_4rem_auto] items-center gap-x-3 gap-y-1 px-3 py-2 @lg:grid-cols-[minmax(0,1fr)_4rem_auto_10rem]"
      data-symbol={row.symbol}
    >
      <div className="min-w-0">
        <div
          className="truncate font-mono text-[12px] font-semibold text-foreground"
          title={row.symbol}
        >
          {row.symbol}
        </div>
        <div className="text-[10px] leading-4 tracking-wide text-muted-foreground uppercase">
          {nearMonthLine(row.exchange, row.nearMonth)}
        </div>
      </div>

      <div className="h-6 w-16">
        {quoted && conversationId !== null && (
          <IntradayTrend
            conversationId={conversationId}
            symbol={row.symbol}
            exchange={row.exchange}
            day={day}
            active={active}
          />
        )}
      </div>

      <div className="flex flex-col items-end gap-0.5">
        {row.error !== undefined ? null : ltp === undefined ? (
          <span className="text-[11px] text-muted-foreground">No quote</span>
        ) : ltp === 0 ? (
          <span
            className="text-[11px] text-muted-foreground"
            title="The last traded price is zero, so nothing has printed on this instrument yet."
          >
            No trade yet
          </span>
        ) : (
          <span className="font-mono text-[13px] leading-4 font-semibold tabular-nums text-foreground">
            {price(ltp)}
          </span>
        )}
        <ChangeChip
          change={change}
          changePercent={changePercent}
          format={price}
          className="text-[11px]"
        />
      </div>

      {range && ltp ? (
        <MiniRange
          low={range.low}
          high={range.high}
          value={ltp}
          format={price}
          className="col-span-full @lg:col-span-1"
        />
      ) : null}

      {row.error !== undefined && (
        <p className="col-span-full text-[11px] text-muted-foreground">No quote: {row.error}</p>
      )}
    </li>
  )
}

/**
 * Several instruments at the moment they were read, one row each: the price,
 * the day's change, today's line from the intraday candles and the day's range.
 *
 * The lines are read in the browser, one `history` read per row, only while
 * the card is on screen and only in a saved chat.
 */
export function WatchlistCard({
  snapshot,
  title,
  source,
  className,
  onGoLive,
}: SnapshotCardBodyProps) {
  const data = useMemo(() => readWatchlist(snapshot), [snapshot])
  const host = useRef<HTMLElement | null>(null)
  const onScreen = useOnScreen(host)
  const { conversationId } = useViewHost()
  const [openedAt] = useState(() => Date.now())

  if (!data) return <Unreadable label={title || 'Quotes'} what="quotes card" />

  const count = counted(data.rows.length, 'instrument')
  const label = ['Quotes', count, source ? `data from ${source}` : null].filter(Boolean).join(', ')

  return (
    <SnapshotFrame
      label={label}
      heading="Quotes"
      chips={[count]}
      analyze={snapshot.analyze}
      takenAt={snapshot.takenAt}
      source={source}
      goLive={onGoLive ? { what: count, onClick: onGoLive } : undefined}
      className={className}
      frameRef={host}
    >
      {data.rows.length === 0 ? (
        <Note>No quotes came back.</Note>
      ) : (
        <ul className="divide-y divide-border/50 border-t border-border">
          {data.rows.map((row, index) => (
            <Row
              key={row.id}
              row={row}
              conversationId={index < MAX_TRENDS ? conversationId : null}
              day={snapshot.takenAt ?? openedAt}
              active={onScreen}
            />
          ))}
        </ul>
      )}
      {data.omitted > 0 && <Note>{counted(data.omitted, 'more instrument')} not shown.</Note>}
      <Notices notices={data.notices} />
    </SnapshotFrame>
  )
}
