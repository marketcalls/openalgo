import { Minus, Plus } from 'lucide-react'
import { useMemo, useState } from 'react'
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
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { strikeMoneyness } from '@/lib/strategyMath'
import type { StrategyTemplate, TemplateLeg } from '@/lib/strategyTemplates'
import {
  resolveExpiryOffset,
  resolveListedContract,
  resolveStrikeOffset,
  validateTemplateStrikeTopology,
} from '@/lib/templateResolution'
import { cn } from '@/lib/utils'
import type { OptionStrike } from '@/types/option-chain'
import {
  CODE_TAG,
  DIVIDE_RULE,
  MICRO_LABEL,
  moneynessTagClass,
  PHONE_SHEET,
  RULE,
  SHEET_BUTTON,
} from './tags'

export interface ResolvedTemplateLeg extends TemplateLeg {
  resolvedStrike: number
  /** Resolved expiry for this specific leg (may differ from header expiry for calendars/diagonals). */
  resolvedExpiry: string
  price: number
  symbol: string | null
}

export interface TemplateDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  template: StrategyTemplate | null
  expiry: string
  expiries: string[]
  onExpiryChange: (e: string) => void
  chain: OptionStrike[] | null
  atmStrike: number | null
  /** Common strike increment in the chain (e.g. 50 for NIFTY). */
  strikeStep: number
  onConfirm: (legs: ResolvedTemplateLeg[], totalLots: number) => void | Promise<void>
}

export function TemplateDialog({
  open,
  onOpenChange,
  template,
  expiry,
  expiries,
  onExpiryChange,
  chain,
  atmStrike,
  strikeStep,
  onConfirm,
}: TemplateDialogProps) {
  const [lots, setLots] = useState(1)
  const [strikeOverrides, setStrikeOverrides] = useState<Record<number, number>>({})
  const [isConfirming, setIsConfirming] = useState(false)

  // Reset when the template changes, while rendering, so its old strikes never paint.
  const [shownTemplateId, setShownTemplateId] = useState(template?.id)
  if (template?.id !== shownTemplateId) {
    setShownTemplateId(template?.id)
    setStrikeOverrides({})
    setLots(1)
    setIsConfirming(false)
  }

  const strikes = useMemo(
    () =>
      Array.from(new Set(chain?.map((strike) => strike.strike) ?? [])).sort(
        (left, right) => left - right
      ),
    [chain]
  )

  const resolution = useMemo<{
    legs: ResolvedTemplateLeg[]
    errors: string[]
    strikeErrorIndexes: Set<number>
    expiryInvalid: boolean
  }>(() => {
    if (!template || atmStrike === null || chain === null) {
      return { legs: [], errors: [], strikeErrorIndexes: new Set(), expiryInvalid: false }
    }

    const unresolvedTopology: Array<{
      strikeOffset: number
      resolvedStrike: number | null
    }> = []
    const errors: string[] = []
    const strikeErrorIndexes = new Set<number>()
    let expiryInvalid = false
    const legs = template.legs.map((leg, idx) => {
      const override = strikeOverrides[idx]
      const listedStrike = resolveStrikeOffset(strikes, atmStrike, leg.strikeOffset)
      const resolvedStrike = override ?? listedStrike
      unresolvedTopology.push({ strikeOffset: leg.strikeOffset, resolvedStrike })

      const offset = leg.expiryOffset ?? 0
      const listedExpiry = resolveExpiryOffset(expiries, expiry, offset)
      if (listedExpiry === null) {
        expiryInvalid = true
        errors.push(
          offset > 0
            ? `A later expiry is required for ${template.name}.`
            : `The selected expiry cannot resolve every leg in ${template.name}.`
        )
      }
      const resolvedExpiry = listedExpiry ?? expiry
      const displayStrike = resolvedStrike ?? atmStrike
      if (resolvedStrike === null) strikeErrorIndexes.add(idx)

      // Chain symbols are only available for the currently-loaded expiry.
      // For legs on a different expiry the caller rebuilds the symbol from
      // scratch via buildOptionSymbol.
      const canUseChain = resolvedExpiry === expiry
      const side = canUseChain ? resolveListedContract(chain, displayStrike, leg.optionType) : null
      if (canUseChain && resolvedStrike !== null && side === null) {
        strikeErrorIndexes.add(idx)
        errors.push(
          `The required ${leg.optionType} contract at ${displayStrike} is not available in the loaded option chain.`
        )
      }
      return {
        ...leg,
        resolvedStrike: displayStrike,
        resolvedExpiry,
        price: side?.ltp ?? 0,
        symbol: side?.symbol ?? null,
      }
    })

    const topologyErrors = validateTemplateStrikeTopology(unresolvedTopology)
    if (topologyErrors.length > 0) {
      for (let index = 0; index < template.legs.length; index += 1) {
        strikeErrorIndexes.add(index)
      }
    }
    errors.push(...topologyErrors)
    return {
      legs,
      errors: Array.from(new Set(errors)),
      strikeErrorIndexes,
      expiryInvalid,
    }
  }, [template, atmStrike, chain, strikes, strikeOverrides, expiry, expiries])

  const resolved = resolution.legs
  const validationErrors = resolution.errors
  const expiryInvalid = resolution.expiryInvalid
  const validationErrorId = 'template-validation-error'

  if (!template) return null

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className={cn('max-w-md', PHONE_SHEET)}>
        <DialogHeader>
          <DialogTitle>{template.name}</DialogTitle>
          <DialogDescription>{template.description}</DialogDescription>
        </DialogHeader>

        <div className="space-y-3">
          <div className={cn('divide-y border-y', RULE, DIVIDE_RULE)}>
            {resolved.map((leg, idx) => {
              const multiExpiry = leg.resolvedExpiry !== expiry
              const strikeInvalid = resolution.strikeErrorIndexes.has(idx)
              const moneyness = strikeMoneyness(
                leg.resolvedStrike,
                atmStrike,
                strikeStep,
                leg.optionType
              )
              return (
                // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- a row is the template's leg at that position: the template's legs never reorder and strikeOverrides is keyed by the same position
                <div
                  key={idx}
                  className="flex min-h-14 items-center gap-2 py-2 text-sm md:min-h-11"
                >
                  <span
                    className={cn(
                      'inline-flex h-6 min-w-[2.25rem] shrink-0 items-center justify-center rounded-sm px-1 font-mono text-xs font-medium',
                      leg.side === 'BUY' ? 'bg-buy-soft text-buy' : 'bg-sell-soft text-sell'
                    )}
                  >
                    {leg.side === 'BUY' ? '+' : '-'}
                    {(leg.lots ?? 1) * lots}x
                  </span>
                  <Select
                    value={String(leg.resolvedStrike)}
                    onValueChange={(v) =>
                      setStrikeOverrides((prev) => ({ ...prev, [idx]: Number(v) }))
                    }
                    disabled={multiExpiry}
                  >
                    <SelectTrigger
                      aria-label={`Strike for ${leg.side.toLowerCase()} ${leg.optionType === 'CE' ? 'call' : 'put'} leg ${idx + 1}`}
                      aria-invalid={strikeInvalid}
                      aria-describedby={strikeInvalid ? validationErrorId : undefined}
                      className="data-[size=default]:h-11 w-[120px] font-mono md:data-[size=default]:h-8"
                    >
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {strikes.map((s) => (
                        <SelectItem key={s} value={String(s)}>
                          {s}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <span className={CODE_TAG}>{leg.optionType}</span>
                  {moneyness && (
                    <span
                      className={moneynessTagClass(moneyness.kind)}
                      title={
                        moneyness.kind === 'ATM'
                          ? 'At the Money'
                          : moneyness.kind === 'ITM'
                            ? `In the Money · ${Math.abs(moneyness.steps)} ${Math.abs(moneyness.steps) === 1 ? 'strike' : 'strikes'} from ATM`
                            : `Out of the Money · ${Math.abs(moneyness.steps)} ${Math.abs(moneyness.steps) === 1 ? 'strike' : 'strikes'} from ATM`
                      }
                    >
                      {moneyness.label}
                    </span>
                  )}
                  {multiExpiry && (
                    <span
                      className="inline-flex shrink-0 items-center rounded-sm bg-brand-soft px-1 font-mono text-[11px] leading-4 text-brand"
                      title={`Leg expires ${leg.resolvedExpiry}`}
                    >
                      {leg.resolvedExpiry}
                    </span>
                  )}
                  <span
                    className={cn(
                      'ml-auto font-mono tabular-nums',
                      leg.price > 0 ? 'text-text-2' : 'text-text-3'
                    )}
                  >
                    {leg.price > 0 ? `₹${leg.price.toFixed(2)}` : '--'}
                  </span>
                </div>
              )
            })}
          </div>

          {validationErrors.length > 0 && (
            <div
              id={validationErrorId}
              role="alert"
              className="rounded-md border border-loss/40 bg-loss-soft px-3 py-2 text-sm leading-5 text-foreground"
            >
              {validationErrors.map((error) => (
                <p key={error}>{error}</p>
              ))}
            </div>
          )}

          <div className="grid grid-cols-2 gap-3">
            <div className="flex flex-col gap-1">
              <label className={MICRO_LABEL}>Expiry</label>
              <Select value={expiry} onValueChange={onExpiryChange}>
                <SelectTrigger
                  aria-label="Strategy expiry"
                  aria-invalid={expiryInvalid}
                  aria-describedby={expiryInvalid ? validationErrorId : undefined}
                  className="data-[size=default]:h-11 font-mono md:data-[size=default]:h-8"
                >
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {expiries.map((ex) => (
                    <SelectItem key={ex} value={ex}>
                      {ex}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            <div className="flex flex-col gap-1">
              <label className={MICRO_LABEL}>Lot Qty</label>
              <div className="flex h-11 items-center overflow-hidden rounded-md border border-line-strong md:h-8">
                <button
                  type="button"
                  aria-label="Decrease strategy lots"
                  onClick={() => setLots(Math.max(1, lots - 1))}
                  className="h-full w-11 shrink-0 text-text-2 hover:bg-raised hover:text-foreground md:w-8"
                >
                  <Minus className="mx-auto size-3.5" />
                </button>
                <input
                  type="number"
                  aria-label="Strategy lot quantity"
                  min={1}
                  value={lots}
                  onChange={(e) => setLots(Math.max(1, Number(e.target.value) || 1))}
                  className="h-full w-full min-w-0 border-x border-line bg-transparent text-center font-mono text-sm outline-none"
                />
                <button
                  type="button"
                  aria-label="Increase strategy lots"
                  onClick={() => setLots(lots + 1)}
                  className="h-full w-11 shrink-0 text-text-2 hover:bg-raised hover:text-foreground md:w-8"
                >
                  <Plus className="mx-auto size-3.5" />
                </button>
              </div>
            </div>
          </div>
        </div>

        <DialogFooter>
          <Button variant="outline" className={SHEET_BUTTON} onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            className={SHEET_BUTTON}
            disabled={
              isConfirming ||
              validationErrors.length > 0 ||
              resolved.length !== template.legs.length
            }
            onClick={async () => {
              if (validationErrors.length > 0) return
              setIsConfirming(true)
              try {
                await onConfirm(resolved, lots)
              } finally {
                setIsConfirming(false)
              }
            }}
          >
            {isConfirming ? 'Validating...' : 'Add Strategy'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
