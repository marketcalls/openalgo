/**
 * The question asked before a strategy's position is closed.
 *
 * **Stop spends money and cannot be taken back.** It sends a market order for
 * everything the strategy is holding, at whatever the market is at that moment,
 * and there is no undo: the spread is paid and the position is gone. Pause costs
 * nothing. So Stop is never one press, and Pause is.
 *
 * **It names what will be closed.** A dialog that asks "are you sure?" is a
 * dialog people learn to click through. This one says the strategy, the
 * instrument, and the size and profit of the position it is about to give up,
 * because those are the four things that would change somebody's mind, and a
 * trader with two deployments of one strategy needs to see which of them they
 * are about to act on.
 *
 * **Pause is offered here too**, because this is the moment a trader realises
 * which of the two they actually wanted, and making them close the dialog and
 * find the other button is how the wrong one gets pressed.
 */

import { Button } from '@/components/ui/button'
import { ChromeIcon } from '@/lib/trading/glyphs'
import type { PositionSummary } from '@/lib/trading/strategyPosition'
import { cn } from '@/lib/utils'

interface Props {
  /** The strategy, which is the name a trader reads. */
  file: string
  /** The instrument and bar this deployment runs on, already written out. */
  where: string
  /** What it is holding, or nothing when that could not be read. */
  holding: PositionSummary | null | undefined
  busy: boolean
  onCancel(): void
  onPause(): void
  onStop(): void
}

function money(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return ''
  return `${value >= 0 ? '+' : ''}${value.toFixed(2)}`
}

export function ConfirmStop({ file, where, holding, busy, onCancel, onPause, onStop }: Props) {
  const open = holding?.positions ?? []
  // Unknown and flat are not the same answer and are not shown as one. A
  // position this could not read is one a trader should look at before closing
  // it, and saying "nothing open" about it would be the wrong half to guess.
  const unknown = holding === null || holding === undefined

  return (
    <div
      role="alertdialog"
      aria-modal="true"
      aria-label={`Stop ${file}`}
      className="flex flex-col gap-3 rounded-md border border-loss/40 bg-loss-soft p-3"
    >
      <div className="flex items-start gap-2">
        <span className="mt-px shrink-0 text-loss">
          <ChromeIcon id="warning" size={16} />
        </span>
        <div className="text-xs leading-4">
          <span className="font-medium text-foreground">Stop closes this strategy's position.</span>{' '}
          <span className="text-text-2">
            It sends a market order for everything {file} is holding on {where}, at whatever the
            market is at that moment. It cannot be undone.
          </span>
        </div>
      </div>

      {unknown ? (
        <p className="text-xs leading-4 text-text-2">
          What this strategy is holding could not be read just now, so check its position before you
          close it.
        </p>
      ) : open.length === 0 ? (
        <p className="text-xs leading-4 text-text-2">
          It is holding nothing, so nothing will be closed. The strategy will simply stop.
        </p>
      ) : (
        <ul className="flex flex-col gap-1">
          {open.map((one) => (
            <li
              key={`${one.symbol}-${one.exchange}-${one.side}`}
              className="flex items-baseline gap-2 font-mono text-xs leading-4"
            >
              <span className="font-medium text-foreground">{one.symbol}</span>
              <span className="text-text-3">{one.exchange}</span>
              {/* A side, not an outcome: short in the sell tone, long in the buy tone. */}
              <span className={one.side === 'short' ? 'text-sell' : 'text-buy'}>
                {one.side === 'short' ? '-' : '+'}
                {one.quantity}
              </span>
              <span
                className={cn(
                  'ml-auto',
                  typeof one.profit === 'number' && one.profit > 0
                    ? 'text-profit'
                    : typeof one.profit === 'number' && one.profit < 0
                      ? 'text-loss'
                      : 'text-text-2'
                )}
              >
                {money(one.profit)}
              </span>
            </li>
          ))}
        </ul>
      )}

      <div className="flex gap-2">
        {/* The confirm's final button, so the one solid danger on the panel. */}
        <Button
          type="button"
          variant="destructive"
          size="sm"
          className="flex-1"
          disabled={busy}
          onClick={onStop}
        >
          {busy ? 'Closing' : 'Close and stop'}
        </Button>
        <Button
          type="button"
          variant="outline"
          size="sm"
          className="flex-1"
          disabled={busy}
          title="End the strategy and leave the position for you to manage"
          onClick={onPause}
        >
          Pause instead
        </Button>
        <Button type="button" variant="ghost" size="sm" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </div>
  )
}
