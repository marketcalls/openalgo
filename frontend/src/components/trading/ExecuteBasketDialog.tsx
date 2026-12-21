import { AlertTriangle, CheckCircle2, Send, XCircle } from 'lucide-react'
import { useMemo, useState } from 'react'
import { type BasketOrderItem, type BasketOrderResult, tradingApi } from '@/api/trading'
import {
  CODE_TAG,
  MICRO_LABEL,
  PHONE_SHEET,
  RULE,
  SEGMENT_TRACK,
  SHEET_BUTTON,
  segmentClass,
  sideChipClass,
} from '@/components/strategy-builder/tags'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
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
  extractSlicedErrorReply,
  formatSlicedOrderOutcome,
  planOrderSlices,
} from '@/lib/orderSlicing'
import { type ExecutableStrategyLeg, isLegExecutable, type StrategyLeg } from '@/lib/strategyMath'
import { cn } from '@/lib/utils'
import { showToast } from '@/utils/toast'

/**
 * Basket execution dialog for the Strategy Builder.
 *
 * Minimal controls by design — per-leg rows show only Include / side /
 * symbol / qty / price. Product (NRML|MIS) and Pricetype (LIMIT|MKT) are
 * single global controls that stamp every leg. Strategy name is
 * read-only and framed by the parent. Exchange is whatever the parent
 * resolves — NFO, BFO, or any crypto code pass through unchanged.
 *
 * Symbol format and order constants follow docs/prompt/symbols.md and
 * docs/prompt/order-constants.md.
 */

type PriceType = 'LIMIT' | 'MARKET'
type ProductType = 'NRML' | 'MIS'

const PRODUCT_TYPES: ProductType[] = ['NRML', 'MIS']

interface RowState {
  legId: string
  contractKey: string
  include: boolean
  symbol: string
  action: 'BUY' | 'SELL'
  segment: 'OPTION' | 'FUTURE'
  optionType?: 'CE' | 'PE'
  /** Lots the user buys/sells. Contract quantity = lots × lotSize. */
  lots: number
  /** Broker lot size (from the symbol / option-chain service). */
  lotSize: number
  /** Exchange freeze limit for this leg (0 when unconfigured). */
  freezeQty: number
  price: number | null
  tickSize: number
}

export interface ExecuteBasketDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  legs: StrategyLeg[]
  /** Exchange attached to every leg (NFO / BFO / crypto code). */
  exchange: string
  /** Optional fallback freeze quantity shared by legs on one underlying. */
  freezeQty?: number
  /** Read-only strategy name — auto-framed by the parent. */
  strategyName: string
  apiKey: string
}

function toScaledInteger(value: number): { coefficient: bigint; exponent: number } {
  const [significand, exponentText] = value.toString().toLowerCase().split('e')
  const decimalPoint = significand.indexOf('.')
  const fractionDigits = decimalPoint === -1 ? 0 : significand.length - decimalPoint - 1
  return {
    coefficient: BigInt(significand.replace('.', '')),
    exponent: (exponentText ? Number(exponentText) : 0) - fractionDigits,
  }
}

function scaledIntegerToNumber(coefficient: bigint, exponent: number): number {
  return Number(`${coefficient}e${exponent}`)
}

/** Snap `value` to the nearest multiple of `tick` with exact decimal half-up rounding. */
function roundToTick(value: number, tick: number): number | null {
  if (!Number.isFinite(value) || value <= 0) return null
  if (!Number.isFinite(tick) || tick <= 0) return null
  const valueParts = toScaledInteger(value)
  const tickParts = toScaledInteger(tick)
  let numerator = valueParts.coefficient
  let denominator = tickParts.coefficient
  if (valueParts.exponent > tickParts.exponent) {
    numerator *= 10n ** BigInt(valueParts.exponent - tickParts.exponent)
  } else if (tickParts.exponent > valueParts.exponent) {
    denominator *= 10n ** BigInt(tickParts.exponent - valueParts.exponent)
  }

  let multiples = numerator / denominator
  if ((numerator % denominator) * 2n >= denominator) multiples += 1n
  const rounded = scaledIntegerToNumber(multiples * tickParts.coefficient, tickParts.exponent)
  return Number.isFinite(rounded) && rounded > 0 ? rounded : null
}

function contractKey(leg: StrategyLeg): string {
  return [
    leg.id,
    leg.exchange ?? '',
    leg.symbol,
    leg.segment,
    leg.expiry,
    leg.strike ?? '',
    leg.optionType ?? '',
    leg.side,
  ].join('|')
}

function rowFromLeg(leg: StrategyLeg, defaultFreezeQty = 0): RowState {
  if (!isLegExecutable(leg)) throw new Error('Rows require executable legs')
  return {
    legId: leg.id,
    contractKey: contractKey(leg),
    include: true,
    symbol: leg.symbol,
    action: leg.side,
    segment: leg.segment,
    optionType: leg.optionType,
    lots: leg.lots,
    lotSize: leg.lotSize,
    freezeQty: leg.freezeQty ?? defaultFreezeQty,
    price: roundToTick(leg.price, leg.tickSize),
    tickSize: leg.tickSize,
  }
}

/**
 * Rows for an open basket after the market data under it changed: matched to
 * the previous rows by exact contract, so a trader's edits and deselections
 * stay with the contract they were made on.
 */
function reconcileRows(
  previous: RowState[],
  legs: ExecutableStrategyLeg[],
  defaultFreezeQty = 0
): RowState[] {
  const previousByContract = new Map(previous.map((row) => [row.contractKey, row]))
  return legs.map((leg) => {
    const existing = previousByContract.get(contractKey(leg))
    if (!existing) return rowFromLeg(leg, defaultFreezeQty)
    return {
      ...existing,
      // These are broker-owned metadata, not user choices.
      lotSize: leg.lotSize,
      tickSize: leg.tickSize,
      freezeQty: leg.freezeQty ?? defaultFreezeQty,
    }
  })
}

/**
 * The basket's rows, reset only for a fresh open. While open, market updates
 * reconcile by the exact contract identity so edits and deselections are never
 * silently lost. Done while rendering, as React allows for state that follows a
 * prop, so a fresh open never shows the previous basket for a frame.
 */
function useBasketRows(
  open: boolean,
  legs: ExecutableStrategyLeg[],
  defaultFreezeQty: number,
  onFreshOpen: () => void
) {
  const [rows, setRows] = useState<RowState[]>([])
  const [synced, setSynced] = useState({ open: false, legs, defaultFreezeQty })
  if (
    synced.open !== open ||
    (open && (synced.legs !== legs || !Object.is(synced.defaultFreezeQty, defaultFreezeQty)))
  ) {
    const isFreshOpen = open && !synced.open
    setSynced({ open, legs, defaultFreezeQty })
    if (isFreshOpen) {
      onFreshOpen()
      setRows(legs.map((leg) => rowFromLeg(leg, defaultFreezeQty)))
    } else if (open) {
      setRows((previous) => reconcileRows(previous, legs, defaultFreezeQty))
    }
  }
  return [rows, setRows] as const
}

export function ExecuteBasketDialog({
  open,
  onOpenChange,
  legs,
  exchange,
  freezeQty = 0,
  strategyName,
  apiKey,
}: ExecuteBasketDialogProps) {
  const executableLegs = useMemo(() => legs.filter(isLegExecutable), [legs])
  const [product, setProduct] = useState<ProductType>('NRML')
  const [pricetype, setPricetype] = useState<PriceType>('LIMIT')
  const [submitting, setSubmitting] = useState(false)
  const [results, setResults] = useState<BasketOrderResult[] | null>(null)
  const [rows, setRows] = useBasketRows(open, executableLegs, freezeQty, () => {
    setResults(null)
    setProduct('NRML')
    setPricetype('LIMIT')
  })

  const updateRow = (legId: string, patch: Partial<RowState>) =>
    setRows((prev) => prev.map((r) => (r.legId === legId ? { ...r, ...patch } : r)))

  const includedRows = rows.filter((r) => r.include)
  const hasInvalidLimitPrice =
    pricetype === 'LIMIT' &&
    includedRows.some((r) => r.price === null || !Number.isFinite(r.price) || r.price <= 0)
  const canSubmit =
    !submitting &&
    includedRows.length > 0 &&
    strategyName.trim().length > 0 &&
    !!apiKey &&
    !hasInvalidLimitPrice

  const handleExecute = async () => {
    if (!canSubmit) return

    // Build payload per docs/prompt/services_documentation.md (BasketOrder).
    // Contract quantity = lots × lotSize — the broker API expects contracts.
    // Final tick-snap here in case the user hit Execute before blurring
    // a manually-edited price input.
    const normalizedRows = includedRows.map((row) => ({
      row,
      price: pricetype === 'LIMIT' ? roundToTick(row.price ?? 0, row.tickSize) : 0,
    }))
    if (pricetype === 'LIMIT') {
      const bad = normalizedRows.find(
        ({ price }) => price === null || !Number.isFinite(price) || price <= 0
      )
      if (bad) {
        updateRow(bad.row.legId, { price: null })
        showToast.error(`${bad.row.symbol}: LIMIT needs a valid price`)
        return
      }
    }
    const orders: BasketOrderItem[] = normalizedRows.map(({ row, price }) => ({
      symbol: row.symbol,
      exchange,
      action: row.action,
      quantity: row.lots * row.lotSize,
      pricetype,
      product,
      price: price ?? 0,
      trigger_price: 0,
    }))

    setSubmitting(true)
    try {
      const resp = await tradingApi.placeBasketOrder(apiKey, strategyName.trim(), orders)
      const outcome = formatSlicedOrderOutcome(resp)
      if (resp.status !== 'success' && resp.status !== 'partial') {
        if (outcome.hasUncertain) setResults(resp.results ?? [])
        showToast.error(outcome.message, 'orders')
        setSubmitting(false)
        return
      }
      const resultList = resp.results ?? []
      setResults(resultList)
      const successCount = resultList.filter((r) => r.status === 'success').length
      const failCount = resultList.length - successCount
      if (resp.status === 'success' && failCount === 0) {
        const msg =
          outcome.orderIds.length > resultList.length
            ? `Basket placed: ${successCount}/${resultList.length} legs (${outcome.orderIds.length} slices)`
            : `Basket placed: ${successCount}/${resultList.length} orders`
        showToast.success(msg, 'orders')
        setTimeout(() => onOpenChange(false), 800)
      } else {
        showToast.warning(outcome.message, 'orders')
      }
    } catch (err) {
      const sliced = extractSlicedErrorReply(err)
      if (sliced) {
        const outcome = formatSlicedOrderOutcome(sliced)
        setResults((sliced.results as BasketOrderResult[]) ?? [])
        if (outcome.kind === 'partial') showToast.warning(outcome.message, 'orders')
        else showToast.error(outcome.message, 'orders')
      } else {
        const msg = err instanceof Error ? err.message : 'Network error'
        showToast.error(`Basket order error: ${msg}`, 'orders')
      }
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className={cn('max-w-2xl', PHONE_SHEET)}>
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Send className="size-4 text-text-2" /> Execute Basket Order
          </DialogTitle>
          <DialogDescription className="flex flex-wrap items-center gap-2 text-xs">
            <span className="text-text-3">Strategy</span>
            <span
              className="min-w-0 rounded-sm bg-raised px-1.5 font-mono text-xs leading-5 text-foreground [overflow-wrap:anywhere]"
              title={strategyName}
            >
              {strategyName}
            </span>
            <span className="text-text-3">·</span>
            <span className="text-text-3">Exchange</span>
            <span className="rounded-sm bg-raised px-1.5 font-mono text-xs leading-5 text-foreground">
              {exchange}
            </span>
          </DialogDescription>
        </DialogHeader>

        {/* Global controls — compact inline row */}
        <div className="flex min-w-0 max-w-full flex-col gap-3 sm:flex-row sm:items-end sm:gap-4">
          <div className="min-w-0 flex-1 space-y-1">
            <Label className={MICRO_LABEL}>Product Type</Label>
            <fieldset aria-label="Product type" className={SEGMENT_TRACK}>
              {PRODUCT_TYPES.map((p) => (
                <button
                  key={p}
                  type="button"
                  aria-pressed={product === p}
                  onClick={() => setProduct(p)}
                  disabled={submitting || !!results}
                  className={segmentClass(product === p)}
                >
                  {p}
                </button>
              ))}
            </fieldset>
          </div>
          <div className="min-w-0 flex-1 space-y-1">
            <Label className={MICRO_LABEL}>Price Type</Label>
            <fieldset aria-label="Price type" className={SEGMENT_TRACK}>
              <button
                type="button"
                aria-pressed={pricetype === 'LIMIT'}
                onClick={() => setPricetype('LIMIT')}
                disabled={submitting || !!results}
                className={segmentClass(pricetype === 'LIMIT')}
              >
                LIMIT
              </button>
              <button
                type="button"
                aria-pressed={pricetype === 'MARKET'}
                onClick={() => setPricetype('MARKET')}
                disabled={submitting || !!results}
                className={segmentClass(pricetype === 'MARKET')}
              >
                MKT
              </button>
            </fieldset>
          </div>
        </div>

        {/* Leg rows — compact rectangular grid. Symbol + side badges share
            one flex cell so the OpenAlgo symbol has the maximum possible
            width and wraps rather than truncates on narrow viewports. Below
            640 a row is two lines: the symbol, then its lot line beside the
            Lots and Price inputs. */}
        <div className={cn('overflow-hidden border-y', RULE)}>
          {/* Header */}
          <div
            className={cn(
              'grid grid-cols-[32px_1fr_72px_104px] items-center gap-2 border-b px-1 py-2 text-xs leading-4 font-medium tracking-[0.06em] text-text-3 uppercase max-sm:grid-cols-[32px_minmax(0,1fr)_64px_96px]',
              RULE
            )}
          >
            <span className="text-center">Use</span>
            <span>Symbol</span>
            <span className="text-right">Lots</span>
            <span className="text-right">Price</span>
          </div>
          {/* Body */}
          <div className="max-h-[40vh] overflow-y-auto">
            {rows.length === 0 ? (
              <div className="p-6 text-center text-sm text-text-2">
                No active legs in the strategy.
              </div>
            ) : (
              rows.map((r, idx) => {
                const result = results?.find((x) => x.symbol === r.symbol)
                const priceErrorId = `basket-limit-price-error-${idx}`
                const legQty = r.lots * r.lotSize
                const legSlice = planOrderSlices(legQty, r.lotSize, r.freezeQty)
                const legOutcome = result ? formatSlicedOrderOutcome(result, legQty) : null
                return (
                  <div
                    key={r.legId}
                    className={cn(
                      'grid grid-cols-[32px_1fr_72px_104px] items-start gap-2 px-1 py-2 text-sm max-sm:grid-cols-[32px_minmax(0,1fr)_64px_96px]',
                      idx !== rows.length - 1 && cn('border-b', RULE),
                      !r.include && 'opacity-50',
                      result?.status === 'error' && 'bg-loss-soft',
                      result?.status === 'partial' && 'bg-warning-soft'
                    )}
                  >
                    {/* Include */}
                    <div className="flex h-8 items-center justify-center max-sm:col-start-1 max-sm:row-start-1 max-sm:h-5">
                      <Checkbox
                        aria-label={`Include ${r.symbol}`}
                        checked={r.include}
                        onCheckedChange={(v) => updateRow(r.legId, { include: v === true })}
                        disabled={submitting || !!results}
                      />
                    </div>

                    {/* Symbol cell — side/type badges inline, full OpenAlgo
                        symbol wraps onto a second line if needed (break-all)
                        instead of truncating. */}
                    <div className="min-w-0 max-sm:contents">
                      <div className="flex flex-wrap items-center gap-x-1.5 gap-y-1 max-sm:col-span-3 max-sm:col-start-2 max-sm:row-start-1">
                        <span className={cn(sideChipClass(r.action), 'size-5')}>
                          {r.action === 'BUY' ? 'B' : 'S'}
                        </span>
                        {r.segment === 'OPTION' && r.optionType && (
                          <span className={CODE_TAG}>{r.optionType}</span>
                        )}
                        {r.segment === 'FUTURE' && <span className={CODE_TAG}>FUT</span>}
                        <span
                          className="font-mono text-xs leading-4 font-medium break-all"
                          title={r.symbol}
                        >
                          {r.symbol}
                        </span>
                      </div>
                      <div className="min-w-0 max-sm:col-start-2 max-sm:row-start-2 max-sm:self-center">
                        <div className="mt-0.5 font-mono text-xs leading-4 text-text-3">
                          <span className="whitespace-nowrap">Lot size: {r.lotSize}</span> ·{' '}
                          <span className="whitespace-nowrap">Qty: {legQty}</span>
                          {legSlice.isSliced && (
                            <span className="ml-2 whitespace-nowrap text-info">
                              {legSlice.slices} slices, max {legSlice.effectiveCap}
                            </span>
                          )}
                        </div>
                        {result && legOutcome && (
                          <div className="mt-0.5 flex items-center gap-1 text-xs leading-4">
                            {result.status === 'success' ? (
                              <>
                                <CheckCircle2 className="size-3 shrink-0 text-profit" />
                                <span className="min-w-0 font-mono text-profit [overflow-wrap:anywhere]">
                                  {legOutcome.orderIds.length > 1
                                    ? `${legOutcome.orderIds.length} slices (#${legOutcome.orderIds[0]}...)`
                                    : `#${result.orderid}`}
                                </span>
                              </>
                            ) : result.status === 'partial' ? (
                              <>
                                <AlertTriangle className="size-3 shrink-0 text-warning" />
                                <span
                                  className="min-w-0 text-warning [overflow-wrap:anywhere]"
                                  title={legOutcome.message}
                                >
                                  {legOutcome.message}
                                </span>
                              </>
                            ) : (
                              <>
                                <XCircle className="size-3 shrink-0 text-loss" />
                                <span
                                  className="min-w-0 text-loss [overflow-wrap:anywhere]"
                                  title={legOutcome.message}
                                >
                                  {legOutcome.message}
                                </span>
                              </>
                            )}
                          </div>
                        )}
                      </div>
                    </div>

                    {/* Lots — user edits lots; contract qty = lots × lotSize
                        is computed at payload build time. */}
                    <Input
                      type="number"
                      aria-label={`Lots for ${r.symbol}`}
                      min={1}
                      step={1}
                      value={r.lots}
                      onChange={(e) =>
                        updateRow(r.legId, {
                          lots: Math.max(1, Math.floor(Number(e.target.value) || 1)),
                        })
                      }
                      disabled={submitting || !!results || !r.include}
                      className="h-11 text-right font-mono text-sm max-sm:col-start-3 max-sm:row-start-2 md:h-8"
                    />

                    {/* Price (disabled for MARKET) — snapped to the leg's
                        tick size on blur so users never see floating-point
                        drift like 185.85000000000002. */}
                    <Input
                      type="number"
                      aria-label={`Limit price for ${r.symbol}`}
                      aria-invalid={r.price === null}
                      aria-describedby={r.price === null ? priceErrorId : undefined}
                      min={0}
                      step={r.tickSize}
                      value={r.price ?? ''}
                      onChange={(e) => updateRow(r.legId, { price: Number(e.target.value) || 0 })}
                      onBlur={(e) => {
                        const snapped = roundToTick(Number(e.target.value) || 0, r.tickSize)
                        updateRow(r.legId, { price: snapped })
                      }}
                      disabled={submitting || !!results || pricetype !== 'LIMIT' || !r.include}
                      placeholder={pricetype === 'MARKET' ? 'MKT' : '0.00'}
                      className="h-11 text-right font-mono text-sm max-sm:col-start-4 max-sm:row-start-2 md:h-8"
                    />
                    {r.price === null && (
                      <span
                        id={priceErrorId}
                        role="alert"
                        className="col-span-full text-xs leading-4 text-loss"
                      >
                        {r.symbol}: price is outside the supported tick range
                      </span>
                    )}
                  </div>
                )
              })
            )}
          </div>
        </div>

        <DialogFooter className="sm:items-center sm:justify-between">
          <div className="font-mono text-xs text-text-3 max-sm:text-center">
            {includedRows.length} of {rows.length} legs selected
          </div>
          <div className="flex flex-col-reverse gap-2 sm:flex-row sm:items-center">
            <Button
              variant="outline"
              className={SHEET_BUTTON}
              onClick={() => onOpenChange(false)}
              disabled={submitting}
            >
              {results ? 'Close' : 'Cancel'}
            </Button>
            <Button
              className={SHEET_BUTTON}
              onClick={handleExecute}
              disabled={!canSubmit || !!results}
            >
              <Send />
              {submitting ? 'Placing…' : `Execute (${includedRows.length})`}
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
