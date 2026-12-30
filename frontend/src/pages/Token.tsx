import { Check, ChevronDown, History, Info, Search, Trash2, X } from 'lucide-react'
import { type ReactNode, useCallback, useEffect, useEffectEvent, useRef, useState } from 'react'
import { useNavigate } from 'react-router'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Spinner } from '@/components/ui/page-loader'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetTrigger } from '@/components/ui/sheet'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { useSupportedExchanges } from '@/hooks/useSupportedExchanges'
import { PHONE_QUERY } from '@/lib/breakpoints'
import { MICRO, RULE } from '@/lib/classes'
import { readJsonReply } from '@/lib/jsonReply'
import { cn } from '@/lib/utils'

interface SearchResult {
  symbol: string
  name: string
  exchange: string
  token: string
  expiry?: string
  strike?: number
}

interface SearchHistoryEntry {
  symbol: string
  // Comma-joined for backwards compat with older entries that used a single string
  exchange: string
  // Comma-joined: Underlying and Expiry each take several values
  underlying?: string
  expiry?: string
  // Comma-joined ("FUT", "FUT,CE")
  instrumentType?: string
  strikeMin?: string
  strikeMax?: string
  strikesAtm?: string
  ts: number
}

const HISTORY_KEY = 'openalgo:search-history'
const HISTORY_MAX = 10

function loadHistory(): SearchHistoryEntry[] {
  try {
    const raw = localStorage.getItem(HISTORY_KEY)
    if (!raw) return []
    const parsed = JSON.parse(raw)
    if (!Array.isArray(parsed)) return []
    return parsed.slice(0, HISTORY_MAX)
  } catch {
    return []
  }
}

function saveHistory(entries: SearchHistoryEntry[]): void {
  try {
    localStorage.setItem(HISTORY_KEY, JSON.stringify(entries.slice(0, HISTORY_MAX)))
  } catch {
    // ignore quota / privacy errors
  }
}

function historyKey(e: SearchHistoryEntry): string {
  return [
    e.symbol,
    e.exchange,
    e.underlying || '',
    e.expiry || '',
    e.instrumentType || '',
    e.strikeMin || '',
    e.strikeMax || '',
    e.strikesAtm || '',
  ].join('|')
}

function formatHistoryLabel(e: SearchHistoryEntry): string {
  const parts: string[] = []
  if (e.symbol) parts.push(e.symbol)
  if (e.exchange) parts.push(e.exchange)
  const filters: string[] = []
  if (e.underlying) filters.push(e.underlying)
  if (e.instrumentType) filters.push(e.instrumentType)
  if (e.expiry) filters.push(e.expiry)
  if (e.strikeMin || e.strikeMax) filters.push(`${e.strikeMin || '*'}-${e.strikeMax || '*'}`)
  if (e.strikesAtm) filters.push(`ATM±${e.strikesAtm}`)
  if (filters.length) parts.push(`[${filters.join(' ')}]`)
  return parts.join(' · ') || '(empty)'
}

/** Split a stored comma-joined filter back into its values. */
function parseCsvList(value: string | undefined): string[] {
  return (value || '')
    .split(',')
    .map((v) => v.trim())
    .filter(Boolean)
}

// EXCHANGES and FNO_EXCHANGES are now dynamic — provided by useSupportedExchanges() hook

/**
 * The page reaches the status strip, so the two lower panels and the hairline
 * between them run to the bottom of the space the frame leaves (--frame-h).
 */
const BODY_HEIGHT = 'md:min-h-[calc(100dvh-var(--frame-h))]'

/** One panel's title band. */
function PanelHeader({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return (
    <div
      className={cn(
        'flex min-h-10 items-center justify-between gap-2 border-b border-line px-3 xl:px-4',
        RULE
      )}
    >
      <h2 className="flex items-center gap-2 text-sm leading-5 font-semibold text-foreground">
        {children}
      </h2>
      {action}
    </div>
  )
}

/** One tips row: what to type on the left, the example in mono on the right. */
function TipRow({ label, children }: { label: string; children: ReactNode }) {
  return (
    <li className="flex min-h-7 items-baseline justify-between gap-4 border-b border-grid py-1 text-xs leading-4 last:border-0">
      <span className="shrink-0 text-text-2">{label}</span>
      <span className="text-right font-mono text-foreground">{children}</span>
    </li>
  )
}

/**
 * A filter that takes several values at once — the shape the Exchange picker
 * already had, so Underlying and Expiry behave the same way (issue #2977).
 * The popover from 768 and the bottom sheet below it open the same list.
 */
function MultiPicker({
  title,
  placeholder,
  options,
  selected,
  onToggle,
  onClear,
}: {
  title: string
  placeholder: string
  options: string[]
  selected: string[]
  onToggle: (value: string) => void
  onClear: () => void
}) {
  // The popover from 768 and the bottom sheet below it, mounted where drawn so
  // only one of them is in the page at a time.
  const phone = useMediaQuery(PHONE_QUERY)
  const chosen = new Set(selected)
  const list = (
    <>
      <div className="flex min-h-8 items-center justify-between px-2 text-xs text-text-3 max-md:min-h-11 max-md:text-sm">
        <span>Pick one or more</span>
        {selected.length > 0 ? (
          <button
            type="button"
            onClick={onClear}
            className="rounded-sm px-1 text-text-2 hover:text-foreground focus-visible:outline-2 focus-visible:outline-ring max-md:min-h-11"
          >
            Clear
          </button>
        ) : null}
      </div>
      <div className="space-y-px">
        {options.map((value) => {
          const checked = chosen.has(value)
          return (
            <label
              key={value}
              className={cn(
                'flex h-8 cursor-pointer items-center gap-2 rounded-sm px-2 text-sm hover:bg-raised max-md:h-11',
                checked && 'bg-pressed hover:bg-pressed'
              )}
            >
              <Checkbox checked={checked} onCheckedChange={() => onToggle(value)} />
              <span className="flex-1 font-mono">{value}</span>
              {checked ? <Check className="size-3.5 text-foreground" /> : null}
            </label>
          )
        })}
      </div>
    </>
  )

  const label =
    selected.length === 0
      ? placeholder
      : selected.length === 1
        ? selected[0]
        : `${selected.length} selected`

  const trigger = (className?: string) => (
    <Button
      type="button"
      variant="outline"
      aria-label={title}
      className={cn(
        'w-full justify-between border-edge bg-raised px-[9px] font-normal hover:bg-raised data-[state=open]:border-brand data-[state=open]:bg-raised',
        className
      )}
    >
      <span
        className={cn(
          'truncate text-left',
          selected.length === 0 && 'text-text-3',
          selected.length === 1 && 'font-mono'
        )}
      >
        {label}
      </span>
      <ChevronDown className="size-4 shrink-0 text-text-3" />
    </Button>
  )

  return (
    <div>
      {phone ? (
        <Sheet>
          <SheetTrigger asChild>{trigger('h-11 text-base')}</SheetTrigger>
          <SheetContent
            side="bottom"
            className="max-h-[85dvh] gap-0 pb-[env(safe-area-inset-bottom)]"
          >
            <SheetHeader className="pr-14">
              <SheetTitle>{title}</SheetTitle>
            </SheetHeader>
            <div className="overflow-y-auto px-2 pb-4">{list}</div>
          </SheetContent>
        </Sheet>
      ) : (
        <Popover>
          <PopoverTrigger asChild>{trigger()}</PopoverTrigger>
          <PopoverContent className="max-h-80 w-64 overflow-auto p-1" align="start">
            {list}
          </PopoverContent>
        </Popover>
      )}
    </div>
  )
}

export default function Token() {
  // Below 768 the form is one column: Search Symbol is drawn beside Exchange
  // from 768 and under every field on a phone, and it is mounted where it is
  // drawn so Tab follows the screen.
  const phone = useMediaQuery(PHONE_QUERY)
  const { allExchanges, fnoExchanges, isCrypto } = useSupportedExchanges()
  const navigate = useNavigate()
  const [symbol, setSymbol] = useState('')
  const [exchanges, setExchanges] = useState<string[]>([])
  const [selectedUnderlyings, setSelectedUnderlyings] = useState<string[]>([])
  const [instrumentTypes, setInstrumentTypes] = useState<string[]>([])
  const [selectedExpiries, setSelectedExpiries] = useState<string[]>([])
  const [strikeMin, setStrikeMin] = useState('')
  const [strikeMax, setStrikeMax] = useState('')
  const [strikesAtm, setStrikesAtm] = useState('')

  const [underlyings, setUnderlyings] = useState<string[]>([])
  const [expiries, setExpiries] = useState<string[]>([])
  const [searchResults, setSearchResults] = useState<SearchResult[]>([])
  const [showResults, setShowResults] = useState(false)
  const [isLoading, setIsLoading] = useState(false)
  const [isFnoLoading, setIsFnoLoading] = useState(false)
  const [symbolError, setSymbolError] = useState('')
  const [history, setHistory] = useState<SearchHistoryEntry[]>(() => loadHistory())

  // Refs for click-outside handling and request tracking
  const inputWrapperRef = useRef<HTMLDivElement>(null)

  // FNO filter section is enabled only when a SINGLE exchange is selected and
  // it's an F&O exchange. Multi-exchange selections suppress these filters
  // because expiries/underlyings are exchange-specific.
  const exchange = exchanges.length === 1 ? exchanges[0] : ''
  const isFnoExchange = exchanges.length === 1 && fnoExchanges.some((ex) => ex.value === exchange)
  const exchangeCsv = exchanges.join(',')
  const instrumentTypeCsv = instrumentTypes.join(',')
  const underlyingCsv = selectedUnderlyings.join(',')
  const expiryCsv = selectedExpiries.join(',')

  const toggleExchange = (value: string) => {
    setExchanges((prev) =>
      prev.includes(value) ? prev.filter((v) => v !== value) : [...prev, value]
    )
  }

  const toggleInstrumentType = (value: string) => {
    setInstrumentTypes((prev) =>
      prev.includes(value) ? prev.filter((v) => v !== value) : [...prev, value]
    )
  }

  const toggleUnderlying = (value: string) => {
    setSelectedUnderlyings((prev) =>
      prev.includes(value) ? prev.filter((v) => v !== value) : [...prev, value]
    )
  }

  const toggleExpiry = (value: string) => {
    setSelectedExpiries((prev) =>
      prev.includes(value) ? prev.filter((v) => v !== value) : [...prev, value]
    )
  }

  const resetFnoFilters = useCallback(() => {
    setSelectedUnderlyings([])
    setInstrumentTypes([])
    setSelectedExpiries([])
    setStrikeMin('')
    setStrikeMax('')
    setStrikesAtm('')
  }, [])

  // Fetch underlyings when exchange changes to FNO
  useEffect(() => {
    if (!isFnoExchange) {
      setUnderlyings([])
      setExpiries([])
      resetFnoFilters()
      return
    }

    // Dropped when the exchange changes, including to one without F&O, so a
    // late reply never fills the lists for an exchange no longer selected.
    let cancelled = false
    setIsFnoLoading(true)

    const fetchData = async () => {
      try {
        // include_futures=true so MCX commodities with only live FUT contracts
        // (NATURALGASMINI, COPPER, LEADMINI, ...) appear in the dropdown.
        // Option-chain pages keep the default (options-only) behaviour.
        const underlyingsRes = await fetch(
          `/search/api/underlyings?exchange=${exchange}&include_futures=true`,
          { credentials: 'include' }
        )

        if (cancelled) return

        if (underlyingsRes.ok) {
          const data = await underlyingsRes.json()
          if (cancelled) return
          if (data.status === 'success' && Array.isArray(data.underlyings)) {
            setUnderlyings(data.underlyings)
          }
        }
      } catch (_error) {
      } finally {
        if (!cancelled) setIsFnoLoading(false)
      }
    }

    fetchData()
    return () => {
      cancelled = true
      setIsFnoLoading(false)
    }
  }, [exchange, isFnoExchange, resetFnoFilters])

  // Fetch expiries for the exchange, and for each underlying picked: a trader
  // comparing two underlyings wants the union of their expiries in one list.
  useEffect(() => {
    if (!isFnoExchange) return

    // Dropped when the selection changes, so the expiries of what was picked
    // before can never replace those of what is picked now. Each underlying's
    // list is fetched; the union is what a trader wants to see.
    const controller = new AbortController()
    let cancelled = false
    const loadExpiries = async () => {
      try {
        const scope = selectedUnderlyings.length > 0 ? selectedUnderlyings : ['']
        const replies = await Promise.all(
          scope.map(async (underlying) => {
            const params = new URLSearchParams({ exchange })
            if (underlying) params.append('underlying', underlying)
            const response = await fetch(`/search/api/expiries?${params}`, {
              credentials: 'include',
              signal: controller.signal,
            })
            if (cancelled || !response.ok) return null
            return await response.json()
          })
        )
        if (cancelled) return
        const union = new Set<string>()
        for (const data of replies) {
          if (data?.status === 'success' && Array.isArray(data.expiries)) {
            for (const expiry of data.expiries) union.add(expiry)
          }
        }
        setExpiries([...union])
      } catch (_error) {}
    }

    loadExpiries()
    return () => {
      cancelled = true
      controller.abort()
    }
  }, [selectedUnderlyings, exchange, isFnoExchange])

  // Debounced search for autocomplete
  const performAutocompleteSearch = useCallback(
    async (query: string, exch: string) => {
      // Autocomplete is driven exclusively by the Symbol input. Selecting an
      // exchange or toggling F&O filters never fires the dropdown — that was
      // an annoying side-effect users complained about. The filters are still
      // sent along with the query so suggestions stay scoped, but they don't
      // trigger a fetch on their own.
      if (query.length < 2) {
        setSearchResults([])
        setShowResults(false)
        return
      }

      setIsLoading(true)
      try {
        const params = new URLSearchParams()
        params.append('q', query)
        if (exch) params.append('exchange', exch)
        if (underlyingCsv) params.append('underlying', underlyingCsv)
        if (expiryCsv) params.append('expiry', expiryCsv)
        if (instrumentTypeCsv) params.append('instrumenttype', instrumentTypeCsv)
        if (strikeMin) params.append('strike_min', strikeMin)
        if (strikeMax) params.append('strike_max', strikeMax)
        if (strikesAtm) params.append('strikes_atm', strikesAtm)

        const response = await fetch(`/search/api/search?${params}`, {
          credentials: 'include',
        })
        const data = await readJsonReply(response)
        // A refused search shows no suggestions rather than a list built from
        // the error body.
        setSearchResults(data.status === 'error' ? [] : (data.results || []).slice(0, 10))
        setShowResults(true)
      } catch (_error) {
        setSearchResults([])
      } finally {
        setIsLoading(false)
      }
    },
    [underlyingCsv, expiryCsv, instrumentTypeCsv, strikeMin, strikeMax, strikesAtm]
  )

  // Debounced input handler — fires ONLY when the user types in the Symbol
  // box. Exchange and FNO filter changes do not trigger the dropdown. The
  // search is read as an effect event, so a filter change (which gives it a new
  // identity) no longer restarts the timer and fires a search on its own.
  const searchFromInput = useEffectEvent((query: string, exch: string) => {
    performAutocompleteSearch(query, exch)
  })
  useEffect(() => {
    const timer = setTimeout(() => {
      if (symbol.length >= 2) {
        searchFromInput(symbol, exchange)
      }
    }, 300)
    return () => clearTimeout(timer)
  }, [symbol, exchange])

  // Click-outside handler to close dropdown
  useEffect(() => {
    const handleClickOutside = (e: MouseEvent) => {
      if (inputWrapperRef.current && !inputWrapperRef.current.contains(e.target as Node)) {
        setShowResults(false)
      }
    }
    document.addEventListener('click', handleClickOutside)
    return () => document.removeEventListener('click', handleClickOutside)
  }, [])

  // Both history writers run from a click or a submit, so the list on screen is
  // the one to change, and saving stays out of the state updater, which React
  // may run twice.
  const persistToHistory = useCallback(
    (entry: SearchHistoryEntry) => {
      const key = historyKey(entry)
      const filtered = history.filter((e) => historyKey(e) !== key)
      const next = [entry, ...filtered].slice(0, HISTORY_MAX)
      setHistory(next)
      saveHistory(next)
    },
    [history]
  )

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    setShowResults(false)
    setSymbolError('')

    // At least one exchange must be selected.
    if (exchanges.length === 0) {
      setSymbolError('Select at least one exchange')
      return
    }

    // Save to local history (exchange and instrumentType stored as comma-joined CSVs)
    persistToHistory({
      symbol,
      exchange: exchangeCsv,
      underlying: underlyingCsv || undefined,
      expiry: expiryCsv || undefined,
      instrumentType: instrumentTypeCsv || undefined,
      strikeMin: strikeMin || undefined,
      strikeMax: strikeMax || undefined,
      strikesAtm: strikesAtm || undefined,
      ts: Date.now(),
    })

    const params = new URLSearchParams()
    if (symbol) params.append('symbol', symbol)
    if (exchangeCsv) params.append('exchange', exchangeCsv)
    if (underlyingCsv) params.append('underlying', underlyingCsv)
    if (expiryCsv) params.append('expiry', expiryCsv)
    if (instrumentTypeCsv) params.append('instrumenttype', instrumentTypeCsv)
    if (strikeMin) params.append('strike_min', strikeMin)
    if (strikeMax) params.append('strike_max', strikeMax)
    if (strikesAtm) params.append('strikes_atm', strikesAtm)

    navigate(`/search?${params.toString()}`)
  }

  const applyHistoryEntry = (entry: SearchHistoryEntry) => {
    setSymbol(entry.symbol)
    setExchanges(parseCsvList(entry.exchange))
    setSelectedUnderlyings(parseCsvList(entry.underlying))
    setSelectedExpiries(parseCsvList(entry.expiry))
    setInstrumentTypes(parseCsvList(entry.instrumentType))
    setStrikeMin(entry.strikeMin || '')
    setStrikeMax(entry.strikeMax || '')
    setStrikesAtm(entry.strikesAtm || '')
    setSymbolError('')
    persistToHistory({ ...entry, ts: Date.now() })
    const params = new URLSearchParams()
    if (entry.symbol) params.append('symbol', entry.symbol)
    if (entry.exchange) params.append('exchange', entry.exchange)
    if (entry.underlying) params.append('underlying', entry.underlying)
    if (entry.expiry) params.append('expiry', entry.expiry)
    if (entry.instrumentType) params.append('instrumenttype', entry.instrumentType)
    if (entry.strikeMin) params.append('strike_min', entry.strikeMin)
    if (entry.strikeMax) params.append('strike_max', entry.strikeMax)
    if (entry.strikesAtm) params.append('strikes_atm', entry.strikesAtm)
    navigate(`/search?${params.toString()}`)
  }

  const removeHistoryEntry = (key: string) => {
    const next = history.filter((e) => historyKey(e) !== key)
    setHistory(next)
    saveHistory(next)
  }

  const clearHistory = () => {
    setHistory([])
    saveHistory([])
  }

  const handleResultClick = (result: SearchResult) => {
    setSymbol(result.symbol)
    setExchanges([result.exchange])
    setShowResults(false)
  }

  const showStrikeRange = instrumentTypes.includes('CE') || instrumentTypes.includes('PE')

  const exchangeLabel =
    exchanges.length === 0
      ? 'Select Exchange(s)'
      : exchanges.length === 1
        ? (allExchanges.find((ex) => ex.value === exchanges[0])?.label ?? exchanges[0])
        : `${exchanges.length} exchanges selected`

  // The popover from 768 and the bottom sheet below it open the same list.
  const exchangeList = (
    <>
      <div className="flex min-h-8 items-center justify-between px-2 text-xs text-text-3 max-md:min-h-11 max-md:text-sm">
        <span>Pick one or more</span>
        {exchanges.length > 0 ? (
          <button
            type="button"
            onClick={() => setExchanges([])}
            className="rounded-sm px-1 text-text-2 hover:text-foreground focus-visible:outline-2 focus-visible:outline-ring max-md:min-h-11"
          >
            Clear
          </button>
        ) : null}
      </div>
      <div className="space-y-px">
        {allExchanges.map((ex) => {
          const checked = exchanges.includes(ex.value)
          return (
            <label
              key={ex.value}
              className={cn(
                'flex h-8 cursor-pointer items-center gap-2 rounded-sm px-2 text-sm hover:bg-raised max-md:h-11',
                checked && 'bg-pressed hover:bg-pressed'
              )}
            >
              <Checkbox checked={checked} onCheckedChange={() => toggleExchange(ex.value)} />
              <span className="flex-1 font-mono">{ex.label}</span>
              {checked ? <Check className="size-3.5 text-foreground" /> : null}
            </label>
          )
        })}
      </div>
    </>
  )

  const exchangeTrigger = (className: string) => (
    <Button
      type="button"
      variant="outline"
      className={cn(
        'w-full justify-between border-edge bg-raised px-[9px] font-normal hover:bg-raised data-[state=open]:border-brand data-[state=open]:bg-raised',
        symbolError && 'border-loss',
        className
      )}
    >
      <span
        className={cn(
          'truncate text-left',
          exchanges.length === 0 && 'text-text-3',
          exchanges.length === 1 && 'font-mono'
        )}
      >
        {exchangeLabel}
      </span>
      <ChevronDown className="size-4 shrink-0 text-text-3" />
    </Button>
  )

  // In the query row from 768, last under the fields on a phone.
  const submitButton = (
    <div className="flex items-end md:col-start-2 md:row-start-2 lg:col-start-3 lg:row-start-1">
      <Button type="submit" className="w-full max-md:h-11 md:w-auto">
        <Search />
        Search Symbol
      </Button>
    </div>
  )

  return (
    <div data-page-flush className={cn('flex min-w-0 flex-col', BODY_HEIGHT)}>
      {/* The top bar carries the title; the heading stays for the page outline. */}
      <h1 className="sr-only">Symbol Search</h1>
      <div
        className={cn('flex min-h-10 items-center border-b border-line px-3 py-2 xl:px-4', RULE)}
      >
        <p className="text-sm leading-5 text-text-2">
          Search for symbols across different exchanges to get detailed information
        </p>
      </div>

      {/* Search Form */}
      <form
        onSubmit={handleSubmit}
        className={cn(
          'grid grid-cols-1 gap-x-3 gap-y-3 border-b border-line p-3 md:grid-cols-[minmax(0,1fr)_auto] lg:grid-cols-[minmax(0,1fr)_minmax(0,280px)_auto] xl:p-4',
          RULE
        )}
      >
        {/* Symbol Search */}
        <div className="min-w-0 space-y-1.5 md:col-span-2 lg:col-span-1">
          <div className="flex items-baseline justify-between gap-2">
            <Label htmlFor="symbol" className="shrink-0">
              Symbol, Name, or Token
            </Label>
            <span
              className={cn(
                'min-w-0 text-right text-xs leading-4',
                symbolError ? 'text-loss' : exchanges.length > 0 ? 'text-profit' : 'text-text-3'
              )}
            >
              {symbolError ||
                (exchanges.length > 0
                  ? '(Optional — browse selected exchange)'
                  : '(Or pick an exchange)')}
            </span>
          </div>
          <div className="relative" ref={inputWrapperRef}>
            <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-text-3" />
            <Input
              id="symbol"
              type="text"
              placeholder={isCrypto ? 'e.g., BTC, BTCUSDFUT, ETH' : 'e.g., nifty, RELIANCE, 2885'}
              value={symbol}
              onChange={(e) => {
                setSymbol(e.target.value)
                setSymbolError('')
              }}
              onFocus={() => {
                // Re-open the dropdown only if there's already a typed
                // query and matching results — never on filter state alone.
                if (symbol.length >= 2 && searchResults.length > 0) {
                  setShowResults(true)
                }
              }}
              autoComplete="off"
              className="pr-8 pl-8 max-md:h-11 max-md:pl-9"
            />
            {isLoading && (
              <div className="absolute top-1/2 right-2.5 -translate-y-1/2 text-text-2">
                <Spinner />
              </div>
            )}

            {/* Autocomplete Results */}
            {showResults && searchResults.length > 0 && (
              <div className="absolute z-50 mt-1 max-h-96 w-full overflow-y-auto rounded-md border border-line bg-popover p-1 shadow-overlay">
                {searchResults.map((result) => (
                  <div
                    key={`${result.exchange}:${result.symbol}:${result.token}`}
                    className="cursor-pointer rounded-sm px-2.5 py-2 hover:bg-raised max-md:py-2.5"
                    onClick={() => handleResultClick(result)}
                  >
                    <div className="flex items-center justify-between gap-3">
                      <div className="min-w-0 flex-1">
                        <div className="font-mono text-sm leading-5 font-medium [overflow-wrap:anywhere]">
                          {result.symbol}
                        </div>
                        <div className="flex min-w-0 items-baseline gap-x-3 text-xs leading-4">
                          <span className="min-w-0 text-text-2 [overflow-wrap:anywhere]">
                            {result.name}
                            {result.expiry && ` | ${result.expiry}`}
                            {result.strike && result.strike > 0 && ` | Strike: ${result.strike}`}
                          </span>
                          <span className="shrink-0 font-mono text-text-3">
                            Token: {result.token}
                          </span>
                        </div>
                      </div>
                      <span className="shrink-0 rounded-sm border border-line px-1.5 py-px font-mono text-xs text-text-2">
                        {result.exchange}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            )}

            {showResults && searchResults.length === 0 && symbol.length >= 2 && !isLoading && (
              <div className="absolute z-50 mt-1 w-full rounded-md border border-line bg-popover p-6 text-center shadow-overlay">
                <Search className="mx-auto mb-2 size-6 text-text-3" />
                <div className="text-sm leading-5 font-medium">No results found</div>
                <div className="mt-1 text-xs leading-4 text-text-2">
                  Try a different search term
                </div>
              </div>
            )}
          </div>
        </div>

        {/* Exchange multi-select */}
        <div className="flex min-w-0 flex-col gap-1.5 md:col-start-1 md:row-start-2 lg:col-start-2 lg:row-start-1">
          <Label>Exchange</Label>
          <div className="max-md:hidden">
            <Popover>
              <PopoverTrigger asChild>{exchangeTrigger('')}</PopoverTrigger>
              <PopoverContent className="max-h-80 w-72 overflow-auto p-1" align="start">
                {exchangeList}
              </PopoverContent>
            </Popover>
          </div>
          <div className="md:hidden">
            <Sheet>
              <SheetTrigger asChild>{exchangeTrigger('h-11 text-base')}</SheetTrigger>
              <SheetContent
                side="bottom"
                className="max-h-[85dvh] gap-0 pb-[env(safe-area-inset-bottom)]"
              >
                <SheetHeader className="pr-14">
                  <SheetTitle>Exchange</SheetTitle>
                </SheetHeader>
                <div className="overflow-y-auto px-2 pb-4">{exchangeList}</div>
              </SheetContent>
            </Sheet>
          </div>
        </div>

        {!phone && submitButton}

        {exchanges.length > 1 ? (
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2 md:col-span-2 lg:col-span-3">
            <div className="flex flex-wrap gap-1.5">
              {exchanges.map((ex) => (
                <span
                  key={ex}
                  className="inline-flex h-6 items-center gap-1 rounded-sm border border-line bg-raised pl-1.5 font-mono text-xs text-foreground max-md:h-auto max-md:pl-2.5"
                >
                  {ex}
                  <button
                    type="button"
                    onClick={() => toggleExchange(ex)}
                    className="inline-flex size-6 items-center justify-center rounded-sm text-text-3 hover:text-foreground focus-visible:outline-2 focus-visible:outline-ring max-md:size-11"
                    aria-label={`Remove ${ex}`}
                  >
                    <X className="size-3" />
                  </button>
                </span>
              ))}
            </div>
            <p className="text-xs leading-4 text-text-2">
              F&O filters (underlying, expiry) are hidden when more than one exchange is selected —
              pick one F&O exchange to use them.
            </p>
          </div>
        ) : null}

        {/* F&O Filters */}
        {isFnoExchange && (
          <div className="min-w-0 space-y-2 md:col-span-2 lg:col-span-3">
            <div className="flex items-center gap-3">
              <span className={cn(MICRO, 'flex shrink-0 items-center gap-2')}>
                F&O Filters
                {isFnoLoading && <Spinner size={12} className="text-text-2" />}
              </span>
              <span className={cn('h-px flex-1 border-t border-line', RULE)} />
            </div>

            <div className="grid grid-cols-2 gap-x-3 gap-y-3 md:flex md:flex-wrap md:items-end">
              <div className="col-span-2 space-y-1.5 md:w-50">
                <Label>Underlying</Label>
                <MultiPicker
                  title="Underlying"
                  placeholder="All Underlyings"
                  options={underlyings}
                  selected={selectedUnderlyings}
                  onToggle={toggleUnderlying}
                  onClear={() => setSelectedUnderlyings([])}
                />
              </div>

              <div className="col-span-2 space-y-1.5">
                <div className="flex items-baseline justify-between gap-3">
                  <Label>Instrument Type</Label>
                  {instrumentTypes.length === 0 ? (
                    <span className="text-xs text-text-3">(All)</span>
                  ) : null}
                </div>
                <div
                  className={cn(
                    'flex h-8 items-center gap-4 max-md:h-auto max-md:flex-col max-md:items-stretch max-md:gap-0 max-md:rounded-md max-md:border max-md:border-line',
                    RULE
                  )}
                >
                  {[
                    { value: 'FUT', label: 'Futures' },
                    { value: 'CE', label: 'Calls' },
                    { value: 'PE', label: 'Puts' },
                  ].map((opt) => (
                    <label
                      key={opt.value}
                      className="flex cursor-pointer items-center gap-2 text-sm max-md:h-11 max-md:border-b max-md:border-grid max-md:px-3 max-md:text-base max-md:last:border-0"
                    >
                      <Checkbox
                        checked={instrumentTypes.includes(opt.value)}
                        onCheckedChange={() => toggleInstrumentType(opt.value)}
                      />
                      {opt.label}
                    </label>
                  ))}
                </div>
              </div>

              <div className="col-span-2 space-y-1.5 md:w-50">
                <Label>Expiry Date</Label>
                <MultiPicker
                  title="Expiry Date"
                  placeholder="All Expiries"
                  options={expiries}
                  selected={selectedExpiries}
                  onToggle={toggleExpiry}
                  onClear={() => setSelectedExpiries([])}
                />
              </div>

              {/* Strike Range (for options only) */}
              {showStrikeRange && (
                <>
                  <div className="space-y-1.5 md:w-35">
                    <Label>Min Strike</Label>
                    <Input
                      type="number"
                      placeholder="e.g., 24000"
                      value={strikeMin}
                      onChange={(e) => setStrikeMin(e.target.value)}
                      className="text-right font-mono max-md:h-11"
                    />
                  </div>
                  <div className="space-y-1.5 md:w-35">
                    <Label>Max Strike</Label>
                    <Input
                      type="number"
                      placeholder="e.g., 26000"
                      value={strikeMax}
                      onChange={(e) => setStrikeMax(e.target.value)}
                      className="text-right font-mono max-md:h-11"
                    />
                  </div>
                  {/* Nearest N strikes to each underlying's live price — the
                      results are narrowed server-side from one batched quote. */}
                  <div className="col-span-2 space-y-1.5 md:w-40">
                    <Label htmlFor="strikes-atm">N strikes from ATM</Label>
                    <Input
                      id="strikes-atm"
                      type="number"
                      min={1}
                      placeholder="e.g., 20"
                      value={strikesAtm}
                      onChange={(e) => setStrikesAtm(e.target.value)}
                      className="text-right font-mono max-md:h-11"
                    />
                  </div>
                </>
              )}
            </div>
          </div>
        )}

        {phone && submitButton}
      </form>

      <div className="grid flex-1 grid-cols-1 lg:grid-cols-[minmax(0,1fr)_minmax(0,440px)]">
        {/* Recent Searches */}
        {history.length > 0 ? (
          <section className={cn('flex min-w-0 flex-col border-b border-line lg:border-b-0', RULE)}>
            <PanelHeader
              action={
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={clearHistory}
                  className="max-md:h-11"
                >
                  <Trash2 className="size-3.5" /> Clear
                </Button>
              }
            >
              <History className="size-4 text-text-2" />
              Recent Searches
            </PanelHeader>
            <div className="flex flex-wrap content-start gap-2 p-3 xl:p-4">
              {history.map((entry) => {
                const key = historyKey(entry)
                return (
                  <div
                    key={key}
                    className="inline-flex min-h-7 max-w-full items-stretch rounded-sm border border-line bg-raised text-xs transition-colors hover:bg-pressed"
                  >
                    <button
                      type="button"
                      onClick={() => applyHistoryEntry(entry)}
                      className="min-w-0 rounded-l-sm py-1 pr-1 pl-2.5 text-left font-mono text-foreground [overflow-wrap:anywhere] focus-visible:outline-2 focus-visible:outline-ring max-md:min-h-11 max-md:pl-3"
                      title="Click to re-run this search"
                    >
                      {formatHistoryLabel(entry)}
                    </button>
                    <button
                      type="button"
                      onClick={() => removeHistoryEntry(key)}
                      className="inline-flex w-6 shrink-0 items-center justify-center rounded-r-sm text-text-3 hover:text-foreground focus-visible:outline-2 focus-visible:outline-ring max-md:min-h-11 max-md:w-11"
                      title="Remove from history"
                      aria-label="Remove from history"
                    >
                      <X className="size-3.5" />
                    </button>
                  </div>
                )
              })}
            </div>
          </section>
        ) : null}

        {/* Search Tips, announced as an alert. */}
        <section
          role="alert"
          className={cn(
            'min-w-0 border-line lg:border-l',
            RULE,
            history.length === 0 && 'lg:col-start-2'
          )}
        >
          <PanelHeader>
            <Info className="size-4 text-text-2" />
            Search Tips
          </PanelHeader>
          <div className="space-y-4 p-3 xl:p-4">
            {isCrypto ? (
              <>
                <div>
                  <div className="mb-1 text-sm leading-5 font-semibold">Crypto Search:</div>
                  <ul>
                    <TipRow label="Perpetual Futures:">BTCUSDFUT, ETHUSDFUT</TipRow>
                    <TipRow label="Spot:">BTCINR, ETHINR</TipRow>
                    <TipRow label="Options:">BTC 80000 CE, ETH 2000 PE</TipRow>
                  </ul>
                </div>
                <div className="text-xs leading-4 text-text-2">
                  <strong className="font-semibold text-foreground">Tip:</strong> Use F&O filters to
                  narrow by underlying, expiry, and strike price
                </div>
              </>
            ) : (
              <>
                <div>
                  <div className="mb-1 text-sm leading-5 font-semibold">Stock Search:</div>
                  <ul>
                    <TipRow label="By symbol:">RELIANCE, INFY</TipRow>
                    <TipRow label="By company name:">Reliance Industries</TipRow>
                    <TipRow label="By token number:">2885</TipRow>
                  </ul>
                </div>
                <div>
                  <div className="mb-1 text-sm leading-5 font-semibold">Futures & Options:</div>
                  <ul>
                    <TipRow label="Futures:">nifty oct fut, banknifty dec fut</TipRow>
                    <TipRow label="Call Options:">nifty 25000 ce</TipRow>
                    <TipRow label="Put Options:">nifty 24000 pe</TipRow>
                  </ul>
                </div>
                <div className="text-xs leading-4 text-text-2">
                  <strong className="font-semibold text-foreground">Tip:</strong> Select the
                  appropriate exchange (NFO for F&O, NSE for stocks) for accurate results
                </div>
              </>
            )}
          </div>
        </section>
      </div>
    </div>
  )
}
