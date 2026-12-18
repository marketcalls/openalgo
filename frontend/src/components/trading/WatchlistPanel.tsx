/**
 * The watchlist panel on the right of the charting terminal.
 *
 * Lists live in SQLite (blueprints/watchlist.py), not in localStorage: a list
 * built up over months is real work, and in the browser it dies with a cache
 * clear and does not follow the user to a second device.
 *
 * Prices come from useLivePrice, the same hook Positions and Holdings use. It
 * streams over the app's shared WebSocket connection, falls back to the
 * multiquote REST API when the feed is unavailable or the market is closed,
 * and pauses both when the tab is hidden. Reusing it means the watchlist adds
 * no second socket and no polling loop of its own.
 */

import {
  ChevronDown,
  GripVertical,
  MoreHorizontal,
  Plus,
  RefreshCw,
  Search,
  Trash2,
} from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { type Watchlist, type WatchlistItem, watchlistApi, watchlistError } from '@/api/watchlist'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { Input } from '@/components/ui/input'
import { type PriceableItem, useLivePrice } from '@/hooks/useLivePrice'
import { useMarketStatus } from '@/hooks/useMarketStatus'
import { needsPreviousClose, previousClose } from '@/lib/trading/previousClose'
import type { SearchRow } from '@/lib/trading/terminal'
import { cn } from '@/lib/utils'
import { showToast } from '@/utils/toast'
import { PANEL_HEADER, PanelShell } from './panelShell'
import { SymbolSearchDialog } from './SymbolSearchDialog'

/** Remembers which list was open, so a reload lands where the user left off. */
const ACTIVE_LIST_KEY = 'oa-trading-watchlist'

/** Created on first open so the panel is never an empty shell with no list. */
const DEFAULT_LIST_NAME = 'Watchlist'

/**
 * How wide the panel opens until the user drags it.
 *
 * Room for the three default columns beside a whole BANKNIFTY and its
 * NSE_INDEX tag, the widest of the names a list usually starts with. At the
 * shared 340 the move in price would have been paid for by the exchange tags.
 */
const DEFAULT_WIDTH = 392

/**
 * How often the multiquote snapshot is refreshed.
 *
 * Not a fallback despite the option's name: useLivePrice polls this
 * unconditionally, and only the choice of which LTP to display prefers the
 * socket. The one thing this panel actually needs from the snapshot is
 * `prev_close`, which changes once a day, so a rate faster than the hook's
 * own 30s default would be paying the broker for nothing.
 */
const SNAPSHOT_REFRESH_MS = 60000

interface Props {
  /** Authenticates the daily-history lookup that resolves previous closes. */
  apiKey: string
  /** Loads a row into whichever pane the user last touched. */
  onPick(row: SearchRow): void
  /** Bound to the focused pane's search, so results are broker-supported. */
  search(query: string, exchange?: string, limit?: number): Promise<SearchRow[]>
  /** Highlights the row matching the focused pane, as `EXCHANGE:SYMBOL`. */
  activeSymbol?: string | null
}

interface Quote {
  ltp: number
  /**
   * The move from the previous close, in price. Rounded to the decimals the
   * instrument is quoted in, so it is the difference of the two prices as
   * they are printed, with no binary remainder left in it.
   *
   * Null when the snapshot carries no previous close, which is not the same
   * as unchanged. Collapsing the two rendered a confident green +0.00% for a
   * pre-open or thinly quoted instrument, indistinguishable from a symbol
   * that genuinely had not moved.
   */
  change: number | null
  changePercent: number | null
  /** How many decimals this instrument's prices are quoted in. */
  decimals: number
  volume?: number
  high?: number
  low?: number
  open?: number
}

/**
 * Every column the panel can show, in the order they appear.
 *
 * Which of them are on is the user's choice, so the row and its header both
 * build their grid from the same selection: a template computed in one place
 * cannot fall out of register with the cells it sizes.
 *
 * `tone` marks a column that carries direction, which is the only reason a
 * number here is ever coloured.
 */
interface Column {
  id: string
  label: string
  width: number
  /** Carries direction, which is the only reason a number here is coloured. */
  tone?: boolean
  get(quote: Quote): string
}

/**
 * Room for a six-figure price to the paisa (1,34,567.85) in a system font
 * with wider digits than the one this was drawn in. Every price column is
 * the same width, so a row reads as a table whichever of them are chosen.
 */
const PRICE_WIDTH = 70

const COLUMNS: readonly Column[] = [
  {
    id: 'last',
    label: 'Last',
    width: PRICE_WIDTH,
    get: (q: Quote) => fmt(q.ltp, q.decimals),
  },
  {
    id: 'change',
    label: 'Chg',
    width: 62,
    tone: true,
    get: (q: Quote) => (q.change == null ? '-' : signed(q.change, q.decimals)),
  },
  {
    id: 'changePercent',
    label: 'Chg%',
    width: 58,
    tone: true,
    // Two decimals whatever the instrument: a percentage is not a price.
    get: (q: Quote) => (q.changePercent == null ? '-' : `${signed(q.changePercent, 2)}%`),
  },
  { id: 'volume', label: 'Vol', width: 58, get: (q: Quote) => compact(q.volume) },
  {
    id: 'high',
    label: 'High',
    width: PRICE_WIDTH,
    get: (q: Quote) => (q.high ? fmt(q.high, q.decimals) : '-'),
  },
  {
    id: 'low',
    label: 'Low',
    width: PRICE_WIDTH,
    get: (q: Quote) => (q.low ? fmt(q.low, q.decimals) : '-'),
  },
  {
    id: 'open',
    label: 'Open',
    width: PRICE_WIDTH,
    get: (q: Quote) => (q.open ? fmt(q.open, q.decimals) : '-'),
  },
] as const
type ColumnId = string

/** Lakhs and crores: raw volume does not fit a 58px column. */
function compact(value: number | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value) || value === 0) return '-'
  if (value >= 1e7) return `${(value / 1e7).toFixed(2)}Cr`
  if (value >= 1e5) return `${(value / 1e5).toFixed(2)}L`
  if (value >= 1e3) return `${(value / 1e3).toFixed(1)}K`
  return String(Math.round(value))
}

/** What the panel shows, per user. */
interface Display {
  columns: ColumnId[]
  logo: boolean
  exchange: boolean
}

const DISPLAY_KEY = 'oa-trading-watchlist-display'
/**
 * Last, the move in price and the move in percent: the three figures a
 * watchlist is read for. The percent says how big a move is and the price
 * says what it is worth, and a trader comparing two instruments wants both.
 */
const DISPLAY_DEFAULT: Display = {
  columns: ['last', 'change', 'changePercent'],
  logo: true,
  exchange: true,
}

/**
 * Stamped on what is stored, so a later change of default can tell a
 * selection it started from one the user made.
 */
const DISPLAY_VERSION = 2

/**
 * What the panel started every browser with before the price move joined the
 * default. It was written to storage the first time the panel opened, touched
 * or not, so a changed default alone would have reached nobody who had ever
 * opened it.
 */
const FIRST_DEFAULT_COLUMNS: readonly ColumnId[] = ['last', 'changePercent']

function readDisplay(): Display {
  try {
    const saved = JSON.parse(localStorage.getItem(DISPLAY_KEY) || '{}')
    const ids = COLUMNS.map((c) => c.id) as string[]
    // Only the exact selection the older build wrote is moved to the new
    // default, and only once: whatever is stored from here on carries the
    // version, so switching the column off again is remembered. Any other
    // selection is one the user made, and is left as it is.
    const untouched =
      typeof saved.version !== 'number' &&
      Array.isArray(saved.columns) &&
      saved.columns.length === FIRST_DEFAULT_COLUMNS.length &&
      FIRST_DEFAULT_COLUMNS.every((id, i) => saved.columns[i] === id)
    return {
      // Filtered against the live column list, so a stored id from an older
      // build cannot leave the header and the rows disagreeing.
      columns:
        Array.isArray(saved.columns) && !untouched
          ? (saved.columns.filter((c: unknown) => ids.includes(c as string)) as ColumnId[])
          : DISPLAY_DEFAULT.columns,
      logo: typeof saved.logo === 'boolean' ? saved.logo : true,
      exchange: typeof saved.exchange === 'boolean' ? saved.exchange : true,
    }
  } catch {
    return DISPLAY_DEFAULT
  }
}

/** Exchanges whose contracts are quoted to four decimals. */
const FOUR_DECIMAL_EXCHANGES = new Set(['CDS', 'BCD'])

/**
 * How many decimals an instrument's prices are quoted in.
 *
 * Paise everywhere except currency contracts, which trade in steps of a
 * quarter paisa: at two decimals a USDINR future reads as unchanged through
 * most of a session.
 */
function decimalsFor(exchange: string): number {
  return FOUR_DECIMAL_EXCHANGES.has(exchange) ? 4 : 2
}

/**
 * A figure at the decimals it is shown in, so the sign printed with it is the
 * sign of what is printed: 62585.35 - 64635.2 is -2049.8499999999985 in binary,
 * which is -2,049.85.
 */
function roundTo(value: number, decimals: number): number {
  const scale = 10 ** decimals
  return Math.round(value * scale) / scale
}

/**
 * How far the last price is from the previous close, or exactly zero when the
 * two are the same price.
 *
 * Two feeds can hand over the same price as two different binary numbers
 * (1594.3 and 1594.3000000000002), and their difference is then a few parts
 * in ten to the sixteenth rather than nothing. Read as a move, that put a
 * green "+0.00%" on an instrument sitting on its close.
 */
function moveFrom(prevClose: number, ltp: number): number {
  const move = ltp - prevClose
  return Math.abs(move) < Math.abs(prevClose) * 1e-9 ? 0 : move
}

/**
 * A price, to the decimals it is quoted in.
 *
 * It used to drop to one decimal above a thousand to save width, which put a
 * price on screen that never traded (25,349.65 read 25,349.7) and a move that
 * did not add up with it (-2,049.85 read -2,049.8). The columns are wide
 * enough for the full figure.
 *
 * Both bounds are the same number: toLocaleString throws a RangeError if the
 * minimum is ever left above the maximum, which is a throw inside render, and
 * the app's root error boundary turns that into a blank page.
 */
function fmt(value: number, decimals = 2): string {
  if (!Number.isFinite(value)) return '-'
  return value.toLocaleString('en-IN', {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  })
}

/**
 * A move, with its sign. The sign is always printed for a gain and a loss so
 * colour is never the only cue, and never for no move at all: a zero is not a
 * gain, and "+0.00" in green said it was.
 */
function signed(value: number, decimals: number): string {
  const size = fmt(Math.abs(value), decimals)
  return value > 0 ? `+${size}` : value < 0 ? `-${size}` : size
}

/**
 * A stable colour per instrument.
 *
 * A tinted initial, not a brand logo: we have no logo artwork, and inventing
 * one would misrepresent the company. What it buys is a fixed anchor at the
 * start of every row, so the eye finds a symbol by shape and position rather
 * than reading down a column of similar words. The hue is derived from the
 * symbol itself, so it never changes between sessions or devices.
 */
function symbolTint(symbol: string): string {
  let hash = 0
  for (let i = 0; i < symbol.length; i++) hash = (hash * 31 + symbol.charCodeAt(i)) | 0
  return `hsl(${Math.abs(hash) % 360} 55% 45%)`
}

/** The row and its column header share this, so the two cannot drift apart. */
/** The row and its header share this, so the two cannot drift apart. */
function rowGrid(columns: typeof COLUMNS): string {
  // 1fr for the symbol, each chosen column at its own width, 16px for the
  // remove control.
  return `1fr ${columns.map((c) => `${c.width}px`).join(' ')} 16px`
}

export function WatchlistPanel({ apiKey, onPick, search, activeSymbol }: Props) {
  const [lists, setLists] = useState<Watchlist[]>([])
  const [activeId, setActiveId] = useState<number | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [searchOpen, setSearchOpen] = useState(false)
  const [dragId, setDragId] = useState<number | null>(null)
  const [overId, setOverId] = useState<number | null>(null)


  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set())
  const [anchorId, setAnchorId] = useState<number | null>(null)

  // Clear selection when switching watchlists or pressing Escape
  useEffect(() => {
    setSelectedIds(new Set())
    setAnchorId(null)
  }, [activeId])

  useEffect(() => {
    if (selectedIds.size === 0) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setSelectedIds(new Set())
        setAnchorId(null)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [selectedIds.size])


  /** One dialog drives create, rename and copy; `mode` says which. */
  const [nameDialog, setNameDialog] = useState<{
    mode: 'create' | 'rename' | 'copy'
    value: string
  } | null>(null)
  const [confirm, setConfirm] = useState<{ kind: 'delete' | 'clear'; name: string } | null>(null)

  const fileRef = useRef<HTMLInputElement>(null)
  const { isMarketOpen } = useMarketStatus()

  const [display, setDisplay] = useState<Display>(readDisplay)
  useEffect(() => {
    localStorage.setItem(DISPLAY_KEY, JSON.stringify({ version: DISPLAY_VERSION, ...display }))
  }, [display])

  /** The chosen columns, in the canonical order rather than click order. */
  const shownColumns = useMemo(
    () => COLUMNS.filter((c) => display.columns.includes(c.id)),
    [display.columns]
  )
  /**
   * The narrowest the panel can be drawn at with these columns chosen.
   *
   * 16px of padding, 16px for the remove control, 6px between each cell, the
   * columns themselves, and 96px left for the symbol: its letter and a name
   * of about ten characters. The exchange tag is not counted, because it is
   * the part that gives way. Without a floor the symbol column absorbed every
   * column added and collapsed to two letters.
   */
  const minWidth = useMemo(
    () =>
      96 +
      16 +
      16 +
      shownColumns.reduce((sum, c) => sum + c.width, 0) +
      (shownColumns.length + 1) * 6,
    [shownColumns]
  )

  const gridTemplate = useMemo(
    () => rowGrid(shownColumns as unknown as typeof COLUMNS),
    [shownColumns]
  )

  const toggleColumn = (id: ColumnId) =>
    setDisplay((prev) => ({
      ...prev,
      columns: prev.columns.includes(id)
        ? prev.columns.filter((c) => c !== id)
        : [...prev.columns, id],
    }))

  const active = useMemo(
    () => lists.find((l) => l.id === activeId) ?? lists[0] ?? null,
    [lists, activeId]
  )

  /* ── loading ──────────────────────────────────────────────────────────── */
  const loadLists = useCallback(async (): Promise<Watchlist[] | null> => {
    try {
      let loaded = await watchlistApi.list()
      if (loaded.length === 0) {
        // A panel with no list at all has no useful empty state: every action
        // in it needs a list to act on. Making one is what the user would do
        // first anyway.
        try {
          loaded = [await watchlistApi.create(DEFAULT_LIST_NAME)]
        } catch {
          // Someone got there first, and the name is unique per user, so this
          // is a 409 rather than a failure. StrictMode double-mounts this
          // effect in development and a second tab does the same in
          // production, both of which raced two creates on a fresh install
          // and showed the loser an error on a working setup.
          loaded = await watchlistApi.list()
          if (loaded.length === 0) throw new Error('Could not create a watchlist')
        }
      }
      setLoadError(null)
      return loaded
    } catch (error) {
      // Recorded rather than only toasted. Without this the panel falls through
      // to the empty state and tells the user their list is empty when the
      // truth is that the request failed, offering a button that cannot work.
      setLoadError(watchlistError(error, 'Could not load your watchlists'))
      return null
    }
  }, [])

  useEffect(() => {
    let alive = true
    ;(async () => {
      const loaded = await loadLists()
      if (!alive) return
      if (loaded) {
        setLists(loaded)
        const saved = Number(localStorage.getItem(ACTIVE_LIST_KEY))
        setActiveId(loaded.some((l) => l.id === saved) ? saved : loaded[0].id)
      }
      setLoading(false)
    })()
    return () => {
      alive = false
    }
  }, [loadLists])

  useEffect(() => {
    if (activeId != null) localStorage.setItem(ACTIVE_LIST_KEY, String(activeId))
  }, [activeId])

  const refresh = useCallback(
    async (selectId?: number) => {
      const loaded = await watchlistApi.list()
      setLists(loaded)
      if (selectId != null) setActiveId(selectId)
      else if (loaded.length && !loaded.some((l) => l.id === activeId)) setActiveId(loaded[0].id)
    },
    [activeId]
  )

  const retry = async () => {
    setLoading(true)
    const loaded = await loadLists()
    if (loaded) {
      setLists(loaded)
      // Keep the list the user was on. Jumping to the first one made a
      // recovered failure look like a lost selection.
      const saved = Number(localStorage.getItem(ACTIVE_LIST_KEY))
      setActiveId(loaded.some((l) => l.id === saved) ? saved : loaded[0].id)
    }
    setLoading(false)
  }

  /* ── live prices ──────────────────────────────────────────────────────── */
  const items = useMemo(() => active?.items ?? [], [active])

  // A stable identity for the hook's dependency chain: `items` is a fresh array
  // on every render, and useLivePrice keys its subscription off this.
  const symbolKey = items.map((i) => `${i.exchange}:${i.symbol}`).join(',')
  // biome-ignore lint/correctness/useExhaustiveDependencies: symbolKey IS the identity of items; depending on the array itself resubscribes every render
  const priceable = useMemo<PriceableItem[]>(
    () => items.map((i) => ({ symbol: i.symbol, exchange: i.exchange })),
    // react-doctor-disable-next-line react-doctor/exhaustive-deps -- keyed on symbolKey, the content of items, so a new items array with the same symbols does not resubscribe the live prices
    [symbolKey]
  )

  const {
    data: priced,
    multiQuotes,
    isLive,
    isFallbackMode,
    isAnyMarketOpen,
  } = useLivePrice(priceable, {
    enabled: priceable.length > 0,
    useMultiQuotesFallback: true,
    multiQuotesRefreshInterval: SNAPSHOT_REFRESH_MS,
    pauseWhenHidden: true,
  })

  /**
   * Previous closes resolved from daily history.
   *
   * Only for instruments whose quote did not carry a usable one. What a
   * broker puts in `prev_close` is its own convention, and some report the
   * CURRENT session's close there, which equals the last traded price and
   * turns every row into +0.00%. See lib/trading/previousClose.ts.
   */
  const [resolvedCloses, setResolvedCloses] = useState<Record<string, number>>({})

  /**
   * Last price and change per row.
   *
   * The live price comes from the hook, which has already chosen between the
   * feed and the REST fallback. The previous close comes from the snapshot
   * when it is usable and from daily history when it is not, which is the
   * same bar the chart legend reads, so a row agrees with the chart it opens.
   */
  const quotes = useMemo(() => {
    const next: Record<string, Quote> = {}
    for (const row of priced) {
      const key = `${row.exchange}:${row.symbol}`
      const snapshot = multiQuotes.get(key)
      const ltp = row.ltp ?? snapshot?.ltp
      if (typeof ltp !== 'number' || ltp === 0) continue

      const prevClose = needsPreviousClose(snapshot?.prev_close, ltp)
        ? resolvedCloses[key]
        : snapshot?.prev_close
      const decimals = decimalsFor(row.exchange)
      const move = typeof prevClose === 'number' && prevClose > 0 ? moveFrom(prevClose, ltp) : null
      next[key] = {
        ltp,
        change: move == null ? null : roundTo(move, decimals),
        changePercent: move == null ? null : (move / (prevClose as number)) * 100,
        decimals,
        volume: snapshot?.volume,
        high: snapshot?.high,
        low: snapshot?.low,
        open: snapshot?.open,
      }
    }
    return next
  }, [priced, multiQuotes, resolvedCloses])

  // One request per instrument per trading day, and only for the ones that
  // need it, so a broker whose quote already carries a real previous close
  // costs nothing extra.
  useEffect(() => {
    let alive = true
    for (const row of priced) {
      const key = `${row.exchange}:${row.symbol}`
      const snapshot = multiQuotes.get(key)
      const ltp = row.ltp ?? snapshot?.ltp
      if (typeof ltp !== 'number' || ltp === 0) continue
      if (!needsPreviousClose(snapshot?.prev_close, ltp)) continue
      if (resolvedCloses[key] !== undefined) continue

      void previousClose(apiKey, row.symbol, row.exchange, isMarketOpen(row.exchange)).then(
        (value) => {
          // A failure is recorded as 0, not skipped. This effect re-runs on
          // every tick (useLivePrice hands back a new array each time), and an
          // absent key reads as "not asked yet", so leaving it out re-requested
          // an unresolvable symbol several times a second.
          if (alive) setResolvedCloses((prev) => ({ ...prev, [key]: value ?? 0 }))
        }
      )
    }
    return () => {
      alive = false
    }
  }, [priced, multiQuotes, resolvedCloses, apiKey, isMarketOpen])

  /**
   * When the snapshot last actually arrived.
   *
   * useLivePrice swallows a failed multiquote silently, so "refreshing over
   * REST" was a statement of intent rather than outcome: with both the socket
   * and REST down the caption still claimed a refresh while nothing moved.
   * Watching the map's identity is what turns that into an observation.
   */
  const [lastSnapshotAt, setLastSnapshotAt] = useState<number | null>(null)
  // biome-ignore lint/correctness/useExhaustiveDependencies: multiQuotes is the signal; its identity changes only when a fetch actually resolved
  useEffect(() => {
    if (multiQuotes.size > 0) setLastSnapshotAt(Date.now())
  }, [multiQuotes])

  /**
   * What the footer says about where these numbers came from.
   *
   * Null while the feed is carrying ticks, which is the case that needs no
   * caption.
   */
  const stale = lastSnapshotAt != null && Date.now() - lastSnapshotAt > SNAPSHOT_REFRESH_MS * 2
  const feedNote =
    priceable.length === 0 || isLive
      ? null
      : !isAnyMarketOpen
        ? 'Market closed. Showing last traded prices.'
        : !isFallbackMode
          ? null
          : stale && lastSnapshotAt
            ? `Not updating. Last updated ${new Date(lastSnapshotAt).toLocaleTimeString()}`
            : 'Live feed unavailable. Refreshing over REST.'

  /* ── list actions ─────────────────────────────────────────────────────── */
  const submitName = async () => {
    if (!nameDialog) return
    const name = nameDialog.value.trim()
    if (!name) return

    try {
      if (nameDialog.mode === 'rename' && active) {
        await watchlistApi.rename(active.id, name)
        await refresh(active.id)
      } else {
        // Create and copy are the same call; a copy just carries the current
        // list's instruments with it.
        const seed = nameDialog.mode === 'copy' ? active?.items : undefined
        const created = await watchlistApi.create(name, seed)
        await refresh(created.id)
      }
      setNameDialog(null)
    } catch (error) {
      showToast.error(watchlistError(error, 'Could not save the list'))
    }
  }

  const runConfirm = async () => {
    if (!confirm || !active) return
    try {
      if (confirm.kind === 'delete') {
        await watchlistApi.remove(active.id)
        const remaining = lists.filter((l) => l.id !== active.id)
        // Deleting the last list would leave the panel with nothing to act on,
        // so it is replaced rather than left empty.
        if (remaining.length === 0) {
          const created = await watchlistApi.create(DEFAULT_LIST_NAME)
          await refresh(created.id)
        } else {
          await refresh(remaining[0].id)
        }
      } else {
        await watchlistApi.clear(active.id)
        await refresh(active.id)
      }
      setConfirm(null)
    } catch (error) {
      showToast.error(watchlistError(error, 'Could not update the list'))
    }
  }

  const addSymbol = async (row: SearchRow) => {
    if (!active) return
    try {
      await watchlistApi.addItem(active.id, row.symbol, row.exchange)
      await refresh(active.id)
    } catch (error) {
      showToast.error(watchlistError(error, 'Could not add the instrument'))
    }
  }

  const addManySymbols = async (rowsToAdd: SearchRow[]) => {
  if (!active || rowsToAdd.length === 0) return
  const existing = new Set(active.items.map((i) => `${i.exchange}:${i.symbol}`))
  const uniqueNew = rowsToAdd.filter((r) => !existing.has(`${r.exchange}:${r.symbol}`))
  if (uniqueNew.length === 0) {
    showToast.info('Selected symbols are already in the watchlist')
    return
  }
  try {
    await Promise.all(
      uniqueNew.map((row) => watchlistApi.addItem(active.id, row.symbol, row.exchange))
    )
    await refresh(active.id)
    showToast.success(`Added ${uniqueNew.length} symbol${uniqueNew.length > 1 ? 's' : ''}`)
  } catch (error) {
    showToast.error(watchlistError(error, 'Could not add selected instruments'))
  }
}

  const removeSymbol = async (item: WatchlistItem) => {
    if (!active) return
    // Optimistic: the row disappears on click rather than after a round trip,
    // and refresh() below is what makes it authoritative.
    setLists((prev) =>
      prev.map((l) =>
        l.id === active.id ? { ...l, items: l.items.filter((i) => i.id !== item.id) } : l
      )
    )
    try {
      await watchlistApi.removeItem(active.id, item.id)
    } catch (error) {
      showToast.error(watchlistError(error, 'Could not remove the instrument'))
      // The recovery read can fail too, and this runs inside a void-called
      // async function, where that would surface as an unhandled rejection.
      await refresh(active.id).catch(() => {})
    }
  }
    const removeSelectedSymbols = async () => {
    if (!active || selectedIds.size === 0) return
    const toRemove = active.items.filter((i) => selectedIds.has(i.id))
    const idsSet = new Set(toRemove.map((i) => i.id))

    setLists((prev) =>
      prev.map((l) =>
        l.id === active.id ? { ...l, items: l.items.filter((i) => !idsSet.has(i.id)) } : l
      )
    )
    setSelectedIds(new Set())
    setAnchorId(null)

    try {
      await Promise.all(toRemove.map((item) => watchlistApi.removeItem(active.id, item.id)))
      showToast.success(`Removed ${toRemove.length} instrument${toRemove.length > 1 ? 's' : ''}`)
    } catch (error) {
      showToast.error(watchlistError(error, 'Could not remove selected instruments'))
      await refresh(active.id).catch(() => {})
    }
  }

  const handleRowClick = (e: React.MouseEvent, item: WatchlistItem, index: number) => {
    if (e.ctrlKey || e.metaKey) {
      e.preventDefault()
      setSelectedIds((prev) => {
        const next = new Set(prev)
        if (next.has(item.id)) next.delete(item.id)
        else next.add(item.id)
        return next
      })
      setAnchorId(item.id)
      return
    }

    if (e.shiftKey) {
      e.preventDefault()
      const fallbackAnchor =
        anchorId ?? items.find((i) => `${i.exchange}:${i.symbol}` === activeSymbol)?.id ?? item.id
      const startIdx = items.findIndex((i) => i.id === fallbackAnchor)
      if (startIdx >= 0) {
        const [lo, hi] = startIdx <= index ? [startIdx, index] : [index, startIdx]
        const rangeIds = items.slice(lo, hi + 1).map((i) => i.id)
        setSelectedIds((prev) => {
          const next = new Set(prev)
          for (const id of rangeIds) next.add(id)
          return next
        })
      } else {
        setSelectedIds(new Set([item.id]))
      }
      if (anchorId == null) setAnchorId(fallbackAnchor)
      return
    }

    if (selectedIds.size > 0) setSelectedIds(new Set())
    setAnchorId(item.id)
    onPick({ symbol: item.symbol, exchange: item.exchange })
  }


  /* ── drag to reorder ──────────────────────────────────────────────────── */
  const dropOn = async (targetId: number) => {
    setOverId(null)
    if (!active || dragId == null || dragId === targetId) return

    const ordered = [...active.items]
    const from = ordered.findIndex((i) => i.id === dragId)
    const to = ordered.findIndex((i) => i.id === targetId)
    if (from < 0 || to < 0) return

    const [moved] = ordered.splice(from, 1)
    ordered.splice(to, 0, moved)
    setLists((prev) => prev.map((l) => (l.id === active.id ? { ...l, items: ordered } : l)))
    setDragId(null)

    try {
      await watchlistApi.reorderItems(
        active.id,
        ordered.map((i) => i.id)
      )
    } catch (error) {
      showToast.error(watchlistError(error, 'Could not save the new order'))
      await refresh(active.id).catch(() => {})
    }
  }

  /* ── import / export ──────────────────────────────────────────────────── */
  const exportList = () => {
    if (!active) return
    const payload = {
      name: active.name,
      items: active.items.map((i) => ({ symbol: i.symbol, exchange: i.exchange })),
    }
    const url = URL.createObjectURL(
      new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' })
    )
    const link = document.createElement('a')
    link.href = url
    link.download = `${active.name.replace(/[^\w.-]+/g, '_')}.json`
    link.click()
    URL.revokeObjectURL(url)
  }

  const importList = async (file: File) => {
    try {
      const parsed = JSON.parse(await file.text())
      const raw = Array.isArray(parsed) ? parsed : parsed.items
      if (!Array.isArray(raw)) throw new Error('No instruments in that file')

      const seed = raw
        .map((entry: { symbol?: string; exchange?: string }) => ({
          symbol: String(entry?.symbol ?? '')
            .trim()
            .toUpperCase(),
          exchange: String(entry?.exchange ?? '')
            .trim()
            .toUpperCase(),
        }))
        .filter((entry) => entry.symbol && entry.exchange)
      if (seed.length === 0) throw new Error('No instruments in that file')

      // The name in the file may already be taken. Suffixing on the client is
      // what keeps an import from failing on a 409 the user cannot resolve
      // without editing the file by hand.
      const base = String(parsed?.name || file.name.replace(/\.json$/i, '')) || 'Imported'
      const taken = new Set(lists.map((l) => l.name))
      let name = base
      for (let n = 2; taken.has(name); n++) name = `${base} (${n})`

      const created = await watchlistApi.create(name, seed)
      await refresh(created.id)
      showToast.success(`Imported ${seed.length} instruments into ${name}`)
    } catch (error) {
      showToast.error(
        error instanceof SyntaxError
          ? 'That file is not valid JSON'
          : watchlistError(error, (error as Error)?.message || 'Could not import that file')
      )
    }
  }

  /* ── render ───────────────────────────────────────────────────────────── */
  const nameDialogTitle =
    nameDialog?.mode === 'rename'
      ? 'Rename list'
      : nameDialog?.mode === 'copy'
        ? 'Copy list'
        : 'New list'

  return (
    <PanelShell
      id="oa-panel-watchlist"
      label="Watchlist"
      storageKey="oa-trading-watchlist-width"
      defaultWidth={DEFAULT_WIDTH}
      minWidth={minWidth}
    >
      {/* Header: which list, and what can be done to it. Its height lands the
          rule on the same line as every pane toolbar's. */}
      <div className={PANEL_HEADER}>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button
              type="button"
              className="flex h-8 min-w-0 flex-1 items-center gap-1 rounded-md px-1.5 text-left text-[13px] font-medium transition-colors hover:bg-accent focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              disabled={!active}
            >
              <span className="truncate">{active?.name ?? 'Watchlist'}</span>
              <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start" className="w-56">
            <DropdownMenuItem onSelect={() => setNameDialog({ mode: 'create', value: '' })}>
              Create new list...
            </DropdownMenuItem>
            <DropdownMenuItem
              disabled={!active}
              onSelect={() =>
                active && setNameDialog({ mode: 'copy', value: `${active.name} copy` })
              }
            >
              Make a copy...
            </DropdownMenuItem>
            <DropdownMenuItem
              disabled={!active}
              onSelect={() => active && setNameDialog({ mode: 'rename', value: active.name })}
            >
              Rename...
            </DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem onSelect={() => fileRef.current?.click()}>
              Import list...
            </DropdownMenuItem>
            <DropdownMenuItem disabled={!active || items.length === 0} onSelect={exportList}>
              Export list...
            </DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem
              disabled={!active || items.length === 0}
              onSelect={() => active && setConfirm({ kind: 'clear', name: active.name })}
            >
              Clear list
            </DropdownMenuItem>
            <DropdownMenuItem
              disabled={!active}
              className="text-destructive focus:text-destructive"
              onSelect={() => active && setConfirm({ kind: 'delete', name: active.name })}
            >
              Delete list
            </DropdownMenuItem>

            {lists.length > 1 && (
              <>
                <DropdownMenuSeparator />
                <div className="px-2 pb-1 pt-1.5 text-[10px] font-medium uppercase tracking-wider text-muted-foreground/70">
                  Your lists
                </div>
                {lists.map((list) => (
                  <DropdownMenuItem
                    key={list.id}
                    onSelect={() => setActiveId(list.id)}
                    className={cn(list.id === active?.id && 'bg-accent')}
                  >
                    <span className="flex-1 truncate">{list.name}</span>
                    <span className="ml-2 shrink-0 text-[11px] tabular-nums text-muted-foreground">
                      {list.items.length}
                    </span>
                  </DropdownMenuItem>
                ))}
              </>
            )}
          </DropdownMenuContent>
        </DropdownMenu>

        <Button
          variant="ghost"
          size="icon"
          className="h-8 w-8 shrink-0"
          disabled={!active}
          onClick={() => setSearchOpen(true)}
          title="Add instrument"
          aria-label="Add instrument"
        >
          <Plus className="h-4 w-4" />
        </Button>

        {/* What the rows show. Separate from the list menu beside it: that
            one acts on the list, this one only changes how it is drawn. */}
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button
              variant="ghost"
              size="icon"
              className="h-8 w-8 shrink-0"
              title="Customise columns"
              aria-label="Customise columns"
            >
              <MoreHorizontal className="h-4 w-4" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="w-52">
            <DropdownMenuLabel className="text-[10px] font-medium uppercase tracking-wider text-muted-foreground/70">
              Columns
            </DropdownMenuLabel>
            {COLUMNS.map((column) => (
              <DropdownMenuCheckboxItem
                key={column.id}
                checked={display.columns.includes(column.id)}
                // The menu stays open: choosing columns is several decisions,
                // and closing after each one would mean reopening every time.
                onSelect={(e) => e.preventDefault()}
                onCheckedChange={() => toggleColumn(column.id)}
                className="text-[12px]"
              >
                {column.label === 'Chg'
                  ? 'Change'
                  : column.label === 'Chg%'
                    ? 'Change %'
                    : column.label === 'Vol'
                      ? 'Volume'
                      : column.label}
              </DropdownMenuCheckboxItem>
            ))}

            <DropdownMenuSeparator />
            <DropdownMenuLabel className="text-[10px] font-medium uppercase tracking-wider text-muted-foreground/70">
              Symbol display
            </DropdownMenuLabel>
            <DropdownMenuCheckboxItem
              checked={display.logo}
              onSelect={(e) => e.preventDefault()}
              onCheckedChange={(v) => setDisplay((prev) => ({ ...prev, logo: v }))}
              className="text-[12px]"
            >
              Symbol letter
            </DropdownMenuCheckboxItem>
            <DropdownMenuCheckboxItem
              checked={display.exchange}
              onSelect={(e) => e.preventDefault()}
              onCheckedChange={(v) => setDisplay((prev) => ({ ...prev, exchange: v }))}
              className="text-[12px]"
            >
              Exchange
            </DropdownMenuCheckboxItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
      

            {selectedIds.size > 0 && (
        <div className="flex items-center justify-between border-b bg-primary/10 px-2 py-1 text-[11px]">
          <span className="font-medium text-foreground">
            {selectedIds.size} selected
          </span>
          <div className="flex items-center gap-1.5">
            <Button
              type="button"
              variant="destructive"
              size="sm"
              className="h-6 px-2 text-[11px]"
              onClick={() => void removeSelectedSymbols()}
            >
              Remove ({selectedIds.size})
            </Button>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="h-6 px-1.5 text-[11px]"
              onClick={() => {
                setSelectedIds(new Set())
                setAnchorId(null)
              }}
            >
              Clear
            </Button>
          </div>
        </div>
      )}
     

      <div className="min-h-0 flex-1 overflow-y-auto">
        {/* Column header, built from the same selection as the rows below.
            It lives inside the scrolling box and sticks to its top, so it is
            exactly as wide as the rows. Outside it, a list long enough to
            scroll lost the scrollbar's width from every row and from none of
            the labels, and each label sat that far to the right of the
            figures under it. Above the rows' own controls, below the panel's
            resize handle. */}
        <div
          data-testid="watchlist-columns"
          className="sticky top-0 z-[11] grid gap-x-1.5 border-b bg-background px-2 py-1 text-[10px] font-medium uppercase tracking-wider text-muted-foreground/70"
          style={{ gridTemplateColumns: gridTemplate }}
        >
          <span>Symbol</span>
          {shownColumns.map((column) => (
            <span key={column.id} data-column={column.id} className="text-right">
              {column.label}
            </span>
          ))}
          <span />
        </div>

        {loading ? (
          <p className="p-3 text-[12px] text-muted-foreground">Loading...</p>
        ) : loadError ? (
          <div className="flex flex-col items-center gap-2 p-6 text-center">
            <p className="text-[12px] text-muted-foreground">{loadError}</p>
            <Button
              variant="outline"
              size="sm"
              className="h-7 gap-1.5"
              onClick={() => void retry()}
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Retry
            </Button>
          </div>
        ) : items.length === 0 ? (
          <div className="flex flex-col items-center gap-2 p-6 text-center">
            <Search className="h-5 w-5 text-muted-foreground/50" />
            <p className="text-[12px] text-muted-foreground">This list is empty.</p>
            <Button variant="outline" size="sm" className="h-7" onClick={() => setSearchOpen(true)}>
              Add an instrument
            </Button>
          </div>
        ) : (
          items.map((item, index) => {
            const key = `${item.exchange}:${item.symbol}`
            const quote = quotes[key]
            const isSelected = selectedIds.has(item.id)
            // Three states, not two: no previous close means no direction, and
            // neither does a close the price is sitting exactly on. Read from
            // the percent, which is not rounded to the price's decimals.
            const direction = !quote?.changePercent
              ? 'flat'
              : quote.changePercent > 0
                ? 'up'
                : 'down'
            // Which side of the hovered row the dragged one will land on.
            // dropOn splices out then re-inserts at the target index, so a
            // downward drag lands BELOW the row it was dropped on; drawing
            // the line above it both times told the user the wrong thing.
            const dropBelow = dragId != null && items.findIndex((i) => i.id === dragId) < index
            return (
              <div
                key={item.id}
                data-testid="watchlist-row"
                draggable
                onDragStart={(e) => {
                  // Firefox refuses to begin a drag unless dataTransfer carries
                  // something, so this is what makes reordering work there.
                  e.dataTransfer.effectAllowed = 'move'
                  e.dataTransfer.setData('text/plain', String(item.id))
                  setDragId(item.id)
                }}
                onDragOver={(e) => {
                  e.preventDefault()
                  e.dataTransfer.dropEffect = 'move'
                  setOverId(item.id)
                }}
                onDragLeave={() => setOverId((id) => (id === item.id ? null : id))}
                onDrop={() => void dropOn(item.id)}
                onDragEnd={() => {
                  setDragId(null)
                  setOverId(null)
                }}
                style={{ gridTemplateColumns: gridTemplate }}
                className={cn(
                  'grid gap-x-1.5',
                  'group relative items-center px-2 py-1 text-[12px] transition-colors hover:bg-accent/50',
                  // The charted row carries a left marker as well as a wash.
                  // Hover alone was the same bg-accent, so pointing at any row
                  // made it look like the one currently on the chart.
                  //
                  // var(--color-primary), never hsl(var(--primary)): this app
                  // carries two token systems and the later, unlayered one
                  // defines --primary as a complete oklch(), so hsl() of it is
                  // invalid and the whole box-shadow is dropped. Tailwind's
                  // @theme maps --color-primary to whichever is live. See the
                  // long-form account in TickBox.tsx.
                  //
                  // hover:bg-accent/50 outranks bg-accent on specificity, so the
                  // wash needs !important or hovering the charted row lightens
                  // it into looking like every other hovered row.
                  activeSymbol === key &&
                    '!bg-accent font-medium shadow-[inset_2px_0_0_0_var(--color-primary)]',
                                   isSelected &&
                 '!bg-primary/15 ring-1 ring-inset ring-primary/60',

                  dragId === item.id && 'opacity-40',
                  // A line where the row will land. An inset shadow rather than
                  // a border: a border adds 2px to an auto-height row, so every
                  // row below it jumped as the pointer moved down the list.
                  overId === item.id &&
                    dragId !== item.id &&
                    (dropBelow
                      ? 'shadow-[inset_0_-2px_0_0_var(--color-primary)]'
                      : 'shadow-[inset_0_2px_0_0_var(--color-primary)]')
                      
                )}
              >
                {/* A real button stretched over the row rather than a
                    role="button" div. The row carries a delete control of its
                    own, and a button inside a button is invalid HTML; laying
                    the click target underneath keeps both real buttons and
                    gives keyboard users the row for free. The drag handlers
                    stay on the wrapper, which still receives them because a
                    plain button is not itself draggable. */}
                <button
                  type="button"
                                 onClick={(e) => handleRowClick(e, item, index)}
               onKeyDown={(e) => {
                 if (e.key === 'Delete' || e.key === 'Backspace') {
                   e.preventDefault()
                   if (selectedIds.size > 0 && selectedIds.has(item.id)) {
                     void removeSelectedSymbols()
                   } else {
                     void removeSymbol(item)
                   }
                 }
               }}

                  className="absolute inset-0 cursor-pointer rounded-sm focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring"
                  aria-label={`Chart ${item.symbol} on ${item.exchange}`}
                  // The whole name and its exchange, for a row too narrow to
                  // show both. It sits here because this button is what the
                  // pointer is over: the cells above it take no pointer events,
                  // so a title on the symbol itself never appeared.
                  title={`${item.symbol} (${item.exchange})`}
                  // The charted row said so only in colour. This states it, so
                  // a screen reader hears which instrument is on the chart and a
                  // test can assert the fact rather than a Tailwind class that
                  // jsdom has no cascade to evaluate.
                  aria-current={activeSymbol === key ? true : undefined}
                />

                {/* Out of flow: at rest the grip costs the symbol column no
                    width at all, which is the column under the most pressure. */}
                <GripVertical className="pointer-events-none absolute left-0 top-1/2 h-3 w-3 -translate-y-1/2 text-transparent transition-colors group-hover:text-muted-foreground/50" />
                {/* The name outranks the exchange tag. The cell is one line
                    high and wraps, so a tag with no room beside the whole name
                    drops to a second line that is clipped away, and comes back
                    as soon as the panel is wide enough. With the tag fixed in
                    place the name paid for every column added, and NIFTY read
                    "NI..." beside a complete NSE_INDEX. The letter and the name
                    are one item so they can never be the part that wraps. */}
                 <span className="pointer-events-none relative flex h-[18px] min-w-0 items-center gap-x-1.5 overflow-hidden leading-[18px]">
                  <input
                    type="checkbox"
                    checked={selectedIds.has(item.id)}
                    onClick={(e) => e.stopPropagation()}
                    onChange={() => {
                      setSelectedIds((prev) => {
                        const next = new Set(prev)
                        if (next.has(item.id)) next.delete(item.id)
                        else next.add(item.id)
                        return next
                      })
                      setAnchorId(item.id)
                    }}
                    aria-label={`Select ${item.symbol} on ${item.exchange}`}
                    className="pointer-events-auto relative z-10 h-3.5 w-3.5 shrink-0 cursor-pointer accent-primary"
                  />
                  <span className="flex h-[18px] min-w-0 max-w-full items-center gap-1.5">

                    {display.logo && (
                      <span
                        className="flex h-4 w-4 shrink-0 items-center justify-center rounded-full text-[9px] font-semibold leading-none text-white"
                        style={{ backgroundColor: symbolTint(item.symbol) }}
                        aria-hidden="true"
                      >
                        {item.symbol.charAt(0)}
                      </span>
                    )}
                    <span data-testid="watchlist-name" className="truncate font-medium">
                      {item.symbol}
                    </span>
                  </span>
                  {display.exchange && (
                    <span
                      data-testid="watchlist-exchange"
                      className="shrink-0 text-[10px] text-muted-foreground"
                    >
                      {item.exchange}
                    </span>
                  )}
                </span>

                {/* Always visible. Hiding the number the user hovered in order
                    to read it, so a control can borrow its cell, trades the
                    panel's whole purpose for one action used once per row. */}
                {shownColumns.map((column) => (
                  <span
                    key={column.id}
                    data-column={column.id}
                    // Which way the row moved, stated rather than only
                    // coloured: a test can assert it, where a colour class
                    // says nothing in a renderer with no cascade.
                    data-direction={column.tone ? direction : undefined}
                    className={cn(
                      'pointer-events-none relative text-right tabular-nums',
                      // Only a column carrying direction is coloured.
                      column.tone && direction === 'up' && 'text-emerald-600 dark:text-emerald-400',
                      column.tone && direction === 'down' && 'text-rose-600 dark:text-rose-400',
                      (!column.tone || direction === 'flat') && 'text-muted-foreground',
                      !column.tone && quote && 'text-foreground'
                    )}
                  >
                    {quote ? column.get(quote) : '-'}
                  </span>
                ))}

                <button
                  type="button"
                  tabIndex={-1}
                  onClick={() => void removeSymbol(item)}
                  className="relative z-10 flex h-4 w-4 items-center justify-center rounded text-muted-foreground opacity-0 transition-opacity hover:text-destructive group-hover:opacity-100"
                  title={`Remove ${item.symbol}`}
                  aria-label={`Remove ${item.symbol}`}
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            )
          })
        )}
      </div>

      {/* Hidden file input backing "Import list..." */}
      <input
        ref={fileRef}
        type="file"
        accept="application/json,.json"
        className="hidden"
        onChange={(e) => {
          const file = e.target.files?.[0]
          if (file) void importList(file)
          // Reset so choosing the same file twice fires change both times.
          e.target.value = ''
        }}
      />

      {/* Where these numbers came from, whenever that is not the live feed.
          Matches the option chain's freshness line. */}
      {feedNote && (
        <p
          className={cn(
            'shrink-0 border-t px-2 py-1 text-[10px]',
            stale ? 'text-amber-600 dark:text-amber-400' : 'text-muted-foreground'
          )}
        >
          {feedNote}
        </p>
      )}

      <SymbolSearchDialog
  open={searchOpen}
  onOpenChange={setSearchOpen}
  search={search}
  multiSelect
  onPick={(row) => void addSymbol(row)}
  onPickMany={(rowsToAdd) => void addManySymbols(rowsToAdd)}
/>


      {/* Create / rename / copy */}
      <Dialog open={nameDialog !== null} onOpenChange={(open) => !open && setNameDialog(null)}>
        <DialogContent className="sm:max-w-sm">
          <DialogHeader>
            <DialogTitle>{nameDialogTitle}</DialogTitle>
            <DialogDescription>
              {nameDialog?.mode === 'copy'
                ? 'The new list starts with the same instruments.'
                : 'Names must be unique.'}
            </DialogDescription>
          </DialogHeader>
          <Input
            autoFocus
            value={nameDialog?.value ?? ''}
            maxLength={64}
            placeholder="List name"
            onChange={(e) =>
              setNameDialog((prev) => (prev ? { ...prev, value: e.target.value } : prev))
            }
            onKeyDown={(e) => {
              if (e.key === 'Enter') void submitName()
            }}
          />
          <DialogFooter>
            <Button variant="outline" onClick={() => setNameDialog(null)}>
              Cancel
            </Button>
            <Button disabled={!nameDialog?.value.trim()} onClick={() => void submitName()}>
              Save
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Clear / delete */}
      <Dialog open={confirm !== null} onOpenChange={(open) => !open && setConfirm(null)}>
        <DialogContent className="sm:max-w-sm">
          <DialogHeader>
            <DialogTitle>{confirm?.kind === 'delete' ? 'Delete list' : 'Clear list'}</DialogTitle>
            <DialogDescription>
              {confirm?.kind === 'delete'
                ? `"${confirm?.name}" and everything in it will be removed. This cannot be undone.`
                : `Every instrument will be removed from "${confirm?.name}". The list itself stays.`}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirm(null)}>
              Cancel
            </Button>
            <Button variant="destructive" onClick={() => void runConfirm()}>
              {confirm?.kind === 'delete' ? 'Delete' : 'Clear'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </PanelShell>
  )
}
