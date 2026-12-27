import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { buttonVariants } from '@/components/ui/button'
import { type ContractSplit, holderName } from '@/lib/positionStrategies'
import { cn } from '@/lib/utils'
import type { Position } from '@/types/trading'
import { HolderList } from './StrategyParts'

/**
 * Asks before Close on a position that more than one holder has a part of, or
 * whose holders are not known, because Close ends all of it. The page keeps the
 * question open and passes the position as it is now, so a fill while it is
 * open changes what it says.
 */
export function ClosePositionDialog({
  open,
  symbol,
  position,
  split,
  failed,
  holder,
  isCrypto,
  onOpenChange,
  onConfirm,
  onCloseAutoFocus,
}: {
  open: boolean
  symbol: string
  /** The broker's position now, or null when nothing is left to close. */
  position: Position | null
  /** Who holds it, or null while that is not known. */
  split: ContractSplit | null
  /** The strategies could not be read, rather than not yet. */
  failed: boolean
  /** Whose part Close was pressed on, or null for the whole position. */
  holder: string | null
  isCrypto: boolean
  onOpenChange: (open: boolean) => void
  onConfirm: (position: Position) => void
  onCloseAutoFocus: (event: Event) => void
}) {
  const own = split?.shares.find((share) => share.holder === holder)
  return (
    <AlertDialog open={open} onOpenChange={onOpenChange}>
      <AlertDialogContent onCloseAutoFocus={onCloseAutoFocus}>
        <AlertDialogHeader>
          <AlertDialogTitle className="[overflow-wrap:anywhere]">
            {position ? `Close the whole ${symbol} position?` : `${symbol} is already closed`}
          </AlertDialogTitle>
          <AlertDialogDescription>
            {position
              ? `This closes the full quantity of ${split?.quantity ?? position.quantity} (${position.exchange}${isCrypto ? '' : `, ${position.product}`}) at market price${own ? `, not only the ${own.quantity} of ${holderName(own.holder)}` : ''}. This action cannot be undone.`
              : 'There is nothing left to close.'}
          </AlertDialogDescription>
        </AlertDialogHeader>
        {position &&
          (split ? (
            <div className="flex flex-col gap-1 text-sm">
              <p className="text-text-2">Held by</p>
              <HolderList
                shares={split.shares}
                className="flex max-h-48 flex-col gap-1 overflow-y-auto"
              />
            </div>
          ) : (
            <p className="text-text-2 text-sm">
              {failed
                ? 'OpenAlgo could not read who holds it.'
                : 'OpenAlgo is reading who holds it.'}{' '}
              A strategy may hold a part of it.
            </p>
          ))}
        <AlertDialogFooter>
          <AlertDialogCancel className="max-md:h-11">Cancel</AlertDialogCancel>
          {position && (
            <AlertDialogAction
              className={cn(buttonVariants({ variant: 'destructive' }), 'max-md:h-11')}
              onClick={() => onConfirm(position)}
            >
              Close whole position
            </AlertDialogAction>
          )}
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}
