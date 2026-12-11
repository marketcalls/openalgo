import type { ReactNode, RefObject } from 'react'
import { Button } from '@/components/ui/button'
import { CAPTURE_IGNORE } from '@/lib/agent/cardImage'
import { fmtPrice, formatDateTimeIst, money } from '@/lib/trading/format'
import { cn } from '@/lib/utils'
import { Chip, percent, TONE, TONE_FILL, toneOf } from '../cards'
import type { Snapshot } from './snapshotSpec'

/** What every snapshot card is drawn from. */
export interface SnapshotCardBodyProps {
  snapshot: Snapshot
  /** The frame's title, named when the card cannot be drawn. */
  title?: string
  /** The frame's provenance label. */
  source?: string
  className?: string
  /** Swaps the card for the realtime one; absent where the card cannot stream. */
  onGoLive?: () => void
}

/** NSE and BSE currency derivatives trade in ticks of 0.0025, so their prices carry four decimals. */
const CURRENCY_TICK = 0.0025
const CURRENCY_EXCHANGES: ReadonlySet<string> = new Set(['CDS', 'BCD'])

/**
 * How one instrument's prices are written: its tick's decimals, at least two,
 * grouped the Indian way, so 3,071.20 sits beside 2,921.75.
 *
 * @param exchange - The instrument's exchange, which decides the tick.
 * @param reference - A price of the instrument, such as its last price, so
 *   every price of it is written with the same decimals.
 */
export function priceFormat(exchange?: string, reference?: number): (value: number) => string {
  const tick = exchange && CURRENCY_EXCHANGES.has(exchange) ? CURRENCY_TICK : undefined
  return (value) => fmtPrice(value, tick, reference || value)
}

function mark(currency: string): string {
  return currency === 'INR' ? '₹' : `${currency} `
}

/** An amount with its currency mark after the sign: `-₹380.00`. */
export function amountText(value: number, currency = 'INR'): string {
  return `${value < 0 ? '-' : ''}${mark(currency)}${money(value)}`
}

/** A change in money, always signed unless zero: `+₹1,240.50`. */
export function signedAmount(value: number, currency = 'INR'): string {
  return `${value > 0 ? '+' : value < 0 ? '-' : ''}${mark(currency)}${money(value)}`
}

/** A percentage change, signed unless zero. */
export function signedPercent(value: number): string {
  return `${value > 0 ? '+' : value < 0 ? '-' : ''}${percent(value)}`
}

/** The value, or a muted `--` that says why it is missing. */
export function orMissing(value: string | undefined, why: string): ReactNode {
  if (value !== undefined) return value
  return (
    <span className="text-muted-foreground" title={why}>
      --
    </span>
  )
}

/**
 * The day's change against the previous close, as a tinted chip in the chart
 * theme's green or red: the move in the instrument's price decimals and its
 * percent to two decimals, both signed. `data-tone` names the direction.
 */
export function ChangeChip({
  change,
  changePercent,
  format,
  className,
}: {
  change?: number
  changePercent?: number
  /** The instrument's price formatter. */
  format: (value: number) => string
  className?: string
}) {
  if (change === undefined) return null
  const tone = toneOf(change)
  return (
    <span
      data-tone={tone}
      className={cn(
        'inline-flex shrink-0 rounded px-1.5 py-px font-mono text-[12px] leading-4 font-medium whitespace-nowrap tabular-nums',
        TONE[tone],
        TONE_FILL[tone],
        className
      )}
    >
      {`${change > 0 ? '+' : change < 0 ? '-' : ''}${format(Math.abs(change))}`}
      {changePercent !== undefined && ` (${signedPercent(changePercent)})`}
    </span>
  )
}

/** Where the last price sits in the day's range, in one line: low, track, high. */
export function MiniRange({
  low,
  high,
  value,
  format,
  className,
}: {
  low: number
  high: number
  value: number
  format: (value: number) => string
  className?: string
}) {
  const span = high - low
  const at = Math.min(Math.max(span > 0 ? ((value - low) / span) * 100 : 50, 0), 100)
  return (
    <div
      className={cn(
        'flex min-w-0 items-center gap-2 font-mono text-[10px] leading-4 tabular-nums text-muted-foreground',
        className
      )}
    >
      <span className="shrink-0">{format(low)}</span>
      <div
        className="relative h-1 min-w-8 flex-1 rounded-full bg-muted"
        role="img"
        aria-label={`Day range: ${format(low)} to ${format(high)}, last ${format(value)}`}
      >
        <div
          className="absolute inset-y-0 left-0 rounded-full bg-foreground/20"
          style={{ width: `${at}%` }}
        />
        <span
          className="absolute top-1/2 h-2.5 w-0.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-foreground"
          style={{ left: `${at}%` }}
        />
      </div>
      <span className="shrink-0">{format(high)}</span>
    </div>
  )
}

/** A line under a card's numbers: an empty list, a missing quote, a notice. */
export function Note({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <p
      className={cn(
        'border-t border-border px-3 py-2 text-[12px] text-muted-foreground',
        className
      )}
    >
      {children}
    </p>
  )
}

/** The notices a read carried, one line each. */
export function Notices({ notices }: { notices: string[] }) {
  return (
    <>
      {notices.map((notice) => (
        <p
          key={notice}
          className="border-t border-border px-3 py-1.5 text-[11px] text-muted-foreground"
        >
          {notice}
        </p>
      ))}
    </>
  )
}

/** The header of a table column; numeric columns are right-aligned. */
export function Th({
  children,
  numeric,
  className,
}: {
  children: ReactNode
  numeric?: boolean
  className?: string
}) {
  return (
    <th
      scope="col"
      className={cn(
        'px-1 pb-1 text-[10px] leading-4 font-medium tracking-wide text-muted-foreground uppercase first:pl-0 last:pr-0',
        numeric ? 'text-right' : 'text-left',
        className
      )}
    >
      {children}
    </th>
  )
}

/** A table cell; numeric cells are right-aligned in tabular figures. */
export function Td({
  children,
  numeric,
  className,
}: {
  children: ReactNode
  numeric?: boolean
  className?: string
}) {
  return (
    <td
      className={cn(
        'px-1 py-1 align-top first:pl-0 last:pr-0',
        numeric && 'text-right font-mono tabular-nums whitespace-nowrap',
        className
      )}
    >
      {children}
    </td>
  )
}

/** A symbol, truncated with its full text on hover, over a muted second line. */
export function SymbolCell({ symbol, detail }: { symbol: string; detail?: string }) {
  return (
    <div className="min-w-0">
      <div className="truncate font-mono text-[12px] font-semibold text-foreground" title={symbol}>
        {symbol}
      </div>
      {detail && (
        <div className="truncate text-[10px] leading-4 tracking-wide text-muted-foreground uppercase">
          {detail}
        </div>
      )}
    </div>
  )
}

/** The words for a count of things: `1 order`, `3 orders`. */
export function counted(count: number, one: string, many = `${one}s`): string {
  return `${count} ${count === 1 ? one : many}`
}

export interface GoLive {
  /** What is streamed, for the button's accessible name: `SBIN`, `3 instruments`. */
  what: string
  onClick: () => void
}

export interface SnapshotFrameProps {
  /** The card's accessible name. */
  label: string
  /** The title: a symbol in mono, or a word. */
  heading: string
  /** Whether the heading is a symbol. */
  symbol?: boolean
  /** Chips beside the title: an exchange, a count. */
  chips?: string[]
  analyze: boolean
  /** Epoch milliseconds of the read. */
  takenAt?: number
  /** The frame's provenance label. */
  source?: string
  goLive?: GoLive
  className?: string
  frameRef?: RefObject<HTMLElement | null>
  children: ReactNode
}

/**
 * The frame every snapshot card is drawn in: the title with its chips and the
 * Analyzer badge, the body, and a footer that says when the numbers were read,
 * where from, and offers to go live where the card can stream.
 */
export function SnapshotFrame({
  label,
  heading,
  symbol,
  chips = [],
  analyze,
  takenAt,
  source,
  goLive,
  className,
  frameRef,
  children,
}: SnapshotFrameProps) {
  const taken = takenAt === undefined ? '' : formatDateTimeIst(takenAt)
  return (
    <figure
      ref={frameRef}
      className={cn(
        '@container my-3 min-w-0 overflow-hidden rounded-lg border border-border bg-card',
        className
      )}
      aria-label={label}
    >
      <div className="flex min-w-0 flex-wrap items-center gap-1.5 px-3 pt-2.5 pb-2">
        <span
          className={cn(
            'min-w-0 truncate text-[13px] font-semibold text-foreground',
            symbol && 'font-mono'
          )}
          title={heading}
        >
          {heading}
        </span>
        {chips.map((chip) => (
          <Chip key={chip}>{chip}</Chip>
        ))}
        {analyze && (
          <Chip className="border-amber-500/40 text-amber-600 dark:text-amber-400">Analyzer</Chip>
        )}
      </div>

      {children}

      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-border px-3 py-1.5">
        <p className="min-w-0 flex-1 text-[11px] text-muted-foreground">
          {taken ? `Snapshot ${taken} IST` : 'Snapshot'}
          {source ? `. Source: ${source}` : ''}
        </p>
        {goLive && (
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={goLive.onClick}
            aria-label={`Go live with ${goLive.what}`}
            title="Stream live prices in this card from the market data feed"
            className="h-7 px-3 text-[12px]"
            {...{ [CAPTURE_IGNORE]: '' }}
          >
            Go live
          </Button>
        )}
      </div>
    </figure>
  )
}
