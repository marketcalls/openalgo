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
import { holderName } from '@/lib/positionStrategies'
import { keyedRows } from '@/lib/rowKeys'
import { cn } from '@/lib/utils'
import type { BookMode, Position } from '@/types/trading'
import { RULE } from './bookStyles'
import type { FilterState, GroupingType } from './PositionSettingsDialog'
import {
  type CloseAll,
  MODE_NAMES,
  type PositionBook,
  useCloseQuestion,
  whyAllChanged,
} from './useCloseQuestion'

const GROUPING_NAMES: Record<GroupingType, string> = {
  none: 'None',
  underlying: 'Underlying',
  underlying_expiry: 'Underlying & Expiry',
  strategy: 'Strategy',
}

/**
 * Close All and its confirmation. The page button is danger-outline and the
 * confirm's final button the one solid danger; the page's own
 * handler runs only from the confirm. It closes every open position whatever
 * the filters show, so the question names them all.
 */
export function CloseAllPositionsButton({
  book,
  positions,
  hidden,
  isCrypto,
  onConfirm,
  className,
}: {
  book: PositionBook
  /** Every open position (quantity not 0) at the broker; none disables the button. */
  positions: Position[]
  /** How many of them the filters hide, in whole or in part. */
  hidden: number
  isCrypto: boolean
  /** Runs with the mode the question named. */
  onConfirm: (mode: BookMode) => void
  className?: string
}) {
  const { asked, open, ask, dismiss, confirm } = useCloseQuestion<CloseAll>(book, whyAllChanged)
  const { mode, failed } = book
  const count = asked?.positions.length ?? 0
  return (
    <AlertDialog
      open={open}
      onOpenChange={(next) => (next && mode ? ask({ mode, positions, hidden }) : dismiss())}
    >
      <AlertDialogTrigger asChild>
        <Button
          variant="danger-outline"
          className={className}
          disabled={positions.length === 0 || failed}
        >
          <X />
          Close All
        </Button>
      </AlertDialogTrigger>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>
            Close All Positions in {asked && MODE_NAMES[asked.mode]}?
          </AlertDialogTitle>
          <AlertDialogDescription>
            {count === 1
              ? 'This will close your 1 open position at market price.'
              : `This will close all ${count} open positions at market price.`}{' '}
            {asked && asked.hidden > 0
              ? `Your filters hide all or part of ${asked.hidden} of them. `
              : ''}
            This action cannot be undone.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <ul className="flex max-h-48 flex-col gap-1 overflow-y-auto font-mono text-sm">
          {keyedRows(
            asked?.positions ?? [],
            (each) => `${each.exchange}:${each.symbol}:${each.product}`
          ).map(({ key, row }) => (
            <li key={key} className="flex items-baseline justify-between gap-4">
              <span className="min-w-0 [overflow-wrap:anywhere]">
                {row.symbol}{' '}
                <span className="text-text-2 text-xs">
                  {row.exchange}
                  {!isCrypto && ` ${row.product}`}
                </span>
              </span>
              <span className="tabular-nums">{row.quantity}</span>
            </li>
          ))}
        </ul>
        <AlertDialogFooter>
          <AlertDialogCancel className="max-md:h-11">Cancel</AlertDialogCancel>
          <AlertDialogAction
            className={cn(buttonVariants({ variant: 'destructive' }), 'max-md:h-11')}
            onClick={() => confirm((question) => onConfirm(question.mode))}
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
      {grouping !== 'none' && <Badge variant="accent">Grouped: {GROUPING_NAMES[grouping]}</Badge>}
      {filters.strategy.map((holder) => (
        <Badge key={holder} variant="accent" className="max-w-48" title={holderName(holder)}>
          <span className="truncate">{holderName(holder)}</span>
        </Badge>
      ))}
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
