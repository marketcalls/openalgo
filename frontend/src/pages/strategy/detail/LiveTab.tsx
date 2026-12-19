import type { ReactNode } from 'react'
import type { StrategyLiveState } from '@/api/strategy_module'
import { RowFigure, StratPanel } from '@/components/strategy-module/StrategyParts'
import {
  legStatePill,
  liveStatusPill,
  MICRO,
  sideBadge,
} from '@/components/strategy-module/strategyLook'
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
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { PHONE_QUERY } from '@/lib/breakpoints'
import { cn } from '@/lib/utils'
import {
  favorablePeakPoints,
  formatIst,
  formatLivePnl,
  formatPnl,
  formatPrice,
  type Leg,
  type LegState,
  type Order,
  pnlToneClass,
  type Run,
  type Strategy,
} from '@/types/strategy_module'
import { liveStatusHint, liveStatusLabel, STAT_CELL } from './detailFormat'
import { PhoneRow, RowSymbol } from './detailParts'

// Below 768 each leg is a list row, so MTM and Close leg are on screen
// without a sideways scroll through twelve columns.

/**
 * A leg's trailing stop, as three readings rather than one number: whether it
 * has started trailing, where it starts, and how far the leg has moved towards
 * that. The middle number is the one an operator watches; the stop price alone
 * does not say whether it is going to move.
 */
function TrailCell({ leg, live }: { leg: Leg; live: LegState | undefined }) {
  const trailX = leg.trail?.x ?? 0
  const trailY = leg.trail?.y ?? 0
  if (!trailX || trailX <= 0) return <span className="text-text-3">--</span>

  // The unit the leg is configured in. Printing "pts" on a percent leg
  // described a 2 percent stop as a two rupee one, so the label follows the
  // leg. The two numbers beside it then have to follow as well: `trail.x` is
  // stored in the leg's own unit, while `favorablePeakPoints` always returns
  // price points, so on a percent leg they are not the same quantity and
  // labelling both "%" would be its own lie.
  const percent = (leg.risk_unit ?? 'points') === 'percent'
  const unit = percent ? '%' : 'pts'

  const entry = live?.entry_avg ?? null
  const peakPts = live ? favorablePeakPoints(live) : 0
  const armed = Boolean(live?.trail_active)
  const effectiveSl = live?.effective_sl ?? null

  // A percent trail starts a percentage of entry away, not that many rupees.
  // Both the starting price and the progress toward it need converting, and
  // neither can be shown at all until a fill gives us an entry to measure
  // against, which is the same rule risk_adapter applies.
  const armDistance = percent ? (entry ? (entry * trailX) / 100 : null) : trailX
  const armPrice =
    entry && armDistance != null
      ? leg.position === 'B'
        ? entry + armDistance
        : entry - armDistance
      : null
  const peakShown = percent ? (entry ? (peakPts / entry) * 100 : null) : peakPts

  return (
    <div className="flex flex-col items-end gap-0.5 leading-tight">
      {armed ? (
        <>
          <span className="text-warning">
            trailing{effectiveSl != null && ` @ ${effectiveSl.toFixed(2)}`}
          </span>
          <span className="text-text-3 text-xs">peak +{peakPts.toFixed(2)} pts</span>
        </>
      ) : (
        <>
          {armPrice != null ? (
            <span className="text-text-2">trails from {armPrice.toFixed(2)}</span>
          ) : (
            <span className="text-text-2">trail pending</span>
          )}
          <span className="text-text-3 text-xs">
            {peakShown != null ? peakShown.toFixed(2) : '--'} / {trailX} {unit}
            {trailY > 0 && ` · step ${trailY}`}
          </span>
        </>
      )}
    </div>
  )
}

/** What a phone leg row shows: the same fields as the legs table. */
interface LegRowView {
  leg: Leg
  legLive: LegState | undefined
  state: string
  symbol: string
  qty: number | string
  qtyUnit: string | null
  position: string
  mtm: number | undefined
}

/**
 * A leg as a phone row: number, symbol, side and MTM; then the fills and
 * stops; then the trail; then its state, why Close leg is unavailable when it
 * is (a phone cannot hover for the title), and Close leg.
 */
function LegPhoneRow({
  row,
  reason,
  action,
}: {
  row: LegRowView
  reason: string | undefined
  action: ReactNode
}) {
  return (
    <PhoneRow
      title={
        <>
          <span className="text-text-3 font-mono text-xs">#{row.leg.id}</span>
          <RowSymbol>{row.symbol}</RowSymbol>
          <Badge variant={sideBadge(row.position)}>{row.position}</Badge>
        </>
      }
      aside={
        <span
          className={cn(
            'text-foreground font-mono text-sm leading-5 font-medium',
            pnlToneClass(row.mtm)
          )}
        >
          {formatLivePnl(row.mtm)}
        </span>
      }
    >
      <div className="text-text-3 flex flex-wrap gap-x-4 gap-y-1 text-xs leading-4">
        <RowFigure
          label="Qty"
          value={
            <>
              {row.qty}
              {row.qtyUnit && <span className="text-text-3 ml-1">{row.qtyUnit}</span>}
            </>
          }
        />
        <RowFigure label="Entry" value={formatPrice(row.legLive?.entry_avg)} />
        <RowFigure label="LTP" value={formatPrice(row.legLive?.ltp)} />
      </div>
      <div className="text-text-3 flex flex-wrap gap-x-4 gap-y-1 text-xs leading-4">
        <RowFigure
          label="Eff. SL"
          value={
            <>
              {formatPrice(row.legLive?.effective_sl)}
              {Boolean(row.legLive?.trail_active) && (
                <span className="text-warning ml-1">(trail)</span>
              )}
            </>
          }
        />
        <RowFigure label="Eff. Tgt" value={formatPrice(row.legLive?.effective_target)} />
      </div>
      <div className="text-text-3 flex items-start gap-2 text-xs leading-4">
        <span>Trail</span>
        <span className="font-mono [&>div]:items-start">
          <TrailCell leg={row.leg} live={row.legLive} />
        </span>
      </div>
      <div className="flex items-center justify-between gap-3 pt-1">
        <span className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
          <Badge variant={legStatePill(row.state)}>{row.state}</Badge>
          {reason && <span className="text-text-2 text-xs leading-4">{reason}</span>}
        </span>
        {action}
      </div>
    </PhoneRow>
  )
}

export function LiveTab({
  strategy,
  orders,
  live,
  lastRun,
  closingLegId,
  onCloseLeg,
}: {
  strategy: Strategy
  orders: Order[]
  live: StrategyLiveState
  /** The most recent run, so a stopped strategy still shows its last result. */
  lastRun: Run | null
  closingLegId: number | null
  onCloseLeg: (legId: number) => void
}) {
  const phone = useMediaQuery(PHONE_QUERY)
  const isRunning = strategy.status === 'running'
  const isStopped = strategy.status === 'stopped'

  // The REST fallback for a leg that has no live state yet. Scoped to the
  // current run: without that filter an exit from a previous run marks the leg
  // closed and the Close leg button stays disabled on a leg that is open.
  const currentRunOrders = strategy.current_run_id
    ? orders.filter(
        (order) =>
          order.run_id === strategy.current_run_id &&
          (order.kind === 'entry' || order.kind.startsWith('exit'))
      )
    : []
  const entryByLeg = new Map<number, Order>()
  const exitByLeg = new Map<number, Order>()
  for (const order of currentRunOrders) {
    if (order.kind === 'entry') {
      if (!entryByLeg.has(order.leg_id)) entryByLeg.set(order.leg_id, order)
    } else if (order.status !== 'rejected') {
      exitByLeg.set(order.leg_id, order)
    }
  }

  const liveByLegId = new Map<number, LegState>()
  for (const leg of live.legs) liveByLegId.set(Number(leg.leg_id), leg)

  // A checkpoint is live authority only while the strategy is running. The
  // checkpoint endpoint deliberately keeps the last sample after stop, so a
  // stopped page can still retain the curve without presenting that sample as
  // the final result.
  const checkpoint = isStopped ? null : live.checkpoint

  // While a run is active the checkpoint is the truth. Once it stops, the run
  // row carries the finalised realized P&L, and unrealized is zero by
  // definition because nothing is open.
  const showLast = isStopped && lastRun != null
  const pnlRealized = showLast ? lastRun.pnl_realized : (checkpoint?.pnl_realized ?? null)
  const pnlUnrealized = showLast ? 0 : (checkpoint?.pnl_unrealized ?? null)
  const pnlTotal = showLast ? lastRun.pnl_realized : (checkpoint?.pnl_total ?? null)
  const pnlPeak = showLast ? lastRun.pnl_peak : (checkpoint?.pnl_peak ?? null)
  const pnlTrough = showLast ? lastRun.pnl_trough : (checkpoint?.pnl_trough ?? null)
  const formatCurrentPnl = showLast ? formatPnl : formatLivePnl

  const legRows = strategy.legs.map((leg) => {
    const legLive = isRunning ? liveByLegId.get(leg.id) : undefined
    const entry = entryByLeg.get(leg.id)
    const exit = exitByLeg.get(leg.id)
    const isOpen = !!entry && entry.status !== 'rejected' && !exit
    const state =
      legLive?.status ??
      (!entry ? 'configured' : entry.status === 'rejected' ? 'rejected' : exit ? 'closed' : 'open')
    const symbol = legLive?.symbol ?? entry?.symbol ?? leg.symbol ?? '--'
    // A resolved quantity is already the number of shares or contracts sent.
    // Only the configured fallback still needs saying: leg.lots is a share
    // count on a cash leg and a lot count on every other, and this column
    // showed both as a bare number.
    const resolvedQty = legLive?.qty ?? entry?.qty ?? leg.qty ?? null
    const qty = resolvedQty ?? leg.lots ?? '--'
    const qtyUnit =
      resolvedQty != null || leg.lots == null ? null : leg.segment === 'cash' ? 'shares' : 'lots'
    const position = legLive?.position ?? leg.position ?? leg.side ?? '--'
    return { leg, legLive, isOpen, state, symbol, qty, qtyUnit, position, mtm: legLive?.mtm }
  })

  // Why Close leg is unavailable: a tooltip on desktop, a visible line on a
  // phone, where nothing can hover.
  const closeLegReason = (row: (typeof legRows)[number]) =>
    !row.isOpen ? 'Leg is not open' : !isRunning ? 'Strategy not running' : undefined

  const closeLegButton = (row: (typeof legRows)[number]) => (
    <Button
      size={phone ? 'touch' : 'xs'}
      variant="danger-outline"
      disabled={!row.isOpen || closingLegId === row.leg.id || !isRunning}
      onClick={() => onCloseLeg(row.leg.id)}
      title={closeLegReason(row)}
    >
      {closingLegId === row.leg.id ? 'Closing…' : 'Close leg'}
    </Button>
  )

  // On a phone Total P&L leads, full width, with Realized and Unrealized under
  // it; the array is reordered rather than the cells, so the reading order is
  // the order on screen.
  const realizedMetric = { label: 'Realized', value: pnlRealized, span: '' }
  const unrealizedMetric = { label: 'Unrealized', value: pnlUnrealized, span: '' }
  const totalMetric = { label: 'Total P&L', value: pnlTotal, span: 'max-md:col-span-2' }
  const metrics = phone
    ? [totalMetric, realizedMetric, unrealizedMetric]
    : [realizedMetric, unrealizedMetric, totalMetric]

  return (
    <div className="flex flex-col">
      <StratPanel
        title="Live P&L"
        meta={
          isRunning
            ? 'Realized + Unrealized = Total, streamed from the engine while the run is active.'
            : 'Last run: realized P&L from the most recent run; resets on the next Start.'
        }
        actions={
          <Badge variant={liveStatusPill(live.status)} title={liveStatusHint(live.status)}>
            {liveStatusLabel(live.status)}
          </Badge>
        }
        contentClassName="p-0"
      >
        <div className="grid grid-cols-2 overflow-hidden md:grid-cols-3">
          {metrics.map((metric) => (
            <div key={metric.label} className={cn(STAT_CELL, metric.span)}>
              <p className={MICRO}>{metric.label}</p>
              <p
                className={cn(
                  'text-foreground font-mono text-2xl leading-8 font-semibold tabular-nums',
                  pnlToneClass(metric.value)
                )}
              >
                {formatCurrentPnl(metric.value)}
              </p>
            </div>
          ))}
        </div>
        {(checkpoint || showLast) && (
          <div className="text-text-2 flex flex-wrap gap-x-6 gap-y-1 px-3 py-2 text-xs leading-4 max-md:flex-col xl:px-4">
            <span>
              Peak:{' '}
              <span className={cn('text-foreground font-mono', pnlToneClass(pnlPeak))}>
                {formatCurrentPnl(pnlPeak)}
              </span>
            </span>
            <span>
              Trough:{' '}
              <span className={cn('text-foreground font-mono', pnlToneClass(pnlTrough))}>
                {formatCurrentPnl(pnlTrough)}
              </span>
            </span>
            {checkpoint && (
              <span>
                Updated:{' '}
                <span className="text-foreground font-mono">{formatIst(checkpoint.ts)}</span>
              </span>
            )}
            {showLast && lastRun?.stopped_at && (
              <span>
                Stopped:{' '}
                <span className="text-foreground font-mono">{formatIst(lastRun.stopped_at)}</span>
              </span>
            )}
          </div>
        )}
      </StratPanel>

      <StratPanel
        title="Legs"
        meta={
          isRunning
            ? 'Active run: LTP, MTM and effective SL from the engine.'
            : 'Run inactive: start the strategy to see live state here.'
        }
        contentClassName="p-0"
      >
        {phone ? (
          <ul>
            {legRows.map((row) => (
              <LegPhoneRow
                key={row.leg.id}
                row={row}
                reason={closeLegReason(row)}
                action={closeLegButton(row)}
              />
            ))}
          </ul>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>#</TableHead>
                <TableHead>Symbol</TableHead>
                <TableHead>Pos</TableHead>
                <TableHead className="text-right">Qty</TableHead>
                <TableHead className="text-right">Entry</TableHead>
                <TableHead className="text-right">LTP</TableHead>
                <TableHead className="text-right">MTM</TableHead>
                <TableHead className="text-right">Eff. SL</TableHead>
                <TableHead className="text-right">Eff. Tgt</TableHead>
                <TableHead className="text-right">Trail</TableHead>
                <TableHead>State</TableHead>
                <TableHead className="text-right">Actions</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {legRows.map((row) => (
                <TableRow key={row.leg.id}>
                  <TableCell className="text-text-2 font-mono text-xs">{row.leg.id}</TableCell>
                  <TableCell className="font-mono text-xs">{row.symbol}</TableCell>
                  <TableCell>
                    <Badge variant={sideBadge(row.position)}>{row.position}</Badge>
                  </TableCell>
                  <TableCell className="text-right font-mono">
                    {row.qty}
                    {row.qtyUnit && <span className="text-text-3 ml-1 text-xs">{row.qtyUnit}</span>}
                  </TableCell>
                  <TableCell className="text-right font-mono">
                    {formatPrice(row.legLive?.entry_avg)}
                  </TableCell>
                  <TableCell className="text-right font-mono">
                    {formatPrice(row.legLive?.ltp)}
                  </TableCell>
                  <TableCell className={cn('text-right font-mono', pnlToneClass(row.mtm))}>
                    {formatLivePnl(row.mtm)}
                  </TableCell>
                  <TableCell className="text-right font-mono">
                    {formatPrice(row.legLive?.effective_sl)}
                    {Boolean(row.legLive?.trail_active) && (
                      <span className="text-warning ml-1 text-xs">(trail)</span>
                    )}
                  </TableCell>
                  <TableCell className="text-right font-mono">
                    {formatPrice(row.legLive?.effective_target)}
                  </TableCell>
                  <TableCell className="text-right font-mono text-xs">
                    <TrailCell leg={row.leg} live={row.legLive} />
                  </TableCell>
                  <TableCell>
                    <Badge variant={legStatePill(row.state)}>{row.state}</Badge>
                  </TableCell>
                  <TableCell className="text-right">{closeLegButton(row)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </StratPanel>
    </div>
  )
}
