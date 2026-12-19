import { useMemo } from 'react'
import {
  type DerivedPosition,
  derivePositions,
  fetchStrategyPositions,
  type StrategyLiveState,
  useBrokerBook,
} from '@/api/strategy_module'
import { RowFigure, StratPanel } from '@/components/strategy-module/StrategyParts'
import { MICRO, sideBadge } from '@/components/strategy-module/strategyLook'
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
  formatLivePnl,
  formatPnl,
  type Order,
  pnlToneClass,
  type Run,
  type Strategy,
} from '@/types/strategy_module'
import { brokerBookRunId, brokerNumber, STAT_CELL } from './detailFormat'
import { PhoneLine, PhoneRow, RowSymbol } from './detailParts'

/** A row of the position book: the broker's when it answered, else derived from fills. */
type PositionRow = Omit<DerivedPosition, 'net_qty' | 'side'> & {
  net_qty: number | null
  side: DerivedPosition['side'] | null
  source: 'broker' | 'broker/shared' | 'local/unreconciled'
  position_ref?: string | null
}

/**
 * A position as a phone row: symbol, side and Unrealized, then exchange,
 * product and the book's figures, then the source and the lifetime realized.
 */
function PositionPhoneRow({ position }: { position: PositionRow }) {
  return (
    <PhoneRow
      title={
        <>
          <RowSymbol>{position.symbol}</RowSymbol>
          <Badge variant={position.side === null ? 'outline' : sideBadge(position.side)}>
            {position.side ?? 'Unavailable'}
          </Badge>
        </>
      }
      aside={
        <span
          className={cn(
            'text-foreground font-mono text-sm leading-5 font-medium',
            pnlToneClass(position.unrealized_pnl)
          )}
        >
          <span className="sr-only">Unrealized </span>
          {position.unrealized_pnl === null ? 'Unavailable' : formatPnl(position.unrealized_pnl)}
        </span>
      }
    >
      <PhoneLine>
        <span className="font-mono">{position.exchange}</span>
        <span className="font-mono">{position.product}</span>
        <RowFigure label="Net Qty" value={brokerNumber(position.net_qty, 0)} />
        <RowFigure label="Avg Entry" value={brokerNumber(position.avg_entry_price)} />
        <RowFigure label="LTP" value={brokerNumber(position.ltp)} />
      </PhoneLine>
      <PhoneLine>
        <Badge variant="outline" className="font-mono">
          {position.source}
        </Badge>
        <span title="Lifetime realized on this contract across all runs">
          <RowFigure
            label="Realized (lifetime)"
            value={
              position.realized_pnl_lifetime === null
                ? 'Unavailable'
                : formatPnl(position.realized_pnl_lifetime)
            }
            className={pnlToneClass(position.realized_pnl_lifetime)}
          />
        </span>
      </PhoneLine>
    </PhoneRow>
  )
}

export function PositionsTab({
  strategy,
  orders,
  live,
  runs,
  loading,
  active,
}: {
  strategy: Strategy
  orders: Order[]
  live: StrategyLiveState
  runs: Run[]
  loading: boolean
  active: boolean
}) {
  const phone = useMediaQuery(PHONE_QUERY)
  const stoppedRun = strategy.status === 'stopped' ? (runs[0] ?? null) : null
  // Once stopped, the finalized run row outranks a checkpoint/frame that may
  // still name the just-finished run (or an even older one during refetch).
  const runId = brokerBookRunId(strategy, live, stoppedRun?.id ?? null)
  // Orders stay lifetime-scoped on purpose: they retain a residual position
  // stranded by an earlier run and the realized-lifetime column. Runtime legs
  // are different—they are a mark frame owned by one exact run, so a stale
  // frame must never value the authoritative run's local fallback.
  const derived = useMemo(
    () => derivePositions(orders, strategy.product, live.runId === runId ? live.legs : []),
    [orders, strategy.product, live.runId, live.legs, runId]
  )
  const broker = useBrokerBook(
    strategy.id,
    runId,
    'positions',
    fetchStrategyPositions,
    strategy.status === 'running',
    active
  )

  // The broker's own position book when it answered, the derived view when it
  // did not. The order rows record what the engine asked for; the broker knows
  // what happened to it, and a fill or cancellation whose update never arrived
  // leaves the local rows wrong. Realized-lifetime stays derived either way: a
  // broker position row carries no history, and that column is strategy
  // attribution rather than broker truth.
  const positions = useMemo<PositionRow[]>(() => {
    if (!broker.rows) {
      return derived.map((row) => ({ ...row, source: 'local/unreconciled' as const }))
    }
    const realizedFor = new Map(
      derived.map((row) => [
        `${row.symbol}-${row.exchange}-${row.product}`,
        row.realized_pnl_lifetime,
      ])
    )
    const brokerPositions = broker.rows.map((row) => {
      const quantity = row.quantity
      const key = `${row.symbol}-${row.exchange}-${row.product}`
      const side: DerivedPosition['side'] | null =
        quantity === null ? null : quantity > 0 ? 'long' : quantity < 0 ? 'short' : 'flat'
      return {
        symbol: row.symbol,
        exchange: row.exchange,
        product: row.product,
        side,
        net_qty: quantity,
        avg_entry_price: row.average_price,
        ltp: row.ltp,
        unrealized_pnl: row.pnl,
        realized_pnl_lifetime: realizedFor.get(key) ?? null,
        source: row.source ?? ('broker' as const),
        position_ref: row.position_ref,
      }
    })
    const coveredContracts = new Set(
      broker.rows.map((row) => `${row.symbol}-${row.exchange}-${row.product}`)
    )
    const omittedResiduals = derived
      .filter(
        (row) =>
          row.net_qty !== 0 && !coveredContracts.has(`${row.symbol}-${row.exchange}-${row.product}`)
      )
      .map((row) => ({ ...row, source: 'local/unreconciled' as const }))
    return [...brokerPositions, ...omittedResiduals]
  }, [broker.rows, derived])
  const positionKeys = useMemo(
    () =>
      rowKeyMap(
        positions,
        (p) => `${p.symbol}-${p.exchange}-${p.product}-${p.source}-${p.position_ref ?? ''}`
      ),
    [positions]
  )

  const checkpoint = strategy.status === 'running' && live.runId === runId ? live.checkpoint : null
  // Lifetime realized is the sum of every finalised run. The current run's
  // in-flight realized comes from the checkpoint, because its run row is not
  // written until the run ends.
  const historicalRealized = runs
    .filter((run) => run.id !== runId)
    .reduce((sum, run) => sum + run.pnl_realized, 0)
  const runRealized = stoppedRun?.pnl_realized ?? checkpoint?.pnl_realized ?? null
  const runUnrealized = stoppedRun ? 0 : (checkpoint?.pnl_unrealized ?? null)
  const runTotal = stoppedRun?.pnl_realized ?? checkpoint?.pnl_total ?? null
  // Historical runs are known, but the lifetime total is not: an active run
  // with no checkpoint may already have realized P&L. Never add an invented
  // zero contribution just to keep the tile numeric.
  const cumulativeRealized = runRealized === null ? null : historicalRealized + runRealized
  const formatCurrentPnl = stoppedRun ? formatPnl : formatLivePnl

  return (
    <StratPanel
      title="Strategy positions"
      meta={
        <>
          {broker.rows
            ? 'Broker quantities are overlaid on every attributable unresolved owner across all runs. Rows marked local/unreconciled were omitted by the broker book or cannot be divided safely; broker/shared is the undivided contract aggregate.'
            : broker.unavailable
              ? "The broker did not answer, so these are net positions derived from this strategy's filled orders."
              : "Net positions derived from this strategy's filled orders."}
          {runId !== null && (
            <>
              {' '}
              Run <span className="font-mono">#{runId}</span>.
            </>
          )}
        </>
      }
      contentClassName="p-0"
    >
      <div className="grid grid-cols-2 overflow-hidden md:grid-cols-4">
        <div className={STAT_CELL}>
          <div className={MICRO}>Realized (this run)</div>
          <div className={cn('text-foreground font-mono text-xl', pnlToneClass(runRealized))}>
            {formatCurrentPnl(runRealized)}
          </div>
        </div>
        <div className={STAT_CELL}>
          <div className={MICRO}>Unrealized</div>
          <div className={cn('text-foreground font-mono text-xl', pnlToneClass(runUnrealized))}>
            {formatCurrentPnl(runUnrealized)}
          </div>
        </div>
        <div className={cn(STAT_CELL, 'md:border-r-0')}>
          <div className={MICRO}>Run total</div>
          <div className={cn('text-foreground font-mono text-xl', pnlToneClass(runTotal))}>
            {formatCurrentPnl(runTotal)}
          </div>
        </div>
        {/* Lifetime, not this run: set off from the three run cells by a stronger
            rule, which takes the place of the run total's own. */}
        <div className={cn(STAT_CELL, 'md:border-l-line-strong md:border-l-2')}>
          <div className={MICRO}>Cumulative realized</div>
          <div
            className={cn(
              'text-foreground font-mono text-xl font-semibold',
              pnlToneClass(cumulativeRealized)
            )}
          >
            {formatLivePnl(cumulativeRealized)}
          </div>
          <div className="text-text-3 text-xs">Lifetime across all runs</div>
        </div>
      </div>

      {loading ? (
        <p className="text-text-2 py-6 text-center text-sm">Loading…</p>
      ) : positions.length === 0 ? (
        <p className="text-text-2 py-6 text-center text-sm">No positions for the current run.</p>
      ) : phone ? (
        <ul>
          {positions.map((position) => (
            <PositionPhoneRow key={positionKeys.get(position)} position={position} />
          ))}
        </ul>
      ) : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Symbol</TableHead>
              <TableHead>Exchange</TableHead>
              <TableHead>Product</TableHead>
              <TableHead>Source</TableHead>
              <TableHead>Side</TableHead>
              <TableHead className="text-right">Net Qty</TableHead>
              <TableHead className="text-right">Avg Entry</TableHead>
              <TableHead className="text-right">LTP</TableHead>
              <TableHead className="text-right">Unrealized</TableHead>
              <TableHead className="text-right">Realized (lifetime)</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {positions.map((position) => (
              <TableRow key={positionKeys.get(position)}>
                <TableCell className="font-mono font-medium">{position.symbol}</TableCell>
                <TableCell className="font-mono text-xs">{position.exchange}</TableCell>
                <TableCell>
                  <Badge variant="outline">{position.product}</Badge>
                </TableCell>
                <TableCell>
                  <Badge variant="outline" className="font-mono">
                    {position.source}
                  </Badge>
                </TableCell>
                <TableCell>
                  <Badge variant={position.side === null ? 'outline' : sideBadge(position.side)}>
                    {position.side ?? 'Unavailable'}
                  </Badge>
                </TableCell>
                <TableCell className="text-right font-mono">
                  {brokerNumber(position.net_qty, 0)}
                </TableCell>
                <TableCell className="text-right font-mono">
                  {brokerNumber(position.avg_entry_price)}
                </TableCell>
                <TableCell className="text-right font-mono">{brokerNumber(position.ltp)}</TableCell>
                <TableCell
                  className={cn('text-right font-mono', pnlToneClass(position.unrealized_pnl))}
                >
                  {position.unrealized_pnl === null
                    ? 'Unavailable'
                    : formatPnl(position.unrealized_pnl)}
                </TableCell>
                <TableCell
                  className={cn(
                    'text-right font-mono',
                    pnlToneClass(position.realized_pnl_lifetime)
                  )}
                  title="Lifetime realized on this contract across all runs"
                >
                  {position.realized_pnl_lifetime === null
                    ? 'Unavailable'
                    : formatPnl(position.realized_pnl_lifetime)}
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </StratPanel>
  )
}
