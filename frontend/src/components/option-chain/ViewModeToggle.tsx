import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import type { ViewMode } from '@/types/option-chain'
import { VIEW_MODES } from '@/types/option-chain'

interface ViewModeToggleProps {
  viewMode: ViewMode
  onViewModeChange: (mode: ViewMode) => void
}

/**
 * Segmented Price / Greeks switch for the option chain.
 *
 * Switching is instant and costs nothing: Greeks are computed for every leg on
 * each tick regardless of which preset is on screen, so this only swaps which
 * columns are rendered. No refetch, no resubscribe.
 */
export function ViewModeToggle({ viewMode, onViewModeChange }: ViewModeToggleProps) {
  return (
    <fieldset
      className="bg-raised inline-flex h-8 shrink-0 items-stretch rounded-md p-0.5 max-md:h-11"
      aria-label="Chain view mode"
      title="Switch columns between prices and Greeks (shortcut: G)"
    >
      {VIEW_MODES.map((mode) => {
        const isActive = viewMode === mode.value
        return (
          <Button
            key={mode.value}
            type="button"
            variant="ghost"
            size="sm"
            aria-pressed={isActive}
            onClick={() => onViewModeChange(mode.value)}
            className={cn(
              // A 1px border on both, transparent until chosen, so the lift adds no width.
              'h-full rounded-sm border border-transparent px-[11px] text-xs font-medium transition-colors max-md:px-[15px] max-md:text-sm',
              isActive
                ? 'border-line bg-surface text-foreground hover:bg-surface'
                : 'text-text-2 hover:text-foreground hover:bg-transparent'
            )}
          >
            {mode.label}
          </Button>
        )
      })}
    </fieldset>
  )
}
