import { useState } from 'react'
import { useOptionStrikes } from '@/api/strategy_module'
import { Badge } from '@/components/ui/badge'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { cn } from '@/lib/utils'
import { type ExpiryRank, filterStrikes, type OptionType } from '@/types/strategy_module'

interface StrikePickerProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  underlying: string
  underlyingExchange: string
  expiryRank: ExpiryRank
  /** The date the rank resolved to, or null when it could not be resolved. */
  resolvedExpiry: string | null
  optionType: OptionType
  selectedStrike: number | null
  onPick: (strike: number) => void
}

/**
 * Pick a strike from what is actually listed.
 *
 * A typed strike is a strike that may not exist: the leg saves, and the failure
 * surfaces at start when the engine cannot resolve a contract. Choosing from
 * the chain means the number in the field is one the exchange lists for that
 * expiry, and the header says which expiry that is.
 */
export function StrikePickerDialog({
  open,
  onOpenChange,
  underlying,
  underlyingExchange,
  expiryRank,
  resolvedExpiry,
  optionType,
  selectedStrike,
  onPick,
}: StrikePickerProps) {
  const [filter, setFilter] = useState('')
  const {
    strikes,
    resolvedExpiry: chainExpiry,
    exchange,
    isLoading,
    error,
  } = useOptionStrikes(underlying, underlyingExchange, resolvedExpiry, open)

  const filtered = filterStrikes(strikes, filter)

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>
            Pick strike: {underlying} {expiryRank} {optionType}
          </DialogTitle>
          {strikes.length > 0 ? (
            <DialogDescription className="text-xs">
              {strikes.length} strikes available · resolved expiry:{' '}
              <span className="font-mono">{chainExpiry ?? resolvedExpiry}</span> on {exchange}
            </DialogDescription>
          ) : (
            <DialogDescription className="text-xs">
              {underlying} {optionType} options for the {expiryRank} contract.
            </DialogDescription>
          )}
        </DialogHeader>
        <div className="flex flex-col gap-3">
          <Input
            placeholder="Filter (e.g. 24000)…"
            value={filter}
            onChange={(event) => setFilter(event.target.value)}
            className="max-md:h-11"
            autoFocus
          />
          <div className="border-line max-h-72 overflow-y-auto rounded-md border">
            {resolvedExpiry === null ? (
              <p className="text-loss p-3 text-center text-sm">
                Could not resolve the {expiryRank} expiry for {underlying}. The master contract may
                not be downloaded.
              </p>
            ) : isLoading ? (
              <p className="text-text-2 p-3 text-center text-sm">Loading…</p>
            ) : error ? (
              <p className="text-loss p-3 text-center text-sm">{error}</p>
            ) : filtered.length === 0 ? (
              <p className="text-text-2 p-3 text-center text-sm">No matches</p>
            ) : (
              <ul className="divide-grid divide-y">
                {filtered.map((strike) => (
                  <li key={strike}>
                    <button
                      type="button"
                      onClick={() => {
                        onPick(strike)
                        onOpenChange(false)
                      }}
                      className={cn(
                        'text-foreground hover:bg-raised flex h-9 w-full items-center justify-between px-3 text-sm max-md:h-11',
                        selectedStrike === strike && 'bg-brand-soft font-medium'
                      )}
                    >
                      <span className="font-mono">{strike}</span>
                      {selectedStrike === strike && <Badge variant="accent">selected</Badge>}
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}
