import { Search } from 'lucide-react'
import { isPlainSymbol, parseExpression } from 'openalgo-charts/transform'
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog'
import { useSupportedExchanges } from '@/hooks/useSupportedExchanges'
import { SEARCH_INPUT_ATTR } from '@/lib/trading/quickEntry'
import type { SearchRow } from '@/lib/trading/terminal'
import { cn } from '@/lib/utils'

const OPERATORS = [
  { label: '÷', insert: '/', title: 'Divide' },
  { label: '−', insert: '-', title: 'Subtract' },
  { label: '+', insert: '+', title: 'Add' },
  { label: '×', insert: '*', title: 'Multiply' },
  { label: '^', insert: '^', title: 'Exponentiation' },
  { label: '1/', insert: '1/', title: 'Reciprocal' },
] as const

const OPERATOR = /[+\-*/^(),÷×−]/

function legText(row: { symbol: unknown; exchange: unknown }): string {
  const name = `${row.exchange}:${row.symbol}`
  return name.includes('-') ? `'${name}'` : name
}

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

type Category = 'Index' | 'Cash' | 'F&O' | 'Currency' | 'Commodity' | 'Crypto'
type Chip = 'ALL' | Category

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

function namesWholeBox(query: string, row: SearchRow): boolean {
  const typed = query.trim().toUpperCase()
  const symbol = String(row.symbol).toUpperCase()
  return typed === symbol || typed === `${String(row.exchange).toUpperCase()}:${symbol}`
}

function categoryOf(exchange: string): Category {
  if (exchange.endsWith('_INDEX')) return 'Index'
  return EXCHANGE_CATEGORY[exchange] ?? 'Cash'
}

const CATEGORY_RANK: Record<Category, number> = {
  Index: 0,
  Cash: 1,
  'F&O': 2,
  Currency: 3,
  Commodity: 4,
  Crypto: 5,
}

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

function matchScore(symbol: string, q: string): number {
  if (!q) return 3
  const s = symbol.toUpperCase()
  if (s === q) return 0
  if (s.startsWith(q)) return 1
  if (s.includes(q)) return 2
  return 3
}

function compareRows(a: SearchRow, b: SearchRow, q: string): number {
  const exact = (row: SearchRow) => (String(row.symbol).toUpperCase() === q ? 0 : 1)
  const exactDiff = exact(a) - exact(b)
  if (exactDiff) return exactDiff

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

const MAX_ROWS = 150

const SUFFIXED_SEGMENTS: ReadonlySet<Category> = new Set(['F&O', 'Currency', 'Commodity', 'Crypto'])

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
  search: (query: string, exchange?: string, limit?: number) => Promise<SearchRow[]>
  onPick: (row: SearchRow) => void
  multiSelect?: boolean
  onPickMany?: (rows: SearchRow[]) => void
  initialQuery?: string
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
  multiSelect = false,
  onPickMany,
  initialQuery,
  selectInitial = true,
  mode = 'symbol',
  title = 'Symbol Search',
  container,
}: Props) {
  const { allExchanges } = useSupportedExchanges()
  const [query, setQuery] = useState('')
  const [rows, setRows] = useState<SearchRow[]>([])
  const [chip, setChip] = useState<Chip>('ALL')
  const [sel, setSel] = useState(0)
  const [loading, setLoading] = useState(false)
  const [selectedKeys, setSelectedKeys] = useState<Set<string>>(new Set())
  const [anchorKey, setAnchorKey] = useState<string | null>(null)

  const inputRef = useRef<HTMLInputElement>(null)
  const listRef = useRef<HTMLDivElement>(null)
  const reqIdRef = useRef(0)
  const caretRef = useRef<number | null>(null)
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  const chips = useMemo<Chip[]>(() => {
    const present = new Set<Category>()
    for (const e of allExchanges) present.add(categoryOf(e.value))
    return ['ALL', ...CHIP_ORDER.filter((c) => present.has(c))]
  }, [allExchanges])

  const expression = useMemo(
    () =>
      mode === 'symbol' && isExpression(query) && !rows.some((row) => namesWholeBox(query, row)),
    [query, mode, rows]
  )
  const { prefix, leg } = useMemo(
    () => (mode === 'comparison' ? { prefix: '', leg: query } : splitLeg(query)),
    [query, mode]
  )

  const filtered = useMemo(() => {
    const whole = query.trim().toUpperCase()
    const named = whole !== '' && rows.some((r) => String(r.symbol).toUpperCase().startsWith(whole))
    const q = named ? whole : leg.trim().toUpperCase()
    const base = chip === 'ALL' ? rows : rows.filter((r) => categoryOf(String(r.exchange)) === chip)
    return [...base].sort((a, b) => compareRows(a, b, q)).slice(0, MAX_ROWS)
  }, [rows, chip, leg, query])

  useEffect(() => {
    if (!open) return
    setChip('ALL')
    setSel(0)
    setSelectedKeys(new Set())
    setAnchorKey(null)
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

  useEffect(() => {
    if (!open) return
    const whole = query.trim()
    const queries = [...new Set([leg.trim(), whole].filter((one) => one.length > 0))]
    if (debounceRef.current) clearTimeout(debounceRef.current)
    if (queries.length === 0) {
      setRows([])
      setLoading(false)
      return
    }
    setLoading(true)
    const id = ++reqIdRef.current
    debounceRef.current = setTimeout(async () => {
      const answers = await Promise.all(queries.map((one) => search(one, undefined, 500)))
      if (id !== reqIdRef.current) return
      const seen = new Set<string>()
      const merged: SearchRow[] = []
      for (const row of [...(answers[queries.indexOf(whole)] ?? []), ...answers.flat()]) {
        const key = JSON.stringify([row.symbol, row.exchange])
        if (seen.has(key)) continue
        seen.add(key)
        merged.push(row)
      }
      setRows(merged)
      setSel(0)
      setLoading(false)
    }, 180)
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

  useEffect(() => {
    if (sel >= filtered.length) setSel(filtered.length ? filtered.length - 1 : 0)
  }, [filtered, sel])
  useEffect(() => {
    listRef.current?.querySelector(`[data-idx="${sel}"]`)?.scrollIntoView({ block: 'nearest' })
  }, [sel])

  const pick = (row: SearchRow) => {
    if (mode === 'comparison' && row.expression) return
    onPick(row)
    onOpenChange(false)
  }

  const chooseRow = (row: SearchRow) => {
    if (prefix === '' || !expression) {
      pick(row)
      return
    }
    const next = `${prefix}${legText(row)}`
    setQuery(next)
    caretRef.current = next.length
  }

  const rowKey = (r: SearchRow) => `${String(r.exchange)}:${String(r.symbol)}`

  const toggleRowSelection = (r: SearchRow, index: number, shiftKey = false) => {
    const k = rowKey(r)
    if (shiftKey) {
      const fallbackAnchor = anchorKey ?? (filtered[sel] ? rowKey(filtered[sel]) : k)
      const startIdx = filtered.findIndex((item) => rowKey(item) === fallbackAnchor)
      if (startIdx >= 0) {
        const [lo, hi] = startIdx <= index ? [startIdx, index] : [index, startIdx]
        const rangeKeys = filtered.slice(lo, hi + 1).map(rowKey)
        setSelectedKeys((prev) => {
          const next = new Set(prev)
          for (const rk of rangeKeys) next.add(rk)
          return next
        })
      } else {
        setSelectedKeys(new Set([k]))
      }
      if (!anchorKey) setAnchorKey(fallbackAnchor)
      setSel(index)
      return
    }

    setSelectedKeys((prev) => {
      const next = new Set(prev)
      if (next.has(k)) next.delete(k)
      else next.add(k)
      return next
    })
    setAnchorKey(k)
    setSel(index)
  }

  const handleResultClick = (e: React.MouseEvent, r: SearchRow, index: number) => {
    if (multiSelect) {
      e.preventDefault()
      toggleRowSelection(r, index, e.shiftKey)
      return
    }
    chooseRow(r)
  }

  const commitSelected = () => {
    if (selectedKeys.size === 0) return
    const picked = rows.filter((r) => selectedKeys.has(rowKey(r)))
    if (onPickMany) onPickMany(picked)
    else for (const r of picked) onPick(r)
    setSelectedKeys(new Set())
    setAnchorKey(null)
    onOpenChange(false)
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
      if (multiSelect) {
        if ((e.ctrlKey || e.metaKey) && selectedKeys.size > 0) {
          commitSelected()
          return
        }
        const row = filtered[sel]
        if (row) toggleRowSelection(row, sel, e.shiftKey)
        return
      }
      if (expression) {
        pick({ symbol: query.trim(), exchange: '', name: 'Computed chart', expression: true })
        return
      }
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
          {mode === 'symbol' && (
            <div className="flex shrink-0 items-center gap-0.5">
              {OPERATORS.map((op) => (
                <button
                  type="button"
                  key={op.insert}
                  title={op.title}
                  aria-label={op.title}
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
        <div
          className={cn(
            'grid items-center gap-3 border-b px-5 py-1.5 text-[10px] font-medium uppercase tracking-wider text-muted-foreground',
            multiSelect ? 'grid-cols-[18px_1fr_1fr_auto]' : 'grid-cols-[1fr_1fr_auto]'
          )}
        >
          {multiSelect && (
            <input
              type="checkbox"
              aria-label="Select all visible symbols"
              checked={
                filtered.length > 0 && filtered.every((r) => selectedKeys.has(rowKey(r)))
              }
              onChange={(e) => {
                if (e.target.checked) {
                  setSelectedKeys((prev) => {
                    const next = new Set(prev)
                    for (const r of filtered) next.add(rowKey(r))
                    return next
                  })
                } else {
                  setSelectedKeys((prev) => {
                    const next = new Set(prev)
                    for (const r of filtered) next.delete(rowKey(r))
                    return next
                  })
                }
              }}
              className="h-3.5 w-3.5 cursor-pointer accent-primary"
            />
          )}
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
            filtered.map((r, i) => {
              const k = rowKey(r)
              const isSelected = multiSelect && selectedKeys.has(k)
              return (
                <button
                  type="button"
                  key={`${r.symbol}:${r.exchange}`}
                  data-idx={i}
                  onClick={(e) => handleResultClick(e, r, i)}
                  onMouseEnter={() => setSel(i)}
                  className={cn(
                    'grid w-full items-center gap-3 px-5 py-2.5 text-left select-none',
                    multiSelect ? 'grid-cols-[18px_1fr_1fr_auto]' : 'grid-cols-[1fr_1fr_auto]',
                    isSelected
                      ? 'bg-primary/15'
                      : i === sel
                        ? 'bg-accent'
                        : 'hover:bg-accent/50'
                  )}
                >
                  {multiSelect && (
                    <input
                      type="checkbox"
                      checked={isSelected}
                      readOnly
                      tabIndex={-1}
                      aria-hidden="true"
                      className="pointer-events-none h-3.5 w-3.5 accent-primary"
                    />
                  )}
                  <span className="truncate text-sm font-medium">{r.symbol}</span>
                  <span className="truncate text-sm text-muted-foreground">
                    <Highlight text={r.name || ''} q={leg.trim()} />
                  </span>
                  <span className="flex items-center justify-end gap-2 text-xs">
                    <span className="text-[10px] font-medium uppercase text-muted-foreground">
                      {typeBadge(r)}
                    </span>
                    <span className="font-medium text-foreground">{String(r.exchange)}</span>
                  </span>
                </button>
              )
            })
          )}
        </div>

        {multiSelect && selectedKeys.size > 0 ? (
          <div className="flex items-center justify-between border-t bg-primary/10 px-5 py-2.5 text-xs">
            <span className="font-medium text-foreground">
              {selectedKeys.size} symbol{selectedKeys.size > 1 ? 's' : ''} selected
            </span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => {
                  setSelectedKeys(new Set())
                  setAnchorKey(null)
                }}
                className="rounded px-2.5 py-1 text-muted-foreground hover:bg-muted hover:text-foreground"
              >
                Clear
              </button>
              <button
                type="button"
                onClick={commitSelected}
                className="rounded bg-primary px-3 py-1 font-semibold text-primary-foreground hover:bg-primary/90"
              >
                Add Selected ({selectedKeys.size})
              </button>
            </div>
          </div>
        ) : (
          <div className="border-t px-5 py-2.5 text-center text-xs text-muted-foreground">
            {expression ? (
              <>
                Press Enter to chart{' '}
                <span className="font-medium text-foreground">{query.trim()}</span>. A computed chart
                cannot be traded.
              </>
            ) : mode === 'comparison' ? (
              'Search and select a symbol to compare with the current chart.'
            ) : multiSelect ? (
              'Click scrips to check/uncheck them, then click Add Selected.'
            ) : (
              'Start typing to search, then press Enter to load the highlighted symbol. Operators build an expression.'
            )}
          </div>
        )}
      </DialogContent>
    </Dialog>
  )
}
