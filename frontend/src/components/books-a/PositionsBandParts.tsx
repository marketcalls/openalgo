import { X } from 'lucide-react'
import { useLayoutEffect, useRef } from 'react'
import {
  AlertDialog,
  AlertDialogDescription,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from '@/components/ui/alert-dialog'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { holderName } from '@/lib/positionStrategies'
import { keyedRows } from '@/lib/rowKeys'
import { cn } from '@/lib/utils'
import type { BookMode, Position } from '@/types/trading'
import { RULE } from './bookStyles'
import { CloseQuestionContent } from './CloseQuestionContent'
import type { FilterState, GroupingType } from './PositionSettingsDialog'
import { QuestionNews } from './QuestionNews'
import {
  type Asked,
  MODE_NAMES,
  type PositionBook,
  useCloseQuestion,
  whyUnsure,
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
  onFocusLost,
  className,
}: {
  book: PositionBook
  /** Every open position (quantity not 0) at the broker. */
  positions: Position[]
  /** How many of them the filters hide, in whole or in part. */
  hidden: number
  isCrypto: boolean
  /** Runs with the mode the question named. */
  onConfirm: (mode: BookMode) => void
  /** The button is off, so it cannot keep the focus or take it back. */
  onFocusLost: () => void
  className?: string
}) {
  const { open, ask, dismiss, confirm } = useCloseQuestion<Asked>(book)
  const mode = MODE_NAMES[book.mode]
  const unsure = whyUnsure(book)
  const count = positions.length
  const off = count === 0 && !unsure
  const buttonRef = useRef<HTMLButtonElement>(null)
  useLayoutEffect(() => {
    // Later than this the browser has moved the focus to the body, as if the person had left it.
    if (off && document.activeElement === buttonRef.current) onFocusLost()
  }, [off, onFocusLost])
  const rows = keyedRows(positions, ({ symbol, exchange, product }) =>
    [symbol, exchange, ...(isCrypto ? [] : [product])].join(' ')
  )

  let closes = `This will close all ${count} open positions at market price.`
  if (count === 1) closes = 'This will close your 1 open position at market price.'
  if (count === 0) closes = `No position is open in ${mode} now.`
  if (unsure) closes = `${unsure} Close All closes whatever is open in ${mode}, at market price.`

  return (
    <AlertDialog open={open} onOpenChange={(next) => (next ? ask({ mode: book.mode }) : dismiss())}>
      <AlertDialogTrigger asChild>
        <Button ref={buttonRef} variant="danger-outline" className={className} disabled={off}>
          <X />
          Close All
        </Button>
      </AlertDialogTrigger>
      <CloseQuestionContent
        open={open}
        action="Close All"
        onConfirm={() => confirm((asked) => onConfirm(asked.mode))}
        onCloseAutoFocus={off ? onFocusLost : undefined}
      >
        <AlertDialogHeader>
          <AlertDialogTitle>Close All Positions in {mode}?</AlertDialogTitle>
          <AlertDialogDescription>
            {closes}{' '}
            {!unsure && hidden > 0 && `Your filters hide all or part of ${hidden} of them. `}
            This action cannot be undone.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <ul className="flex max-h-[min(12rem,25svh)] flex-col gap-1 overflow-y-auto font-mono text-sm">
          {rows.map(({ key, row }) => (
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
        <QuestionNews
          quantities={new Map(rows.map(({ key, row }) => [key, row.quantity]))}
          unsure={unsure}
        />
      </CloseQuestionContent>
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
