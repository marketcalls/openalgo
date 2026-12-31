import {
  AlertDialog,
  AlertDialogDescription,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import {
  type ContractSplit,
  contractKey,
  contractQuantities,
  holderName,
  namedHolders,
  UNCONFIRMED,
  whyNotConfirmed,
} from '@/lib/positionStrategies'
import { CloseQuestionContent } from './CloseQuestionContent'
import { QuestionNews } from './QuestionNews'
import { HolderList } from './StrategyParts'
import { type CloseOne, MODE_NAMES, type PositionBook, whyUnsure } from './useCloseQuestion'

/** ", not only the 100 of EMA Cross", when Close was pressed on one share of several. */
function notOnly({ holder }: CloseOne, split: ContractSplit | null): string {
  const own = split?.shares.find((share) => share.holder === holder)
  if (!own || split?.shares.length === 1) return ''
  return own.holder === UNCONFIRMED
    ? `, not only the ${own.quantity} not confirmed`
    : `, not only the ${own.quantity} of ${holderName(own.holder)}`
}

/** Asks before Close on a position that more than one holder has a part of, as Close ends all of it. */
export function ClosePositionDialog({
  open,
  asked,
  book,
  split,
  failed,
  isCrypto,
  onDismiss,
  onConfirm,
  onCloseAutoFocus,
}: {
  open: boolean
  asked: CloseOne | null
  book: PositionBook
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
  const { position, mode } = asked
  const quantity = contractQuantities(book.positions, mode).get(contractKey(position, mode)) ?? 0
  const contract = isCrypto ? position.exchange : `${position.exchange}, ${position.product}`
  const unsure = whyUnsure(book)
  return (
    <AlertDialog open={open} onOpenChange={(next) => !next && onDismiss()}>
      <CloseQuestionContent
        open={open}
        action="Close whole position"
        onConfirm={onConfirm}
        onCloseAutoFocus={onCloseAutoFocus}
      >
        <AlertDialogHeader>
          <AlertDialogTitle className="[overflow-wrap:anywhere]">
            Close the whole {position.symbol} position in {MODE_NAMES[mode]}?
          </AlertDialogTitle>
          <AlertDialogDescription>
            {unsure
              ? `${unsure} This closes whatever is open of it in ${MODE_NAMES[mode]} (${contract}), at market price.`
              : `This closes the full quantity of ${quantity} (${contract}) at market price${notOnly(asked, split)}.`}{' '}
            This action cannot be undone.
          </AlertDialogDescription>
        </AlertDialogHeader>
        {split ? (
          <div className="flex flex-col gap-1 text-sm">
            <p className="text-text-2">Held by</p>
            <HolderList
              holders={namedHolders(split)}
              className="flex max-h-[min(12rem,25svh)] flex-col gap-1 overflow-y-auto"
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
        <QuestionNews quantities={new Map([[position.symbol, quantity]])} unsure={unsure} />
      </CloseQuestionContent>
    </AlertDialog>
  )
}
