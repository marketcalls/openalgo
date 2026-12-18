import { type ReactNode, useMemo } from 'react'
import { cn } from '@/lib/utils'
import { Stat, signed, TONE, toneOf, whole } from '../cards'
import { Unreadable } from '../live'
import {
  amountText,
  counted,
  Note,
  orMissing,
  priceFormat,
  type SnapshotCardBodyProps,
  SnapshotFrame,
  SymbolCell,
  signedAmount,
  signedPercent,
  Td,
  Th,
} from './parts'
import {
  type Book,
  readFunds,
  readHoldings,
  readOrders,
  readPositions,
  type Snapshot,
} from './snapshotSpec'

const NOT_REPORTED = 'The broker did not report this figure.'

function unit(currency: string): string {
  return currency === 'INR' ? '₹' : currency
}

function detail(...parts: Array<string | undefined>): string {
  return parts.filter(Boolean).join(', ')
}

/** A signed amount in the green or red of its sign, with `data-tone` naming it. */
function Pnl({
  value,
  currency,
  className,
}: {
  value: number
  currency?: string
  className?: string
}) {
  const tone = toneOf(value)
  return (
    <span data-tone={tone} className={cn(TONE[tone], className)}>
      {currency === undefined ? signed(value) : signedAmount(value, currency)}
    </span>
  )
}

function frameProps(snapshot: Snapshot, rest: SnapshotCardBodyProps) {
  return {
    analyze: snapshot.analyze,
    takenAt: snapshot.takenAt,
    source: rest.source,
    className: rest.className,
  }
}

function label(what: string, source?: string): string {
  return [what, source ? `data from ${source}` : null].filter(Boolean).join(', ')
}

function BookTable({ head, children }: { head: ReactNode; children: ReactNode }) {
  return (
    <div className="border-t border-border px-3 py-2">
      <table className="w-full text-[12px]">
        <thead>
          <tr>{head}</tr>
        </thead>
        <tbody className="divide-y divide-border/50">{children}</tbody>
      </table>
    </div>
  )
}

function Shown<Row>({ book }: { book: Book<Row> }) {
  if (book.omitted <= 0 || book.rows.length === 0) return null
  return <Note>{`Showing ${book.rows.length} of ${book.total}.`}</Note>
}

/** Available cash, collateral, used margin and the day's realised and unrealised P&L. */
export function FundsCard(props: SnapshotCardBodyProps) {
  const { snapshot, title, source } = props
  const funds = useMemo(() => readFunds(snapshot), [snapshot])
  if (!funds) return <Unreadable label={title || 'Funds'} what="funds card" />

  const { currency } = funds
  const figures = [funds.collateral, funds.usedMargin, funds.realised, funds.unrealised]
  const empty = funds.availableCash === undefined && figures.every((value) => value === undefined)
  const money = (value: number | undefined) =>
    orMissing(value === undefined ? undefined : amountText(value, currency), NOT_REPORTED)
  const pnl = (value: number | undefined) =>
    value === undefined ? (
      orMissing(undefined, NOT_REPORTED)
    ) : (
      <Pnl value={value} currency={currency} />
    )

  return (
    <SnapshotFrame label={label('Funds', source)} heading="Funds" {...frameProps(snapshot, props)}>
      {empty ? (
        <Note>The broker returned no fund figures.</Note>
      ) : (
        <>
          <div className="px-3 pb-2.5">
            <div className="text-[10px] leading-4 tracking-wide text-muted-foreground uppercase">
              Available cash
            </div>
            <div className="mt-1 font-mono text-2xl leading-none font-semibold tabular-nums text-foreground">
              {money(funds.availableCash)}
            </div>
          </div>
          <div className="grid grid-cols-2 gap-x-3 gap-y-2 border-t border-border px-3 py-2.5 @md:grid-cols-4">
            <Stat label="Collateral" value={money(funds.collateral)} />
            <Stat label="Used margin" value={money(funds.usedMargin)} />
            <Stat label="Realised P&L" value={pnl(funds.realised)} />
            <Stat label="Unrealised P&L" value={pnl(funds.unrealised)} />
          </div>
        </>
      )}
    </SnapshotFrame>
  )
}

/** The open positions: symbol, product, quantity, average, last price and P&L. */
export function PositionsCard(props: SnapshotCardBodyProps) {
  const { snapshot, title, source } = props
  const book = useMemo(() => readPositions(snapshot), [snapshot])
  if (!book) return <Unreadable label={title || 'Positions'} what="positions card" />

  const count = counted(book.total, 'position')
  const pnls = book.rows
    .map((row) => row.pnl)
    .filter((value): value is number => value !== undefined)
  const total =
    book.omitted === 0 && pnls.length > 0 ? pnls.reduce((sum, value) => sum + value, 0) : null

  return (
    <SnapshotFrame
      label={label(`Positions, ${count}`, source)}
      heading="Positions"
      chips={[count]}
      {...frameProps(snapshot, props)}
    >
      {book.total === 0 ? (
        <Note>No open positions.</Note>
      ) : (
        <>
          {total !== null && (
            <div className="flex items-baseline gap-2 px-3 pb-2.5">
              <span className="text-[10px] leading-4 tracking-wide text-muted-foreground uppercase">
                Total P&L
              </span>
              <Pnl
                value={total}
                currency={book.currency}
                className="font-mono text-[15px] leading-none font-semibold tabular-nums"
              />
            </div>
          )}
          <BookTable
            head={
              <>
                <Th className="w-full">Symbol</Th>
                <Th numeric>Qty</Th>
                <Th numeric>Avg</Th>
                <Th numeric>LTP</Th>
                <Th numeric>P&L ({unit(book.currency)})</Th>
              </>
            }
          >
            {book.rows.map((row) => {
              const price = priceFormat(row.exchange, row.ltp)
              return (
                <tr key={row.id}>
                  <Td className="max-w-0">
                    <SymbolCell symbol={row.symbol} detail={detail(row.exchange, row.product)} />
                  </Td>
                  <Td numeric>
                    {orMissing(
                      row.quantity === undefined ? undefined : whole(row.quantity),
                      NOT_REPORTED
                    )}
                  </Td>
                  <Td numeric>
                    {orMissing(
                      row.average === undefined ? undefined : price(row.average),
                      NOT_REPORTED
                    )}
                  </Td>
                  <Td numeric>
                    {orMissing(row.ltp === undefined ? undefined : price(row.ltp), NOT_REPORTED)}
                  </Td>
                  <Td numeric>
                    {row.pnl === undefined ? (
                      orMissing(undefined, NOT_REPORTED)
                    ) : (
                      <Pnl value={row.pnl} />
                    )}
                  </Td>
                </tr>
              )
            })}
          </BookTable>
          <Shown book={book} />
        </>
      )}
    </SnapshotFrame>
  )
}

/** The delivery holdings: symbol, quantity, average, last price, P&L and P&L percent. */
export function HoldingsCard(props: SnapshotCardBodyProps) {
  const { snapshot, title, source } = props
  const book = useMemo(() => readHoldings(snapshot), [snapshot])
  if (!book) return <Unreadable label={title || 'Holdings'} what="holdings card" />

  const count = counted(book.total, 'holding')
  const { currency } = book
  const hasTotals = [book.value, book.invested, book.pnl].some((value) => value !== undefined)

  return (
    <SnapshotFrame
      label={label(`Holdings, ${count}`, source)}
      heading="Holdings"
      chips={[count]}
      {...frameProps(snapshot, props)}
    >
      {book.total === 0 ? (
        <Note>No holdings.</Note>
      ) : (
        <>
          {hasTotals && (
            <div className="grid grid-cols-3 gap-x-3 px-3 pb-2.5">
              <Stat
                label="Value"
                value={orMissing(
                  book.value === undefined ? undefined : amountText(book.value, currency),
                  NOT_REPORTED
                )}
              />
              <Stat
                label="Invested"
                value={orMissing(
                  book.invested === undefined ? undefined : amountText(book.invested, currency),
                  NOT_REPORTED
                )}
              />
              <Stat
                label="P&L"
                value={
                  book.pnl === undefined ? (
                    orMissing(undefined, NOT_REPORTED)
                  ) : (
                    <Pnl value={book.pnl} currency={currency} />
                  )
                }
              />
            </div>
          )}
          <BookTable
            head={
              <>
                <Th className="w-full">Symbol</Th>
                <Th numeric>Qty</Th>
                <Th numeric>Avg</Th>
                <Th numeric>LTP</Th>
                <Th numeric>P&L ({unit(currency)})</Th>
              </>
            }
          >
            {book.rows.map((row) => {
              const price = priceFormat(row.exchange, row.ltp)
              return (
                <tr key={row.id}>
                  <Td className="max-w-0">
                    <SymbolCell symbol={row.symbol} detail={detail(row.exchange, row.product)} />
                  </Td>
                  <Td numeric>
                    {orMissing(
                      row.quantity === undefined ? undefined : whole(row.quantity),
                      NOT_REPORTED
                    )}
                  </Td>
                  <Td numeric>
                    {orMissing(
                      row.average === undefined ? undefined : price(row.average),
                      NOT_REPORTED
                    )}
                  </Td>
                  <Td numeric>
                    {orMissing(row.ltp === undefined ? undefined : price(row.ltp), NOT_REPORTED)}
                  </Td>
                  <Td numeric>
                    {row.pnl === undefined ? (
                      orMissing(undefined, NOT_REPORTED)
                    ) : (
                      <div>
                        <Pnl value={row.pnl} />
                        {row.pnlPercent !== undefined && (
                          <div
                            className={cn('text-[10px] leading-4', TONE[toneOf(row.pnlPercent)])}
                          >
                            {signedPercent(row.pnlPercent)}
                          </div>
                        )}
                      </div>
                    )}
                  </Td>
                </tr>
              )
            })}
          </BookTable>
          <Shown book={book} />
        </>
      )}
    </SnapshotFrame>
  )
}

function statusTone(status: string | undefined): string {
  if (status === 'complete' || status === 'filled') return TONE.up
  if (status === 'rejected') return TONE.down
  if (status === 'cancelled' || status === 'canceled') return 'text-muted-foreground'
  return 'text-foreground'
}

function sentence(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1)
}

/** Today's orders: symbol, side, quantity, price, status and time. */
export function OrderBookCard(props: SnapshotCardBodyProps) {
  const { snapshot, title, source } = props
  const book = useMemo(() => readOrders(snapshot), [snapshot])
  if (!book) return <Unreadable label={title || 'Order book'} what="order book card" />

  const count = counted(book.total, 'order')

  return (
    <SnapshotFrame
      label={label(`Order book, ${count}`, source)}
      heading="Order book"
      chips={[count]}
      {...frameProps(snapshot, props)}
    >
      {book.total === 0 ? (
        <Note>No orders today.</Note>
      ) : (
        <>
          <BookTable
            head={
              <>
                <Th className="w-full">Symbol</Th>
                <Th>Side</Th>
                <Th numeric>Qty</Th>
                <Th numeric>Price</Th>
                <Th>Status</Th>
              </>
            }
          >
            {book.rows.map((row) => {
              const market = row.priceType === 'MARKET' || row.price === 0
              return (
                <tr key={row.id}>
                  <Td className="max-w-0">
                    <SymbolCell symbol={row.symbol} detail={detail(row.exchange, row.time)} />
                  </Td>
                  <Td>
                    {row.side ? (
                      <span
                        className={cn(
                          'text-[11px] font-medium',
                          row.side === 'BUY' ? TONE.up : row.side === 'SELL' ? TONE.down : ''
                        )}
                      >
                        {row.side}
                      </span>
                    ) : (
                      orMissing(undefined, NOT_REPORTED)
                    )}
                  </Td>
                  <Td numeric>
                    {orMissing(
                      row.quantity === undefined ? undefined : whole(row.quantity),
                      NOT_REPORTED
                    )}
                  </Td>
                  <Td numeric>
                    {market ? (
                      <span className="text-muted-foreground">Market</span>
                    ) : (
                      orMissing(
                        row.price === undefined ? undefined : priceFormat(row.exchange)(row.price),
                        NOT_REPORTED
                      )
                    )}
                  </Td>
                  <Td>
                    {row.status ? (
                      <div
                        className={cn('max-w-24 truncate', statusTone(row.status))}
                        title={row.status}
                      >
                        {sentence(row.status)}
                      </div>
                    ) : (
                      orMissing(undefined, NOT_REPORTED)
                    )}
                  </Td>
                </tr>
              )
            })}
          </BookTable>
          <Shown book={book} />
        </>
      )}
    </SnapshotFrame>
  )
}
