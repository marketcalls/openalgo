/**
 * SetSLDialog — configure a leg's stop-loss and optional auto-trailing.
 * Configure a leg's stop-loss: initial stop-loss + trailing step + enable toggle + target.
 */
import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import {
  Dialog,
  DialogContent,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { KeyValueList } from '@/components/ui/key-value-list'
import { Label } from '@/components/ui/label'
import type { SLState } from '@/hooks/useTrailingSL'
import { priceDecimals } from '@/lib/scalpingPrice'
import { cn } from '@/lib/utils'
import type { ScalpingAction, ScalpingProduct, SelectedLeg } from '@/types/scalping'

// A sheet from the bottom edge on a phone, a 440 dialog above it.
const SHEET =
  'sm:max-w-[440px] max-md:top-auto max-md:bottom-0 max-md:left-0 max-md:max-h-[90dvh] max-md:max-w-none max-md:translate-x-0 max-md:translate-y-0 max-md:overflow-y-auto max-md:rounded-b-none max-md:p-4 max-md:pb-[calc(1rem+env(safe-area-inset-bottom))]'
// Prices are figures: mono and right-aligned, touch height on a phone.
const FIGURE_INPUT = 'h-11 text-right font-mono md:h-9'
const FOOTER_BUTTON = 'max-md:h-11 max-md:text-base'

interface SetSLDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  leg: SelectedLeg | null
  product: ScalpingProduct
  side: ScalpingAction
  /** Undefined when neither the broker nor the feed has given a price. */
  entryPrice: number | undefined
  quantity: number
  ltp?: number
  existing?: SLState
  onSave: (sl: SLState) => void
  onClear?: () => void
}

export function SetSLDialog({
  open,
  onOpenChange,
  leg,
  product,
  side,
  entryPrice,
  quantity,
  ltp,
  existing,
  onSave,
  onClear,
}: SetSLDialogProps) {
  const [stoploss, setStoploss] = useState('')
  const [trailingEnabled, setTrailingEnabled] = useState(false)
  const [trailingStep, setTrailingStep] = useState('')
  const [targetPrice, setTargetPrice] = useState('')

  // Seed fields when the dialog opens, and again if the stop it was opened
  // for changes while it is open. Done during render, against the inputs the
  // fields were last seeded from, so the dialog never paints one frame of the
  // previous leg's values the way an effect would.
  const [seededFrom, setSeededFrom] = useState<{ open: boolean; existing?: SLState }>({
    open: false,
    existing,
  })
  if (open !== seededFrom.open || existing !== seededFrom.existing) {
    setSeededFrom({ open, existing })
    if (open) {
      setStoploss(existing ? String(existing.initialSl) : '')
      setTrailingEnabled(existing ? existing.trailingEnabled : false)
      setTrailingStep(existing?.trailingStep ? String(existing.trailingStep) : '')
      setTargetPrice(existing?.target ? String(existing.target) : '')
    }
  }

  // Currency derivatives (CDS/BCD) display to 4 decimals; everything else to 2.
  const decimals = priceDecimals(leg?.exchange)

  // Reference price for validating stop direction: prefer live LTP, else entry.
  const slNum = Number(stoploss)
  const refPrice = ltp != null && ltp > 0 ? ltp : (entryPrice ?? 0)
  let directionError = ''
  if (Number.isFinite(slNum) && slNum > 0 && refPrice > 0) {
    if (side === 'BUY' && slNum >= refPrice) {
      directionError = `Long (BUY): stop-loss must be below ${refPrice.toFixed(decimals)}`
    } else if (side === 'SELL' && slNum <= refPrice) {
      directionError = `Short (SELL): stop-loss must be above ${refPrice.toFixed(decimals)}`
    }
  }

  // Target must be on the PROFIT side, or it would trigger an immediate exit.
  const tgtNum = Number(targetPrice)
  let targetError = ''
  if (Number.isFinite(tgtNum) && tgtNum > 0 && refPrice > 0) {
    if (side === 'BUY' && tgtNum <= refPrice) {
      targetError = `Long (BUY): target must be above ${refPrice.toFixed(decimals)}`
    } else if (side === 'SELL' && tgtNum >= refPrice) {
      targetError = `Short (SELL): target must be below ${refPrice.toFixed(decimals)}`
    }
  }

  // Trailing enabled with a non-positive step would appear active but never move.
  const stepNum = Number(trailingStep)
  const trailingError =
    trailingEnabled && !(Number.isFinite(stepNum) && stepNum > 0)
      ? 'Trailing step must be greater than 0'
      : ''

  // An entry of 0 would start trailing a long at once.
  const entry = [entryPrice, ltp, existing?.entry].find((price) => price != null && price > 0)

  const handleSave = () => {
    if (!leg || entry === undefined) return
    const sl = Number(stoploss)
    if (!Number.isFinite(sl) || sl <= 0) return
    if (quantity <= 0) return
    // Block wrong-side stop/target (immediate exit) and an inert trailing config.
    if (directionError || targetError || trailingError) return
    const step = Number(trailingStep)
    const tgt = Number(targetPrice)
    onSave({
      symbol: leg.symbol,
      exchange: leg.exchange,
      product,
      side,
      entry,
      quantity,
      initialSl: sl,
      trailingEnabled,
      trailingStep: Number.isFinite(step) && step > 0 ? step : 0,
      highestPrice: entry,
      lowestPrice: entry,
      currentSl: sl,
      target: Number.isFinite(tgt) && tgt > 0 ? tgt : 0,
      active: true,
    })
    onOpenChange(false)
  }

  const fieldError = (error: string | null | undefined) =>
    error ? 'border-loss focus-visible:border-loss focus-visible:ring-loss/30' : undefined

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className={SHEET}>
        <span
          aria-hidden="true"
          className="mx-auto -mt-1 h-1 w-9 rounded-full bg-line-strong md:hidden"
        />
        <DialogHeader>
          <DialogTitle>
            SL · Target · Trailing —{' '}
            <span className="inline-block max-w-full font-mono font-medium break-all">
              {leg?.symbol ?? ''}
            </span>
          </DialogTitle>
        </DialogHeader>

        <div className="flex flex-col gap-4">
          <KeyValueList
            columns={2}
            items={[
              { label: 'Entry', value: entry?.toFixed(decimals) },
              { label: 'LTP', value: ltp != null ? ltp.toFixed(decimals) : undefined },
              { label: 'Side', value: side, tone: side === 'BUY' ? 'buy' : 'sell' },
              { label: 'Qty', value: quantity },
            ]}
          />

          {quantity <= 0 && (
            <p className="text-xs leading-4 text-loss">
              No quantity for this leg yet — open a position (or wait for chain data) before setting
              a stop-loss.
            </p>
          )}

          {quantity > 0 && entry === undefined && (
            <p className="text-xs leading-4 text-loss">
              No price is known for this leg yet. Wait for one before setting a stop-loss.
            </p>
          )}

          <div className="flex flex-col gap-1.5">
            <Label htmlFor="sl-price">Stop-loss price</Label>
            <Input
              id="sl-price"
              type="number"
              inputMode="decimal"
              value={stoploss}
              onChange={(e) => setStoploss(e.target.value)}
              placeholder="e.g. 270"
              className={cn(FIGURE_INPUT, fieldError(directionError))}
            />
            {directionError && <p className="text-xs leading-4 text-loss">{directionError}</p>}
          </div>

          <label className="flex min-h-11 items-center gap-2 md:min-h-0">
            <Checkbox
              checked={trailingEnabled}
              onCheckedChange={(v) => setTrailingEnabled(v === true)}
              className="max-md:size-5"
            />
            <span className="text-base md:text-sm">Enable trailing stop-loss</span>
          </label>

          {trailingEnabled && (
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="sl-step">Trailing step</Label>
              <Input
                id="sl-step"
                type="number"
                inputMode="decimal"
                value={trailingStep}
                onChange={(e) => setTrailingStep(e.target.value)}
                placeholder="e.g. 2"
                className={cn(FIGURE_INPUT, fieldError(trailingError))}
              />
              <p className="text-xs leading-4 text-text-2">
                Trailing starts only once price is ≥1 in profit; the stop only moves in your favor.
              </p>
              {trailingError && <p className="text-xs leading-4 text-loss">{trailingError}</p>}
            </div>
          )}

          <div className="flex flex-col gap-1.5">
            <Label htmlFor="sl-target">Target price (optional)</Label>
            <Input
              id="sl-target"
              type="number"
              inputMode="decimal"
              value={targetPrice}
              onChange={(e) => setTargetPrice(e.target.value)}
              placeholder={side === 'BUY' ? 'above entry' : 'below entry'}
              className={cn(FIGURE_INPUT, fieldError(targetError))}
            />
            {targetError && <p className="text-xs leading-4 text-loss">{targetError}</p>}
          </div>
        </div>

        <DialogFooter className="-mx-5 gap-2 border-t border-line px-5 pt-4 max-md:-mx-4 max-md:px-4">
          {existing && onClear && (
            <Button
              variant="danger-outline"
              className={FOOTER_BUTTON}
              onClick={() => {
                onClear()
                onOpenChange(false)
              }}
            >
              Clear SL
            </Button>
          )}
          <Button variant="outline" className={FOOTER_BUTTON} onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            className={FOOTER_BUTTON}
            onClick={handleSave}
            disabled={
              quantity <= 0 ||
              entry === undefined ||
              !stoploss ||
              !!directionError ||
              !!targetError ||
              !!trailingError
            }
          >
            Save
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
