import { useMemo } from 'react'
import {
  type DerivedTrade,
  deriveTrades,
  fetchStrategyOrderbook,
  fetchStrategyTradebook,
  reconcileBrokerOrders,
  reconcileBrokerTrades,
  type StrategyLiveState,
  useBrokerBook,
} from '@/api/strategy_module'
import { Note, RowFigure, StratPanel } from '@/components/strategy-module/StrategyParts'
import { orderStatusPill, RULE, sideBadge } from '@/components/strategy-module/strategyLook'
import { Badge } from '@/components/ui/badge'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { PHONE_QUERY } from '@/lib/breakpoints'
import { rowKeyMap } from '@/lib/rowKeys'
import { cn } from '@/lib/utils'
import {
  formatIst,
  formatPrice,
  type Order,
  type ReconciledBrokerOrder,
  type ReconciledBrokerTrade,
  type Strategy,
} from '@/types/strategy_module'
import { brokerBookRunId, brokerNumber } from './detailFormat'
import { PhoneLine, PhoneRow, RowSymbol } from './detailParts'

// Broker books first, strategy audit after: the broker is the authority on
// what happened to an order, the audit rows on what the engine asked for.

// Below 768 each table row is a list row carrying every one of its columns.

/** A row's symbol and its action tag, the first line of every phone row here. */
function SymbolAndAction({ symbol, action }: { symbol: string; action: string }) {
  return (
    <>
      <RowSymbol>{symbol}</RowSymbol>
      <Badge variant={sideBadge(action)}>{action}</Badge>
    </>
  )
}

/** A rejection reason under a phone row, in the loss tone as in the table. */
function RejectLine({ label, reason }: { label: string; reason: string | null | undefined }) {
  if (!reason) return null
  return (
    <p className="text-text-3 text-xs leading-4 [overflow-wrap:anywhere]">
      {label} <span className="text-loss">{reason}</span>
    </p>
  )
}

/** The strategy context a broker row carries: run, leg, kind, exchange and product. */
function BrokerContextLine({ row }: { row: ReconciledBrokerOrder | ReconciledBrokerTrade }) {
  return (
    <PhoneLine>
      <RowFigure label="Run" value={row.run_id === null ? 'Unavailable' : `#${row.run_id}`} />
      <RowFigure label="Leg" value={row.leg_id === null ? 'Unavailable' : row.leg_id} />
      {row.kind ? (
        <Badge variant="outline" className="font-mono">
          {row.kind}
        </Badge>
      ) : (
        <RowFigure label="Kind" value="Unavailable" />
      )}
      <span className="font-mono">{row.exchange}</span>
      <span>{row.product}</span>
    </PhoneLine>
  )
}

/** Where a broker row sits against the strategy's own records. */
function BrokerMatchLines({ row }: { row: ReconciledBrokerOrder | ReconciledBrokerTrade }) {
  return (
    <>
      <PhoneLine>
        <RowFigure label="Broker order id" value={row.orderid} wrap />
        <RowFigure label="Broker time" value={row.timestamp ?? 'Unavailable'} />
      </PhoneLine>
      <PhoneLine>
        <RowFigure
          label="Local status/ref"
          value={`${row.local_status ?? 'Unavailable'} / ${row.position_ref ?? 'Unavailable'}`}
          wrap
        />
        <span className="text-text-2">{reconciliationText(row)}</span>
      </PhoneLine>
      <RejectLine label="Local rejection" reason={row.reject_reason} />
    </>
  )
}

function BrokerOrderPhoneRow({ row }: { row: ReconciledBrokerOrder }) {
  return (
    <PhoneRow
      title={<SymbolAndAction symbol={row.symbol} action={row.action} />}
      aside={<Badge variant={orderStatusPill(row.order_status)}>{row.order_status}</Badge>}
    >
      <BrokerContextLine row={row} />
      <PhoneLine>
        <RowFigure label="Qty" value={brokerNumber(row.quantity, 0)} />
        <RowFigure label="Price" value={brokerNumber(row.price)} />
        <RowFigure label="Trigger" value={brokerNumber(row.trigger_price)} />
      </PhoneLine>
      <BrokerMatchLines row={row} />
    </PhoneRow>
  )
}

function BrokerTradePhoneRow({ row }: { row: ReconciledBrokerTrade }) {
  return (
    <PhoneRow title={<SymbolAndAction symbol={row.symbol} action={row.action} />}>
      <BrokerContextLine row={row} />
      <PhoneLine>
        <RowFigure label="Qty" value={brokerNumber(row.quantity, 0)} />
        <RowFigure label="Average price" value={brokerNumber(row.average_price)} />
        <RowFigure label="Trade value" value={brokerNumber(row.trade_value)} />
      </PhoneLine>
      <BrokerMatchLines row={row} />
    </PhoneRow>
  )
}

function AuditOrderPhoneRow({ order }: { order: Order }) {
  return (
    <PhoneRow
      title={<SymbolAndAction symbol={order.symbol} action={order.action} />}
      aside={<Badge variant={orderStatusPill(order.status)}>{order.status}</Badge>}
    >
      <PhoneLine>
        <RowFigure label="Placed" value={formatIst(order.placed_at)} />
      </PhoneLine>
      <PhoneLine>
        <Badge variant="outline" className="font-mono">
          {order.kind}
        </Badge>
        <RowFigure label="Leg" value={order.leg_id} />
        <RowFigure label="Qty" value={order.qty} />
      </PhoneLine>
      <PhoneLine>
        <RowFigure label="Broker order id" value={order.broker_order_id ?? '--'} wrap />
      </PhoneLine>
      <RejectLine label="Reject reason" reason={order.reject_reason} />
    </PhoneRow>
  )
}

function AuditTradePhoneRow({ trade }: { trade: DerivedTrade }) {
  return (
    <PhoneRow title={<SymbolAndAction symbol={trade.symbol} action={trade.action} />}>
      <PhoneLine>
        <RowFigure label="Filled" value={formatIst(trade.filled_at)} />
        <RowFigure label="Run" value={`#${trade.run_id}`} />
      </PhoneLine>
      <PhoneLine>
        <Badge variant="outline" className="font-mono">
          {trade.kind}
        </Badge>
        <span className="font-mono">{trade.exchange}</span>
        <RowFigure label="Qty" value={trade.filled_qty} />
        <RowFigure label="Executed Price" value={formatPrice(trade.avg_fill_price)} />
        <RowFigure label="Trade Value" value={formatPrice(trade.trade_value)} />
      </PhoneLine>
      <PhoneLine>
        <RowFigure label="Order ID" value={trade.broker_order_id ?? '--'} wrap />
      </PhoneLine>
    </PhoneRow>
  )
}

function LocalOrderAudit({ orders }: { orders: Order[] }) {
  const phone = useMediaQuery(PHONE_QUERY)
  if (orders.length === 0) return null
  return (
    <StratPanel
      title="Strategy audit records"
      meta="Recorded by the strategy engine. These rows are local audit history, not broker confirmation."
      contentClassName="p-0"
    >
      {phone ? (
        <ul>
          {orders.map((order) => (
            <AuditOrderPhoneRow key={order.id} order={order} />
          ))}
        </ul>
      ) : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Placed</TableHead>
              <TableHead>Kind</TableHead>
              <TableHead>Leg</TableHead>
              <TableHead>Symbol</TableHead>
              <TableHead>Action</TableHead>
              <TableHead className="text-right">Qty</TableHead>
              <TableHead>Status</TableHead>
              <TableHead>Broker order id</TableHead>
              <TableHead>Reject reason</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {orders.map((order) => (
              <TableRow key={order.id}>
                <TableCell className="text-text-2 font-mono text-xs whitespace-nowrap">
                  {formatIst(order.placed_at)}
                </TableCell>
                <TableCell>
                  <Badge variant="outline" className="font-mono">
                    {order.kind}
                  </Badge>
                </TableCell>
                <TableCell className="font-mono text-xs">{order.leg_id}</TableCell>
                <TableCell className="font-mono">{order.symbol}</TableCell>
                <TableCell>
                  <Badge variant={sideBadge(order.action)}>{order.action}</Badge>
                </TableCell>
                <TableCell className="text-right font-mono">{order.qty}</TableCell>
                <TableCell>
                  <Badge variant={orderStatusPill(order.status)}>{order.status}</Badge>
                </TableCell>
                <TableCell className="font-mono text-xs">{order.broker_order_id ?? '--'}</TableCell>
                <TableCell className="text-loss text-xs">{order.reject_reason ?? ''}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </StratPanel>
  )
}

function LocalTradeAudit({ orders, loading }: { orders: Order[]; loading: boolean }) {
  const trades = useMemo(() => deriveTrades(orders), [orders])
  const phone = useMediaQuery(PHONE_QUERY)
  if (orders.length === 0 && !loading) return null
  return (
    <StratPanel
      title="Strategy audit records"
      meta="Filled rows recorded by the strategy engine. These are local audit history, not broker confirmation."
      contentClassName="p-0"
    >
      {loading ? (
        <p className="text-text-2 py-6 text-center text-sm">Loading…</p>
      ) : trades.length === 0 ? (
        <p className="text-text-2 py-6 text-center text-sm">No trades yet.</p>
      ) : phone ? (
        <ul>
          {trades.map((trade) => (
            <AuditTradePhoneRow key={trade.order_id} trade={trade} />
          ))}
        </ul>
      ) : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Filled</TableHead>
              <TableHead>Run</TableHead>
              <TableHead>Kind</TableHead>
              <TableHead>Symbol</TableHead>
              <TableHead>Exchange</TableHead>
              <TableHead>Action</TableHead>
              <TableHead className="text-right">Qty</TableHead>
              <TableHead className="text-right">Executed Price</TableHead>
              <TableHead className="text-right">Trade Value</TableHead>
              <TableHead>Order ID</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {trades.map((trade) => (
              <TableRow key={trade.order_id}>
                <TableCell className="text-text-2 font-mono text-xs whitespace-nowrap">
                  {formatIst(trade.filled_at)}
                </TableCell>
                <TableCell className="font-mono text-xs">#{trade.run_id}</TableCell>
                <TableCell>
                  <Badge variant="outline" className="font-mono">
                    {trade.kind}
                  </Badge>
                </TableCell>
                <TableCell className="font-mono">{trade.symbol}</TableCell>
                <TableCell className="font-mono text-xs">{trade.exchange}</TableCell>
                <TableCell>
                  <Badge variant={sideBadge(trade.action)}>{trade.action}</Badge>
                </TableCell>
                <TableCell className="text-right font-mono">{trade.filled_qty}</TableCell>
                <TableCell className="text-right font-mono font-medium">
                  {formatPrice(trade.avg_fill_price)}
                </TableCell>
                <TableCell className="text-right font-mono">
                  {formatPrice(trade.trade_value)}
                </TableCell>
                <TableCell className="text-text-2 font-mono text-xs">
                  {trade.broker_order_id ?? '--'}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </StratPanel>
  )
}

function reconciliationText(row: ReconciledBrokerOrder | ReconciledBrokerTrade): string {
  if (row.reconciliation === 'disagrees') return `Disagrees: ${row.disagreements.join(', ')}`
  if (row.reconciliation === 'ambiguous') return 'Ambiguous local identifier'
  if (row.reconciliation === 'unmatched') return 'Unmatched broker row'
  return 'Matched'
}

/** The quiet band shown while a broker book is being read. */
function BookLoading({ children }: { children: string }) {
  return (
    <div className={cn('border-line border-b py-12 text-center', RULE)}>
      <p aria-live="polite" className="text-text-2 text-sm">
        {children}
      </p>
    </div>
  )
}

/** A notice above the audit rows, on the page's inset. */
function BookNotice({ children }: { children: string }) {
  return (
    <div className="p-3 xl:p-4">
      <Note tone="warning" as="output">
        {children}
      </Note>
    </div>
  )
}

export function OrdersTab({
  strategy,
  orders,
  live,
  lastRunId = null,
  loading,
  active,
}: {
  strategy: Strategy
  orders: Order[]
  live: StrategyLiveState
  lastRunId?: number | null
  loading: boolean
  active: boolean
}) {
  const phone = useMediaQuery(PHONE_QUERY)
  const runId = brokerBookRunId(strategy, live, lastRunId)
  const broker = useBrokerBook(
    strategy.id,
    runId,
    'orderbook',
    fetchStrategyOrderbook,
    strategy.status === 'running',
    active
  )
  const currentOrders = useMemo(
    () => orders.filter((order) => order.run_id === runId),
    [orders, runId]
  )
  const historicalOrders = useMemo(
    () => orders.filter((order) => order.run_id !== runId),
    [orders, runId]
  )
  const reconciled = useMemo(
    () =>
      broker.rows
        ? reconcileBrokerOrders(broker.rows.orders, currentOrders)
        : { confirmed: [], localOnly: currentOrders },
    [broker.rows, currentOrders]
  )
  const orderKeys = useMemo(
    () => rowKeyMap(reconciled.confirmed, (row) => String(row.orderid)),
    [reconciled.confirmed]
  )
  const auditRows =
    !broker.active || broker.unavailable ? orders : [...reconciled.localOnly, ...historicalOrders]

  return (
    <div className="flex flex-col">
      {runId === null ? (
        <BookNotice>
          Broker orderbook was not requested because no strategy run is available. Showing recorded
          strategy audit data, which is not broker confirmation.
        </BookNotice>
      ) : broker.isLoading || loading ? (
        <BookLoading>Loading broker orderbook...</BookLoading>
      ) : broker.unavailable ? (
        <BookNotice>Broker unavailable: showing recorded strategy audit, which may lag.</BookNotice>
      ) : (
        <StratPanel
          title="Broker-confirmed orders"
          meta={`Broker status, quantity and prices are primary. Strategy context is attached only by an exact, unique broker order id. Run ${runId ? `#${runId}` : 'not available'}.`}
          contentClassName="p-0"
        >
          {reconciled.confirmed.length === 0 ? (
            <p aria-live="polite" className="text-text-2 py-6 text-center text-sm">
              Broker reports no orders for run #{runId}.
            </p>
          ) : phone ? (
            <ul>
              {reconciled.confirmed.map((row) => (
                <BrokerOrderPhoneRow key={orderKeys.get(row)} row={row} />
              ))}
            </ul>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Broker time</TableHead>
                  <TableHead>Broker order id</TableHead>
                  <TableHead>Run</TableHead>
                  <TableHead>Leg</TableHead>
                  <TableHead>Kind</TableHead>
                  <TableHead>Symbol</TableHead>
                  <TableHead>Exchange</TableHead>
                  <TableHead>Action</TableHead>
                  <TableHead>Product</TableHead>
                  <TableHead className="text-right">Qty</TableHead>
                  <TableHead className="text-right">Price</TableHead>
                  <TableHead className="text-right">Trigger</TableHead>
                  <TableHead>Broker status</TableHead>
                  <TableHead>Local status/ref</TableHead>
                  <TableHead>Local rejection</TableHead>
                  <TableHead>Reconciliation</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {reconciled.confirmed.map((row) => (
                  <TableRow key={orderKeys.get(row)}>
                    <TableCell className="text-text-2 font-mono text-xs whitespace-nowrap">
                      {row.timestamp ?? 'Unavailable'}
                    </TableCell>
                    <TableCell className="font-mono text-xs">{row.orderid}</TableCell>
                    <TableCell className="font-mono text-xs">
                      {row.run_id === null ? 'Unavailable' : `#${row.run_id}`}
                    </TableCell>
                    <TableCell className="font-mono text-xs">
                      {row.leg_id === null ? 'Unavailable' : row.leg_id}
                    </TableCell>
                    <TableCell>
                      {row.kind ? (
                        <Badge variant="outline" className="font-mono">
                          {row.kind}
                        </Badge>
                      ) : (
                        'Unavailable'
                      )}
                    </TableCell>
                    <TableCell className="font-mono">{row.symbol}</TableCell>
                    <TableCell className="font-mono text-xs">{row.exchange}</TableCell>
                    <TableCell>
                      <Badge variant={sideBadge(row.action)}>{row.action}</Badge>
                    </TableCell>
                    <TableCell className="text-xs">{row.product}</TableCell>
                    <TableCell className="text-right font-mono">
                      {brokerNumber(row.quantity, 0)}
                    </TableCell>
                    <TableCell className="text-right font-mono">
                      {brokerNumber(row.price)}
                    </TableCell>
                    <TableCell className="text-right font-mono">
                      {brokerNumber(row.trigger_price)}
                    </TableCell>
                    <TableCell>
                      <Badge variant={orderStatusPill(row.order_status)}>{row.order_status}</Badge>
                    </TableCell>
                    <TableCell className="text-xs">
                      {row.local_status ?? 'Unavailable'} / {row.position_ref ?? 'Unavailable'}
                    </TableCell>
                    <TableCell className="text-loss text-xs">{row.reject_reason ?? ''}</TableCell>
                    <TableCell className="text-xs">{reconciliationText(row)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </StratPanel>
      )}
      {!broker.isLoading && !loading && <LocalOrderAudit orders={auditRows} />}
    </div>
  )
}

export function TradesTab({
  strategy,
  orders,
  live,
  lastRunId = null,
  loading,
  active,
}: {
  strategy: Strategy
  orders: Order[]
  live: StrategyLiveState
  lastRunId?: number | null
  loading: boolean
  active: boolean
}) {
  const phone = useMediaQuery(PHONE_QUERY)
  const runId = brokerBookRunId(strategy, live, lastRunId)
  const broker = useBrokerBook(
    strategy.id,
    runId,
    'tradebook',
    fetchStrategyTradebook,
    strategy.status === 'running',
    active
  )
  const currentTrades = useMemo(
    () => orders.filter((order) => order.run_id === runId && deriveTrades([order]).length > 0),
    [orders, runId]
  )
  const historicalTrades = useMemo(
    () => orders.filter((order) => order.run_id !== runId && deriveTrades([order]).length > 0),
    [orders, runId]
  )
  const reconciled = useMemo(
    () =>
      broker.rows
        ? reconcileBrokerTrades(broker.rows, currentTrades)
        : { confirmed: [], localOnly: currentTrades },
    [broker.rows, currentTrades]
  )
  const tradeKeys = useMemo(
    () => rowKeyMap(reconciled.confirmed, (row) => `${row.orderid}-${row.timestamp ?? ''}`),
    [reconciled.confirmed]
  )
  const auditRows =
    !broker.active || broker.unavailable
      ? [...currentTrades, ...historicalTrades]
      : [...reconciled.localOnly, ...historicalTrades]

  return (
    <div className="flex flex-col">
      {runId === null ? (
        <BookNotice>
          Broker tradebook was not requested because no strategy run is available. Showing recorded
          strategy audit data, which is not broker confirmation.
        </BookNotice>
      ) : broker.isLoading || loading ? (
        <BookLoading>Loading broker tradebook...</BookLoading>
      ) : broker.unavailable ? (
        <BookNotice>Broker unavailable: showing recorded strategy audit, which may lag.</BookNotice>
      ) : (
        <StratPanel
          title="Broker-confirmed trades"
          meta={`Broker fill quantity, average price and trade value are primary. Run ${runId ? `#${runId}` : 'not available'}.`}
          contentClassName="p-0"
        >
          {reconciled.confirmed.length === 0 ? (
            <p aria-live="polite" className="text-text-2 py-6 text-center text-sm">
              Broker reports no trades for run #{runId}.
            </p>
          ) : phone ? (
            <ul>
              {reconciled.confirmed.map((row) => (
                <BrokerTradePhoneRow key={tradeKeys.get(row)} row={row} />
              ))}
            </ul>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Broker time</TableHead>
                  <TableHead>Broker order id</TableHead>
                  <TableHead>Run</TableHead>
                  <TableHead>Leg</TableHead>
                  <TableHead>Kind</TableHead>
                  <TableHead>Symbol</TableHead>
                  <TableHead>Exchange</TableHead>
                  <TableHead>Action</TableHead>
                  <TableHead>Product</TableHead>
                  <TableHead className="text-right">Qty</TableHead>
                  <TableHead className="text-right">Average price</TableHead>
                  <TableHead className="text-right">Trade value</TableHead>
                  <TableHead>Local status/ref</TableHead>
                  <TableHead>Local rejection</TableHead>
                  <TableHead>Reconciliation</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {reconciled.confirmed.map((row) => (
                  <TableRow key={tradeKeys.get(row)}>
                    <TableCell className="text-text-2 font-mono text-xs whitespace-nowrap">
                      {row.timestamp ?? 'Unavailable'}
                    </TableCell>
                    <TableCell className="font-mono text-xs">{row.orderid}</TableCell>
                    <TableCell className="font-mono text-xs">
                      {row.run_id === null ? 'Unavailable' : `#${row.run_id}`}
                    </TableCell>
                    <TableCell className="font-mono text-xs">
                      {row.leg_id === null ? 'Unavailable' : `Leg ${row.leg_id}`}
                    </TableCell>
                    <TableCell>
                      {row.kind ? (
                        <Badge variant="outline" className="font-mono">
                          {row.kind}
                        </Badge>
                      ) : (
                        'Unavailable'
                      )}
                    </TableCell>
                    <TableCell className="font-mono">{row.symbol}</TableCell>
                    <TableCell className="font-mono text-xs">{row.exchange}</TableCell>
                    <TableCell>
                      <Badge variant={sideBadge(row.action)}>{row.action}</Badge>
                    </TableCell>
                    <TableCell className="text-xs">{row.product}</TableCell>
                    <TableCell className="text-right font-mono">
                      {brokerNumber(row.quantity, 0)}
                    </TableCell>
                    <TableCell className="text-right font-mono">
                      {brokerNumber(row.average_price)}
                    </TableCell>
                    <TableCell className="text-right font-mono">
                      {brokerNumber(row.trade_value)}
                    </TableCell>
                    <TableCell className="text-xs">
                      {row.local_status ?? 'Unavailable'} / {row.position_ref ?? 'Unavailable'}
                    </TableCell>
                    <TableCell className="text-loss text-xs">{row.reject_reason ?? ''}</TableCell>
                    <TableCell className="text-xs">{reconciliationText(row)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </StratPanel>
      )}
      {!broker.isLoading && !loading && <LocalTradeAudit orders={auditRows} loading={false} />}
    </div>
  )
}
