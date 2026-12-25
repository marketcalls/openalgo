/**
 * Every transaction charge as an editable control.
 *
 * Nothing here is hardcoded in the sense that matters: the defaults are the
 * current Indian delivery schedule, but each line is a field the user can
 * correct against their own contract note, and the backend applies whatever
 * they set. The same shape describes any market — a US SEC fee is sell-side
 * only, a UK stamp duty is buy-side with no consumption tax — so adding one is
 * a preset, not a code change.
 */
import { ChevronDown } from 'lucide-react'
import { useState } from 'react'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { segmentTrack, segmentVariants } from '@/components/ui/segmented'
import type { ChargeState } from '@/lib/portfolioRequest'
import { cn } from '@/lib/utils'
import { INSET, MICRO, NOTE, RULE } from './toolClasses'

interface Props {
  value: ChargeState
  onChange(next: ChargeState): void
  exchange: 'NSE' | 'BSE'
  onExchange(v: 'NSE' | 'BSE'): void
  className?: string
}

// The two choices draw as a segmented track: the chosen one lifts onto the surface.
// Labels are 14 on a phone, where the track is 44 high.
const TRACK = cn('flex h-11 md:h-8', segmentTrack)
const segment = (chosen: boolean) =>
  cn(
    segmentVariants({ chosen }),
    'flex-1 text-sm focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring md:text-xs'
  )

export function ChargeControls({ value, onChange, exchange, onExchange, className }: Props) {
  // Phones fold the schedule under its title; from 768 it is always open.
  const [open, setOpen] = useState(false)
  const set = <K extends keyof ChargeState>(k: K, v: ChargeState[K]) =>
    onChange({ ...value, [k]: v })

  const row = 'grid grid-cols-[1fr_auto] items-center gap-3'
  const num = 'h-11 w-24 text-right font-mono tabular-nums md:h-8'
  const rule = cn('border-t border-line', RULE)

  return (
    <section className={cn('bg-surface flex min-w-0 flex-col', className)}>
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className={cn(
          'text-foreground flex min-h-11 items-center justify-between text-sm font-semibold md:hidden',
          INSET,
          open && cn('border-b border-line', RULE)
        )}
      >
        Transaction costs
        <ChevronDown
          aria-hidden="true"
          className={cn('text-text-3 size-4 transition-transform', open && 'rotate-180')}
        />
      </button>
      <div
        className={cn(
          'text-foreground hidden min-h-10 items-center border-b border-line py-2 text-sm leading-5 font-semibold md:flex',
          INSET,
          RULE
        )}
      >
        Transaction costs
      </div>

      <div className={cn('flex-col gap-3 py-3 md:flex', open ? 'flex' : 'hidden', INSET)}>
        <p className={NOTE}>
          Charged on the value actually traded at each rebalance. Edit any line to match your
          contract note.
        </p>

        <div className="space-y-1.5">
          <Label className={MICRO}>Exchange</Label>
          <div className={TRACK}>
            {(['NSE', 'BSE'] as const).map((ex) => (
              <button
                key={ex}
                type="button"
                onClick={() => {
                  onExchange(ex)
                  // The transaction fee differs by venue; move it with the choice
                  // rather than leaving a stale NSE rate against BSE.
                  set('exchangeTxn', ex === 'BSE' ? 0.00375 : 0.00307)
                }}
                className={cn(segment(exchange === ex), 'font-mono')}
              >
                {ex}
              </button>
            ))}
          </div>
        </div>

        <div className={cn('space-y-3 pt-3', rule)}>
          <div className="space-y-1.5">
            <Label className={MICRO}>Brokerage</Label>
            <div className={TRACK}>
              {(['flat', 'percent'] as const).map((m) => (
                <button
                  key={m}
                  type="button"
                  onClick={() => set('brokerageMode', m)}
                  className={segment(value.brokerageMode === m)}
                >
                  {m === 'flat' ? '₹ / order' : '% of order'}
                </button>
              ))}
            </div>
          </div>
          {value.brokerageMode === 'flat' ? (
            <div className={row}>
              <span className="text-foreground text-sm">Per order (₹)</span>
              <Input
                type="number"
                className={num}
                value={value.brokerageFlat}
                onChange={(e) => set('brokerageFlat', Number(e.target.value))}
              />
            </div>
          ) : (
            <>
              <div className={row}>
                <span className="text-foreground text-sm">Rate (%)</span>
                <Input
                  type="number"
                  step="0.001"
                  className={num}
                  value={value.brokeragePct}
                  onChange={(e) => set('brokeragePct', Number(e.target.value))}
                />
              </div>
              <div className={row}>
                <span className="text-foreground text-sm">Cap / order (₹)</span>
                <Input
                  type="number"
                  className={num}
                  value={value.brokerageCap}
                  onChange={(e) => set('brokerageCap', Number(e.target.value))}
                />
              </div>
            </>
          )}
          <p className={NOTE}>
            Delivery is free at most discount brokers, set 0 for a true delivery portfolio.
          </p>
        </div>

        <div className={cn('space-y-2 pt-3', rule)}>
          {[
            ['STT (%)', 'stt', 'both legs', 0.001],
            ['Exchange txn (%)', 'exchangeTxn', 'of turnover', 0.00001],
            ['Stamp duty (%)', 'stampDuty', 'buy leg only', 0.001],
            ['GST (%)', 'gst', 'on fees, not taxes', 0.1],
            ['SEBI (₹/crore)', 'sebiPerCrore', 'of turnover', 1],
            ['Slippage (%)', 'slippage', 'of turnover', 0.01],
          ].map(([label, key, note, step]) => (
            <div key={key as string} className={row}>
              <div className="min-w-0">
                <div className="text-foreground text-sm leading-5">{label}</div>
                <div className="text-text-3 text-xs leading-4">{note}</div>
              </div>
              <Input
                type="number"
                step={step as number}
                className={num}
                value={value[key as keyof ChargeState] as number}
                onChange={(e) => set(key as keyof ChargeState, Number(e.target.value) as never)}
              />
            </div>
          ))}
        </div>
      </div>
    </section>
  )
}
