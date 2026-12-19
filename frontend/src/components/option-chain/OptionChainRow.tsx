import React from 'react'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { TableBody, TableCell, TableRow } from '@/components/ui/table'
import { cn } from '@/lib/utils'
import type { BarDataSource, BarStyle, ColumnKey, OptionStrike } from '@/types/option-chain'
import { COLUMN_DEFINITIONS } from '@/types/option-chain'
import {
  chainValueText,
  columnAlignClass,
  columnField,
  greekMutedClass,
  legSpread,
  type PlaceOrderParams,
} from './chainFormat'

interface OptionChainRowProps {
  strike: OptionStrike
  previousStrike: OptionStrike | undefined
  maxBarValue: number
  visibleCeColumns: ColumnKey[]
  visiblePeColumns: ColumnKey[]
  /** The columns a phone keeps in the row; the rest wait in the detail row. */
  phoneCeColumns: ColumnKey[]
  phonePeColumns: ColumnKey[]
  barDataSource: BarDataSource
  barStyle: BarStyle
  optionExchange: string
  onPlaceOrder: (params: PlaceOrderParams) => void
}

const NUM = 'font-mono tabular-nums text-xs leading-4 max-md:text-sm max-md:leading-5'
// Quantities and OI read quieter than the prices beside them.
const QTY = cn(NUM, 'text-text-2')
// Up to 88rem a cell pads 4px, as the page's column words do, so the default
// columns fit 1280 and 1366 laptops without the table scrolling sideways.
const CELL_PAD =
  'min-w-0 flex-1 px-2 py-1.5 leading-4 max-md:py-3 max-md:leading-5 md:max-[88rem]:px-1'

// The B and S pair beside the strike: shown on hover with a mouse, and on a
// tablet once the strike is tapped or reached with Tab, either of which puts
// focus in its row group.
const ORDER_PAIR =
  'absolute top-1/2 z-20 flex -translate-y-1/2 gap-0.5 opacity-0 transition-opacity group-hover/strike:opacity-100 group-focus-within/strike:opacity-100 max-md:hidden'

// Memoized row component to prevent unnecessary re-renders
export const OptionChainRow = React.memo(function OptionChainRow({
  strike,
  previousStrike,
  maxBarValue,
  visibleCeColumns,
  visiblePeColumns,
  phoneCeColumns,
  phonePeColumns,
  barDataSource,
  barStyle,
  optionExchange,
  onPlaceOrder,
}: OptionChainRowProps) {
  const ce = strike.ce
  const pe = strike.pe
  const label = ce?.label ?? pe?.label ?? ''
  const isATM = label === 'ATM'

  // For CE: OTM means strike > ATM (label starts with OTM)
  // For PE: OTM means strike < ATM (which is ITM for CE)
  const isCeOTM = label.startsWith('OTM')
  const isPeOTM = label.startsWith('ITM')

  // Flash animation for LTP changes
  const ceLtpChanged = previousStrike?.ce?.ltp !== undefined && previousStrike.ce.ltp !== ce?.ltp
  const peLtpChanged = previousStrike?.pe?.ltp !== undefined && previousStrike.pe.ltp !== pe?.ltp

  const ceFlashClass = ceLtpChanged
    ? ce && previousStrike?.ce && ce.ltp > previousStrike.ce.ltp
      ? 'bg-profit-soft'
      : 'bg-loss-soft'
    : ''
  const peFlashClass = peLtpChanged
    ? pe && previousStrike?.pe && pe.ltp > previousStrike.pe.ltp
      ? 'bg-profit-soft'
      : 'bg-loss-soft'
    : ''

  const ceSpread = legSpread(ce)
  const peSpread = legSpread(pe)

  const ceSpreadClass = ceSpread <= 1 ? 'text-profit' : ceSpread <= 2 ? 'text-warning' : 'text-loss'
  const peSpreadClass = peSpread <= 1 ? 'text-profit' : peSpread <= 2 ? 'text-warning' : 'text-loss'

  // Bar values based on data source
  const ceBarValue = barDataSource === 'oi' ? ce?.oi : ce?.volume
  const peBarValue = barDataSource === 'oi' ? pe?.oi : pe?.volume
  const ceBarPercent = ceBarValue ? Math.min((ceBarValue / maxBarValue) * 100, 100) : 0
  const peBarPercent = peBarValue ? Math.min((peBarValue / maxBarValue) * 100, 100) : 0

  // No gradients: Gradient is the soft tone at half strength with a 2px edge
  // in the tone where the bar ends, and Solid the soft tone flat.
  const ceBarClass =
    barStyle === 'gradient'
      ? 'bg-profit-soft/50 shadow-[inset_-2px_0_0_0_color-mix(in_oklab,var(--profit)_60%,transparent)]'
      : 'bg-profit-soft'
  const peBarClass =
    barStyle === 'gradient'
      ? 'bg-loss-soft/50 shadow-[inset_2px_0_0_0_color-mix(in_oklab,var(--loss)_60%,transparent)]'
      : 'bg-loss-soft'

  const getCeColumnValue = (key: ColumnKey) => {
    switch (key) {
      case 'ce_oi':
        return <span className={QTY}>{chainValueText(ce, 'oi')}</span>
      case 'ce_volume':
        return <span className={QTY}>{chainValueText(ce, 'volume')}</span>
      case 'ce_bid_qty':
        return <span className={QTY}>{chainValueText(ce, 'bid_qty')}</span>
      case 'ce_bid':
        return <span className={cn(NUM, 'text-buy')}>{chainValueText(ce, 'bid')}</span>
      case 'ce_ltp':
        return (
          <span className={cn(NUM, 'rounded-xs font-semibold', ceFlashClass)}>
            {chainValueText(ce, 'ltp')}
          </span>
        )
      case 'ce_ask':
        return <span className={cn(NUM, 'text-sell')}>{chainValueText(ce, 'ask')}</span>
      case 'ce_ask_qty':
        return <span className={QTY}>{chainValueText(ce, 'ask_qty')}</span>
      case 'ce_spread':
        return <span className={cn(NUM, ceSpreadClass)}>{chainValueText(ce, 'spread')}</span>
      case 'ce_iv':
        return (
          <span className={cn(NUM, 'font-semibold', greekMutedClass(ce?.implied_volatility))}>
            {chainValueText(ce, 'iv')}
          </span>
        )
      case 'ce_delta':
        return (
          <span className={cn(NUM, greekMutedClass(ce?.delta))}>{chainValueText(ce, 'delta')}</span>
        )
      case 'ce_gamma':
        return (
          <span className={cn(NUM, greekMutedClass(ce?.gamma))}>{chainValueText(ce, 'gamma')}</span>
        )
      case 'ce_theta':
        return (
          <span className={cn(NUM, greekMutedClass(ce?.theta))}>{chainValueText(ce, 'theta')}</span>
        )
      case 'ce_vega':
        return (
          <span className={cn(NUM, greekMutedClass(ce?.vega))}>{chainValueText(ce, 'vega')}</span>
        )
      default:
        return null
    }
  }

  const getPeColumnValue = (key: ColumnKey) => {
    switch (key) {
      case 'pe_oi':
        return <span className={QTY}>{chainValueText(pe, 'oi')}</span>
      case 'pe_volume':
        return <span className={QTY}>{chainValueText(pe, 'volume')}</span>
      case 'pe_bid_qty':
        return <span className={QTY}>{chainValueText(pe, 'bid_qty')}</span>
      case 'pe_bid':
        return <span className={cn(NUM, 'text-buy')}>{chainValueText(pe, 'bid')}</span>
      case 'pe_ltp':
        return (
          <span className={cn(NUM, 'rounded-xs font-semibold', peFlashClass)}>
            {chainValueText(pe, 'ltp')}
          </span>
        )
      case 'pe_ask':
        return <span className={cn(NUM, 'text-sell')}>{chainValueText(pe, 'ask')}</span>
      case 'pe_ask_qty':
        return <span className={QTY}>{chainValueText(pe, 'ask_qty')}</span>
      case 'pe_spread':
        return <span className={cn(NUM, peSpreadClass)}>{chainValueText(pe, 'spread')}</span>
      case 'pe_iv':
        return (
          <span className={cn(NUM, 'font-semibold', greekMutedClass(pe?.implied_volatility))}>
            {chainValueText(pe, 'iv')}
          </span>
        )
      case 'pe_delta':
        return (
          <span className={cn(NUM, greekMutedClass(pe?.delta))}>{chainValueText(pe, 'delta')}</span>
        )
      case 'pe_gamma':
        return (
          <span className={cn(NUM, greekMutedClass(pe?.gamma))}>{chainValueText(pe, 'gamma')}</span>
        )
      case 'pe_theta':
        return (
          <span className={cn(NUM, greekMutedClass(pe?.theta))}>{chainValueText(pe, 'theta')}</span>
        )
      case 'pe_vega':
        return (
          <span className={cn(NUM, greekMutedClass(pe?.vega))}>{chainValueText(pe, 'vega')}</span>
        )
      default:
        return null
    }
  }

  const ceOrder = (action: 'BUY' | 'SELL') => {
    if (!ce) return
    onPlaceOrder({
      symbol: ce.symbol,
      exchange: optionExchange,
      action,
      lotSize: ce.lotsize ?? 1,
      tickSize: ce.tick_size ?? 0.05,
    })
  }
  const peOrder = (action: 'BUY' | 'SELL') => {
    if (!pe) return
    onPlaceOrder({
      symbol: pe.symbol,
      exchange: optionExchange,
      action,
      lotSize: pe.lotsize ?? 1,
      tickSize: pe.tick_size ?? 0.05,
    })
  }

  // The detail row lists each visible column once, the call's value, its word
  // and the put's value, in the call side's order.
  const detailFields = [
    ...visibleCeColumns.map(columnField),
    ...visiblePeColumns
      .map(columnField)
      .filter((f) => !visibleCeColumns.some((k) => columnField(k) === f)),
  ]

  return (
    // One row group per strike, so a tap on the strike (which focuses the
    // group) opens its B and S, and on a phone its detail row, until focus
    // leaves it. The strike itself is a button so Tab reaches it too: from
    // there the next Tab goes to the B and S the focus has opened.
    <TableBody className="group/strike outline-none" tabIndex={-1}>
      <TableRow
        className="relative group-focus-within/strike:bg-raised"
        data-strike={strike.strike}
        data-label={label}
      >
        {/* CE cells */}
        {visibleCeColumns.length > 0 && (
          <TableCell
            className={cn(
              'relative p-0 first:pl-0 last:pr-0',
              // OTM Call options get background (strikes above ATM)
              isCeOTM && !isATM && 'bg-raised'
            )}
          >
            {/* CE bar - spans the entire CE section */}
            <div
              className={cn(
                'pointer-events-none absolute top-0 bottom-0 left-0 z-0 transition-[width] duration-300 motion-reduce:transition-none',
                ceBarClass
              )}
              style={{ width: `${ceBarPercent}%` }}
            />
            {/* CE Buy/Sell buttons - appear on hover (positioned near strike) */}
            {ce && (
              <div className={cn(ORDER_PAIR, 'right-1')}>
                <Button
                  type="button"
                  variant="buy"
                  size="xs"
                  onClick={(e) => {
                    e.stopPropagation()
                    ceOrder('BUY')
                  }}
                  className="min-w-6 px-1.5 font-semibold"
                >
                  B
                </Button>
                <Button
                  type="button"
                  variant="sell"
                  size="xs"
                  onClick={(e) => {
                    e.stopPropagation()
                    ceOrder('SELL')
                  }}
                  className="min-w-6 px-1.5 font-semibold"
                >
                  S
                </Button>
              </div>
            )}
            <div className="relative z-10 flex">
              {visibleCeColumns.map((key) => (
                <div
                  key={key}
                  className={cn(
                    CELL_PAD,
                    columnAlignClass(key),
                    !phoneCeColumns.includes(key) && 'max-md:hidden'
                  )}
                >
                  {getCeColumnValue(key)}
                </div>
              ))}
            </div>
          </TableCell>
        )}

        {/* Strike cell - center column */}
        <TableCell
          className={cn(
            'text-foreground w-20 min-w-20 p-0 text-center font-mono text-sm leading-4 font-semibold first:pl-0 last:pr-0',
            isATM ? 'bg-brand-soft shadow-[inset_0_0_0_1px_var(--brand)]' : 'bg-raised'
          )}
        >
          <button
            type="button"
            className="block w-full px-2 py-1.5 outline-ring focus-visible:outline-2 focus-visible:-outline-offset-2 max-md:py-3"
          >
            {strike.strike}
          </button>
        </TableCell>

        {/* PE cells */}
        {visiblePeColumns.length > 0 && (
          <TableCell
            className={cn(
              'relative p-0 first:pl-0 last:pr-0',
              // OTM Put options get background (strikes below ATM, which is ITM for CE)
              isPeOTM && !isATM && 'bg-raised'
            )}
          >
            {/* PE bar - spans the entire PE section from right */}
            <div
              className={cn(
                'pointer-events-none absolute top-0 right-0 bottom-0 z-0 transition-[width] duration-300 motion-reduce:transition-none',
                peBarClass
              )}
              style={{ width: `${peBarPercent}%` }}
            />
            {/* PE Buy/Sell buttons - appear on hover (positioned near strike) */}
            {pe && (
              <div className={cn(ORDER_PAIR, 'left-1')}>
                <Button
                  type="button"
                  variant="buy"
                  size="xs"
                  onClick={(e) => {
                    e.stopPropagation()
                    peOrder('BUY')
                  }}
                  className="min-w-6 px-1.5 font-semibold"
                >
                  B
                </Button>
                <Button
                  type="button"
                  variant="sell"
                  size="xs"
                  onClick={(e) => {
                    e.stopPropagation()
                    peOrder('SELL')
                  }}
                  className="min-w-6 px-1.5 font-semibold"
                >
                  S
                </Button>
              </div>
            )}
            <div className="relative z-10 flex">
              {visiblePeColumns.map((key) => (
                <div
                  key={key}
                  className={cn(
                    CELL_PAD,
                    columnAlignClass(key),
                    !phonePeColumns.includes(key) && 'max-md:hidden'
                  )}
                >
                  {getPeColumnValue(key)}
                </div>
              ))}
            </div>
          </TableCell>
        )}
      </TableRow>

      {/* Phone only: the strike's every visible column, and its B and S at 44 */}
      <TableRow className="bg-raised hidden hover:bg-raised max-md:group-focus-within/strike:table-row">
        {visibleCeColumns.length > 0 && (
          <TableCell className="p-0 align-top first:pl-0 last:pr-0">
            <div className="flex flex-col gap-1 px-2 pt-3 pb-3 text-right">
              {detailFields.map((field) => (
                <div key={field} className="h-5">
                  {visibleCeColumns.includes(`ce_${field}` as ColumnKey)
                    ? getCeColumnValue(`ce_${field}` as ColumnKey)
                    : null}
                </div>
              ))}
            </div>
            {ce && (
              <div className="border-line flex justify-center gap-2 border-t px-2 py-3 [--tw-border-style:var(--rule-style)]">
                <Button
                  type="button"
                  variant="buy"
                  size="touch"
                  className="w-14"
                  onClick={() => ceOrder('BUY')}
                >
                  B
                </Button>
                <Button
                  type="button"
                  variant="sell"
                  size="touch"
                  className="w-14"
                  onClick={() => ceOrder('SELL')}
                >
                  S
                </Button>
              </div>
            )}
          </TableCell>
        )}
        <TableCell className="p-0 align-top first:pl-0 last:pr-0">
          <div className="flex flex-col gap-1 pt-3 pb-3">
            {detailFields.map((field) => (
              <div
                key={field}
                className="text-text-3 h-5 text-center text-[11px] leading-5 tracking-[0.06em] uppercase"
              >
                {COLUMN_DEFINITIONS.find((c) => columnField(c.key) === field)?.label}
              </div>
            ))}
          </div>
        </TableCell>
        {visiblePeColumns.length > 0 && (
          <TableCell className="p-0 align-top first:pl-0 last:pr-0">
            <div className="flex flex-col gap-1 px-2 pt-3 pb-3 text-left">
              {detailFields.map((field) => (
                <div key={field} className="h-5">
                  {visiblePeColumns.includes(`pe_${field}` as ColumnKey)
                    ? getPeColumnValue(`pe_${field}` as ColumnKey)
                    : null}
                </div>
              ))}
            </div>
            {pe && (
              <div className="border-line flex justify-center gap-2 border-t px-2 py-3 [--tw-border-style:var(--rule-style)]">
                <Button
                  type="button"
                  variant="buy"
                  size="touch"
                  className="w-14"
                  onClick={() => peOrder('BUY')}
                >
                  B
                </Button>
                <Button
                  type="button"
                  variant="sell"
                  size="touch"
                  className="w-14"
                  onClick={() => peOrder('SELL')}
                >
                  S
                </Button>
              </div>
            )}
          </TableCell>
        )}
      </TableRow>
    </TableBody>
  )
})

interface OptionChainSkeletonRowProps {
  /** The strike against the ATM strike drawn in the middle row: below it the put half is OTM, above it the call half. */
  place: 'below' | 'atm' | 'above'
  visibleCeColumns: ColumnKey[]
  visiblePeColumns: ColumnKey[]
  phoneCeColumns: ColumnKey[]
  phonePeColumns: ColumnKey[]
}

// A cell's skeleton block, at the row's height and on its side's edge.
const SKELETON_CELL = 'flex h-7 min-w-0 flex-1 items-center px-2 max-md:h-11 md:max-[88rem]:px-1'

/**
 * A strike's row while the chain loads: a skeleton block in each visible
 * column, the OTM half on raised and the middle row ringed as ATM, so the
 * table keeps its shape until the first chain arrives.
 */
export function OptionChainSkeletonRow({
  place,
  visibleCeColumns,
  visiblePeColumns,
  phoneCeColumns,
  phonePeColumns,
}: OptionChainSkeletonRowProps) {
  const phoneCe = new Set(phoneCeColumns)
  const phonePe = new Set(phonePeColumns)
  return (
    <TableBody aria-hidden="true">
      <TableRow className="hover:bg-transparent">
        {visibleCeColumns.length > 0 && (
          <TableCell className={cn('p-0 first:pl-0 last:pr-0', place === 'above' && 'bg-raised')}>
            <div className="flex">
              {visibleCeColumns.map((key) => (
                <div
                  key={key}
                  className={cn(SKELETON_CELL, 'justify-end', !phoneCe.has(key) && 'max-md:hidden')}
                >
                  <Skeleton className={cn('h-3 w-8', place === 'above' && 'bg-pressed')} />
                </div>
              ))}
            </div>
          </TableCell>
        )}
        <TableCell
          className={cn(
            'w-20 min-w-20 p-0 first:pl-0 last:pr-0',
            place === 'atm' ? 'bg-brand-soft shadow-[inset_0_0_0_1px_var(--brand)]' : 'bg-raised'
          )}
        >
          <div className={cn(SKELETON_CELL, 'justify-center')}>
            <Skeleton className="bg-pressed h-3 w-10" />
          </div>
        </TableCell>
        {visiblePeColumns.length > 0 && (
          <TableCell className={cn('p-0 first:pl-0 last:pr-0', place === 'below' && 'bg-raised')}>
            <div className="flex">
              {visiblePeColumns.map((key) => (
                <div
                  key={key}
                  className={cn(
                    SKELETON_CELL,
                    'justify-start',
                    !phonePe.has(key) && 'max-md:hidden'
                  )}
                >
                  <Skeleton className={cn('h-3 w-8', place === 'below' && 'bg-pressed')} />
                </div>
              ))}
            </div>
          </TableCell>
        )}
      </TableRow>
    </TableBody>
  )
}
