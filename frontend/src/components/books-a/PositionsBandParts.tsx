import { X } from 'lucide-react'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from '@/components/ui/alert-dialog'
import { Badge } from '@/components/ui/badge'
import { Button, buttonVariants } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { RULE } from './bookStyles'
import type { FilterState, GroupingType } from './PositionSettingsDialog'

/**
 * Close All and its confirmation. The page button is danger-outline and the
 * confirm's final button the one solid danger (decision 18); the page's own
 * handler runs only from the confirm.
 */
export function CloseAllPositionsButton({
  openCount,
  onConfirm,
  className,
}: {
  /** Open positions (quantity not 0): the count the sentence names, and 0 disables the button. */
  openCount: number
  onConfirm: () => void
  className?: string
}) {
  return (
    <AlertDialog>
      <AlertDialogTrigger asChild>
        <Button variant="danger-outline" className={className} disabled={openCount === 0}>
          <X />
          Close All
        </Button>
      </AlertDialogTrigger>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Close All Positions?</AlertDialogTitle>
          <AlertDialogDescription>
            This will close all {openCount} open positions at market price. This action cannot be
            undone.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel className="max-md:h-11">Cancel</AlertDialogCancel>
          <AlertDialogAction
            className={cn(buttonVariants({ variant: 'destructive' }), 'max-md:h-11')}
            onClick={onConfirm}
          >
            Close All
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}

/** The filters and grouping now applied, as the raw values, with Clear All. */
export function ActiveFiltersBar({
  grouping,
  filters,
  isCrypto,
  onClearAll,
}: {
  grouping: GroupingType
  filters: FilterState
  isCrypto: boolean
  onClearAll: () => void
}) {
  return (
    <div
      className={cn(
        'bg-surface flex flex-wrap items-center gap-2 border-b border-line px-3 py-2 xl:px-4',
        RULE
      )}
    >
      <span className="text-text-2 text-xs leading-4 max-md:text-sm">Active Filters:</span>
      {grouping !== 'none' && (
        <Badge variant="accent">
          Grouped: {grouping === 'underlying' ? 'Underlying' : 'Underlying & Expiry'}
        </Badge>
      )}
      {!isCrypto &&
        filters.product.map((v) => (
          <Badge key={v} variant="accent" className="font-mono">
            {v}
          </Badge>
        ))}
      {filters.direction.map((v) => (
        <Badge key={v} variant="accent" className="font-mono">
          {v}
        </Badge>
      ))}
      {filters.exchange.map((v) => (
        <Badge key={v} variant="accent" className="font-mono">
          {v}
        </Badge>
      ))}
      <Button
        variant="danger-outline"
        size="xs"
        className="max-md:h-11 max-md:px-4 max-md:text-sm"
        onClick={onClearAll}
      >
        Clear All
      </Button>
    </div>
  )
}
