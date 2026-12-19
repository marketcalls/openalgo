import { Briefcase, FlaskConical } from 'lucide-react'
import { useState } from 'react'
import type { Watchlist } from '@/api/strategy-portfolio'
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
import { cn } from '@/lib/utils'
import { MICRO_LABEL, PHONE_SHEET, SHEET_BUTTON } from './tags'

export interface SaveStrategyDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  onSave: (name: string, watchlist: Watchlist) => Promise<void>
  /** Pre-fills when saving over an existing entry. */
  defaultName?: string
  defaultWatchlist?: Watchlist
  /** True when editing an existing entry (changes button label). */
  isUpdate?: boolean
  busy?: boolean
}

const WATCHLIST_OPTIONS: Array<{
  value: Watchlist
  label: string
  description: string
  icon: typeof Briefcase
  color: string
}> = [
  {
    value: 'mytrades',
    label: 'MyTrades',
    description: 'Live or intended-live positions',
    icon: Briefcase,
    color: 'border-brand bg-brand-soft',
  },
  {
    value: 'simulation',
    label: 'Simulation',
    description: 'What-if scenarios',
    icon: FlaskConical,
    color: 'border-brand bg-brand-soft',
  },
]

export function SaveStrategyDialog({
  open,
  onOpenChange,
  onSave,
  defaultName = '',
  defaultWatchlist = 'mytrades',
  isUpdate = false,
  busy = false,
}: SaveStrategyDialogProps) {
  const [name, setName] = useState(defaultName)
  const [watchlist, setWatchlist] = useState<Watchlist>(defaultWatchlist)
  const [error, setError] = useState<string | null>(null)

  // Opening the dialog (or new defaults while it is open) starts the form from
  // the defaults. Done during render rather than in an effect, so the dialog
  // never shows the previous name for a frame.
  const [seen, setSeen] = useState({ open, defaultName, defaultWatchlist })
  if (
    seen.open !== open ||
    seen.defaultName !== defaultName ||
    seen.defaultWatchlist !== defaultWatchlist
  ) {
    setSeen({ open, defaultName, defaultWatchlist })
    if (open) {
      setName(defaultName)
      setWatchlist(defaultWatchlist)
      setError(null)
    }
  }

  const submit = async () => {
    const trimmed = name.trim()
    if (!trimmed) {
      setError('Strategy name is required')
      return
    }
    setError(null)
    try {
      await onSave(trimmed, watchlist)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Save failed')
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className={cn('max-w-md', PHONE_SHEET)}>
        <DialogHeader>
          <DialogTitle>{isUpdate ? 'Update Strategy' : 'Save Strategy'}</DialogTitle>
          <DialogDescription>
            Store this strategy in one of your two watchlists so you can revisit or replay it later.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4">
          <div className="space-y-1">
            <label className={MICRO_LABEL}>Strategy Name</label>
            <Input
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. NIFTY Bull Call Spread"
              className="h-11 md:h-9"
              autoFocus
              onKeyDown={(e) => {
                if (e.key === 'Enter') submit()
              }}
            />
          </div>

          <div className="space-y-1.5">
            <label className={MICRO_LABEL}>Save to watchlist</label>
            <div className="grid grid-cols-2 gap-2">
              {WATCHLIST_OPTIONS.map((opt) => {
                const Icon = opt.icon
                const selected = watchlist === opt.value
                return (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => setWatchlist(opt.value)}
                    className={cn(
                      'flex flex-col items-start gap-1 rounded-md border p-3 text-left transition-colors',
                      selected ? opt.color : 'border-line bg-surface hover:border-line-strong'
                    )}
                  >
                    <Icon className={cn('size-4', selected ? 'text-brand' : 'text-text-2')} />
                    <span className="text-sm font-medium text-foreground">{opt.label}</span>
                    <span className="text-xs leading-4 text-text-2">{opt.description}</span>
                  </button>
                )
              })}
            </div>
          </div>

          {error && (
            <p className="rounded-md border border-loss/40 bg-loss-soft px-3 py-2 text-sm leading-5 text-foreground">
              {error}
            </p>
          )}
        </div>

        <DialogFooter>
          <Button
            variant="outline"
            className={SHEET_BUTTON}
            onClick={() => onOpenChange(false)}
            disabled={busy}
          >
            Cancel
          </Button>
          <Button className={SHEET_BUTTON} onClick={submit} disabled={busy}>
            {busy ? 'Saving…' : isUpdate ? 'Update' : 'Save'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
