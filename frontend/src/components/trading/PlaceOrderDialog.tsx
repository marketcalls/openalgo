// components/trading/PlaceOrderDialog.tsx
// Reusable order placement dialog with real-time quotes and market depth
// Uses WebSocket for real-time data with REST API fallback (like Holdings/Positions)

import { useCallback, useState } from 'react'
import { tradingApi } from '@/api/trading'
import { Button } from '@/components/ui/button'
import {
  Dialog,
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
import { cn } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'
import { showToast } from '@/utils/toast'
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

// Product types based on exchange
const FNO_PRODUCT_TYPES = [
  { value: 'NRML', label: 'NRML' },
  { value: 'MIS', label: 'MIS' },
] as const

const EQUITY_PRODUCT_TYPES = [
  { value: 'CNC', label: 'CNC' },
  { value: 'MIS', label: 'MIS' },
] as const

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

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        className="sm:max-w-[420px]"
        aria-describedby={undefined}
        container={container}
      >
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <span>Place Order -</span>
            <span className={formAction === 'BUY' ? 'text-green-500' : 'text-red-500'}>
              {formAction}
            </span>
            <span className="text-muted-foreground font-normal text-sm truncate">{symbol}</span>
          </DialogTitle>
        </DialogHeader>

        <div className="space-y-4 py-2">
          {/* Quote Header - merged WebSocket + REST data */}
          <QuoteHeader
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
          />

          {/* Market Depth Panel - only from WebSocket */}
          <MarketDepthPanel
            depth={mergedData.depth}
            isExpanded={isDepthExpanded}
            onToggle={() => setIsDepthExpanded(!isDepthExpanded)}
            maxLevels={5}
          />

          {/* Action Toggle */}
          <div className="space-y-2">
            <Label className="text-xs">Action</Label>
            <div className="flex gap-2">
              <Button
                type="button"
                variant={formAction === 'BUY' ? 'default' : 'outline'}
                className={cn('flex-1', formAction === 'BUY' && 'bg-green-600 hover:bg-green-700')}
                onClick={() => setFormAction('BUY')}
              >
                BUY
              </Button>
              <Button
                type="button"
                variant={formAction === 'SELL' ? 'default' : 'outline'}
                className={cn('flex-1', formAction === 'SELL' && 'bg-red-600 hover:bg-red-700')}
                onClick={() => setFormAction('SELL')}
              >
                SELL
              </Button>
            </div>
          </div>

          {/* Quantity with Mode Toggle */}
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <Label className="text-xs">Quantity</Label>
              {/* Cash equity trades in shares - there is no lot. Showing a
                  Lots/Shares toggle and "Lot size: 1" on NSE/BSE is noise that
                  implies a concept the segment does not have. */}
              {usesLots && (
                <div className="flex gap-1">
                  <button
                    type="button"
                    onClick={() => setQuantityMode('lots')}
                    className={cn(
                      'px-2 py-0.5 text-[10px] rounded',
                      quantityMode === 'lots'
                        ? 'bg-primary text-primary-foreground'
                        : 'bg-muted text-muted-foreground hover:bg-muted/80'
                    )}
                  >
                    Lots
                  </button>
                  <button
                    type="button"
                    onClick={() => setQuantityMode('shares')}
                    className={cn(
                      'px-2 py-0.5 text-[10px] rounded',
                      quantityMode === 'shares'
                        ? 'bg-primary text-primary-foreground'
                        : 'bg-muted text-muted-foreground hover:bg-muted/80'
                    )}
                  >
                    Shares
                  </button>
                </div>
              )}
            </div>
            <Input
              type="number"
              value={displayQuantity}
              onChange={(e) => handleQuantityChange(e.target.value)}
              min={1}
            />
            {usesLots && (
              <div className="flex justify-between text-[10px] text-muted-foreground">
                <span>Lot size: {lotSize}</span>
                <span>Total qty: {formQuantity}</span>
              </div>
            )}
          </div>

          {/* Exchange, for cash equity only. The same scrip is listed on both
              NSE and BSE, so the user picks where to route. Derivatives are
              contract-specific and stay on the exchange they came from. */}
          {isEquityExchange && (
            <div className="space-y-2">
              <Label className="text-xs">Exchange</Label>
              <Select value={exchange_} onValueChange={setFormExchange}>
                <SelectTrigger>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="NSE">NSE</SelectItem>
                  <SelectItem value="BSE">BSE</SelectItem>
                </SelectContent>
              </Select>
            </div>
          )}

          {/* Price Type and Product in row */}
          <div className="grid grid-cols-2 gap-3">
            <div className="space-y-2">
              <Label className="text-xs">Price Type</Label>
              <Select
                value={formPriceType}
                onValueChange={(v) => setFormPriceType(v as typeof formPriceType)}
              >
                <SelectTrigger>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {PRICE_TYPES.map((pt) => (
                    <SelectItem key={pt.value} value={pt.value}>
                      {pt.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-2">
              <Label className="text-xs">Product</Label>
              <Select
                value={formProduct}
                onValueChange={(v) => setFormProduct(v as typeof formProduct)}
              >
                <SelectTrigger>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {productTypes.map((pt) => (
                    <SelectItem key={pt.value} value={pt.value}>
                      {pt.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          </div>

          {/* Price Input (conditional) */}
          {needsPrice && (
            <div className="space-y-2">
              <Label className="text-xs">Price</Label>
              <div className="flex gap-2">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="px-2"
                  onClick={() => setFormPrice(adjustPrice(formPrice, tickSize, 'down'))}
                >
                  -
                </Button>
                <Input
                  type="number"
                  value={formPrice}
                  onChange={(e) => setFormPrice(parseFloat(e.target.value) || 0)}
                  onBlur={() => setFormPrice(roundToTick(formPrice, tickSize))}
                  className="flex-1 text-center"
                  step={tickSize}
                  min={0}
                />
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="px-2"
                  onClick={() => setFormPrice(adjustPrice(formPrice, tickSize, 'up'))}
                >
                  +
                </Button>
              </div>
              <p className="text-[10px] text-muted-foreground">Tick size: {tickSize}</p>
            </div>
          )}

          {/* Trigger Price Input (conditional) */}
          {needsTrigger && (
            <div className="space-y-2">
              <Label className="text-xs">Trigger Price</Label>
              <div className="flex gap-2">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="px-2"
                  onClick={() =>
                    setFormTriggerPrice(adjustPrice(formTriggerPrice, tickSize, 'down'))
                  }
                >
                  -
                </Button>
                <Input
                  type="number"
                  value={formTriggerPrice}
                  onChange={(e) => setFormTriggerPrice(parseFloat(e.target.value) || 0)}
                  onBlur={() => setFormTriggerPrice(roundToTick(formTriggerPrice, tickSize))}
                  className="flex-1 text-center"
                  step={tickSize}
                  min={0}
                />
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="px-2"
                  onClick={() => setFormTriggerPrice(adjustPrice(formTriggerPrice, tickSize, 'up'))}
                >
                  +
                </Button>
              </div>
            </div>
          )}
        </div>

        <DialogFooter className="gap-2 sm:gap-0">
          <Button variant="outline" onClick={() => onOpenChange(false)} disabled={isSubmitting}>
            Cancel
          </Button>
          <Button
            onClick={handleSubmit}
            disabled={!isValid() || isSubmitting}
            className={cn(
              formAction === 'BUY'
                ? 'bg-green-600 hover:bg-green-700'
                : 'bg-red-600 hover:bg-red-700'
            )}
          >
            {isSubmitting ? 'Placing...' : `Place ${formAction} Order`}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
