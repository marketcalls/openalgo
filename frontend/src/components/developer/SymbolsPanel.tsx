import { Search, X } from 'lucide-react'
import type { RefObject } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Spinner } from '@/components/ui/page-loader'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { cn } from '@/lib/utils'
import { RULE } from './streamStyles'

export interface SymbolSearchResult {
  symbol: string
  name: string
  exchange: string
  token: string
}

interface SymbolChipData {
  symbol: string
  exchange: string
  subscriptions: Set<string>
}

interface SymbolsPanelProps {
  searchRef: RefObject<HTMLDivElement | null>
  searchQuery: string
  onSearchQueryChange: (query: string) => void
  onSearchFocus: () => void
  isSearching: boolean
  showResults: boolean
  results: SymbolSearchResult[]
  onPick: (symbol: string, exchange: string) => void
  searchExchange: string
  onSearchExchangeChange: (exchange: string) => void
  exchanges: Array<{ value: string; label: string }>
  symbols: Array<[string, SymbolChipData]>
  onRemove: (symbol: string, exchange: string) => void
  isConnected: boolean
  depthLevel: number
  onSubscribeAll: (mode: string) => void
  onUnsubscribeAll: () => void
  onClearAll: () => void
}

const BULK = 'max-md:h-11 max-md:px-[15px] max-md:text-sm'

/** Search and add symbols, the added symbols as chips, and the bulk subscriptions. */
export function SymbolsPanel({
  searchRef,
  searchQuery,
  onSearchQueryChange,
  onSearchFocus,
  isSearching,
  showResults,
  results,
  onPick,
  searchExchange,
  onSearchExchangeChange,
  exchanges,
  symbols,
  onRemove,
  isConnected,
  depthLevel,
  onSubscribeAll,
  onUnsubscribeAll,
  onClearAll,
}: SymbolsPanelProps) {
  return (
    <section
      className={cn(
        'flex flex-col gap-3 border-b border-line bg-surface px-4 py-3 max-xl:px-3',
        RULE
      )}
    >
      <div className="grid gap-2 max-md:grid-cols-[minmax(0,1fr)_minmax(0,9rem)]">
        <div className="relative" ref={searchRef}>
          <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-text-3" />
          <Input
            type="text"
            placeholder="Search symbols..."
            value={searchQuery}
            onChange={(e) => onSearchQueryChange(e.target.value)}
            onFocus={onSearchFocus}
            className="pl-8 max-md:h-11"
          />
          {isSearching && (
            <Spinner className="absolute top-1/2 right-2.5 -translate-y-1/2 text-text-3" />
          )}

          {showResults && results.length > 0 && (
            <div className="absolute z-50 mt-1 w-full overflow-hidden rounded-md border border-line bg-overlay shadow-[var(--overlay-shadow)]">
              {results.map((result) => (
                <div
                  key={`${result.exchange}:${result.symbol}`}
                  className="flex cursor-pointer items-center justify-between gap-3 border-b border-line px-3 py-2 transition-colors last:border-0 hover:bg-raised"
                  onClick={() => onPick(result.symbol, result.exchange)}
                >
                  <div className="min-w-0">
                    <span className="font-mono text-sm font-medium text-foreground">
                      {result.symbol}
                    </span>
                    <p className="line-clamp-1 text-xs text-text-2">{result.name}</p>
                  </div>
                  <Badge variant="secondary" className="font-mono">
                    {result.exchange}
                  </Badge>
                </div>
              ))}
            </div>
          )}
        </div>

        <Select value={searchExchange} onValueChange={onSearchExchangeChange}>
          <SelectTrigger className="max-md:data-[size=default]:h-11">
            <SelectValue placeholder="All Exchanges" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="_all">All Exchanges</SelectItem>
            {exchanges.map((ex) => (
              <SelectItem key={ex.value} value={ex.value} className="font-mono">
                {ex.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      <div className="flex flex-wrap gap-1.5">
        {symbols.map(([key, data]) => (
          <span
            key={key}
            className="inline-flex h-6 items-center gap-1.5 rounded-sm bg-raised pr-0.5 pl-2 font-mono text-xs text-foreground max-md:h-11"
          >
            {key}
            {data.subscriptions.size > 0 && (
              <span aria-hidden="true" className="size-1.5 rounded-full bg-profit" />
            )}
            <button
              type="button"
              onClick={() => onRemove(data.symbol, data.exchange)}
              className="flex size-5 items-center justify-center rounded-sm text-text-2 outline-ring transition-colors hover:bg-pressed hover:text-foreground focus-visible:outline-2 max-md:size-11"
            >
              <X className="size-3 max-md:size-4" />
            </button>
          </span>
        ))}
        {symbols.length === 0 && (
          <span className="text-sm text-text-3">No symbols. Search to add.</span>
        )}
      </div>

      <div className="flex flex-wrap gap-1.5">
        <Button
          onClick={() => onSubscribeAll('LTP')}
          variant="outline"
          disabled={!isConnected}
          size="sm"
          className={BULK}
        >
          LTP All
        </Button>
        <Button
          onClick={() => onSubscribeAll('Quote')}
          variant="outline"
          disabled={!isConnected}
          size="sm"
          className={BULK}
        >
          Quote All
        </Button>
        <Button
          onClick={() => onSubscribeAll('Depth')}
          variant="outline"
          disabled={!isConnected}
          size="sm"
          className={BULK}
        >
          Depth {depthLevel > 5 ? depthLevel : ''} All
        </Button>
        <Button
          onClick={onUnsubscribeAll}
          variant="outline"
          disabled={!isConnected}
          size="sm"
          className={BULK}
        >
          Unsub All
        </Button>
        <Button onClick={onClearAll} variant="outline" size="sm" className={BULK}>
          Clear All
        </Button>
      </div>
    </section>
  )
}
