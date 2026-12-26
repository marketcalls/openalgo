import { Inbox } from 'lucide-react'
import { Fragment, type ReactNode, useState } from 'react'
import { signTone } from '@/components/books-a/bookStyles'
import { statusTone } from '@/components/trading/dock/blotter'
import { SideTag, STATUS_VARIANT } from '@/components/trading/dock/cells'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { MISSING } from '@/lib/classes'
import { priceDecimals } from '@/lib/scalpingPrice'
import { cn } from '@/lib/utils'
import type { ScalpingPositionRow, StopExit, StopExitState } from '@/types/scalping'
import type { Order, Trade } from '@/types/trading'
import { OFF, RULE } from './scalpLook'

interface ScalpBooksProps {
  /** List rows instead of tables, below 768. */
  phone: boolean
  positionRows: ScalpingPositionRow[]
  orders: Order[]
  trades: Trade[]
  /** Net Qty and MTM, beside the tabs from 768 up (the phone carries them on its order dock). */
  totals: ReactNode
  /** Opens the SL dialog for a row (the Risk column's Set or Edit). */
  onRisk: (row: ScalpingPositionRow) => void
  /** Closes a row (the Action column's Close). */
  onClose: (row: ScalpingPositionRow) => void
  /** Whether a Close of the row has no answer yet. */
  isClosing: (row: ScalpingPositionRow) => boolean
  /** Lets the row's stop fire again, once the trader has checked the order book. */
  onArmAgain: (row: ScalpingPositionRow) => Promise<void>
}

// Figures are mono 12 in the tables; the first column stays in view while the
// wide positions book scrolls sideways.
const NUM = 'text-right font-mono text-xs tabular-nums'
const PIN = 'sticky left-0 z-[1] bg-surface group-hover:bg-raised'
// A symbol in a phone row wraps rather than losing its strike or side to an
// ellipsis.
const ROW_SYMBOL = 'min-w-0 font-mono text-sm font-medium [overflow-wrap:anywhere]'

/** A fill's average price, or -- when the broker sent none. */
function tradeAvgPrice(t: Trade): string {
  const avg = Number(t.average_price)
  return avg ? avg.toFixed(priceDecimals(t.exchange)) : MISSING
}

/** A position's side; a flat row has none. */
function PositionSide({ side }: { side: ScalpingPositionRow['side'] }) {
  if (side === '-') {
    return (
      <Badge variant="outline" className="font-mono">
        {MISSING}
      </Badge>
    )
  }
  return <SideTag action={side} />
}

function Empty({ children }: { children: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center gap-3 px-6 py-10 text-center text-sm text-foreground">
      <Inbox aria-hidden="true" className="size-6 text-text-3" />
      {children}
    </div>
  )
}

/** A label and its figure in a phone list row. */
function Fig({
  label,
  children,
  className,
}: {
  label: string
  children: ReactNode
  className?: string
}) {
  return (
    <span className="inline-flex items-baseline gap-1 whitespace-nowrap">
      <span className="text-xs text-text-3">{label}</span>
      <span className={cn('font-mono text-xs text-foreground tabular-nums', className)}>
        {children}
      </span>
    </span>
  )
}

const STOP_EXIT_LABEL: Record<StopExitState, string> = {
  retrying: 'Trying again',
  needs_you: 'Needs you',
  needs_you_retrying: 'Needs you, trying again',
}

interface StopExitNoteProps {
  exit: StopExit
  size: 'xs' | 'touch'
  onArmAgain: () => Promise<void>
}

/** What a stop that fired could not finish, in words. */
function StopExitNote({ exit, size, onArmAgain }: StopExitNoteProps) {
  const [isArming, setIsArming] = useState(false)
  const armAgain = async () => {
    setIsArming(true)
    await onArmAgain()
    setIsArming(false)
  }
  return (
    <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs whitespace-normal">
      <Badge variant={exit.state === 'retrying' ? 'warning' : 'loss'}>
        {STOP_EXIT_LABEL[exit.state]}
      </Badge>
      <span className="min-w-0 text-foreground">{exit.message}</span>
      {exit.state === 'needs_you' && (
        <Button variant="outline" size={size} disabled={isArming} onClick={armAgain}>
          Arm again
        </Button>
      )}
    </div>
  )
}

const LIST_ROW = cn('flex flex-col gap-1.5 border-b px-3 py-2.5', RULE)

// On a phone the three tabs fill a 44 track and the current one is lifted;
// the underline is the wider screens' mark.
const PHONE_TAB =
  'max-md:rounded-sm max-md:border max-md:border-transparent max-md:after:hidden max-md:data-[state=active]:border-line max-md:data-[state=active]:bg-surface'

interface PositionsProps
  extends Pick<ScalpBooksProps, 'onRisk' | 'onClose' | 'isClosing' | 'onArmAgain'> {
  rows: ScalpingPositionRow[]
}

/** The positions book as a table, its symbol column pinned. */
function PositionsTable({ rows, onRisk, onClose, isClosing, onArmAgain }: PositionsProps) {
  return (
    <Table className="text-xs">
      <TableHeader>
        <TableRow>
          <TableHead className={cn(PIN, 'bg-raised')}>Symbol</TableHead>
          <TableHead>Product</TableHead>
          <TableHead>Side</TableHead>
          <TableHead className="text-right">Net Qty</TableHead>
          <TableHead className="text-right">LTP</TableHead>
          <TableHead className="text-right">SL</TableHead>
          <TableHead className="text-right">TP</TableHead>
          <TableHead className="text-right">TSL</TableHead>
          <TableHead>Risk</TableHead>
          <TableHead className="text-right">R. P&amp;L</TableHead>
          <TableHead className="text-right">UR. P&amp;L</TableHead>
          <TableHead className="text-right">P&amp;L</TableHead>
          <TableHead>Action</TableHead>
          <TableHead className="text-right">Avg Price</TableHead>
          <TableHead className="text-right">Buy Qty</TableHead>
          <TableHead className="text-right">Buy Price</TableHead>
          <TableHead className="text-right">Sell Price</TableHead>
          <TableHead className="text-right">Sell Qty</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {rows.map((r) => {
          const open = r.netQty !== 0
          const dec = priceDecimals(r.exchange)
          return (
            <Fragment key={`${r.exchange}:${r.symbol}:${r.product}`}>
              <TableRow className={cn('group', r.stopExit && 'border-b-0')}>
                <TableCell className={cn(PIN, 'py-1 font-mono text-xs font-medium')}>
                  {r.symbol}
                </TableCell>
                <TableCell className="py-1 font-mono text-xs text-text-2">{r.product}</TableCell>
                <TableCell className="py-1">
                  <PositionSide side={r.side} />
                </TableCell>
                <TableCell
                  className={cn(
                    NUM,
                    'py-1',
                    r.netQty > 0 ? 'text-buy' : r.netQty < 0 ? 'text-sell' : 'text-foreground'
                  )}
                >
                  {r.netQty}
                </TableCell>
                <TableCell className={cn(NUM, 'py-1', !r.ltp && 'text-text-3')}>
                  {r.ltp ? r.ltp.toFixed(dec) : MISSING}
                </TableCell>
                <TableCell className={cn(NUM, 'py-1', r.sl == null && 'text-text-3')}>
                  {r.sl != null ? r.sl.toFixed(dec) : MISSING}
                </TableCell>
                <TableCell className={cn(NUM, 'py-1', r.target == null && 'text-text-3')}>
                  {r.target != null ? r.target.toFixed(dec) : MISSING}
                </TableCell>
                <TableCell className={cn(NUM, 'py-1', r.trailingStep == null && 'text-text-3')}>
                  {r.trailingStep != null ? `±${r.trailingStep}` : MISSING}
                </TableCell>
                <TableCell className="py-1">
                  {open ? (
                    <Button variant="outline" size="xs" onClick={() => onRisk(r)}>
                      {r.sl != null || r.target != null ? 'Edit' : 'Set'}
                    </Button>
                  ) : (
                    <span className="font-mono text-text-3">{MISSING}</span>
                  )}
                </TableCell>
                <TableCell className={cn(NUM, 'py-1', signTone(r.realizedPnl))}>
                  {r.realizedPnl.toFixed(2)}
                </TableCell>
                <TableCell className={cn(NUM, 'py-1', signTone(r.unrealizedPnl))}>
                  {r.unrealizedPnl.toFixed(2)}
                </TableCell>
                <TableCell className={cn(NUM, 'py-1 font-semibold', signTone(r.totalPnl))}>
                  {r.totalPnl.toFixed(2)}
                </TableCell>
                <TableCell className="py-1">
                  {open ? (
                    <Button
                      variant="danger-outline"
                      size="xs"
                      className={OFF}
                      aria-disabled={isClosing(r)}
                      onClick={() => onClose(r)}
                    >
                      Close
                    </Button>
                  ) : (
                    <span className="font-mono text-text-3">{MISSING}</span>
                  )}
                </TableCell>
                <TableCell className={cn(NUM, 'py-1', !r.avgPrice && 'text-text-3')}>
                  {r.avgPrice ? r.avgPrice.toFixed(dec) : MISSING}
                </TableCell>
                <TableCell className={cn(NUM, 'py-1')}>{r.buyQty}</TableCell>
                <TableCell className={cn(NUM, 'py-1', !r.buyAvg && 'text-text-3')}>
                  {r.buyAvg ? r.buyAvg.toFixed(dec) : MISSING}
                </TableCell>
                <TableCell className={cn(NUM, 'py-1', !r.sellAvg && 'text-text-3')}>
                  {r.sellAvg ? r.sellAvg.toFixed(dec) : MISSING}
                </TableCell>
                <TableCell className={cn(NUM, 'py-1')}>{r.sellQty}</TableCell>
              </TableRow>
              {r.stopExit && (
                <TableRow className="hover:bg-transparent">
                  <TableCell colSpan={18} className="pt-0 pb-2">
                    <div className="sticky left-3 w-fit max-w-2xl">
                      <StopExitNote exit={r.stopExit} size="xs" onArmAgain={() => onArmAgain(r)} />
                    </div>
                  </TableCell>
                </TableRow>
              )}
            </Fragment>
          )
        })}
        {rows.length === 0 && (
          <TableRow className="hover:bg-transparent">
            <TableCell colSpan={18} className="p-0 text-center">
              <Empty>No positions or trades today</Empty>
            </TableCell>
          </TableRow>
        )}
      </TableBody>
    </Table>
  )
}

/** The positions book as list rows, below 768. */
function PositionsList({ rows, onRisk, onClose, isClosing, onArmAgain }: PositionsProps) {
  return rows.length === 0 ? (
    <Empty>No positions or trades today</Empty>
  ) : (
    <ul>
      {rows.map((r) => {
        const open = r.netQty !== 0
        const dec = priceDecimals(r.exchange)
        return (
          <li key={`${r.exchange}:${r.symbol}:${r.product}`} className={LIST_ROW}>
            <div className="flex items-center justify-between gap-3">
              <span className="flex min-w-0 items-center gap-2">
                <span className={ROW_SYMBOL}>{r.symbol}</span>
                <Badge variant="outline" className="font-mono">
                  {r.product}
                </Badge>
              </span>
              <span
                className={cn(
                  'font-mono text-sm font-semibold whitespace-nowrap tabular-nums',
                  signTone(r.totalPnl)
                )}
              >
                <span className="sr-only">P&amp;L </span>
                {r.totalPnl.toFixed(2)}
              </span>
            </div>
            <div className="flex items-center justify-between gap-3">
              <span className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
                <PositionSide side={r.side} />
                <Fig
                  label="Net Qty"
                  className={r.netQty > 0 ? 'text-buy' : r.netQty < 0 ? 'text-sell' : undefined}
                >
                  {r.netQty}
                </Fig>
                <Fig label="Avg Price">{r.avgPrice ? r.avgPrice.toFixed(dec) : MISSING}</Fig>
              </span>
              <Fig label="LTP">{r.ltp ? r.ltp.toFixed(dec) : MISSING}</Fig>
            </div>
            <div className="flex items-center justify-between gap-3">
              <span className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
                <Fig label="SL">{r.sl != null ? r.sl.toFixed(dec) : MISSING}</Fig>
                <Fig label="TP">{r.target != null ? r.target.toFixed(dec) : MISSING}</Fig>
                <Fig label="TSL">{r.trailingStep != null ? `±${r.trailingStep}` : MISSING}</Fig>
              </span>
              {open && (
                <span className="flex shrink-0 gap-2">
                  <Button variant="outline" size="touch" onClick={() => onRisk(r)}>
                    {r.sl != null || r.target != null ? 'Edit' : 'Set'}
                  </Button>
                  <Button
                    variant="danger-outline"
                    size="touch"
                    className={OFF}
                    aria-disabled={isClosing(r)}
                    onClick={() => onClose(r)}
                  >
                    Close
                  </Button>
                </span>
              )}
            </div>
            {r.stopExit && (
              <StopExitNote exit={r.stopExit} size="touch" onArmAgain={() => onArmAgain(r)} />
            )}
            {/* The day's fills, on a phone too, at full contrast. */}
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <Fig label="R. P&L" className={signTone(r.realizedPnl)}>
                {r.realizedPnl.toFixed(2)}
              </Fig>
              <Fig label="UR. P&L" className={signTone(r.unrealizedPnl)}>
                {r.unrealizedPnl.toFixed(2)}
              </Fig>
              <Fig label="Buy Qty">{r.buyQty}</Fig>
              <Fig label="Buy Price">{r.buyAvg ? r.buyAvg.toFixed(dec) : MISSING}</Fig>
              <Fig label="Sell Price">{r.sellAvg ? r.sellAvg.toFixed(dec) : MISSING}</Fig>
              <Fig label="Sell Qty">{r.sellQty}</Fig>
            </div>
          </li>
        )
      })}
    </ul>
  )
}

/** Today's orders for the terminal's symbols, as a table. */
function OrdersTable({ orders }: { orders: Order[] }) {
  return (
    <Table className="text-xs">
      <TableHeader>
        <TableRow>
          <TableHead className={cn(PIN, 'bg-raised')}>Symbol</TableHead>
          <TableHead>Side</TableHead>
          <TableHead className="text-right">Qty</TableHead>
          <TableHead>Type</TableHead>
          <TableHead>Status</TableHead>
          <TableHead>Order ID</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {orders.map((o) => (
          <TableRow key={o.orderid} className="group">
            <TableCell className={cn(PIN, 'py-1 font-mono text-xs font-medium')}>
              {o.symbol}
            </TableCell>
            <TableCell className="py-1">
              <SideTag action={o.action} />
            </TableCell>
            <TableCell className={cn(NUM, 'py-1')}>{o.quantity}</TableCell>
            <TableCell className="py-1 font-mono text-xs text-text-2">{o.pricetype}</TableCell>
            <TableCell className="py-1">
              <Badge variant={STATUS_VARIANT[statusTone(o.order_status)]}>{o.order_status}</Badge>
            </TableCell>
            <TableCell className="py-1 font-mono text-xs text-text-2">{o.orderid}</TableCell>
          </TableRow>
        ))}
        {orders.length === 0 && (
          <TableRow className="hover:bg-transparent">
            <TableCell colSpan={6} className="p-0 text-center">
              <Empty>No orders</Empty>
            </TableCell>
          </TableRow>
        )}
      </TableBody>
    </Table>
  )
}

/** Today's orders as list rows, below 768. */
function OrdersList({ orders }: { orders: Order[] }) {
  return orders.length === 0 ? (
    <Empty>No orders</Empty>
  ) : (
    <ul>
      {orders.map((o) => (
        <li key={o.orderid} className={LIST_ROW}>
          <div className="flex items-center justify-between gap-3">
            <span className="flex min-w-0 items-center gap-2">
              <span className={ROW_SYMBOL}>{o.symbol}</span>
              <SideTag action={o.action} />
            </span>
            <Badge variant={STATUS_VARIANT[statusTone(o.order_status)]}>{o.order_status}</Badge>
          </div>
          <div className="flex items-center justify-between gap-3">
            <span className="flex items-center gap-3">
              <Fig label="Qty">{o.quantity}</Fig>
              <Fig label="Type" className="text-text-2">
                {o.pricetype}
              </Fig>
            </span>
            <Fig label="Order ID" className="text-text-2">
              {o.orderid}
            </Fig>
          </div>
        </li>
      ))}
    </ul>
  )
}

/** Today's trades for the terminal's symbols, as a table. */
function TradesTable({ trades }: { trades: Trade[] }) {
  return (
    <Table className="text-xs">
      <TableHeader>
        <TableRow>
          <TableHead className={cn(PIN, 'bg-raised')}>Symbol</TableHead>
          <TableHead>Side</TableHead>
          <TableHead className="text-right">Qty</TableHead>
          <TableHead className="text-right">Avg Price</TableHead>
          <TableHead>Order ID</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {trades.map((t) => (
          <TableRow key={`${t.orderid}-${t.timestamp}`} className="group">
            <TableCell className={cn(PIN, 'py-1 font-mono text-xs font-medium')}>
              {t.symbol}
            </TableCell>
            <TableCell className="py-1">
              <SideTag action={t.action} />
            </TableCell>
            <TableCell className={cn(NUM, 'py-1')}>{t.quantity}</TableCell>
            <TableCell className={cn(NUM, 'py-1', !Number(t.average_price) && 'text-text-3')}>
              {tradeAvgPrice(t)}
            </TableCell>
            <TableCell className="py-1 font-mono text-xs text-text-2">{t.orderid}</TableCell>
          </TableRow>
        ))}
        {trades.length === 0 && (
          <TableRow className="hover:bg-transparent">
            <TableCell colSpan={5} className="p-0 text-center">
              <Empty>No trades</Empty>
            </TableCell>
          </TableRow>
        )}
      </TableBody>
    </Table>
  )
}

/** Today's trades as list rows, below 768. */
function TradesList({ trades }: { trades: Trade[] }) {
  return trades.length === 0 ? (
    <Empty>No trades</Empty>
  ) : (
    <ul>
      {trades.map((t) => (
        <li key={`${t.orderid}-${t.timestamp}`} className={LIST_ROW}>
          <div className="flex items-center justify-between gap-3">
            <span className="flex min-w-0 items-center gap-2">
              <span className={ROW_SYMBOL}>{t.symbol}</span>
              <SideTag action={t.action} />
            </span>
            <Fig label="Avg Price">{tradeAvgPrice(t)}</Fig>
          </div>
          <div className="flex items-center justify-between gap-3">
            <Fig label="Qty">{t.quantity}</Fig>
            <Fig label="Order ID" className="text-text-2">
              {t.orderid}
            </Fig>
          </div>
        </li>
      ))}
    </ul>
  )
}

export function ScalpBooks({
  phone,
  positionRows,
  orders,
  trades,
  totals,
  onRisk,
  onClose,
  isClosing,
  onArmAgain,
}: ScalpBooksProps) {
  const positions = { rows: positionRows, onRisk, onClose, isClosing, onArmAgain }
  return (
    <Tabs defaultValue="positions" className="gap-0 bg-surface">
      <div
        className={cn(
          'flex items-end justify-between gap-4 border-b bg-surface max-md:px-3 max-md:pt-3 md:pr-4',
          RULE
        )}
      >
        <TabsList className="h-11 border-b-0 max-md:w-full max-md:rounded-md max-md:bg-raised max-md:p-0.5 md:h-9 md:px-1">
          <TabsTrigger value="positions" className={PHONE_TAB}>
            Positions
          </TabsTrigger>
          <TabsTrigger value="orders" className={PHONE_TAB}>
            Order Book
          </TabsTrigger>
          <TabsTrigger value="trades" className={PHONE_TAB}>
            Trade Book
          </TabsTrigger>
        </TabsList>
        {!phone && <div className="flex h-9 items-center">{totals}</div>}
      </div>

      <TabsContent value="positions">
        {phone ? <PositionsList {...positions} /> : <PositionsTable {...positions} />}
      </TabsContent>
      <TabsContent value="orders">
        {phone ? <OrdersList orders={orders} /> : <OrdersTable orders={orders} />}
      </TabsContent>
      <TabsContent value="trades">
        {phone ? <TradesList trades={trades} /> : <TradesTable trades={trades} />}
      </TabsContent>
    </Tabs>
  )
}
