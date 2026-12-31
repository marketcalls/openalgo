import { useState } from 'react'
import { Notice } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import {
  holderName,
  namedHolders,
  type Part,
  type PositionRow,
  UNCONFIRMED,
  whyNotConfirmed,
} from '@/lib/positionStrategies'
import { cn } from '@/lib/utils'
import type { BookMode, UndecidedLeg } from '@/types/trading'
import { MISSING, RULE, signTone } from './bookStyles'
import { MODE_NAMES } from './useCloseQuestion'

/*
 * What the Positions page shows of the strategies behind a position. The page
 * and `lib/positionStrategies` decide who holds what; these only draw it.
 */

const BAND = cn('bg-surface border-b border-line px-3 xl:px-4', RULE)

/** The missing sign, with the reason as a tooltip and as text for a screen reader. */
export function Unknown({ why }: { why: string }) {
  return (
    <span className="text-text-3 relative" title={why}>
      <span aria-hidden="true">{MISSING}</span>
      <span className="sr-only">{why}</span>
    </span>
  )
}

/** A money or percent figure in its tone, or the missing sign while a part of it is not known. */
export function Figure({
  value,
  why = 'Not known',
  format,
  plain = false,
}: {
  value: number | null
  /** The reason when it is not known. */
  why?: string
  format: (value: number) => string
  /** A price, which has no profit or loss tone. */
  plain?: boolean
}) {
  if (value === null) {
    return <Unknown why={why} />
  }
  return <span className={plain ? undefined : signTone(value)}>{format(value)}</span>
}

/** Every holder of a position with its quantity. */
export function HolderList({ holders, className }: { holders: Part[]; className?: string }) {
  return (
    <ul className={className}>
      {holders.map(({ holder, quantity }) => (
        <li key={holder} className="flex items-baseline justify-between gap-4">
          <span className="min-w-0 [overflow-wrap:anywhere]">{holderName(holder)} </span>
          <span className="font-mono tabular-nums">{quantity}</span>
        </li>
      ))}
    </ul>
  )
}

/**
 * Whose position a row is. Several holders, and a part that is not confirmed,
 * open their explanation by hover, keyboard focus or a tap.
 *
 * The click handler only opens it, never toggles: on a touch screen the tap
 * focuses the tag first, which already opens the tooltip, so a toggle would
 * shut it again on the same tap. preventDefault stops the tooltip's own close
 * on click.
 */
export function StrategyTag({
  row: { split, holder, choices },
  failed,
  className,
}: {
  row: PositionRow
  /** The strategies could not be read, rather than not yet. */
  failed: boolean
  className?: string
}) {
  const [open, setOpen] = useState(false)
  if (!split) {
    return failed ? (
      <Unknown why="The strategies could not be read" />
    ) : (
      <>
        <Skeleton aria-hidden="true" className="h-4 w-20" />
        <span className="sr-only">Reading the strategy</span>
      </>
    )
  }

  const holders = namedHolders(split)
  const names = holders.map((share) => holderName(share.holder))
  const text = holder
    ? holderName(holder)
    : names.length > 2
      ? `${names.length} holders`
      : names.join(' + ')
  const unconfirmed = holders.some((share) => share.holder === UNCONFIRMED)
  const variant =
    choices.includes(UNCONFIRMED) || (holder === null && unconfirmed) ? 'warning' : 'secondary'
  const isTogether = split.shares.some((share) => share.parts)

  if (holders.length === 1 && !unconfirmed && !isTogether) {
    return (
      <Badge variant={variant} className={className} title={text}>
        <span className="truncate">{text}</span>
      </Badge>
    )
  }
  return (
    <Tooltip open={open} onOpenChange={setOpen}>
      <Badge
        asChild
        variant={variant}
        // The tag stays 20 high, and a finger reaches 12 above and below it.
        className={cn(
          'relative overflow-visible after:absolute after:inset-x-0 after:-inset-y-3 md:after:hidden',
          className
        )}
      >
        <TooltipTrigger
          onClick={(event) => {
            event.preventDefault()
            setOpen(true)
          }}
        >
          <span className="truncate underline decoration-dotted underline-offset-2">{text}</span>
        </TooltipTrigger>
      </Badge>
      <TooltipContent className="flex flex-col gap-1.5 text-left">
        {split.shares.length > 0 && (holders.length > 1 || isTogether) && (
          <HolderList holders={holders} />
        )}
        {split.shares.length === 0 && names.length > 1 && (
          <p>Closed. Traded by {names.join(', ')}.</p>
        )}
        {unconfirmed && <p>{whyNotConfirmed(split)}</p>}
      </TooltipContent>
    </Tooltip>
  )
}

/** Says that the positions below stand without their strategies, and why a filter does nothing. */
export function StrategiesUnread({ failed, filtered }: { failed: boolean; filtered: boolean }) {
  if (!failed && !filtered) return null
  return (
    <output className={cn(BAND, 'text-text-2 block py-2 text-sm leading-5')}>
      {failed
        ? 'The strategies behind these positions could not be read. Press Refresh to try again.'
        : 'Reading the strategies behind these positions.'}
      {filtered && ' Until then every position is shown, not only the strategies you chose.'}
    </output>
  )
}

/** Says what a Strategy filter leaves out of the page because nobody is confirmed to hold it. */
export function UnconfirmedHidden({ count }: { count: number }) {
  if (count === 0) return null
  return (
    <output className={cn(BAND, 'text-text-2 block py-2 text-sm leading-5')}>
      Your Strategy filter hides{' '}
      {count === 1
        ? '1 position that is not confirmed'
        : `${count} positions that are not confirmed`}
      , in whole or in part. The total leaves that out.
    </output>
  )
}

/** Asks once per strategy whether what it held before belongs to Live or to Sandbox. */
export function UndecidedNotice({
  legs,
  onSettle,
}: {
  legs: UndecidedLeg[]
  onSettle: (strategy: string, name: string, mode: BookMode) => Promise<void>
}) {
  const [saving, setSaving] = useState(false)
  if (legs.length === 0) return null

  const strategies = [...new Map(legs.map((leg) => [leg.strategy, leg.name]))]
  const settle = async (strategy: string, name: string, mode: BookMode) => {
    setSaving(true)
    try {
      await onSettle(strategy, name, mode)
    } finally {
      setSaving(false)
    }
  }
  return (
    <div className={cn(BAND, 'py-3')}>
      <Notice tone="warning" className="flex flex-col gap-3 md:gap-2">
        {strategies.map(([strategy, name]) => {
          const symbols = legs.filter((leg) => leg.strategy === strategy).map((leg) => leg.symbol)
          return (
            <div key={strategy} className="flex flex-wrap items-center gap-x-3 gap-y-2">
              <p className="min-w-0 [overflow-wrap:anywhere]">
                {name} held {[...new Set(symbols)].join(', ')} before OpenAlgo kept Live and Sandbox
                apart. Which was it?
              </p>
              <div className="flex gap-2">
                {(['live', 'sandbox'] as const).map((mode) => (
                  <Button
                    key={mode}
                    variant="outline"
                    size="sm"
                    className="max-md:h-11 max-md:px-4 max-md:text-sm"
                    disabled={saving}
                    onClick={() => settle(strategy, name, mode)}
                    aria-label={`${MODE_NAMES[mode]}, for ${name}`}
                  >
                    {MODE_NAMES[mode]}
                  </Button>
                ))}
              </div>
            </div>
          )
        })}
      </Notice>
    </div>
  )
}
