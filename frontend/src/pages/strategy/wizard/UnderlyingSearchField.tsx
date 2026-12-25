import { useEffect, useState } from 'react'
import { useUnderlyingSearch } from '@/api/strategy_module'
import { Input } from '@/components/ui/input'
import { cn } from '@/lib/utils'

/** A value that settles before it is used, so typing does not fan out a request per keystroke. */
function useDebouncedValue<T>(value: T, delayMs: number): T {
  const [settled, setSettled] = useState(value)
  useEffect(() => {
    const handle = setTimeout(() => setSettled(value), delayMs)
    return () => clearTimeout(handle)
  }, [value, delayMs])
  return settled
}

/**
 * Search for an underlying instead of choosing from a seeded handful.
 *
 * Stock F&O and MCX are open universes: a fixed list can only ever be wrong.
 * The lookup runs against the derivative exchange, so what comes back is
 * underlyings that actually have contracts listed.
 */
export function UnderlyingSearchField({
  id,
  value,
  onChange,
  searchExchange,
  placeholder,
}: {
  /** Only set where a <Label htmlFor> points at it; omitted inside leg cards,
   *  where the field is rendered once per leg and an id would repeat. */
  id?: string
  value: string
  onChange: (symbol: string) => void
  searchExchange: string
  placeholder: string
}) {
  const [open, setOpen] = useState(false)
  const debounced = useDebouncedValue(value, 300)
  const { results, isLoading, error } = useUnderlyingSearch(debounced, searchExchange, open)

  return (
    <div className="relative">
      <Input
        id={id}
        value={value}
        onChange={(event) => {
          onChange(event.target.value.toUpperCase())
          setOpen(true)
        }}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        onKeyDown={(event) => {
          if (event.key === 'Escape') setOpen(false)
        }}
        placeholder={placeholder}
        className="font-mono max-md:h-11"
        autoComplete="off"
      />
      {open && value.trim().length >= 2 && (
        <div className="bg-overlay border-line shadow-overlay absolute z-50 mt-1 max-h-60 w-full overflow-y-auto rounded-md border">
          {isLoading ? (
            <p className="text-text-2 p-3 text-center text-xs">Searching…</p>
          ) : error ? (
            <p className="text-loss p-3 text-center text-xs">{error}</p>
          ) : results.length === 0 ? (
            <p className="text-text-2 p-3 text-center text-xs">
              No underlying matches “{value}” on {searchExchange}.
            </p>
          ) : (
            <ul className="divide-grid divide-y">
              {results.map((result) => (
                <li key={result.symbol}>
                  <button
                    type="button"
                    // mousedown, not click: the input's blur would close the
                    // list before a click ever landed on it.
                    onMouseDown={(event) => {
                      event.preventDefault()
                      onChange(result.symbol)
                      setOpen(false)
                    }}
                    className={cn(
                      'text-foreground hover:bg-raised flex h-9 w-full items-center justify-between px-3 text-sm max-md:h-11',
                      result.symbol === value.toUpperCase() && 'bg-brand-soft font-medium'
                    )}
                  >
                    <span className="font-mono">{result.symbol}</span>
                    <span className="text-text-3 text-xs">{result.instruments}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  )
}
