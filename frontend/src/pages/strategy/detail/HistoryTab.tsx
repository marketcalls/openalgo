import { useMemo, useState } from 'react'
import { buildRoundTrips, type RoundTrip } from '@/api/strategy_module'
import { RowFigure, StratPanel } from '@/components/strategy-module/StrategyParts'
import { MICRO, RULE, SEG_GROUP, segItem } from '@/components/strategy-module/strategyLook'
import { Badge } from '@/components/ui/badge'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { PHONE_QUERY } from '@/lib/breakpoints'
import { rowKeyMap } from '@/lib/rowKeys'
import { cn } from '@/lib/utils'
import {
  formatDuration,
  formatIst,
  formatPnl,
  type Order,
  pnlToneClass,
  type Run,
} from '@/types/strategy_module'
import { STAT_CELL } from './detailFormat'
import { PhoneLine, PhoneRow, RowSymbol, Stat, StatStrip } from './detailParts'

type ModeFilter = 'all' | 'live' | 'sandbox'

interface RunTrade {
  run_id: number
  mode: string
  entry_time: string
  exit_time: string
  num_legs: number
  pnl: number
  exit_kinds: string[]
}

/** A run's mode as a mono tag: live in the warning tone, because it reached the broker. */
function ModeBadge({ mode }: { mode: string | undefined }) {
  return (
    <Badge variant={mode === 'live' ? 'warning' : 'secondary'} className="font-mono">
      {mode ?? '--'}
    </Badge>
  )
}

const STRIP = 'grid-cols-2 md:grid-cols-3 xl:grid-cols-5'

/** A signed P&L at the right end of a phone row, named for a screen reader. */
function RowPnl({ label, value, text }: { label: string; value: number; text: string }) {
  return (
    <span
      className={cn(
        'text-foreground font-mono text-sm leading-5 font-semibold',
        pnlToneClass(value)
      )}
    >
      <span className="sr-only">{label} </span>
      {text}
    </span>
  )
}

// Below 768 each table row is a list row carrying every one of its columns.

function RunTradePhoneRow({ trade }: { trade: RunTrade }) {
  const minutes =
    (new Date(trade.exit_time).getTime() - new Date(trade.entry_time).getTime()) / 60000
  return (
    <PhoneRow
      title={
        <>
          <span className="text-foreground font-mono text-sm leading-5">#{trade.run_id}</span>
          <ModeBadge mode={trade.mode} />
        </>
      }
      aside={<RowPnl label="Net P&L" value={trade.pnl} text={formatPnl(trade.pnl)} />}
    >
      <PhoneLine>
        <RowFigure label="Legs" value={trade.num_legs} />
        <RowFigure label="Duration" value={formatDuration(minutes)} />
      </PhoneLine>
      <PhoneLine>
        <RowFigure label="Entry (first leg)" value={formatIst(trade.entry_time)} />
        <RowFigure label="Exit (last leg)" value={formatIst(trade.exit_time)} />
      </PhoneLine>
      <div className="flex flex-wrap gap-1">
        {trade.exit_kinds.map((kind) => (
          <Badge key={kind} variant="outline" className="font-mono">
            {kind}
          </Badge>
        ))}
      </div>
    </PhoneRow>
  )
}

function LegTripPhoneRow({ trip, mode }: { trip: RoundTrip; mode: string | undefined }) {
  return (
    <PhoneRow
      title={
        <>
          <span className="text-foreground font-mono text-sm leading-5">#{trip.run_id}</span>
          <ModeBadge mode={mode} />
          <RowSymbol>{trip.symbol}</RowSymbol>
          <span className="text-text-3 font-mono text-xs">{trip.exchange}</span>
          <Badge variant={trip.side === 'long' ? 'buy' : 'sell'}>{trip.side}</Badge>
        </>
      }
      aside={<RowPnl label="P&L" value={trip.pnl} text={formatPnl(trip.pnl)} />}
    >
      <PhoneLine>
        <RowFigure label="Qty" value={trip.qty} />
        <RowFigure label="Entry" value={trip.entry_price.toFixed(2)} />
        <RowFigure label="Exit" value={trip.exit_price.toFixed(2)} />
        <Badge variant="outline" className="font-mono">
          {trip.exit_kind}
        </Badge>
      </PhoneLine>
      <PhoneLine>
        <RowFigure label="Entry time" value={formatIst(trip.entry_time)} />
        <RowFigure label="Exit time" value={formatIst(trip.exit_time)} />
      </PhoneLine>
    </PhoneRow>
  )
}

function RunPhoneRow({ run }: { run: Run }) {
  return (
    <PhoneRow
      title={
        <>
          <span className="text-foreground font-mono text-sm leading-5">#{run.id}</span>
          <ModeBadge mode={run.mode} />
        </>
      }
      aside={<RowPnl label="P&L" value={run.pnl_realized} text={run.pnl_realized.toFixed(2)} />}
    >
      <PhoneLine>
        <RowFigure label="Started" value={formatIst(run.started_at)} />
        <RowFigure label="Stopped" value={formatIst(run.stopped_at)} />
      </PhoneLine>
      <PhoneLine>
        {run.stop_reason ? (
          <Badge variant="outline" className="font-mono">
            {run.stop_reason}
          </Badge>
        ) : (
          <RowFigure label="Reason" value="--" />
        )}
        <span>
          Trigger <span className="text-foreground">{run.trigger_source}</span>
        </span>
      </PhoneLine>
    </PhoneRow>
  )
}

export function HistoryTab({ runs, orders }: { runs: Run[]; orders: Order[] }) {
  const phone = useMediaQuery(PHONE_QUERY)
  const [modeFilter, setModeFilter] = useState<ModeFilter>('all')

  const allTrips = useMemo(() => buildRoundTrips(orders), [orders])

  const runModeById = useMemo(() => {
    const map = new Map<number, string>()
    for (const run of runs) map.set(run.id, run.mode)
    return map
  }, [runs])

  const tripsByMode = useMemo(() => {
    const live: RoundTrip[] = []
    const sandbox: RoundTrip[] = []
    for (const trip of allTrips) {
      if (runModeById.get(trip.run_id) === 'live') live.push(trip)
      else sandbox.push(trip)
    }
    return { live, sandbox }
  }, [allTrips, runModeById])

  const trips = useMemo(() => {
    if (modeFilter === 'all') return allTrips
    return allTrips.filter((trip) => runModeById.get(trip.run_id) === modeFilter)
  }, [allTrips, modeFilter, runModeById])
  const tripKeys = useMemo(
    () => rowKeyMap(trips, (trip) => `${trip.run_id}-${trip.leg_id}`),
    [trips]
  )

  // A multi-leg basket closes as ONE trade attempt: its win or loss is the sum
  // across its legs. Counting each leg separately would score a strangle that
  // exits at +400 / -300 as one win and one loss instead of one winning trade.
  const runTrades = useMemo<RunTrade[]>(() => {
    const byRun = new Map<number, RunTrade>()
    for (const trip of trips) {
      const existing = byRun.get(trip.run_id)
      if (existing) {
        existing.pnl += trip.pnl
        existing.num_legs += 1
        if (trip.entry_time < existing.entry_time) existing.entry_time = trip.entry_time
        if (trip.exit_time > existing.exit_time) existing.exit_time = trip.exit_time
        if (!existing.exit_kinds.includes(trip.exit_kind)) existing.exit_kinds.push(trip.exit_kind)
      } else {
        byRun.set(trip.run_id, {
          run_id: trip.run_id,
          mode: runModeById.get(trip.run_id) ?? 'sandbox',
          entry_time: trip.entry_time,
          exit_time: trip.exit_time,
          num_legs: 1,
          pnl: trip.pnl,
          exit_kinds: [trip.exit_kind],
        })
      }
    }
    return Array.from(byRun.values()).sort((a, b) => b.exit_time.localeCompare(a.exit_time))
  }, [trips, runModeById])

  const stats = useMemo(() => {
    const total = runTrades.length
    const winners = runTrades.filter((trade) => trade.pnl > 0)
    const losers = runTrades.filter((trade) => trade.pnl < 0)
    const wins = winners.length
    const losses = losers.length
    const scratches = total - wins - losses
    const winRate = total > 0 ? (wins / total) * 100 : 0
    const totalPnl = runTrades.reduce((sum, trade) => sum + trade.pnl, 0)
    const avgPnl = total > 0 ? totalPnl / total : 0
    const grossWin = winners.reduce((sum, trade) => sum + trade.pnl, 0)
    const grossLoss = losers.reduce((sum, trade) => sum + trade.pnl, 0)
    const avgWin = wins > 0 ? grossWin / wins : 0
    const avgLoss = losses > 0 ? grossLoss / losses : 0
    const rrRatio = avgLoss !== 0 ? Math.abs(avgWin / avgLoss) : avgWin > 0 ? Infinity : 0
    const profitFactor =
      grossLoss !== 0 ? Math.abs(grossWin / grossLoss) : grossWin > 0 ? Infinity : 0
    const bestTrade = total > 0 ? Math.max(...runTrades.map((t) => t.pnl)) : 0
    const worstTrade = total > 0 ? Math.min(...runTrades.map((t) => t.pnl)) : 0

    const chronological = [...runTrades].sort((a, b) => a.exit_time.localeCompare(b.exit_time))
    let maxDrawdown = 0
    let peak = 0
    let cumulative = 0
    for (const trade of chronological) {
      cumulative += trade.pnl
      if (cumulative > peak) peak = cumulative
      const drawdown = cumulative - peak
      if (drawdown < maxDrawdown) maxDrawdown = drawdown
    }

    let maxLoseStreak = 0
    let currentLose = 0
    let maxWinStreak = 0
    let currentWin = 0
    for (const trade of chronological) {
      if (trade.pnl < 0) {
        currentLose += 1
        currentWin = 0
        if (currentLose > maxLoseStreak) maxLoseStreak = currentLose
      } else if (trade.pnl > 0) {
        currentWin += 1
        currentLose = 0
        if (currentWin > maxWinStreak) maxWinStreak = currentWin
      } else {
        currentWin = 0
        currentLose = 0
      }
    }

    let totalDurationMs = 0
    let counted = 0
    for (const trade of runTrades) {
      const start = new Date(trade.entry_time).getTime()
      const end = new Date(trade.exit_time).getTime()
      if (!Number.isNaN(start) && !Number.isNaN(end) && end > start) {
        totalDurationMs += end - start
        counted += 1
      }
    }
    const avgDurationMinutes = counted > 0 ? totalDurationMs / counted / 60000 : 0

    // Exit kinds stay leg-level: a basket can go out through several rules at
    // once, and which rule closed which leg is what tuning needs to see.
    const exitKindCounts: Record<string, number> = {}
    const exitKindPnl: Record<string, number> = {}
    for (const trip of trips) {
      exitKindCounts[trip.exit_kind] = (exitKindCounts[trip.exit_kind] || 0) + 1
      exitKindPnl[trip.exit_kind] = (exitKindPnl[trip.exit_kind] || 0) + trip.pnl
    }

    return {
      total,
      wins,
      losses,
      scratches,
      winRate,
      totalPnl,
      avgPnl,
      grossWin,
      grossLoss,
      avgWin,
      avgLoss,
      rrRatio,
      profitFactor,
      bestTrade,
      worstTrade,
      maxDrawdown,
      maxLoseStreak,
      maxWinStreak,
      avgDurationMinutes,
      exitKindCounts,
      exitKindPnl,
    }
  }, [runTrades, trips])

  const totalTrades = stats.total

  if (runs.length === 0 && totalTrades === 0) {
    return (
      <div className={cn('border-line border-b py-12 text-center', RULE)}>
        <p className="text-text-2 text-sm">
          No history yet. Each completed entry+exit will appear here as one trade row.
        </p>
      </div>
    )
  }

  return (
    <div className="flex flex-col">
      <StratPanel
        title="Strategy performance"
        meta={
          modeFilter === 'all'
            ? 'Aggregated across every closed trade: all runs, all days, both modes.'
            : modeFilter === 'live'
              ? 'Live trades only: real money, real broker.'
              : 'Sandbox trades only: no real money.'
        }
        actions={
          <div className={cn(SEG_GROUP, 'max-md:h-11')}>
            {(
              [
                { value: 'all', label: 'All', count: allTrips.length },
                { value: 'live', label: 'Live', count: tripsByMode.live.length },
                { value: 'sandbox', label: 'Sandbox', count: tripsByMode.sandbox.length },
              ] as const
            ).map((option) => (
              <button
                key={option.value}
                type="button"
                onClick={() => setModeFilter(option.value)}
                className={segItem(modeFilter === option.value, 'px-2.5 text-xs')}
              >
                {option.label}
                <span className="text-text-3 ml-1 font-mono">({option.count})</span>
              </button>
            ))}
          </div>
        }
        contentClassName="p-0"
      >
        {totalTrades === 0 ? (
          <p className="text-text-2 py-6 text-center text-sm">
            No {modeFilter === 'all' ? '' : `${modeFilter} `}trades yet.
          </p>
        ) : (
          <>
            <StatStrip className={STRIP}>
              <Stat label="Trades" value={String(totalTrades)} />
              <Stat label="Win rate" value={`${stats.winRate.toFixed(1)}%`} />
              <Stat
                label="Wins / Losses"
                value={`${stats.wins} / ${stats.losses}${
                  stats.scratches ? ` (+${stats.scratches})` : ''
                }`}
              />
              <Stat
                label="Total P&L"
                value={formatPnl(stats.totalPnl)}
                tone={stats.totalPnl > 0 ? 'good' : stats.totalPnl < 0 ? 'bad' : 'neutral'}
                bold
              />
              <Stat
                label="Avg P&L / run"
                value={formatPnl(stats.avgPnl)}
                tone={stats.avgPnl > 0 ? 'good' : stats.avgPnl < 0 ? 'bad' : 'neutral'}
              />
            </StatStrip>

            <p className={cn(MICRO, 'px-3 pt-4 pb-1 xl:px-4')}>Winner / loser profile</p>
            <StatStrip className={STRIP}>
              <Stat
                label="Avg win"
                value={stats.avgWin === 0 ? '--' : formatPnl(stats.avgWin)}
                tone="good"
              />
              <Stat
                label="Avg loss"
                value={stats.avgLoss === 0 ? '--' : formatPnl(stats.avgLoss)}
                tone="bad"
              />
              <Stat
                label="Reward / Risk"
                value={
                  stats.rrRatio === Infinity
                    ? '∞'
                    : stats.rrRatio === 0
                      ? '--'
                      : stats.rrRatio.toFixed(2)
                }
                tone={stats.rrRatio >= 2 ? 'good' : stats.rrRatio > 1 ? 'warn' : 'bad'}
              />
              <Stat
                label="Profit factor"
                value={
                  stats.profitFactor === Infinity
                    ? '∞'
                    : stats.profitFactor === 0
                      ? '--'
                      : stats.profitFactor.toFixed(2)
                }
                tone={stats.profitFactor >= 1.5 ? 'good' : stats.profitFactor > 1 ? 'warn' : 'bad'}
              />
              <Stat
                label="Best / Worst"
                value={`${formatPnl(stats.bestTrade)} / ${formatPnl(stats.worstTrade)}`}
              />
            </StatStrip>

            <p className={cn(MICRO, 'px-3 pt-4 pb-1 xl:px-4')}>Risk &amp; behaviour</p>
            <StatStrip className={STRIP}>
              <Stat
                label="Max drawdown"
                value={stats.maxDrawdown === 0 ? '--' : formatPnl(stats.maxDrawdown)}
                tone="bad"
              />
              <Stat
                label="Worst losing streak"
                value={`${stats.maxLoseStreak} ${stats.maxLoseStreak === 1 ? 'loss' : 'losses'}`}
                tone={stats.maxLoseStreak >= 5 ? 'bad' : undefined}
              />
              <Stat
                label="Best winning streak"
                value={`${stats.maxWinStreak} ${stats.maxWinStreak === 1 ? 'win' : 'wins'}`}
                tone={stats.maxWinStreak >= 3 ? 'good' : undefined}
              />
              <Stat label="Avg trade duration" value={formatDuration(stats.avgDurationMinutes)} />
              <Stat
                label="Gross win / loss"
                value={`${formatPnl(stats.grossWin)} / ${formatPnl(stats.grossLoss)}`}
              />
            </StatStrip>

            {Object.keys(stats.exitKindCounts).length > 0 && (
              <div className="flex flex-col gap-1.5 px-3 pt-4 pb-3 xl:px-4 xl:pb-4">
                <p className={MICRO}>Exit reasons</p>
                <div className="flex flex-wrap gap-2">
                  {Object.entries(stats.exitKindCounts)
                    .sort((a, b) => b[1] - a[1])
                    .map(([kind, count]) => {
                      const pct = (count / totalTrades) * 100
                      const pnl = stats.exitKindPnl[kind] ?? 0
                      return (
                        <div
                          key={kind}
                          className="border-line bg-raised flex items-center gap-2 rounded-md border px-2.5 py-1"
                        >
                          <span className="text-foreground font-mono text-xs">{kind}</span>
                          <span className="text-text-2 text-xs">
                            {count} ({pct.toFixed(0)}%)
                          </span>
                          <span className={cn('font-mono text-xs', pnlToneClass(pnl))}>
                            {formatPnl(pnl)}
                          </span>
                        </div>
                      )
                    })}
                </div>
              </div>
            )}
          </>
        )}
      </StratPanel>

      {(tripsByMode.live.length > 0 || tripsByMode.sandbox.length > 0) && (
        <StratPanel
          title="By mode"
          meta="Sandbox trades used no real money; live trades did. Win rate counts a multi-leg basket as one trade attempt."
          contentClassName="p-0"
        >
          <div className="grid overflow-hidden sm:grid-cols-2">
            {(['live', 'sandbox'] as const).map((mode) => {
              const list = tripsByMode[mode]
              const byRun = new Map<number, number>()
              for (const trip of list) {
                byRun.set(trip.run_id, (byRun.get(trip.run_id) ?? 0) + trip.pnl)
              }
              const runPnls = Array.from(byRun.values())
              const total = runPnls.length
              const wins = runPnls.filter((pnl) => pnl > 0).length
              const winRate = total > 0 ? (wins / total) * 100 : 0
              const pnl = runPnls.reduce((sum, value) => sum + value, 0)
              return (
                <div key={mode} className={cn(STAT_CELL, 'gap-2')}>
                  <div className="flex items-center justify-between gap-2">
                    <Badge
                      variant={mode === 'live' ? 'warning' : 'secondary'}
                      className="font-mono"
                    >
                      {mode.toUpperCase()}
                    </Badge>
                    <span className="text-text-2 text-xs">
                      {total} {total === 1 ? 'trade' : 'trades'} · {list.length}{' '}
                      {list.length === 1 ? 'leg' : 'legs'}
                    </span>
                  </div>
                  <div className="grid grid-cols-3 gap-2 text-sm">
                    <div>
                      <p className={MICRO}>Net P&amp;L</p>
                      <p
                        className={cn('text-foreground font-mono font-semibold', pnlToneClass(pnl))}
                      >
                        {total === 0 ? '--' : formatPnl(pnl)}
                      </p>
                    </div>
                    <div>
                      <p className={MICRO}>Win rate</p>
                      <p className="text-foreground font-mono font-semibold">
                        {total === 0 ? '--' : `${winRate.toFixed(1)}%`}
                      </p>
                    </div>
                    <div>
                      <p className={MICRO}>Wins / Total</p>
                      <p className="text-foreground font-mono font-semibold">
                        {wins} / {total}
                      </p>
                    </div>
                  </div>
                </div>
              )
            })}
          </div>
        </StratPanel>
      )}

      <StratPanel
        title="Trade summary (per run)"
        meta="One row per run (= one trade attempt). Net P&L is the sum of every leg's round-trip in that run."
        contentClassName="p-0"
      >
        {runTrades.length === 0 ? (
          <p className="text-text-2 py-8 text-center text-sm">No closed runs yet.</p>
        ) : phone ? (
          <ul>
            {runTrades.map((trade) => (
              <RunTradePhoneRow key={trade.run_id} trade={trade} />
            ))}
          </ul>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Run</TableHead>
                <TableHead>Mode</TableHead>
                <TableHead className="text-right">Legs</TableHead>
                <TableHead>Entry (first leg)</TableHead>
                <TableHead>Exit (last leg)</TableHead>
                <TableHead>Duration</TableHead>
                <TableHead>Exit kinds</TableHead>
                <TableHead className="text-right">Net P&amp;L</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {runTrades.map((trade) => {
                const minutes =
                  (new Date(trade.exit_time).getTime() - new Date(trade.entry_time).getTime()) /
                  60000
                return (
                  <TableRow key={trade.run_id}>
                    <TableCell className="font-mono text-xs">#{trade.run_id}</TableCell>
                    <TableCell>
                      <ModeBadge mode={trade.mode} />
                    </TableCell>
                    <TableCell className="text-right font-mono text-xs">{trade.num_legs}</TableCell>
                    <TableCell className="text-text-2 font-mono text-xs whitespace-nowrap">
                      {formatIst(trade.entry_time)}
                    </TableCell>
                    <TableCell className="text-text-2 font-mono text-xs whitespace-nowrap">
                      {formatIst(trade.exit_time)}
                    </TableCell>
                    <TableCell className="font-mono text-xs">{formatDuration(minutes)}</TableCell>
                    <TableCell>
                      <div className="flex flex-wrap gap-1">
                        {trade.exit_kinds.map((kind) => (
                          <Badge key={kind} variant="outline" className="font-mono">
                            {kind}
                          </Badge>
                        ))}
                      </div>
                    </TableCell>
                    <TableCell
                      className={cn('text-right font-mono font-semibold', pnlToneClass(trade.pnl))}
                    >
                      {formatPnl(trade.pnl)}
                    </TableCell>
                  </TableRow>
                )
              })}
            </TableBody>
          </Table>
        )}
      </StratPanel>

      <StratPanel
        title="Leg detail"
        meta="One row per leg round-trip, FIFO-matched within each leg. Useful for diagnosing which leg of a basket carried the run's P&L."
        contentClassName="p-0"
      >
        {trips.length === 0 ? (
          <p className="text-text-2 py-8 text-center text-sm">
            No closed trades yet: open positions will appear here once they exit.
          </p>
        ) : phone ? (
          <ul>
            {trips.map((trip) => (
              <LegTripPhoneRow
                key={tripKeys.get(trip)}
                trip={trip}
                mode={runModeById.get(trip.run_id)}
              />
            ))}
          </ul>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Run</TableHead>
                <TableHead>Mode</TableHead>
                <TableHead>Symbol</TableHead>
                <TableHead>Side</TableHead>
                <TableHead className="text-right">Qty</TableHead>
                <TableHead>Entry time</TableHead>
                <TableHead className="text-right">Entry</TableHead>
                <TableHead>Exit time</TableHead>
                <TableHead className="text-right">Exit</TableHead>
                <TableHead>Exit kind</TableHead>
                <TableHead className="text-right">P&amp;L</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {trips.map((trip) => (
                <TableRow key={tripKeys.get(trip)}>
                  <TableCell className="font-mono text-xs">#{trip.run_id}</TableCell>
                  <TableCell>
                    <ModeBadge mode={runModeById.get(trip.run_id)} />
                  </TableCell>
                  <TableCell className="font-mono text-xs">
                    {trip.symbol}
                    <span className="text-text-3 ml-1">{trip.exchange}</span>
                  </TableCell>
                  <TableCell>
                    <Badge variant={trip.side === 'long' ? 'buy' : 'sell'}>{trip.side}</Badge>
                  </TableCell>
                  <TableCell className="text-right font-mono text-xs">{trip.qty}</TableCell>
                  <TableCell className="text-text-2 font-mono text-xs whitespace-nowrap">
                    {formatIst(trip.entry_time)}
                  </TableCell>
                  <TableCell className="text-right font-mono text-xs">
                    {trip.entry_price.toFixed(2)}
                  </TableCell>
                  <TableCell className="text-text-2 font-mono text-xs whitespace-nowrap">
                    {formatIst(trip.exit_time)}
                  </TableCell>
                  <TableCell className="text-right font-mono text-xs">
                    {trip.exit_price.toFixed(2)}
                  </TableCell>
                  <TableCell>
                    <Badge variant="outline" className="font-mono">
                      {trip.exit_kind}
                    </Badge>
                  </TableCell>
                  <TableCell
                    className={cn('text-right font-mono font-semibold', pnlToneClass(trip.pnl))}
                  >
                    {formatPnl(trip.pnl)}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </StratPanel>

      {runs.length > 0 && (
        <StratPanel
          title="Run history"
          meta="Every Start spawns a run row; each row aggregates the leg trades above into a single finalised P&L."
          contentClassName="p-0"
        >
          {phone ? (
            <ul>
              {runs.map((run) => (
                <RunPhoneRow key={run.id} run={run} />
              ))}
            </ul>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Run #</TableHead>
                  <TableHead>Mode</TableHead>
                  <TableHead>Started</TableHead>
                  <TableHead>Stopped</TableHead>
                  <TableHead>Reason</TableHead>
                  <TableHead>Trigger</TableHead>
                  <TableHead className="text-right">P&amp;L</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {runs.map((run) => (
                  <TableRow key={run.id}>
                    <TableCell className="font-mono text-xs">{run.id}</TableCell>
                    <TableCell>
                      <ModeBadge mode={run.mode} />
                    </TableCell>
                    <TableCell className="text-text-2 font-mono text-xs whitespace-nowrap">
                      {formatIst(run.started_at)}
                    </TableCell>
                    <TableCell className="text-text-2 font-mono text-xs whitespace-nowrap">
                      {formatIst(run.stopped_at)}
                    </TableCell>
                    <TableCell>
                      {run.stop_reason ? (
                        <Badge variant="outline" className="font-mono">
                          {run.stop_reason}
                        </Badge>
                      ) : (
                        '--'
                      )}
                    </TableCell>
                    <TableCell className="text-xs">{run.trigger_source}</TableCell>
                    <TableCell
                      className={cn('text-right font-mono', pnlToneClass(run.pnl_realized))}
                    >
                      {run.pnl_realized.toFixed(2)}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </StratPanel>
      )}
    </div>
  )
}
