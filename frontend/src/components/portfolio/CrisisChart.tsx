/**
 * Crisis periods: when each one ran, how long it lasted, and what it cost.
 *
 * Three things have to be legible at once — *when*, *how long*, and *how bad* —
 * and a bar chart alone only carries the third. So each row pairs a timeline
 * band, positioned and sized by the actual dates, with the return bars beside
 * it. A one-week shock and a nine-month grind are different experiences even at
 * identical drawdown, and the timeline is what shows that.
 *
 * Both bars are labelled. Labelling only the portfolio made a row read as
 * "-7.5%" when the story was the gap to a benchmark that fell twice as far.
 */
import { formatDate } from '@/lib/trading/format'
import { cn } from '@/lib/utils'
import { MICRO, RULE } from './toolClasses'

interface CrisisPeriod {
  key: string
  label: string
  note?: string
  start: string
  end: string
  scope?: 'india' | 'global'
  days?: number
  sessions?: number
  portfolio: number | null
  benchmark: number | null
  excess: number | null
  partial?: boolean
}

interface Props {
  periods: CrisisPeriod[]
}

// Scope is a category, not a result, so it stays neutral: solid for domestic
// events, hatched for global shocks.
const DOMESTIC = 'bg-text-2'
const GLOBAL =
  'bg-[repeating-linear-gradient(135deg,var(--text-3)_0_2px,transparent_2px_4px)] ring-1 ring-text-3 ring-inset'

const humanSpan = (days?: number) => {
  if (!days || days < 1) return '1 day'
  if (days < 21) return `${days} days`
  if (days < 60) return `${Math.round(days / 7)} weeks`
  if (days < 400) return `${Math.round(days / 30)} months`
  return `${(days / 365).toFixed(1)} years`
}

export function CrisisChart({ periods }: Props) {
  const rows = periods.filter((p) => p.portfolio !== null)
  if (rows.length === 0) return null

  // Chronological, so the column reads as a history rather than a ranking.
  const ordered = [...rows].sort((a, b) => a.start.localeCompare(b.start))

  const values = ordered.flatMap((p) =>
    [p.portfolio, p.benchmark].filter((v): v is number => v !== null)
  )
  const extent = Math.max(...values.map(Math.abs), 0.05)
  const half = 50
  const span = (v: number) => Math.abs(v / extent) * half

  // The timeline runs across the whole reported history, so each band's
  // position and width are comparable between rows.
  const first = new Date(`${ordered[0].start}T00:00:00Z`).getTime()
  const last = Math.max(...ordered.map((p) => new Date(`${p.end}T00:00:00Z`).getTime()))
  const total = Math.max(last - first, 1)
  const at = (iso: string) => ((new Date(`${iso}T00:00:00Z`).getTime() - first) / total) * 100

  return (
    <div className="space-y-3">
      <div
        className={cn(
          MICRO,
          'grid grid-cols-[15rem_10rem_1fr] gap-3 border-b border-line pb-1.5 max-lg:hidden',
          RULE
        )}
      >
        <span>Period</span>
        <span>When it ran</span>
        <span>Return over the window</span>
      </div>

      {ordered.map((p) => {
        const port = p.portfolio ?? 0
        const bench = p.benchmark
        return (
          <div
            key={p.key}
            className="grid grid-cols-1 items-center gap-x-3 gap-y-1 lg:grid-cols-[15rem_10rem_1fr]"
          >
            {/* What, and how long */}
            <div className="min-w-0">
              <div
                className="text-foreground text-sm leading-5 [overflow-wrap:anywhere]"
                title={p.note || p.label}
              >
                {p.label}
                {p.partial && (
                  <span
                    className="text-warning ml-1 text-xs"
                    title="the backtest covers only part of this window"
                  >
                    partial
                  </span>
                )}
              </div>
              <div className="text-text-3 text-xs leading-4">
                {formatDate(p.start)} → {formatDate(p.end)} · {humanSpan(p.days)}
                {p.sessions ? ` · ${p.sessions} sessions` : ''}
              </div>
            </div>

            {/* When, on a shared timeline */}
            <div className="relative h-6">
              <div className="bg-line absolute inset-x-0 top-1/2 h-px -translate-y-1/2" />
              <div
                className={cn(
                  'absolute top-1/2 h-2.5 -translate-y-1/2 rounded-[2px]',
                  p.scope === 'india' ? DOMESTIC : GLOBAL
                )}
                style={{
                  left: `${at(p.start)}%`,
                  // A single-day event would otherwise be invisible.
                  width: `${Math.max(at(p.end) - at(p.start), 1.5)}%`,
                }}
                title={`${p.scope === 'india' ? 'Domestic' : 'Global'} · ${humanSpan(p.days)}`}
              />
            </div>

            {/* How bad. A phone's track is too narrow to hold the figures beside a long
                bar, so there they take their own line under it. */}
            <div className="relative h-8 max-lg:h-auto max-lg:pt-8">
              <div className="bg-line-strong absolute top-0 left-1/2 h-8 w-px" />

              {bench !== null && (
                <div
                  className="border-text-2 absolute top-1 h-6 rounded-[2px] border border-dashed"
                  style={{
                    left: `${bench >= 0 ? half : half - span(bench)}%`,
                    width: `${span(bench)}%`,
                  }}
                  title={`Benchmark ${(bench * 100).toFixed(2)}%`}
                />
              )}

              <div
                className={cn(
                  'absolute top-2.5 h-3 rounded-[2px]',
                  port >= 0 ? 'bg-profit' : 'bg-loss'
                )}
                style={{
                  left: `${port >= 0 ? half : half - span(port)}%`,
                  width: `${span(port)}%`,
                }}
                title={`Portfolio ${(port * 100).toFixed(2)}%`}
              />

              <span
                className={cn(
                  'absolute top-1.5 font-mono text-xs whitespace-nowrap tabular-nums max-lg:static max-lg:block',
                  port >= 0 ? 'text-profit' : 'text-loss'
                )}
                style={
                  port >= 0
                    ? { left: `calc(${half + span(port)}% + 6px)` }
                    : { right: `calc(${half + span(port)}% + 6px)` }
                }
              >
                {port >= 0 ? '+' : ''}
                {(port * 100).toFixed(1)}%
                {bench !== null && (
                  <span className="text-text-2 ml-1.5">
                    vs {bench >= 0 ? '+' : ''}
                    {(bench * 100).toFixed(1)}%
                  </span>
                )}
              </span>
            </div>
          </div>
        )
      })}

      <div
        className={cn(
          'text-text-2 flex flex-wrap justify-end gap-x-4 gap-y-1 border-t border-line pt-2 text-xs leading-4',
          RULE
        )}
      >
        <span className="flex items-center gap-1.5">
          <span aria-hidden="true" className={cn('inline-block h-2 w-4 rounded-[2px]', GLOBAL)} />{' '}
          Global
        </span>
        <span className="flex items-center gap-1.5">
          <span aria-hidden="true" className={cn('inline-block h-2 w-4 rounded-[2px]', DOMESTIC)} />{' '}
          Domestic
        </span>
        <span className="flex items-center gap-1.5">
          {/* The portfolio bar takes the colour of its sign, so its key shows both. */}
          <span aria-hidden="true" className="inline-flex h-2 w-4 overflow-hidden rounded-[2px]">
            <span className="bg-profit h-full w-1/2" />
            <span className="bg-loss h-full w-1/2" />
          </span>{' '}
          Portfolio
        </span>
        <span className="flex items-center gap-1.5">
          <span
            aria-hidden="true"
            className="border-text-2 inline-block h-2 w-4 rounded-[2px] border border-dashed"
          />
          Benchmark
        </span>
      </div>
    </div>
  )
}
