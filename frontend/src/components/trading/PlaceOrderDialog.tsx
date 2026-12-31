// components/trading/PlaceOrderDialog.tsx
// Reusable order placement dialog with real-time quotes and market depth
// Uses WebSocket for real-time data with REST API fallback (like Holdings/Positions)

import { type ReactNode, useCallback, useId, useState } from 'react'
import { tradingApi } from '@/api/trading'
import { MODE_PLATE } from '@/components/layout/AccountControls'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogClose,
  DialogContent,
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
import { useLiveQuote } from '@/hooks/useLiveQuote'
import { MICRO, RULE_LINE as RULE } from '@/lib/classes'
import { ChromeIcon } from '@/lib/trading/glyphs'
import { currencySign } from '@/lib/trading/quoteCurrency'
import { cn } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'
import { useThemeStore } from '@/stores/themeStore'
import { showToast } from '@/utils/toast'
import { CloseButton } from './dialogs/DialogParts'
import { MarketDepthPanel } from './MarketDepthPanel'
import { QuoteHeader } from './QuoteHeader'

// Price types for order dialog
// Backend API accepts: MARKET, LIMIT, SL (Stop Loss Limit), SL-M (Stop Loss Market)
const PRICE_TYPES = [
  { value: 'MARKET', label: 'Market' },
  { value: 'LIMIT', label: 'Limit' },
  { value: 'SL-M', label: 'SL-M' }, // Stop Loss Market (trigger only)
  { value: 'SL', label: 'SL-L' }, // Stop Loss Limit (trigger + price)
] as const

// Product types based on exchange. The code is the value sent; the plain word
// beside it says what the code means.
const FNO_PRODUCT_TYPES = [
  { value: 'NRML', label: 'NRML', word: 'Overnight' },
  { value: 'MIS', label: 'MIS', word: 'Intraday' },
] as const

const EQUITY_PRODUCT_TYPES = [
  { value: 'CNC', label: 'CNC', word: 'Delivery' },
  { value: 'MIS', label: 'MIS', word: 'Intraday' },
] as const

/** A note under a field: lot size, tick size. */
const NOTE = 'text-xs leading-4 text-text-3 whitespace-nowrap'

/** 36 in the dialog, 44 where a finger does the pointing. */
const CONTROL_HEIGHT = 'h-11 md:h-9'

/**
 * Radix Select sets its height through data-size, which a plain height class
 * cannot outrank.
 */
const SELECT_HEIGHT = 'data-[size=default]:h-11 md:data-[size=default]:h-9'

/**
 * A finger's 44 for each row of the ticket's pickers on a phone; the desk
 * keeps the list's own rows.
 */
const OPTION = 'max-md:min-h-11'

/**
 * The sheet a phone opens the ticket as: the screen's width, standing on its
 * bottom edge, the hairline along its top only and its top corners rounded.
 * It rises from the edge it stands on rather than growing from the middle,
 * and stops short of the top so the band above it stays in sight.
 */
const PHONE_SHEET = [
  'max-md:top-auto max-md:bottom-0 max-md:left-0 max-md:max-h-[calc(100dvh-3rem)] max-md:max-w-none sm:max-md:max-w-none',
  'max-md:translate-x-0 max-md:translate-y-0 max-md:rounded-b-none max-md:border-x-0 max-md:border-b-0',
  'max-md:data-[state=open]:slide-in-from-bottom max-md:data-[state=closed]:slide-out-to-bottom max-md:data-[state=open]:zoom-in-100 max-md:data-[state=closed]:zoom-out-100',
].join(' ')

/**
 * The coin a crypto symbol is counted in: BTC for BTCUSDT, BTCINR and
 * BTC26DEC2698000CE, C98 for C98USDT, 1000SHIB for 1000SHIBUSDFUT. The coin
 * may hold digits, so it ends at the quote currency or at an expiry
 * (26DEC26), not at the first digit. Undefined when neither follows it.
 */
function coinOf(symbol: string): string | undefined {
  return /^([A-Z0-9]+?)(?=USDT|USD|INR|\d{2}[A-Z]{3}\d{2})/.exec(symbol)?.[1]
}

/**
 * What a crypto quantity counts, where the ticket can tell. A fractional lot
 * is a step of the coin on every venue, so the coin is the word. A whole lot
 * is contracts on one venue and coins on another, and the ticket is not told
 * which, so it names neither rather than the wrong one.
 */
function cryptoUnit(symbol: string, lotSize: number): string | undefined {
  return Number.isInteger(lotSize) ? undefined : coinOf(symbol)
}

/**
 * The second half of the Lots toggle: units on an Indian derivative, and on
 * crypto the coin where it is known.
 */
function unitsWord(exchange: string, symbol: string, lotSize: number): string {
  return (exchange === 'CRYPTO' && cryptoUnit(symbol, lotSize)) || 'Units'
}

/**
 * The word after the quantity. Indian cash counts shares and Indian
 * derivatives lots or units. Where the Lots toggle shows, the word is the
 * chosen half's; otherwise crypto counts the coin where that is known.
 */
function quantityUnit(
  exchange: string,
  symbol: string,
  lotSize: number,
  usesLots: boolean,
  mode: 'lots' | 'shares'
): string | undefined {
  if (usesLots) return mode === 'lots' ? 'Lots' : unitsWord(exchange, symbol, lotSize)
  if (exchange === 'CRYPTO') return cryptoUnit(symbol, lotSize)
  return isFnOExchange(exchange) ? 'Units' : 'Shares'
}

/** A labelled field: the micro label (with anything beside it) over its control. */
function Field({
  label,
  htmlFor,
  aside,
  className,
  children,
}: {
  label: string
  htmlFor?: string
  aside?: ReactNode
  className?: string
  children: ReactNode
}) {
  return (
    <div className={cn('flex min-w-0 flex-col gap-2', className)}>
      <div className="flex min-h-4 items-center justify-between gap-2">
        <Label htmlFor={htmlFor} className={MICRO}>
          {label}
        </Label>
        {aside}
      </div>
      {children}
    </div>
  )
}

/**
 * A price box between a minus and a plus that move it one tick. The two are
 * named "-" and "+", while the glyphs are what the eye reads.
 *
 * On a phone the three are drawn as one 44 box, the steps on the box's own
 * ground with a hairline between each part, the figure in the middle between
 * the two steps and the currency's sign quiet at the box's left, before the
 * figure, as the dock prints money. Each part keeps its own edge rather than
 * the box drawing one round all three, so every part is the full 44 to a
 * finger.
 */
function PriceStepper({
  id,
  value,
  tickSize,
  currency,
  className,
  onChange,
  onBlur,
  onStep,
}: {
  id: string
  value: number
  tickSize: number
  currency: string
  className?: string
  onChange: (value: number) => void
  onBlur: () => void
  onStep: (direction: 'up' | 'down') => void
}) {
  return (
    <div className={cn('flex items-center gap-1 max-md:gap-0', className)}>
      <Button
        type="button"
        variant="outline"
        size="icon-lg"
        className="size-11 md:size-9 max-md:rounded-r-none max-md:bg-raised"
        onClick={() => onStep('down')}
      >
        <ChromeIcon id="minus" size={16} />
        <span className="sr-only">-</span>
      </Button>
      <div className="relative min-w-0 flex-1">
        <Input
          id={id}
          type="number"
          value={value}
          onChange={(e) => onChange(parseFloat(e.target.value) || 0)}
          onBlur={onBlur}
          className={cn(
            CONTROL_HEIGHT,
            'text-right font-mono max-md:rounded-none max-md:border-x-0 max-md:px-8 max-md:text-center'
          )}
          step={tickSize}
          min={0}
        />
        <span
          aria-hidden="true"
          className="pointer-events-none absolute inset-y-0 left-3 flex items-center text-sm text-text-3 md:hidden"
        >
          {currency}
        </span>
      </div>
      <Button
        type="button"
        variant="outline"
        size="icon-lg"
        className="size-11 md:size-9 max-md:rounded-l-none max-md:bg-raised"
        onClick={() => onStep('up')}
      >
        <ChromeIcon id="plus" size={16} />
        <span className="sr-only">+</span>
      </Button>
    </div>
  )
}

export interface PlaceOrderDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  symbol?: string
  exchange?: string
  action?: 'BUY' | 'SELL'
  quantity?: number
  lotSize?: number
  tickSize?: number
  product?: 'MIS' | 'NRML' | 'CNC'
  priceType?: 'MARKET' | 'LIMIT' | 'SL' | 'SL-M'
  /**
   * Starting limit and trigger prices, for a caller that already has one: a
   * chart row clicked at a price. Left out, a LIMIT or SL ticket fills its
   * price from the live LTP as before.
   */
  price?: number
  triggerPrice?: number
  strategy?: string
  /**
   * Where to send the confirmed order. Left out, it posts through
   * tradingApi.placeOrder as it always has. The chart supplies one so its
   * ticket goes through the terminal's trade feed, which asserts the page's
   * mode against the server before anything is sent; a ticket must not be
   * the one order route that decides on the server's global switch.
   */
  place?: (order: TicketOrder) => Promise<{ orderId: string }>
  /**
   * The element the dialog is portalled into, for a caller that is the
   * fullscreen element: nothing outside it paints, so a dialog on body would
   * open unseen and take focus. Null or absent means body, as before.
   */
  container?: HTMLElement | null
  onSuccess?: (orderId: string) => void
  onError?: (error: string) => void
}

/** The confirmed order, in the shape the placeorder endpoint takes. */
export interface TicketOrder {
  symbol: string
  exchange: string
  action: 'BUY' | 'SELL'
  quantity: number
  pricetype: 'MARKET' | 'LIMIT' | 'SL' | 'SL-M'
  product: 'MIS' | 'NRML' | 'CNC'
  price?: number
  trigger_price?: number
}

/**
 * The lot count a starting quantity stands for. The box shows lots on a
 * derivative segment while the order carries units, so the two are derived
 * from one figure here rather than seeded separately: a 150-unit ticket on a
 * 75-lot contract reads 2, not 1.
 */
export function lotsFor(quantity: number | undefined, lotSize: number): number {
  if (quantity === undefined || lotSize <= 0) return 1
  return Math.max(1, Math.round(quantity / lotSize))
}

/**
 * The largest child order a split may send, in units: the exchange freeze
 * quantity rounded down to whole lots, since every child must itself be a
 * whole number of lots (NIFTY's 1800 over a 65-unit lot is 27 lots, 1755).
 * 0 when no limit is known, or when the limit is under one lot, which no
 * split can satisfy; the order then goes as one, as it always has.
 */
export function freezeSplitSize(freezeQty: number, lotSize: number): number {
  if (!Number.isFinite(freezeQty) || freezeQty <= 0) return 0
  const lot = lotSize > 1 ? lotSize : 1
  return Math.floor(freezeQty / lot) * lot
}

// Tick size validation helpers
function roundToTick(price: number, tickSize: number): number {
  if (tickSize <= 0) return price
  // Use toFixed to avoid floating point precision issues (e.g., 140.95000000000002)
  return Number((Math.round(price / tickSize) * tickSize).toFixed(2))
}

function adjustPrice(price: number, tickSize: number, direction: 'up' | 'down'): number {
  const rounded = roundToTick(price, tickSize)
  if (direction === 'up') {
    return Number((rounded + tickSize).toFixed(2))
  }
  return Math.max(0, Number((rounded - tickSize).toFixed(2)))
}

// Check if exchange is F&O/Commodity/Currency (uses NRML/MIS)
// NSE, BSE = Equity → CNC/MIS
// NFO, BFO, CDS, BCD, MCX, NCDEX, NCO = F&O/Currency/Commodity → NRML/MIS
// CRYPTO = crypto derivatives (utils/constants.py): NRML/MIS in lots, no CNC
function isFnOExchange(exchange: string): boolean {
  return ['NFO', 'BFO', 'MCX', 'CDS', 'BCD', 'NCDEX', 'NCO', 'CRYPTO'].includes(exchange)
}

export function PlaceOrderDialog({
  open,
  onOpenChange,
  symbol = '',
  exchange = '',
  action: initialAction = 'BUY',
  quantity: initialQuantity,
  lotSize = 1,
  tickSize = 0.05,
  product: initialProduct = 'NRML',
  priceType: initialPriceType = 'MARKET',
  price: initialPrice,
  triggerPrice: initialTriggerPrice,
  strategy = 'OptionChain',
  place,
  container,
  onSuccess,
  onError,
}: PlaceOrderDialogProps) {
  const { apiKey } = useAuthStore()
  const appMode = useThemeStore((s) => s.appMode)
  const fieldId = useId()

  // Form state
  const [formAction, setFormAction] = useState<'BUY' | 'SELL'>(initialAction)
  const [formQuantity, setFormQuantity] = useState(initialQuantity ?? lotSize)
  const [formPriceType, setFormPriceType] = useState(initialPriceType)
  const [formProduct, setFormProduct] = useState(initialProduct)
  const [formPrice, setFormPrice] = useState(0)
  const [formTriggerPrice, setFormTriggerPrice] = useState(0)
  const [isSubmitting, setIsSubmitting] = useState(false)
  const [isDepthExpanded, setIsDepthExpanded] = useState(false)
  const [quantityMode, setQuantityMode] = useState<'lots' | 'shares'>('lots')
  const [lotMultiplier, setLotMultiplier] = useState(1)

  // Equity trades on either cash exchange. The caller supplies the starting
  // exchange; for NSE/BSE the user may switch, since the same scrip is listed
  // on both. Everything else is contract-specific and stays fixed.
  const [formExchange, setFormExchange] = useState(exchange)
  const exchange_ = formExchange || exchange
  const isEquityExchange = exchange_ === 'NSE' || exchange_ === 'BSE'

  // Get available product types based on exchange
  const productTypes = isFnOExchange(exchange_) ? FNO_PRODUCT_TYPES : EQUITY_PRODUCT_TYPES

  // Lots are a derivatives concept. Cash equity has no lot size worth showing.
  const usesLots = isFnOExchange(exchange_) && lotSize > 1

  // Centralized live quote + depth with REST fallback (like useLivePrice for Holdings/Positions)
  const {
    data: liveData,
    isLoading: isLoadingQuotes,
    isConnected,
  } = useLiveQuote(symbol, exchange_, {
    enabled: open && !!symbol && !!exchange_,
    mode: 'Depth',
    useQuotesFallback: true,
    useDepthFallback: true,
  })

  // Reset the form when the dialog opens, or when its values change while it
  // is open. Done during render rather than in an effect, so the dialog never
  // shows the previous order's figures for a frame.
  const formInputs = {
    open,
    initialAction,
    initialQuantity,
    lotSize,
    initialPriceType,
    initialProduct,
    initialPrice,
    initialTriggerPrice,
    exchange,
  }
  // Null until the first render, so a dialog mounted already open is reset too:
  // its initial state is not checked against the exchange. Compared with
  // Object.is, as effect dependencies are, so a NaN price counts as unchanged
  // instead of resetting the form on every render.
  const [seenInputs, setSeenInputs] = useState<typeof formInputs | null>(null)
  if (
    seenInputs === null ||
    (Object.keys(formInputs) as Array<keyof typeof formInputs>).some(
      (key) => !Object.is(formInputs[key], seenInputs[key])
    )
  ) {
    setSeenInputs(formInputs)
    if (open) {
      setFormAction(initialAction)
      setFormQuantity(initialQuantity ?? lotSize)
      setFormPriceType(initialPriceType)
      // Set default product based on exchange, validate initialProduct is valid for exchange
      const isFnO = isFnOExchange(exchange)
      const defaultProduct = isFnO ? 'NRML' : 'CNC'
      // Validate product: CNC not valid for F&O, NRML not valid for equity
      const validProducts = isFnO ? ['NRML', 'MIS'] : ['CNC', 'MIS']
      const productToUse =
        initialProduct && validProducts.includes(initialProduct) ? initialProduct : defaultProduct
      setFormProduct(productToUse)
      // A supplied price survives the LTP fill below, which only writes over 0.
      setFormPrice(initialPrice ?? 0)
      setFormTriggerPrice(initialTriggerPrice ?? 0)
      setIsDepthExpanded(false)
      // Cash equity has no lots, so the quantity box must show the real share
      // count. Defaulting to 'lots' here displayed lotMultiplier (1) while
      // formQuantity held the actual size -- opening Exit on a 70-share holding
      // showed "1" in the box and would have placed 70.
      setQuantityMode(isFnOExchange(exchange) && lotSize > 1 ? 'lots' : 'shares')
      // Derived from the same figure as formQuantity above, so the Lots box
      // and the order it places agree: the chart's ticket arrives in units
      // for however many lots its pane asked for, and a box reading 1 over
      // an order of 150 is the mistake the ticket exists to prevent.
      setLotMultiplier(lotsFor(initialQuantity, lotSize))
      setFormExchange(exchange)
    }
  }

  // Use data from centralized hook
  const mergedData = {
    ltp: liveData.ltp,
    close: liveData.close,
    change: liveData.change,
    change_percent: liveData.changePercent,
    bidPrice: liveData.bidPrice,
    askPrice: liveData.askPrice,
    bidSize: liveData.bidSize,
    askSize: liveData.askSize,
    depth: liveData.depth,
  }

  const displayChange = mergedData.change
  const displayChangePercent = mergedData.change_percent

  // Set price to LTP when switching to LIMIT and LTP is available. During
  // render, so the box never shows 0 first; it settles at once because the
  // price it writes is never 0.
  const ltpPrice = mergedData.ltp ? roundToTick(mergedData.ltp, tickSize) : 0
  if (formPriceType !== 'MARKET' && formPrice === 0 && ltpPrice !== 0) setFormPrice(ltpPrice)

  // Validation - determine which price fields are needed:
  // LIMIT: price only
  // SL-M (Stop Loss Market): trigger price only
  // SL (Stop Loss Limit): both price and trigger price
  const needsPrice = formPriceType === 'LIMIT' || formPriceType === 'SL'
  const needsTrigger = formPriceType === 'SL-M' || formPriceType === 'SL'

  const isValid = useCallback(() => {
    if (!symbol || !exchange_) return false
    // A caller's own route (the chart's trade feed) carries its own key, so
    // only the bare API post needs the one in the auth store.
    if (!place && !apiKey) return false
    if (formQuantity <= 0) return false
    if (needsPrice && formPrice <= 0) return false
    if (needsTrigger && formTriggerPrice <= 0) return false
    return true
  }, [
    symbol,
    exchange_,
    place,
    apiKey,
    formQuantity,
    needsPrice,
    formPrice,
    needsTrigger,
    formTriggerPrice,
  ])

  // Submit order
  const handleSubmit = async () => {
    if (!isValid()) {
      showToast.error('Please fill all required fields')
      return
    }

    if (!place && !apiKey) {
      showToast.error('API key not found. Please set up your API key.')
      onError?.('API key not found')
      return
    }

    setIsSubmitting(true)
    try {
      // Price types are now directly mapped to API values
      // Backend accepts: MARKET, LIMIT, SL (Stop Loss Limit), SL-M (Stop Loss Market)
      const apiPriceType = formPriceType as 'MARKET' | 'LIMIT' | 'SL' | 'SL-M'

      const order: TicketOrder = {
        exchange: exchange_,
        symbol,
        action: formAction,
        quantity: formQuantity,
        pricetype: apiPriceType,
        product: formProduct,
        ...(needsPrice && { price: formPrice }),
        ...(needsTrigger && { trigger_price: formTriggerPrice }),
      }

      // A caller's own route (the chart's trade feed, which checks the mode
      // before it posts) takes the order whole and reports by throwing.
      if (place) {
        const placed = await place(order)
        onSuccess?.(placed.orderId)
        onOpenChange(false)
        return
      }

      if (!apiKey) throw new Error('API key not found. Please set up your API key.')

      // The exchange rejects a derivatives order above the freeze quantity
      // outright, so one that large goes to the split endpoint in whole-lot
      // pieces, as the scalping terminal's exits do. A lookup that fails
      // leaves the order whole, which is what it did before.
      let splitSize = 0
      if (isFnOExchange(exchange_)) {
        try {
          const freeze = await tradingApi.getFreezeQty(apiKey, symbol, exchange_)
          splitSize = freezeSplitSize(freeze, lotSize)
        } catch {
          splitSize = 0
        }
      }
      if (splitSize > 0 && formQuantity > splitSize) {
        const split = await tradingApi.splitOrder({
          apikey: apiKey,
          strategy,
          ...order,
          splitsize: splitSize,
        })
        const results = split.results ?? []
        const placed = results.filter((r) => r.status === 'success' && r.orderid)
        const failed = results.filter((r) => r.status !== 'success')
        if (split.status === 'success' && placed.length > 0 && failed.length === 0) {
          onSuccess?.(placed[0].orderid as string)
          onOpenChange(false)
          return
        }
        const reason = failed[0]?.message || split.message || 'Order placement failed'
        const errorMsg =
          placed.length > 0
            ? `${placed.length} of ${results.length} orders were placed. The rest were not: ${reason}`
            : reason
        showToast.error(errorMsg, 'orders')
        onError?.(errorMsg)
        // Some pieces are already at the broker; closing keeps the trader
        // from sending the whole quantity again by pressing the button twice.
        if (placed.length > 0) onOpenChange(false)
        return
      }

      const response = await tradingApi.placeOrder({ apikey: apiKey, strategy, ...order })

      // Response structure: { status: "success", orderid: "..." } or { status: "error", message: "..." }
      // Note: orderid is at root level, not in data field
      const orderid = (response as unknown as { orderid?: string }).orderid
      if (response.status === 'success' && orderid) {
        // Toast is shown by useSocket when WebSocket receives order update
        onSuccess?.(orderid)
        onOpenChange(false)
      } else {
        const errorMsg = response.message || 'Order placement failed'
        showToast.error(errorMsg, 'orders')
        onError?.(errorMsg)
      }
    } catch (err: unknown) {
      // Extract error message from axios error response or fallback to error message
      let errorMsg = 'Order placement failed'
      if (err && typeof err === 'object') {
        const axiosError = err as { response?: { data?: { message?: string } }; message?: string }
        if (axiosError.response?.data?.message) {
          errorMsg = axiosError.response.data.message
        } else if (axiosError.message) {
          errorMsg = axiosError.message
        }
      }
      showToast.error(errorMsg, 'orders')
      onError?.(errorMsg)
    } finally {
      setIsSubmitting(false)
    }
  }

  // Quantity change handler
  const handleQuantityChange = (value: string) => {
    const num = parseInt(value, 10) || 0
    if (quantityMode === 'lots') {
      // In lots mode, multiply by lot size
      setFormQuantity(num * lotSize)
      setLotMultiplier(num)
    } else {
      // In shares mode, ensure it's a multiple of lot size
      const roundedQty = Math.max(lotSize, Math.round(num / lotSize) * lotSize)
      setFormQuantity(roundedQty)
      setLotMultiplier(roundedQty / lotSize)
    }
  }

  // Get display quantity based on mode
  const displayQuantity = quantityMode === 'lots' ? lotMultiplier : formQuantity

  // Determine if we're still loading initial data
  const isLoading = isLoadingQuotes && !mergedData.ltp && !isConnected

  // Crypto venues have no product types, so the ticket shows no Product
  // picker there; the order carries the product it was opened with.
  const isCrypto = exchange_ === 'CRYPTO'
  const unit = quantityUnit(exchange_, symbol, lotSize, usesLots, quantityMode)
  const currency = currencySign(exchange_, symbol)
  const isBuy = formAction === 'BUY'
  const ids = {
    quantity: `${fieldId}-quantity`,
    unit: `${fieldId}-unit`,
    exchange: `${fieldId}-exchange`,
    priceType: `${fieldId}-price-type`,
    product: `${fieldId}-product`,
    price: `${fieldId}-price`,
    trigger: `${fieldId}-trigger`,
  }

  const sideButton = (side: 'BUY' | 'SELL') => {
    const on = formAction === side
    return (
      <Button
        type="button"
        variant={on ? (side === 'BUY' ? 'buy' : 'sell') : 'outline'}
        size="lg"
        aria-pressed={on}
        className={cn(CONTROL_HEIGHT, 'flex-1 font-mono text-sm', !on && 'text-text-2')}
        onClick={() => setFormAction(side)}
      >
        {side}
      </Button>
    )
  }

  // The Lots / Units switch sits on the overlay, so the chosen half is the
  // lighter of the two grounds in every look.
  const modeButton = (mode: 'lots' | 'shares', label: string) => (
    <button
      type="button"
      aria-pressed={quantityMode === mode}
      onClick={() => setQuantityMode(mode)}
      className={cn(
        'relative inline-flex items-center rounded-sm border px-[7px] text-xs font-medium transition-colors duration-120 motion-reduce:transition-none',
        // A finger needs 44: the half draws 28 on a phone, at least 44 wide,
        // and its target reaches 8 further above and below its edge. The
        // layer is placed from inside the 1px border, hence 9.
        'after:absolute after:inset-x-0 after:-inset-y-[9px] md:after:content-none max-md:min-w-11 max-md:justify-center',
        'focus-visible:outline-solid focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring',
        quantityMode === mode
          ? 'border-line bg-surface text-foreground dark:border-line-strong dark:bg-pressed'
          : 'border-transparent text-text-2 hover:text-foreground'
      )}
    >
      {label}
    </button>
  )

  // The tick size note sits under the box on the desk and at the label's
  // right on a phone, where the sheet has the width beside the label and not
  // the height under the box. One note placed by the grid, so it reads once.
  const priceField = (
    <div className="grid min-w-0 grid-cols-[minmax(0,1fr)_auto] items-center gap-x-2 gap-y-2">
      <Label htmlFor={ids.price} className={cn(MICRO, 'col-start-1 row-start-1')}>
        Price
      </Label>
      <PriceStepper
        id={ids.price}
        value={formPrice}
        tickSize={tickSize}
        currency={currency}
        className="col-span-2 row-start-2"
        onChange={setFormPrice}
        onBlur={() => setFormPrice(roundToTick(formPrice, tickSize))}
        onStep={(direction) => setFormPrice(adjustPrice(formPrice, tickSize, direction))}
      />
      <p
        className={cn(
          NOTE,
          'col-start-2 row-start-1 justify-self-end md:col-span-2 md:col-start-1 md:row-start-3 md:-mt-1 md:justify-self-start'
        )}
      >
        Tick size: <span className="font-mono text-text-2">{tickSize}</span>
      </p>
    </div>
  )

  const triggerField = (
    <Field label="Trigger Price" htmlFor={ids.trigger}>
      <PriceStepper
        id={ids.trigger}
        value={formTriggerPrice}
        tickSize={tickSize}
        currency={currency}
        onChange={setFormTriggerPrice}
        onBlur={() => setFormTriggerPrice(roundToTick(formTriggerPrice, tickSize))}
        onStep={(direction) =>
          setFormTriggerPrice(adjustPrice(formTriggerPrice, tickSize, direction))
        }
      />
    </Field>
  )

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        className={cn(
          'flex max-h-[calc(100dvh-2rem)] flex-col gap-0 overflow-hidden p-0 sm:max-w-[420px]',
          PHONE_SHEET
        )}
        aria-describedby={undefined}
        container={container}
        showCloseButton={false}
      >
        {/* The side rule: the whole ticket takes the side's colour. In
            Analyzer it is hatched, as every draft surface is. */}
        <div
          aria-hidden="true"
          className={cn(
            'h-1 shrink-0',
            isBuy
              ? 'bg-buy [.analyzer_&]:bg-[repeating-linear-gradient(135deg,var(--buy)_0_1.5px,var(--buy-soft)_1.5px_6px)]'
              : 'bg-sell [.analyzer_&]:bg-[repeating-linear-gradient(135deg,var(--sell)_0_1.5px,var(--sell-soft)_1.5px_6px)]'
          )}
        />
        {/* The phone sheet's grabber, as the app's other phone sheets draw
            it, in its own row so a title that wraps never runs into it. */}
        <span
          aria-hidden="true"
          className="mx-auto mt-1 h-1 w-9 shrink-0 rounded-full bg-line-strong md:hidden"
        />

        <DialogHeader className="shrink-0 flex-row items-center justify-between gap-3 pt-4 pr-4 pb-3 pl-5 max-md:pt-0 max-md:pr-1.5 max-md:pb-0 max-md:pl-4">
          {/* A long option symbol wraps to its own line rather than losing its strike. */}
          <DialogTitle className="flex min-w-0 flex-1 flex-wrap items-baseline gap-x-2 leading-6">
            <span className="shrink-0 whitespace-nowrap">Place Order -</span>
            <span
              className={cn(
                'shrink-0 font-mono font-medium whitespace-nowrap',
                isBuy ? 'text-buy' : 'text-sell'
              )}
            >
              {formAction}
            </span>
            <span className="min-w-0 max-w-full truncate font-mono text-sm leading-5 font-normal text-text-3">
              {symbol}
            </span>
          </DialogTitle>
          <span className={cn(MODE_PLATE, 'h-5 px-1.5')}>
            {appMode === 'live' ? 'Live' : 'Analyze'}
          </span>
          <DialogClose asChild>
            <CloseButton />
          </DialogClose>
        </DialogHeader>

        <div className="flex min-h-0 flex-col gap-4 overflow-y-auto px-5 pb-5 max-md:px-4">
          {/* Quote and depth - merged WebSocket + REST data */}
          <div className="flex flex-col gap-2">
            <QuoteHeader
              symbol={symbol}
              exchange={exchange_}
              ltp={mergedData.ltp}
              prevClose={mergedData.close}
              change={displayChange}
              changePercent={displayChangePercent}
              bidPrice={mergedData.bidPrice}
              askPrice={mergedData.askPrice}
              bidSize={mergedData.bidSize}
              askSize={mergedData.askSize}
              isLoading={isLoading}
              currency={currency}
            />

            {/* Market Depth Panel - only from WebSocket */}
            <MarketDepthPanel
              depth={mergedData.depth}
              isExpanded={isDepthExpanded}
              onToggle={() => setIsDepthExpanded(!isDepthExpanded)}
              maxLevels={5}
            />
          </div>

          {/* Action Toggle */}
          <Field label="Action">
            <div className="flex gap-2">
              {sideButton('BUY')}
              {sideButton('SELL')}
            </div>
          </Field>

          {/* Quantity, with the exchange beside it on cash equity */}
          <div className="flex gap-3">
            <Field
              label="Quantity"
              htmlFor={ids.quantity}
              className="flex-1"
              aside={
                // Cash equity trades in shares - there is no lot. Showing a
                // Lots/Units toggle and "Lot size: 1" on NSE/BSE is noise that
                // implies a concept the segment does not have.
                usesLots && (
                  <div className="flex h-8 gap-0.5 rounded-md bg-raised p-0.5 md:h-6 dark:bg-surface">
                    {modeButton('lots', 'Lots')}
                    {modeButton('shares', unitsWord(exchange_, symbol, lotSize))}
                  </div>
                )
              }
            >
              <div className="flex flex-col gap-1">
                <div className="relative">
                  {/* The figure sits at the right with its unit after it, as
                      "250 Shares". The padding is the unit's own width, so the
                      browser's spinner sits between the two and never under
                      the word. The unit describes the box to a screen reader. */}
                  <Input
                    id={ids.quantity}
                    type="number"
                    value={displayQuantity}
                    onChange={(e) => handleQuantityChange(e.target.value)}
                    min={1}
                    aria-describedby={unit ? ids.unit : undefined}
                    className={cn(CONTROL_HEIGHT, 'text-right font-mono')}
                    style={unit ? { paddingRight: `calc(${unit.length}ch + 1rem)` } : undefined}
                  />
                  {unit && (
                    <span
                      id={ids.unit}
                      className="pointer-events-none absolute inset-y-0 right-3 flex items-center font-mono text-base text-text-3 md:text-sm"
                    >
                      {unit}
                    </span>
                  )}
                </div>
                {usesLots && (
                  <div className="flex justify-between gap-2 tabular-nums">
                    <span className={NOTE}>
                      Lot size: <span className="font-mono text-text-2">{lotSize}</span>
                    </span>
                    {/* One element of plain text: the figure cannot take its
                        own span here without splitting the line. */}
                    <span className={NOTE}>Total qty: {formQuantity}</span>
                  </div>
                )}
              </div>
            </Field>

            {/* Exchange, for cash equity only. The same scrip is listed on both
                NSE and BSE, so the user picks where to route. Derivatives are
                contract-specific and stay on the exchange they came from. */}
            {isEquityExchange && (
              <Field label="Exchange" htmlFor={ids.exchange} className="w-28 shrink-0">
                <Select value={exchange_} onValueChange={setFormExchange}>
                  <SelectTrigger id={ids.exchange} className={cn(SELECT_HEIGHT, 'font-mono')}>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="NSE" className={cn(OPTION, 'font-mono')}>
                      NSE
                    </SelectItem>
                    <SelectItem value="BSE" className={cn(OPTION, 'font-mono')}>
                      BSE
                    </SelectItem>
                  </SelectContent>
                </Select>
              </Field>
            )}
          </div>

          {/* Price Type and Product in row */}
          {/* Side by side from the small breakpoint; a phone stacks them, or
              "NRML · Overnight" loses its word to the chevron. */}
          <div className={cn('grid grid-cols-1 gap-3', !isCrypto && 'sm:grid-cols-2')}>
            <Field label="Price Type" htmlFor={ids.priceType}>
              <Select
                value={formPriceType}
                onValueChange={(v) => setFormPriceType(v as typeof formPriceType)}
              >
                <SelectTrigger id={ids.priceType} className={SELECT_HEIGHT}>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {PRICE_TYPES.map((pt) => (
                    <SelectItem key={pt.value} value={pt.value} className={OPTION}>
                      {pt.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>
            {!isCrypto && (
              <Field label="Product" htmlFor={ids.product}>
                <Select
                  value={formProduct}
                  onValueChange={(v) => setFormProduct(v as typeof formProduct)}
                >
                  <SelectTrigger id={ids.product} className={SELECT_HEIGHT}>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {productTypes.map((pt) => (
                      <SelectItem key={pt.value} value={pt.value} className={OPTION}>
                        <span className="font-mono font-medium">{pt.label}</span>
                        <span className="text-text-3">·</span>
                        <span className="text-text-2">{pt.word}</span>
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>
            )}
          </div>

          {/* Price and trigger: side by side when the order takes both */}
          {needsPrice && needsTrigger ? (
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              {priceField}
              {triggerField}
            </div>
          ) : needsPrice ? (
            priceField
          ) : needsTrigger ? (
            triggerField
          ) : null}
        </div>

        {/* On a phone the row stands clear of the home indicator. */}
        <DialogFooter
          className={cn(
            'shrink-0 flex-row gap-2 border-t px-5 py-3 max-md:px-4 max-md:pb-[max(0.75rem,env(safe-area-inset-bottom))]',
            RULE
          )}
        >
          <Button
            variant="outline"
            size="lg"
            className={CONTROL_HEIGHT}
            onClick={() => onOpenChange(false)}
            disabled={isSubmitting}
          >
            Cancel
          </Button>
          <Button
            variant={isBuy ? 'buy' : 'sell'}
            size="lg"
            onClick={handleSubmit}
            disabled={!isValid() || isSubmitting}
            className={cn(CONTROL_HEIGHT, 'flex-1')}
          >
            {isSubmitting ? 'Placing...' : `Place ${formAction} Order`}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
