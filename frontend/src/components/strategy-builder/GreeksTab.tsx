import { useState } from 'react'
import { Checkbox } from '@/components/ui/checkbox'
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
import type { StrategyLeg } from '@/lib/strategyMath'
import { formatIndian } from '@/lib/trading/format'
import { cn } from '@/lib/utils'
import { MICRO_LABEL, RULE } from './tags'

export interface LegGreeks {
  legId: string
  iv: number | null
  delta: number | null
  gamma: number | null
  theta: number | null
  vega: number | null
}

export interface GreeksTabProps {
  legs: StrategyLeg[]
  greeksByLeg: Record<string, LegGreeks>
  formatCurrency: (value: number) => string
}

/** Aggregate signed position sensitivities at each leg's actual contract quantity. */
export function aggregatePositionGreeks(
  legs: StrategyLeg[],
  greeksByLeg: Record<string, LegGreeks>
): { delta: number; theta: number; gamma: number; vega: number } {
  let delta = 0
  let theta = 0
  let gamma = 0
  let vega = 0

  for (const leg of legs) {
    if (!leg.active) continue
    const sign = leg.side === 'BUY' ? 1 : -1
    const scale = sign * leg.lots * leg.lotSize
    if (leg.segment === 'FUTURE') {
      delta += scale
      continue
    }

    const greeks = greeksByLeg[leg.id]
    if (!greeks) continue
    delta += scale * (greeks.delta ?? 0)
    theta += scale * (greeks.theta ?? 0)
    gamma += scale * (greeks.gamma ?? 0)
    vega += scale * (greeks.vega ?? 0)
  }

  return { delta, theta, gamma, vega }
}

function formatDecimal(value: number | null, digits: number): string {
  return formatIndian(value, digits) || '--'
}

const HEAD =
  'h-auto py-2 align-bottom text-right text-[11px] leading-4 font-medium tracking-[0.06em] whitespace-normal text-text-3 uppercase'
/** The unit under a Greek's name: sentence case, as the board sets it. */
const UNIT = 'block font-normal tracking-normal normal-case'
const CELL = 'py-2 text-right font-mono text-sm tabular-nums'
/*
 * Phone: one grid of four figure columns shared by the header, every leg and
 * the totals (each row is a subgrid), so the Greek names stay over their
 * figures while a column widens to its longest figure. A figure never breaks,
 * so a sign always stays with its number; past the screen the block scrolls.
 * Figures are 12px, as the phone board sets them.
 */
const PHONE_GRID = 'grid grid-cols-[repeat(4,minmax(max-content,1fr))] gap-x-2'
const PHONE_ROW = 'col-span-full grid grid-cols-subgrid'
const PHONE_FIGURE = 'pt-1 text-right font-mono text-xs leading-5 whitespace-nowrap tabular-nums'

interface GreeksRow {
  leg: StrategyLeg
  position: string
  iv: string
  delta: string
  theta: string
  gamma: string
  vega: string
}

export function GreeksTab({ legs, greeksByLeg, formatCurrency }: GreeksTabProps) {
  const [currencyValues, setCurrencyValues] = useState(false)
  // Below 768 the six columns do not fit, so each leg reads as two lines.
  const phone = useMediaQuery(PHONE_QUERY)
  const positional = aggregatePositionGreeks(legs, greeksByLeg)
  const formatThetaOrVega = (value: number | null) => {
    if (value === null || !Number.isFinite(value)) return '--'
    return currencyValues ? formatCurrency(value) : formatIndian(value, 2)
  }

  const rows: GreeksRow[] = legs
    .filter((leg) => leg.active)
    .map((leg) => {
      const greeks = greeksByLeg[leg.id]
      const sign = leg.side === 'BUY' ? 1 : -1
      const scale = sign * leg.lots * leg.lotSize
      const isFuture = leg.segment === 'FUTURE'
      const descriptor =
        leg.segment === 'OPTION' && leg.strike !== undefined && leg.optionType
          ? `${leg.strike}${leg.optionType}`
          : 'FUT'
      return {
        leg,
        position: `${sign > 0 ? '+' : '-'}${leg.lots}x ${leg.expiry} ${descriptor}`,
        iv: formatDecimal(greeks?.iv ?? null, 2),
        delta: isFuture
          ? scale.toFixed(2)
          : formatDecimal(
              greeks?.delta !== undefined && greeks.delta !== null ? scale * greeks.delta : null,
              2
            ),
        theta: formatThetaOrVega(
          isFuture
            ? 0
            : greeks?.theta !== undefined && greeks.theta !== null
              ? scale * greeks.theta
              : null
        ),
        gamma: isFuture
          ? (0).toFixed(6)
          : formatDecimal(
              greeks?.gamma !== undefined && greeks.gamma !== null ? scale * greeks.gamma : null,
              6
            ),
        vega: formatThetaOrVega(
          isFuture
            ? 0
            : greeks?.vega !== undefined && greeks.vega !== null
              ? scale * greeks.vega
              : null
        ),
      }
    })
  const emptyMessage =
    legs.length === 0
      ? 'No legs yet.'
      : 'All legs are excluded. Re-include at least one from the Positions panel.'

  const toggles = (
    <div className="flex min-h-9 flex-wrap items-center gap-x-6 gap-y-1 px-4 py-2">
      <label className="flex min-h-11 items-center gap-2 text-sm text-foreground md:min-h-0">
        <Checkbox checked={!currencyValues} onCheckedChange={() => setCurrencyValues(false)} />
        Decimal values
      </label>
      <label className="flex min-h-11 items-center gap-2 text-sm text-foreground md:min-h-0">
        <Checkbox checked={currencyValues} onCheckedChange={() => setCurrencyValues(true)} />
        Currency values
      </label>
      <span className="text-xs text-text-3">Signed position quantity</span>
    </div>
  )

  if (phone) {
    return (
      <div className="min-w-0">
        <div className={cn(PHONE_GRID, 'overflow-x-auto')}>
          {/* The four Greeks name the columns of every leg's second line. */}
          <div
            aria-hidden="true"
            className={cn(PHONE_ROW, 'border-b px-4 py-2', RULE, MICRO_LABEL, 'text-right')}
          >
            <span>Delta</span>
            <span>Theta</span>
            <span>Gamma</span>
            <span>Vega</span>
          </div>
          {rows.length === 0 ? (
            <p className="col-span-full px-4 py-8 text-center text-sm text-text-2">
              {emptyMessage}
            </p>
          ) : (
            <ul className={PHONE_ROW}>
              {rows.map((row) => (
                <li key={row.leg.id} className={cn(PHONE_ROW, 'border-b px-4 py-2', RULE)}>
                  <div className="col-span-full flex items-baseline justify-between gap-3">
                    <span className="min-w-0 font-mono text-sm [overflow-wrap:anywhere]">
                      {row.position}
                    </span>
                    <span className="shrink-0 font-mono text-xs text-text-3 tabular-nums">
                      IV <span className="text-foreground">{row.iv}</span>
                    </span>
                  </div>
                  <span className={PHONE_FIGURE}>
                    <span className="sr-only">Delta </span>
                    {row.delta}
                  </span>
                  <span className={PHONE_FIGURE}>
                    <span className="sr-only">Theta </span>
                    {row.theta}
                  </span>
                  <span className={PHONE_FIGURE}>
                    <span className="sr-only">Gamma </span>
                    {row.gamma}
                  </span>
                  <span className={PHONE_FIGURE}>
                    <span className="sr-only">Vega </span>
                    {row.vega}
                  </span>
                </li>
              ))}
            </ul>
          )}
          {legs.length > 0 && (
            <div className={cn(PHONE_ROW, 'border-b bg-raised px-4 py-2 font-medium', RULE)}>
              <p className="col-span-full text-sm text-foreground">Positional Greeks</p>
              <span className={PHONE_FIGURE} data-testid="net-delta">
                <span className="sr-only">Delta </span>
                {formatIndian(positional.delta, 2)}
              </span>
              <span className={PHONE_FIGURE} data-testid="net-theta">
                <span className="sr-only">Theta </span>
                {formatThetaOrVega(positional.theta)}
              </span>
              <span className={PHONE_FIGURE} data-testid="net-gamma">
                <span className="sr-only">Gamma </span>
                {formatIndian(positional.gamma, 6)}
              </span>
              <span className={PHONE_FIGURE} data-testid="net-vega">
                <span className="sr-only">Vega </span>
                {formatThetaOrVega(positional.vega)}
              </span>
            </div>
          )}
        </div>
        <p className="px-4 pt-2 text-xs leading-4 text-text-3">
          Delta (underlying units) · Theta (position currency per day) · Gamma (delta units / price
          point) · Vega (position currency per 1% IV)
        </p>
        {toggles}
      </div>
    )
  }

  return (
    <div className="min-w-0">
      <Table>
        <TableHeader>
          <TableRow className="hover:bg-transparent">
            <TableHead className={cn(HEAD, 'pl-4 text-left')}>Position</TableHead>
            <TableHead className={HEAD}>IV</TableHead>
            <TableHead className={HEAD}>
              Delta <span className={UNIT}>(underlying units)</span>
            </TableHead>
            <TableHead className={HEAD}>
              Theta <span className={UNIT}>(position currency per day)</span>
            </TableHead>
            <TableHead className={HEAD}>
              Gamma <span className={UNIT}>(delta units / price point)</span>
            </TableHead>
            <TableHead className={cn(HEAD, 'pr-4')}>
              Vega <span className={UNIT}>(position currency per 1% IV)</span>
            </TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.length === 0 && (
            <TableRow>
              <TableCell colSpan={6} className="py-8 text-center text-sm text-text-2">
                {emptyMessage}
              </TableCell>
            </TableRow>
          )}
          {rows.map((row) => (
            <TableRow key={row.leg.id}>
              <TableCell className="py-2 pl-4 font-mono text-sm whitespace-normal">
                {row.position}
              </TableCell>
              <TableCell className={CELL}>{row.iv}</TableCell>
              <TableCell className={CELL}>{row.delta}</TableCell>
              <TableCell className={CELL}>{row.theta}</TableCell>
              <TableCell className={CELL}>{row.gamma}</TableCell>
              <TableCell className={CELL}>{row.vega}</TableCell>
            </TableRow>
          ))}
          {legs.length > 0 && (
            <TableRow className="bg-raised font-medium hover:bg-raised">
              <TableCell className="py-2 pl-4 text-sm">Positional Greeks</TableCell>
              <TableCell className={cn(CELL, 'text-text-3')}>--</TableCell>
              <TableCell className={CELL} data-testid="net-delta">
                {formatIndian(positional.delta, 2)}
              </TableCell>
              <TableCell className={CELL} data-testid="net-theta">
                {formatThetaOrVega(positional.theta)}
              </TableCell>
              <TableCell className={CELL} data-testid="net-gamma">
                {formatIndian(positional.gamma, 6)}
              </TableCell>
              <TableCell className={cn(CELL, 'pr-4')} data-testid="net-vega">
                {formatThetaOrVega(positional.vega)}
              </TableCell>
            </TableRow>
          )}
        </TableBody>
      </Table>

      {toggles}
    </div>
  )
}
