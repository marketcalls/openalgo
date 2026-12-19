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
}: {
  label: string
  price?: number
  size?: number
  tone: string
}) {
  // A side with no price yet reads quiet, not in the side's colour.
  const known = price !== undefined && price > 0
  return (
    <div className="flex h-9 min-w-0 flex-1 items-center justify-between gap-2 px-3">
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
          'flex h-[101px] animate-pulse flex-col justify-center gap-3 rounded-md border p-3 motion-reduce:animate-none',
          RULE
        )}
      >
        <div className="h-4 w-24 rounded-sm bg-raised" />
        <div className="h-6 w-32 rounded-sm bg-raised" />
      </div>
    )
  }

  return (
    <div className={cn('flex min-w-0 flex-col overflow-hidden rounded-md border', RULE)}>
      {/* Instrument and last price */}
      <div className="flex h-16 items-center justify-between gap-3 px-3">
        <div className="flex min-w-0 items-center gap-2">
          {symbol && (
            <span className="truncate font-mono text-sm font-medium text-foreground">{symbol}</span>
          )}
          <Badge variant="secondary" className="font-mono">
            {exchange}
          </Badge>
        </div>
        <div className="flex shrink-0 flex-col items-end">
          <span
            className={cn(
              'font-mono text-2xl leading-8 font-medium whitespace-nowrap tabular-nums',
              ltp !== undefined ? 'text-foreground' : 'text-text-3'
            )}
          >
            {ltp !== undefined ? ltp.toFixed(2) : '--'}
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
        <QuoteSide label="Bid:" price={bidPrice} size={bidSize} tone="text-buy" />
        <div aria-hidden="true" className={cn('w-0 self-stretch border-l', RULE)} />
        <QuoteSide label="Ask:" price={askPrice} size={askSize} tone="text-sell" />
      </div>
    </div>
  )
}
