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
import {
  type ContractSplit,
  holderName,
  UNCONFIRMED,
  whyNotConfirmed,
} from '@/lib/positionStrategies'
import { cn } from '@/lib/utils'
import { HolderList } from './StrategyParts'
import { type CloseOne, MODE_NAMES } from './useCloseQuestion'

/** ", not only the 100 of EMA Cross", when Close was pressed on one share of several. */
function notOnly({ holder }: CloseOne, split: ContractSplit | null): string {
  const own = split?.shares.find((share) => share.holder === holder)
  if (!own || split?.shares.length === 1) return ''
  return own.holder === UNCONFIRMED
    ? `, not only the ${own.quantity} not confirmed`
    : `, not only the ${own.quantity} of ${holderName(own.holder)}`
}

/**
 * Asks before Close on a position that is not all one known holder's, because
 * Close ends all of it.
 */
export function ClosePositionDialog({
  open,
  asked,
  split,
  failed,
  isCrypto,
  onDismiss,
  onConfirm,
  onCloseAutoFocus,
}: {
  open: boolean
  asked: CloseOne | null
  /** Who holds it, or null while that is not known. */
  split: ContractSplit | null
  /** The strategies could not be read, rather than not yet. */
  failed: boolean
  isCrypto: boolean
  onDismiss: () => void
  onConfirm: () => void
  onCloseAutoFocus: (event: Event) => void
}) {
  if (!asked) return null
  const { position, quantity, mode } = asked
  return (
    <AlertDialog open={open} onOpenChange={(next) => !next && onDismiss()}>
      <AlertDialogContent onCloseAutoFocus={onCloseAutoFocus}>
        <AlertDialogHeader>
          <AlertDialogTitle className="[overflow-wrap:anywhere]">
            Close the whole {position.symbol} position in {MODE_NAMES[mode]}?
          </AlertDialogTitle>
          <AlertDialogDescription>
            This closes the full quantity of {quantity} ({position.exchange}
            {!isCrypto && `, ${position.product}`}) at market price{notOnly(asked, split)}. This
            action cannot be undone.
          </AlertDialogDescription>
        </AlertDialogHeader>
        {split ? (
          <div className="flex flex-col gap-1 text-sm">
            <p className="text-text-2">Held by</p>
            <HolderList
              shares={split.shares}
              className="flex max-h-48 flex-col gap-1 overflow-y-auto"
            />
            {split.shares.some((share) => share.holder === UNCONFIRMED) && (
              <p className="text-text-2">{whyNotConfirmed(split)}</p>
            )}
          </div>
        ) : (
          <p className="text-text-2 text-sm">
            {failed ? 'OpenAlgo could not read who holds it.' : 'OpenAlgo is reading who holds it.'}{' '}
            A strategy may hold a part of it.
          </p>
        )}
        <AlertDialogFooter>
          <AlertDialogCancel className="max-md:h-11">Cancel</AlertDialogCancel>
          <AlertDialogAction
            className={cn(buttonVariants({ variant: 'destructive' }), 'max-md:h-11')}
            onClick={onConfirm}
          >
            Close whole position
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}
