/**
 * The option chain picker on the right of the charting terminal.
 *
 * Click a leg and it charts, which is the whole point: getting from "what is
 * the 24800 call doing" to a chart of it currently means leaving the terminal
 * for /tools and coming back with a symbol to paste.
 *
 * Greeks come from the same request as the prices. get_option_chain inverts
 * Black-76 over the quotes it has already fetched, so implied volatility and
 * delta cost no extra broker call, which is why the metric switch can offer
 * them beside LTP and OI without making the panel any slower.
 *
 * Colour polarity and moneyness shading deliberately match
 * pages/OptionChain.tsx: it is the same product showing the same chain, and a
 * user with both open must not have to read one of them backwards.
 *
 * Bar ANCHORING deliberately differs. The reference grows its bars inward
 * from the outer edges, which it can afford across a full page. In a 340px
 * panel that puts the number at one edge and its bar at the other, so here
 * both grow outward from the strike instead, keeping each value beside the
 * strike it belongs to.
 */

// The engine has no up-and-down chevron, so that one glyph comes from the app's set.
import { ChevronsUpDown } from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { scalpingApi } from '@/api/scalping'
import { Button } from '@/components/ui/button'
import {
  Command,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from '@/components/ui/command'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { useMarketStatus } from '@/hooks/useMarketStatus'
import { useOptionChainLive } from '@/hooks/useOptionChainLive'
import { putCallRatio } from '@/lib/putCallRatio'
import { formatRatio } from '@/lib/trading/format'
import { ChromeIcon } from '@/lib/trading/glyphs'
import { needsPreviousClose } from '@/lib/trading/previousClose'
import type { SearchRow } from '@/lib/trading/terminal'
import { cn } from '@/lib/utils'
import type { OptionData } from '@/types/option-chain'
import { PlaceOrderDialog } from './PlaceOrderDialog'
import { PANEL_HEADER, PanelShell } from './panelShell'
import { TB_HIT } from './toolbarStyles'

/** Survives a reload so the panel reopens on the contract the user was watching. */
const PREFS_KEY = 'oa-trading-optionchain'

/** Derivative segments that carry an option chain. */
const EXCHANGES = ['NFO', 'BFO', 'MCX', 'CDS'] as const
type Exchange = (typeof EXCHANGES)[number]

/**
 * What the two side columns show.
 *
 * LTP is the default because it is what a chart click is about. Everything
 * else rides along in the same response, so offering it costs nothing: the
 * service inverts Black-76 over the quotes it has already fetched and returns
 * the whole Greek set with the prices, in one broker call.
 *
 * `dp` is per metric because the magnitudes are nothing alike. Gamma for an
 * index option is around 0.0019, so at the two decimals that suit delta and
 * theta every strike on the board would read 0.00.
 *
 * `symbol` is the notation the instrument is actually discussed in. A trader
 * reads a column of deltas under a bare capital delta without being told; the
 * name is kept beside it in the picker so nothing depends on recognising it.
 * Sigma for implied volatility, and vega keeps a Latin V because it is not a
 * Greek letter at all, whatever the family is called.
 */
const METRICS = [
  { id: 'ltp', label: 'LTP', symbol: 'LTP', group: 'Price', dp: 2 },
  { id: 'oi', label: 'OI', symbol: 'OI', group: 'Price', dp: 0 },
  { id: 'volume', label: 'Volume', symbol: 'Vol', group: 'Price', dp: 0 },
  { id: 'iv', label: 'IV', symbol: 'σ', group: 'Greeks', dp: 1 },
  { id: 'delta', label: 'Delta', symbol: 'Δ', group: 'Greeks', dp: 2 },
  { id: 'gamma', label: 'Gamma', symbol: 'Γ', group: 'Greeks', dp: 4 },
  { id: 'theta', label: 'Theta', symbol: 'Θ', group: 'Greeks', dp: 2 },
  { id: 'vega', label: 'Vega', symbol: 'V', group: 'Greeks', dp: 2 },
] as const
type Metric = (typeof METRICS)[number]['id']

/** The order the picker lists them in, so the groups stay together. */
const METRIC_GROUPS = ['Price', 'Greeks'] as const

/** Strikes either side of ATM. Twenty rows is about one panel-height of scroll. */
const STRIKE_COUNT = 10

/** The row and its column header share this, so the two cannot drift apart. */
const ROW_GRID = 'grid grid-cols-[1fr_64px_1fr]'

/** A panel hairline: solid in Live, dashed in Analyzer. */
const RULE = 'border-line [--tw-border-style:var(--rule-style)]'

/** A column label. */
const MICRO =
  'text-xs leading-4 font-medium tracking-[0.06em] text-text-3 uppercase font-stretch-[90%]'

/** A caption under the chain: where its numbers came from. */
const CAPTION = 'shrink-0 border-t px-3 py-1.5 text-xs leading-4'

interface Props {
  apiKey: string
  /** Charts the leg that was clicked, in whichever pane was last touched. */
  onPick(row: SearchRow): void
  /**
   * The focused pane's instrument as `EXCHANGE:SYMBOL`, so the leg currently
   * on the chart is marked. The watchlist has always had this; without it
   * here, charting a leg gave no confirmation that anything had happened.
   */
  activeSymbol?: string | null
}

interface Prefs {
  exchange: Exchange
  underlying: string
  expiry: string
}

function readPrefs(): Prefs {
  try {
    const saved = JSON.parse(localStorage.getItem(PREFS_KEY) || '{}')
    return {
      exchange: EXCHANGES.includes(saved.exchange) ? saved.exchange : 'NFO',
      underlying: typeof saved.underlying === 'string' ? saved.underlying : 'NIFTY',
      expiry: typeof saved.expiry === 'string' ? saved.expiry : '',
    }
  } catch {
    return { exchange: 'NFO', underlying: 'NIFTY', expiry: '' }
  }
}

/** Lakhs and crores: OI in raw units does not fit a 64px column. */
function compact(value: number | undefined): string {
  if (typeof value !== 'number' || !Number.isFinite(value) || value === 0) return '--'
  if (value >= 1e7) return `${(value / 1e7).toFixed(2)}Cr`
  if (value >= 1e5) return `${(value / 1e5).toFixed(2)}L`
  if (value >= 1e3) return `${(value / 1e3).toFixed(1)}K`
  return String(Math.round(value))
}

/**
 * One leg's value for the selected metric.
 *
 * Everything unavailable renders as `--` rather than a zero. A leg with no
 * quote cannot be inverted, nor can one past its expiry cut-off, and printing
 * 0.00 would read as a real measurement of zero volatility or zero
 * sensitivity. That distinction is the whole reason to show Greeks at all.
 */
function metricOf(leg: OptionData | null, metric: Metric): string {
  if (!leg) return '--'

  if (metric === 'ltp') return leg.ltp > 0 ? leg.ltp.toFixed(2) : '--'
  if (metric === 'oi') return compact(leg.oi)
  if (metric === 'volume') return compact(leg.volume)

  const dp = METRICS.find((m) => m.id === metric)?.dp ?? 2
  const value =
    metric === 'iv'
      ? leg.implied_volatility
      : metric === 'delta'
        ? leg.delta
        : metric === 'gamma'
          ? leg.gamma
          : metric === 'theta'
            ? leg.theta
            : leg.vega

  if (typeof value !== 'number' || !Number.isFinite(value)) return '--'
  return metric === 'iv' ? `${value.toFixed(dp)}%` : value.toFixed(dp)
}

/**
 * Buy and sell pills for one leg.
 *
 * They sit immediately beside the value, not at the panel's outer edge. The
 * value is what the trader is reading and what they are acting on, so putting
 * the controls an inch away across empty cell made the pair read as unrelated.
 *
 * Laid out in flow rather than absolutely positioned, so they hold their space
 * while hidden: revealing them on hover cannot shift the number the pointer is
 * aimed at. Nothing is ever covered to make room either, which is the failure
 * mode a hover control usually has in a column this narrow. A screen with no
 * hover shows them all the time, since nothing there would reveal them.
 *
 * Sides, not outcomes: buy and sell take the side colours the order ticket
 * uses, which are neither the call nor the put colour of this table.
 */
function OrderPills({
  leg,
  onOrder,
}: {
  leg: OptionData | null
  onOrder(leg: OptionData, action: 'BUY' | 'SELL'): void
}) {
  if (!leg?.symbol) return null
  return (
    <span
      className={cn(
        'pointer-events-auto relative z-10 flex shrink-0 items-center gap-0.5 opacity-0 transition-opacity duration-120 motion-reduce:transition-none',
        'group-hover/leg:opacity-100 focus-within:opacity-100 [@media(hover:none)]:opacity-100'
      )}
    >
      {(['BUY', 'SELL'] as const).map((action) => (
        <button
          key={action}
          type="button"
          onClick={() => onOrder(leg, action)}
          className={cn(
            'flex size-5 items-center justify-center rounded-sm font-mono text-xs leading-4 font-medium text-on-fill transition-colors',
            'focus-visible:outline-solid focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-ring',
            action === 'BUY' ? 'bg-buy hover:bg-buy/88' : 'bg-sell hover:bg-sell/88'
          )}
          aria-label={`${action === 'BUY' ? 'Buy' : 'Sell'} ${leg.symbol}`}
          title={`${action === 'BUY' ? 'Buy' : 'Sell'} ${leg.symbol}`}
        >
          {action === 'BUY' ? 'B' : 'S'}
        </button>
      ))}
    </span>
  )
}

export function OptionChainPanel({ apiKey, onPick, activeSymbol }: Props) {
  const [prefs, setPrefs] = useState<Prefs>(readPrefs)
  const [underlyings, setUnderlyings] = useState<string[]>([])
  const [expiries, setExpiries] = useState<string[]>([])
  const [metric, setMetric] = useState<Metric>('ltp')
  const [pickerOpen, setPickerOpen] = useState(false)
  /**
   * One slot per loader, not one shared between them.
   *
   * Shared, the failures cancelled each other: an underlyings request that
   * 500s set the message, the expiries then resolved from the persisted
   * symbol, the chain loaded fine and cleared it. The user was left with a
   * combobox reading "No underlying found", no error and no retry, which is
   * exactly the reading these states exist to prevent.
   */
  const [underlyingError, setUnderlyingError] = useState<string | null>(null)
  const [expiryError, setExpiryError] = useState<string | null>(null)

  /** Bumped to re-run the loaders after a Retry. */
  const [attempt, setAttempt] = useState(0)

  /**
   * The leg an order is being placed on, or null.
   *
   * Opens PlaceOrderDialog, the same component pages/OptionChain.tsx uses, so
   * quantity, product and price type are confirmed there rather than fired off
   * a 20px pill. Nothing here places an order by itself.
   */
  const [order, setOrder] = useState<{
    leg: OptionData
    action: 'BUY' | 'SELL'
  } | null>(null)

  const { isMarketOpen } = useMarketStatus()

  useEffect(() => {
    localStorage.setItem(PREFS_KEY, JSON.stringify(prefs))
  }, [prefs])

  /* ── underlyings for the chosen segment ───────────────────────────────── */
  // biome-ignore lint/correctness/useExhaustiveDependencies: `attempt` is a deliberate re-run trigger, not a value this effect reads; Retry bumps it to refetch without changing the contract
  useEffect(() => {
    let alive = true
    ;(async () => {
      try {
        const res = await scalpingApi.getAllUnderlyings(prefs.exchange, 'options')
        if (!alive) return
        const names = res.data ?? []
        setUnderlyings(names)
        setUnderlyingError(null)
        // Switching segment leaves the old underlying selected and it will not
        // resolve, so fall back to the first one the new segment actually has.
        setPrefs((p) =>
          names.length === 0 || names.includes(p.underlying)
            ? p
            : { ...p, underlying: names[0], expiry: '' }
        )
      } catch {
        if (!alive) return
        setUnderlyings([])
        // Reported rather than swallowed. Silently emptying the list left a
        // combobox saying "No underlying found", which reads as "this segment
        // has no options" rather than "the request failed".
        setUnderlyingError(`Could not load ${prefs.exchange} underlyings`)
      }
    })()
    return () => {
      alive = false
    }
  }, [prefs.exchange, attempt])

  /* ── expiries for the chosen underlying ───────────────────────────────── */
  // biome-ignore lint/correctness/useExhaustiveDependencies: `attempt` is a deliberate re-run trigger, not a value this effect reads; Retry bumps it to refetch without changing the contract
  useEffect(() => {
    if (!prefs.underlying) return
    let alive = true
    ;(async () => {
      try {
        const res = await scalpingApi.getExpiry(prefs.underlying, prefs.exchange, 'options')
        if (!alive) return
        const dates = res.data ?? []
        setExpiries(dates)
        setExpiryError(null)
        setPrefs((p) =>
          dates.length === 0 || dates.includes(p.expiry) ? p : { ...p, expiry: dates[0] }
        )
      } catch {
        if (!alive) return
        setExpiries([])
        setExpiryError(`Could not load expiries for ${prefs.underlying}`)
      }
    })()
    return () => {
      alive = false
    }
  }, [prefs.underlying, prefs.exchange, attempt])

  /* ── the chain itself ─────────────────────────────────────────────────── */
  /**
   * The same stream `/optionchain` runs on.
   *
   * This panel used to fetch the whole chain over REST on a five second timer,
   * which is why it lagged the dedicated page so badly: every quote was up to
   * five seconds old, and each refresh was a full broker round trip for eighty
   * legs. `useOptionChainLive` polls only the structural columns (open interest,
   * volume) on a slow interval and takes every price off the websocket, then
   * recomputes the Greeks client-side on each tick batch. Prices move as they
   * happen and the broker sees a fraction of the calls.
   *
   * `exchange` and `optionExchange` are the same segment here, as they are on
   * the dedicated page: the panel only lists derivative segments, so the
   * underlying and its options are quoted on the one the user picked.
   */
  const {
    data: chain,
    isLoading: loading,
    isStreaming,
    error: chainError,
    lastUpdate,
    refetch,
  } = useOptionChainLive(
    apiKey,
    prefs.underlying,
    prefs.exchange,
    prefs.exchange,
    prefs.expiry,
    STRIKE_COUNT,
    {
      enabled: Boolean(prefs.underlying && prefs.expiry),
      oiRefreshInterval: 30000,
      pauseWhenHidden: true,
    }
  )

  const marketOpen = isMarketOpen(prefs.exchange)

  const retry = () => {
    setUnderlyingError(null)
    setExpiryError(null)
    setAttempt((n) => n + 1)
    refetch()
  }

  /* ── derived ──────────────────────────────────────────────────────────── */
  // Memoised so an empty chain is one array, not a new one each render that
  // would recompute every figure below.
  const rows = useMemo(() => chain?.chain ?? [], [chain])

  /** The widest OI on screen, so the bars are scaled to what is visible. */
  const peakOi = useMemo(
    () => Math.max(1, ...rows.flatMap((r) => [r.ce?.oi ?? 0, r.pe?.oi ?? 0])),
    [rows]
  )

  const pcr = useMemo(() => {
    const ce = rows.reduce((sum, r) => sum + (r.ce?.oi ?? 0), 0)
    const pe = rows.reduce((sum, r) => sum + (r.pe?.oi ?? 0), 0)
    return putCallRatio(pe, ce)
  }, [rows])

  const chartLeg = (leg: OptionData | null) => {
    if (!leg?.symbol) return
    onPick({ symbol: leg.symbol, exchange: prefs.exchange })
  }

  /**
   * Tri-state, not a boolean. With no previous close there is no direction, and
   * collapsing that into "down" paints the spot red pre-open and on any
   * underlying whose previous close comes back as zero.
   */
  const spotDirection: 'up' | 'down' | 'flat' = (() => {
    const ltp = chain?.underlying_ltp
    if (typeof ltp !== 'number') return 'flat'
    // The same broker field previousClose.ts exists because it cannot be
    // trusted: where it carries the CURRENT session's close it equals the LTP,
    // and `>=` then painted the spot green every hour of every day.
    if (needsPreviousClose(chain?.underlying_prev_close, ltp)) return 'flat'
    const prev = chain?.underlying_prev_close as number
    if (ltp === prev) return 'flat'
    return ltp > prev ? 'up' : 'down'
  })()

  const activeMetric = METRICS.find((m) => m.id === metric)
  const metricLabel = activeMetric?.symbol ?? ''

  return (
    <PanelShell
      id="oa-panel-options"
      label="Option chain"
      storageKey="oa-trading-optionchain-width"
      defaultWidth={340}
    >
      {/* Header: the contract. Its rule lands on the same line as every pane
          toolbar's, so the workspace reads as one horizon. Its controls, and
          the expiry band's, draw 28 and reach 36 on a tablet and 44 on a
          phone (TB_HIT), as the toolbar's do. */}
      <div className={PANEL_HEADER}>
        <Select
          value={prefs.exchange}
          onValueChange={(value) =>
            setPrefs((p) => ({ ...p, exchange: value as Exchange, expiry: '' }))
          }
        >
          <SelectTrigger
            size="sm"
            className={cn(TB_HIT, 'w-[76px] shrink-0 bg-surface font-mono')}
            aria-label="Exchange segment"
          >
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {EXCHANGES.map((ex) => (
              <SelectItem key={ex} value={ex} className="font-mono text-xs">
                {ex}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>

        {/* A searchable combobox, not a Select: NFO alone lists nearly two
            hundred underlyings and scrolling to one is not a UI. */}
        <Popover open={pickerOpen} onOpenChange={setPickerOpen}>
          <PopoverTrigger asChild>
            <Button
              variant="outline"
              size="sm"
              role="combobox"
              aria-expanded={pickerOpen}
              aria-label="Underlying"
              className={cn(
                TB_HIT,
                'min-w-0 flex-1 justify-between bg-surface pr-[5px] pl-[7px] font-mono'
              )}
            >
              <span className="truncate">{prefs.underlying || 'Select'}</span>
              <ChevronsUpDown className="size-4 shrink-0 text-text-3" />
            </Button>
          </PopoverTrigger>
          <PopoverContent className="w-[220px] p-0" align="start">
            <Command>
              <CommandInput placeholder="Search underlying..." className="h-8 text-xs" />
              <CommandList>
                <CommandEmpty className="py-4 text-center text-xs text-text-2">
                  {/* "No underlying found" reads as "this segment has none".
                      When the request failed, say that instead. */}
                  {underlyingError ?? 'No underlying found.'}
                </CommandEmpty>
                <CommandGroup>
                  {underlyings.map((name) => (
                    <CommandItem
                      key={name}
                      value={name}
                      onSelect={() => {
                        setPrefs((p) => ({ ...p, underlying: name, expiry: '' }))
                        setPickerOpen(false)
                      }}
                      className="font-mono text-xs"
                    >
                      {/* The colour goes on the glyph itself: the list row
                          paints any svg without a text colour in text-2. */}
                      <span
                        aria-hidden="true"
                        className={cn(
                          'mr-1 flex size-4 shrink-0 items-center justify-center',
                          prefs.underlying !== name && 'invisible'
                        )}
                      >
                        <ChromeIcon id="check" size={16} className="text-brand" />
                      </span>
                      {name}
                    </CommandItem>
                  ))}
                </CommandGroup>
              </CommandList>
            </Command>
          </PopoverContent>
        </Popover>

        <Button
          variant="ghost"
          size="icon-sm"
          className={cn(TB_HIT, 'shrink-0')}
          onClick={() => refetch()}
          title="Refresh"
          aria-label="Refresh option chain"
        >
          <span className={cn('flex', loading && 'animate-spin motion-reduce:animate-none')}>
            <ChromeIcon id="refresh" size={16} />
          </span>
        </Button>
      </div>

      {/* Second band: expiry and what the side columns are showing */}
      <div className={cn('flex h-10 shrink-0 items-center gap-2 border-b px-2', RULE)}>
        <Select
          value={prefs.expiry}
          onValueChange={(value) => setPrefs((p) => ({ ...p, expiry: value }))}
        >
          <SelectTrigger
            size="sm"
            className={cn(
              TB_HIT,
              'min-w-0 flex-1 font-mono',
              expiryError && 'border-loss text-loss'
            )}
            aria-label="Expiry"
            title={expiryError ?? undefined}
          >
            <SelectValue placeholder={expiryError ? 'Expiry unavailable' : 'Expiry'} />
          </SelectTrigger>
          <SelectContent>
            {expiries.map((date) => (
              <SelectItem key={date} value={date} className="font-mono text-xs">
                {date}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>

        <Select value={metric} onValueChange={(value) => setMetric(value as Metric)}>
          <SelectTrigger
            size="sm"
            className={cn(TB_HIT, 'w-[104px] shrink-0 font-mono')}
            aria-label="Metric shown"
          >
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {METRIC_GROUPS.map((group) => (
              <SelectGroup key={group}>
                <SelectLabel>{group}</SelectLabel>
                {METRICS.filter((m) => m.group === group).map((m) => (
                  <SelectItem key={m.id} value={m.id} className="text-xs">
                    {/* Notation and name together: the column header carries
                        only the notation, so this is where the two are tied. */}
                    <span className="inline-flex w-4 shrink-0 justify-center font-medium">
                      {m.symbol === m.label ? '' : m.symbol}
                    </span>
                    <span>{m.label}</span>
                  </SelectItem>
                ))}
              </SelectGroup>
            ))}
          </SelectContent>
        </Select>
      </div>

      {/* Spot, ATM, PCR */}
      {chain && (
        <div
          className={cn(
            'flex h-7 shrink-0 items-center justify-between border-b px-3 text-xs leading-4',
            RULE
          )}
        >
          <span className="flex items-baseline gap-1">
            <span className="text-text-3">Spot</span>
            <span
              className={cn(
                'font-mono font-medium tabular-nums',
                spotDirection === 'up' && 'text-profit',
                spotDirection === 'down' && 'text-loss',
                spotDirection === 'flat' && 'text-foreground'
              )}
            >
              {chain.underlying_ltp?.toFixed(2) ?? '--'}
            </span>
          </span>
          <span className="flex items-baseline gap-1">
            <span className="text-text-3">ATM</span>
            <span className="font-mono font-medium text-foreground tabular-nums">
              {chain.atm_strike}
            </span>
          </span>
          {/* Labelled with the strike count, because this is the ratio across
              the strikes on screen, not the whole chain a trader may expect. */}
          <span
            className="flex items-baseline gap-1"
            title={`Across ${rows.length} strikes on screen`}
          >
            <span className="text-text-3">PCR({rows.length})</span>
            {/* No call open interest leaves no ratio. The terminal writes a
                missing figure as --, while the shared formatter keeps the
                single dash the option tool pages show. */}
            <span className="font-mono font-medium text-foreground tabular-nums">
              {pcr === null ? '--' : formatRatio(pcr)}
            </span>
          </span>
        </div>
      )}

      {/* Column header. It names the metric, because the cells hold whichever
          of LTP, OI, IV or Delta is selected and "Calls | Puts" alone would
          leave two columns of unlabelled numbers. */}
      <div className={cn(ROW_GRID, 'h-7 shrink-0 items-center border-b border-line', MICRO)}>
        {/* Each label sits on the side its numbers do. Calls are right
            aligned against the strike and puts left aligned, so a label at
            the outer edge sat ~130px from the column it names. */}
        {/* normal-case on the notation: CSS uppercase maps sigma to capital
            sigma, which in this domain reads as a sum rather than volatility,
            so selecting IV rendered "CALLS Σ". */}
        <span className="px-2 text-right">
          Calls <span className="normal-case">{metricLabel}</span>
        </span>
        <span className="text-center">Strike</span>
        <span className="px-2 text-left">
          Puts <span className="normal-case">{metricLabel}</span>
        </span>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto">
        {chainError && rows.length === 0 ? (
          <div className="flex flex-col items-center gap-2 p-6 text-center">
            <p className="text-xs text-text-2">{chainError}</p>
            <Button variant="outline" size="sm" onClick={retry}>
              <ChromeIcon id="refresh" size={16} />
              Retry
            </Button>
          </div>
        ) : loading && rows.length === 0 ? (
          <p className="p-3 text-xs text-text-2">Loading chain...</p>
        ) : rows.length === 0 ? (
          <p className="p-3 text-xs text-text-2">
            No chain for this contract. Check the expiry, or that master contracts are downloaded.
          </p>
        ) : (
          rows.map((row) => {
            const atm = chain != null && row.strike === chain.atm_strike
            // Above ATM the call is out of the money; below it, the put is.
            const ceOtm = chain != null && !atm && row.strike > chain.atm_strike
            const peOtm = chain != null && !atm && row.strike < chain.atm_strike
            return (
              <div
                key={row.strike}
                className={cn(
                  ROW_GRID,
                  'h-7 items-stretch border-b border-grid font-mono text-xs leading-4'
                )}
              >
                {/* Both values sit against the strike and both OI bars grow
                    away from it. Anchoring them to the panel's outer edges
                    instead put 120px of empty cell between the number and the
                    strike it belongs to, and turned the OI profile into an
                    hourglass rather than the butterfly it is read as.

                    Calls green and puts red, matching pages/OptionChain.tsx.
                    The same chain rendered with the colours swapped in another
                    tab is a way to read resistance as support. */}
                {/* A wrapper, so the order pills are SIBLINGS of the chart
                    button rather than nested inside it: a button within a
                    button is invalid HTML and behaves like it. */}
                <div
                  className={cn(
                    'group/leg relative flex items-center justify-end gap-1 px-2 text-foreground transition-colors duration-120 hover:bg-pressed motion-reduce:transition-none',
                    ceOtm && 'bg-raised',
                    activeSymbol === `${prefs.exchange}:${row.ce?.symbol}` &&
                      'font-medium ring-1 ring-brand ring-inset'
                  )}
                >
                  {/* The click target, stretched underneath. The value and the
                      order pills are siblings above it rather than children: a
                      button inside a button is invalid HTML and behaves like it. */}
                  <button
                    type="button"
                    onClick={() => chartLeg(row.ce)}
                    disabled={!row.ce?.symbol}
                    className="absolute inset-0 outline-none focus-visible:shadow-[inset_0_0_0_2px_var(--color-brand)] disabled:pointer-events-none"
                    title={row.ce?.symbol ? `Chart ${row.ce.symbol}` : undefined}
                    aria-current={
                      activeSymbol === `${prefs.exchange}:${row.ce?.symbol}` ? true : undefined
                    }
                    aria-label={
                      row.ce?.symbol
                        ? `Chart ${row.ce.symbol}, ${metricLabel} ${metricOf(row.ce, metric)}`
                        : undefined
                    }
                  />
                  {/* The leg's outer end: the order pills, over the OI bar's own
                      track. The bar grows from beside the figure outward and
                      never runs under it. Never narrower than the pills, so
                      showing them cannot cover the figure. */}
                  <span className="pointer-events-none relative flex h-5 flex-1 items-center justify-start">
                    {/* Only while the cells show OI. A bar encoding one quantity
                        under a number showing another says two different things
                        in the same cell with nothing to tell them apart. Calls
                        take the profit tone and puts the loss tone, as the
                        app's option chain page paints them. */}
                    {metric === 'oi' && (
                      <span
                        className="absolute inset-y-0.5 right-0 bg-profit-soft"
                        style={{ width: `${Math.min(100, ((row.ce?.oi ?? 0) / peakOi) * 100)}%` }}
                        aria-hidden="true"
                      />
                    )}
                    <OrderPills leg={row.ce} onOrder={(leg, action) => setOrder({ leg, action })} />
                  </span>
                  {/* At least six characters wide, the widest OI figure below
                      10Cr, so every row's track is the same width and every
                      bar is drawn to one scale, its inner end on one line. A
                      wider figure still shows whole. */}
                  <span className="pointer-events-none relative min-w-[6ch] shrink-0 text-right tabular-nums">
                    {metricOf(row.ce, metric)}
                  </span>
                </div>

                {/* ATM as a tinted, ringed chip rather than a filled one: a
                    solid accent or `--primary` (near-black in light, near-white
                    in dark) would put the loudest element on the page in the
                    middle of a 21-row table. The soft accent and its ring mark
                    it in every look. */}
                <span
                  className={cn(
                    'flex items-center justify-center border-x border-grid tabular-nums',
                    atm
                      ? 'bg-brand-soft font-medium text-foreground ring-1 ring-brand ring-inset'
                      : 'text-text-2'
                  )}
                >
                  {row.strike}
                </span>

                {/* A wrapper, so the order pills are SIBLINGS of the chart
                    button rather than nested inside it: a button within a
                    button is invalid HTML and behaves like it. */}
                <div
                  className={cn(
                    'group/leg relative flex items-center justify-start gap-1 px-2 text-foreground transition-colors duration-120 hover:bg-pressed motion-reduce:transition-none',
                    peOtm && 'bg-raised',
                    activeSymbol === `${prefs.exchange}:${row.pe?.symbol}` &&
                      'font-medium ring-1 ring-brand ring-inset'
                  )}
                >
                  {/* The click target, stretched underneath. The value and the
                      order pills are siblings above it rather than children: a
                      button inside a button is invalid HTML and behaves like it. */}
                  <button
                    type="button"
                    onClick={() => chartLeg(row.pe)}
                    disabled={!row.pe?.symbol}
                    className="absolute inset-0 outline-none focus-visible:shadow-[inset_0_0_0_2px_var(--color-brand)] disabled:pointer-events-none"
                    title={row.pe?.symbol ? `Chart ${row.pe.symbol}` : undefined}
                    aria-current={
                      activeSymbol === `${prefs.exchange}:${row.pe?.symbol}` ? true : undefined
                    }
                    aria-label={
                      row.pe?.symbol
                        ? `Chart ${row.pe.symbol}, ${metricLabel} ${metricOf(row.pe, metric)}`
                        : undefined
                    }
                  />
                  {/* Six characters at least, so the put bars share one scale
                      as the call bars do. */}
                  <span className="pointer-events-none relative min-w-[6ch] shrink-0 text-left tabular-nums">
                    {metricOf(row.pe, metric)}
                  </span>
                  {/* The leg's outer end, mirrored: the bar's own track with
                      the order pills over its far end. */}
                  <span className="pointer-events-none relative flex h-5 flex-1 items-center justify-end">
                    {/* Only while the cells show OI, as on the call side. */}
                    {metric === 'oi' && (
                      <span
                        className="absolute inset-y-0.5 left-0 bg-loss-soft"
                        style={{ width: `${Math.min(100, ((row.pe?.oi ?? 0) / peakOi) * 100)}%` }}
                        aria-hidden="true"
                      />
                    )}
                    <OrderPills leg={row.pe} onOrder={(leg, action) => setOrder({ leg, action })} />
                  </span>
                </div>
              </div>
            )
          })
        )}
      </div>

      {/* A chain that stopped updating an hour ago otherwise looks live. The
          poll is silent by design, so this line is the only thing that says
          the numbers above have stopped moving. */}
      {rows.length > 0 &&
        (chainError && lastUpdate ? (
          <p className={cn(CAPTION, RULE, 'text-warning')}>
            Not updating. Last loaded {lastUpdate.toLocaleTimeString()}
          </p>
        ) : marketOpen && !isStreaming && lastUpdate ? (
          // Streaming is the point of this panel. If the socket is not up the
          // numbers are still refreshed by the structural poll, just far more
          // slowly, and saying so beats letting them read as live.
          <p className={cn(CAPTION, RULE, 'text-warning')}>
            Not streaming. Last update {lastUpdate.toLocaleTimeString()}
          </p>
        ) : !marketOpen ? (
          // The panel already backs the poll off to a minute when the market is
          // shut; saying so is what stops a static chain reading as a stalled
          // one. The watchlist has carried this caption from the start.
          <p className={cn(CAPTION, RULE, 'text-text-3')}>
            Market closed. Showing last traded prices.
          </p>
        ) : null)}

      {/* The same dialog pages/OptionChain.tsx opens. Quantity, product and
          price type are confirmed there, so a pill starts an order but never
          places one, and analyze mode is honoured the same way everywhere. */}
      <PlaceOrderDialog
        open={order !== null}
        onOpenChange={(next) => !next && setOrder(null)}
        symbol={order?.leg.symbol}
        exchange={prefs.exchange}
        action={order?.action}
        lotSize={order?.leg.lotsize ?? 1}
        tickSize={order?.leg.tick_size ?? 0.05}
        product="NRML"
        onSuccess={() => setOrder(null)}
      />
    </PanelShell>
  )
}
