/**
 * The position book as a dock table. One row per (symbol, exchange, product),
 * so an MIS and an NRML position in the same contract are two rows, and the
 * zero-quantity rows the broker still reports stay visible with their
 * realised figure and no Close.
 *
 * Close is per row, through the web route that squares off one position.
 * The endpoint that squares off everything is behind the header's Close all
 * and nowhere near a row button.
 */

import { useState } from 'react'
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
import { Button, buttonVariants } from '@/components/ui/button'
import type { SearchRow } from '@/lib/trading/terminal'
import { cn } from '@/lib/utils'
import { type DockPosition, positionKey } from './blotter'
import {
  ACTION_TOUCH,
  EmptyRows,
  isActiveRow,
  isRowClick,
  netQtyClass,
  placeholderClass,
  ROW,
  ROW_ACTIVE,
  SymbolCell,
  TABLE,
  TD,
  TD_CODE,
  TD_NUM,
  TH,
  TH_NUM,
  toneClass,
} from './cells'
import { fmt2, signed, signedQty } from './format'

interface Props {
  positions: DockPosition[]
  activeSymbol?: string | null
  onPick(row: SearchRow): void
  /** Confirmed by the user; the caller places the square-off. */
  onClose(position: DockPosition): void
  isLoading?: boolean
}

export function PositionsTable({ positions, activeSymbol, onPick, onClose, isLoading }: Props) {
  const [pending, setPending] = useState<DockPosition | null>(null)

  return (
    <>
      <table className={TABLE}>
        <thead>
          <tr>
            <th scope="col" className={TH}>
              Symbol
            </th>
            <th scope="col" className={TH}>
              Exch
            </th>
            <th scope="col" className={TH}>
              Product
            </th>
            <th scope="col" className={TH_NUM}>
              Net qty
            </th>
            <th scope="col" className={TH_NUM}>
              Avg
            </th>
            <th scope="col" className={TH_NUM}>
              LTP
            </th>
            <th scope="col" className={TH_NUM}>
              P&amp;L
            </th>
            <th scope="col" className={TH_NUM}>
              <span className="sr-only">Actions</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {positions.length === 0 && (
            <EmptyRows colSpan={8} loading={isLoading}>
              {isLoading ? 'Loading positions' : 'No positions.'}
            </EmptyRows>
          )}
          {positions.map((p) => {
            const active = isActiveRow(activeSymbol, p)
            const open = p.quantity !== 0
            return (
              <tr
                key={positionKey(p)}
                // A flat row keeps its realised figure but steps back: nothing in it
                // can move. It steps back to text-2, never to an opacity, which
                // would take every figure under 4.5:1; the P&L keeps its tone.
                className={cn(ROW, active && ROW_ACTIVE, !open && '[&>td]:text-text-2')}
                onClick={(e) => {
                  if (isRowClick(e)) onPick({ symbol: p.symbol, exchange: p.exchange })
                }}
              >
                <SymbolCell symbol={p.symbol} exchange={p.exchange} active={active} onPick={onPick}>
                  {p.message && (
                    <p className="max-w-sm whitespace-normal font-sans text-xs font-normal text-text-2">
                      {p.message}
                    </p>
                  )}
                </SymbolCell>
                <td className={TD_CODE}>{p.exchange}</td>
                <td className={TD_CODE}>{p.product}</td>
                <td className={cn(TD_NUM, 'font-medium', netQtyClass(p.quantity))}>
                  {signedQty(p.quantity)}
                </td>
                <td className={TD_NUM}>{fmt2(p.average_price)}</td>
                <td className={cn(TD_NUM, !p.ltp && placeholderClass(active))}>
                  {p.ltp ? fmt2(p.ltp) : '--'}
                </td>
                {/* The tone on the figure, not the cell, so a flat row's text-2 leaves it. */}
                <td className={cn(TD_NUM, 'font-medium')}>
                  <span className={toneClass(p.pnl)}>{signed(p.pnl)}</span>
                </td>
                <td className={cn(TD, 'text-right')}>
                  {open && (
                    <Button
                      variant="danger-outline"
                      size="xs"
                      className={ACTION_TOUCH}
                      onClick={() => setPending(p)}
                      aria-label={`Close ${p.product} position in ${p.symbol}`}
                    >
                      Close
                    </Button>
                  )}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>

      <AlertDialog open={pending !== null} onOpenChange={(o) => !o && setPending(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Close {pending?.symbol}?</AlertDialogTitle>
            <AlertDialogDescription>
              Places a market order on the opposite side for the net{' '}
              <span className="font-mono text-foreground">
                {pending ? signedQty(pending.quantity) : ''} {pending?.product}
              </span>{' '}
              position on <span className="font-mono text-foreground">{pending?.exchange}</span>.
              Only this position is squared off.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Keep</AlertDialogCancel>
            <AlertDialogAction
              // The one solid danger on the dock: the final word of a confirm.
              className={buttonVariants({ variant: 'destructive' })}
              onClick={() => {
                if (pending) onClose(pending)
                setPending(null)
              }}
            >
              Close position
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}
