import { Activity, Briefcase, Calendar, type LucideIcon, Package } from 'lucide-react'
import type { ReactNode } from 'react'
import { Badge } from '@/components/ui/badge'
import { EmptyState } from '@/components/ui/empty-state'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { cn } from '@/lib/utils'
import {
  type DailyPnL,
  getPnLColor,
  type Holding,
  type Money,
  type Position,
  type Trade,
} from './pnlTypes'
import { FIGURE, INSET } from './sandboxLook'

/** A code such as NSE or MIS: a neutral mono tag. */
function CodeTag({ children }: { children: ReactNode }) {
  return (
    <Badge variant="secondary" className="font-mono">
      {children}
    </Badge>
  )
}

/** BUY and SELL are sides, so they take the side tones. */
function SideTag({ action }: { action: string }) {
  return (
    <Badge
      variant={action === 'BUY' ? 'buy' : 'sell'}
      className={cn('font-mono', action === 'BUY' ? 'bg-buy text-on-fill' : 'bg-sell text-on-fill')}
    >
      {action}
    </Badge>
  )
}

interface Fact {
  label: string
  value: ReactNode
  className?: string
}

/**
 * A phone list row: a lead and its key figure, then the other columns as
 * labelled facts. A fact too wide for its half drops its figure under its label,
 * whole, rather than running into the next column.
 */
function ListRow({ lead, aside, facts }: { lead: ReactNode; aside: ReactNode; facts: Fact[] }) {
  return (
    <li className={cn('border-grid flex flex-col gap-1.5 border-b py-3', INSET)}>
      <div className="flex items-center justify-between gap-3">
        <div className="flex min-w-0 flex-wrap items-center gap-x-1.5 gap-y-1">{lead}</div>
        <div className="shrink-0 text-right">{aside}</div>
      </div>
      <dl className="grid grid-cols-[auto_auto] justify-between gap-x-4 gap-y-1 text-xs leading-4">
        {facts.map((fact, index) => (
          <div
            key={fact.label}
            className={cn(
              'flex min-w-0 flex-wrap items-baseline gap-x-1.5',
              index % 2 === 1 && 'justify-end'
            )}
          >
            <dt className="text-text-2 whitespace-nowrap">{fact.label}</dt>
            <dd className={cn(FIGURE, 'whitespace-nowrap', fact.className)}>{fact.value}</dd>
          </div>
        ))}
      </dl>
    </li>
  )
}

/** The row's key figure at the right, under its column's name, as the table heads it. */
function KeyFigure({
  label,
  value,
  className,
}: {
  label: string
  value: ReactNode
  className?: string
}) {
  return (
    <span className="text-sm">
      <span className="text-text-2 pr-1.5 text-xs">{label}</span>
      <span className={cn(FIGURE, className)}>{value}</span>
    </span>
  )
}

/** A symbol in a list row's lead: it wraps rather than losing characters to an ellipsis. */
const LEAD_SYMBOL = cn(FIGURE, 'min-w-0 text-sm font-medium [overflow-wrap:anywhere]')

/** A view with no rows: the source's own words under the view's icon. */
function EmptyView({
  icon,
  title,
  description = '',
}: {
  icon: LucideIcon
  title: string
  description?: string
}) {
  return (
    <div className="py-8">
      <EmptyState icon={icon} title={title} description={description} titleAs="p" />
    </div>
  )
}

interface ViewProps<Row> {
  /** The view's rows as the server sent them. */
  rows: Row[] | undefined
  money: Money
  /** A phone lists one row per entry in place of the table. */
  phone: boolean
}

export function DailyView({ rows, money, phone }: ViewProps<DailyPnL>) {
  return rows && rows.length > 0 ? (
    phone ? (
      <ul>
        {rows.map((day) => (
          <ListRow
            key={day.date}
            lead={<span className={cn(FIGURE, 'text-base font-medium')}>{day.date}</span>}
            aside={
              <KeyFigure
                label="Net MTM"
                value={money(day.net_mtm ?? day.total_mtm)}
                className={cn('font-medium', getPnLColor(day.net_mtm ?? day.total_mtm))}
              />
            }
            facts={[
              {
                label: 'Realized P&L',
                value: money(day.realized_pnl),
                className: getPnLColor(day.realized_pnl),
              },
              {
                label: 'Total MTM',
                value: money(day.total_mtm),
                className: getPnLColor(day.total_mtm),
              },
              {
                label: 'Positions MTM',
                value: money(day.positions_unrealized),
                className: getPnLColor(day.positions_unrealized),
              },
              {
                label: 'Holdings MTM',
                value: money(day.holdings_unrealized),
                className: getPnLColor(day.holdings_unrealized),
              },
              {
                label: 'Total Unrealized',
                value: money(day.total_unrealized),
                className: getPnLColor(day.total_unrealized),
              },
              { label: 'Charges', value: money(day.charges) },
              { label: 'Portfolio Value', value: money(day.portfolio_value) },
            ]}
          />
        ))}
      </ul>
    ) : (
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Date</TableHead>
            <TableHead className="text-right">Realized P&L</TableHead>
            <TableHead className="text-right">Positions MTM</TableHead>
            <TableHead className="text-right">Holdings MTM</TableHead>
            <TableHead className="text-right">Total Unrealized</TableHead>
            <TableHead className="text-right">Total MTM</TableHead>
            <TableHead className="text-right">Charges</TableHead>
            <TableHead className="text-right">Net MTM</TableHead>
            <TableHead className="text-right">Portfolio Value</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody className={cn(FIGURE, 'text-[13px] xl:text-sm')}>
          {rows.map((day) => (
            // One row per date: the table is unique on user and date.
            <TableRow key={day.date}>
              <TableCell>{day.date}</TableCell>
              <TableCell className={cn('text-right', getPnLColor(day.realized_pnl))}>
                {money(day.realized_pnl)}
              </TableCell>
              <TableCell className={cn('text-right', getPnLColor(day.positions_unrealized))}>
                {money(day.positions_unrealized)}
              </TableCell>
              <TableCell className={cn('text-right', getPnLColor(day.holdings_unrealized))}>
                {money(day.holdings_unrealized)}
              </TableCell>
              <TableCell className={cn('text-right', getPnLColor(day.total_unrealized))}>
                {money(day.total_unrealized)}
              </TableCell>
              <TableCell className={cn('text-right font-semibold', getPnLColor(day.total_mtm))}>
                {money(day.total_mtm)}
              </TableCell>
              <TableCell className="text-right">{money(day.charges)}</TableCell>
              <TableCell
                className={cn(
                  'text-right font-semibold',
                  getPnLColor(day.net_mtm ?? day.total_mtm)
                )}
              >
                {money(day.net_mtm ?? day.total_mtm)}
              </TableCell>
              <TableCell className="text-right">{money(day.portfolio_value)}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    )
  ) : (
    <EmptyView
      icon={Calendar}
      title="No daily P&L data yet. Snapshots are captured at 23:59 IST daily."
      description="Start trading to see your date-wise P&L history."
    />
  )
}

export function PositionsView({ rows, money, phone }: ViewProps<Position>) {
  return rows && rows.length > 0 ? (
    phone ? (
      <ul>
        {rows.map((pos) => (
          <ListRow
            key={`${pos.symbol}:${pos.exchange}:${pos.product}`}
            lead={
              <>
                <span className={LEAD_SYMBOL}>{pos.symbol}</span>
                <CodeTag>{pos.exchange}</CodeTag>
                <CodeTag>{pos.product}</CodeTag>
              </>
            }
            aside={
              <KeyFigure
                label="All-Time P&L"
                value={money(pos.all_time_realized_pnl)}
                className={cn('font-medium', getPnLColor(pos.all_time_realized_pnl))}
              />
            }
            facts={[
              { label: 'Qty', value: pos.quantity },
              {
                label: 'Status',
                value: (
                  <Badge variant={pos.status === 'Open' ? 'status-working' : 'status-off'}>
                    {pos.status}
                  </Badge>
                ),
              },
              { label: 'Avg Price', value: money(pos.average_price) },
              { label: 'LTP', value: money(pos.ltp) },
              {
                label: "Today's P&L",
                value: money(pos.today_realized_pnl),
                className: getPnLColor(pos.today_realized_pnl),
              },
              { label: 'Last Updated', value: pos.updated_at, className: 'text-text-2' },
            ]}
          />
        ))}
      </ul>
    ) : (
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Symbol</TableHead>
            <TableHead>Exchange</TableHead>
            <TableHead>Product</TableHead>
            <TableHead className="text-right">Qty</TableHead>
            <TableHead className="text-right">Avg Price</TableHead>
            <TableHead className="text-right">LTP</TableHead>
            <TableHead className="text-right">Today's P&L</TableHead>
            <TableHead className="text-right">All-Time P&L</TableHead>
            <TableHead>Status</TableHead>
            <TableHead>Last Updated</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody className={cn(FIGURE, 'text-[13px] xl:text-sm')}>
          {rows.map((pos) => (
            // Unique on symbol, exchange and product (unique_position).
            <TableRow key={`${pos.symbol}:${pos.exchange}:${pos.product}`}>
              <TableCell className="font-medium">{pos.symbol}</TableCell>
              <TableCell>
                <CodeTag>{pos.exchange}</CodeTag>
              </TableCell>
              <TableCell>
                <CodeTag>{pos.product}</CodeTag>
              </TableCell>
              <TableCell className="text-right">{pos.quantity}</TableCell>
              <TableCell className="text-right">{money(pos.average_price)}</TableCell>
              <TableCell className="text-right">{money(pos.ltp)}</TableCell>
              <TableCell className={cn('text-right', getPnLColor(pos.today_realized_pnl))}>
                {money(pos.today_realized_pnl)}
              </TableCell>
              <TableCell className={cn('text-right', getPnLColor(pos.all_time_realized_pnl))}>
                {money(pos.all_time_realized_pnl)}
              </TableCell>
              <TableCell className="font-sans">
                <Badge variant={pos.status === 'Open' ? 'status-working' : 'status-off'}>
                  {pos.status}
                </Badge>
              </TableCell>
              <TableCell className="text-text-2 text-xs">{pos.updated_at}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    )
  ) : (
    <EmptyView
      icon={Briefcase}
      title="No positions found. Start trading to see your P&L history."
    />
  )
}

export function HoldingsView({ rows, money, phone }: ViewProps<Holding>) {
  return rows && rows.length > 0 ? (
    phone ? (
      <ul>
        {rows.map((holding) => (
          <ListRow
            key={`${holding.symbol}:${holding.exchange}`}
            lead={
              <>
                <span className={LEAD_SYMBOL}>{holding.symbol}</span>
                <CodeTag>{holding.exchange}</CodeTag>
              </>
            }
            aside={
              <KeyFigure
                label="Unrealized P&L"
                value={money(holding.unrealized_pnl)}
                className={cn('font-medium', getPnLColor(holding.unrealized_pnl))}
              />
            }
            facts={[
              { label: 'Qty', value: holding.quantity },
              {
                label: 'P&L %',
                value: `${money(holding.pnl_percent)}%`,
                className: getPnLColor(holding.pnl_percent),
              },
              { label: 'Avg Price', value: money(holding.average_price) },
              { label: 'LTP', value: money(holding.ltp) },
              { label: 'Settlement Date', value: holding.settlement_date },
            ]}
          />
        ))}
      </ul>
    ) : (
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Symbol</TableHead>
            <TableHead>Exchange</TableHead>
            <TableHead className="text-right">Qty</TableHead>
            <TableHead className="text-right">Avg Price</TableHead>
            <TableHead className="text-right">LTP</TableHead>
            <TableHead className="text-right">Unrealized P&L</TableHead>
            <TableHead className="text-right">P&L %</TableHead>
            <TableHead>Settlement Date</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody className={cn(FIGURE, 'text-[13px] xl:text-sm')}>
          {rows.map((holding) => (
            // Unique on symbol and exchange (unique_holding).
            <TableRow key={`${holding.symbol}:${holding.exchange}`}>
              <TableCell className="font-medium">{holding.symbol}</TableCell>
              <TableCell>
                <CodeTag>{holding.exchange}</CodeTag>
              </TableCell>
              <TableCell className="text-right">{holding.quantity}</TableCell>
              <TableCell className="text-right">{money(holding.average_price)}</TableCell>
              <TableCell className="text-right">{money(holding.ltp)}</TableCell>
              <TableCell className={cn('text-right', getPnLColor(holding.unrealized_pnl))}>
                {money(holding.unrealized_pnl)}
              </TableCell>
              <TableCell className={cn('text-right', getPnLColor(holding.pnl_percent))}>
                {money(holding.pnl_percent)}%
              </TableCell>
              <TableCell className="text-text-2 text-xs">{holding.settlement_date}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    )
  ) : (
    <EmptyView
      icon={Package}
      title="No holdings found. CNC positions settle to holdings after T+1."
    />
  )
}

export function TradesView({ rows, money, phone }: ViewProps<Trade>) {
  return rows && rows.length > 0 ? (
    phone ? (
      <ul>
        {rows.map((trade) => (
          <ListRow
            key={trade.tradeid}
            lead={
              <>
                <span className={LEAD_SYMBOL}>{trade.symbol}</span>
                <CodeTag>{trade.exchange}</CodeTag>
                <CodeTag>{trade.product}</CodeTag>
              </>
            }
            aside={<KeyFigure label="Price" value={money(trade.price)} />}
            facts={[
              { label: 'Action', value: <SideTag action={trade.action} /> },
              { label: 'Qty', value: trade.quantity },
              { label: 'Charges', value: money(trade.charges) },
              {
                label: 'Trade ID',
                value: `${trade.tradeid.slice(0, 12)}...`,
                className: 'text-text-2',
              },
              { label: 'Timestamp', value: trade.timestamp, className: 'text-text-2' },
            ]}
          />
        ))}
      </ul>
    ) : (
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Trade ID</TableHead>
            <TableHead>Symbol</TableHead>
            <TableHead>Exchange</TableHead>
            <TableHead>Action</TableHead>
            <TableHead className="text-right">Qty</TableHead>
            <TableHead className="text-right">Price</TableHead>
            <TableHead className="text-right">Charges</TableHead>
            <TableHead>Product</TableHead>
            <TableHead>Timestamp</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody className={cn(FIGURE, 'text-[13px] xl:text-sm')}>
          {rows.map((trade) => (
            <TableRow key={trade.tradeid}>
              <TableCell className="text-text-2 text-xs">{trade.tradeid.slice(0, 12)}...</TableCell>
              <TableCell className="font-medium">{trade.symbol}</TableCell>
              <TableCell>
                <CodeTag>{trade.exchange}</CodeTag>
              </TableCell>
              <TableCell>
                <SideTag action={trade.action} />
              </TableCell>
              <TableCell className="text-right">{trade.quantity}</TableCell>
              <TableCell className="text-right">{money(trade.price)}</TableCell>
              <TableCell className="text-right">{money(trade.charges)}</TableCell>
              <TableCell>
                <CodeTag>{trade.product}</CodeTag>
              </TableCell>
              <TableCell className="text-text-2 text-xs">{trade.timestamp}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    )
  ) : (
    <EmptyView icon={Activity} title="No trades found. Start trading to see your trade history." />
  )
}
