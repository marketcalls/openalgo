/**
 * The dock header's figures and its two flatten buttons.
 *
 * Cancel all and Close all are risk-reducing, so they are not behind the
 * One-Click switch: disarming must never disable the way out. They are
 * behind a confirm instead, because each acts on everything at once.
 */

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
import { ACTION_TOUCH, toneClass } from './cells'
import { signed } from './format'

interface Props {
  openPnl: number
  openCount: number
  /** Null when the trade book has no round trip to price. */
  realised: number | null
  /** Whether the open figure is moving with the feed rather than the last fetch. */
  live: boolean
  workingOrders: number
  onCancelAll(): void
  onCloseAll(): void
  formatCurrency(value: number): string
}

/**
 * The currency the formatter printed, taken off the figure so it can sit
 * beside it as a quiet slot rather than inside the coloured number. The
 * digits, grouping and decimals are the formatter's own, untouched; only
 * where the symbol stands changes. A formatter that puts its symbol after the
 * number is read the same way, and one that prints none leaves the slot empty.
 */
function splitCurrency(text: string): { unit: string; figure: string } {
  const match = /^(\D*?)\s*(\d(?:.*\d)?)\s*(\D*)$/.exec(text)
  if (!match) return { unit: '', figure: text }
  return { unit: (match[1] || match[3]).trim(), figure: match[2] }
}

function Figure({
  label,
  value,
  format,
}: {
  label: string
  value: number
  format(value: number): string
}) {
  const sign = signed(value).charAt(0)
  const { unit, figure } = splitCurrency(format(Math.abs(value)))
  return (
    <span className="flex items-baseline gap-1.5 whitespace-nowrap text-xs">
      <span className="text-text-3">{label}</span>
      <span className="flex items-baseline gap-0.5">
        {unit && <span className="text-text-3">{unit}</span>}
        <span className={cn('font-mono font-medium tabular-nums', toneClass(value))}>
          {value === 0 ? figure : `${sign}${figure}`}
        </span>
      </span>
    </span>
  )
}

export function PnlStrip({
  openPnl,
  openCount,
  realised,
  live,
  workingOrders,
  onCancelAll,
  onCloseAll,
  formatCurrency,
}: Props) {
  // The figures at the left and the two flatten buttons pushed to the right
  // when the strip has a row of its own (a portrait tablet); in the open
  // header beside the tabs the whole strip sits at the right instead.
  return (
    <div className="flex min-w-0 flex-wrap items-center justify-end gap-x-3 gap-y-1 max-lg:flex-1 max-lg:justify-start">
      <div className="flex min-w-0 items-center gap-3">
        <Figure label={`Open (${openCount})`} value={openPnl} format={formatCurrency} />
        {realised !== null && <Figure label="Realised" value={realised} format={formatCurrency} />}
        {live && openCount > 0 && (
          // A neutral tag: surface on the band's canvas ground, the dot saying the figure moves.
          <Badge
            variant="outline"
            className="h-5 gap-1.5 bg-surface text-foreground before:size-1.5 before:rounded-full before:bg-profit"
          >
            Live
          </Badge>
        )}
      </div>

      <div className="flex items-center gap-2 max-lg:ml-auto">
        <span aria-hidden="true" className="h-[18px] w-px bg-line max-lg:hidden" />
        <AlertDialog>
          <AlertDialogTrigger asChild>
            <Button
              variant="danger-outline"
              size="xs"
              className={ACTION_TOUCH}
              disabled={workingOrders === 0}
            >
              Cancel all
            </Button>
          </AlertDialogTrigger>
          <AlertDialogContent>
            <AlertDialogHeader>
              <AlertDialogTitle>Cancel all open orders?</AlertDialogTitle>
              <AlertDialogDescription>
                Every working order is withdrawn, across every symbol.{' '}
                <span className="font-mono text-foreground">{workingOrders}</span> in the book.
              </AlertDialogDescription>
            </AlertDialogHeader>
            <AlertDialogFooter>
              <AlertDialogCancel>Keep</AlertDialogCancel>
              <AlertDialogAction
                className={buttonVariants({ variant: 'destructive' })}
                onClick={onCancelAll}
              >
                Cancel all orders
              </AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>

        <AlertDialog>
          <AlertDialogTrigger asChild>
            <Button
              variant="danger-outline"
              size="xs"
              className={ACTION_TOUCH}
              disabled={openCount === 0}
            >
              Close all
            </Button>
          </AlertDialogTrigger>
          <AlertDialogContent>
            <AlertDialogHeader>
              <AlertDialogTitle>Close all positions?</AlertDialogTitle>
              <AlertDialogDescription>
                Every open position is squared off at market, across every symbol and product.{' '}
                <span className="font-mono text-foreground">{openCount}</span> open.
              </AlertDialogDescription>
            </AlertDialogHeader>
            <AlertDialogFooter>
              <AlertDialogCancel>Keep</AlertDialogCancel>
              <AlertDialogAction
                className={buttonVariants({ variant: 'destructive' })}
                onClick={onCloseAll}
              >
                Close all positions
              </AlertDialogAction>
            </AlertDialogFooter>
          </AlertDialogContent>
        </AlertDialog>
      </div>
    </div>
  )
}
