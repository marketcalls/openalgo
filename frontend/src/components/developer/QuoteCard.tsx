import { ChevronDown, ChevronRight } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { formatPrice, formatTime, formatVolume, splitCurrency } from './streamFormat'
import { MICRO } from './streamStyles'

export interface MarketData {
  ltp?: number
  open?: number
  high?: number
  low?: number
  close?: number
  volume?: number
  change?: number
  change_percent?: number
  timestamp?: string
  depth?: {
    buy: Array<{ price: number; quantity: number; orders?: number }>
    sell: Array<{ price: number; quantity: number; orders?: number }>
  }
}

export type StreamMode = 'LTP' | 'Quote' | 'Depth'

const MODES: readonly StreamMode[] = ['LTP', 'Quote', 'Depth']

interface DepthSideProps {
  label: string
  levels: Array<{ price: number; quantity: number }>
  depthLevel: number
  side: 'buy' | 'sell'
}

/**
 * One side of the book: price at the left, quantity at the right in the
 * side's colour, and a bar behind the row scaled to the side's largest
 * quantity, growing from the left for bids and from the right for asks.
 */
function DepthSide({ label, levels, depthLevel, side }: DepthSideProps) {
  const maxQty = Math.max(1, ...levels.map((l) => l.quantity))
  return (
    <div className="min-w-0">
      <div className={cn(MICRO, 'sticky top-0 z-10 bg-surface pb-1')}>{label}</div>
      {levels.slice(0, depthLevel).map((level, i) => (
        <div
          // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- the level's place in the book is its identity (best price, then the next), and the price under it changes on every tick
          key={i}
          className="relative flex h-7 items-center gap-2 px-1.5"
        >
          <span
            aria-hidden="true"
            className={cn(
              'absolute inset-y-0.5',
              side === 'buy' ? 'left-0 bg-buy-soft' : 'right-0 bg-sell-soft'
            )}
            style={{ width: `${Math.min((level.quantity / maxQty) * 100, 100)}%` }}
          />
          <span className="relative flex-1 font-mono text-xs text-text-2 tabular-nums">
            {formatPrice(level.price)}
          </span>
          <span
            className={cn(
              'relative font-mono text-xs font-medium tabular-nums',
              side === 'buy' ? 'text-buy' : 'text-sell'
            )}
          >
            {level.quantity.toLocaleString()}
          </span>
        </div>
      ))}
    </div>
  )
}

interface QuoteCardProps {
  /** "{EXCHANGE}:{SYMBOL}", as the page keys its symbols. */
  label: string
  data: MarketData
  subscriptions: Set<string>
  lastUpdate?: number
  depthLevel: number
  expanded: boolean
  depthExpanded: boolean
  onToggleCard: () => void
  onToggleDepth: () => void
  onModeClick: (mode: StreamMode) => void
  formatCurrency: (value: number) => string
}

/**
 * One subscribed symbol: its mode toggles, the last price and change, the
 * OHLCV cells and the depth ladder. A dot after the symbol shows while the
 * last tick is under 5 s old.
 */
export function QuoteCard({
  label,
  data,
  subscriptions,
  lastUpdate,
  depthLevel,
  expanded,
  depthExpanded,
  onToggleCard,
  onToggleDepth,
  onModeClick,
  formatCurrency,
}: QuoteCardProps) {
  const change = data.change ?? 0
  const changePct = data.change_percent ?? 0
  const isPositive = change >= 0
  const hasLtp = data.ltp !== undefined
  const isLive = !!(lastUpdate && Date.now() - lastUpdate < 5000)
  const ltp = hasLtp ? splitCurrency(formatCurrency(data.ltp as number)) : null

  const cells: Array<{ label: string; value?: number; volume?: boolean }> = [
    { label: 'Open', value: data.open },
    { label: 'High', value: data.high },
    { label: 'Low', value: data.low },
    { label: 'Close', value: data.close },
    { label: 'Vol', value: data.volume, volume: true },
  ]

  return (
    <div className="@container flex min-w-0 flex-col gap-3 px-4 py-3 max-xl:px-3">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-2">
        <Button
          variant="ghost"
          size="icon-xs"
          onClick={onToggleCard}
          className="-ml-1 max-md:size-11"
        >
          {expanded ? <ChevronDown /> : <ChevronRight />}
        </Button>
        <span className="min-w-0 font-mono text-sm font-medium [overflow-wrap:anywhere] text-foreground">
          {label}
        </span>
        {isLive && <span aria-hidden="true" className="size-1.5 shrink-0 rounded-full bg-profit" />}
        <div className="ml-auto flex gap-1 max-md:ml-0 max-md:grid max-md:basis-full max-md:grid-cols-3">
          {MODES.map((mode) => {
            const isActive = subscriptions.has(mode)
            return (
              <button
                type="button"
                key={mode}
                onClick={() => onModeClick(mode)}
                className={cn(
                  'h-6 rounded-sm px-2 font-mono text-xs font-medium transition-colors outline-ring focus-visible:outline-2 max-md:h-11',
                  isActive
                    ? 'bg-brand-soft text-brand'
                    : 'bg-raised text-text-2 hover:bg-pressed hover:text-foreground'
                )}
              >
                {mode === 'Depth' && depthLevel > 5 ? `D${depthLevel}` : mode}
              </button>
            )
          })}
        </div>
      </div>

      <div className="flex items-end justify-between gap-3">
        <div className="min-w-0">
          <div className={MICRO}>LTP</div>
          <div className="flex items-baseline gap-1 font-mono text-[30px] leading-9 font-medium text-foreground tabular-nums">
            {ltp ? (
              <>
                {ltp.glyph && <span className="text-lg leading-7 text-text-3">{ltp.glyph}</span>}
                {ltp.figure}
              </>
            ) : (
              <span className="text-text-3">--</span>
            )}
          </div>
        </div>
        {hasLtp && (
          <span
            className={cn(
              'font-mono text-sm font-medium tabular-nums',
              isPositive ? 'text-profit' : 'text-loss'
            )}
          >
            {isPositive ? '+' : ''}
            {changePct.toFixed(2)}%
          </span>
        )}
      </div>

      {/* Five cells across when the card has room for an 11-character price in
          each (1,40,000.00); a narrower card, two across at 1280 to 1919 or a
          phone, sets them three and two. A figure never truncates. */}
      {(expanded || hasLtp) && (
        <div className="grid grid-cols-5 rounded-sm bg-raised @max-[32rem]:grid-cols-3 @max-[32rem]:gap-y-1">
          {cells.map((item) => (
            <div key={item.label} className="min-w-0 px-2 py-1">
              <div className={MICRO}>{item.label}</div>
              <div className="font-mono text-xs font-medium [overflow-wrap:anywhere] text-foreground tabular-nums">
                {item.value !== undefined
                  ? item.volume
                    ? formatVolume(item.value)
                    : formatPrice(item.value)
                  : '--'}
              </div>
            </div>
          ))}
        </div>
      )}

      {data.depth && (
        <div>
          <button
            type="button"
            onClick={onToggleDepth}
            className="flex items-center gap-1.5 rounded-sm text-xs text-text-2 outline-ring transition-colors hover:text-foreground focus-visible:outline-2 max-md:min-h-11"
          >
            <ChevronDown
              className={cn('size-3.5 transition-transform', depthExpanded && 'rotate-180')}
            />
            Market Depth ({data.depth.buy.length}/{data.depth.sell.length})
          </button>

          {depthExpanded && (
            <div className="mt-2 grid max-h-[400px] grid-cols-2 gap-4 overflow-y-auto">
              <DepthSide label="Bids" levels={data.depth.buy} depthLevel={depthLevel} side="buy" />
              <DepthSide
                label="Asks"
                levels={data.depth.sell}
                depthLevel={depthLevel}
                side="sell"
              />
            </div>
          )}
        </div>
      )}

      <div className="font-mono text-xs text-text-3 tabular-nums">{formatTime(data.timestamp)}</div>
    </div>
  )
}
