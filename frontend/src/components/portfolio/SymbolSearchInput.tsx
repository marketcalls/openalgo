/**
 * Compact symbol search, the same pattern the scalping and websocket pages use.
 *
 * A plain text box makes the user remember exact tickers and offers no way to
 * find out they were wrong until the backtest fails with "no history". This
 * queries the instrument master as they type and returns a symbol that is
 * known to exist on the exchange they picked.
 */
import { useQuery } from '@tanstack/react-query'
import { Search } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { chartinkApi } from '@/api/chartink'
import { Input } from '@/components/ui/input'
import { cn } from '@/lib/utils'

interface Props {
  value: string
  exchange: 'NSE' | 'BSE'
  onSelect(symbol: string): void
  placeholder?: string
  className?: string
}

export function SymbolSearchInput({
  value,
  exchange,
  onSelect,
  placeholder = 'Search symbol',
  className,
}: Props) {
  const [query, setQuery] = useState(value)
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLDivElement>(null)

  // Follow the value when the parent changes it (Distribute Equally, presets).
  // Adjusted during render rather than in an effect, so the box never shows
  // the old text for a frame first.
  const [followed, setFollowed] = useState(value)
  if (value !== followed) {
    setFollowed(value)
    setQuery(value)
  }

  useEffect(() => {
    if (!open) return
    const close = (e: MouseEvent) => {
      if (!box.current?.contains(e.target as Node)) setOpen(false)
    }
    window.addEventListener('mousedown', close)
    return () => window.removeEventListener('mousedown', close)
  }, [open])

  // Two characters minimum: one letter matches most of the exchange and the
  // list is useless.
  const { data: results = [], isFetching } = useQuery({
    queryKey: ['portfolio', 'symsearch', exchange, query],
    queryFn: () => chartinkApi.searchSymbols(query.trim(), exchange),
    enabled: open && query.trim().length >= 2,
    staleTime: 60_000,
  })

  const choose = (symbol: string) => {
    setQuery(symbol)
    onSelect(symbol)
    setOpen(false)
  }

  return (
    <div ref={box} className={cn('relative', className)}>
      <Search
        aria-hidden="true"
        className="text-text-3 pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2"
      />
      <Input
        className="h-11 pl-8 font-mono md:h-9"
        value={query}
        placeholder={placeholder}
        onChange={(e) => {
          setQuery(e.target.value.toUpperCase())
          setOpen(true)
        }}
        onFocus={() => setOpen(true)}
        onKeyDown={(e) => {
          // Typing an exact ticker and pressing Enter should just work, without
          // waiting for the list.
          if (e.key === 'Enter') {
            e.preventDefault()
            choose(query.trim().toUpperCase())
          }
          if (e.key === 'Escape') setOpen(false)
        }}
        onBlur={() => onSelect(query.trim().toUpperCase())}
      />
      {open && query.trim().length >= 2 && (
        <div className="bg-overlay border-line shadow-overlay absolute z-50 mt-1 max-h-64 w-full min-w-72 overflow-y-auto rounded-lg border p-[3px]">
          {isFetching && results.length === 0 && (
            <div className="text-text-2 px-2.5 py-2 text-xs">Searching…</div>
          )}
          {!isFetching && results.length === 0 && (
            <div className="text-text-2 px-2.5 py-2 text-xs">
              Nothing on {exchange} matching “{query}”
            </div>
          )}
          {results.slice(0, 25).map((r) => (
            <button
              type="button"
              key={`${r.symbol}-${r.exchange}`}
              onMouseDown={(e) => {
                // mousedown, not click: the input's blur would close the list
                // before a click could land.
                e.preventDefault()
                choose(r.symbol)
              }}
              className="hover:bg-raised flex min-h-11 w-full items-center gap-2 rounded-sm px-2.5 text-left text-sm md:min-h-9"
            >
              <span className="text-foreground font-mono font-medium">{r.symbol}</span>
              <span className="text-text-2 min-w-0 text-xs [overflow-wrap:anywhere]">{r.name}</span>
              <span className="border-line text-text-2 ml-auto rounded-sm border px-1.5 font-mono text-xs">
                {r.exchange}
              </span>
            </button>
          ))}
        </div>
      )}
    </div>
  )
}
