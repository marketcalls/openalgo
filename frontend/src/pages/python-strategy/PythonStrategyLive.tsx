import { FileText } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useParams } from 'react-router'
import { pythonStrategyApi } from '@/api/python-strategy'
import { Note, StratPanel } from '@/components/strategy-module/StrategyParts'
import { sideBadge } from '@/components/strategy-module/strategyLook'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useLivePrice } from '@/hooks/useLivePrice'
import { useOrderEventRefresh } from '@/hooks/useOrderEventRefresh'
import { usePageVisibility } from '@/hooks/usePageVisibility'
import { cn } from '@/lib/utils'
import type { PythonStrategy, StrategyBook, StrategyBookLeg } from '@/types/python-strategy'
import { formatPnl, formatPrice, pnlToneClass } from '@/types/strategy_module'
import { Stat, StatStrip } from '../strategy/detail/detailParts'
import { PyBand } from './parts/PyBand'
import { StrategyStatusPill } from './parts/StrategyStatusPill'
import { BAND_BUTTON, INSET } from './parts/styles'

const REFRESH_MS = 10_000
// A burst of fills is read once, after it, and a busy day no more often than this.
const EVENT_REFRESH_MS = 1_500
const LEAST_GAP_MS = 5_000

/** An open leg marked at the newest price; every other leg as the server sent it. */
export function markLeg(leg: StrategyBookLeg, ltp: number | null | undefined): StrategyBookLeg {
  if (!leg.quantity || leg.closed_at_broker || !leg.multiplier || !ltp) return leg
  const unrealized = leg.quantity * (ltp - leg.average_price) * leg.multiplier
  return { ...leg, ltp, unrealized }
}

function legState(leg: StrategyBookLeg): {
  label: string
  variant: 'status-working' | 'status-done' | 'status-warning'
} {
  if (leg.closed_at_broker) return { label: 'not in account', variant: 'status-warning' }
  if (leg.quantity) return { label: 'open', variant: 'status-working' }
  return { label: 'closed', variant: 'status-done' }
}

const tone = (value: number) => (value > 0 ? 'good' : value < 0 ? 'bad' : 'neutral')

export default function PythonStrategyLive() {
  const { strategyId = '' } = useParams<{ strategyId: string }>()
  // Keyed, so one strategy's figures are never on screen under another's address.
  return <LiveBook key={strategyId} strategyId={strategyId} />
}

function LiveBook({ strategyId }: { strategyId: string }) {
  const [strategy, setStrategy] = useState<PythonStrategy | null>(null)
  const [book, setBook] = useState<StrategyBook | null>(null)
  const [readAt, setReadAt] = useState<Date | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const { isVisible } = usePageVisibility()

  // One read at a time: each asks the broker for three books.
  const reading = useRef(false)
  const lastRead = useRef(0)
  const refresh = useCallback(async () => {
    if (reading.current || document.hidden) return
    if (Date.now() - lastRead.current < LEAST_GAP_MS) return
    reading.current = true
    lastRead.current = Date.now()
    try {
      const [strategyData, bookData] = await Promise.all([
        pythonStrategyApi.getStrategy(strategyId),
        pythonStrategyApi.getStrategyBook(strategyId),
      ])
      setStrategy(strategyData)
      setBook(bookData)
      setReadAt(new Date())
      setProblem(null)
    } catch (error) {
      setProblem(error instanceof Error ? error.message : 'The strategy could not be read.')
    } finally {
      reading.current = false
    }
  }, [strategyId])

  useEffect(() => {
    if (!isVisible) return
    refresh()
    const timer = setInterval(refresh, REFRESH_MS)
    return () => clearInterval(timer)
  }, [refresh, isVisible])

  const eventRead = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const refreshSoon = useCallback(() => {
    clearTimeout(eventRead.current)
    const readWhenDue = () => {
      const wait = lastRead.current + LEAST_GAP_MS - Date.now()
      if (wait > 0) eventRead.current = setTimeout(readWhenDue, wait)
      else refresh()
    }
    eventRead.current = setTimeout(readWhenDue, EVENT_REFRESH_MS)
  }, [refresh])
  useEffect(() => {
    if (isVisible) return () => clearTimeout(eventRead.current)
  }, [isVisible])
  useOrderEventRefresh(refreshSoon, { enabled: isVisible })

  const openLegs = useMemo(
    () => (book?.legs ?? []).filter((leg) => leg.quantity && !leg.closed_at_broker),
    [book]
  )
  const { data: priced } = useLivePrice(openLegs as (StrategyBookLeg & { ltp: number })[], {
    enabled: openLegs.length > 0,
    // The position book already brings a price every refresh.
    useMultiQuotesFallback: false,
  })
  const legs = (book?.legs ?? []).map((leg) => {
    const live = priced.find(
      (row) =>
        row.symbol === leg.symbol && row.exchange === leg.exchange && row.product === leg.product
    )
    return markLeg(leg, live?.ltp)
  })
  const unrealized = legs.reduce((sum, leg) => sum + leg.unrealized, 0)
  // Counted again here because the live feed may have priced a leg the server could not.
  const unpriced = legs.filter(
    (leg) => !leg.multiplier || (leg.quantity && !leg.closed_at_broker && leg.ltp == null)
  ).length
  const goneLegs = legs.filter((leg) => leg.closed_at_broker)

  return (
    <div data-page-flush className="flex min-w-0 flex-col">
      <PyBand
        title={strategy?.name ?? 'Python Strategy'}
        back
        context={
          strategy ? (
            <>
              <span className="text-foreground min-w-0 truncate text-sm font-medium">
                {strategy.name}
              </span>
              <StrategyStatusPill status={strategy.status} />
            </>
          ) : null
        }
        actions={
          <Button variant="outline" className={BAND_BUTTON} asChild>
            <Link to={`/python/${strategyId}/logs`}>
              <FileText className="h-4 w-4" />
              Logs
            </Link>
          </Button>
        }
      />

      <div className={cn('flex flex-col gap-2 empty:hidden', INSET, 'py-3 empty:py-0')}>
        {problem ? (
          <Note tone="warning" as="output">
            {book ? `These figures have stopped updating. ${problem}` : problem}
          </Note>
        ) : null}
        {book?.shares_name ? (
          <Note tone="warning">
            Another strategy, here or on the Strategies page, has this same name. Orders are told
            apart by name, so both strategies' orders are counted here. Give each strategy its own
            name.
          </Note>
        ) : null}
        {goneLegs.length > 0 ? (
          <Note tone="warning">
            {goneLegs.map((leg) => leg.symbol).join(', ')}: this position is not in the account
            OpenAlgo is showing now, so its profit or loss is not counted here. It was closed by
            hand, or it is a delivery holding from an earlier day. Check Positions and Holdings.
          </Note>
        ) : null}
        {book?.undecided_legs ? (
          <Note tone="warning">
            This strategy has a record from before OpenAlgo kept Live and Sandbox trades apart. It
            is counted in both until you say on the Positions page which one it was.
          </Note>
        ) : null}
        {legs
          .filter((leg) => leg.broker_quantity !== null)
          .map((leg) => (
            <Note key={`${leg.symbol}|${leg.exchange}|${leg.product}`} tone="warning">
              {leg.symbol}: your strategies' records add up to more than the {leg.broker_quantity}{' '}
              the broker holds, so this leg's quantity and P&L may be wrong. Check the trade book.
            </Note>
          ))}
      </div>

      {book ? (
        <>
          <StratPanel
            title="P&L today"
            meta={[
              unpriced ? `Without a price, so not counted: ${unpriced}` : '',
              book.mode === 'sandbox' ? 'Sandbox' : 'Live',
              readAt ? `Read ${readAt.toLocaleTimeString('en-IN', { hour12: false })}` : '',
            ]
              .filter(Boolean)
              .join(' · ')}
          >
            <StatStrip className="grid-cols-3">
              <Stat
                label="Realized"
                value={formatPnl(book.today_realized)}
                tone={tone(book.today_realized)}
                bold
              />
              <Stat label="Unrealized" value={formatPnl(unrealized)} tone={tone(unrealized)} bold />
              <Stat
                label="Total"
                value={formatPnl(book.today_realized + unrealized)}
                tone={tone(book.today_realized + unrealized)}
                bold
              />
            </StatStrip>
          </StratPanel>

          <Tabs defaultValue="legs" className="gap-0">
            <TabsList className="bg-surface flex h-auto w-full flex-wrap px-1 xl:px-2">
              {[
                ['legs', 'Legs'],
                ['orders', `Orders (${book.orders.length})`],
                ['trades', `Trades (${book.trades.length})`],
              ].map(([value, label]) => (
                <TabsTrigger key={value} value={value} className="h-9 flex-none max-md:h-11">
                  {label}
                </TabsTrigger>
              ))}
            </TabsList>
            <TabsContent value="legs">
              <LegsTable legs={legs} />
            </TabsContent>
            <TabsContent value="orders">
              <OrdersTable orders={book.orders} />
            </TabsContent>
            <TabsContent value="trades">
              <TradesTable trades={book.trades} />
            </TabsContent>
          </Tabs>
        </>
      ) : problem ? null : (
        <div className={cn('flex flex-col gap-3 py-4', INSET)}>
          <Skeleton className="h-16 w-full" />
          <Skeleton className="h-32 w-full" />
        </div>
      )}
    </div>
  )
}

function Empty({ children }: { children: string }) {
  return <p className={cn('text-text-2 py-6 text-sm', INSET)}>{children}</p>
}

function Contract({ row }: { row: { symbol: string; exchange: string; product: string } }) {
  return (
    <TableCell className="font-mono">
      {row.symbol}
      <span className="text-text-3 ml-2 text-xs">
        {row.exchange} {row.product}
      </span>
    </TableCell>
  )
}

/** The leg's resting orders of one kind, or what their absence means. */
function Exits({ leg, kind }: { leg: StrategyBookLeg; kind: 'stop' | 'limit' }) {
  const exits = leg.working_exits.filter((exit) => exit.kind === kind)
  if (exits.length === 0) {
    const missing = kind === 'stop' && leg.quantity && !leg.closed_at_broker
    return <span className="text-text-3">{missing ? 'None from this strategy' : '--'}</span>
  }
  return exits.map((exit) => (
    <span key={exit.orderid} className="block">
      {formatPrice(exit.trigger_price || exit.price)}
      {exit.quantity !== Math.abs(leg.quantity) ? (
        <span className="text-warning ml-1 text-xs">for {exit.quantity}</span>
      ) : null}
    </span>
  ))
}

function LegsTable({ legs }: { legs: StrategyBookLeg[] }) {
  if (legs.length === 0) {
    return (
      <Empty>
        No position or trade today. A strategy's trades appear here when its orders carry its own
        name: strategy=os.getenv("STRATEGY_NAME").
      </Empty>
    )
  }
  return (
    <>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Symbol</TableHead>
            <TableHead>Side</TableHead>
            <TableHead className="text-right">Qty</TableHead>
            <TableHead className="text-right">Entry</TableHead>
            <TableHead className="text-right">LTP</TableHead>
            <TableHead className="text-right">MTM</TableHead>
            <TableHead className="text-right">Realized</TableHead>
            <TableHead className="text-right">Stop order</TableHead>
            <TableHead className="text-right">Limit exit</TableHead>
            <TableHead>State</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {legs.map((leg) => {
            const side = leg.quantity > 0 ? 'BUY' : leg.quantity < 0 ? 'SELL' : null
            const state = legState(leg)
            const counted = leg.quantity !== 0 && !leg.closed_at_broker && leg.ltp != null
            return (
              <TableRow key={`${leg.symbol}|${leg.exchange}|${leg.product}`}>
                <Contract row={leg} />
                <TableCell>
                  {side ? <Badge variant={sideBadge(side)}>{side}</Badge> : '--'}
                </TableCell>
                <TableCell className="text-right font-mono">
                  {leg.quantity ? Math.abs(leg.quantity) : '--'}
                </TableCell>
                <TableCell className="text-right font-mono">
                  {leg.quantity ? formatPrice(leg.average_price) : '--'}
                </TableCell>
                <TableCell className="text-right font-mono">
                  {leg.quantity ? formatPrice(leg.ltp) : '--'}
                </TableCell>
                <TableCell className={cn('text-right font-mono', pnlToneClass(leg.unrealized))}>
                  {counted ? formatPnl(leg.unrealized) : '--'}
                </TableCell>
                <TableCell className={cn('text-right font-mono', pnlToneClass(leg.today_realized))}>
                  {formatPnl(leg.today_realized)}
                </TableCell>
                <TableCell className="text-right font-mono">
                  <Exits leg={leg} kind="stop" />
                </TableCell>
                <TableCell className="text-right font-mono">
                  <Exits leg={leg} kind="limit" />
                </TableCell>
                <TableCell>
                  <Badge variant={state.variant}>{state.label}</Badge>
                </TableCell>
              </TableRow>
            )
          })}
        </TableBody>
      </Table>
      <p className={cn('text-text-3 py-2 text-xs', INSET)}>
        Stop order and Limit exit show orders resting at the broker. A stop the script watches
        itself, or a GTT, is not shown.
      </p>
    </>
  )
}

function OrdersTable({ orders }: { orders: StrategyBook['orders'] }) {
  if (orders.length === 0) return <Empty>This strategy has placed no orders today.</Empty>
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Time</TableHead>
          <TableHead>Symbol</TableHead>
          <TableHead>Side</TableHead>
          <TableHead className="text-right">Qty</TableHead>
          <TableHead>Type</TableHead>
          <TableHead className="text-right">Price</TableHead>
          <TableHead className="text-right">Trigger</TableHead>
          <TableHead>Status</TableHead>
          <TableHead>Order ID</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {orders.map((order) => (
          <TableRow key={order.orderid}>
            <TableCell className="font-mono text-xs">{order.timestamp}</TableCell>
            <Contract row={order} />
            <TableCell>
              <Badge variant={sideBadge(order.action)}>{order.action}</Badge>
            </TableCell>
            <TableCell className="text-right font-mono">{order.quantity}</TableCell>
            <TableCell>{order.pricetype}</TableCell>
            <TableCell className="text-right font-mono">{formatPrice(order.price)}</TableCell>
            <TableCell className="text-right font-mono">
              {order.trigger_price ? formatPrice(order.trigger_price) : '--'}
            </TableCell>
            <TableCell>{order.order_status}</TableCell>
            <TableCell className="font-mono text-xs">{order.orderid}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}

/** Each trade with a key of its own: one order can fill twice at one price and time. */
function keyedTrades(trades: StrategyBook['trades']) {
  const fills = new Map<string, number>()
  return trades.map((trade) => {
    const fill = (fills.get(trade.orderid) ?? 0) + 1
    fills.set(trade.orderid, fill)
    return { trade, key: `${trade.orderid}-${fill}` }
  })
}

function TradesTable({ trades }: { trades: StrategyBook['trades'] }) {
  if (trades.length === 0) return <Empty>This strategy has no trades today.</Empty>
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Time</TableHead>
          <TableHead>Symbol</TableHead>
          <TableHead>Side</TableHead>
          <TableHead className="text-right">Qty</TableHead>
          <TableHead className="text-right">Price</TableHead>
          <TableHead>Order ID</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {keyedTrades(trades).map(({ trade, key }) => (
          <TableRow key={key}>
            <TableCell className="font-mono text-xs">{trade.timestamp}</TableCell>
            <Contract row={trade} />
            <TableCell>
              <Badge variant={sideBadge(trade.action)}>{trade.action}</Badge>
            </TableCell>
            <TableCell className="text-right font-mono">{trade.quantity}</TableCell>
            <TableCell className="text-right font-mono">
              {formatPrice(trade.average_price)}
            </TableCell>
            <TableCell className="font-mono text-xs">{trade.orderid}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )
}
