import { useEffect, useMemo, useRef, useState } from 'react'
import {
  Table,
  TableBody,
  TableCell,
  TableFooter,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { useMarketData } from '@/hooks/useMarketData'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { PHONE_QUERY } from '@/lib/breakpoints'
import { isLegClosed, type StrategyLeg } from '@/lib/strategyMath'
import { cn } from '@/lib/utils'
import { MICRO_LABEL, RULE, sideChipClass } from './tags'

export interface PnLTabProps {
  legs: StrategyLeg[]
  /** F&O exchange (NFO/BFO/MCX) used to subscribe leg symbols on the WebSocket. */
  fnoExchange: string
  /** Snapshot prices from the option chain — used only until the first WS tick. */
  fallbackPrices: Record<string, number>
  formatCurrency: (value: number) => string
}

/** Briefly highlight a cell whenever its numeric value changes (WS tick). */
function useFlashOnChange(value: number | undefined): 'up' | 'down' | null {
  const prev = useRef<number | undefined>(value)
  const [flash, setFlash] = useState<'up' | 'down' | null>(null)

  useEffect(() => {
    if (value === undefined || prev.current === undefined) {
      prev.current = value
      return
    }
    if (value !== prev.current) {
      setFlash(value > prev.current ? 'up' : 'down')
      prev.current = value
      const t = setTimeout(() => setFlash(null), 450)
      return () => clearTimeout(t)
    }
  }, [value])

  return flash
}

function PriceCell({
  value,
  isClosed,
  formatCurrency,
}: {
  value: number | undefined
  isClosed: boolean
  formatCurrency: (value: number) => string
}) {
  const flash = useFlashOnChange(isClosed ? undefined : value)
  if (isClosed || value === undefined) {
    return <span className="text-text-3">--</span>
  }
  // A tick cue, not money: the flash is a raised ground, never green or red.
  return (
    <span
      className={cn(
        'inline-block rounded-sm px-1 font-mono tabular-nums transition-colors duration-300',
        flash && 'bg-raised'
      )}
    >
      {formatCurrency(value)}
    </span>
  )
}

function PnlCell({
  value,
  formatCurrency,
}: {
  value: number
  formatCurrency: (value: number) => string
}) {
  const flash = useFlashOnChange(value)
  return (
    <span
      className={cn(
        'inline-block rounded-sm px-1 font-mono tabular-nums transition-colors duration-300',
        value > 0 && 'text-profit',
        value < 0 && 'text-loss',
        flash && 'bg-raised'
      )}
    >
      {formatCurrency(value)}
    </span>
  )
}

/** The feed tag: an outline pill with a dot, as on the books. */
const FEED_TAG =
  'inline-flex items-center gap-1.5 rounded-full border border-line px-2 text-xs leading-5 text-text-2'

const HEAD = 'h-8 text-[11px] leading-4 font-medium tracking-[0.06em] text-text-3 uppercase'

/** One P&L row: the leg, its current price (open legs only) and its P&L. */
interface PnlRow {
  leg: StrategyLeg
  current: number | undefined
  pnl: number
  isClosed: boolean
}

/** Below 768 each leg is two lines: the contract and its P&L, then its prices. */
function PnlPhoneList({
  rows,
  total,
  formatCurrency,
}: {
  rows: PnlRow[]
  total: number
  formatCurrency: (value: number) => string
}) {
  return (
    <ul className={cn('border-t', RULE)}>
      {rows.map(({ leg, current, pnl, isClosed }) => (
        <li key={leg.id} className={cn('border-b px-4 py-2', RULE)}>
          <div className="flex items-center gap-2">
            <span
              className={cn(sideChipClass(leg.side), 'size-6')}
              title={leg.side === 'BUY' ? 'Buy' : 'Sell'}
            >
              {leg.side === 'BUY' ? 'B' : 'S'}
            </span>
            <span className="flex min-w-0 flex-1 flex-wrap items-baseline gap-x-1.5">
              <span className="font-mono text-sm font-medium [overflow-wrap:anywhere]">
                <span className="sr-only">Lots </span>
                <span className="tabular-nums">{leg.lots}×</span>{' '}
                {leg.segment === 'OPTION' ? `${leg.strike}${leg.optionType}` : 'FUT'}
              </span>
              <span className="font-mono text-xs text-text-3 tabular-nums">{leg.expiry}</span>
              {isClosed && (
                <span className="rounded-sm bg-raised px-1 text-[11px] leading-4 text-text-2">
                  Closed
                </span>
              )}
            </span>
            <span className="shrink-0 text-right text-sm whitespace-nowrap">
              <PnlCell value={pnl} formatCurrency={formatCurrency} />
            </span>
          </div>
          <div className="flex flex-wrap gap-x-4 pt-1 pl-8 text-xs text-text-3">
            <span className="whitespace-nowrap">
              Entry{' '}
              <span className="font-mono text-foreground tabular-nums">
                {formatCurrency(leg.price)}
              </span>
            </span>
            <span className="whitespace-nowrap text-foreground">
              <span className="text-text-3">Current </span>
              <PriceCell value={current} isClosed={isClosed} formatCurrency={formatCurrency} />
            </span>
            <span className="whitespace-nowrap">
              Exit{' '}
              {isClosed ? (
                <span className="font-mono text-foreground tabular-nums">
                  {formatCurrency(leg.exitPrice ?? 0)}
                </span>
              ) : (
                <span className="font-mono">--</span>
              )}
            </span>
          </div>
        </li>
      ))}
      <li className="flex items-center justify-between gap-3 bg-raised px-4 py-2">
        <span className={MICRO_LABEL}>Total P&amp;L</span>
        <span className="text-sm whitespace-nowrap">
          <PnlCell value={total} formatCurrency={formatCurrency} />
        </span>
      </li>
    </ul>
  )
}

export function PnLTab({ legs, fnoExchange, fallbackPrices, formatCurrency }: PnLTabProps) {
  // Only active (user-included) legs are considered "open" for this tab.
  // Excluded legs don't appear in the table, don't contribute to the total,
  // and don't consume a WebSocket subscription.
  const openLegs = useMemo(
    () => legs.filter((l) => l.active && !isLegClosed(l) && l.symbol),
    [legs]
  )

  // Build the subscription list from open legs only. Deduplicated on
  // (exchange, symbol). The memo ensures:
  //   • adding a new leg subscribes its symbol,
  //   • excluding a leg (uncheck) unsubscribes its symbol,
  //   • setting an exitPrice on a leg unsubscribes its symbol,
  //   • deleting a leg unsubscribes its symbol,
  //   • when no open legs remain, the hook is disabled and no WS traffic
  //     flows for this page (MarketDataManager ref-counts, so shared
  //     subscriptions elsewhere are unaffected).
  const legSubscriptions = useMemo(() => {
    const seen = new Set<string>()
    const out: Array<{ symbol: string; exchange: string }> = []
    for (const leg of openLegs) {
      const key = `${fnoExchange}:${leg.symbol}`
      if (seen.has(key)) continue
      seen.add(key)
      out.push({ symbol: leg.symbol, exchange: fnoExchange })
    }
    return out
  }, [openLegs, fnoExchange])

  const {
    data: marketData,
    isConnected,
    isPaused,
    isFallbackMode,
  } = useMarketData({
    symbols: legSubscriptions,
    mode: 'LTP',
    enabled: legSubscriptions.length > 0,
  })

  // Rows to display: included legs only. Closed legs stay (so user can see
  // their realised P&L) until they're explicitly excluded via the Positions
  // panel checkbox. Excluded legs disappear entirely.
  //
  // Price resolution per row:
  //   1) Live WebSocket LTP (true real-time),
  //   2) Option-chain snapshot (fallback until first tick),
  //   3) Leg entry price (last resort).
  // Closed legs don't need a current price — realised P&L is computed
  // directly from exitPrice vs entry.
  const rows = useMemo((): PnlRow[] => {
    return legs
      .filter((leg) => leg.active)
      .map((leg) => {
        const isClosed = isLegClosed(leg)
        let current: number | undefined
        if (!isClosed && leg.symbol) {
          const ws = marketData.get(`${fnoExchange}:${leg.symbol}`)
          if (ws?.data?.ltp !== undefined && ws.data.ltp > 0) {
            current = ws.data.ltp
          } else if (fallbackPrices[leg.id] !== undefined) {
            current = fallbackPrices[leg.id]
          } else {
            current = leg.price
          }
        }
        const qty = leg.lots * leg.lotSize
        const sign = leg.side === 'BUY' ? 1 : -1
        const effective = isClosed ? (leg.exitPrice ?? leg.price) : (current ?? leg.price)
        const pnl = sign * (effective - leg.price) * qty
        return { leg, current, pnl, isClosed }
      })
  }, [legs, marketData, fnoExchange, fallbackPrices])

  const total = useMemo(() => rows.reduce((acc, r) => acc + r.pnl, 0), [rows])
  const openCount = rows.filter((r) => !r.isClosed).length
  const closedCount = rows.filter((r) => r.isClosed).length
  const excludedCount = legs.length - rows.length
  const hasOpen = openCount > 0
  // Below 768 the seven columns do not fit, so each leg reads as two lines.
  const phone = useMediaQuery(PHONE_QUERY)
  const emptyMessage =
    legs.length === 0
      ? 'No legs yet.'
      : 'All legs are excluded. Re-include at least one from the Positions panel.'

  const streamingState: 'streaming' | 'paused' | 'fallback' | 'connecting' | 'idle' = !hasOpen
    ? 'idle'
    : isConnected
      ? 'streaming'
      : isPaused
        ? 'paused'
        : isFallbackMode
          ? 'fallback'
          : 'connecting'

  return (
    <div className="min-w-0">
      {/* Header: live streaming status */}
      <div className="flex min-h-10 items-center justify-between gap-2 px-4 py-1.5">
        <div className="flex items-center gap-2.5">
          <span className="text-sm leading-5 font-semibold text-foreground">Live P&amp;L</span>
          {streamingState === 'streaming' && (
            <span className={FEED_TAG}>
              <span aria-hidden="true" className="size-1.5 rounded-full bg-profit" />
              Streaming
            </span>
          )}
          {streamingState === 'paused' && (
            <span className={FEED_TAG}>
              <span aria-hidden="true" className="size-1.5 rounded-full bg-warning" />
              Paused
            </span>
          )}
          {streamingState === 'fallback' && (
            <span className={FEED_TAG}>
              <span aria-hidden="true" className="size-1.5 rounded-full bg-text-3" />
              Polling
            </span>
          )}
          {streamingState === 'connecting' && (
            <span className={FEED_TAG}>
              <span aria-hidden="true" className="size-1.5 animate-pulse rounded-full bg-text-3" />
              Connecting
            </span>
          )}
          {streamingState === 'idle' && (
            <span className={FEED_TAG}>
              <span aria-hidden="true" className="size-1.5 rounded-full border border-edge" />
              Idle
            </span>
          )}
        </div>
        <span className="font-mono text-xs text-text-3 tabular-nums">
          {openCount} open · {closedCount} closed
          {excludedCount > 0 && ` · ${excludedCount} excluded`}
        </span>
      </div>

      {/* Below 768 the seven columns do not fit, so the phone list replaces the table. */}
      {phone ? (
        rows.length === 0 ? (
          <p className="px-4 py-8 text-center text-sm text-text-2">{emptyMessage}</p>
        ) : (
          <PnlPhoneList rows={rows} total={total} formatCurrency={formatCurrency} />
        )
      ) : (
        <>
          {/* table-fixed + explicit column widths prevent layout jitter when
          streaming ticks change the character-length of Current/P&L cells
          (e.g. 29.20 → 29.5 → 129.00). Each numeric column reserves
          enough space for realistic maximum values and right-aligns content
          within; the Position column is the only fluid one. */}
          <Table className="min-w-[540px] table-fixed">
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead className={cn(HEAD, 'w-16 text-center')}>Action</TableHead>
                <TableHead className={cn(HEAD, 'w-11 text-right')}>Lots</TableHead>
                <TableHead className={HEAD}>Position</TableHead>
                <TableHead className={cn(HEAD, 'w-20 text-right')}>Entry</TableHead>
                <TableHead className={cn(HEAD, 'w-20 text-right')}>Current</TableHead>
                <TableHead className={cn(HEAD, 'w-20 text-right')}>Exit</TableHead>
                <TableHead className={cn(HEAD, 'w-28 pr-4 text-right')}>P&amp;L</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.length === 0 && (
                <TableRow>
                  <TableCell colSpan={7} className="py-8 text-center text-sm text-text-2">
                    {emptyMessage}
                  </TableCell>
                </TableRow>
              )}
              {rows.map(({ leg, current, pnl, isClosed }) => (
                <TableRow key={leg.id} className={cn(!leg.active && 'opacity-50')}>
                  <TableCell className="text-center">
                    <span
                      className={cn(sideChipClass(leg.side), 'size-6')}
                      title={leg.side === 'BUY' ? 'Buy' : 'Sell'}
                    >
                      {leg.side === 'BUY' ? 'B' : 'S'}
                    </span>
                  </TableCell>
                  <TableCell className="text-right font-mono text-sm tabular-nums">
                    {leg.lots}
                  </TableCell>
                  <TableCell className="min-w-0 text-sm">
                    {/* Two lines in a narrow column: the contract, then its expiry and state. */}
                    <span className="flex min-w-0 flex-col gap-0.5">
                      <span className="font-mono font-medium [overflow-wrap:anywhere]">
                        {leg.segment === 'OPTION' ? `${leg.strike}${leg.optionType}` : 'FUT'}
                      </span>
                      <span className="flex min-w-0 items-center gap-1.5">
                        <span className="font-mono text-xs text-text-3 tabular-nums">
                          {leg.expiry}
                        </span>
                        {isClosed && (
                          <span className="rounded-sm bg-raised px-1 text-[11px] leading-4 text-text-2">
                            Closed
                          </span>
                        )}
                      </span>
                    </span>
                  </TableCell>
                  <TableCell className="text-right font-mono text-sm whitespace-nowrap tabular-nums">
                    {formatCurrency(leg.price)}
                  </TableCell>
                  <TableCell className="text-right text-sm whitespace-nowrap">
                    <PriceCell
                      value={current}
                      isClosed={isClosed}
                      formatCurrency={formatCurrency}
                    />
                  </TableCell>
                  <TableCell className="text-right font-mono text-sm whitespace-nowrap tabular-nums">
                    {isClosed ? (
                      <span>{formatCurrency(leg.exitPrice ?? 0)}</span>
                    ) : (
                      <span className="text-text-3">--</span>
                    )}
                  </TableCell>
                  <TableCell className="pr-4 text-right text-sm whitespace-nowrap">
                    <PnlCell value={pnl} formatCurrency={formatCurrency} />
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
            {rows.length > 0 && (
              <TableFooter>
                <TableRow>
                  <TableCell
                    colSpan={6}
                    className="pl-4 text-[11px] leading-4 font-medium tracking-[0.06em] text-text-3 uppercase"
                  >
                    Total P&amp;L
                  </TableCell>
                  <TableCell className="pr-4 text-right text-sm whitespace-nowrap">
                    <PnlCell value={total} formatCurrency={formatCurrency} />
                  </TableCell>
                </TableRow>
              </TableFooter>
            )}
          </Table>
        </>
      )}
    </div>
  )
}
