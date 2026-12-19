// components/trading/QuoteHeader.tsx
// Real-time quote header display for PlaceOrderDialog

import { Badge } from '@/components/ui/badge'
import { cn } from '@/lib/utils'

export interface QuoteHeaderProps {
  /** The instrument, shown before its exchange tag when given. */
  symbol?: string
  exchange: string
  ltp?: number
  prevClose?: number
  change?: number
  changePercent?: number
  bidPrice?: number
  askPrice?: number
  bidSize?: number
  askSize?: number
  isLoading?: boolean
  /**
   * The sign of the currency the last price is quoted in. A phone prints it
   * quiet before the figure, as the dock prints money; the desk shows the
   * figure alone.
   */
  currency?: string
}

/** The frame's hairline: solid in Live, dashed in Analyze. */
const RULE = 'border-line [--tw-border-style:var(--rule-style)]'

/** A field label in the dense terminal forms. */
const MICRO =
  'shrink-0 text-xs font-medium leading-4 tracking-[0.06em] whitespace-nowrap text-text-3 uppercase font-stretch-[90%]'

/** One side of the touch: its best price and the size resting there. */
function QuoteSide({
  label,
  price,
  size,
  tone,
  edge,
}: {
  label: string
  price?: number
  size?: number
  tone: string
  /** The side of the row this half stands against, which a phone packs it to. */
  edge: 'start' | 'end'
}) {
  // A side with no price yet reads quiet, not in the side's colour.
  const known = price !== undefined && price > 0
  return (
    <div
      className={cn(
        'flex h-9 min-w-0 flex-1 items-center justify-between gap-2 px-3 max-md:h-7 max-md:px-0',
        edge === 'start' ? 'max-md:justify-start' : 'max-md:justify-end'
      )}
    >
      <span className={MICRO}>{label}</span>
      <span className="flex min-w-0 items-baseline gap-2">
        <span
          className={cn(
            'font-mono text-sm font-medium whitespace-nowrap tabular-nums',
            known ? tone : 'text-text-3'
          )}
        >
          {known ? price.toFixed(2) : '--'}
        </span>
        {size !== undefined && size > 0 && (
          <span className="font-mono text-xs whitespace-nowrap text-text-3 tabular-nums">
            x{size.toLocaleString()}
          </span>
        )}
      </span>
    </div>
  )
}

export function QuoteHeader({
  symbol,
  exchange,
  ltp,
  prevClose,
  change,
  changePercent,
  bidPrice,
  askPrice,
  bidSize,
  askSize,
  isLoading,
  currency,
}: QuoteHeaderProps) {
  // Calculate change from prevClose if not provided
  const displayChange = change ?? (ltp && prevClose ? ltp - prevClose : undefined)
  const displayChangePercent =
    changePercent ?? (displayChange && prevClose ? (displayChange / prevClose) * 100 : undefined)

  const isPositive = displayChange !== undefined && displayChange >= 0

  if (isLoading) {
    return (
      <div
        className={cn(
          'flex h-[101px] animate-pulse flex-col justify-center gap-3 rounded-md border p-3 motion-reduce:animate-none max-md:h-[61px] max-md:gap-2 max-md:border-0 max-md:p-0',
          RULE
        )}
      >
        <div className="h-4 w-24 rounded-sm bg-raised" />
        <div className="h-6 w-32 rounded-sm bg-raised" />
      </div>
    )
  }

  // On a phone the quote is two bare rows under the sheet's title, which
  // already names the instrument: the exchange with the last price and its
  // change on one line, a hairline, then the bid and the ask. The desk keeps
  // the framed card with the instrument in it.
  return (
    <div
      className={cn(
        'flex min-w-0 flex-col overflow-hidden rounded-md border max-md:rounded-none max-md:border-0',
        RULE
      )}
    >
      {/* Instrument and last price */}
      <div className="flex h-16 items-center justify-between gap-3 px-3 max-md:h-8 max-md:px-0">
        <div className="flex min-w-0 items-center gap-2">
          {symbol && (
            <span className="truncate font-mono text-sm font-medium text-foreground max-md:hidden">
              {symbol}
            </span>
          )}
          <Badge variant="secondary" className="font-mono">
            {exchange}
          </Badge>
        </div>
        <div className="flex shrink-0 flex-col items-end max-md:flex-row max-md:items-baseline max-md:gap-2">
          <span className="flex items-baseline gap-0.5">
            {currency && ltp !== undefined && (
              <span className="text-sm text-text-3 md:hidden">{currency}</span>
            )}
            <span
              className={cn(
                'font-mono text-2xl leading-8 font-medium whitespace-nowrap tabular-nums max-md:text-lg',
                ltp !== undefined ? 'text-foreground' : 'text-text-3'
              )}
            >
              {ltp !== undefined ? ltp.toFixed(2) : '--'}
            </span>
          </span>
          {displayChange !== undefined && (
            <span
              className={cn(
                'font-mono text-xs leading-4 font-medium whitespace-nowrap tabular-nums',
                isPositive ? 'text-profit' : 'text-loss'
              )}
            >
              {isPositive ? '+' : ''}
              {displayChange.toFixed(2)}
              {displayChangePercent !== undefined && (
                <span className="ml-1">
                  ({isPositive ? '+' : ''}
                  {displayChangePercent.toFixed(2)}%)
                </span>
              )}
            </span>
          )}
        </div>
      </div>

      {/* Bid and ask: the bid on the buy side's blue, the ask on the sell side's orange */}
      <div className={cn('flex border-t', RULE)}>
        <QuoteSide label="Bid:" price={bidPrice} size={bidSize} tone="text-buy" edge="start" />
        <div aria-hidden="true" className={cn('w-0 self-stretch border-l max-md:hidden', RULE)} />
        <QuoteSide label="Ask:" price={askPrice} size={askSize} tone="text-sell" edge="end" />
      </div>
    </div>
  )
}
