/**
 * The order book as a dock table: every order today, across every symbol,
 * with Cancel and Modify on the ones still working.
 */

import { Button } from '@/components/ui/button'
import type { SearchRow } from '@/lib/trading/terminal'
import { cn } from '@/lib/utils'
import { type DockOrder, isWorking } from './blotter'
import {
  ACTION_TOUCH,
  EmptyRows,
  isActiveRow,
  isRowClick,
  placeholderClass,
  ROW,
  ROW_ACTIVE,
  SideTag,
  StatusBadge,
  SymbolCell,
  TABLE,
  TD,
  TD_CODE,
  TD_NUM,
  TH,
  TH_NUM,
} from './cells'
import { earlierDay, fmt2, formatTime } from './format'

interface Props {
  orders: DockOrder[]
  activeSymbol?: string | null
  onPick(row: SearchRow): void
  onCancel(order: DockOrder): void
  onModify(order: DockOrder): void
  isLoading?: boolean
}

function qtyText(order: DockOrder): string {
  if (order.filled_quantity === undefined) return String(order.quantity)
  return `${order.filled_quantity}/${order.quantity}`
}

function priceText(order: DockOrder): string {
  if (order.pricetype === 'MARKET' || order.pricetype === 'SL-M') {
    return order.average_price ? fmt2(order.average_price) : 'MKT'
  }
  return order.price ? fmt2(order.price) : '--'
}

export function OrdersTable({
  orders,
  activeSymbol,
  onPick,
  onCancel,
  onModify,
  isLoading,
}: Props) {
  return (
    <table className={TABLE}>
      <thead>
        <tr>
          <th scope="col" className={TH}>
            Time
          </th>
          <th scope="col" className={TH}>
            Symbol
          </th>
          <th scope="col" className={TH}>
            Exch
          </th>
          <th scope="col" className={TH}>
            Side
          </th>
          <th scope="col" className={TH}>
            Type
          </th>
          <th scope="col" className={TH}>
            Product
          </th>
          <th scope="col" className={TH_NUM}>
            Qty
          </th>
          <th scope="col" className={TH_NUM}>
            Price
          </th>
          <th scope="col" className={TH_NUM}>
            Trigger
          </th>
          <th scope="col" className={TH}>
            Status
          </th>
          <th scope="col" className={TH_NUM}>
            <span className="sr-only">Actions</span>
          </th>
        </tr>
      </thead>
      <tbody>
        {orders.length === 0 && (
          <EmptyRows colSpan={11} loading={isLoading}>
            {isLoading ? 'Loading orders' : 'No orders today.'}
          </EmptyRows>
        )}
        {orders.map((order) => {
          const working = isWorking(order.order_status)
          const active = isActiveRow(activeSymbol, order)
          return (
            <tr
              key={order.orderid}
              className={cn(ROW, active && ROW_ACTIVE)}
              onClick={(e) => {
                if (isRowClick(e)) onPick({ symbol: order.symbol, exchange: order.exchange })
              }}
            >
              <td
                className={cn(TD_NUM, 'text-left text-text-2')}
              >{`${earlierDay(order.timestamp)}${formatTime(order.timestamp)}`}</td>
              <SymbolCell
                symbol={order.symbol}
                exchange={order.exchange}
                active={active}
                onPick={onPick}
              />
              <td className={TD_CODE}>{order.exchange}</td>
              <td className={TD}>
                <SideTag action={order.action} />
              </td>
              <td className={cn(TD_CODE, 'text-foreground')}>{order.pricetype}</td>
              <td className={TD_CODE}>{order.product}</td>
              <td className={TD_NUM}>{qtyText(order)}</td>
              <td className={TD_NUM}>{priceText(order)}</td>
              <td className={cn(TD_NUM, !order.trigger_price && placeholderClass(active))}>
                {order.trigger_price ? fmt2(order.trigger_price) : '--'}
              </td>
              <td className={TD}>
                <StatusBadge status={order.order_status} />
                {/* The broker's reason, in full: the dock scrolls sideways to a
                    long one. It is the one lasting place a trader can read why
                    an order was refused, and a tooltip never opens on touch. */}
                {order.rejection_reason && (
                  <span
                    className="ml-2 align-middle text-xs text-text-2"
                    title={order.rejection_reason}
                  >
                    {order.rejection_reason}
                  </span>
                )}
              </td>
              <td className={cn(TD, 'text-right')}>
                {working && (
                  <span className="inline-flex gap-1">
                    {order.pricetype !== 'MARKET' && (
                      <Button
                        variant="secondary"
                        size="xs"
                        className={ACTION_TOUCH}
                        onClick={() => onModify(order)}
                        aria-label={`Modify order ${order.orderid} for ${order.symbol}`}
                      >
                        Modify
                      </Button>
                    )}
                    <Button
                      variant="danger-outline"
                      size="xs"
                      className={ACTION_TOUCH}
                      onClick={() => onCancel(order)}
                      aria-label={`Cancel order ${order.orderid} for ${order.symbol}`}
                    >
                      Cancel
                    </Button>
                  </span>
                )}
              </td>
            </tr>
          )
        })}
      </tbody>
    </table>
  )
}
