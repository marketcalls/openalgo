import { useState } from 'react'
import { webClient } from '@/api/client'
import { tradingApi } from '@/api/trading'
import { Input } from '@/components/ui/input'
import { stepUnits, validQuantity, wholeSteps } from '@/lib/trading/quantityStep'

interface Props {
  apiKey: string
  futures: boolean
  price: number
  step: number
  apply: (quantity: number) => void
}

export function MarginSizer({ apiKey, futures, price, step, apply }: Props) {
  const [balance, setBalance] = useState<{ available: number; leverage: number | null }>()
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(false)
  const [percent, setPercent] = useState('25')
  const load = async () => {
    setLoading(true)
    setError(false)
    setBalance(undefined)
    try {
      const funds = await tradingApi.getFunds(apiKey)
      const raw = futures ? funds.data?.futures_available_usdt : funds.data?.availablecash
      if (
        funds.status !== 'success' ||
        raw == null ||
        String(raw).trim() === '' ||
        !Number.isFinite(Number(raw))
      )
        throw new Error()
      const configured = futures
        ? Number((await webClient.get('/leverage/api/current')).data.leverage)
        : 1
      setBalance({
        available: Number(raw),
        leverage: Number.isSafeInteger(configured) && configured > 0 ? configured : null,
      })
    } catch {
      setError(true)
    } finally {
      setLoading(false)
    }
  }
  const leverage = balance?.leverage ?? 1
  const available = balance?.available ?? 0
  const pct = Number(percent)
  const quantity =
    price > 0 && available > 0 && pct > 0 && pct <= 100
      ? stepUnits(wholeSteps((available * (pct / 100) * leverage) / price, step), step)
      : 0
  const margin = (quantity * price) / leverage
  const money = (n: number) => n.toLocaleString('en-US', { maximumFractionDigits: futures ? 8 : 2 })
  const valid = validQuantity(quantity, step) && margin <= available
  return (
    <section className="grid gap-2 rounded-md border p-3 text-xs tabular-nums">
      <div className="flex items-center justify-between">
        <span className="font-medium">Size by {futures ? 'margin (USDT)' : 'cash (INR)'}</span>
        <button className="text-brand" type="button" disabled={loading} onClick={() => void load()}>
          {loading ? 'Loading…' : balance ? 'Refresh' : 'Load balance'}
        </button>
      </div>
      {error && <p role="alert">Balance unavailable. Enter quantity manually.</p>}
      {balance && (
        <>
          <div className="flex justify-between">
            <span>Available {money(available)}</span>
            <span>{balance.leverage ? leverage + '×' : '1× estimate · leverage unknown'}</span>
          </div>
          <div className="flex items-center gap-2">
            <input
              aria-label="Allocation"
              className="min-w-0 flex-1 accent-brand"
              type="range"
              min="0"
              max="100"
              step="0.1"
              value={pct}
              onChange={(e) => setPercent(e.target.value)}
            />
            <Input
              aria-label="Allocation percent"
              className="h-8 w-20"
              type="number"
              min="0"
              max="100"
              step="any"
              value={percent}
              onChange={(e) => setPercent(e.target.value)}
            />
            %
          </div>
          <div aria-live="polite">
            {valid
              ? 'Est. margin ' + money(margin) + ' · Remaining ' + money(available - margin)
              : price > 0
                ? 'Choose up to 100% and at least one step.'
                : 'Price unavailable.'}
          </div>
          <button
            type="button"
            className="rounded border py-2 text-brand disabled:opacity-50"
            disabled={!valid}
            onClick={() => apply(quantity)}
          >
            Use quantity {valid ? quantity : '—'}
          </button>
          <p className="text-text-3">
            Estimate only. Excludes fees and slippage. Does not change leverage.
          </p>
        </>
      )}
    </section>
  )
}
