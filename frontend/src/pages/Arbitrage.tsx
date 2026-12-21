import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { type ArbitragePair, arbitrageApi } from '@/api/arbitrage'
import { type BasketOrderItem, tradingApi } from '@/api/trading'
import { BODY_ROW, CONTROL, HEAD_ROW, INSET, RULE, TRIGGER } from '@/components/options-b/ToolParts'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetTrigger } from '@/components/ui/sheet'
import { Switch } from '@/components/ui/switch'
import { useMarketDataContextOptional } from '@/contexts/MarketDataContext'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { TABLET_UP_QUERY } from '@/lib/breakpoints'
import { MarketDataManager, type SymbolData } from '@/lib/MarketDataManager'
import {
  extractSlicedErrorReply,
  formatSlicedOrderOutcome,
  planOrderSlices,
} from '@/lib/orderSlicing'
import { serverSentence } from '@/lib/serverSentence'
import { useAuthStore } from '@/stores/authStore'
import { showToast } from '@/utils/toast'

// Recompute the ranked table on a fixed cadence rather than on every tick so a
// large depth-subscription set (~hundreds of futures) does not thrash React.
const REFRESH_MS = 750
// A leg is considered "live" if its last tick arrived within this window.
const FRESH_MS = 6000

type Direction = 'SHORT_SPREAD' | 'LONG_SPREAD'

interface Quote {
  bid?: number
  ask?: number
  ltp?: number
  ts?: number
}

interface SpreadRow {
  pair: ArbitragePair
  near?: Quote
  far?: Quote
  nearMid?: number
  farMid?: number
  rawSpread?: number
  bestCredit?: number
  direction?: Direction
  spreadPct?: number
  fresh: boolean
  liquid: boolean
  hasData: boolean
}

function quoteKey(symbol: string, exchange: string): string {
  return `${exchange}:${symbol}`
}

function extractQuote(sd: SymbolData | undefined): Quote | undefined {
  if (!sd) return undefined
  const d = sd.data
  const rawBid = d.depth?.buy?.[0]?.price ?? d.bid_price
  const rawAsk = d.depth?.sell?.[0]?.price ?? d.ask_price
  return {
    bid: rawBid && rawBid > 0 ? rawBid : undefined,
    ask: rawAsk && rawAsk > 0 ? rawAsk : undefined,
    ltp: d.ltp && d.ltp > 0 ? d.ltp : undefined,
    ts: sd.lastUpdate,
  }
}

function midPrice(q?: Quote): number | undefined {
  if (!q) return undefined
  if (q.bid && q.ask) return (q.bid + q.ask) / 2
  return q.ltp
}

function roundToTick(price: number, tick?: number | null): number {
  if (!tick || tick <= 0) return Math.round(price * 100) / 100
  return Math.round(price / tick) * tick
}

function fmt(n: number | undefined, digits = 2): string {
  return n == null || Number.isNaN(n) ? '--' : n.toFixed(digits)
}

function computeRow(pair: ArbitragePair, quotes: Map<string, Quote>, now: number): SpreadRow {
  const near = quotes.get(quoteKey(pair.near.symbol, pair.near.exchange))
  const far = quotes.get(quoteKey(pair.far.symbol, pair.far.exchange))
  const nearMid = midPrice(near)
  const farMid = midPrice(far)

  // Executable credits (cash received) for the two ways to trade the spread.
  // SHORT spread: sell far @ bid, buy near @ ask.
  // LONG spread : buy far @ ask, sell near @ bid.
  let creditShort: number | undefined
  if (far?.bid != null && near?.ask != null) creditShort = far.bid - near.ask
  let creditLong: number | undefined
  if (near?.bid != null && far?.ask != null) creditLong = near.bid - far.ask

  let bestCredit: number | undefined
  let direction: Direction | undefined
  if (creditShort != null) {
    bestCredit = creditShort
    direction = 'SHORT_SPREAD'
  }
  if (creditLong != null && (bestCredit == null || creditLong > bestCredit)) {
    bestCredit = creditLong
    direction = 'LONG_SPREAD'
  }

  const spreadPct =
    bestCredit != null && nearMid && nearMid > 0 ? (bestCredit / nearMid) * 100 : undefined
  const rawSpread = farMid != null && nearMid != null ? farMid - nearMid : undefined

  const newest = Math.max(near?.ts ?? 0, far?.ts ?? 0)
  const fresh = newest > 0 && now - newest < FRESH_MS
  const liquid = Boolean(near?.bid && near?.ask && far?.bid && far?.ask)

  return {
    pair,
    near,
    far,
    nearMid,
    farMid,
    rawSpread,
    bestCredit,
    direction,
    spreadPct,
    fresh,
    liquid,
    hasData: spreadPct != null,
  }
}

function directionLabel(dir: Direction): string {
  return dir === 'SHORT_SPREAD' ? 'Sell far / Buy near' : 'Buy far / Sell near'
}

export default function Arbitrage() {
  const context = useMarketDataContextOptional()
  const managerRef = useRef<MarketDataManager>(context?.manager ?? MarketDataManager.getInstance())
  const { apiKey } = useAuthStore()

  const [pairs, setPairs] = useState<ArbitragePair[]>([])
  const [symbols, setSymbols] = useState<Array<{ symbol: string; exchange: string }>>([])
  const [loading, setLoading] = useState(true)
  const [universeError, setUniverseError] = useState<string | null>(null)
  const [generatedAt, setGeneratedAt] = useState<string>('')

  const [conn, setConn] = useState({
    isConnected: false,
    isAuthenticated: false,
    isFallbackMode: false,
  })
  const [allRows, setAllRows] = useState<SpreadRow[]>([])

  // Filters
  const [exchangeFilter, setExchangeFilter] = useState('ALL')
  const [typeFilter, setTypeFilter] = useState('ALL')
  const [minSpread, setMinSpread] = useState('')
  const [search, setSearch] = useState('')
  const [onlyLiquid, setOnlyLiquid] = useState(false)
  // From 768 the filters sit in a band and the pairs in a table; a phone gets
  // a Filters sheet and one list row per pair.
  const wide = useMediaQuery(TABLET_UP_QUERY)
  const [filtersOpen, setFiltersOpen] = useState(false)

  // Live tick store (ref to avoid re-rendering on every tick)
  const quotesRef = useRef<Map<string, Quote>>(new Map())
  const pairsRef = useRef<ArbitragePair[]>([])

  useEffect(() => {
    pairsRef.current = pairs
  }, [pairs])

  const loadUniverse = useCallback(async () => {
    setLoading(true)
    setUniverseError(null)
    try {
      const res = await arbitrageApi.getUniverse(['NFO', 'MCX'])
      if (res.status === 'success' && res.data) {
        setPairs(res.data.pairs)
        setSymbols(res.data.symbols)
        setGeneratedAt(res.data.generated_at)
      } else {
        setUniverseError(res.message || 'Failed to load arbitrage universe')
      }
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Failed to load arbitrage universe'
      setUniverseError(message)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    loadUniverse()
  }, [loadUniverse])

  // Subscribe to all leg symbols in Depth mode for live bid/ask.
  // Re-subscribes only when the symbol set changes; managerRef/quotesRef are stable refs.
  // react-doctor-disable-next-line react-doctor/effect-needs-cleanup -- the returned cleanup releases the state listener and every subscribe handle
  useEffect(() => {
    if (symbols.length === 0) return

    const manager = managerRef.current
    manager.setAutoReconnect(true)
    manager.connect()

    const stateUnsub = manager.addStateListener((s) => {
      setConn({
        isConnected: s.isConnected,
        isAuthenticated: s.isAuthenticated,
        isFallbackMode: s.isFallbackMode,
      })
    })

    const unsubs: Array<() => void> = []
    for (const { symbol, exchange } of symbols) {
      const key = quoteKey(symbol, exchange)
      const unsub = manager.subscribe(symbol, exchange, 'Depth', (data: SymbolData) => {
        const q = extractQuote(data)
        if (q) quotesRef.current.set(key, q)
      })
      unsubs.push(unsub)
      const cached = manager.getCachedData(symbol, exchange)
      if (cached) {
        const q = extractQuote(cached)
        if (q) quotesRef.current.set(key, q)
      }
    }

    return () => {
      stateUnsub()
      unsubs.forEach((u) => u())
    }
  }, [symbols])

  // Throttled recompute of the ranked table.
  useEffect(() => {
    const id = setInterval(() => {
      const now = Date.now()
      const rows = pairsRef.current.map((p) => computeRow(p, quotesRef.current, now))
      rows.sort((a, b) => {
        if (a.spreadPct == null && b.spreadPct == null) return 0
        if (a.spreadPct == null) return 1
        if (b.spreadPct == null) return -1
        return b.spreadPct - a.spreadPct
      })
      setAllRows(rows)
    }, REFRESH_MS)
    return () => clearInterval(id)
  }, [])

  const exchanges = useMemo(() => Array.from(new Set(pairs.map((p) => p.exchange))).sort(), [pairs])

  const visibleRows = useMemo(() => {
    const min = minSpread.trim() === '' ? null : Number.parseFloat(minSpread)
    const q = search.trim().toUpperCase()
    return allRows.filter((r) => {
      if (exchangeFilter !== 'ALL' && r.pair.exchange !== exchangeFilter) return false
      if (typeFilter !== 'ALL' && r.pair.type !== typeFilter) return false
      if (onlyLiquid && !r.liquid) return false
      if (q && !r.pair.underlying.toUpperCase().includes(q)) return false
      if (min != null && !Number.isNaN(min)) {
        if (r.spreadPct == null || r.spreadPct < min) return false
      }
      return true
    })
  }, [allRows, exchangeFilter, typeFilter, minSpread, search, onlyLiquid])

  // ---- Trade dialog state ----
  const [tradeRow, setTradeRow] = useState<SpreadRow | null>(null)
  const [tradeDir, setTradeDir] = useState<Direction>('SHORT_SPREAD')
  const [lots, setLots] = useState('1')
  const [pricetype, setPricetype] = useState<'LIMIT' | 'MARKET'>('LIMIT')
  const [product, setProduct] = useState<'NRML' | 'MIS'>('NRML')
  const [nearPrice, setNearPrice] = useState('')
  const [farPrice, setFarPrice] = useState('')
  const [submitting, setSubmitting] = useState(false)

  const defaultLegPrice = useCallback(
    (q: Quote | undefined, action: 'BUY' | 'SELL', tick?: number | null): string => {
      if (!q) return ''
      const raw = action === 'SELL' ? q.bid : q.ask
      const fallback = q.ltp
      const price = raw ?? fallback
      if (price == null) return ''
      return String(roundToTick(price, tick))
    },
    []
  )

  const prefillPrices = useCallback(
    (row: SpreadRow, dir: Direction) => {
      const near = quotesRef.current.get(quoteKey(row.pair.near.symbol, row.pair.near.exchange))
      const far = quotesRef.current.get(quoteKey(row.pair.far.symbol, row.pair.far.exchange))
      const farAction: 'BUY' | 'SELL' = dir === 'SHORT_SPREAD' ? 'SELL' : 'BUY'
      const nearAction: 'BUY' | 'SELL' = dir === 'SHORT_SPREAD' ? 'BUY' : 'SELL'
      setNearPrice(defaultLegPrice(near, nearAction, row.pair.near.tick_size))
      setFarPrice(defaultLegPrice(far, farAction, row.pair.far.tick_size))
    },
    [defaultLegPrice]
  )

  const openTrade = useCallback(
    (row: SpreadRow) => {
      const dir = row.direction ?? 'SHORT_SPREAD'
      setTradeRow(row)
      setTradeDir(dir)
      setLots('1')
      setPricetype('LIMIT')
      setProduct('NRML')
      prefillPrices(row, dir)
    },
    [prefillPrices]
  )

  const onChangeDir = useCallback(
    (dir: Direction) => {
      setTradeDir(dir)
      if (tradeRow) prefillPrices(tradeRow, dir)
    },
    [tradeRow, prefillPrices]
  )

  const submitTrade = useCallback(async () => {
    if (!tradeRow) return
    if (!apiKey) {
      showToast.error('API key not found. Generate one at /apikey')
      return
    }
    const lotsN = Number.parseInt(lots, 10)
    if (!Number.isInteger(lotsN) || lotsN < 1) {
      showToast.error('Lots must be a positive whole number')
      return
    }
    const { near, far } = tradeRow.pair
    const nearLot = near.lotsize ?? 0
    const farLot = far.lotsize ?? 0
    if (nearLot <= 0 || farLot <= 0) {
      showToast.error('Missing lot size for one of the legs')
      return
    }

    const farAction: 'BUY' | 'SELL' = tradeDir === 'SHORT_SPREAD' ? 'SELL' : 'BUY'
    const nearAction: 'BUY' | 'SELL' = tradeDir === 'SHORT_SPREAD' ? 'BUY' : 'SELL'

    let nearPx = 0
    let farPx = 0
    if (pricetype === 'LIMIT') {
      nearPx = Number.parseFloat(nearPrice)
      farPx = Number.parseFloat(farPrice)
      if (!(nearPx > 0) || !(farPx > 0)) {
        showToast.error('Enter valid limit prices for both legs')
        return
      }
    }

    const buildLeg = (
      symbol: string,
      exchange: string,
      action: 'BUY' | 'SELL',
      qty: number,
      price: number
    ): BasketOrderItem => {
      const leg: BasketOrderItem = {
        symbol,
        exchange,
        action,
        quantity: qty,
        pricetype,
        product,
        trigger_price: 0,
        disclosed_quantity: 0,
      }
      if (pricetype === 'LIMIT') leg.price = price
      return leg
    }

    const orders: BasketOrderItem[] = [
      buildLeg(near.symbol, near.exchange, nearAction, lotsN * nearLot, nearPx),
      buildLeg(far.symbol, far.exchange, farAction, lotsN * farLot, farPx),
    ]

    setSubmitting(true)
    try {
      const res = await tradingApi.placeBasketOrder(apiKey, 'calendar_arbitrage', orders)
      const outcome = formatSlicedOrderOutcome(res)
      if (res.status === 'success') {
        const ok = (res.results || []).filter((r) => r.status === 'success').length
        const modeNote = res.mode === 'analyze' ? ' (analyzer)' : ''
        const sliceNote =
          outcome.orderIds.length > orders.length ? ` (${outcome.orderIds.length} slices)` : ''
        showToast.success(
          `Spread order placed: ${ok}/${orders.length} legs${sliceNote}${modeNote}`,
          'orders'
        )
        setTradeRow(null)
      } else if (res.status === 'partial') {
        showToast.warning(outcome.message, 'orders')
        setTradeRow(null)
      } else {
        showToast.error(outcome.message, 'orders')
      }
    } catch (err) {
      const sliced = extractSlicedErrorReply(err)
      if (sliced) {
        const outcome = formatSlicedOrderOutcome(sliced)
        if (outcome.kind === 'partial') {
          showToast.warning(outcome.message, 'orders')
          setTradeRow(null)
        } else {
          showToast.error(outcome.message, 'orders')
        }
      } else {
        const message = err instanceof Error ? err.message : 'Failed to place spread order'
        showToast.error(serverSentence(err, message), 'orders')
      }
    } finally {
      setSubmitting(false)
    }
  }, [tradeRow, tradeDir, apiKey, lots, pricetype, product, nearPrice, farPrice])

  const meta = `${visibleRows.length} of ${pairs.length} pairs${
    generatedAt ? ` · universe ${new Date(generatedAt).toLocaleTimeString()}` : ''
  }`

  // The five filters: inline in a band from 768, in a bottom sheet on a phone.
  const filterControls = (
    <>
      <div className="flex flex-col gap-1.5 md:flex-row md:items-center md:gap-2">
        <Label className="text-xs font-normal text-text-2">Exchange</Label>
        <Select value={exchangeFilter} onValueChange={setExchangeFilter}>
          <SelectTrigger className={`w-full font-mono md:w-24 ${TRIGGER}`}>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="ALL">All</SelectItem>
            {exchanges.map((ex) => (
              <SelectItem key={ex} value={ex} className="font-mono">
                {ex}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>

      <div className="flex flex-col gap-1.5 md:flex-row md:items-center md:gap-2">
        <Label className="text-xs font-normal text-text-2">Pair type</Label>
        <Select value={typeFilter} onValueChange={setTypeFilter}>
          <SelectTrigger className={`w-full md:w-36 ${TRIGGER}`}>
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="ALL">All</SelectItem>
            <SelectItem value="near-next">Near vs Next</SelectItem>
            <SelectItem value="near-third">Near vs Third</SelectItem>
          </SelectContent>
        </Select>
      </div>

      <div className="flex flex-col gap-1.5 md:flex-row md:items-center md:gap-2">
        <Label className="text-xs font-normal text-text-2">Min spread %</Label>
        <Input
          type="number"
          inputMode="decimal"
          step="0.05"
          placeholder="e.g. 0.5"
          value={minSpread}
          onChange={(e) => setMinSpread(e.target.value)}
          className={`text-right font-mono md:w-28 ${CONTROL}`}
        />
      </div>

      <div className="flex flex-col gap-1.5 md:flex-row md:items-center md:gap-2">
        <Label className="text-xs font-normal text-text-2">Underlying</Label>
        <Input
          placeholder="Search e.g. NIFTY"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          className={`md:w-44 ${CONTROL}`}
        />
      </div>

      <div className="flex min-h-11 items-center gap-2 md:min-h-0">
        <Switch id="only-liquid" checked={onlyLiquid} onCheckedChange={setOnlyLiquid} />
        <Label htmlFor="only-liquid" className="cursor-pointer font-normal">
          Two-sided quotes only
        </Label>
      </div>
    </>
  )

  return (
    <div data-page-flush className="flex flex-col">
      <h1 className="sr-only">Arbitrage</h1>

      {/* Page band: what the scanner does, the feed, and the universe */}
      <div
        className={`flex flex-col gap-2 border-b border-line py-3 md:min-h-14 md:flex-row md:items-center md:justify-between md:gap-4 md:py-2 ${INSET} ${RULE}`}
      >
        <p className="text-sm text-text-2">
          Realtime futures calendar-spread scanner (NFO &amp; MCX). Ranks near-vs-next and
          near-vs-third month pairs by executable bid/ask spread.
        </p>
        <div className="flex shrink-0 items-center justify-between gap-2 md:justify-end">
          <FeedState
            fallback={conn.isFallbackMode}
            authenticated={conn.isAuthenticated}
            connected={conn.isConnected}
          />
          <Button variant="secondary" onClick={loadUniverse} disabled={loading} className={CONTROL}>
            {loading ? 'Loading…' : 'Refresh universe'}
          </Button>
        </div>
      </div>

      {wide && (
        <div
          className={`flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-line py-2 ${INSET} ${RULE}`}
        >
          <h2 className="text-xs leading-4 font-medium tracking-[0.06em] text-text-2 uppercase font-stretch-[90%]">
            Filters
          </h2>
          {filterControls}
        </div>
      )}

      <section className="flex flex-col">
        <div
          className={`flex min-h-10 items-center justify-between gap-3 border-b border-line py-1.5 ${INSET} ${RULE}`}
        >
          <div className="flex min-w-0 flex-col md:flex-row md:items-baseline md:gap-3">
            <h2 className="text-sm leading-5 font-semibold text-foreground">Opportunities</h2>
            <span className="font-mono text-xs text-text-2 md:hidden">{meta}</span>
          </div>
          <span className="hidden font-mono text-xs text-text-2 md:inline">{meta}</span>
          {!wide && (
            <Sheet open={filtersOpen} onOpenChange={setFiltersOpen}>
              <SheetTrigger asChild>
                <Button variant="outline" className="h-11 shrink-0">
                  Filters
                </Button>
              </SheetTrigger>
              <SheetContent side="bottom" aria-describedby={undefined} className="gap-0">
                <SheetHeader>
                  <SheetTitle>Filters</SheetTitle>
                </SheetHeader>
                <div className="flex flex-col gap-4 px-4 pb-4">{filterControls}</div>
              </SheetContent>
            </Sheet>
          )}
        </div>

        <Opportunities
          universeError={universeError}
          loading={loading}
          rows={visibleRows}
          wide={wide}
          onTrade={openTrade}
        />
      </section>

      <Dialog open={tradeRow !== null} onOpenChange={(o) => !o && setTradeRow(null)}>
        {/* A bottom sheet on a phone, a centred dialog from 640 */}
        <DialogContent className="max-h-[90dvh] overflow-y-auto sm:max-w-lg max-sm:top-auto max-sm:bottom-0 max-sm:max-w-full max-sm:translate-y-0 max-sm:rounded-b-none max-sm:pb-[calc(1.25rem+env(safe-area-inset-bottom))]">
          <DialogHeader>
            <DialogTitle>
              {tradeRow ? `${tradeRow.pair.underlying} calendar spread` : 'Spread order'}
            </DialogTitle>
            <DialogDescription>
              Two-leg basket order. BUY leg is executed before the SELL leg for margin efficiency.
            </DialogDescription>
          </DialogHeader>

          {tradeRow && (
            <div className="space-y-4">
              <div className="space-y-1.5">
                <Label>Direction</Label>
                <Select value={tradeDir} onValueChange={(v) => onChangeDir(v as Direction)}>
                  <SelectTrigger className={`w-full ${TRIGGER}`}>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="SHORT_SPREAD">
                      Sell far / Buy near (capture far premium)
                    </SelectItem>
                    <SelectItem value="LONG_SPREAD">Buy far / Sell near</SelectItem>
                  </SelectContent>
                </Select>
              </div>

              <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
                <div className="space-y-1.5">
                  <Label>Lots</Label>
                  <Input
                    type="number"
                    min="1"
                    step="1"
                    value={lots}
                    onChange={(e) => setLots(e.target.value)}
                    className={`text-right font-mono ${CONTROL}`}
                  />
                </div>
                <div className="space-y-1.5">
                  <Label>Price type</Label>
                  <Select
                    value={pricetype}
                    onValueChange={(v) => {
                      setPricetype(v as 'LIMIT' | 'MARKET')
                      if (tradeRow) prefillPrices(tradeRow, tradeDir)
                    }}
                  >
                    <SelectTrigger className={`w-full font-mono ${TRIGGER}`}>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="LIMIT" className="font-mono">
                        LIMIT
                      </SelectItem>
                      <SelectItem value="MARKET" className="font-mono">
                        MARKET
                      </SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                <div className="col-span-2 space-y-1.5 sm:col-span-1">
                  <Label>Product</Label>
                  <Select value={product} onValueChange={(v) => setProduct(v as 'NRML' | 'MIS')}>
                    <SelectTrigger className={`w-full font-mono ${TRIGGER}`}>
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="NRML" className="font-mono">
                        NRML
                      </SelectItem>
                      <SelectItem value="MIS" className="font-mono">
                        MIS
                      </SelectItem>
                    </SelectContent>
                  </Select>
                </div>
              </div>

              {(() => {
                const farAction = tradeDir === 'SHORT_SPREAD' ? 'SELL' : 'BUY'
                const nearAction = tradeDir === 'SHORT_SPREAD' ? 'BUY' : 'SELL'
                const lotsN = Number.parseInt(lots, 10)
                const nearLot = tradeRow.pair.near.lotsize ?? 0
                const farLot = tradeRow.pair.far.lotsize ?? 0
                const nearQty = Number.isInteger(lotsN) && lotsN > 0 ? lotsN * nearLot : 0
                const farQty = Number.isInteger(lotsN) && lotsN > 0 ? lotsN * farLot : 0
                const nearSlice = planOrderSlices(
                  nearQty,
                  nearLot,
                  tradeRow.pair.near.freeze_qty ?? 0
                )
                const farSlice = planOrderSlices(farQty, farLot, tradeRow.pair.far.freeze_qty ?? 0)
                return (
                  <div className="space-y-2 rounded-md border border-line bg-surface p-3 text-sm">
                    <div className="flex items-center justify-between gap-2">
                      <span className="flex min-w-0 items-center font-medium">
                        <SideTag side={nearAction} />
                        <span className="min-w-0 font-mono [overflow-wrap:anywhere]">
                          {tradeRow.pair.near.symbol}
                        </span>
                      </span>
                      <span className="shrink-0 font-mono text-text-2">
                        {nearQty} ({lots || '0'}×{nearLot})
                        {nearSlice.isSliced && (
                          <span className="ml-1.5 text-info">
                            ({nearSlice.slices} slices, max {nearSlice.effectiveCap})
                          </span>
                        )}
                      </span>
                    </div>
                    {pricetype === 'LIMIT' && (
                      <Input
                        type="number"
                        step={tradeRow.pair.near.tick_size || 0.05}
                        value={nearPrice}
                        onChange={(e) => setNearPrice(e.target.value)}
                        placeholder="Near leg limit price"
                        className={`text-right font-mono ${CONTROL}`}
                      />
                    )}
                    <div className="flex items-center justify-between gap-2 pt-1">
                      <span className="flex min-w-0 items-center font-medium">
                        <SideTag side={farAction} />
                        <span className="min-w-0 font-mono [overflow-wrap:anywhere]">
                          {tradeRow.pair.far.symbol}
                        </span>
                      </span>
                      <span className="shrink-0 font-mono text-text-2">
                        {farQty} ({lots || '0'}×{farLot})
                        {farSlice.isSliced && (
                          <span className="ml-1.5 text-info">
                            ({farSlice.slices} slices, max {farSlice.effectiveCap})
                          </span>
                        )}
                      </span>
                    </div>
                    {pricetype === 'LIMIT' && (
                      <Input
                        type="number"
                        step={tradeRow.pair.far.tick_size || 0.05}
                        value={farPrice}
                        onChange={(e) => setFarPrice(e.target.value)}
                        placeholder="Far leg limit price"
                        className={`text-right font-mono ${CONTROL}`}
                      />
                    )}
                    <div className="pt-1 text-xs text-text-2">
                      Executable net <span className="font-mono">{fmt(tradeRow.bestCredit)}</span> ·{' '}
                      <span className="font-mono">
                        {tradeRow.spreadPct == null ? '--' : `${tradeRow.spreadPct.toFixed(2)}%`}
                      </span>{' '}
                      of near mid
                    </div>
                  </div>
                )
              })()}
            </div>
          )}

          <DialogFooter>
            <Button
              variant="secondary"
              onClick={() => setTradeRow(null)}
              disabled={submitting}
              className={CONTROL}
            >
              Cancel
            </Button>
            <Button onClick={submitTrade} disabled={submitting} className={CONTROL}>
              {submitting ? 'Placing…' : 'Place spread order'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}

function spreadTone(row: SpreadRow): string {
  return row.spreadPct == null ? 'text-text-3' : row.spreadPct > 0 ? 'text-profit' : 'text-loss'
}

function spreadText(row: SpreadRow): string {
  return row.spreadPct == null ? '--' : `${row.spreadPct.toFixed(2)}%`
}

/** Whether a pair's legs ticked lately: the profit dot when live, text 3 when stale. */
function FreshDot({ fresh }: { fresh: boolean }) {
  return (
    <span
      className={`inline-block size-1.5 shrink-0 rounded-full ${fresh ? 'bg-profit' : 'bg-text-3'}`}
      title={fresh ? 'Live' : 'Stale / no recent tick'}
    />
  )
}

/** The pairs as a table from 768 and as list rows on a phone, or the state that stands in for them. */
function Opportunities({
  universeError,
  loading,
  rows,
  wide,
  onTrade,
}: {
  universeError: string | null
  loading: boolean
  rows: SpreadRow[]
  wide: boolean
  onTrade: (row: SpreadRow) => void
}) {
  return universeError ? (
    <div className="py-8 text-center text-sm text-loss">{universeError}</div>
  ) : loading ? (
    <div className="py-8 text-center text-sm text-text-2">Loading futures universe…</div>
  ) : rows.length === 0 ? (
    <div className="py-8 text-center text-sm text-text-2">
      No pairs match the current filters (or no live quotes yet).
    </div>
  ) : wide ? (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead className="bg-raised">
          <tr className={HEAD_ROW}>
            <th className="w-10">#</th>
            <th>Underlying</th>
            <th>Exch</th>
            <th>Type</th>
            <th>Near (bid/ask)</th>
            <th>Far (bid/ask)</th>
            <th className="text-right">Net</th>
            <th className="text-right">Spread %</th>
            <th>Direction</th>
            <th className="text-right">Trade</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row, idx) => (
            <PairRow key={row.pair.id} row={row} rank={idx + 1} onTrade={onTrade} />
          ))}
        </tbody>
      </table>
    </div>
  ) : (
    <ul>
      {rows.map((row) => (
        <PairItem key={row.pair.id} row={row} onTrade={onTrade} />
      ))}
    </ul>
  )
}

/** One pair as a table row, from 768. */
function PairRow({
  row,
  rank,
  onTrade,
}: {
  row: SpreadRow
  rank: number
  onTrade: (row: SpreadRow) => void
}) {
  return (
    <tr className={`${BODY_ROW} hover:bg-raised [&>td]:h-11 [&>td]:py-1`}>
      <td className="font-mono text-text-2">{rank}</td>
      <td className="font-medium">
        <div className="flex items-center gap-1.5">
          <FreshDot fresh={row.fresh} />
          {row.pair.underlying}
        </div>
      </td>
      <td>
        <Badge variant="secondary" className="font-mono">
          {row.pair.exchange}
        </Badge>
      </td>
      <td>
        <Badge variant="outline" className="font-normal">
          {row.pair.type === 'near-next' ? 'Next' : 'Third'}
        </Badge>
      </td>
      <td className="font-mono">
        <div className="text-xs text-text-3">{row.pair.near.expiry}</div>
        {fmt(row.near?.bid)} / {fmt(row.near?.ask)}
      </td>
      <td className="font-mono">
        <div className="text-xs text-text-3">{row.pair.far.expiry}</div>
        {fmt(row.far?.bid)} / {fmt(row.far?.ask)}
      </td>
      <td className="text-right font-mono">{fmt(row.bestCredit)}</td>
      <td className={`text-right font-mono font-semibold ${spreadTone(row)}`}>{spreadText(row)}</td>
      <td className="text-xs text-text-2">
        {row.direction ? directionLabel(row.direction) : '--'}
      </td>
      <td className="text-right">
        <Button
          size="sm"
          variant="outline"
          className="h-9 xl:h-7"
          disabled={!row.hasData}
          onClick={() => onTrade(row)}
        >
          Trade
        </Button>
      </td>
    </tr>
  )
}

/** One pair as a list row on a phone: the tags and spread, the legs and net, and Trade. */
function PairItem({ row, onTrade }: { row: SpreadRow; onTrade: (row: SpreadRow) => void }) {
  return (
    <li
      className={`grid grid-cols-[minmax(0,1fr)_auto] gap-x-3 gap-y-1 border-b border-grid py-3 text-sm ${INSET}`}
    >
      <div className="flex min-w-0 items-center gap-1.5">
        <FreshDot fresh={row.fresh} />
        <span className="min-w-0 font-medium [overflow-wrap:anywhere]">{row.pair.underlying}</span>
        <Badge variant="outline" className="font-normal">
          {row.pair.type === 'near-next' ? 'Next' : 'Third'}
        </Badge>
        <Badge variant="secondary" className="font-mono">
          {row.pair.exchange}
        </Badge>
      </div>
      <span className={`text-right font-mono font-semibold ${spreadTone(row)}`}>
        {spreadText(row)}
      </span>
      <dl className="grid min-w-0 grid-cols-[auto_minmax(0,1fr)] gap-x-2 gap-y-0.5 text-xs">
        <dt className="text-text-2">Near</dt>
        <dd className="font-mono break-words">
          <span className="text-text-2">{row.pair.near.expiry}</span> {fmt(row.near?.bid)} /{' '}
          {fmt(row.near?.ask)}
        </dd>
        <dt className="text-text-2">Far</dt>
        <dd className="font-mono break-words">
          <span className="text-text-2">{row.pair.far.expiry}</span> {fmt(row.far?.bid)} /{' '}
          {fmt(row.far?.ask)}
        </dd>
        <dt className="text-text-2">Net</dt>
        <dd>
          <span className="font-mono">{fmt(row.bestCredit)}</span>{' '}
          <span className="text-text-2">
            {row.direction ? directionLabel(row.direction) : '--'}
          </span>
        </dd>
      </dl>
      <Button
        variant="outline"
        className="h-11 self-center"
        disabled={!row.hasData}
        onClick={() => onTrade(row)}
      >
        Trade
      </Button>
    </li>
  )
}

/** The feed's state as a tag: the first of REST fallback, Live, Authenticating and Connecting that holds. */
function FeedState({
  fallback,
  authenticated,
  connected,
}: {
  fallback: boolean
  authenticated: boolean
  connected: boolean
}) {
  if (fallback) return <FeedTag dot="bg-warning">REST fallback (after-hours)</FeedTag>
  if (authenticated) return <FeedTag dot="bg-profit">Live</FeedTag>
  if (connected) return <FeedTag dot="bg-text-2">Authenticating…</FeedTag>
  return <FeedTag dot="bg-text-3">Connecting…</FeedTag>
}

/** The feed's state as an outline tag, its dot carrying the tone. */
function FeedTag({ dot, children }: { dot: string; children: ReactNode }) {
  return (
    <Badge variant="outline" className="gap-1.5 font-normal text-foreground">
      <span aria-hidden="true" className={`size-1.5 shrink-0 rounded-full ${dot}`} />
      {children}
    </Badge>
  )
}

/** A leg's side as a solid tag: BUY in the buy colour, SELL in the sell colour. */
function SideTag({ side }: { side: 'BUY' | 'SELL' }) {
  return (
    <Badge
      variant={side === 'BUY' ? 'buy' : 'sell'}
      className={`mr-2 font-mono ${side === 'BUY' ? 'bg-buy' : 'bg-sell'} text-on-fill`}
    >
      {side}
    </Badge>
  )
}
