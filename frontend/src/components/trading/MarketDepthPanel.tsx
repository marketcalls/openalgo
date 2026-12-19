// components/trading/MarketDepthPanel.tsx
// Collapsible market depth display for PlaceOrderDialog

import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import { ChromeIcon } from '@/lib/trading/glyphs'
import { cn } from '@/lib/utils'

export interface DepthLevel {
  price: number
  quantity: number
  orders?: number
}

export interface MarketDepthPanelProps {
  depth?: {
    buy: DepthLevel[]
    sell: DepthLevel[]
  }
  isExpanded: boolean
  onToggle: () => void
  maxLevels?: number
}

/** A hairline between parts of the ladder: solid in Live, dashed in Analyzer. */
const RULE = 'border-line [--tw-border-style:var(--rule-style)]'

const MICRO =
  'text-xs leading-4 font-medium tracking-[0.06em] text-text-3 uppercase font-stretch-[90%]'

/**
 * One price level.
 *
 * The quantity bar belongs to the quantity column alone: it has its own track
 * between the quantity and the price, anchored at the price side and growing
 * outward from the centre of the ladder. Laid under the whole row it ran
 * beneath the price as well, and a price half on the bar and half off it reads
 * as two numbers.
 */
function DepthRow({
  price,
  quantity,
  maxQty,
  side,
}: {
  price: number
  quantity: number
  maxQty: number
  side: 'buy' | 'sell'
}) {
  const pct = maxQty > 0 ? Math.min((quantity / maxQty) * 100, 100) : 0
  const bid = side === 'buy'

  const qty = (
    <span className={cn('min-w-11 shrink-0 text-text-2', bid ? 'text-left' : 'text-right')}>
      {quantity.toLocaleString()}
    </span>
  )
  const track = (
    <span className={cn('flex h-4 min-w-0 flex-1', bid ? 'justify-end' : 'justify-start')}>
      <span
        className={cn(
          'h-4 transition-[width] duration-300 motion-reduce:transition-none',
          bid ? 'bg-buy-soft' : 'bg-sell-soft'
        )}
        style={{ width: `${pct}%` }}
      />
    </span>
  )
  const figure = (
    <span className={cn('shrink-0 font-medium', bid ? 'text-buy' : 'text-sell')}>
      {price.toFixed(2)}
    </span>
  )

  return (
    <div className="flex h-6 items-center gap-2 px-2 font-mono text-xs leading-4">
      {bid ? (
        <>
          <span className="flex min-w-0 flex-1 items-center gap-2">
            {qty}
            {track}
          </span>
          {figure}
        </>
      ) : (
        <>
          {figure}
          <span className="flex min-w-0 flex-1 items-center gap-2">
            {track}
            {qty}
          </span>
        </>
      )}
    </div>
  )
}

export function MarketDepthPanel({
  depth,
  isExpanded,
  onToggle,
  maxLevels = 5,
}: MarketDepthPanelProps) {
  const buyLevels = depth?.buy?.slice(0, maxLevels) ?? []
  const sellLevels = depth?.sell?.slice(0, maxLevels) ?? []

  // Calculate max quantity for the bar scaling
  const maxBuyQty = Math.max(...buyLevels.map((l) => l.quantity), 1)
  const maxSellQty = Math.max(...sellLevels.map((l) => l.quantity), 1)
  const maxQty = Math.max(maxBuyQty, maxSellQty)

  const hasDepth = buyLevels.length > 0 || sellLevels.length > 0

  return (
    <Collapsible open={isExpanded} onOpenChange={onToggle} className="flex flex-col gap-2">
      {/* A full row of 44 on a phone, where a finger opens it; 28 on the desk. */}
      <CollapsibleTrigger className="flex h-7 w-full items-center justify-between gap-2 rounded-md bg-raised px-2 text-text-2 transition-colors duration-120 hover:bg-pressed hover:text-foreground focus-visible:outline-solid focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring motion-reduce:transition-none max-md:h-11 max-md:px-3">
        <span className="text-xs leading-4 font-medium max-md:text-sm max-md:leading-5">
          {isExpanded ? 'Hide' : 'Show'} Market Depth
        </span>
        {/* The bracket marks stay in the accessible name, which they have
            always been part of; the chevron is what the eye reads. */}
        <span className="sr-only">{isExpanded ? '[-]' : '[+]'}</span>
        <ChromeIcon id={isExpanded ? 'chevron-up' : 'chevron-down'} size={16} />
      </CollapsibleTrigger>

      <CollapsibleContent>
        {!hasDepth ? (
          <div className="py-4 text-center text-sm text-text-2">No depth data available</div>
        ) : (
          <div className={cn('overflow-hidden rounded-md border', RULE)}>
            {/* Header */}
            <div className={cn('grid grid-cols-2 border-b', RULE)}>
              <div className="flex h-6 items-center justify-end px-2">
                <span className={MICRO}>Bids</span>
              </div>
              <div className={cn('flex h-6 items-center border-l px-2', RULE)}>
                <span className={MICRO}>Asks</span>
              </div>
            </div>

            {/* Depth rows */}
            <div className="grid grid-cols-2">
              {/* Buy side (bids) */}
              <div className="divide-y divide-grid">
                {buyLevels.length > 0 ? (
                  buyLevels.map((level, idx) => (
                    // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- a depth row is a price level by rank (best, second best, ...), so its position is its identity; keying by price would remount every row on each tick
                    <DepthRow
                      key={`buy-${idx}`}
                      price={level.price}
                      quantity={level.quantity}
                      maxQty={maxQty}
                      side="buy"
                    />
                  ))
                ) : (
                  <div className="flex h-6 items-center justify-center text-xs text-text-3">--</div>
                )}
              </div>

              {/* Sell side (asks) */}
              <div className={cn('divide-y divide-grid border-l', RULE)}>
                {sellLevels.length > 0 ? (
                  sellLevels.map((level, idx) => (
                    // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- a depth row is a price level by rank (best, second best, ...), so its position is its identity; keying by price would remount every row on each tick
                    <DepthRow
                      key={`sell-${idx}`}
                      price={level.price}
                      quantity={level.quantity}
                      maxQty={maxQty}
                      side="sell"
                    />
                  ))
                ) : (
                  <div className="flex h-6 items-center justify-center text-xs text-text-3">--</div>
                )}
              </div>
            </div>

            {/* Total row */}
            <div className={cn('grid grid-cols-2 border-t bg-raised', RULE)}>
              <div className="flex h-6 items-center justify-between gap-2 px-2 text-xs leading-4">
                <span className="font-mono font-medium text-buy">
                  {buyLevels.reduce((sum, l) => sum + l.quantity, 0).toLocaleString()}
                </span>
                <span className="text-text-3">Total</span>
              </div>
              <div
                className={cn(
                  'flex h-6 items-center justify-between gap-2 border-l px-2 text-xs leading-4',
                  RULE
                )}
              >
                <span className="text-text-3">Total</span>
                <span className="font-mono font-medium text-sell">
                  {sellLevels.reduce((sum, l) => sum + l.quantity, 0).toLocaleString()}
                </span>
              </div>
            </div>
          </div>
        )}
      </CollapsibleContent>
    </Collapsible>
  )
}
