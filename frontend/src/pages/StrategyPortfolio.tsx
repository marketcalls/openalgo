import { ArrowLeft, Briefcase, ChevronDown, FlaskConical, Play, Trash2 } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router'
import { apiClient } from '@/api/client'
import {
  type PortfolioEntry,
  type PortfolioLeg,
  strategyPortfolioApi,
  type Watchlist,
} from '@/api/strategy-portfolio'
import { DIVIDE_RULE, PHONE_SHEET, RULE, SHEET_BUTTON } from '@/components/strategy-builder/tags'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Badge } from '@/components/ui/badge'
import { Button, buttonVariants } from '@/components/ui/button'
import { Spinner } from '@/components/ui/page-loader'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useMarketData } from '@/hooks/useMarketData'
import { isLegClosed } from '@/lib/strategyMath'
import { cn } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'
import { showToast } from '@/utils/toast'

// Map a portfolio entry's `exchange` (which may be NSE_INDEX / BSE_INDEX etc.
// since it's the index underlying's exchange) to the F&O exchange that the
// broker uses to look up option/future instruments.
function optionExchangeFor(exchange: string): string {
  const e = exchange.toUpperCase()
  if (e === 'NFO' || e === 'NSE_INDEX') return 'NFO'
  if (e === 'BFO' || e === 'BSE_INDEX') return 'BFO'
  return e
}

const MONTHS: Record<string, number> = {
  JAN: 0,
  FEB: 1,
  MAR: 2,
  APR: 3,
  MAY: 4,
  JUN: 5,
  JUL: 6,
  AUG: 7,
  SEP: 8,
  OCT: 9,
  NOV: 10,
  DEC: 11,
}

/**
 * Parse a leg expiry in the canonical DDMMMYY format (e.g. "21APR26") to a
 * Date at end-of-day IST. Returns null if the string isn't parseable — in that
 * case we treat the leg as NOT expired so the live-price fetch still runs.
 */
function parseExpiry(expiry: string): Date | null {
  const m = /^(\d{2})([A-Z]{3})(\d{2})$/.exec(expiry.toUpperCase())
  if (!m) return null
  const day = Number(m[1])
  const mon = MONTHS[m[2]]
  if (mon === undefined) return null
  const year = 2000 + Number(m[3])
  // End of expiry day — only skip quotes once the whole day has passed.
  return new Date(year, mon, day, 23, 59, 59)
}

/**
 * A leg is "expired" when today is after its expiry date. Once expired the
 * option/future symbol will not be found in the master contract and any
 * broker quote call returns 404 — so we must NOT request quotes for these.
 */
function isExpired(leg: PortfolioLeg, now: Date): boolean {
  const d = parseExpiry(leg.expiry)
  if (!d) return false
  return now > d
}

/** P&L for a single leg given a current LTP. Open legs MTM, closed legs realised. */
function legPnl(leg: PortfolioLeg, currentLtp: number | undefined): number {
  const sign = leg.side === 'BUY' ? 1 : -1
  const qty = leg.lots * leg.lotSize
  if (isLegClosed(leg)) {
    return sign * (leg.exitPrice - leg.price) * qty
  }
  if (currentLtp === undefined) return 0
  return sign * (currentLtp - leg.price) * qty
}

function formatDate(iso: string | null): string {
  if (!iso) return ''
  try {
    const d = new Date(iso)
    return d.toLocaleString('en-IN', {
      day: '2-digit',
      month: 'short',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    })
  } catch {
    return iso
  }
}

function describeLeg(leg: PortfolioEntry['legs'][number]): string {
  const sign = leg.side === 'BUY' ? '+' : '-'
  const desc =
    leg.segment === 'OPTION' && leg.strike !== undefined && leg.optionType
      ? `${leg.strike}${leg.optionType}`
      : 'FUT'
  return `${sign}${leg.lots}× ${leg.expiry} ${desc}`
}

/**
 * Briefly highlight a cell whenever its numeric value changes (WS tick).
 * Returns 'up' | 'down' | null — the caller maps that to a background tint
 * for ~450ms. Same pattern used in the Strategy Builder's P&L tab.
 */
function useFlashOnChange(value: number | undefined): 'up' | 'down' | null {
  const prev = useRef<number | undefined>(value)
  const [flash, setFlash] = useState<'up' | 'down' | null>(null)

  useEffect(() => {
    if (value === undefined || prev.current === undefined) {
      prev.current = value
      return
    }
    if (value !== prev.current) {
      setFlash(value > prev.current ? 'up' : 'down')
      prev.current = value
      const t = setTimeout(() => setFlash(null), 450)
      return () => clearTimeout(t)
    }
  }, [value])

  return flash
}

function PriceCell({ value }: { value: number | undefined }) {
  const flash = useFlashOnChange(value)
  if (value === undefined) {
    return <span className="text-text-3">--</span>
  }
  // A tick cue, not money: the flash is a raised ground, never green or red.
  return (
    <span
      className={cn(
        'inline-block rounded-sm px-1 font-mono tabular-nums transition-colors duration-300',
        flash && 'bg-raised'
      )}
    >
      ₹{value.toFixed(2)}
    </span>
  )
}

function PnlCell({
  value,
  showDash,
}: {
  value: number
  /** True when the P&L is unknown (no price + no exit) — shows dash. */
  showDash?: boolean
}) {
  const flash = useFlashOnChange(showDash ? undefined : value)
  if (showDash) return <span className="text-text-3">--</span>
  return (
    <span
      className={cn(
        'inline-block rounded-sm px-1 font-mono tabular-nums transition-colors duration-300',
        value > 0 && 'text-profit',
        value < 0 && 'text-loss',
        flash && 'bg-raised'
      )}
    >
      {`${value >= 0 ? '+' : '-'}₹${Math.abs(value).toLocaleString('en-IN', { maximumFractionDigits: 0 })}`}
    </span>
  )
}

/**
 * The status pill draws no ground, so its pill radius only clips the word's
 * last letter (the "l" of "partial"); square corners show the word whole.
 */
const STATUS_UNCLIPPED = 'rounded-none'

/** A leg's status: Open, Closed, or Expired once its contract has lapsed. */
function LegStatus({ isClosed, legExpired }: { isClosed: boolean; legExpired: boolean }) {
  return (
    <Badge
      variant={isClosed ? 'status-done' : legExpired ? 'status-off' : 'status-working'}
      title={legExpired ? 'Contract has expired: live quote unavailable' : undefined}
      className={STATUS_UNCLIPPED}
    >
      {isClosed ? 'Closed' : legExpired ? 'Expired' : 'Open'}
    </Badge>
  )
}

interface LegRowProps {
  leg: PortfolioLeg
  currentLtp: number | undefined
}

/** One leg below 768: symbol, side and P&L; then Qty and Entry; then Current, Exit and status. */
function LegListItem({ leg, currentLtp }: LegRowProps) {
  const isClosed = isLegClosed(leg)
  const legExpired = !isClosed && isExpired(leg, new Date())
  const qty = leg.lots * leg.lotSize
  const pnl = legPnl(leg, currentLtp)
  return (
    <li className="flex flex-col gap-1 py-2 pr-4 pl-11 text-xs text-text-3">
      <div className="flex items-start justify-between gap-3">
        <span className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
          <span
            className={cn(
              'min-w-0 font-mono text-sm text-foreground [overflow-wrap:anywhere]',
              isClosed && 'text-text-3 line-through'
            )}
          >
            {leg.symbol || describeLeg(leg)}
          </span>
          <Badge variant={leg.side === 'BUY' ? 'buy' : 'sell'} className="font-mono">
            {leg.side}
          </Badge>
        </span>
        <span className="shrink-0 text-sm">
          <PnlCell value={pnl} showDash={pnl === 0 && !isClosed && currentLtp === undefined} />
        </span>
      </div>
      <div className="flex flex-wrap gap-x-4">
        <span>
          Qty <span className="font-mono text-foreground tabular-nums">{qty}</span>{' '}
          <span className="font-mono text-[11px]">
            ({leg.lots}×{leg.lotSize})
          </span>
        </span>
        <span>
          Entry{' '}
          <span className="font-mono text-foreground tabular-nums">₹{leg.price.toFixed(2)}</span>
        </span>
      </div>
      <div className="flex items-center justify-between gap-3">
        <span className="flex flex-wrap gap-x-4">
          <span>
            Current{' '}
            {isClosed ? (
              <span className="font-mono">--</span>
            ) : (
              <span className="text-foreground">
                <PriceCell value={currentLtp} />
              </span>
            )}
          </span>
          <span>
            Exit{' '}
            <span className={cn('font-mono tabular-nums', isClosed && 'text-foreground')}>
              {isClosed ? `₹${(leg.exitPrice ?? 0).toFixed(2)}` : '--'}
            </span>
          </span>
        </span>
        <LegStatus isClosed={isClosed} legExpired={legExpired} />
      </div>
    </li>
  )
}

/** One leg from 768: the expanded table's row, expiry inline after the symbol. */
function LegTableRow({ leg, currentLtp }: LegRowProps) {
  const isClosed = isLegClosed(leg)
  const legExpired = !isClosed && isExpired(leg, new Date())
  const qty = leg.lots * leg.lotSize
  const pnl = legPnl(leg, currentLtp)
  return (
    <tr>
      <td className="py-2 pr-3 pl-4 md:pl-6">
        <div className="flex flex-wrap items-baseline gap-x-1.5">
          <span
            className={cn(
              'min-w-0 font-mono text-sm [overflow-wrap:anywhere]',
              isClosed && 'text-text-3 line-through'
            )}
          >
            {leg.symbol || describeLeg(leg)}
          </span>
          <span className="font-mono text-[11px] leading-4 text-text-3">{leg.expiry}</span>
        </div>
      </td>
      <td className="px-3 py-2">
        <Badge variant={leg.side === 'BUY' ? 'buy' : 'sell'} className="font-mono">
          {leg.side}
        </Badge>
      </td>
      <td className="px-3 py-2 text-right font-mono tabular-nums">
        {qty}
        <span className="ml-1 text-[11px] text-text-3">
          ({leg.lots}×{leg.lotSize})
        </span>
      </td>
      <td className="px-3 py-2 text-right font-mono tabular-nums">₹{leg.price.toFixed(2)}</td>
      <td className="px-3 py-2 text-right">
        {isClosed ? <span className="text-text-3">--</span> : <PriceCell value={currentLtp} />}
      </td>
      <td className={cn('px-3 py-2 text-right font-mono tabular-nums', !isClosed && 'text-text-3')}>
        {isClosed ? `₹${(leg.exitPrice ?? 0).toFixed(2)}` : '--'}
      </td>
      <td className="px-3 py-2 text-right">
        <PnlCell value={pnl} showDash={pnl === 0 && !isClosed && currentLtp === undefined} />
      </td>
      <td className="py-2 pr-4 pl-3 md:pr-6">
        <LegStatus isClosed={isClosed} legExpired={legExpired} />
      </td>
    </tr>
  )
}

/** The feed tag: an outline pill with a dot, as on the books. */
const FEED_TAG =
  'inline-flex items-center gap-1.5 rounded-full border border-line px-2 text-xs leading-5 text-text-2'

const MICRO_LABEL = 'text-[11px] leading-4 font-medium tracking-[0.06em] text-text-3 uppercase'

const CODE_TAG =
  'inline-flex shrink-0 items-center rounded-sm bg-raised px-1 font-mono text-[11px] leading-4 text-text-2'

const TH =
  'h-8 px-3 text-[11px] leading-4 font-medium tracking-[0.06em] whitespace-nowrap text-text-3 uppercase'

/**
 * One strategy row, under column headings from 1024.
 * - Below 1024: the name and its tags beside the P&L, the status under the
 *   P&L, then View and Delete.
 * - 1024 to 1279: one line of Strategy, Status, P&L and the actions, with the
 *   Updated and legs text as a line under the name.
 * - 1280 up: Updated and Legs take columns of their own.
 * Fixed column widths keep the headings over their figures in every row.
 */
const ROW_GRID =
  'grid grid-cols-[16px_minmax(0,1fr)_auto] items-center gap-x-3 gap-y-1 px-4 md:px-6 lg:grid-cols-[16px_minmax(0,1fr)_104px_112px_120px] lg:gap-y-0 xl:grid-cols-[16px_minmax(0,1fr)_176px_200px_104px_112px_120px]'

/** Expanded leg table column widths: narrower to 1279, the board's widths from 1280. */
const LEG_COL = {
  side: 'w-[88px] xl:w-24',
  qty: 'w-24 xl:w-28',
  entry: 'w-24 xl:w-28',
  current: 'w-[104px] xl:w-30',
  exit: 'w-24 xl:w-28',
  pnl: 'w-24 xl:w-28',
  status: 'w-[88px] xl:w-24',
} as const

function legCount(entry: PortfolioEntry): { long: number; short: number } {
  let long = 0
  let short = 0
  for (const leg of entry.legs) {
    if (leg.side === 'BUY') long++
    else short++
  }
  return { long, short }
}

export default function StrategyPortfolio() {
  const navigate = useNavigate()
  const { apiKey } = useAuthStore()
  const [tab, setTab] = useState<Watchlist>('mytrades')
  const [myTrades, setMyTrades] = useState<PortfolioEntry[]>([])
  const [simulation, setSimulation] = useState<PortfolioEntry[]>([])
  const [isLoading, setIsLoading] = useState(false)
  // Entries are collapsed by default — only ids in this set are expanded.
  // Keyed by entry id for both watchlists; ids are unique across the table.
  const [expandedIds, setExpandedIds] = useState<Set<number>>(new Set())
  // REST-seeded LTP snapshot — populated once on load so the page doesn't
  // show "—" while waiting for the first WebSocket tick. Overridden by
  // WS ticks the moment they arrive.
  const [seedPrices, setSeedPrices] = useState<Record<string, number>>({})
  // Delete confirmation dialog state. null = closed.
  const [pendingDelete, setPendingDelete] = useState<PortfolioEntry | null>(null)
  const [isDeleting, setIsDeleting] = useState(false)

  const load = useCallback(async () => {
    setIsLoading(true)
    try {
      const [mt, sim] = await Promise.all([
        strategyPortfolioApi.list('mytrades').catch(() => []),
        strategyPortfolioApi.list('simulation').catch(() => []),
      ])
      setMyTrades(mt)
      setSimulation(sim)
    } finally {
      setIsLoading(false)
    }
  }, [])

  useEffect(() => {
    load()
  }, [load])

  // Build the unique (symbol, exchange) subscription list across both
  // watchlists. Closed and expired legs are excluded: closed legs have
  // realised P&L locked in (no streaming needed), and expired contracts
  // are no longer in the master contract (broker returns 404).
  //
  // Dedupe key = "exchange:symbol". MarketDataManager ref-counts at the
  // manager level too, so rapid add/delete of entries doesn't thrash the
  // underlying WebSocket.
  const symbolsToStream = useMemo(() => {
    const now = new Date()
    const seen = new Set<string>()
    const out: Array<{ symbol: string; exchange: string }> = []
    for (const entry of [...myTrades, ...simulation]) {
      const ex = optionExchangeFor(entry.exchange)
      for (const leg of entry.legs) {
        if (!leg.symbol) continue
        if (isLegClosed(leg)) continue
        if (isExpired(leg, now)) continue
        const key = `${ex}:${leg.symbol}`
        if (seen.has(key)) continue
        seen.add(key)
        out.push({ symbol: leg.symbol, exchange: ex })
      }
    }
    return out
  }, [myTrades, simulation])

  // Real-time LTP streaming for every open leg across the portfolio.
  // useMarketData diffs the symbols array on every render (via a stable
  // sorted key) so adding/deleting entries or closing legs automatically
  // subscribes/unsubscribes the affected symbols.
  const {
    data: marketData,
    isConnected: wsConnected,
    isPaused: wsPaused,
    isFallbackMode: wsFallback,
  } = useMarketData({
    symbols: symbolsToStream,
    mode: 'LTP',
    enabled: symbolsToStream.length > 0,
  })

  // REST seed — one /multiquotes call to paint an initial snapshot of
  // current prices while the WebSocket is still handshaking or waiting
  // for its first tick. WS values take precedence once they arrive.
  useEffect(() => {
    if (!apiKey || symbolsToStream.length === 0) {
      setSeedPrices({})
      return
    }
    let cancelled = false
    ;(async () => {
      try {
        const res = await apiClient.post<{
          status: string
          results?: Array<{ symbol: string; data?: { ltp?: number } }>
        }>(
          '/multiquotes',
          { apikey: apiKey, symbols: symbolsToStream },
          { validateStatus: () => true }
        )
        if (cancelled) return
        if (res.data.status === 'success' && res.data.results) {
          const map: Record<string, number> = {}
          for (const r of res.data.results) {
            if (r.data?.ltp !== undefined && r.data.ltp > 0) {
              map[r.symbol] = r.data.ltp
            }
          }
          setSeedPrices(map)
        }
      } catch {
        /* non-fatal — rows fall back to "—" until the WS tick arrives */
      }
    })()
    return () => {
      cancelled = true
    }
  }, [apiKey, symbolsToStream])

  // Merged price map: WebSocket LTP takes priority; falls back to the
  // REST seed for the ~200–500ms before the first tick lands.
  const pricesBySymbol = useMemo(() => {
    const m: Record<string, number> = { ...seedPrices }
    for (const entry of [...myTrades, ...simulation]) {
      const ex = optionExchangeFor(entry.exchange)
      for (const leg of entry.legs) {
        if (!leg.symbol) continue
        const ws = marketData.get(`${ex}:${leg.symbol}`)
        if (ws?.data?.ltp !== undefined && ws.data.ltp > 0) {
          m[leg.symbol] = ws.data.ltp
        }
      }
    }
    return m
  }, [marketData, seedPrices, myTrades, simulation])

  const streamingState: 'streaming' | 'paused' | 'fallback' | 'connecting' | 'idle' =
    symbolsToStream.length === 0
      ? 'idle'
      : wsConnected
        ? 'streaming'
        : wsPaused
          ? 'paused'
          : wsFallback
            ? 'fallback'
            : 'connecting'

  /**
   * Current P&L + open/closed status for a strategy.
   * Status:
   *  - 'open'   = every leg open
   *  - 'partial'= at least one leg closed but others open → still green
   *  - 'closed' = every leg closed → red
   */
  const getEntryMetrics = useMemo(() => {
    return (entry: PortfolioEntry) => {
      let pnl = 0
      let closedCount = 0
      for (const leg of entry.legs) {
        pnl += legPnl(leg, pricesBySymbol[leg.symbol])
        if (isLegClosed(leg)) closedCount++
      }
      const status: 'open' | 'partial' | 'closed' =
        entry.legs.length === 0
          ? 'open'
          : closedCount === entry.legs.length
            ? 'closed'
            : closedCount > 0
              ? 'partial'
              : 'open'
      return { pnl, status }
    }
  }, [pricesBySymbol])

  const confirmDelete = async () => {
    if (!pendingDelete) return
    setIsDeleting(true)
    try {
      await strategyPortfolioApi.remove(pendingDelete.id)
      showToast.success('Deleted')
      setPendingDelete(null)
      load()
    } catch (err) {
      showToast.error(err instanceof Error ? err.message : 'Delete failed')
    } finally {
      setIsDeleting(false)
    }
  }

  const openInBuilder = (entry: PortfolioEntry) => {
    navigate(`/strategybuilder?load=${entry.id}`)
  }

  const toggleRow = useCallback((id: number) => {
    setExpandedIds((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }, [])

  const expandAll = useCallback((items: PortfolioEntry[]) => {
    setExpandedIds((prev) => {
      const next = new Set(prev)
      for (const e of items) next.add(e.id)
      return next
    })
  }, [])

  const collapseAll = useCallback((items: PortfolioEntry[]) => {
    setExpandedIds((prev) => {
      const next = new Set(prev)
      for (const e of items) next.delete(e.id)
      return next
    })
  }, [])

  const tabConfig: Record<
    Watchlist,
    { label: string; icon: typeof Briefcase; items: PortfolioEntry[] }
  > = {
    mytrades: {
      label: 'MyTrades',
      icon: Briefcase,
      items: myTrades,
    },
    simulation: {
      label: 'Simulation',
      icon: FlaskConical,
      items: simulation,
    },
  }

  return (
    <div data-page-flush className="flex min-w-0 max-w-full flex-col">
      {/* The top bar carries the page name; the heading stays for assistive tech. */}
      <h1 className="sr-only">Strategy Portfolio</h1>

      <div className="flex min-h-12 flex-wrap items-center gap-x-3 gap-y-1 border-b border-line px-2 py-1.5 [--tw-border-style:var(--rule-style)] md:px-4">
        <Button
          variant="ghost"
          size="sm"
          onClick={() => navigate('/strategybuilder')}
          className="max-md:h-11"
        >
          <ArrowLeft />
          Back
        </Button>
        <p className="min-w-0 flex-1 text-sm text-text-2">
          Saved strategies across your two watchlists.
        </p>
        {streamingState === 'streaming' && (
          <span className={FEED_TAG}>
            <span aria-hidden="true" className="size-1.5 rounded-full bg-profit" />
            Live
          </span>
        )}
        {streamingState === 'paused' && (
          <span className={FEED_TAG}>
            <span aria-hidden="true" className="size-1.5 rounded-full bg-warning" />
            Paused
          </span>
        )}
        {streamingState === 'fallback' && (
          <span className={FEED_TAG}>
            <span aria-hidden="true" className="size-1.5 rounded-full bg-text-3" />
            Polling
          </span>
        )}
        {streamingState === 'connecting' && (
          <span className={FEED_TAG}>
            <span aria-hidden="true" className="size-1.5 animate-pulse rounded-full bg-text-3" />
            Connecting
          </span>
        )}
      </div>

      <Tabs value={tab} onValueChange={(v) => setTab(v as Watchlist)} className="gap-0">
        <TabsList className="w-full justify-start px-2 md:px-4">
          {(Object.keys(tabConfig) as Watchlist[]).map((key) => {
            const cfg = tabConfig[key]
            return (
              <TabsTrigger key={key} value={key} className="flex-none gap-2 max-md:h-11">
                {cfg.label}
                <Badge variant="count">{cfg.items.length}</Badge>
              </TabsTrigger>
            )
          })}
        </TabsList>

        {(Object.keys(tabConfig) as Watchlist[]).map((key) => {
          const cfg = tabConfig[key]
          return (
            <TabsContent key={key} value={key} className="min-w-0">
              {isLoading ? (
                <div className="flex h-40 items-center justify-center gap-2 text-sm text-text-2">
                  <Spinner />
                  Loading…
                </div>
              ) : cfg.items.length === 0 ? (
                <div className="flex flex-col items-center justify-center px-6 py-12 text-center">
                  <cfg.icon className="size-6 text-text-3" />
                  <p className="pt-3 text-sm leading-5 font-medium text-foreground">
                    No strategies in {cfg.label} yet.
                  </p>
                  <div className="flex pt-4">
                    <Button
                      variant="outline"
                      className="max-md:h-11"
                      onClick={() => navigate('/strategybuilder')}
                    >
                      Open Strategy Builder
                    </Button>
                  </div>
                </div>
              ) : (
                <div className="min-w-0">
                  <div className="flex flex-wrap items-end justify-between gap-x-6 gap-y-2 border-b border-line px-4 py-3 [--tw-border-style:var(--rule-style)] md:px-6">
                    {(() => {
                      // Cumulative P&L across every strategy in this watchlist.
                      let cum = 0
                      for (const e of cfg.items) cum += getEntryMetrics(e).pnl
                      const tone = cum > 0 ? 'text-profit' : cum < 0 ? 'text-loss' : 'text-text-2'
                      const sign = cum > 0 ? '+' : cum < 0 ? '-' : ''
                      return (
                        <div className="flex min-w-0 flex-col gap-1">
                          <span className={MICRO_LABEL}>Cumulative P&amp;L · {cfg.label}</span>
                          <span
                            className={cn(
                              'font-mono text-2xl leading-8 font-medium tabular-nums',
                              tone
                            )}
                          >
                            {sign}₹
                            {Math.abs(cum).toLocaleString('en-IN', { maximumFractionDigits: 0 })}
                          </span>
                        </div>
                      )
                    })()}
                    <div className="flex items-center gap-1">
                      <span className="pr-2 text-sm text-text-2">
                        {cfg.items.length} strateg{cfg.items.length === 1 ? 'y' : 'ies'}
                      </span>
                      <Button
                        variant="ghost"
                        size="sm"
                        className="max-md:h-11"
                        onClick={() => expandAll(cfg.items)}
                      >
                        Expand All
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        className="max-md:h-11"
                        onClick={() => collapseAll(cfg.items)}
                      >
                        Collapse All
                      </Button>
                    </div>
                  </div>

                  <div
                    aria-hidden="true"
                    className={cn(ROW_GRID, 'hidden h-8 border-b lg:grid', RULE)}
                  >
                    <span />
                    <span className={MICRO_LABEL}>Strategy</span>
                    <span className={cn(MICRO_LABEL, 'hidden xl:block')}>Updated</span>
                    <span className={cn(MICRO_LABEL, 'hidden xl:block')}>Legs</span>
                    <span className={MICRO_LABEL}>Status</span>
                    <span className={cn(MICRO_LABEL, 'text-right')}>P&amp;L</span>
                    <span />
                  </div>

                  <ul>
                    {cfg.items.map((entry) => {
                      const counts = legCount(entry)
                      const expanded = expandedIds.has(entry.id)
                      const { pnl, status } = getEntryMetrics(entry)
                      const pnlKnown = Object.keys(pricesBySymbol).length > 0 || status === 'closed'
                      const legsLine = `${entry.legs.length} leg${entry.legs.length === 1 ? '' : 's'}${counts.long > 0 ? ` · ${counts.long} long` : ''}${counts.short > 0 ? ` · ${counts.short} short` : ''}`
                      return (
                        <li
                          key={entry.id}
                          className="border-b border-line [--tw-border-style:var(--rule-style)]"
                        >
                          {/* Clickable summary row — plain div so the inner action
                              buttons (Open, Delete) remain real <button>s. Accessibility
                              handled via role/tabIndex/onKeyDown. */}
                          {/* biome-ignore lint/a11y/useSemanticElements: row contains nested <button> actions (View, Delete), so it cannot itself be a <button>. Accessibility is provided via role/tabIndex/onKeyDown. */}
                          <div
                            role="button"
                            tabIndex={0}
                            onClick={() => toggleRow(entry.id)}
                            onKeyDown={(e) => {
                              if (e.key === 'Enter' || e.key === ' ') {
                                e.preventDefault()
                                toggleRow(entry.id)
                              }
                            }}
                            aria-expanded={expanded}
                            className={cn(
                              ROW_GRID,
                              'cursor-pointer py-3 text-left outline-none hover:bg-raised/60 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring lg:min-h-13 lg:py-1.5 xl:min-h-12 xl:py-2'
                            )}
                          >
                            <ChevronDown
                              className={cn(
                                'col-start-1 row-start-1 size-4 shrink-0 text-text-3 transition-transform max-lg:row-span-2',
                                expanded && 'rotate-180'
                              )}
                            />
                            <div className="col-start-2 row-start-1 flex min-w-0 flex-col gap-0.5 max-lg:row-span-2">
                              {/* The name is never cut short: it wraps, and on a phone
                                  it has the line to itself with the tags under it. */}
                              <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
                                <span className="min-w-0 text-sm leading-5 font-medium text-foreground [overflow-wrap:anywhere] max-md:basis-full">
                                  {entry.name}
                                </span>
                                <span className={CODE_TAG}>{entry.underlying}</span>
                                <span className="font-mono text-xs text-text-3">
                                  {entry.exchange}
                                </span>
                              </div>
                              <p className="text-xs leading-4 text-text-3 xl:hidden">
                                Updated {formatDate(entry.updated_at)} · {legsLine}
                              </p>
                            </div>
                            <span className="hidden text-sm text-text-2 xl:col-start-3 xl:row-start-1 xl:block">
                              {/* The column heading is hidden from assistive technology. */}
                              <span className="sr-only">Updated </span>
                              {formatDate(entry.updated_at)}
                            </span>
                            <span className="hidden text-sm text-text-2 xl:col-start-4 xl:row-start-1 xl:block">
                              {legsLine}
                            </span>

                            {/* Status pill + Current P&L — visible even when collapsed. */}
                            <Badge
                              variant={
                                status === 'open'
                                  ? 'status-working'
                                  : status === 'partial'
                                    ? 'status-unknown'
                                    : 'status-done'
                              }
                              title={
                                status === 'open'
                                  ? 'All legs open'
                                  : status === 'partial'
                                    ? 'Partially closed: some legs still open'
                                    : 'All legs closed'
                              }
                              className={cn(
                                STATUS_UNCLIPPED,
                                'col-start-3 row-start-2 justify-self-end lg:col-start-3 lg:row-start-1 lg:justify-self-start xl:col-start-5'
                              )}
                            >
                              {status}
                            </Badge>
                            <span
                              className={cn(
                                'col-start-3 row-start-1 text-right font-mono text-sm font-medium tabular-nums lg:col-start-4 xl:col-start-6',
                                pnl > 0 && 'text-profit',
                                pnl < 0 && 'text-loss',
                                pnl === 0 && 'text-text-2'
                              )}
                            >
                              {pnlKnown
                                ? `${pnl >= 0 ? '+' : '-'}₹${Math.abs(pnl).toLocaleString('en-IN', {
                                    maximumFractionDigits: 0,
                                  })}`
                                : '--'}
                            </span>

                            <div className="col-span-2 col-start-2 row-start-3 flex items-center justify-end gap-1 lg:col-span-1 lg:col-start-5 lg:row-start-1 xl:col-start-7">
                              <Button
                                variant="secondary"
                                size="sm"
                                className="max-md:h-11"
                                onClick={(e) => {
                                  e.stopPropagation()
                                  openInBuilder(entry)
                                }}
                              >
                                <Play />
                                View
                              </Button>
                              <Button
                                size="icon-sm"
                                variant="ghost"
                                className="text-loss hover:text-loss max-md:size-11"
                                aria-label="Delete"
                                onClick={(e) => {
                                  e.stopPropagation()
                                  setPendingDelete(entry)
                                }}
                              >
                                <Trash2 />
                              </Button>
                            </div>
                          </div>

                          {expanded && (
                            <div className={cn('border-t bg-canvas', RULE)}>
                              {/* Phone: each leg is three short lines, so nothing scrolls sideways. */}
                              <ul className={cn('divide-y md:hidden', DIVIDE_RULE)}>
                                {entry.legs.map((leg, i) => (
                                  // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- a saved strategy's legs are shown in saved order, never reordered or filtered, and the rows hold no state; legs saved before ids existed have none, so the leg's place is its identity
                                  <LegListItem
                                    key={i}
                                    leg={leg}
                                    currentLtp={pricesBySymbol[leg.symbol]}
                                  />
                                ))}
                              </ul>

                              <div className="overflow-x-auto max-md:hidden">
                                <table className="w-full min-w-[944px] table-fixed text-sm xl:min-w-[1040px]">
                                  <thead>
                                    <tr className={cn('border-b', RULE)}>
                                      <th className={cn(TH, 'pl-4 text-left md:pl-6')}>Ticker</th>
                                      <th className={cn(TH, LEG_COL.side, 'text-left')}>
                                        Trade Type
                                      </th>
                                      <th className={cn(TH, LEG_COL.qty, 'text-right')}>Qty</th>
                                      <th className={cn(TH, LEG_COL.entry, 'text-right')}>
                                        Entry Price
                                      </th>
                                      <th className={cn(TH, LEG_COL.current, 'text-right')}>
                                        Current Price
                                      </th>
                                      <th className={cn(TH, LEG_COL.exit, 'text-right')}>
                                        Exit Price
                                      </th>
                                      <th className={cn(TH, LEG_COL.pnl, 'text-right')}>P&amp;L</th>
                                      <th
                                        className={cn(TH, LEG_COL.status, 'pr-4 text-left md:pr-6')}
                                      >
                                        Status
                                      </th>
                                    </tr>
                                  </thead>
                                  <tbody className={cn('divide-y', DIVIDE_RULE)}>
                                    {entry.legs.map((leg, i) => (
                                      // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- a saved strategy's legs are shown in saved order, never reordered or filtered, and the rows hold no state; legs saved before ids existed have none, so the leg's place is its identity
                                      <LegTableRow
                                        key={i}
                                        leg={leg}
                                        currentLtp={pricesBySymbol[leg.symbol]}
                                      />
                                    ))}
                                  </tbody>
                                </table>
                              </div>
                            </div>
                          )}
                        </li>
                      )
                    })}
                  </ul>
                </div>
              )}
            </TabsContent>
          )
        })}
      </Tabs>

      <AlertDialog
        open={pendingDelete !== null}
        onOpenChange={(open) => {
          if (!open && !isDeleting) setPendingDelete(null)
        }}
      >
        <AlertDialogContent className={PHONE_SHEET}>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete strategy?</AlertDialogTitle>
            <AlertDialogDescription>
              This will permanently remove{' '}
              <span className="font-semibold text-foreground">{pendingDelete?.name}</span> from your
              portfolio. This action cannot be undone.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className={SHEET_BUTTON} disabled={isDeleting}>
              Cancel
            </AlertDialogCancel>
            <AlertDialogAction
              onClick={(e) => {
                e.preventDefault()
                confirmDelete()
              }}
              disabled={isDeleting}
              className={cn(buttonVariants({ variant: 'destructive' }), SHEET_BUTTON)}
            >
              {isDeleting ? 'Deleting…' : 'Delete'}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}
