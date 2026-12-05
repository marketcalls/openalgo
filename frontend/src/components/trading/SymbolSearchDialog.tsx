import { Search } from 'lucide-react'
import { isPlainSymbol, parseExpression } from 'openalgo-charts/transform'
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog'
import { useSupportedExchanges } from '@/hooks/useSupportedExchanges'
import { SEARCH_INPUT_ATTR } from '@/lib/trading/quickEntry'
import type { SearchRow } from '@/lib/trading/terminal'
import { cn } from '@/lib/utils'

/**
 * The operator keypad, in the order it is drawn. `1/` wraps the whole box
 * rather than splicing at the caret, because a reciprocal of part of an
 * expression is almost never what was meant.
 */
const OPERATORS = [
  { label: '÷', insert: '/', title: 'Divide' },
  { label: '−', insert: '-', title: 'Subtract' },
  { label: '+', insert: '+', title: 'Add' },
  { label: '×', insert: '*', title: 'Multiply' },
  { label: '^', insert: '^', title: 'Exponentiation' },
  { label: '1/', insert: '1/', title: 'Reciprocal' },
] as const

/**
 * Is the box holding arithmetic over instruments rather than one symbol?
 *
 * A parse failure answers no. A half-typed `NIFTY/` arrives on every keystroke,
 * and the ordinary search below already says when a symbol is unknown.
 */
/** Characters that end one leg and begin the next. */
const OPERATOR = /[+\-*/^(),÷×−]/

/**
 * How a symbol is written inside an expression.
 *
 * A hyphen is subtraction to the chart's grammar, so `NSE:BAJAJ-AUTO` in an
 * expression reads as `NSE:BAJAJ` minus `AUTO`: two instruments that do not
 * exist. The grammar's own escape for this is quoting, and a quoted name keeps
 * its exchange prefix, so `'NSE:BAJAJ-AUTO'/NIFTY` resolves exactly as written.
 *
 * Only hyphenated names are quoted. Quoting everything would work equally well
 * and leave a trader looking at `'NSE:RELIANCE'/'NSE:NIFTY'`, wondering what
 * the quotes mean and whether they have to type them.
 */
function legText(row: { symbol: unknown; exchange: unknown }): string {
  const name = `${row.exchange}:${row.symbol}`
  return name.includes('-') ? `'${name}'` : name
}

/**
 * The leg the caret is in, and everything before it.
 *
 * The result list has to search THIS, not the whole box. Searching the whole
 * string meant that the moment an operator was typed the query stopped matching
 * any instrument, the list went empty, and there was no way to look up the
 * second leg: you had to know its exact name already.
 */
function splitLeg(query: string): { prefix: string; leg: string } {
  for (let i = query.length - 1; i >= 0; i--) {
    if (OPERATOR.test(query[i])) {
      return { prefix: query.slice(0, i + 1), leg: query.slice(i + 1) }
    }
  }
  return { prefix: '', leg: query }
}

function isExpression(text: string): boolean {
  const q = text.trim()
  if (q === '' || isPlainSymbol(q)) return false
  try {
    parseExpression(q)
    return true
  } catch {
    return false
  }
}

/**
 * Symbol search modal for the /trading page.
 *
 * Searches broker-supported symbols (the master-contract cache is already
 * broker-scoped), groups them into segment chips derived from the broker's
 * supported exchanges, and returns the picked row to the caller. One instance
 * per chart pane, so it works unchanged in every grid layout.
 */

type Category = 'Index' | 'Cash' | 'F&O' | 'Currency' | 'Commodity' | 'Crypto'
type Chip = 'ALL' | 'Historify' | Category

interface EnrichedSearchRow extends SearchRow {
  inHistorify?: boolean
  historifyIntervals?: string[]
  isAtm?: boolean
  atmOrder?: number
  expiry?: string
}

interface HistorifySuggestionItem {
  symbol: string
  exchange: string
  name?: string
  intervals?: string[]
  in_historify?: boolean
  is_atm?: boolean
  expiry?: string
  instrumenttype?: string
  lotsize?: number
  tick_size?: number
}

/** Map an OpenAlgo exchange code to its trading segment (chip). Any exchange
 * ending in _INDEX (NSE_INDEX, BSE_INDEX, GLOBAL_INDEX, MCX_INDEX, CDS_INDEX)
 * is routed to 'Index' below, not listed here. */
const EXCHANGE_CATEGORY: Record<string, Category> = {
  NSE: 'Cash',
  BSE: 'Cash',
  NFO: 'F&O',
  BFO: 'F&O',
  CDS: 'Currency',
  BCD: 'Currency',
  MCX: 'Commodity',
  NCDEX: 'Commodity',
  NCO: 'Commodity',
  CRYPTO: 'Crypto',
}

const CHIP_ORDER: Category[] = ['Index', 'Cash', 'F&O', 'Currency', 'Commodity', 'Crypto']

function categoryOf(exchange: string): Category {
  if (exchange.endsWith('_INDEX')) return 'Index'
  return EXCHANGE_CATEGORY[exchange] ?? 'Cash'
}

/**
 * Segment display and ALL-view priority order. Index ranks first: a benchmark
 * index (NIFTY, BANKNIFTY, SENSEX, ...) is almost always what someone charting
 * "NIFTY" wants, not an ETF or scheme that happens to share the prefix.
 */
const CATEGORY_RANK: Record<Category, number> = {
  Index: 0,
  Cash: 1,
  'F&O': 2,
  Currency: 3,
  Commodity: 4,
  Crypto: 5,
}

/**
 * Within-segment exchange order. Equity indices (NSE_INDEX, BSE_INDEX) rank
 * above global and sector indices, and each derivatives segment lists its
 * primary exchange first. The backend (BrokerSymbolCache.search_symbols)
 * already ranks matches by relevance before this component ever sees them —
 * this is a finer-grained tiebreaker on top of that for rows the backend
 * scored equally.
 */
const EXCHANGE_RANK: Record<string, number> = {
  NSE_INDEX: 0,
  BSE_INDEX: 1,
  GLOBAL_INDEX: 2,
  MCX_INDEX: 3,
  CDS_INDEX: 4,
  NSE: 0,
  BSE: 1,
  NFO: 0,
  BFO: 1,
  CDS: 0,
  BCD: 1,
  MCX: 0,
  NCDEX: 1,
  NCO: 2,
  CRYPTO: 0,
}

/** 0 = exact symbol match, 1 = prefix, 2 = substring, 3 = matched on name only. */
function matchScore(symbol: string, q: string): number {
  if (!q) return 3
  const s = symbol.toUpperCase()
  if (s === q) return 0
  if (s.startsWith(q)) return 1
  if (s.includes(q)) return 2
  return 3
}

/** Rank rows so exact match -> latest ATM options -> saved Historify -> Index -> Cash -> F&O. */
function compareRows(a: EnrichedSearchRow, b: EnrichedSearchRow, q: string): number {
  // 1. Exact symbol match first (e.g. NIFTY NSE_INDEX on top)
  const exact = (row: EnrichedSearchRow) => (String(row.symbol).toUpperCase() === q ? 0 : 1)
  const exactDiff = exact(a) - exact(b)
  if (exactDiff) return exactDiff

  // 2. Latest-expiry ATM options next
  const atmA = a.atmOrder ?? Number.POSITIVE_INFINITY
  const atmB = b.atmOrder ?? Number.POSITIVE_INFINITY
  if (atmA !== atmB) return atmA - atmB

  // 3. Saved in Historify next
  const histDiff = (a.inHistorify ? 0 : 1) - (b.inHistorify ? 0 : 1)
  if (histDiff) return histDiff

  const exA = String(a.exchange)
  const exB = String(b.exchange)
  const catDiff = CATEGORY_RANK[categoryOf(exA)] - CATEGORY_RANK[categoryOf(exB)]
  if (catDiff) return catDiff
  const scoreDiff = matchScore(String(a.symbol), q) - matchScore(String(b.symbol), q)
  if (scoreDiff) return scoreDiff
  const exDiff = (EXCHANGE_RANK[exA] ?? 9) - (EXCHANGE_RANK[exB] ?? 9)
  if (exDiff) return exDiff
  const lenDiff = String(a.symbol).length - String(b.symbol).length
  if (lenDiff) return lenDiff
  return String(a.symbol).localeCompare(String(b.symbol))
}

/** Cap on rendered rows after ranking (the most relevant are already on top). */
const MAX_ROWS = 150

/**
 * The segments whose symbols carry a CE, PE or FUT suffix in OpenAlgo
 * symbology. Crypto reuses the Indian future and option forms
 * (`BTC28FEB2562000CE`, perpetual `BTCUSDFUT`), and its spot pairs end in the
 * quote currency, so the suffix is as safe there as on F&O. Cash symbols are
 * plain names, and a name such as ACE or BAJFINANCE ends in CE by chance.
 */
const SUFFIXED_SEGMENTS: ReadonlySet<Category> = new Set(['F&O', 'Currency', 'Commodity', 'Crypto'])

/** Short instrument-type badge (INDEX / FUT / CE / PE / EQ). */
function typeBadge(row: SearchRow): string {
  const ex = String(row.exchange)
  if (ex.endsWith('_INDEX')) return 'INDEX'
  if (SUFFIXED_SEGMENTS.has(categoryOf(ex))) {
    const s = String(row.symbol).toUpperCase()
    if (s.endsWith('CE')) return 'CE'
    if (s.endsWith('PE')) return 'PE'
    if (s.endsWith('FUT')) return 'FUT'
  }
  const it = String(row.instrumenttype ?? '').toUpperCase()
  return it && it !== 'EQ' ? it : 'EQ'
}

/** Highlight the matched query substring inside a description. */
function Highlight({ text, q }: { text: string; q: string }) {
  if (!q) return <>{text}</>
  const i = text.toLowerCase().indexOf(q.toLowerCase())
  if (i < 0) return <>{text}</>
  return (
    <>
      {text.slice(0, i)}
      <span className="font-semibold text-primary">{text.slice(i, i + q.length)}</span>
      {text.slice(i + q.length)}
    </>
  )
}

interface Props {
  open: boolean
  onOpenChange: (open: boolean) => void
  /** Bound to the pane terminal's search; returns broker-supported symbols. */
  search: (query: string, exchange?: string, limit?: number) => Promise<SearchRow[]>
  onPick: (row: SearchRow) => void
  /** Seeds the input (usually the pane's current symbol) and is text-selected on open. */
  initialQuery?: string
  /**
   * False when the seed is the start of what the trader is typing (quick entry
   * from the chart): the caret goes after it instead of selecting it, so the
   * next key adds to it rather than replacing it, and the box takes focus at
   * once rather than a moment later.
   */
  selectInitial?: boolean
  mode?: 'symbol' | 'comparison'
  title?: string
  container?: HTMLElement | null
}

export function SymbolSearchDialog({
  open,
  onOpenChange,
  search,
  onPick,
  initialQuery,
  selectInitial = true,
  mode = 'symbol',
  title = 'Symbol Search',
  container,
}: Props) {
  const { allExchanges } = useSupportedExchanges()
  const [query, setQuery] = useState('')
  const [rows, setRows] = useState<EnrichedSearchRow[]>([])
  const [chip, setChip] = useState<Chip>('ALL')
  const [sel, setSel] = useState(0)
  const [loading, setLoading] = useState(false)

  const inputRef = useRef<HTMLInputElement>(null)
  const listRef = useRef<HTMLDivElement>(null)
  const reqIdRef = useRef(0)
  /**
   * Where the caret belongs after the next render.
   *
   * Writing the box also changes the leg being searched, which re-renders, and
   * a `requestAnimationFrame` restore raced that: typing could resume before
   * the caret moved and lose its first character. A layout effect runs after
   * every render and before paint, so there is no window to race.
   */
  const caretRef = useRef<number | null>(null)
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  // Chips = ALL + Historify + only the segments the broker actually supports.
  const chips = useMemo<Chip[]>(() => {
    const present = new Set<Category>()
    for (const e of allExchanges) present.add(categoryOf(e.value))
    return ['ALL', 'Historify', ...CHIP_ORDER.filter((c) => present.has(c))]
  }, [allExchanges])

  /**
   * A row that is what the whole box says, rather than a match for part of it.
   *
   * Accepts the bare name and the exchange-qualified one, because both are
   * things a trader types and `NSE:BAJAJ-AUTO` is what this dialog itself
   * writes back into the box.
   */
  const namesWholeBox = (row: SearchRow): boolean => {
    const typed = query.trim().toUpperCase()
    const symbol = String(row.symbol).toUpperCase()
    return typed === symbol || typed === `${String(row.exchange).toUpperCase()}:${symbol}`
  }

  /**
   * Whether the box is arithmetic or an instrument whose name contains a `-`.
   *
   * **Decided from the search results, not from the grammar.** `BAJAJ-AUTO` is
   * a subtraction to any parser and an instrument to everybody else, and no
   * amount of reading the string settles which: `NIFTY-BANKNIFTY` is a spread
   * somebody means and is the same shape exactly. The one thing that does
   * settle it is whether an instrument of that name exists, which the search
   * has already answered by the time anybody can click.
   *
   * So a box that names a real instrument is not an expression, whatever the
   * hyphen looks like. That is what stops a click splicing `NSE:BAJAJ-AUTO`
   * onto the end of `BAJAJ-` and leaving a box that can never recover, which is
   * the state this was reported in.
   */
  const expression = useMemo(
    () => mode === 'symbol' && isExpression(query) && !rows.some(namesWholeBox),
    // biome-ignore lint/correctness/useExhaustiveDependencies: namesWholeBox reads `query`
    [query, mode, rows]
  )
  const { prefix, leg } = useMemo(
    () => (mode === 'comparison' ? { prefix: '', leg: query } : splitLeg(query)),
    [query, mode]
  )

  const filtered = useMemo(() => {
    // Ranked against the whole box when the whole box names something, and
    // against the leg otherwise. `BAJAJ-AUTO` splits into a leg of `AUTO`, and
    // ranking on that buries the instrument actually typed under every other
    // name containing AUTO.
    const whole = query.trim().toUpperCase()
    const named = whole !== '' && rows.some((r) => String(r.symbol).toUpperCase().startsWith(whole))
    const q = named ? whole : leg.trim().toUpperCase()
    const base =
      chip === 'ALL'
        ? rows
        : chip === 'Historify'
          ? rows.filter((r) => r.inHistorify)
          : rows.filter((r) => categoryOf(String(r.exchange)) === chip)
    return [...base].sort((a, b) => compareRows(a, b, q)).slice(0, MAX_ROWS)
  }, [rows, chip, leg, query])

  // On open: seed query with the current symbol, select it, focus, reset chip.
  useEffect(() => {
    if (!open) return
    setChip('ALL')
    setSel(0)
    setQuery(initialQuery ?? '')
    const t = setTimeout(() => {
      const node = inputRef.current
      if (!node) return
      node.focus()
      if (selectInitial) node.select()
      else node.setSelectionRange(node.value.length, node.value.length)
    }, 30)
    return () => clearTimeout(t)
  }, [open, initialQuery, selectInitial])

  // Debounced search; a request id guards against out-of-order responses.
  useEffect(() => {
    if (!open) return
    // Two searches, merged, because a hyphen is both an operator and a
    // character real instruments are named with.
    //
    // The leg is what a half-typed expression needs: mid-expression the whole
    // box is not a symbol and matches nothing, so `NIFTY/` has to search on the
    // empty second leg rather than on `NIFTY/`. But splitting on `-` is what
    // made `BAJAJ-AUTO` unsearchable: the box split into `BAJAJ` and `AUTO`,
    // the caret sat in the second, and typing the hyphen emptied the list.
    //
    // So the whole box is searched too, and the results are merged. Neither
    // query can be dropped: the leg is the only one that works mid-expression,
    // and the whole box is the only one that finds a name with an operator
    // character inside it.
    const whole = query.trim()
    const queries = [...new Set([leg.trim(), whole].filter((one) => one.length > 0))]
    if (debounceRef.current) clearTimeout(debounceRef.current)
    setLoading(true)
    const id = ++reqIdRef.current
    const sugQuery = (leg.trim() || whole).trim()
    debounceRef.current = setTimeout(async () => {
      const fetchSuggestions = async (): Promise<{
        historify: HistorifySuggestionItem[]
        atm_options: HistorifySuggestionItem[]
      }> => {
        try {
          const res = await fetch(
            `/historify/api/search-suggestions?query=${encodeURIComponent(sugQuery)}&include_atm=1&atm_range=3`
          )
          if (!res.ok) return { historify: [], atm_options: [] }
          const json = (await res.json()) as {
            data?: { historify?: HistorifySuggestionItem[]; atm_options?: HistorifySuggestionItem[] }
          }
          return {
            historify: json.data?.historify ?? [],
            atm_options: json.data?.atm_options ?? [],
          }
        } catch {
          return { historify: [], atm_options: [] }
        }
      }

      // Fetch broker matches (when query is non-empty) + Historify/ATM suggestions in parallel
      const [answers, suggestions] = await Promise.all([
        queries.length > 0
          ? Promise.all(queries.map((one) => search(one, undefined, 500)))
          : Promise.resolve([] as SearchRow[][]),
        fetchSuggestions(),
      ])
      if (id !== reqIdRef.current) return // a newer keystroke won

      const byKey = new Map<string, EnrichedSearchRow>()
      const upsert = (row: EnrichedSearchRow) => {
        const key = JSON.stringify([row.symbol, row.exchange])
        const prev = byKey.get(key)
        if (!prev) {
          byKey.set(key, row)
        } else {
          byKey.set(key, {
            ...prev,
            ...row,
            inHistorify: prev.inHistorify || row.inHistorify,
            historifyIntervals: row.historifyIntervals?.length
              ? row.historifyIntervals
              : prev.historifyIntervals,
            isAtm: prev.isAtm || row.isAtm,
            atmOrder: row.atmOrder ?? prev.atmOrder,
            expiry: row.expiry || prev.expiry,
          })
        }
      }

      // 1. Broker search rows
      for (const row of [...(answers[queries.indexOf(whole)] ?? []), ...answers.flat()]) {
        upsert(row)
      }

      // 2. Latest-expiry ATM options
      suggestions.atm_options.forEach((item, idx) => {
        upsert({
          symbol: item.symbol,
          exchange: item.exchange,
          name: item.name || item.symbol,
          instrumenttype: item.instrumenttype,
          lotsize: item.lotsize,
          tick_size: item.tick_size,
          inHistorify: Boolean(item.in_historify),
          historifyIntervals: item.intervals ?? [],
          isAtm: Boolean(item.is_atm),
          atmOrder: idx,
          expiry: item.expiry,
        })
      })

      // 3. All saved Historify symbols/options
      for (const item of suggestions.historify) {
        upsert({
          symbol: item.symbol,
          exchange: item.exchange,
          name: item.name || item.symbol,
          inHistorify: true,
          historifyIntervals: item.intervals ?? [],
        })
      }

      setRows(Array.from(byKey.values()))
      setSel(0)
      setLoading(false)
    }, queries.length === 0 ? 0 : 180)
    return () => {
      if (debounceRef.current) clearTimeout(debounceRef.current)
    }
  }, [leg, query, open, search])

  useLayoutEffect(() => {
    if (caretRef.current === null) return
    const node = inputRef.current
    if (node) {
      node.focus()
      node.setSelectionRange(caretRef.current, caretRef.current)
    }
    caretRef.current = null
  })

  // Keep the keyboard selection within bounds and scrolled into view.
  useEffect(() => {
    if (sel >= filtered.length) setSel(filtered.length ? filtered.length - 1 : 0)
  }, [filtered, sel])
  useEffect(() => {
    listRef.current?.querySelector(`[data-idx="${sel}"]`)?.scrollIntoView({ block: 'nearest' })
  }, [sel])

  /** Load this and close. The only path that leaves the dialog. */
  const pick = (row: SearchRow) => {
    if (mode === 'comparison' && row.expression) return
    onPick(row)
    onOpenChange(false)
  }

  /**
   * What clicking a result row does.
   *
   * Mid-expression it completes the leg and stays open, because the user is
   * still building; otherwise it loads that instrument. The exchange is written
   * in so a leg is never ambiguous: `NFO:NIFTY...CE` and `NSE:RELIANCE` resolve
   * without inheriting whatever the pane happens to be showing.
   */
  const chooseRow = (row: SearchRow) => {
    // Not an expression, so there is no leg to complete: load what was clicked.
    if (prefix === '' || !expression) {
      pick(row)
      return
    }
    const next = `${prefix}${legText(row)}`
    setQuery(next)
    caretRef.current = next.length
  }

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      setSel((s) => Math.min(s + 1, filtered.length - 1))
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      setSel((s) => Math.max(s - 1, 0))
    } else if (e.key === 'Enter') {
      e.preventDefault()
      // Arithmetic wins over the result list: the rows below are matches for
      // the last leg the user typed, and loading one of those would silently
      // discard the expression they built. `expression` is already false when
      // the box names a real instrument, so a hyphenated name lands below and
      // is charted as itself.
      if (expression) {
        pick({ symbol: query.trim(), exchange: '', name: 'Computed chart', expression: true })
        return
      }
      // The selected row, which the ranking has already put the whole-box match
      // at the top of. Deliberately not "find the row the box names": a trader
      // who typed BAJAJ-AUTO and then arrowed down to something else meant the
      // something else.
      const row = filtered[sel]
      if (row) chooseRow(row)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        container={container}
        className="flex max-h-[80vh] w-full flex-col gap-0 overflow-hidden p-0 sm:max-w-2xl"
        onOpenAutoFocus={(e) => {
          e.preventDefault()
          if (!selectInitial) inputRef.current?.focus()
        }}
      >
        <DialogTitle className="px-5 pt-5 pb-3 text-xl">{title}</DialogTitle>

        {/* Search input */}
        <div className="flex items-center gap-2 border-y px-5 py-3">
          <Search className="h-4 w-4 shrink-0 text-muted-foreground" />
          <input
            ref={inputRef}
            {...{ [SEARCH_INPUT_ATTR]: '' }}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={onKeyDown}
            placeholder={
              mode === 'comparison'
                ? 'Search comparison symbol'
                : 'Search symbol, or build an expression…'
            }
            className="w-full bg-transparent text-base outline-none placeholder:text-muted-foreground"
            aria-label={mode === 'comparison' ? 'Search comparison symbol' : 'Search symbol'}
          />
          {/* Each key carries its own label, so the row needs no group role of its
              own: a wrapper role here would only add a landmark with nothing to say. */}
          {mode === 'symbol' && (
            <div className="flex shrink-0 items-center gap-0.5">
              {OPERATORS.map((op) => (
                <button
                  type="button"
                  key={op.insert}
                  title={op.title}
                  aria-label={op.title}
                  // `mousedown`, not `click`: the field must not lose focus first,
                  // or the caret position being written to is already gone.
                  onMouseDown={(e) => {
                    e.preventDefault()
                    const node = inputRef.current
                    if (!node) return
                    const start = node.selectionStart ?? query.length
                    const end = node.selectionEnd ?? start
                    const next =
                      op.insert === '1/'
                        ? `1/(${query.trim()})`
                        : query.slice(0, start) + op.insert + query.slice(end)
                    setQuery(next)
                    caretRef.current = op.insert === '1/' ? next.length : start + op.insert.length
                  }}
                  className="flex h-6 w-6 items-center justify-center rounded text-sm text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                >
                  {op.label}
                </button>
              ))}
            </div>
          )}
        </div>

        {/* Segment chips (broker-supported only) */}
        <div className="flex flex-wrap gap-2 px-5 py-3">
          {chips.map((c) => (
            <button
              type="button"
              key={c}
              onClick={() => setChip(c)}
              className={cn(
                'rounded-full px-3 py-1 text-xs font-medium transition-colors',
                c === chip
                  ? 'bg-primary text-primary-foreground'
                  : 'bg-muted text-muted-foreground hover:bg-muted/70'
              )}
            >
              {c}
            </button>
          ))}
        </div>

        {/* Column headers */}
        <div className="grid grid-cols-[1fr_1fr_auto] gap-3 border-b px-5 py-1.5 text-[10px] font-medium uppercase tracking-wider text-muted-foreground">
          <span>Symbol</span>
          <span>Description</span>
          <span className="text-right">Exchange</span>
        </div>

        {/* Results */}
        <div ref={listRef} className="min-h-0 flex-1 overflow-y-auto">
          {filtered.length === 0 ? (
            <div className="px-5 py-10 text-center text-sm text-muted-foreground">
              {loading
                ? 'Searching…'
                : query.trim().length < 1
                  ? 'Type to search symbols'
                  : 'No matching symbols'}
            </div>
          ) : (
            filtered.map((r, i) => (
              <button
                type="button"
                key={`${r.symbol}:${r.exchange}`}
                data-idx={i}
                onClick={() => chooseRow(r)}
                onMouseEnter={() => setSel(i)}
                className={cn(
                  'grid w-full grid-cols-[1fr_1fr_auto] items-center gap-3 px-5 py-2.5 text-left',
                  i === sel ? 'bg-accent' : 'hover:bg-accent/50'
                )}
              >
                <span className="truncate text-sm font-medium">{r.symbol}</span>
                <span className="truncate text-sm text-muted-foreground">
                  <Highlight text={r.name || ''} q={leg.trim()} />
                </span>
                <span className="flex items-center justify-end gap-2 text-xs">
                  {r.isAtm && (
                    <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-amber-400">
                      ATM
                    </span>
                  )}
                  {r.inHistorify && (
                    <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-medium text-emerald-400">
                      {r.historifyIntervals?.length ? r.historifyIntervals.join(',') : 'Saved'}
                    </span>
                  )}
                  <span className="text-[10px] font-medium uppercase text-muted-foreground">
                    {typeBadge(r)}
                  </span>
                  <span className="font-medium text-foreground">{String(r.exchange)}</span>
                </span>
              </button>
            ))
          )}
        </div>

        <div className="border-t px-5 py-2.5 text-center text-xs text-muted-foreground">
          {expression ? (
            <>
              Press Enter to chart{' '}
              <span className="font-medium text-foreground">{query.trim()}</span>. A computed chart
              cannot be traded.
            </>
          ) : mode === 'comparison' ? (
            'Search and select a symbol to compare with the current chart.'
          ) : (
            'Start typing to search, then press Enter to load the highlighted symbol. Operators build an expression.'
          )}
        </div>
      </DialogContent>
    </Dialog>
  )
}
