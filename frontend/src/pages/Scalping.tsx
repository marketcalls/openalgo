import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useInsertionEffect, useMemo, useRef, useState } from 'react'
import { scalpingApi } from '@/api/scalping'
import { type QuotesData, tradingApi } from '@/api/trading'
import { signTone } from '@/components/books-a/bookStyles'
import { LegQuote } from '@/components/scalping/LegQuote'
import { ScalpBooks } from '@/components/scalping/ScalpBooks'
import { ScalpCharts } from '@/components/scalping/ScalpCharts'
import {
  EquitySearch,
  PresetField,
  StrikeSelect,
  UnderlyingSearch,
} from '@/components/scalping/ScalpFields'
import {
  FeedBanner,
  FeedPill,
  type FeedTone,
  Field,
  KeysHint,
} from '@/components/scalping/ScalpParts'
import { SetSLDialog } from '@/components/scalping/SetSLDialog'
import { CONTROL_H, DIVIDER, MICRO, RULE, TRIGGER_H } from '@/components/scalping/scalpLook'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { useMarketData } from '@/hooks/useMarketData'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { useOrderEventRefresh } from '@/hooks/useOrderEventRefresh'
import { findLegSL, type SLState, useTrailingSL } from '@/hooks/useTrailingSL'
import { PHONE_QUERY, XL_UP_QUERY } from '@/lib/breakpoints'
import {
  extractSlicedErrorReply,
  formatSlicedOrderOutcome,
  planOrderSlices,
} from '@/lib/orderSlicing'
import { priceDecimals } from '@/lib/scalpingPrice'
import { buildPositionRows } from '@/lib/scalpingRows'
import { mergeTick, type TickView } from '@/lib/scalpingTick'
import { cn } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'
import { useThemeStore } from '@/stores/themeStore'
import type {
  OptionChainRow,
  OptionType,
  ScalpingAction,
  ScalpingPositionRow,
  ScalpingProduct,
  SearchInstrument,
  Segment,
  SelectedLeg,
} from '@/types/scalping'
import { showToast } from '@/utils/toast'

// Strikes either side of ATM in the Call and Put strike lists. 50 is the most
// the server returns; the list carries no quotes, so its length costs nothing.
const DEFAULT_STRIKE_COUNT = 50
const ORDER_COOLDOWN_MS = 120 // min gap between two order fires (anti double-fire)
const ARMED_STORAGE_KEY = 'scalping.armed'
// Live charts are OFF by default (opt-in). Three live candlestick charts each
// open their own market-data subscription and poll broker history, so keeping
// them off unless wanted spares CPU/network. The choice persists across reloads.
const CHARTS_STORAGE_KEY = 'scalping.showCharts'
const CHART_TF_STORAGE_KEY = 'scalping.chartTf'
const CHART_TIMEFRAMES = ['1m', '5m', '15m'] as const

// NSE/BSE = equity; NFO/BFO/MCX/CDS = derivatives (options + futures).
type ScalpingExchange = 'NSE' | 'BSE' | 'NFO' | 'BFO' | 'MCX' | 'CDS'
const EXCHANGES: ScalpingExchange[] = ['NSE', 'BSE', 'NFO', 'BFO', 'MCX', 'CDS']

// Default underlying per F&O exchange (user can change via search).
const DEFAULT_UNDERLYING: Record<string, string> = {
  NFO: 'NIFTY',
  BFO: 'SENSEX',
  MCX: 'CRUDEOIL',
  CDS: 'USDINR',
}

const isEquityExchange = (e: ScalpingExchange) => e === 'NSE' || e === 'BSE'

// Keep the Order/Trade books to TODAY only. Broker/sandbox books are already
// session-scoped server-side; this is a belt-and-suspenders guard so a stale or
// multi-day book can never show prior-day rows. Timestamps come through as
// "YYYY-MM-DD HH:MM:SS" (IST); unknown/unparseable formats are kept (not hidden).
const isTodayTs = (ts?: string): boolean => {
  if (!ts) return true
  const todayKey = new Date().toLocaleDateString('en-CA') // local YYYY-MM-DD
  if (/^\d{4}-\d{2}-\d{2}/.test(ts)) return ts.slice(0, 10) === todayKey
  const d = new Date(ts)
  if (Number.isNaN(d.getTime())) return true
  return d.toLocaleDateString('en-CA') === todayKey
}

// Order/position events that should refresh the books (event-driven, no polling).
const BOOK_EVENTS = [
  'order_event',
  'analyzer_update',
  'close_position_event',
  'cancel_order_event',
  'modify_order_event',
] as const

// A WebSocket tick considered stale after this -> fall back to MultiQuotes.
const TICK_STALE_MS = 5000

// Collapse rapid book-refresh triggers (multi-leg entries, and the SocketIO order events
// for several legs arriving together) into at most one refetch per window, so we don't
// hammer the broker's order/trade/position endpoints.
const REFRESH_THROTTLE_MS = 400

// The feed badge's variants, as the pill's dot tones.
const FEED_TONE: Record<'default' | 'secondary' | 'destructive', FeedTone> = {
  default: 'status-done',
  secondary: 'status-working',
  destructive: 'status-failed',
}

// Order buttons are 48 on a phone's dock, 44 on a tablet and 36 on a desktop.
// While One-Click is off they sit on soft grounds; on, they are full fills.
const ORDER_BUTTON = 'h-12 min-w-0 flex-1 text-base md:h-11 md:text-sm xl:h-9'
const BUY_OFF = 'border-buy/45 bg-buy-soft text-buy hover:bg-buy-soft/80 active:bg-buy-soft/70'
const SELL_OFF =
  'border-sell/45 bg-sell-soft text-sell hover:bg-sell-soft/80 active:bg-sell-soft/70'
// Close All and Cancel All are always on screen. On a phone, and side by side
// from 1280 up (where an open rail can leave each one about 150 wide), a label
// that does not fit wraps rather than clips; two 16-high lines still fit in 36.
const FLATTEN =
  'h-11 min-w-0 flex-1 text-center text-sm max-md:h-auto max-md:min-h-11 max-md:px-2 max-md:leading-4 max-md:whitespace-normal md:w-full md:flex-none xl:h-auto xl:min-h-9 xl:w-auto xl:flex-1 xl:leading-4 xl:whitespace-normal'
const SL_BUTTON = {
  title: 'shrink-0',
  deck: 'h-9 w-full',
  phone: 'h-11 w-full',
} as const
const STEP = 'size-11 shrink-0 text-base md:size-9 xl:size-7 xl:text-sm'
const SETTINGS_DIVIDER = cn(DIVIDER, 'mb-[9px] self-end xl:mb-0 xl:self-center')
// The phone's order dock and the bottom bar cover about 270 at the foot of the
// screen, so a control that takes focus scrolls clear of them. The dock's own
// buttons are always in view and keep no margin, or focusing one would scroll
// the page.
const DOCK_CLEARANCE =
  'max-md:[&_:is(a,button,input,select,textarea,[tabindex]):not([data-order-dock]_*)]:scroll-mb-[calc(17.5rem+env(safe-area-inset-bottom))]'

// Which leg/product the Set-SL dialog is editing.
interface SLTarget {
  symbol: string
  exchange: string
  product: ScalpingProduct
  optionType: OptionType
}

// Read the persisted One-Click arm state (captured across reloads).
function loadArmed(): boolean {
  try {
    return localStorage.getItem(ARMED_STORAGE_KEY) === '1'
  } catch {
    return false
  }
}

// Read the persisted charts on/off preference. Defaults to OFF (charts are
// opt-in) — a missing key reads as off.
function loadShowCharts(): boolean {
  try {
    return localStorage.getItem(CHARTS_STORAGE_KEY) === '1'
  } catch {
    return false
  }
}

// Read the persisted chart timeframe, falling back to 1m if unset/invalid.
function loadChartTf(): string {
  try {
    const v = localStorage.getItem(CHART_TF_STORAGE_KEY)
    if (v && (CHART_TIMEFRAMES as readonly string[]).includes(v)) return v
  } catch {
    // ignore storage failures (private mode, etc.)
  }
  return '1m'
}

// Pull the trader-friendly reason out of an API error (e.g. the broker/sandbox
// rejection message), falling back to the axios/network message.
function apiErrorMessage(e: unknown): string {
  const err = e as { response?: { data?: { message?: string } }; message?: string }
  return err.response?.data?.message || err.message || 'Order failed'
}

function buildLeg(
  row: OptionChainRow | undefined,
  type: 'ce' | 'pe',
  foExchange: string
): SelectedLeg | null {
  if (!row) return null
  const leg = row[type]
  if (!leg?.symbol) return null
  return {
    symbol: leg.symbol,
    exchange: foExchange,
    optionType: type.toUpperCase() as 'CE' | 'PE',
    strike: row.strike,
    lotsize: leg.lotsize ?? 0,
    tickSize: leg.tick_size ?? 0,
  }
}

export default function Scalping() {
  const apiKey = useAuthStore((s) => s.apiKey)
  const appMode = useThemeStore((s) => s.appMode) // 'live' | 'analyzer'
  const queryClient = useQueryClient()

  // Exchange / segment. NSE/BSE = Equity; NFO/BFO/MCX/CDS = derivatives with
  // Options (dual-leg CE/PE) or Futures (single instrument). Default = NFO.
  const [exchange, setExchange] = useState<ScalpingExchange>('NFO')
  const [segment, setSegment] = useState<Segment>('OPTIONS')
  const isEquityExch = isEquityExchange(exchange)
  const optionsMode = !isEquityExch && segment === 'OPTIONS' // dual-leg CE/PE
  const isSingle = !optionsMode // equity + futures use a single instrument

  // Derivative underlying (default per exchange, searchable). Equity uses `instrument`.
  const [underlying, setUnderlying] = useState<string>(DEFAULT_UNDERLYING.NFO)
  const [underlyingQuery, setUnderlyingQuery] = useState('')
  const [underlyingOpen, setUnderlyingOpen] = useState(false)
  const [expiry, setExpiry] = useState<string>('')
  const [ceStrike, setCeStrike] = useState<string>('')
  const [peStrike, setPeStrike] = useState<string>('')

  // Single-instrument selection (equity symbol search, or chosen futures contract).
  const [searchQuery, setSearchQuery] = useState('')
  const [instrument, setInstrument] = useState<SearchInstrument | null>(null)
  const [equityShares, setEquityShares] = useState(1)

  // Order-entry controls. The One-Click arm state is captured/persisted across reloads.
  const [armed, setArmed] = useState<boolean>(loadArmed)
  const [lots, setLots] = useState(1)
  const [product, setProduct] = useState<ScalpingProduct>('NRML')
  const [lastLatencyMs, setLastLatencyMs] = useState<number | null>(null)

  // Live charts are opt-in (default off) and heavy — when off, the ScalpChart
  // components don't mount, so they open no feed subscriptions. Both this toggle
  // and the timeframe below persist browser-side so the terminal reopens the way
  // you left it.
  const [showCharts, setShowCharts] = useState<boolean>(loadShowCharts)

  // Shared timeframe for the live charts (OpenAlgo interval format). One switch
  // flips every chart (CE / underlying / PE, or the single instrument) at once.
  const [chartTf, setChartTf] = useState<string>(loadChartTf)

  // Global predefined SL / Target — when enabled, auto-attached to every new entry.
  // Value is in points or percent of entry (default points).
  const [predefSlOn, setPredefSlOn] = useState(false)
  const [predefSlValue, setPredefSlValue] = useState('')
  const [predefSlUnit, setPredefSlUnit] = useState<'PTS' | 'PCT'>('PTS')
  const [predefTgtOn, setPredefTgtOn] = useState(false)
  const [predefTgtValue, setPredefTgtValue] = useState('')
  const [predefTgtUnit, setPredefTgtUnit] = useState<'PTS' | 'PCT'>('PTS')

  useEffect(() => {
    try {
      localStorage.setItem(ARMED_STORAGE_KEY, armed ? '1' : '0')
    } catch {
      // ignore storage failures (private mode, etc.)
    }
  }, [armed])

  // Persist the charts on/off and timeframe choices browser-side.
  useEffect(() => {
    try {
      localStorage.setItem(CHARTS_STORAGE_KEY, showCharts ? '1' : '0')
    } catch {
      // ignore storage failures (private mode, etc.)
    }
  }, [showCharts])

  useEffect(() => {
    try {
      localStorage.setItem(CHART_TF_STORAGE_KEY, chartTf)
    } catch {
      // ignore storage failures (private mode, etc.)
    }
  }, [chartTf])

  // Exchange change: equity → EQUITY segment; F&O → keep Options/Futures (default
  // Options) + default underlying. Reset transient selections. isEquityExch
  // follows the exchange, so this still runs only when the exchange changes.
  useEffect(() => {
    if (isEquityExch) {
      setSegment('EQUITY')
    } else {
      setSegment((s) => (s === 'OPTIONS' || s === 'FUTURES' ? s : 'OPTIONS'))
      setUnderlying(DEFAULT_UNDERLYING[exchange] || '')
    }
    setInstrument(null)
    setSearchQuery('')
    setUnderlyingQuery('')
    setExpiry('')
    setCeStrike('')
    setPeStrike('')
  }, [exchange, isEquityExch])

  // Default product per instrument class (MIS equity, NRML derivatives).
  useEffect(() => {
    setProduct(isEquityExch ? 'MIS' : 'NRML')
  }, [isEquityExch])

  // Equity symbol search (NSE/BSE).
  const { data: eqSearchResp } = useQuery({
    queryKey: ['scalping', 'eqsearch', exchange, searchQuery],
    queryFn: () => scalpingApi.search(exchange, searchQuery),
    enabled: isEquityExch && searchQuery.trim().length >= 2,
  })
  const equityResults = eqSearchResp?.data ?? []

  // All F&O underlyings for the exchange/segment (indices first), like
  // /search/token. Fetched once per exchange+segment and filtered client-side,
  // so the dropdown lists every underlying instead of requiring a search.
  const undInstrumentType = segment === 'FUTURES' ? 'futures' : 'options'
  const { data: allUndResp } = useQuery({
    queryKey: ['scalping', 'allunderlyings', exchange, undInstrumentType],
    queryFn: () => scalpingApi.getAllUnderlyings(exchange, undInstrumentType),
    enabled: !isEquityExch,
    staleTime: 5 * 60 * 1000, // master contracts change at most daily
  })
  const allUnderlyings = useMemo(() => allUndResp?.data ?? [], [allUndResp])
  const underlyingMatches = useMemo(() => {
    const q = underlyingQuery.trim().toUpperCase()
    const list = q ? allUnderlyings.filter((u) => u.toUpperCase().includes(q)) : allUnderlyings
    return list.slice(0, 200)
  }, [allUnderlyings, underlyingQuery])

  // Options expiry for the derivative underlying.
  const { data: expiryResp } = useQuery({
    queryKey: ['scalping', 'expiry', exchange, underlying],
    queryFn: () => scalpingApi.getExpiry(underlying, exchange, 'options'),
    enabled: optionsMode && !!underlying,
  })
  const expiries = useMemo(() => expiryResp?.data ?? [], [expiryResp])
  // Default to the nearest expiry once the list arrives. Chosen while
  // rendering, so the panel never shows an empty expiry for a frame; it settles
  // at once, because the expiry is then set.
  if (optionsMode && underlying && !expiry && expiries[0]) {
    setExpiry(expiries[0]) // nearest expiry
  }

  // Option chain (depends on underlying + expiry).
  const { data: chainResp } = useQuery({
    queryKey: ['scalping', 'strikes', exchange, underlying, expiry],
    queryFn: () => scalpingApi.getStrikes(underlying, exchange, expiry, DEFAULT_STRIKE_COUNT),
    enabled: optionsMode && !!underlying && !!expiry,
  })
  const chain = useMemo(() => chainResp?.chain ?? [], [chainResp])
  const foExchange = chainResp?.fo_exchange ?? exchange
  // Underlying ticker subscription target (index/stock spot, or the future for MCX/CDS).
  const underlyingSym = chainResp?.underlying_symbol ?? underlying
  const underlyingExch = chainResp?.underlying_exchange ?? exchange

  // Futures contracts (per expiry) for the derivative underlying.
  const { data: futResp } = useQuery({
    queryKey: ['scalping', 'futures', exchange, underlying],
    queryFn: () => scalpingApi.futures(underlying, exchange),
    enabled: !isEquityExch && segment === 'FUTURES' && !!underlying,
  })
  const futContracts = useMemo(() => futResp?.data ?? [], [futResp])

  // Default the futures contract to the nearest expiry when the list loads (and
  // keep a valid selection across underlying/exchange changes), so the Futures
  // panel shows a contract immediately instead of waiting for a manual pick.
  // Chosen while rendering; it settles at once, because the contract it picks
  // is in the list.
  if (!isEquityExch && segment === 'FUTURES' && futContracts.length > 0) {
    const stillValid = instrument && futContracts.some((c) => c.symbol === instrument.symbol)
    if (!stillValid) {
      const c = futContracts[0] // nearest expiry (backend returns ascending)
      setInstrument({ symbol: c.symbol, exchange, lotsize: c.lotsize, name: underlying })
    }
  }

  // Default the CE/PE strike to ATM when the chain loads — but preserve a valid
  // manual selection (only reset to ATM if the current pick isn't in this chain,
  // e.g. on first load or after the expiry/underlying changed).
  useEffect(() => {
    if (chainResp?.atm_strike == null || chain.length === 0) return
    const atm = String(chainResp.atm_strike)
    const strikes = new Set(chain.map((r) => String(r.strike)))
    setCeStrike((prev) => (prev && strikes.has(prev) ? prev : atm))
    setPeStrike((prev) => (prev && strikes.has(prev) ? prev : atm))
  }, [chainResp, chain])

  // Stable leg identities (only change when strike/exchange/chain actually change)
  // so the SL evaluation effect isn't re-triggered by unrelated re-renders.
  const ceLeg = useMemo(
    () =>
      buildLeg(
        chain.find((r) => String(r.strike) === ceStrike),
        'ce',
        foExchange
      ),
    [chain, ceStrike, foExchange]
  )
  const peLeg = useMemo(
    () =>
      buildLeg(
        chain.find((r) => String(r.strike) === peStrike),
        'pe',
        foExchange
      ),
    [chain, peStrike, foExchange]
  )

  // Single instrument (equity/futures) as a leg the order/SL infra can consume.
  const singleLeg: SelectedLeg | null = useMemo(
    () =>
      instrument
        ? {
            symbol: instrument.symbol,
            exchange: instrument.exchange,
            optionType: 'CE', // unused for non-options; kept for the shared leg shape
            strike: 0,
            lotsize: instrument.lotsize || 1,
            tickSize: 0,
          }
        : null,
    [instrument]
  )

  // Books (positions / orders / trades). Fully event-driven (no polling):
  // prices/MTM stream over the WebSocket feed, and these fetches refresh on broker
  // order events (useOrderEventRefresh below) — including the server-side risk
  // monitor's auto-exits, which emit order events. refetchOnWindowFocus is an
  // event (tab focus), not an interval. The query key includes appMode so toggling
  // Analyze/Live re-fetches the corresponding (sandbox vs live) positions/books.
  const { data: posResp } = useQuery({
    queryKey: ['scalping', 'positions', appMode],
    queryFn: () => tradingApi.getPositions(apiKey ?? ''),
    enabled: !!apiKey,
    refetchOnWindowFocus: true,
  })
  const { data: ordResp } = useQuery({
    queryKey: ['scalping', 'orders', appMode],
    queryFn: () => tradingApi.getOrders(apiKey ?? ''),
    enabled: !!apiKey,
    refetchOnWindowFocus: true,
  })
  const { data: trdResp } = useQuery({
    queryKey: ['scalping', 'trades', appMode],
    queryFn: () => tradingApi.getTrades(apiKey ?? ''),
    enabled: !!apiKey,
    refetchOnWindowFocus: true,
  })
  // The scalping list: instruments this terminal has traded (scopes the book to
  // the scalping strategy, since broker positions carry no strategy tag).
  const { data: trackedResp } = useQuery({
    queryKey: ['scalping', 'tracked', appMode],
    queryFn: () => scalpingApi.getTracked(),
  })
  // Memoised so an empty book is the same array from one render to the next,
  // and the memos built on it only recompute when a reply changes it.
  const positions = useMemo(() => posResp?.data ?? [], [posResp])
  const orders = useMemo(() => ordResp?.data?.orders ?? [], [ordResp])
  const trades = useMemo(() => trdResp?.data ?? [], [trdResp])
  const trackedKeys = useMemo(
    () => new Set((trackedResp?.data ?? []).map((t) => `${t.exchange}:${t.symbol}:${t.product}`)),
    [trackedResp]
  )
  // Order Book / Trade Book scoped to the scalping list AND to today only.
  const scopedOrders = useMemo(
    () =>
      orders.filter(
        (o) =>
          isTodayTs(o.timestamp) &&
          trackedKeys.has(`${o.exchange}:${o.symbol}:${(o.product || '').toUpperCase()}`)
      ),
    [orders, trackedKeys]
  )
  const scopedTrades = useMemo(
    () =>
      trades.filter(
        (t) =>
          isTodayTs(t.timestamp) &&
          trackedKeys.has(`${t.exchange}:${t.symbol}:${(t.product || '').toUpperCase()}`)
      ),
    [trades, trackedKeys]
  )

  // Throttled (leading + trailing): the first trigger refetches immediately, and any
  // further triggers within REFRESH_THROTTLE_MS collapse into a single trailing refetch.
  // This de-dups the order's success path + its SocketIO event and bounds multi-leg bursts.
  const refreshTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const lastRefreshRef = useRef(0)
  const refreshBooks = useCallback(() => {
    const run = () => {
      lastRefreshRef.current = Date.now()
      queryClient.invalidateQueries({ queryKey: ['scalping', 'positions'] })
      queryClient.invalidateQueries({ queryKey: ['scalping', 'orders'] })
      queryClient.invalidateQueries({ queryKey: ['scalping', 'trades'] })
      queryClient.invalidateQueries({ queryKey: ['scalping', 'tracked'] })
    }
    const since = Date.now() - lastRefreshRef.current
    if (since >= REFRESH_THROTTLE_MS) {
      run()
    } else if (refreshTimerRef.current == null) {
      refreshTimerRef.current = setTimeout(() => {
        refreshTimerRef.current = null
        run()
      }, REFRESH_THROTTLE_MS - since)
    }
  }, [queryClient])

  // Clear any pending trailing refetch on unmount (timer hygiene).
  useEffect(() => {
    return () => {
      if (refreshTimerRef.current != null) clearTimeout(refreshTimerRef.current)
    }
  }, [])

  // Refresh the books on order/position events instead of polling. The short delay lets
  // the server finish persisting before we refetch (was 500ms; 150ms keeps the UI snappy).
  useOrderEventRefresh(refreshBooks, { events: [...BOOK_EVENTS], delay: 150 })

  // Subscribe the live feed for underlying (Quote, for %chg), CE/PE legs, AND
  // every symbol in the position book — so book LTP and P&L update in realtime.
  const symbols = useMemo(() => {
    const seen = new Set<string>()
    const list: Array<{ symbol: string; exchange: string }> = []
    const add = (symbol: string, exchange: string) => {
      const k = `${exchange}:${symbol}`
      if (!symbol || !exchange || seen.has(k)) return
      seen.add(k)
      list.push({ symbol, exchange })
    }
    if (optionsMode && underlyingSym && underlyingExch) add(underlyingSym, underlyingExch)
    if (ceLeg) add(ceLeg.symbol, ceLeg.exchange)
    if (peLeg) add(peLeg.symbol, peLeg.exchange)
    if (singleLeg) add(singleLeg.symbol, singleLeg.exchange)
    for (const p of positions) add(p.symbol, p.exchange)
    for (const t of trades) add(t.symbol, t.exchange)
    return list
  }, [optionsMode, underlyingSym, underlyingExch, ceLeg, peLeg, singleLeg, positions, trades])

  const {
    data: marketData,
    isConnected,
    isAuthenticated,
    isFallbackMode,
  } = useMarketData({
    symbols,
    mode: 'Quote',
    enabled: symbols.length > 0,
  })

  // After-hours MultiQuotes fallback (mirrors /positions' useLivePrice): when the
  // WebSocket feed is idle (market closed), poll the REST multiquotes every 30s so
  // the tickers AND the position book keep fresh LTP/OHLC/MTM. The WS feed stays the
  // live source during market hours; this only kicks in when ticks go stale.
  const symbolsKey = useMemo(
    () => symbols.map((s) => `${s.exchange}:${s.symbol}`).join(','),
    [symbols]
  )
  const [mqMap, setMqMap] = useState<Map<string, QuotesData>>(new Map())
  // biome-ignore lint/correctness/useExhaustiveDependencies: symbolsKey tracks symbols content
  useEffect(() => {
    if (!apiKey || symbols.length === 0) return
    let cancelled = false
    const fetchMq = () => {
      if (document.hidden) return // visibility-aware (don't poll a hidden tab)
      tradingApi
        .getMultiQuotes(apiKey, symbols)
        .then((resp) => {
          if (cancelled || resp.status !== 'success' || !resp.results) return
          const next = new Map<string, QuotesData>()
          for (const r of resp.results) {
            if (r.data) next.set(`${r.exchange}:${r.symbol}`, r.data)
          }
          setMqMap(next)
        })
        .catch(() => {})
    }
    fetchMq()
    const id = window.setInterval(fetchMq, 30_000)
    return () => {
      cancelled = true
      window.clearInterval(id)
    }
    // react-doctor-disable-next-line react-doctor/exhaustive-deps -- keyed on symbolsKey, the content of symbols: the array is rebuilt whenever a book reply arrives, and the symbols this run captured always match its key
  }, [apiKey, symbolsKey])

  // Merged tick (live WS, MultiQuotes after-hours), field-by-field to avoid flicker.
  // Logic lives in lib/scalpingTick.mergeTick (pure + unit-tested).
  const getTick = useCallback(
    (symbol: string, exchange: string): TickView | undefined => {
      const key = `${exchange}:${symbol}`
      const entry = marketData.get(key)
      return mergeTick(
        entry?.data as TickView | undefined,
        entry?.lastUpdate,
        mqMap.get(key),
        Date.now(),
        TICK_STALE_MS
      )
    },
    [marketData, mqMap]
  )

  const underlyingTick = getTick(underlyingSym, underlyingExch)
  const ceTick = ceLeg ? getTick(ceLeg.symbol, ceLeg.exchange) : undefined
  const peTick = peLeg ? getTick(peLeg.symbol, peLeg.exchange) : undefined
  const singleTick = singleLeg ? getTick(singleLeg.symbol, singleLeg.exchange) : undefined

  // Realtime LTP resolver for the position book (live WS, MultiQuotes after hours).
  const liveLtp = useCallback(
    (symbol: string, exchange: string): number | undefined => getTick(symbol, exchange)?.ltp,
    [getTick]
  )

  // Latest live data + predefined config for the (stable) order handler.
  const marketDataRef = useRef(marketData)
  const predefConfig = {
    slOn: predefSlOn,
    slValue: predefSlValue,
    slUnit: predefSlUnit,
    tgtOn: predefTgtOn,
    tgtValue: predefTgtValue,
    tgtUnit: predefTgtUnit,
  }
  const predefRef = useRef(predefConfig)
  // Updated after each commit, ahead of every effect, rather than during render,
  // which React may throw away before it reaches the screen.
  useInsertionEffect(() => {
    marketDataRef.current = marketData
    predefRef.current = predefConfig
  })

  // SL / target / trailing config + display. The engine that watches ticks and
  // fires exits runs SERVER-SIDE (services/scalping_risk_monitor_service.py) so
  // stops keep working after you leave /scalping or close the browser. This hook
  // only persists the config and reflects the server's live updates/auto-clears.
  const { slMap, setSL, clearSL } = useTrailingSL(appMode)

  // Position book: derived rows from positions + today's trades + SL,
  // with realtime LTP from the live feed (recomputes on each tick).
  const positionRows = useMemo(
    () => buildPositionRows(positions, trades, slMap, liveLtp, trackedKeys),
    [positions, trades, slMap, liveLtp, trackedKeys]
  )
  // Summary reflects the displayed rows (scalping book), not raw account totals.
  const netQty = positionRows.reduce((a, r) => a + r.netQty, 0)
  const mtm = positionRows.reduce((a, r) => a + r.totalPnl, 0)

  // Set-SL dialog targets one (symbol, exchange, product) leg at a time. The
  // product is carried on the target so a per-row SL edits the correct MIS/NRML SL.
  const [slDialogTarget, setSlDialogTarget] = useState<SLTarget | null>(null)
  const slDialogOpen = slDialogTarget !== null
  const slDialogTick = slDialogTarget
    ? getTick(slDialogTarget.symbol, slDialogTarget.exchange)
    : undefined
  const slDialogPos = slDialogTarget
    ? positions.find(
        (p) =>
          p.symbol === slDialogTarget.symbol &&
          p.exchange === slDialogTarget.exchange &&
          p.product === slDialogTarget.product
      )
    : undefined
  const slDialogEntry = slDialogPos?.average_price ?? slDialogTick?.ltp ?? 0
  // A stop-loss is only meaningful for an actual open position — qty is 0 when
  // flat, which blocks the dialog's Save (prevents an SL that would open a fresh
  // naked position on "exit").
  const slDialogQty = slDialogPos ? Math.abs(slDialogPos.quantity) : 0
  // Side is derived from the actual open position: a short (qty < 0) stops out
  // when price RISES, a long when price FALLS — the SL engine needs this right.
  const slDialogSide: ScalpingAction = slDialogPos && slDialogPos.quantity < 0 ? 'SELL' : 'BUY'
  const slDialogLeg: SelectedLeg | null = slDialogTarget
    ? {
        symbol: slDialogTarget.symbol,
        exchange: slDialogTarget.exchange,
        optionType: slDialogTarget.optionType,
        strike: 0,
        lotsize: 0,
        tickSize: 0,
      }
    : null
  const slDialogExisting = slDialogTarget
    ? findLegSL(slMap, slDialogTarget.symbol, slDialogTarget.exchange, slDialogTarget.product)
    : undefined

  const ceSL = ceLeg ? findLegSL(slMap, ceLeg.symbol, ceLeg.exchange, product) : undefined
  const peSL = peLeg ? findLegSL(slMap, peLeg.symbol, peLeg.exchange, product) : undefined

  // Open the SL dialog for a selected CE/PE leg (uses the current product selector).
  const openLegSL = (leg: SelectedLeg | null) => {
    if (leg) setSlDialogTarget({ ...leg, product })
  }

  // Latest order-entry state for the (stable) keyboard handler — avoids stale closures.
  const entryState = {
    armed,
    lots,
    product,
    ceLeg,
    peLeg,
    singleLeg,
    appMode,
    segment,
    equityShares,
  }
  const stateRef = useRef(entryState)
  useInsertionEffect(() => {
    stateRef.current = entryState
  })

  // Min gap between two order fires. Bounds the rate (prevents accidental
  // double-taps and held-key bursts) while still allowing deliberate fast
  // scalping. Held-key auto-repeat is additionally filtered via e.repeat below.
  const lastFireRef = useRef(0)

  // After an entry, auto-attach the global predefined SL / Target (points or %
  // of the fill LTP) so the websocket SL engine manages the exit.
  const attachPredefinedSL = useCallback(
    (leg: SelectedLeg, action: ScalpingAction, quantity: number, prod: ScalpingProduct) => {
      const cfg = predefRef.current
      if (!cfg.slOn && !cfg.tgtOn) return
      const ltp = marketDataRef.current.get(`${leg.exchange}:${leg.symbol}`)?.data?.ltp
      if (!ltp || ltp <= 0) return
      const toPts = (val: string, unit: 'PTS' | 'PCT') => {
        const n = Number(val)
        if (!Number.isFinite(n) || n <= 0) return 0
        return unit === 'PCT' ? (ltp * n) / 100 : n
      }
      const slPts = cfg.slOn ? toPts(cfg.slValue, cfg.slUnit) : 0
      const tgtPts = cfg.tgtOn ? toPts(cfg.tgtValue, cfg.tgtUnit) : 0
      if (slPts <= 0 && tgtPts <= 0) return
      const isBuy = action === 'BUY'
      // No-SL sentinel that never triggers (target-only): below for long, far above for short.
      const initialSl =
        slPts > 0 ? (isBuy ? ltp - slPts : ltp + slPts) : isBuy ? 0 : Number.MAX_SAFE_INTEGER
      const target = tgtPts > 0 ? (isBuy ? ltp + tgtPts : ltp - tgtPts) : 0
      setSL({
        symbol: leg.symbol,
        exchange: leg.exchange,
        product: prod,
        side: action,
        entry: ltp,
        quantity,
        initialSl,
        trailingEnabled: false,
        trailingStep: 0,
        highestPrice: ltp,
        lowestPrice: ltp,
        currentSl: initialSl,
        target,
        active: true,
      })
    },
    [setSL]
  )

  const submitOrder = useCallback(
    async (leg: SelectedLeg | null, action: ScalpingAction) => {
      const s = stateRef.current
      if (!s.armed) {
        showToast.error('One-Click is disarmed — enable it to trade', 'orders')
        return
      }
      if (!leg) {
        showToast.error('No instrument selected', 'orders')
        return
      }
      if (!leg.lotsize) {
        showToast.error('Lot/contract size unavailable for this instrument', 'orders')
        return
      }
      const now = Date.now()
      if (now - lastFireRef.current < ORDER_COOLDOWN_MS) return
      lastFireRef.current = now
      // Equity trades in whole shares (no lots); derivatives in lots * lot size.
      const isEquity = s.segment === 'EQUITY'
      const quantity = isEquity ? s.equityShares : s.lots * leg.lotsize
      const sentLots = isEquity ? undefined : s.lots
      if (quantity <= 0) {
        showToast.error('Quantity must be positive', 'orders')
        return
      }
      const t0 = performance.now()
      // Order placement notifications (success AND broker/sandbox rejection) are
      // shown ONCE by the global SocketProvider — order_event in live mode,
      // analyzer_update in analyzer mode. We don't toast success here (latency is
      // in the header). We only toast an error in LIVE mode, where the backend
      // emits no socket event on failure, or on a transport error (no response).
      // The live LTP from the WS feed — sent so the sandbox engine can price the fill
      // without its own (slow, retry-prone) per-order quote fetch. Ignored in live mode.
      const legLtp = marketDataRef.current.get(`${leg.exchange}:${leg.symbol}`)?.data?.ltp
      try {
        const res = await scalpingApi.placeOrder({
          symbol: leg.symbol,
          exchange: leg.exchange,
          action,
          quantity,
          product: s.product,
          lots: sentLots,
          ltp: legLtp != null && legLtp > 0 ? legLtp : undefined,
        })
        setLastLatencyMs(Math.round(performance.now() - t0))
        const outcome = formatSlicedOrderOutcome(res, quantity)
        if (res.status === 'success') {
          attachPredefinedSL(leg, action, quantity, s.product)
          // Books refresh from this order's SocketIO event (order_event / analyzer_update)
          // via useOrderEventRefresh -- no manual refetch here, to avoid a double refresh.
        } else if (res.status === 'partial') {
          if (outcome.placedQty > 0) {
            attachPredefinedSL(leg, action, outcome.placedQty, s.product)
          }
          showToast.warning(outcome.message, 'orders')
        } else if (outcome.hasUncertain) {
          showToast.error(outcome.message, 'orders')
        } else if (s.appMode === 'live') {
          showToast.error(res.message ?? 'Order failed', 'orders')
        }
      } catch (e) {
        setLastLatencyMs(Math.round(performance.now() - t0))
        const sliced = extractSlicedErrorReply(e)
        if (sliced) {
          const outcome = formatSlicedOrderOutcome(sliced, quantity)
          if (outcome.kind === 'partial') {
            if (outcome.placedQty > 0) {
              attachPredefinedSL(leg, action, outcome.placedQty, s.product)
            }
            showToast.warning(outcome.message, 'orders')
          } else {
            showToast.error(outcome.message, 'orders')
          }
          return
        }
        const handledGlobally = s.appMode === 'analyzer' && !!(e as { response?: unknown }).response
        if (!handledGlobally) showToast.error(apiErrorMessage(e), 'orders')
      }
    },
    [attachPredefinedSL]
  )

  // Note: close-all / cancel-all (F6/F7) and the trailing-SL auto-exit are
  // intentionally NOT gated by `armed`. "Armed" guards only NEW risk-increasing
  // entries; risk-reducing actions (flatten, cancel, stop-loss) must always work
  // even when one-click is off — disarming must never disable your stops.
  // Success/rejection toasts for close-all and cancel-all are shown globally by
  // SocketProvider (close_position_event / cancel_order_event / analyzer_update).
  // We only surface an error here when the global handler won't (live mode or a
  // transport error), to avoid duplicate notifications.
  const doCloseAll = useCallback(async () => {
    try {
      const res = await scalpingApi.closeAll()
      if (res.status === 'partial') {
        showToast.warning(formatSlicedOrderOutcome(res).message, 'orders')
      } else if (res.status !== 'success') {
        const outcome = formatSlicedOrderOutcome(res)
        if (outcome.hasUncertain) {
          showToast.error(outcome.message, 'orders')
        } else if (appMode === 'live') {
          showToast.error(res.message ?? 'Close all failed', 'orders')
        }
      }
    } catch (e) {
      const sliced = extractSlicedErrorReply(e)
      if (sliced) {
        const outcome = formatSlicedOrderOutcome(sliced)
        if (outcome.kind === 'partial') showToast.warning(outcome.message, 'orders')
        else showToast.error(outcome.message, 'orders')
      } else {
        const handledGlobally = appMode === 'analyzer' && !!(e as { response?: unknown }).response
        if (!handledGlobally) showToast.error(apiErrorMessage(e), 'orders')
      }
    }
    refreshBooks()
  }, [refreshBooks, appMode])

  const doCancelAll = useCallback(async () => {
    try {
      const res = await scalpingApi.cancelAll()
      if (res.status !== 'success' && appMode === 'live') {
        showToast.error(res.message ?? 'Cancel all failed', 'orders')
      }
    } catch (e) {
      const handledGlobally = appMode === 'analyzer' && !!(e as { response?: unknown }).response
      if (!handledGlobally) showToast.error(apiErrorMessage(e), 'orders')
    }
    refreshBooks()
  }, [refreshBooks, appMode])

  // Close a single position-book row (risk-reducing, opposite side, live net qty).
  const doCloseRow = useCallback(
    async (row: ScalpingPositionRow) => {
      if (row.netQty === 0) return
      const action: ScalpingAction = row.netQty > 0 ? 'SELL' : 'BUY'
      const closeQty = Math.abs(row.netQty)
      try {
        const res = await scalpingApi.closeLeg({
          symbol: row.symbol,
          exchange: row.exchange,
          action,
          quantity: closeQty,
          product: row.product,
        })
        if (res.status === 'partial') {
          showToast.warning(formatSlicedOrderOutcome(res, closeQty).message, 'orders')
        } else if (res.status !== 'success') {
          const outcome = formatSlicedOrderOutcome(res, closeQty)
          if (outcome.hasUncertain) {
            showToast.error(outcome.message, 'orders')
          } else if (appMode === 'live') {
            showToast.error(res.message ?? 'Close failed', 'orders')
          }
        }
      } catch (e) {
        const sliced = extractSlicedErrorReply(e)
        if (sliced) {
          const outcome = formatSlicedOrderOutcome(sliced, closeQty)
          if (outcome.kind === 'partial') showToast.warning(outcome.message, 'orders')
          else showToast.error(outcome.message, 'orders')
        } else {
          const handledGlobally = appMode === 'analyzer' && !!(e as { response?: unknown }).response
          if (!handledGlobally) showToast.error(apiErrorMessage(e), 'orders')
        }
      }
      refreshBooks()
    },
    [refreshBooks, appMode]
  )

  // Global keyboard handler: arrows fire orders, F6 close-all, F7 cancel-all.
  const handleKeyDown = useCallback(
    (e: KeyboardEvent) => {
      // Ignore OS key auto-repeat from a held key — otherwise one held arrow
      // would fire a continuous stream of market orders.
      if (e.repeat) return
      // Risk-reducing safety actions fire regardless of focus (even while typing
      // in a field) — flatten/cancel must always work. Note: on macOS, F6/F7 may
      // be intercepted as hardware media keys; the on-screen buttons always work.
      if (e.key === 'F6') {
        e.preventDefault()
        doCloseAll()
        return
      }
      if (e.key === 'F7') {
        e.preventDefault()
        doCancelAll()
        return
      }
      const t = e.target as HTMLElement | null
      if (
        t &&
        (t.tagName === 'INPUT' ||
          t.tagName === 'TEXTAREA' ||
          t.isContentEditable ||
          t.getAttribute('role') === 'combobox')
      ) {
        return
      }
      const s = stateRef.current
      // Single-instrument (equity/futures): ↑/→ Buy, ↓/← Sell on the one instrument.
      if (s.segment !== 'OPTIONS') {
        switch (e.key) {
          case 'ArrowUp':
          case 'ArrowRight':
            e.preventDefault()
            submitOrder(s.singleLeg, 'BUY')
            return
          case 'ArrowDown':
          case 'ArrowLeft':
            e.preventDefault()
            submitOrder(s.singleLeg, 'SELL')
            return
          case 'F6':
            e.preventDefault()
            doCloseAll()
            return
          case 'F7':
            e.preventDefault()
            doCancelAll()
            return
          default:
            return
        }
      }
      switch (e.key) {
        case 'ArrowUp':
          e.preventDefault()
          submitOrder(s.ceLeg, 'BUY')
          break
        case 'ArrowDown':
          e.preventDefault()
          submitOrder(s.ceLeg, 'SELL')
          break
        case 'ArrowRight':
          e.preventDefault()
          submitOrder(s.peLeg, 'BUY')
          break
        case 'ArrowLeft':
          e.preventDefault()
          submitOrder(s.peLeg, 'SELL')
          break
        case 'F6':
          e.preventDefault()
          doCloseAll()
          break
        case 'F7':
          e.preventDefault()
          doCancelAll()
          break
        default:
          break
      }
    },
    [submitOrder, doCloseAll, doCancelAll]
  )

  useEffect(() => {
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [handleKeyDown])

  const wsBadge = isFallbackMode
    ? { label: 'Polling (REST)', variant: 'secondary' as const }
    : isAuthenticated
      ? { label: 'Live', variant: 'default' as const }
      : isConnected
        ? { label: 'Connecting…', variant: 'secondary' as const }
        : { label: 'Disconnected', variant: 'destructive' as const }

  // Where the terminal lays itself out: list rows and a pinned order dock on a
  // phone, the SL buttons on each quote's title line from 1280 up.
  const phone = useMediaQuery(PHONE_QUERY)
  const wide = useMediaQuery(XL_UP_QUERY)
  const slPlace: 'title' | 'deck' | 'phone' = phone ? 'phone' : wide ? 'title' : 'deck'
  const slClass = SL_BUTTON[slPlace]
  const slSize = slPlace === 'title' ? 'xs' : 'default'

  // Quiet text. From 768 up it ends the toolbar's scrolling strip, so in a
  // narrow toolbar it is the first thing to scroll away, never a chart control.
  const latency = lastLatencyMs != null && (
    <span className="ml-auto shrink-0 font-mono text-xs whitespace-nowrap text-text-3">
      order {lastLatencyMs}ms
    </span>
  )

  // One-Click: the switch and its state, loss-toned while it is on, the
  // loudest thing on the terminal after the mode plate.
  const oneClick = (
    <div
      className={cn(
        'flex shrink-0 items-center gap-2 rounded-md border text-sm whitespace-nowrap max-md:text-base',
        CONTROL_H,
        armed ? 'border-loss bg-loss-soft px-2 text-loss' : 'border-transparent'
      )}
    >
      <label className="flex min-h-11 items-center gap-2 md:min-h-0">
        <Switch
          checked={armed}
          onCheckedChange={setArmed}
          className="data-[state=checked]:border-loss data-[state=checked]:bg-loss"
        />
        <span>One-Click</span>
      </label>
      <span>{armed ? 'ARMED' : 'off'}</span>
    </div>
  )

  const feedPill = <FeedPill label={wsBadge.label} tone={FEED_TONE[wsBadge.variant]} />

  const exchangeField = (
    <Field label="Exchange" inlineFrom="md" className="shrink-0">
      <Select value={exchange} onValueChange={(v) => setExchange(v as ScalpingExchange)}>
        <SelectTrigger className={cn(TRIGGER_H, 'font-mono md:w-20')}>
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {EXCHANGES.map((x) => (
            <SelectItem key={x} value={x} className="font-mono">
              {x}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </Field>
  )

  const segmentField = (
    <Field label="Segment" inlineFrom="md" className="shrink-0">
      <Select value={segment} onValueChange={(v) => setSegment(v as Segment)}>
        <SelectTrigger className={cn(TRIGGER_H, 'md:w-28')}>
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {isEquityExch ? (
            <SelectItem value="EQUITY">Equity</SelectItem>
          ) : (
            <>
              <SelectItem value="OPTIONS">Options</SelectItem>
              <SelectItem value="FUTURES">Futures</SelectItem>
            </>
          )}
        </SelectContent>
      </Select>
    </Field>
  )

  // The Charts switch and the timeframe both persist. In the toolbar's strip
  // these keep their size and the strip scrolls, rather than squeezing them
  // over one another.
  const chartsControl = (
    <div className="flex shrink-0 items-center gap-3 max-md:justify-between xl:gap-4">
      <label className="flex min-h-11 shrink-0 items-center gap-2 md:min-h-0">
        <Switch checked={showCharts} onCheckedChange={setShowCharts} />
        <span className="text-sm font-medium whitespace-nowrap max-md:text-base">Charts</span>
      </label>
      {showCharts && (
        <div className="flex items-center gap-2">
          <span className={cn(MICRO, 'max-md:sr-only')}>Timeframe</span>
          <div className="inline-flex h-11 shrink-0 items-stretch rounded-md bg-raised p-0.5 md:h-9 xl:h-7">
            {CHART_TIMEFRAMES.map((tf) => (
              <button
                type="button"
                key={tf}
                onClick={() => setChartTf(tf)}
                className={cn(
                  'rounded-sm border px-3 font-mono text-sm font-medium transition-colors outline-ring focus-visible:outline-2 focus-visible:-outline-offset-2 md:px-2.5 xl:px-2 xl:text-xs',
                  chartTf === tf
                    ? 'border-line bg-surface text-foreground'
                    : 'border-transparent text-text-2 hover:text-foreground'
                )}
              >
                {tf}
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  )

  // Equity (NSE/BSE): symbol search.
  const symbolField = (
    <EquitySearch
      value={instrument ? instrument.symbol : searchQuery}
      onChange={(e) => {
        setInstrument(null)
        setSearchQuery(e.target.value)
      }}
      showResults={!instrument && equityResults.length > 0}
      results={equityResults}
      onPick={(r) => {
        setInstrument(r)
        setSearchQuery('')
      }}
    />
  )

  // Derivatives (NFO/BFO/MCX/CDS): underlying search shared by options and futures.
  const underlyingField = (
    <UnderlyingSearch
      value={underlyingOpen ? underlyingQuery : underlying}
      phoneLabel={!optionsMode}
      open={underlyingOpen}
      matches={underlyingMatches}
      current={underlying}
      onFocus={() => {
        setUnderlyingQuery('')
        setUnderlyingOpen(true)
      }}
      onChange={(e) => setUnderlyingQuery(e.target.value)}
      onBlur={() => window.setTimeout(() => setUnderlyingOpen(false), 150)}
      onPick={(nm) => {
        setUnderlying(nm)
        setUnderlyingQuery('')
        setUnderlyingOpen(false)
        setExpiry('')
        setCeStrike('')
        setPeStrike('')
        setInstrument(null)
      }}
    />
  )

  // Options: expiry and the CE/PE strikes (dual-leg).
  const optionsExpiryField = (
    <Field label="Expiry" phoneLabel={false} className="w-[112px] shrink-0 md:w-[120px] xl:w-auto">
      <Select value={expiry} onValueChange={setExpiry} disabled={!underlying}>
        <SelectTrigger className={cn(TRIGGER_H, 'font-mono xl:w-[112px]')}>
          <SelectValue placeholder="Select expiry" />
        </SelectTrigger>
        <SelectContent>
          {expiries.map((e) => (
            <SelectItem key={e} value={e} className="font-mono">
              {e}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </Field>
  )

  const callStrikeField = (
    <StrikeSelect
      label="Call Strike"
      side="ce"
      value={ceStrike}
      onValueChange={setCeStrike}
      chain={chain}
      placeholder="CE strike"
    />
  )

  const putStrikeField = (
    <StrikeSelect
      label="Put Strike"
      side="pe"
      value={peStrike}
      onValueChange={setPeStrike}
      chain={chain}
      placeholder="PE strike"
    />
  )

  // Futures: expiry dropdown → framed FUT symbol.
  const futuresExpiryField = (
    <Field label="Expiry" className="w-[132px] shrink-0 md:w-[140px] xl:w-auto">
      <Select
        value={instrument?.symbol ?? ''}
        disabled={!underlying || futContracts.length === 0}
        onValueChange={(sym) => {
          const c = futContracts.find((x) => x.symbol === sym)
          if (c) {
            setInstrument({
              symbol: c.symbol,
              exchange,
              lotsize: c.lotsize,
              name: underlying,
            })
          }
        }}
      >
        <SelectTrigger className={cn(TRIGGER_H, 'font-mono xl:w-[132px]')}>
          <SelectValue placeholder="Select expiry" />
        </SelectTrigger>
        <SelectContent>
          {futContracts.map((c) => (
            <SelectItem key={c.symbol} value={c.symbol} className="font-mono">
              {c.expiry}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </Field>
  )

  const callSL = (
    <Button
      variant="outline"
      size={slSize}
      className={slClass}
      disabled={!ceLeg}
      onClick={() => openLegSL(ceLeg)}
    >
      {ceSL ? 'Edit Call SL' : 'Set Call SL'}
    </Button>
  )
  const putSL = (
    <Button
      variant="outline"
      size={slSize}
      className={slClass}
      disabled={!peLeg}
      onClick={() => openLegSL(peLeg)}
    >
      {peSL ? 'Edit Put SL' : 'Set Put SL'}
    </Button>
  )
  const singleSL = (
    <Button
      variant="outline"
      size={slSize}
      className={slClass}
      disabled={!singleLeg}
      onClick={() => openLegSL(singleLeg)}
    >
      {singleLeg && findLegSL(slMap, singleLeg.symbol, singleLeg.exchange, product)
        ? 'Edit SL'
        : 'Set SL'}
    </Button>
  )

  // The quotes, one column per leg; nothing above the order deck moves. The
  // expiry drops under the underlying when the column is too narrow to show
  // the underlying's name whole.
  const contractRow = 'flex flex-wrap items-end gap-2 xl:items-center xl:gap-x-4'
  const callQuote = (
    <LegQuote
      key="call"
      title="Call (CE)"
      symbol={ceLeg?.symbol}
      ltp={ceTick?.ltp}
      change={ceTick?.change}
      changePercent={ceTick?.change_percent}
      open={ceTick?.open}
      high={ceTick?.high}
      low={ceTick?.low}
      decimals={priceDecimals(ceLeg?.exchange ?? foExchange)}
      contract={callStrikeField}
      action={slPlace === 'title' ? callSL : undefined}
      className={cn('max-md:border-b md:border-r', RULE)}
    />
  )
  // The underlying's name is in its own field, and on wider screens in its
  // title too, so it is not printed a third time. A phone titles the row
  // Underlying, as the field's label is hidden there.
  const underlyingQuote = (
    <LegQuote
      key="underlying"
      title={phone ? 'Underlying' : underlying || 'Underlying'}
      showSymbol={false}
      ltp={underlyingTick?.ltp}
      change={underlyingTick?.change}
      changePercent={underlyingTick?.change_percent}
      open={underlyingTick?.open}
      high={underlyingTick?.high}
      low={underlyingTick?.low}
      decimals={priceDecimals(underlyingExch)}
      contract={
        <div className={contractRow}>
          {underlyingField}
          {optionsExpiryField}
        </div>
      }
      className={cn('max-md:border-b md:border-r', RULE)}
    />
  )
  const putQuote = (
    <LegQuote
      key="put"
      title="Put (PE)"
      symbol={peLeg?.symbol}
      ltp={peTick?.ltp}
      change={peTick?.change}
      changePercent={peTick?.change_percent}
      open={peTick?.open}
      high={peTick?.high}
      low={peTick?.low}
      decimals={priceDecimals(peLeg?.exchange ?? foExchange)}
      contract={putStrikeField}
      action={slPlace === 'title' ? putSL : undefined}
    />
  )
  const quotes = isSingle ? (
    <div className={cn('flex flex-col border-b md:grid md:grid-cols-3', RULE)}>
      <LegQuote
        single
        title={segment === 'EQUITY' ? 'Equity' : 'Futures'}
        symbol={singleLeg?.symbol}
        ltp={singleTick?.ltp}
        change={singleTick?.change}
        changePercent={singleTick?.change_percent}
        open={singleTick?.open}
        high={singleTick?.high}
        low={singleTick?.low}
        decimals={priceDecimals(singleLeg?.exchange)}
        contract={
          <div className={contractRow}>
            {isEquityExch && symbolField}
            {!isEquityExch && underlyingField}
            {!isEquityExch && segment === 'FUTURES' && futuresExpiryField}
          </div>
        }
        action={slPlace === 'title' ? singleSL : undefined}
        className={cn('md:border-r', RULE)}
      />
      <div aria-hidden="true" className={cn('hidden bg-surface md:block md:border-r', RULE)} />
      <div aria-hidden="true" className="hidden bg-surface md:block" />
    </div>
  ) : (
    // A phone reads the underlying first, so it comes first in the DOM there
    // and focus and reading order follow the screen. Keyed, the three move
    // rather than remount when the width crosses 768.
    <div className={cn('flex flex-col border-b md:grid md:grid-cols-3', RULE)}>
      {phone ? [underlyingQuote, callQuote, putQuote] : [callQuote, underlyingQuote, putQuote]}
    </div>
  )

  const activeLotSize =
    segment === 'EQUITY'
      ? 1
      : segment === 'FUTURES'
        ? (singleLeg?.lotsize ?? 0)
        : (ceLeg?.lotsize ?? peLeg?.lotsize ?? 0)
  const activeFreezeQty = segment === 'OPTIONS' ? (chainResp?.freeze_qty ?? 0) : 0
  const slicePreview =
    segment !== 'EQUITY' && activeLotSize > 0
      ? planOrderSlices(lots * activeLotSize, activeLotSize, activeFreezeQty)
      : null

  // Qty: +/- stepper. Equity = shares; derivatives = lots (server slices above freeze limit).
  const qtyField = (
    <Field
      label={
        segment === 'EQUITY'
          ? 'Qty'
          : slicePreview?.isSliced
            ? `Qty (In Lot: ${lots}, ${slicePreview.slices} slices, max ${slicePreview.effectiveCap})`
            : `Qty (In Lot: ${lots})`
      }
    >
      {segment === 'EQUITY' ? (
        <div className="flex items-center gap-1">
          <Button
            variant="outline"
            size="icon-sm"
            className={STEP}
            onClick={() => setEquityShares((q) => Math.max(1, q - 1))}
          >
            −
          </Button>
          <Input
            type="number"
            inputMode="numeric"
            min={1}
            value={equityShares}
            onChange={(e) => setEquityShares(Math.max(1, Number(e.target.value) || 1))}
            className={cn(
              CONTROL_H,
              'min-w-0 text-right font-mono max-md:flex-1 md:w-20 xl:text-xs'
            )}
          />
          <Button
            variant="outline"
            size="icon-sm"
            className={STEP}
            onClick={() => setEquityShares((q) => q + 1)}
          >
            +
          </Button>
        </div>
      ) : (
        <div className="flex items-center gap-1">
          <Button
            variant="outline"
            size="icon-sm"
            className={STEP}
            onClick={() => setLots((n) => Math.max(1, n - 1))}
          >
            −
          </Button>
          <span className="text-center font-mono text-base font-medium tabular-nums max-md:flex-1 md:w-10 md:text-sm">
            {lots}
          </span>
          <Button
            variant="outline"
            size="icon-sm"
            className={STEP}
            onClick={() => setLots((n) => n + 1)}
          >
            +
          </Button>
        </div>
      )}
    </Field>
  )

  const productField = (
    <Field label="Product Type">
      <Select value={product} onValueChange={(v) => setProduct(v as ScalpingProduct)}>
        <SelectTrigger className={cn(TRIGGER_H, 'font-mono md:w-28')}>
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {/* Raw OpenAlgo product codes (docs/prompt/order-constants.md):
              MIS / NRML / CNC — not Intraday/Margin/Delivery. */}
          <SelectItem value="MIS">MIS</SelectItem>
          {segment !== 'EQUITY' && <SelectItem value="NRML">NRML</SelectItem>}
          {segment === 'EQUITY' && <SelectItem value="CNC">CNC</SelectItem>}
        </SelectContent>
      </Select>
    </Field>
  )

  const orderTypeField = (
    <Field label="Order Type">
      <Select value="MARKET" disabled>
        <SelectTrigger className={cn(TRIGGER_H, 'md:w-28')}>
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value="MARKET">Market</SelectItem>
        </SelectContent>
      </Select>
    </Field>
  )

  // Global predefined SL: auto-attached to every entry when enabled.
  const slPreset = (
    <PresetField
      label="SL"
      title="Auto stop-loss on every entry"
      checked={predefSlOn}
      onCheckedChange={(v) => setPredefSlOn(v === true)}
      value={predefSlValue}
      onChange={(e) => setPredefSlValue(e.target.value)}
      unit={predefSlUnit}
      onUnitChange={(v) => setPredefSlUnit(v as 'PTS' | 'PCT')}
    />
  )

  // Global predefined Target: auto take-profit on every entry.
  const targetPreset = (
    <PresetField
      label="Target"
      title="Auto target on every entry"
      checked={predefTgtOn}
      onCheckedChange={(v) => setPredefTgtOn(v === true)}
      value={predefTgtValue}
      onChange={(e) => setPredefTgtValue(e.target.value)}
      unit={predefTgtUnit}
      onUnitChange={(v) => setPredefTgtUnit(v as 'PTS' | 'PCT')}
    />
  )

  const totals = (
    <div
      className="flex items-baseline gap-6 max-md:w-full max-md:justify-between"
      title="Sum across the position-book rows below (open + today's closed trades)"
    >
      <span className="text-xs whitespace-nowrap text-text-2">
        Net Qty:{' '}
        <span className="font-mono text-sm font-semibold text-foreground tabular-nums">
          {netQty}
        </span>
      </span>
      <span className="text-xs whitespace-nowrap text-text-2">
        MTM:{' '}
        <span className={cn('font-mono text-lg font-semibold tabular-nums', signTone(mtm))}>
          {mtm.toFixed(2)}
        </span>
      </span>
    </div>
  )

  // Order buttons: soft grounds while One-Click is off (they stay clickable and
  // only toast), full fills once it is on.
  const buyClass = cn(ORDER_BUTTON, !armed && BUY_OFF)
  const sellClass = cn(ORDER_BUTTON, !armed && SELL_OFF)
  const orderButtons = isSingle ? (
    <>
      <Button
        variant="buy"
        className={buyClass}
        disabled={!singleLeg}
        onClick={() => submitOrder(singleLeg, 'BUY')}
      >
        ↑ Buy {segment === 'EQUITY' ? 'Stock' : ''}
      </Button>
      <Button
        variant="sell"
        className={sellClass}
        disabled={!singleLeg}
        onClick={() => submitOrder(singleLeg, 'SELL')}
      >
        ↓ Sell {segment === 'EQUITY' ? 'Stock' : ''}
      </Button>
    </>
  ) : (
    <>
      <Button variant="buy" className={buyClass} onClick={() => submitOrder(ceLeg, 'BUY')}>
        ↑ Buy Call
      </Button>
      <Button variant="sell" className={sellClass} onClick={() => submitOrder(ceLeg, 'SELL')}>
        ↓ Sell Call
      </Button>
    </>
  )
  const putButtons = !isSingle && (
    <>
      <Button variant="buy" className={buyClass} onClick={() => submitOrder(peLeg, 'BUY')}>
        → Buy Put
      </Button>
      <Button variant="sell" className={sellClass} onClick={() => submitOrder(peLeg, 'SELL')}>
        ← Sell Put
      </Button>
    </>
  )
  const closeAllButton = (
    <Button
      variant="danger-outline"
      className={cn(FLATTEN, 'md:h-11')}
      onClick={doCloseAll}
      title="Closes only the scalping strategy's positions (freeze-safe), not the whole account"
    >
      Close All Positions / F6
    </Button>
  )
  const cancelAllButton = (
    <Button
      variant="danger-outline"
      className={cn(FLATTEN, 'md:h-9')}
      onClick={doCancelAll}
      title="Cancels all open orders"
    >
      Cancel All Orders / F7
    </Button>
  )

  const keysText = isSingle
    ? 'Keys: ↑/→ Buy · ↓/← Sell · F6 close · F7 cancel'
    : 'Keys: ↑ Buy Call · ↓ Sell Call · → Buy Put · ← Sell Put · F6 close · F7 cancel'

  // Feed-status banner: a stale or lost feed mid-position is dangerous. The
  // shared WebSocket manager auto-resubscribes active legs on reconnect. It
  // opens under the order deck, so nothing above it moves.
  const feedBanner = !isAuthenticated && (
    <FeedBanner>
      {isFallbackMode
        ? 'Live feed lost — using slower REST polling. Prices may lag; trade with caution.'
        : isConnected
          ? 'Reconnecting to the live market-data feed… active legs will resubscribe automatically.'
          : 'Market-data feed disconnected — prices are stale. Reconnecting…'}
    </FeedBanner>
  )

  return (
    <div data-page-flush className={cn('flex min-w-0 flex-col bg-surface', DOCK_CLEARANCE)}>
      <h1 className="sr-only">Scalping Terminal</h1>

      {phone ? (
        // The feed's state and the latency drop to a second line rather than
        // run off the screen beside an armed One-Click.
        <div
          className={cn(
            'flex flex-wrap items-center justify-between gap-x-3 gap-y-1 border-b bg-canvas px-3 py-1',
            RULE
          )}
        >
          {oneClick}
          <div className="ml-auto flex shrink-0 items-center gap-3">
            {latency}
            {feedPill}
          </div>
        </div>
      ) : (
        <div
          className={cn('flex h-[52px] items-center gap-3 border-b bg-canvas px-4 xl:h-10', RULE)}
        >
          {oneClick}
          <span className={DIVIDER} />
          {/* Scrolls sideways with no scrollbar; a little tighter below 1280 so
              the tablet's One-Click ARMED, Charts and all three timeframes fit
              at 1024. */}
          <div className="flex min-w-0 flex-1 items-center gap-2 self-stretch overflow-x-auto px-1 [scrollbar-width:none] xl:gap-3">
            {exchangeField}
            {segmentField}
            <span className={DIVIDER} />
            {chartsControl}
            {latency}
          </div>
          {feedPill}
        </div>
      )}

      {phone && feedBanner && <div className={cn('border-b px-3 py-3', RULE)}>{feedBanner}</div>}

      {quotes}

      {phone ? (
        <>
          <div className={cn('grid grid-cols-2 gap-x-3 border-b bg-canvas px-3 py-3', RULE)}>
            {qtyField}
            {productField}
          </div>
          <div className={cn('grid grid-cols-3 gap-x-3 gap-y-3 bg-canvas px-3 pt-3 pb-3', RULE)}>
            {exchangeField}
            {segmentField}
            {orderTypeField}
            <div className="col-span-3">{slPreset}</div>
            <div className="col-span-3">{targetPreset}</div>
          </div>
        </>
      ) : (
        <div
          className={cn(
            'flex flex-wrap items-end gap-x-4 gap-y-3 border-b bg-canvas px-4 py-3 xl:min-h-11 xl:items-center xl:gap-x-3 xl:py-1.5',
            RULE
          )}
        >
          {qtyField}
          <span className={SETTINGS_DIVIDER} />
          {productField}
          <span className={SETTINGS_DIVIDER} />
          {orderTypeField}
          <span className={SETTINGS_DIVIDER} />
          {slPreset}
          <span className={SETTINGS_DIVIDER} />
          {targetPreset}
        </div>
      )}

      {phone && (
        <div
          className={cn(
            'grid gap-2 border-y px-3 py-3',
            isSingle ? 'grid-cols-1' : 'grid-cols-2',
            RULE
          )}
        >
          {isSingle ? (
            singleSL
          ) : (
            <>
              {callSL}
              {putSL}
            </>
          )}
        </div>
      )}
      {phone && <div className={cn('border-b px-3 py-1', RULE)}>{chartsControl}</div>}

      {!phone && (
        <div className="grid grid-cols-3 bg-surface">
          <div className={cn('flex gap-2 border-r px-3 pt-3 pb-2 md:px-4', RULE)}>
            {orderButtons}
          </div>
          <div
            className={cn(
              'flex flex-col justify-between gap-2 border-r px-3 py-3 md:row-span-2 md:px-4 xl:row-span-1 xl:flex-row xl:pb-2',
              RULE
            )}
          >
            {closeAllButton}
            {cancelAllButton}
          </div>
          <div className="flex gap-2 px-3 pt-3 pb-2 md:px-4">{putButtons}</div>
          {slPlace === 'deck' && (
            <div className={cn('border-r px-3 pb-3 md:px-4', RULE)}>
              {isSingle ? singleSL : callSL}
            </div>
          )}
          {slPlace === 'deck' && <div className="px-3 pb-3 md:px-4">{!isSingle && putSL}</div>}
        </div>
      )}
      {!phone && (
        <div className={cn('border-b bg-surface px-4 pt-0.5 pb-2.5', RULE)}>
          <KeysHint text={keysText} />
        </div>
      )}
      {!phone && feedBanner && (
        <div className={cn('border-b bg-surface px-4 py-3', RULE)}>{feedBanner}</div>
      )}

      {/* Live charts (candles + volume + OHLC legend), shared timeframe. Charts
          are off by default and only mount when toggled on: off means no chart
          feed subscriptions. */}
      {showCharts && (
        <ScalpCharts
          phone={phone}
          interval={chartTf}
          panes={
            isSingle
              ? {
                  single: {
                    symbol: singleLeg?.symbol ?? '',
                    exchange: singleLeg?.exchange ?? '',
                    title: segment === 'EQUITY' ? 'Equity' : 'Futures',
                  },
                }
              : {
                  call: {
                    symbol: ceLeg?.symbol ?? '',
                    exchange: ceLeg?.exchange ?? '',
                    title: 'Call (CE)',
                  },
                  underlying: {
                    symbol: underlyingSym,
                    exchange: underlyingExch,
                    title: underlying || 'Underlying',
                  },
                  put: {
                    symbol: peLeg?.symbol ?? '',
                    exchange: peLeg?.exchange ?? '',
                    title: 'Put (PE)',
                  },
                }
          }
        />
      )}

      <ScalpBooks
        phone={phone}
        positionRows={positionRows}
        orders={scopedOrders}
        trades={scopedTrades}
        totals={totals}
        onRisk={(r) =>
          setSlDialogTarget({
            symbol: r.symbol,
            exchange: r.exchange,
            product: r.product,
            optionType: r.symbol.endsWith('PE') ? 'PE' : 'CE',
          })
        }
        onClose={doCloseRow}
      />

      {phone && (
        <div className="px-3 py-3">
          <KeysHint text={keysText} />
        </div>
      )}

      {/* The order dock: every order and flatten button stays under the thumb
          while the rest of the terminal scrolls above it. */}
      {phone && (
        <div
          data-order-dock
          className={cn(
            'sticky bottom-[calc(3.5rem+env(safe-area-inset-bottom))] z-20 flex flex-col gap-2 border-t bg-canvas px-3 pt-2 pb-3',
            RULE
          )}
        >
          {totals}
          <div className="grid grid-cols-2 gap-2">
            {orderButtons}
            {putButtons}
            {closeAllButton}
            {cancelAllButton}
          </div>
        </div>
      )}

      <SetSLDialog
        open={slDialogOpen}
        onOpenChange={(o) => {
          if (!o) setSlDialogTarget(null)
        }}
        leg={slDialogLeg}
        product={slDialogTarget?.product ?? product}
        side={slDialogSide}
        entryPrice={slDialogEntry}
        quantity={slDialogQty}
        ltp={slDialogTick?.ltp}
        existing={slDialogExisting}
        onSave={(sl: SLState) => setSL(sl)}
        onClear={
          slDialogExisting && slDialogTarget
            ? () =>
                clearSL(slDialogTarget.symbol, slDialogTarget.exchange, slDialogExisting.product)
            : undefined
        }
      />
    </div>
  )
}
