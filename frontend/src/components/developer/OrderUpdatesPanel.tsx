import type { LucideIcon } from 'lucide-react'
import { statusTone } from '@/components/trading/dock/blotter'
import { STATUS_VARIANT } from '@/components/trading/dock/cells'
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
import { cn } from '@/lib/utils'
import { PANEL_HEAD, sideVariant } from './streamStyles'

/** The fields of one order event the table shows. */
export interface OrderUpdateView {
  orderid: string
  symbol: string
  exchange: string
  action: string
  quantity: number
  pricetype: string
  product: string
  order_status: string
  filled_quantity: number
  average_price: number
  rejection_reason: string
  broker: string
  mode: string
  receivedAt: number
}

/*
 * The panel's own width picks the layout, not the screen's: /websocket/test
 * puts it in a column that is 680 at 1280 and 840 at 1440 with the rail open,
 * while /websocket/order gives it the full width. The section is the container.
 *
 * - From 60rem every column keeps its natural width and Info takes the rest.
 * - From 52rem to 60rem the cells' side padding drops to 6, and Symbol and
 *   Status wrap at set floors (the exchange tag goes under a long symbol, a
 *   two-word status takes two lines), so the nine columns fit 840 with Info
 *   wrapping in what is left. Figures, ids and times never wrap.
 * - Below 52rem nine columns cannot fit, so a row is the same tr laid out as
 *   three wrapping lines: symbol, side and status; type, filled and average
 *   price; time, order id and info. The row's ::before and ::after are
 *   zero-height full-width flex items that end the first and second lines,
 *   and each cell takes its place by order. Nothing in a row is focusable.
 */

/** The "·" between values on a stacked row's second and third lines; a table cell from 52rem. */
function RowSeparator() {
  return (
    <span aria-hidden="true" className="mr-2 @min-[52rem]:hidden">
      ·
    </span>
  )
}

const STACKED_ROW =
  '@max-[52rem]:flex @max-[52rem]:flex-wrap @max-[52rem]:items-center @max-[52rem]:gap-x-2 @max-[52rem]:gap-y-1 @max-[52rem]:px-3 xl:@max-[52rem]:px-4 @max-[52rem]:py-2.5 @max-[52rem]:[&>td]:p-0! @max-[52rem]:before:order-[4] @max-[52rem]:before:basis-full @max-[52rem]:after:order-[8] @max-[52rem]:after:basis-full'

const TABLE = cn(
  'text-xs @max-[52rem]:block',
  '@min-[52rem]:@max-[60rem]:[&_td]:px-1.5 @min-[52rem]:@max-[60rem]:[&_th]:px-1.5'
)

interface OrderUpdatesPanelProps<T extends OrderUpdateView> {
  updates: T[]
  getKey: (update: T) => number
  subscribed: boolean
  isAuthenticated: boolean
  onToggle: () => void
  onClear: () => void
  /** The empty text before subscribing; the two pages word it differently. */
  idleText: string
  emptyIcon?: LucideIcon
  formatPrice: (price: number) => string
  className?: string
  bodyClassName?: string
}

/** The account's order events: no symbols, one row per event, newest first. */
export function OrderUpdatesPanel<T extends OrderUpdateView>({
  updates,
  getKey,
  subscribed,
  isAuthenticated,
  onToggle,
  onClear,
  idleText,
  emptyIcon: EmptyIcon,
  formatPrice,
  className,
  bodyClassName,
}: OrderUpdatesPanelProps<T>) {
  return (
    <section className={cn('@container flex min-h-0 flex-col bg-surface', className)}>
      <div
        className={cn(
          PANEL_HEAD,
          'h-auto min-h-10 py-1 max-md:flex-wrap max-md:gap-y-1 max-md:py-2'
        )}
      >
        <h2 className="shrink-0 text-sm leading-5 font-semibold text-foreground">Order Updates</h2>
        {subscribed && (
          <span aria-hidden="true" className="size-1.5 shrink-0 rounded-full bg-profit" />
        )}
        {/* The meta line wraps rather than truncates, so none of it is hidden. */}
        <span className="min-w-0 text-xs leading-4 text-text-2 max-md:basis-full">
          {subscribed
            ? 'Live — fills, rejections and cancels stream here'
            : 'Real-time order status stream (no symbols needed)'}
        </span>
        <div className="ml-auto flex shrink-0 items-center gap-2 max-md:ml-0 max-md:pt-1">
          {updates.length > 0 && (
            <Button
              onClick={onClear}
              variant="ghost"
              size="sm"
              className="max-md:h-11 max-md:px-[15px] max-md:text-sm"
            >
              Clear
            </Button>
          )}
          <Button
            onClick={onToggle}
            variant={subscribed ? 'outline' : isAuthenticated ? 'default' : 'secondary'}
            disabled={!isAuthenticated}
            size="sm"
            className="max-md:h-11 max-md:px-[15px] max-md:text-sm"
          >
            {subscribed ? 'Unsubscribe' : 'Subscribe'}
          </Button>
        </div>
      </div>

      {updates.length === 0 ? (
        <div
          className={cn(
            'flex flex-1 flex-col items-center justify-center gap-3 px-4 py-8 text-center',
            bodyClassName
          )}
        >
          {EmptyIcon && <EmptyIcon className="size-5 text-text-3" />}
          <p className="max-w-[560px] text-sm text-text-2">
            {subscribed
              ? 'Waiting for order events… place, fill, reject or cancel an order to see updates.'
              : idleText}
          </p>
        </div>
      ) : (
        // The body scrolls both ways, so when the columns are wider than the
        // panel the sideways bar sits at the panel's foot, not under the last row.
        <div
          className={cn(
            'min-h-0 flex-1 overflow-auto [&>[data-slot=table-container]]:overflow-visible',
            bodyClassName
          )}
        >
          <Table className={TABLE}>
            {/* Stacked rows draw no headings; they stay for a screen reader. The
                spans set the Symbol and Status floors between 52rem and 60rem. */}
            <TableHeader className="@max-[52rem]:sr-only">
              <TableRow className="hover:bg-transparent">
                <TableHead>Time</TableHead>
                <TableHead>Order ID</TableHead>
                <TableHead>
                  <span className="block @min-[52rem]:@max-[60rem]:min-w-[7rem]">Symbol</span>
                </TableHead>
                <TableHead>Action</TableHead>
                <TableHead>Type</TableHead>
                <TableHead>
                  <span className="block @min-[52rem]:@max-[60rem]:min-w-[5rem]">Status</span>
                </TableHead>
                <TableHead className="text-right">Filled</TableHead>
                <TableHead className="text-right">Avg Price</TableHead>
                {/* Info takes what the other columns leave, never under 72 of text. */}
                <TableHead className="w-full">
                  <span className="block min-w-[4.5rem]">Info</span>
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody className="@max-[52rem]:block">
              {updates.map((u) => {
                const info = u.rejection_reason || (u.mode === 'analyze' ? 'sandbox' : u.broker)
                return (
                  <TableRow key={getKey(u)} className={cn('[&>td]:py-1.5', STACKED_ROW)}>
                    <TableCell className="font-mono text-text-2 tabular-nums @max-[52rem]:order-[9] @max-[52rem]:text-text-3">
                      {new Date(u.receivedAt).toLocaleTimeString('en-IN', { hour12: false })}
                    </TableCell>
                    <TableCell className="font-mono text-text-2 tabular-nums @max-[52rem]:order-[10] @max-[52rem]:text-text-3">
                      <RowSeparator />
                      {u.orderid}
                    </TableCell>
                    <TableCell className="@max-[52rem]:order-[1]">
                      <span className="inline-flex items-center gap-1.5 @min-[52rem]:@max-[60rem]:flex-wrap @min-[52rem]:@max-[60rem]:gap-y-0.5">
                        {/* A symbol is never broken: the column grows to hold it. */}
                        <span className="font-mono font-medium whitespace-nowrap text-foreground @max-[52rem]:text-sm">
                          {u.symbol}
                        </span>
                        {u.exchange && (
                          <Badge variant="secondary" className="font-mono">
                            {u.exchange}
                          </Badge>
                        )}
                      </span>
                    </TableCell>
                    <TableCell className="@max-[52rem]:order-[2]">
                      {u.action && (
                        <Badge variant={sideVariant(u.action)} className="font-mono">
                          {u.action}
                        </Badge>
                      )}
                    </TableCell>
                    <TableCell className="text-text-2 @max-[52rem]:order-[5] @max-[52rem]:font-mono">
                      {u.pricetype}
                      {u.product && ` · ${u.product}`}
                    </TableCell>
                    <TableCell className="@max-[52rem]:order-[3] @max-[52rem]:ml-auto">
                      <Badge
                        variant={STATUS_VARIANT[statusTone(u.order_status)]}
                        className="uppercase @min-[52rem]:@max-[60rem]:whitespace-normal"
                      >
                        {u.order_status}
                      </Badge>
                    </TableCell>
                    <TableCell className="text-right font-mono text-foreground tabular-nums @max-[52rem]:order-[6]">
                      <RowSeparator />
                      {u.filled_quantity}/{u.quantity}
                    </TableCell>
                    <TableCell className="text-right font-mono text-foreground tabular-nums @max-[52rem]:order-[7]">
                      <RowSeparator />
                      {u.average_price ? formatPrice(u.average_price) : '--'}
                    </TableCell>
                    {/* Info takes the room the other columns leave and wraps, so a
                        rejection reason and its figures are read in full on any
                        screen; the title repeats it. */}
                    <TableCell
                      title={info}
                      className="max-w-0 whitespace-normal text-text-2 [overflow-wrap:anywhere] @max-[52rem]:order-[11] @max-[52rem]:max-w-full @max-[52rem]:min-w-0 @max-[52rem]:flex-1"
                    >
                      {info}
                    </TableCell>
                  </TableRow>
                )
              })}
            </TableBody>
          </Table>
        </div>
      )}
    </section>
  )
}
