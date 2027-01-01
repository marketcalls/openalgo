import { RowFigure, StratPanel } from '@/components/strategy-module/StrategyParts'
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
import type { Leg, RiskUnit, Strategy } from '@/types/strategy_module'
import { PhoneLine, PhoneRow, RiskRow } from './detailParts'

/**
 * One configured risk number with its unit attached.
 *
 * The unit is never left implicit here: "2" beside a stop loss means something
 * very different at 2 points and at 2 percent of a 2500 entry, and the Risk tab
 * is where an operator goes to confirm which one they chose.
 */
function formatRiskValue(value: number | null | undefined, unit: RiskUnit | null | undefined) {
  if (value === null || value === undefined) return '--'
  return unit === 'percent' ? `${value}%` : `${value} pts`
}

/** What a leg is: its position or side, segment and option type. */
function legTypeText(leg: Leg): string {
  return `${leg.position ?? leg.side ?? '--'} · ${leg.segment}${leg.option_type ? ` · ${leg.option_type}` : ''}`
}

function trailText(leg: Leg): string {
  return leg.trail
    ? `${formatRiskValue(leg.trail.x, leg.risk_unit)} / ${formatRiskValue(leg.trail.y, leg.risk_unit)}`
    : '-- / --'
}

function RiskUnitBadge({ unit }: { unit: RiskUnit | null | undefined }) {
  return (
    <Badge variant={unit === 'percent' ? 'outline' : 'secondary'}>
      {unit === 'percent' ? '% of entry' : 'points'}
    </Badge>
  )
}

/** A leg's risk as a phone row: number, type and unit, then each figure labelled. */
function LegRiskPhoneRow({ leg }: { leg: Leg }) {
  return (
    <PhoneRow
      title={
        <>
          <span className="text-text-2 font-mono text-xs leading-5">#{leg.id}</span>
          <span className="text-foreground min-w-0 text-sm leading-5 [overflow-wrap:anywhere]">
            <span className="sr-only">Type </span>
            {legTypeText(leg)}
          </span>
          <span className="sr-only">Measured in </span>
          <RiskUnitBadge unit={leg.risk_unit} />
        </>
      }
    >
      <PhoneLine>
        <RowFigure label="Stop loss" value={formatRiskValue(leg.sl_pts, leg.risk_unit)} />
        <RowFigure label="Target" value={formatRiskValue(leg.target_pts, leg.risk_unit)} />
      </PhoneLine>
      <PhoneLine>
        <RowFigure label="Trail X / Y" value={trailText(leg)} />
      </PhoneLine>
    </PhoneRow>
  )
}

export function RiskTab({ strategy }: { strategy: Strategy }) {
  const phone = useMediaQuery(PHONE_QUERY)
  return (
    <div className="flex flex-col">
      <StratPanel
        title="Strategy-level risk"
        meta="Overall SL and Overall Target trigger exits from LTP-based MTM. MARKET orders fill at the available bid/ask, so final realized P&L can differ from the trigger value."
        contentClassName="grid py-1 md:grid-cols-2 md:gap-x-8 xl:py-1"
      >
        <div className="flex flex-col">
          <RiskRow
            label="Overall SL"
            value={
              strategy.overall_sl_mtm != null ? `₹${strategy.overall_sl_mtm.toFixed(2)} MTM` : 'off'
            }
          />
          <RiskRow
            label="Overall Target"
            value={
              strategy.overall_target_mtm != null
                ? `₹${strategy.overall_target_mtm.toFixed(2)} MTM`
                : 'off'
            }
          />
          <RiskRow
            label="Trail-SL-to-entry"
            value={strategy.trail_sl_to_entry ? 'enabled' : 'off'}
          />
          <RiskRow label="Move-SL-to-cost" value={strategy.move_sl_to_cost ? 'enabled' : 'off'} />
        </div>
        <div className="border-grid flex flex-col max-md:border-t [--tw-border-style:var(--rule-style)]">
          {strategy.lock_profit ? (
            <>
              <RiskRow
                label="Lock-profit mode"
                value={
                  strategy.lock_profit.mode === 'lock'
                    ? 'Lock (static floor)'
                    : 'Lock + Trail (rising floor)'
                }
              />
              <RiskRow
                label="If profit reaches"
                value={`₹${strategy.lock_profit.if_profit_reaches.toFixed(2)}`}
              />
              <RiskRow
                label="Lock floor"
                value={`₹${strategy.lock_profit.lock_profit.toFixed(2)}`}
              />
              {strategy.lock_profit.mode === 'lock_and_trail' &&
                strategy.lock_profit.trail_step != null && (
                  <RiskRow
                    label="Trail step"
                    value={`₹${strategy.lock_profit.trail_step.toFixed(2)}`}
                  />
                )}
            </>
          ) : (
            <RiskRow label="Lock-profit" value="off" />
          )}
        </div>
      </StratPanel>

      <StratPanel title="Per-leg risk" contentClassName="p-0">
        {phone ? (
          // Below 768 each leg is a list row, so the figures never scroll sideways.
          <ul>
            {strategy.legs.map((leg) => (
              <LegRiskPhoneRow key={leg.id} leg={leg} />
            ))}
          </ul>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>#</TableHead>
                <TableHead>Type</TableHead>
                <TableHead>Measured in</TableHead>
                <TableHead className="text-right">Stop loss</TableHead>
                <TableHead className="text-right">Target</TableHead>
                <TableHead className="text-right">Trail X / Y</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {strategy.legs.map((leg) => (
                <TableRow key={leg.id}>
                  <TableCell className="text-text-2 font-mono text-xs">{leg.id}</TableCell>
                  <TableCell className="text-sm">{legTypeText(leg)}</TableCell>
                  <TableCell>
                    <RiskUnitBadge unit={leg.risk_unit} />
                  </TableCell>
                  <TableCell className="text-right font-mono">
                    {formatRiskValue(leg.sl_pts, leg.risk_unit)}
                  </TableCell>
                  <TableCell className="text-right font-mono">
                    {formatRiskValue(leg.target_pts, leg.risk_unit)}
                  </TableCell>
                  <TableCell className="text-right font-mono">{trailText(leg)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </StratPanel>
    </div>
  )
}
