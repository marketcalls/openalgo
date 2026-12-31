import { SlidersHorizontal } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@/components/ui/dialog'
import { Label } from '@/components/ui/label'
import { holderName } from '@/lib/positionStrategies'
import { cn } from '@/lib/utils'
import { MICRO } from './bookStyles'

export type GroupingType = 'none' | 'underlying' | 'underlying_expiry' | 'strategy'

export interface FilterState {
  /** Holders, as `lib/positionStrategies` writes them. */
  strategy: string[]
  product: string[]
  direction: string[]
  exchange: string[]
}

const GROUPING_OPTIONS: Array<{ value: GroupingType; label: string }> = [
  { value: 'none', label: 'None' },
  { value: 'underlying', label: 'Underlying' },
  { value: 'underlying_expiry', label: 'Underlying & Expiry' },
  { value: 'strategy', label: 'Strategy' },
]

const EXCHANGES = ['NSE', 'BSE', 'NFO', 'BFO', 'MCX', 'NCO', 'CDS', 'BCD']

/**
 * One filter toggle. Declared at module scope, not inside the page: a
 * component declared there is a new type on every render, so React remounted
 * every chip and a keyboard user lost focus on the chip just pressed.
 */
function FilterChip({
  type,
  value,
  label,
  filters,
  onToggle,
}: {
  type: keyof FilterState
  value: string
  label: string
  filters: FilterState
  onToggle: (type: keyof FilterState, value: string) => void
}) {
  const active = filters[type].includes(value)
  return (
    <Button
      variant="outline"
      // The tint alone is a faint cue under some accents; this says on or off.
      aria-pressed={active}
      className={cn(
        'h-11 rounded-full px-4 md:h-8 md:px-3 xl:h-7 xl:text-xs',
        // Codes are mono; the direction words and strategy names are not.
        (type === 'product' || type === 'exchange') && 'font-mono',
        type === 'strategy' && 'max-w-full',
        active &&
          'border-brand/50 bg-brand-soft text-brand hover:bg-brand-soft active:bg-brand-soft'
      )}
      onClick={() => onToggle(type, value)}
    >
      {type === 'strategy' ? (
        <span className="truncate" title={label}>
          {label}
        </span>
      ) : (
        label
      )}
    </Button>
  )
}

/**
 * Position Settings: the Settings button in the page band and the dialog it
 * opens. On a phone the dialog rises from the bottom edge as a sheet. The
 * page owns every value and handler; this only draws them.
 */
export function PositionSettingsDialog({
  open,
  onOpenChange,
  hasActiveFilters,
  isCrypto,
  grouping,
  onGroupingChange,
  holders,
  filters,
  onToggleFilter,
  onClearAll,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  hasActiveFilters: boolean
  isCrypto: boolean
  grouping: GroupingType
  onGroupingChange: (grouping: GroupingType) => void
  /** The strategies and OpenAlgo's pages that hold something, then Manual and Not confirmed. */
  holders: string[]
  filters: FilterState
  onToggleFilter: (type: keyof FilterState, value: string) => void
  onClearAll: () => void
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogTrigger asChild>
        <Button
          variant="secondary"
          className="relative h-11 w-11 border-transparent bg-transparent px-0 md:h-9 md:w-auto md:border-line md:bg-raised md:px-[15px] xl:h-8 xl:px-[11px]"
        >
          <SlidersHorizontal className="size-4 max-md:size-5" />
          <span className="max-md:sr-only">Settings</span>
          {/* Filters or grouping are on. */}
          {hasActiveFilters && (
            <span
              aria-hidden="true"
              className="bg-brand absolute top-1.5 right-1.5 size-2 rounded-full md:-top-1 md:-right-1"
            />
          )}
        </Button>
      </DialogTrigger>
      <DialogContent
        className={cn(
          'sm:max-w-md',
          // A sheet from the bottom edge on a phone.
          'max-md:top-auto max-md:bottom-0 max-md:left-0 max-md:max-h-[90dvh] max-md:max-w-none max-md:translate-x-0 max-md:translate-y-0 max-md:overflow-y-auto max-md:rounded-b-none max-md:p-4 max-md:pb-[calc(1rem+env(safe-area-inset-bottom))]'
        )}
      >
        <span
          aria-hidden="true"
          className="bg-line-strong mx-auto -mt-1 h-1 w-9 rounded-full md:hidden"
        />
        <DialogHeader>
          <DialogTitle>Position Settings</DialogTitle>
          <DialogDescription>Configure grouping and filters</DialogDescription>
        </DialogHeader>

        <div className="flex flex-col gap-5 py-1">
          {/* Grouping */}
          <div className="flex flex-col gap-2">
            <Label className={MICRO}>Grouping</Label>
            <div className="flex flex-col gap-1">
              {GROUPING_OPTIONS.map((opt) => (
                <label
                  key={opt.value}
                  className={cn(
                    'hover:bg-raised flex h-11 cursor-pointer items-center gap-3 rounded-md px-2 text-sm md:h-9',
                    grouping === opt.value && 'bg-raised text-foreground font-medium'
                  )}
                >
                  <input
                    type="radio"
                    name="grouping"
                    checked={grouping === opt.value}
                    onChange={() => onGroupingChange(opt.value)}
                    className="accent-brand size-4"
                  />
                  <span>{opt.label}</span>
                </label>
              ))}
            </div>
          </div>

          <div className="border-t border-line" />

          {/* Strategy */}
          <div className="flex flex-col gap-2">
            <Label className={MICRO}>Strategy</Label>
            {/* The inset keeps a chip's focus outline inside the scrolling box. */}
            <div className="-m-1 flex max-h-36 flex-wrap gap-2 overflow-y-auto p-1">
              {holders.map((holder) => (
                <FilterChip
                  key={holder}
                  type="strategy"
                  value={holder}
                  label={holderName(holder)}
                  filters={filters}
                  onToggle={onToggleFilter}
                />
              ))}
            </div>
          </div>

          {/* Product Type */}
          {!isCrypto && (
            <div className="flex flex-col gap-2">
              <Label className={MICRO}>Product Type</Label>
              <div className="flex flex-wrap gap-2">
                {['CNC', 'MIS', 'NRML'].map((product) => (
                  <FilterChip
                    key={product}
                    type="product"
                    value={product}
                    label={product}
                    filters={filters}
                    onToggle={onToggleFilter}
                  />
                ))}
              </div>
            </div>
          )}

          {/* Direction */}
          <div className="flex flex-col gap-2">
            <Label className={MICRO}>Direction</Label>
            <div className="flex flex-wrap gap-2">
              <FilterChip
                type="direction"
                value="LONG"
                label="Long"
                filters={filters}
                onToggle={onToggleFilter}
              />
              <FilterChip
                type="direction"
                value="SHORT"
                label="Short"
                filters={filters}
                onToggle={onToggleFilter}
              />
            </div>
          </div>

          {/* Exchange */}
          <div className="flex flex-col gap-2">
            <Label className={MICRO}>Exchange</Label>
            <div className="flex flex-wrap gap-2">
              {EXCHANGES.map((exchange) => (
                <FilterChip
                  key={exchange}
                  type="exchange"
                  value={exchange}
                  label={exchange}
                  filters={filters}
                  onToggle={onToggleFilter}
                />
              ))}
            </div>
          </div>
        </div>

        <DialogFooter>
          <Button variant="ghost" className="max-md:h-11" onClick={onClearAll}>
            Clear All
          </Button>
          <Button className="max-md:h-11" onClick={() => onOpenChange(false)}>
            Done
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
