import { useNavigate } from 'react-router'
import { RowFigure, StratPanel } from '@/components/strategy-module/StrategyParts'
import { sideBadge } from '@/components/strategy-module/strategyLook'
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
import {
  defaultQtyMode,
  isDerivativeExchange,
  type Leg,
  type QtyMode,
  type Strategy,
  universeTabLabel,
} from '@/types/strategy_module'
import { PhoneLine, PhoneRow, RiskRow, RowSymbol } from './detailParts'

/**
 * Which unit a signal leg's stored quantity is in.
 *
 * Mirrors the validator's venue default, so a leg saved before the mode
 * existed still reads correctly rather than defaulting everything to units.
 */
function qtyModeFor(leg: Leg): QtyMode {
  if (!isDerivativeExchange(leg.exchange)) return 'units'
  return leg.qty_mode ?? defaultQtyMode(leg.exchange)
}

/**
 * A signal leg's quantity with its unit. A bare 5 reads as five shares. It is
 * five lots on a derivative, so the unit travels with the number.
 */
function SignalQty({ leg }: { leg: Leg }) {
  return (
    <>
      {leg.qty ?? '--'}
      {leg.qty != null && (
        <span className="text-text-3 ml-1 text-xs">
          {qtyModeFor(leg) === 'lots'
            ? leg.qty === 1
              ? 'lot'
              : 'lots'
            : leg.segment === 'cash'
              ? 'shares'
              : 'units'}
        </span>
      )}
    </>
  )
}

/** A batch leg's quantity: lots on a derivative, shares on a cash leg. */
function BatchQty({ leg }: { leg: Leg }) {
  return (
    <>
      {leg.lots ?? '--'}
      {leg.lots != null && (
        <span className="text-text-3 ml-1 text-xs">
          {leg.segment === 'cash' ? 'shares' : 'lots'}
        </span>
      )}
    </>
  )
}

/**
 * The instrument a batch leg trades. A batch leg has no instrument of its own:
 * it resolves against the strategy's underlying, and a cash leg trades that
 * underlying directly. Naming it here is what tells an operator which stock a
 * cash leg will actually buy.
 */
function batchInstrument(leg: Leg, strategy: Strategy): string {
  return leg.segment === 'cash'
    ? `${strategy.underlying} · ${strategy.underlying_exchange}`
    : strategy.underlying
}

function batchStrikeText(leg: Leg): string {
  if (leg.segment !== 'options') return '--'
  if (leg.strike_mode === 'strike') return leg.strike != null ? `${leg.strike}` : '--'
  if (leg.strike_mode === 'premium')
    return `${leg.premium_comparison ?? 'closest'} ₹${leg.premium ?? '—'}${leg.premium_strike_filter === 'liquid' ? ' · liquid multiples' : ''}`
  return `ATM (${leg.atm_offset ?? 'ATM'})`
}

/** A leg's id at the head of its phone row, as the table's # column shows it. */
function LegNumber({ id }: { id: number }) {
  return <span className="text-text-2 font-mono text-xs leading-5">#{id}</span>
}

/** A signal leg as a phone row: number, symbol and side, then every other column labelled. */
function SignalLegPhoneRow({ leg }: { leg: Leg }) {
  return (
    <PhoneRow
      title={
        <>
          <LegNumber id={leg.id} />
          <RowSymbol>{leg.symbol ?? '--'}</RowSymbol>
          <span className="sr-only">Side </span>
          <Badge variant={sideBadge(leg.side)}>{leg.side ?? 'both'}</Badge>
        </>
      }
    >
      <PhoneLine>
        <RowFigure label="Exchange" value={leg.exchange ?? '--'} />
        <RowFigure label="Segment" value={leg.segment} />
        <RowFigure label="Qty" value={<SignalQty leg={leg} />} />
        <RowFigure label="Expiry" value={leg.segment === 'futures' ? (leg.expiry ?? '--') : '--'} />
      </PhoneLine>
    </PhoneRow>
  )
}

/** A batch leg as a phone row: number, instrument and position, then every other column labelled. */
function BatchLegPhoneRow({ leg, strategy }: { leg: Leg; strategy: Strategy }) {
  return (
    <PhoneRow
      title={
        <>
          <LegNumber id={leg.id} />
          <RowSymbol>{batchInstrument(leg, strategy)}</RowSymbol>
          <span className="sr-only">Pos </span>
          <Badge variant={sideBadge(leg.position)}>{leg.position ?? '--'}</Badge>
        </>
      }
    >
      <PhoneLine>
        <RowFigure label="Segment" value={leg.segment} />
        <RowFigure label="Qty" value={<BatchQty leg={leg} />} />
        <RowFigure label="Expiry" value={leg.expiry ?? '--'} />
        <RowFigure label="Type" value={leg.option_type ?? '--'} />
        <RowFigure label="Strike" value={batchStrikeText(leg)} />
      </PhoneLine>
    </PhoneRow>
  )
}

export function SetupTab({ strategy }: { strategy: Strategy }) {
  const navigate = useNavigate()
  const phone = useMediaQuery(PHONE_QUERY)
  const isStopped = strategy.status !== 'running'
  const isSignal = strategy.strategy_kind === 'signal'
  const scheduler = strategy.scheduler

  // From 1280 the setup and the scheduler stack on the left and the legs table
  // takes the right, in the order a reader meets them below 1280.
  return (
    <div className="grid min-w-0 xl:grid-cols-2 xl:grid-rows-[auto_1fr]">
      <StratPanel
        className="xl:col-start-1 xl:row-start-1"
        title="Strategy setup"
        meta="Full configuration as last saved. Edit when stopped."
        actions={
          <Button
            variant="ghost"
            size="sm"
            className="max-md:h-11"
            disabled={!isStopped}
            title={!isStopped ? `Cannot edit while ${strategy.status}` : undefined}
            onClick={() => navigate(`/strategy/${strategy.id}/edit`)}
          >
            Edit
          </Button>
        }
        contentClassName="py-1 xl:py-1"
      >
        <RiskRow label="Name" value={strategy.name} />
        <RiskRow label="Kind" value={strategy.strategy_kind} />
        <RiskRow label="Universe" value={universeTabLabel(strategy.universe_tab)} />
        <RiskRow
          label="Underlying"
          value={`${strategy.underlying} (${strategy.underlying_exchange})`}
        />
        <RiskRow label="Type" value={strategy.strategy_type} />
        {strategy.strategy_type === 'intraday' && (
          <>
            <RiskRow label="Entry time" value={strategy.entry_time ?? '--'} />
            <RiskRow label="Exit time" value={strategy.exit_time ?? '--'} />
          </>
        )}
        <RiskRow label="Product" value={strategy.product} />
        <RiskRow label="Price type" value={strategy.pricetype} />
        <RiskRow
          label="Daily loss limit"
          value={
            strategy.daily_loss_limit_inr != null
              ? `₹${strategy.daily_loss_limit_inr.toFixed(2)}`
              : 'off'
          }
        />
      </StratPanel>

      <StratPanel
        className="min-w-0 xl:col-start-2 xl:row-span-2 xl:row-start-1 xl:border-l"
        title="Legs"
        meta={`${strategy.legs.length} leg${strategy.legs.length === 1 ? '' : 's'} configured.`}
        contentClassName="p-0"
      >
        {phone ? (
          // Below 768 each leg is a list row, so the legs never scroll sideways.
          <ul>
            {strategy.legs.map((leg) =>
              isSignal ? (
                <SignalLegPhoneRow key={leg.id} leg={leg} />
              ) : (
                <BatchLegPhoneRow key={leg.id} leg={leg} strategy={strategy} />
              )
            )}
          </ul>
        ) : isSignal ? (
          // A signal leg names its own instrument and quantity, so it gets
          // its own columns rather than blanks under the batch ones.
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>#</TableHead>
                <TableHead>Symbol</TableHead>
                <TableHead>Exchange</TableHead>
                <TableHead>Segment</TableHead>
                <TableHead>Side</TableHead>
                <TableHead className="text-right">Qty</TableHead>
                <TableHead>Expiry</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {strategy.legs.map((leg) => (
                <TableRow key={leg.id}>
                  <TableCell className="text-text-2 font-mono text-xs">{leg.id}</TableCell>
                  <TableCell className="font-mono">{leg.symbol ?? '--'}</TableCell>
                  <TableCell className="font-mono text-xs">{leg.exchange ?? '--'}</TableCell>
                  <TableCell>{leg.segment}</TableCell>
                  <TableCell>
                    <Badge variant={sideBadge(leg.side)}>{leg.side ?? 'both'}</Badge>
                  </TableCell>
                  <TableCell className="text-right font-mono">
                    <SignalQty leg={leg} />
                  </TableCell>
                  <TableCell>{leg.segment === 'futures' ? (leg.expiry ?? '--') : '--'}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>#</TableHead>
                <TableHead>Segment</TableHead>
                <TableHead>Instrument</TableHead>
                <TableHead>Pos</TableHead>
                <TableHead className="text-right">Qty</TableHead>
                <TableHead>Expiry</TableHead>
                <TableHead>Type</TableHead>
                <TableHead>Strike</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {strategy.legs.map((leg) => (
                <TableRow key={leg.id}>
                  <TableCell className="text-text-2 font-mono text-xs">{leg.id}</TableCell>
                  <TableCell>{leg.segment}</TableCell>
                  <TableCell className="font-mono text-xs">
                    {batchInstrument(leg, strategy)}
                  </TableCell>
                  <TableCell>
                    <Badge variant={sideBadge(leg.position)}>{leg.position ?? '--'}</Badge>
                  </TableCell>
                  <TableCell className="text-right font-mono">
                    <BatchQty leg={leg} />
                  </TableCell>
                  <TableCell>{leg.expiry ?? '--'}</TableCell>
                  <TableCell className="font-mono text-xs">{leg.option_type ?? '--'}</TableCell>
                  <TableCell className="font-mono">{batchStrikeText(leg)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </StratPanel>

      <StratPanel
        className="xl:col-start-1 xl:row-start-2 xl:self-start"
        title="Scheduler"
        contentClassName="py-1 xl:py-1"
      >
        {scheduler?.enabled ? (
          <>
            <RiskRow label="Enabled" value="yes" />
            <RiskRow label="Days" value={scheduler.days.join(', ')} />
            <RiskRow label="Start time (IST)" value={scheduler.start_time ?? '--'} />
            <RiskRow label="Auto-stop time (IST)" value={scheduler.auto_stop_time ?? '--'} />
            <RiskRow label="Default mode" value={scheduler.default_mode} />
          </>
        ) : (
          <p className="text-text-2 py-2 text-sm">
            Scheduler is off. Strategy can still be started manually or via the webhook.
          </p>
        )}
      </StratPanel>
    </div>
  )
}
