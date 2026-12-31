/**
 * A small modify ticket for a working order: quantity, and whichever of
 * price and trigger the order type carries. The rest of the order (symbol,
 * side, product, type) is shown and not editable, because the modify route
 * takes the whole order and those are the parts that make it the same one.
 */

import { useEffect, useState } from 'react'
import { apiClient } from '@/api/client'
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
import { validQuantity } from '@/lib/trading/quantityStep'
import { useAuthStore } from '@/stores/authStore'
import { useThemeStore } from '@/stores/themeStore'
import type { DockOrder } from './blotter'
import { SideTag } from './cells'

export interface ModifyValues {
  quantity: number
  price: number
  trigger_price: number
}

interface Props {
  /** The order being modified; null closes the dialog. */
  order: DockOrder | null
  onOpenChange(open: boolean): void
  /** Resolves true once the modification was accepted, which closes the dialog. */
  onSubmit(order: DockOrder, values: ModifyValues): Promise<boolean>
}

export function sendsPrice(pricetype: string): boolean {
  return pricetype === 'LIMIT' || pricetype === 'SL'
}

export function sendsTrigger(pricetype: string): boolean {
  return pricetype === 'SL' || pricetype === 'SL-M'
}

export function ModifyOrderDialog({ order, onOpenChange, onSubmit }: Props) {
  const [values, setValues] = useState<ModifyValues>({ quantity: 0, price: 0, trigger_price: 0 })
  const [busy, setBusy] = useState(false)
  const analyzer = useThemeStore((state) => state.appMode === 'analyzer')
  const fractional = analyzer && order?.exchange === 'CRYPTO'

  // Prefilled from the row each time a different order is opened. Done while
  // rendering, when the order differs from the last render's, so the dialog
  // never opens on the previous order's numbers for a frame.
  const [prefilledFor, setPrefilledFor] = useState<DockOrder | null>(null)
  if (order !== prefilledFor) {
    setPrefilledFor(order)
    if (order) {
      setValues({
        quantity: order.quantity,
        price: order.price,
        trigger_price: order.trigger_price,
      })
      setBusy(false)
    }
  }

  const { apiKey } = useAuthStore()
  const [instrument, setInstrument] = useState<{ order: DockOrder; step: number } | null>(null)
  useEffect(() => {
    if (!order || !apiKey || order.exchange !== 'CRYPTO') return
    const controller = new AbortController()
    void apiClient
      .post(
        '/symbol',
        { apikey: apiKey, symbol: order.symbol, exchange: order.exchange },
        { signal: controller.signal }
      )
      .then(({ data }) => {
        if (!controller.signal.aborted) setInstrument({ order, step: Number(data.data?.lotsize) })
      })
      .catch(() => {
        if (!controller.signal.aborted) setInstrument({ order, step: 0 })
      })
    return () => controller.abort()
  }, [order, apiKey])
  const loaded = instrument?.order === order
  const step =
    order?.exchange === 'CRYPTO'
      ? loaded && instrument && Number.isFinite(instrument.step) && instrument.step > 0
        ? instrument.step
        : 0
      : 1
  const withPrice = order ? sendsPrice(order.pricetype) : false
  const withTrigger = order ? sendsTrigger(order.pricetype) : false
  const valid =
    validQuantity(values.quantity, step) &&
    (!withPrice || values.price > 0) &&
    (!withTrigger || values.trigger_price > 0)

  const submit = async () => {
    if (!order || !valid || busy) return
    setBusy(true)
    try {
      const ok = await onSubmit(order, values)
      if (ok) onOpenChange(false)
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog open={order !== null} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[380px]">
        <DialogHeader>
          {/* The side stays inside the title, where it is part of the dialog's name. */}
          <DialogTitle className="flex items-center gap-2">
            Modify order
            {order && <SideTag action={order.action} />}
          </DialogTitle>
          <DialogDescription>
            <span className="font-mono font-medium text-foreground">{order?.symbol}</span> on{' '}
            <span className="font-mono text-foreground">{order?.exchange}</span>,{' '}
            <span className="font-mono text-foreground">
              {order?.pricetype} {order?.product}
            </span>
            , id <span className="font-mono text-foreground">{order?.orderid}</span>
          </DialogDescription>
        </DialogHeader>
        <form
          className="grid gap-3"
          onSubmit={(e) => {
            e.preventDefault()
            void submit()
          }}
        >
          <div className="grid grid-cols-[96px_1fr] items-center gap-2">
            <Label htmlFor="dock-modify-qty">Quantity</Label>
            <Input
              id="dock-modify-qty"
              type="number"
              min={step || (fractional ? 0 : 1)}
              step={step || (fractional ? 'any' : 1)}
              aria-invalid={!validQuantity(values.quantity, step)}
              value={values.quantity}
              onChange={(e) => setValues((v) => ({ ...v, quantity: Number(e.target.value) }))}
              className="h-8 text-right font-mono tabular-nums"
            />
          </div>
          {order?.exchange === 'CRYPTO' && (
            <p className="text-xs">
              {step > 0
                ? 'Quantity step: ' + step
                : loaded || !apiKey
                  ? 'Quantity step unavailable. Reopen the order to retry.'
                  : 'Loading quantity step…'}
            </p>
          )}
          {withPrice && (
            <div className="grid grid-cols-[96px_1fr] items-center gap-2">
              <Label htmlFor="dock-modify-price">Price</Label>
              <Input
                id="dock-modify-price"
                type="number"
                min={0}
                step="any"
                value={values.price}
                onChange={(e) => setValues((v) => ({ ...v, price: Number(e.target.value) }))}
                className="h-8 text-right font-mono tabular-nums"
              />
            </div>
          )}
          {withTrigger && (
            <div className="grid grid-cols-[96px_1fr] items-center gap-2">
              <Label htmlFor="dock-modify-trigger">Trigger</Label>
              <Input
                id="dock-modify-trigger"
                type="number"
                min={0}
                step="any"
                value={values.trigger_price}
                onChange={(e) =>
                  setValues((v) => ({ ...v, trigger_price: Number(e.target.value) }))
                }
                className="h-8 text-right font-mono tabular-nums"
              />
            </div>
          )}
          <DialogFooter className="pt-1">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              Keep as is
            </Button>
            <Button type="submit" disabled={!valid || busy}>
              {busy ? 'Modifying' : 'Modify'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
