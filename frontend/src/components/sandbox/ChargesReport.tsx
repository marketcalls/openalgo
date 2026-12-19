import { useQuery } from '@tanstack/react-query'
import { CircleAlert, Download, Loader2, Receipt } from 'lucide-react'
import { type ReactNode, useState } from 'react'
import {
  type ChargeBreakdown,
  type ChargeMarket,
  type CostReport,
  chargesErrorMessage,
  costReportExportUrl,
  costReportKey,
  sandboxChargesApi,
} from '@/api/sandbox-charges'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { EmptyState } from '@/components/ui/empty-state'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { type ChargeLine, chargeLinesFor, type Money } from '@/lib/sandboxCharges'
import { cn } from '@/lib/utils'
import { SandboxPanelHead, WrappingFigure } from './SandboxParts'
import { FIGURE, INSET, MICRO, RULE } from './sandboxLook'

/** Today's date in the browser's own timezone, as the date input wants it. */
function isoDate(date: Date): string {
  const month = String(date.getMonth() + 1).padStart(2, '0')
  const day = String(date.getDate()).padStart(2, '0')
  return `${date.getFullYear()}-${month}-${day}`
}

function defaultRange(): { from: string; to: string } {
  const to = new Date()
  const from = new Date(to)
  from.setDate(from.getDate() - 29)
  return { from: isoDate(from), to: isoDate(to) }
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

/**
 * A phone list row: a lead and its total, an optional unlabelled line under the
 * lead, then the other columns as labelled figures.
 */
function ListRow({
  lead,
  total,
  sub,
  facts,
}: {
  lead: ReactNode
  total: string
  sub?: ReactNode
  facts: { label: string; value: ReactNode }[]
}) {
  return (
    <li className={cn('border-grid flex flex-col gap-1 border-b py-3', INSET)}>
      <div className="flex items-center justify-between gap-3">
        <div className="flex min-w-0 flex-wrap items-center gap-x-1.5 gap-y-1">{lead}</div>
        <div className="shrink-0 text-sm">
          <span className="text-text-2 pr-1.5 text-xs">Total</span>
          <span className={cn(FIGURE, 'font-medium')}>{total}</span>
        </div>
      </div>
      {sub ? <div className="text-text-2 text-xs leading-4">{sub}</div> : null}
      <dl className="flex flex-wrap gap-x-3 gap-y-0.5 text-xs leading-4">
        {facts.map((fact) => (
          <div key={fact.label} className="flex items-baseline gap-1">
            <dt className="text-text-2 whitespace-nowrap">{fact.label}</dt>
            <dd className={cn(FIGURE, 'whitespace-nowrap')}>{fact.value}</dd>
          </div>
        ))}
      </dl>
    </li>
  )
}

export function ReportTab({
  money,
  market,
  phone,
}: {
  money: Money
  market: ChargeMarket
  /** A phone lists the buckets and trades as rows in place of tables. */
  phone: boolean
}) {
  const crypto = market === 'crypto'
  const lines = chargeLinesFor(market)
  const [typed, setTyped] = useState(defaultRange)
  const [range, setRange] = useState(typed)
  const report = useQuery({
    queryKey: costReportKey(range.from, range.to),
    queryFn: () => sandboxChargesApi.report(range.from, range.to),
  })

  const data: CostReport | undefined = report.data
  const statutory = data ? data.totals.total_charges - data.totals.brokerage : 0
  const share =
    data && data.totals.turnover > 0
      ? `${((data.totals.total_charges / data.totals.turnover) * 100).toFixed(3)}% of turnover`
      : 'No turnover'

  const exportDisabled = !data || data.trades_total === 0
  const exportReport = () => {
    window.location.href = costReportExportUrl(range.from, range.to)
  }

  return (
    <div className="flex flex-col">
      <div
        className={cn(
          'flex flex-wrap items-end gap-x-4 gap-y-2 border-b py-3 md:items-center md:py-2.5',
          RULE,
          INSET
        )}
      >
        <div className="grid min-w-0 flex-1 grid-cols-2 gap-2 md:flex md:flex-none md:items-center md:gap-4">
          <div className="flex min-w-0 flex-col gap-1 md:flex-row md:items-center md:gap-2">
            <Label htmlFor="report-from">From</Label>
            <Input
              id="report-from"
              type="date"
              value={typed.from}
              max={typed.to}
              onChange={(event) =>
                setTyped((current) => ({ ...current, from: event.target.value }))
              }
              className={cn(FIGURE, 'h-11 md:h-9 md:w-40 xl:h-8')}
            />
          </div>
          <div className="flex min-w-0 flex-col gap-1 md:flex-row md:items-center md:gap-2">
            <Label htmlFor="report-to">To</Label>
            <Input
              id="report-to"
              type="date"
              value={typed.to}
              min={typed.from}
              onChange={(event) => setTyped((current) => ({ ...current, to: event.target.value }))}
              className={cn(FIGURE, 'h-11 md:h-9 md:w-40 xl:h-8')}
            />
          </div>
        </div>
        <div className="flex w-full items-center gap-2 md:contents">
          <Button
            onClick={() => setRange(typed)}
            disabled={!typed.from || !typed.to}
            className="h-11 flex-1 md:h-9 md:flex-none xl:h-8"
          >
            Show
          </Button>
          {phone ? (
            <Button
              variant="ghost"
              size="icon-touch"
              aria-label="Export CSV"
              disabled={exportDisabled}
              onClick={exportReport}
            >
              <Download />
            </Button>
          ) : (
            <Button
              variant="outline"
              disabled={exportDisabled}
              onClick={exportReport}
              className="ml-auto md:h-9 xl:h-8"
            >
              <Download />
              Export CSV
            </Button>
          )}
        </div>
      </div>

      {report.isLoading && (
        <div className="text-text-2 flex items-center justify-center gap-2 py-16 text-sm">
          <Loader2 className="size-4 animate-spin" />
          Loading transaction costs
        </div>
      )}

      {report.isError && (
        <div className={cn('py-3', INSET)}>
          <Alert variant="destructive">
            <CircleAlert />
            <AlertDescription>
              {chargesErrorMessage(report.error, 'The report could not be loaded.')}
            </AlertDescription>
          </Alert>
        </div>
      )}

      {data && data.trades_total === 0 && (
        <div className="py-8">
          <EmptyState
            icon={Receipt}
            title="No sandbox trades between these dates."
            description="Charges are recorded on each trade as it fills, from the release that introduced them."
            titleAs="p"
          />
        </div>
      )}

      {data && data.trades_total > 0 && (
        <>
          {/* The last column's right rule and the last row's bottom rule are clipped. */}
          <div className={cn('overflow-hidden border-b', RULE)}>
            {/* Indian: one, two and two on a phone; three over two on a tablet (a six-track
                grid, so the second row's two cells share it evenly); five across from 1280. */}
            <div
              className={cn(
                '-mr-px -mb-px grid grid-cols-2',
                crypto ? 'md:grid-cols-3' : 'md:grid-cols-6 xl:grid-cols-5'
              )}
            >
              <SummaryCell
                label={crypto ? 'Total fees' : 'Total charges'}
                value={money(data.totals.total_charges)}
                note={share}
                strong
                className={cn('col-span-2', crypto ? 'md:col-span-1' : 'xl:col-span-1')}
              />
              {!crypto && (
                <SummaryCell
                  label="Brokerage"
                  value={money(data.totals.brokerage)}
                  className="md:col-span-2 xl:col-span-1"
                />
              )}
              {!crypto && (
                <SummaryCell
                  label="Statutory charges"
                  value={money(statutory)}
                  className="md:col-span-2 xl:col-span-1"
                />
              )}
              <SummaryCell
                label="Turnover"
                value={money(data.totals.turnover)}
                className={cn(!crypto && 'md:col-span-3 xl:col-span-1')}
              />
              <SummaryCell
                label="Trades"
                value={String(data.totals.trades)}
                className={cn(!crypto && 'md:col-span-3 xl:col-span-1')}
              />
            </div>
          </div>

          <div className={cn('grid', crypto && 'xl:grid-cols-2')}>
            <div className="min-w-0">
              <SandboxPanelHead title="By segment" />
              <CostTable
                first="Segment"
                rows={data.by_segment.map((bucket) => ({ ...bucket, name: bucket.label }))}
                totals={data.totals}
                lines={lines}
                money={money}
                phone={phone}
              />
            </div>
            <div className={cn('min-w-0', crypto && 'xl:border-l', RULE)}>
              <SandboxPanelHead title="By day" />
              <CostTable
                first="Date"
                rows={data.by_day.map((bucket) => ({ ...bucket, name: bucket.date }))}
                totals={data.totals}
                lines={lines}
                money={money}
                phone={phone}
              />
            </div>
          </div>

          <div>
            <SandboxPanelHead
              title="Trades"
              meta={
                data.trades_listed < data.trades_total
                  ? `The latest ${data.trades_listed} of ${data.trades_total} trades. The totals above cover all of them, and the CSV lists every one.`
                  : `All ${data.trades_total} trades in this range, latest first.`
              }
            />
            {phone ? (
              <ul>
                {data.trades.map((trade) => (
                  <ListRow
                    key={trade.tradeid}
                    lead={
                      <>
                        <span
                          className={cn(
                            FIGURE,
                            'min-w-0 text-sm font-medium [overflow-wrap:anywhere]'
                          )}
                        >
                          {trade.symbol}
                        </span>
                        <SideTag action={trade.action} />
                      </>
                    }
                    total={money(trade.total_charges)}
                    sub={`${trade.exchange} ${trade.product}, ${trade.segment_label}`}
                    facts={[
                      { label: 'Time', value: trade.timestamp },
                      { label: 'Qty', value: trade.quantity },
                      { label: 'Price', value: money(trade.price) },
                      { label: 'Turnover', value: money(trade.turnover) },
                      ...lines.map((line) => ({
                        label: line.short,
                        value: money(trade[line.key]),
                      })),
                    ]}
                  />
                ))}
              </ul>
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Time</TableHead>
                    <TableHead>Symbol</TableHead>
                    <TableHead>Action</TableHead>
                    <TableHead className="text-right">Qty</TableHead>
                    <TableHead className="text-right">Price</TableHead>
                    <TableHead className="text-right">Turnover</TableHead>
                    {lines.map((line) => (
                      <TableHead key={line.key} className="text-right">
                        {line.short}
                      </TableHead>
                    ))}
                    <TableHead className="text-right">Total</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody className={cn(FIGURE, 'text-[13px] xl:text-sm')}>
                  {data.trades.map((trade) => (
                    <TableRow key={trade.tradeid}>
                      <TableCell className="text-text-2 text-xs">{trade.timestamp}</TableCell>
                      <TableCell>
                        <div className="font-medium">{trade.symbol}</div>
                        <div className="text-text-2 font-sans text-xs">
                          {trade.exchange} {trade.product}, {trade.segment_label}
                        </div>
                      </TableCell>
                      <TableCell>
                        <SideTag action={trade.action} />
                      </TableCell>
                      <TableCell className="text-right">{trade.quantity}</TableCell>
                      <TableCell className="text-right">{money(trade.price)}</TableCell>
                      <TableCell className="text-right">{money(trade.turnover)}</TableCell>
                      {lines.map((line) => (
                        <TableCell key={line.key} className="text-right">
                          {money(trade[line.key])}
                        </TableCell>
                      ))}
                      <TableCell className="text-right font-semibold">
                        {money(trade.total_charges)}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </div>
        </>
      )}
    </div>
  )
}

/**
 * A figure of the summary strip. Its label, value and note share one parent. A
 * figure too wide for its cell wraps rather than hiding digits behind an ellipsis.
 */
function SummaryCell({
  label,
  value,
  note,
  strong,
  className,
}: {
  label: string
  value: string
  note?: string
  strong?: boolean
  /** The cell's span on the strip's grid. */
  className?: string
}) {
  return (
    <div
      className={cn(
        'flex min-w-0 flex-col gap-1 border-r border-b px-3 py-3 xl:px-4',
        RULE,
        className
      )}
    >
      <div className={MICRO}>{label}</div>
      <div
        className={cn(
          FIGURE,
          'font-medium [overflow-wrap:anywhere]',
          strong ? 'text-2xl leading-8 xl:text-[28px] xl:leading-9' : 'text-xl leading-7'
        )}
      >
        <WrappingFigure text={value} />
      </div>
      {note && <div className="text-text-3 text-xs leading-4">{note}</div>}
    </div>
  )
}

interface CostRow extends ChargeBreakdown {
  name: string
  trades: number
  turnover: number
}

function CostTable({
  first,
  rows,
  totals,
  lines,
  money,
  phone,
}: {
  first: string
  rows: CostRow[]
  totals: ChargeBreakdown & { trades: number; turnover: number }
  /** The lines of the market the account is on. */
  lines: ChargeLine[]
  money: Money
  phone: boolean
}) {
  if (phone) {
    const facts = (row: ChargeBreakdown & { trades: number; turnover: number }) => [
      { label: 'Trades', value: row.trades },
      { label: 'Turnover', value: money(row.turnover) },
      ...lines.map((line) => ({ label: line.short, value: money(row[line.key]) })),
    ]
    return (
      <ul>
        {rows.map((row) => (
          <ListRow
            key={row.name}
            lead={<span className="text-sm font-medium">{row.name}</span>}
            total={money(row.total_charges)}
            facts={facts(row)}
          />
        ))}
        <ListRow
          lead={<span className="text-sm font-medium">Total</span>}
          total={money(totals.total_charges)}
          facts={facts(totals)}
        />
      </ul>
    )
  }
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>{first}</TableHead>
          <TableHead className="text-right">Trades</TableHead>
          <TableHead className="text-right">Turnover</TableHead>
          {lines.map((line) => (
            <TableHead key={line.key} className="text-right">
              {line.short}
            </TableHead>
          ))}
          <TableHead className="text-right">Total</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody className={cn(FIGURE, 'text-[13px] xl:text-sm')}>
        {rows.map((row) => (
          <TableRow key={row.name}>
            <TableCell className={cn(first === 'Segment' && 'font-sans')}>{row.name}</TableCell>
            <TableCell className="text-right">{row.trades}</TableCell>
            <TableCell className="text-right">{money(row.turnover)}</TableCell>
            {lines.map((line) => (
              <TableCell key={line.key} className="text-right">
                {money(row[line.key])}
              </TableCell>
            ))}
            <TableCell className="text-right font-semibold">{money(row.total_charges)}</TableCell>
          </TableRow>
        ))}
        <TableRow className="bg-raised hover:bg-raised font-medium">
          <TableCell className="font-sans">Total</TableCell>
          <TableCell className="text-right">{totals.trades}</TableCell>
          <TableCell className="text-right">{money(totals.turnover)}</TableCell>
          {lines.map((line) => (
            <TableCell key={line.key} className="text-right">
              {money(totals[line.key])}
            </TableCell>
          ))}
          <TableCell className="text-right">{money(totals.total_charges)}</TableCell>
        </TableRow>
      </TableBody>
    </Table>
  )
}
