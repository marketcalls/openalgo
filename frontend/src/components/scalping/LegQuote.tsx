import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'
import { MICRO } from './scalpLook'

const pctInRange = (v: number, low: number, high: number) =>
  high > low ? Math.min(100, Math.max(0, ((v - low) / (high - low)) * 100)) : 50

// Horizontal Low→High range bar with markers for Open (○) and current LTP (▲).
export function RangeBar({
  ltp,
  open,
  high,
  low,
  decimals = 2,
  className,
}: {
  ltp?: number
  open?: number
  high?: number
  low?: number
  decimals?: number
  className?: string
}) {
  if (ltp == null || high == null || low == null || high <= low) {
    return <div className={cn('my-2 h-px w-full self-center bg-line', className)} />
  }
  const ltpPct = pctInRange(ltp, low, high)
  const openPct = open != null ? pctInRange(open, low, high) : null
  return (
    <div
      className={cn(
        'flex min-w-0 items-center gap-3 font-mono text-xs whitespace-nowrap text-text-3',
        className
      )}
    >
      <span>L: {low.toFixed(decimals)}</span>
      <div className="relative h-0.5 min-w-8 flex-1 rounded-full bg-line-strong">
        {openPct != null && (
          <span
            className="-translate-x-1/2 -translate-y-1/2 absolute top-1/2 size-2.5 rounded-full border-2 border-edge bg-surface"
            style={{ left: `${openPct}%` }}
            title={`Open ${open?.toFixed(decimals)}`}
          />
        )}
        <span
          className="-translate-x-1/2 absolute top-0.5 text-[10px] leading-none text-foreground"
          style={{ left: `${ltpPct}%` }}
          title={`LTP ${ltp.toFixed(decimals)}`}
        >
          ▲
        </span>
      </div>
      <span>{high.toFixed(decimals)} :H</span>
    </div>
  )
}

// Where each part of a quote sits. A leg on a phone is a row: title and open,
// then its contract picker beside the price, then the range. The single
// instrument, the tablet and the desktop stack the contract over the quote;
// the desktop also puts the SL button at the right of the title line.
const LEG_AREAS =
  "grid-cols-[minmax(0,1fr)_auto] [grid-template-areas:'head_open'_'contract_price'_'range_range'] md:[grid-template-areas:'contract_contract'_'head_open'_'range_range'_'price_price'] xl:[grid-template-areas:'contract_contract'_'head_action'_'range_range'_'price_open']"
const SINGLE_AREAS =
  "grid-cols-[minmax(0,1fr)_auto] [grid-template-areas:'contract_contract'_'head_open'_'range_range'_'price_price'] xl:[grid-template-areas:'contract_contract'_'head_action'_'range_range'_'price_open']"

/**
 * The last price, large, with the day's change beside it, or under it when the
 * column is too narrow for both (an open rail from 1280 to about 1400).
 */
function LastPrice({
  ltp,
  change,
  changePercent,
  decimals,
  single,
}: {
  ltp?: number
  change?: number
  changePercent?: number
  decimals: number
  single: boolean
}) {
  const isUp = (changePercent ?? change ?? 0) >= 0
  return (
    <div
      className={cn(
        'flex min-w-0 flex-wrap items-baseline gap-x-2 [grid-area:price]',
        !single && 'max-md:flex-col max-md:items-end max-md:gap-0.5 max-md:self-center'
      )}
    >
      <span
        className={cn(
          'font-mono font-medium tracking-tight whitespace-nowrap tabular-nums',
          single ? 'text-3xl leading-9' : 'text-lg leading-7 md:text-2xl md:leading-8',
          'xl:text-[1.875rem] xl:leading-9'
        )}
      >
        {ltp != null ? ltp.toFixed(decimals) : '--'}
      </span>
      {(change != null || changePercent != null) && (
        <span
          className={cn(
            'font-mono text-xs whitespace-nowrap tabular-nums md:text-sm',
            isUp ? 'text-profit' : 'text-loss'
          )}
        >
          {isUp ? '+' : ''}
          {change != null ? change.toFixed(decimals) : ''}
          {changePercent != null ? ` (${changePercent.toFixed(2)}%)` : ''}
        </span>
      )}
    </div>
  )
}

interface LegQuoteProps {
  title: string
  symbol?: string
  ltp?: number
  change?: number
  changePercent?: number
  open?: number
  high?: number
  low?: number
  decimals?: number
  /** False when the symbol is already on screen (the underlying's own field). */
  showSymbol?: boolean
  /** The contract pickers for this leg. */
  contract: ReactNode
  /** The SL button, on the title line on a desktop. */
  action?: ReactNode
  /** One instrument across the terminal (equity or futures) rather than a leg of a pair. */
  single?: boolean
  className?: string
}

/**
 * One instrument's quote with its contract pickers: title and symbol, the
 * day's range, the last price with its change, and the open.
 */
export function LegQuote({
  title,
  symbol,
  ltp,
  change,
  changePercent,
  open,
  high,
  low,
  decimals = 2,
  showSymbol = true,
  contract,
  action,
  single = false,
  className,
}: LegQuoteProps) {
  return (
    <section
      className={cn(
        'grid min-w-0 content-start gap-x-3 gap-y-2 bg-surface px-3 py-3 md:px-4 xl:gap-y-3 xl:pt-1.5 xl:pb-3',
        single ? SINGLE_AREAS : LEG_AREAS,
        className
      )}
    >
      <div className="min-w-0 [grid-area:contract]">{contract}</div>
      <div className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-0.5 self-center [grid-area:head]">
        <span className={MICRO}>{title}</span>
        {showSymbol && (
          <span className="font-mono text-xs font-medium text-text-2">{symbol ?? '--'}</span>
        )}
      </div>
      {action && <div className="self-center justify-self-end [grid-area:action]">{action}</div>}
      <div className="self-center justify-self-end font-mono text-xs whitespace-nowrap text-text-3 [grid-area:open]">
        {open != null && <>O {open.toFixed(decimals)}</>}
      </div>
      <RangeBar
        className="[grid-area:range]"
        ltp={ltp}
        open={open}
        high={high}
        low={low}
        decimals={decimals}
      />
      <LastPrice
        ltp={ltp}
        change={change}
        changePercent={changePercent}
        decimals={decimals}
        single={single}
      />
    </section>
  )
}
