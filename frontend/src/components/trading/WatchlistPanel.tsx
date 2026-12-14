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
  Check,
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

const ACTIVE_LIST_KEY = 'oa-trading-watchlist'
const DEFAULT_LIST_NAME = 'Watchlist'
const SNAPSHOT_REFRESH_MS = 60000

interface Props {
  apiKey: string
  onPick(row: SearchRow): void
  search(query: string, exchange?: string, limit?: number): Promise<SearchRow[]>
  activeSymbol?: string | null
}

interface Quote {
  ltp: number
  change: number | null
  changePercent: number | null
  volume?: number
  high?: number
  low?: number
  open?: number
}

interface Column {
  id: string
  label: string
  width: number
  tone?: boolean
  get(quote: Quote): string
}

const COLUMNS: readonly Column[] = [
  { id: 'last', label: 'Last', width: 64, get: (q: Quote) => fmt(q.ltp) },
  {
    id: 'change',
    label: 'Chg',
    width: 60,
    tone: true,
    get: (q: Quote) => (q.change == null ? '-' : `${q.change >= 0 ? '+' : ''}${fmt(q.change)}`),
  },
  {
    id: 'changePercent',
    label: 'Chg%',
    width: 58,
    tone: true,
    get: (q: Quote) =>
      q.changePercent == null
        ? '-'
        : `${q.changePercent >= 0 ? '+' : ''}${q.changePercent.toFixed(2)}%`,
  },
  { id: 'volume', label: 'Vol', width: 58, get: (q: Quote) => compact(q.volume) },
  { id: 'high', label: 'High', width: 60, get: (q: Quote) => (q.high ? fmt(q.high) : '-') },
  { id: 'low', label: 'Low', width: 60, get: (q: Quote) => (q.low ? fmt(q.low) : '-') },
  { id: 'open', label: 'Open', width: 60, get: (q: Quote) => (q.open ? fmt(q.open) : '-') },
] as const
type ColumnId = string

function compact(value: number | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value) || value === 0) return '-'
  if (value >= 1e7) return `${(value / 1e7).toFixed(2)}Cr`
  if (value >= 1e5) return `${(value / 1e5).toFixed(2)}L`
  if (value >= 1e3) return `${(value / 1e3).toFixed(1)}K`
  return String(Math.round(value))
}

interface Display {
  columns: ColumnId[]
  logo: boolean
  exchange: boolean
}

const DISPLAY_KEY = 'oa-trading-watchlist-display'
const DISPLAY_DEFAULT: Display = {
  columns: ['last', 'changePercent'],
  logo: true,
  exchange: true,
}

function readDisplay(): Display {
  try {
    const saved = JSON.parse(localStorage.getItem(DISPLAY_KEY) || '{}')
    const ids = COLUMNS.map((c) => c.id) as string[]
    return {
      columns: Array.isArray(saved.columns)
        ? (saved.columns.filter((c: unknown) => ids.includes(c as string)) as ColumnId[])
        : DISPLAY_DEFAULT.columns,
      logo: typeof saved.logo === 'boolean' ? saved.logo : true,
      exchange: typeof saved.exchange === 'boolean' ? saved.exchange : true,
    }
  } catch {
    return DISPLAY_DEFAULT
  }
}

function fmt(value: number): string {
  if (!Number.isFinite(value)) return '-'
  const dp = Math.abs(value) >= 1000 ? 1 : 2
  return value.toLocaleString('en-IN', {
    minimumFractionDigits: dp,
    maximumFractionDigits: dp,
  })
}

function symbolTint(symbol: string): string {
  let hash = 0
  for (let i = 0; i < symbol.length; i++) hash = (hash * 31 + symbol.charCodeAt(i)) | 0
  return `hsl(${Math.abs(hash) % 360} 55% 45%)`
}

function rowGrid(columns: typeof COLUMNS): string {
  return `18px 1fr ${columns.map((c) => `${c.width}px`).join(' ')} 16px`
}

export function WatchlistPanel({ apiKey, onPick, search, activeSymbol }: Props) {
  const [lists, setLists] = useState<Watchlist[]>([])
  const [activeId, setActiveId] = useState<number | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [searchOpen, setSearchOpen] = useState(false)
  const [dragId, setDragId] = useState<number | null>(null)
  const [overId, setOverId] = useState<number | null>(null)

  // Multi-select state for bulk deletion
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set())
  const lastSelectedIdxRef = useRef<number | null>(null)

  const [nameDialog, setNameDialog] = useState<{
    mode: 'create' | 'rename' | 'copy'
    value: string
  } | null>(null)
  const [confirm, setConfirm] = useState<{ kind: 'delete' | 'clear'; name: string } | null>(null)

  const fileRef = useRef<HTMLInputElement>(null)
  const { isMarketOpen } = useMarketStatus()

  const [display, setDisplay] = useState<Display>(readDisplay)
  useEffect(() => {
    localStorage.setItem(DISPLAY_KEY, JSON.stringify(display))
  }, [display])

  const shownColumns = useMemo(
    () => COLUMNS.filter((c) => display.columns.includes(c.id)),
    [display.columns]
  )

  const minWidth = useMemo(
    () =>
      96 +
      18 +
      16 +
      16 +
      shownColumns.reduce((sum, c) => sum + c.width, 0) +
      (shownColumns.length + 2) * 6,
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

  // Clear selection when switching watchlists
  useEffect(() => {
    setSelectedIds(new Set())
    lastSelectedIdxRef.current = null
  }, [active?.id])

  const loadLists = useCallback(async (): Promise<Watchlist[] | null> => {
    try {
      let loaded = await watchlistApi.list()
      if (loaded.length === 0) {
        try {
          loaded = [await watchlistApi.create(DEFAULT_LIST_NAME)]
        } catch {
          loaded = await watchlistApi.list()
          if (loaded.length === 0) throw new Error('Could not create a watchlist')
        }
      }
      setLoadError(null)
      return loaded
    } catch (error) {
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
      const saved = Number(localStorage.getItem(ACTIVE_LIST_KEY))
      setActiveId(loaded.some((l) => l.id === saved) ? saved : loaded[0].id)
    }
    setLoading(false)
  }

  const items = useMemo(() => active?.items ?? [], [active])

  const symbolKey = items.map((i) => `${i.exchange}:${i.symbol}`).join(',')
  // biome-ignore lint/correctness/useExhaustiveDependencies: symbolKey IS the identity of items
  const priceable = useMemo<PriceableItem[]>(
    () => items.map((i) => ({ symbol: i.symbol, exchange: i.exchange })),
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

  const [resolvedCloses, setResolvedCloses] = useState<Record<string, number>>({})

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
      const known = typeof prevClose === 'number' && prevClose > 0
      next[key] = {
        ltp,
        change: known ? ltp - (prevClose as number) : null,
        changePercent: known ? ((ltp - (prevClose as number)) / (prevClose as number)) * 100 : null,
        volume: snapshot?.volume,
        high: snapshot?.high,
        low: snapshot?.low,
        open: snapshot?.open,
      }
    }
    return next
  }, [priced, multiQuotes, resolvedCloses])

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
          if (alive) setResolvedCloses((prev) => ({ ...prev, [key]: value ?? 0 }))
        }
      )
    }
    return () => {
      alive = false
    }
  }, [priced, multiQuotes, resolvedCloses, apiKey, isMarketOpen])

  const [lastSnapshotAt, setLastSnapshotAt] = useState<number | null>(null)
  // biome-ignore lint/correctness/useExhaustiveDependencies: multiQuotes is the signal
  useEffect(() => {
    if (multiQuotes.size > 0) setLastSnapshotAt(Date.now())
  }, [multiQuotes])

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

  const submitName = async () => {
    if (!nameDialog) return
    const name = nameDialog.value.trim()
    if (!name) return

    try {
      if (nameDialog.mode === 'rename' && active) {
        await watchlistApi.rename(active.id, name)
        await refresh(active.id)
      } else {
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

  const addSymbolsBulk = async (rows: SearchRow[]) => {
    if (!active || rows.length === 0) return
    try {
      const payload = rows.map((r) => ({
        symbol: String(r.symbol),
        exchange: String(r.exchange),
      }))
      await watchlistApi.addItemsBulk(active.id, payload)
      await refresh(active.id)
      showToast.success(`Added ${rows.length} symbol(s)`)
    } catch (error) {
      showToast.error(watchlistError(error, 'Could not add selected instruments'))
    }
  }

  const removeSymbol = async (item: WatchlistItem) => {
    if (!active) return
    setLists((prev) =>
      prev.map((l) =>
        l.id === active.id ? { ...l, items: l.items.filter((i) => i.id !== item.id) } : l
      )
    )
    setSelectedIds((prev) => {
      const next = new Set(prev)
      next.delete(item.id)
      return next
    })
    try {
      await watchlistApi.removeItem(active.id, item.id)
    } catch (error) {
      showToast.error(watchlistError(error, 'Could not remove the instrument'))
      await refresh(active.id).catch(() => {})
    }
  }

  const removeSelectedBulk = async () => {
    if (!active || selectedIds.size === 0) return
    const idsToDelete = Array.from(selectedIds)
    setLists((prev) =>
      prev.map((l) =>
        l.id === active.id ? { ...l, items: l.items.filter((i) => !selectedIds.has(i.id)) } : l
      )
    )
    setSelectedIds(new Set())
    lastSelectedIdxRef.current = null
    try {
      await watchlistApi.removeItemsBulk(active.id, idsToDelete)
      showToast.success(`Removed ${idsToDelete.length} symbol(s)`)
    } catch (error) {
      showToast.error(watchlistError(error, 'Could not remove selected instruments'))
      await refresh(active.id).catch(() => {})
    }
  }

  const toggleItemSelect = (itemId: number, index: number, shiftKey: boolean) => {
    setSelectedIds((prev) => {
      const next = new Set(prev)
      if (shiftKey && lastSelectedIdxRef.current !== null && lastSelectedIdxRef.current < items.length) {
        const start = Math.min(lastSelectedIdxRef.current, index)
        const end = Math.max(lastSelectedIdxRef.current, index)
        for (let i = start; i <= end; i++) {
          if (items[i]) next.add(items[i].id)
        }
      } else {
        if (next.has(itemId)) next.delete(itemId)
        else next.add(itemId)
      }
      return next
    })
    lastSelectedIdxRef.current = index
  }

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

  const nameDialogTitle =
    nameDialog?.mode === 'rename'
      ? 'Rename list'
      : nameDialog?.mode === 'copy'
        ? 'Copy list'
        : 'New list'

  const allSelected = items.length > 0 && selectedIds.size === items.length

  return (
    <PanelShell
      id="oa-panel-watchlist"
      label="Watchlist"
      storageKey="oa-trading-watchlist-width"
      minWidth={minWidth}
    >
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
          title="Add instruments"
          aria-label="Add instruments"
        >
          <Plus className="h-4 w-4" />
        </Button>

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

      {/* Bulk Delete Action Bar */}
      {selectedIds.size > 0 && (
        <div className="flex shrink-0 items-center justify-between border-b bg-destructive/10 px-2 py-1 text-[11px]">
          <span className="font-medium text-foreground">{selectedIds.size} selected</span>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => setSelectedIds(new Set())}
              className="rounded px-1.5 py-0.5 text-muted-foreground hover:bg-accent hover:text-foreground"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={() => void removeSelectedBulk()}
              className="flex items-center gap-1 rounded bg-destructive px-2 py-0.5 font-medium text-destructive-foreground hover:bg-destructive/90"
            >
              <Trash2 className="h-3 w-3" />
              Delete ({selectedIds.size})
            </button>
          </div>
        </div>
      )}

      {/* Column header with Select All checkbox */}
      <div
        className="grid shrink-0 items-center gap-x-1.5 border-b px-2 py-1 text-[10px] font-medium uppercase tracking-wider text-muted-foreground/70"
        style={{ gridTemplateColumns: gridTemplate }}
      >
        <button
          type="button"
          disabled={items.length === 0}
          onClick={() => {
            if (allSelected) setSelectedIds(new Set())
            else setSelectedIds(new Set(items.map((i) => i.id)))
          }}
          title={allSelected ? 'Deselect all' : 'Select all'}
          aria-label={allSelected ? 'Deselect all' : 'Select all'}
          className={cn(
            'flex h-3.5 w-3.5 items-center justify-center rounded border transition-colors',
            allSelected
              ? 'border-primary bg-primary text-primary-foreground'
              : 'border-muted-foreground/40 hover:border-foreground'
          )}
        >
          {allSelected && <Check className="h-2.5 w-2.5 stroke-[3]" />}
        </button>
        <span>Symbol</span>
        {shownColumns.map((column) => (
          <span key={column.id} className="text-right">
            {column.label}
          </span>
        ))}
        <span />
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto">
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
              Add instruments
            </Button>
          </div>
        ) : (
          items.map((item, index) => {
            const key = `${item.exchange}:${item.symbol}`
            const quote = quotes[key]
            const direction =
              quote?.changePercent == null ? 'flat' : quote.changePercent >= 0 ? 'up' : 'down'
            const dropBelow = dragId != null && items.findIndex((i) => i.id === dragId) < index
            const isSelected = selectedIds.has(item.id)
            return (
              <div
                key={item.id}
                draggable
                onDragStart={(e) => {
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
                  activeSymbol === key &&
                    '!bg-accent font-medium shadow-[inset_2px_0_0_0_var(--color-primary)]',
                  isSelected && 'bg-primary/10',
                  dragId === item.id && 'opacity-40',
                  overId === item.id &&
                    dragId !== item.id &&
                    (dropBelow
                      ? 'shadow-[inset_0_-2px_0_0_var(--color-primary)]'
                      : 'shadow-[inset_0_2px_0_0_var(--color-primary)]')
                )}
              >
                <button
                  type="button"
                  onClick={() => onPick({ symbol: item.symbol, exchange: item.exchange })}
                  onKeyDown={(e) => {
                    if (e.key === 'Delete') {
                      e.preventDefault()
                      if (selectedIds.size > 0) void removeSelectedBulk()
                      else void removeSymbol(item)
                    }
                  }}
                  className="absolute inset-0 cursor-pointer rounded-sm focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-inset focus-visible:ring-ring"
                  aria-label={`Chart ${item.symbol} on ${item.exchange}`}
                  aria-current={activeSymbol === key ? true : undefined}
                />

                {/* Row multi-select checkbox */}
                <button
                  type="button"
                  tabIndex={-1}
                  onClick={(e) => {
                    e.stopPropagation()
                    toggleItemSelect(item.id, index, e.shiftKey)
                  }}
                  aria-label={`Select ${item.symbol}`}
                  className={cn(
                    'relative z-10 flex h-3.5 w-3.5 items-center justify-center rounded border transition-opacity',
                    isSelected
                      ? 'border-primary bg-primary text-primary-foreground opacity-100'
                      : selectedIds.size > 0
                        ? 'border-muted-foreground/40 opacity-100 hover:border-foreground'
                        : 'border-muted-foreground/40 opacity-0 group-hover:opacity-100 hover:border-foreground'
                  )}
                >
                  {isSelected && <Check className="h-2.5 w-2.5 stroke-[3]" />}
                </button>

                <GripVertical className="pointer-events-none absolute left-0 top-1/2 h-3 w-3 -translate-y-1/2 text-transparent transition-colors group-hover:text-muted-foreground/50" />

                <span className="pointer-events-none relative flex min-w-0 items-center gap-1.5">
                  {display.logo && (
                    <span
                      className="flex h-4 w-4 shrink-0 items-center justify-center rounded-full text-[9px] font-semibold text-white"
                      style={{ backgroundColor: symbolTint(item.symbol) }}
                      aria-hidden="true"
                    >
                      {item.symbol.charAt(0)}
                    </span>
                  )}
                  <span className="truncate font-medium" title={item.symbol}>
                    {item.symbol}
                  </span>
                  {display.exchange && (
                    <span className="shrink-0 text-[10px] text-muted-foreground">
                      {item.exchange}
                    </span>
                  )}
                </span>

                {shownColumns.map((column) => (
                  <span
                    key={column.id}
                    className={cn(
                      'pointer-events-none relative text-right tabular-nums',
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

      <input
        ref={fileRef}
        type="file"
        accept="application/json,.json"
        className="hidden"
        onChange={(e) => {
          const file = e.target.files?.[0]
          if (file) void importList(file)
          e.target.value = ''
        }}
      />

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
        onPick={(row) => void addSymbol(row)}
        onPickMany={(rows) => void addSymbolsBulk(rows)}
      />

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
