import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query'
import { CircleAlert, Download, Info, RefreshCw, XCircle } from 'lucide-react'
import { type ReactNode, useCallback, useState } from 'react'
import {
  DEFAULT_LATENCY_GROUP,
  type LatencyGroup,
  type LatencyLog,
  type LatencyStats,
  latencyApi,
  latencyKeys,
} from '@/api/latency'
import { HEAD, LIST_ROWS, Missing, MONITOR_CELL, PageBand } from '@/components/log-pages/parts'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Progress } from '@/components/ui/progress'
import { Skeleton } from '@/components/ui/skeleton'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { MICRO, RULE } from '@/lib/classes'
import { cn } from '@/lib/utils'
import { showToast } from '@/utils/toast'

/** How often the figures and the records are read again. */
const REFRESH_MS = 30000

// The flush panel every block of the page sits in.
const PANEL = 'gap-0 rounded-none border-x-0 border-t-0 bg-surface'
const PANEL_HEADER = 'flex min-h-10 flex-col gap-0.5 py-2.5 lg:flex-row lg:items-baseline lg:gap-3'
const PANEL_META = 'min-w-0 text-xs leading-4 text-text-3 lg:truncate'

interface SpeedRating {
  label: string
  /** The rating's text colour. */
  text: string
  tag: 'profit' | 'info' | 'warning' | 'loss' | 'outline'
  /** The fill of a share bar. */
  bar: string
  progress: 'profit' | 'warning' | 'loss' | 'accent'
  /** Progress has no info tone, so Good recolours the accent fill. */
  progressClass?: string
}

/**
 * The Excellent to Slow scale. It was drawn up for an order confirmation, so
 * only a rated group is shown against it: a history download that takes a
 * second is not a slow order.
 */
function speedRating(latency: number): SpeedRating {
  if (latency < 150)
    return {
      label: 'Excellent',
      text: 'text-profit',
      tag: 'profit',
      bar: 'bg-profit',
      progress: 'profit',
    }
  if (latency < 250)
    return {
      label: 'Good',
      text: 'text-info',
      tag: 'info',
      bar: 'bg-info',
      progress: 'accent',
      progressClass: '[&>[data-slot=progress-indicator]]:bg-info',
    }
  if (latency < 400)
    return {
      label: 'Acceptable',
      text: 'text-warning',
      tag: 'warning',
      bar: 'bg-warning',
      progress: 'warning',
    }
  return { label: 'Slow', text: 'text-loss', tag: 'loss', bar: 'bg-loss', progress: 'loss' }
}

const UNRATED: SpeedRating = {
  label: '',
  text: 'text-foreground',
  tag: 'outline',
  bar: 'bg-text-2',
  progress: 'accent',
}

/** The Fast Orders tone: on target from 95, needs attention from 85. */
function fastTone(share: number): { text: string; stroke: string } {
  if (share >= 95) return { text: 'text-profit', stroke: 'stroke-profit' }
  if (share >= 85) return { text: 'text-warning', stroke: 'stroke-warning' }
  return { text: 'text-loss', stroke: 'stroke-loss' }
}

const ms = (value: number | null | undefined) => `${(value || 0).toFixed(2)}ms`

/** A wait that was never measured is a dash, not a zero. */
function Wait({ value }: { value: number | null | undefined }) {
  return value === null || value === undefined ? <Missing /> : <>{ms(value)}</>
}
const count = (value: number | null | undefined) => (value || 0).toLocaleString('en-IN')

function formatTimestamp(timestamp: string) {
  try {
    return new Date(timestamp).toLocaleString('en-IN', {
      timeZone: 'Asia/Kolkata',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hour12: true,
    })
  } catch {
    return timestamp
  }
}

/**
 * One figure of the strip. Label, value and caption stay siblings. The
 * family's StatCell has no caption and no aside, and cuts a long label short,
 * so this strip keeps its own: its figures sit in a column beside the aside
 * (the Fast Orders ring), and a label wraps rather than lose words.
 */
function StatCell({
  label,
  value,
  caption,
  tone,
  aside,
}: {
  label: ReactNode
  value: ReactNode
  caption?: ReactNode
  tone?: string
  aside?: ReactNode
}) {
  // Top aligned, so a cell with no caption keeps its label level with its neighbours'.
  const figures = (
    <div className="flex min-w-0 flex-1 flex-col gap-1 self-start">
      <span className={MICRO}>{label}</span>
      <span className={cn('font-mono text-lg leading-6 font-medium text-foreground', tone)}>
        {value}
      </span>
      {caption && <span className="text-xs leading-4 text-text-3">{caption}</span>}
    </div>
  )
  return (
    <div
      className={cn(
        'flex min-w-0 items-center gap-3 border-r border-b border-line px-3 py-3 xl:px-4',
        RULE
      )}
    >
      {figures}
      {aside}
    </div>
  )
}

/** The share of orders under 150ms as a ring, with the rounded percent inside. */
function RingMeter({ value, stroke }: { value: number; stroke: string }) {
  const radius = 20
  const circumference = 2 * Math.PI * radius
  const share = Math.min(Math.max(value, 0), 100)
  return (
    <div
      role="progressbar"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={value}
      className="relative size-12 shrink-0 max-md:size-10"
    >
      <svg viewBox="0 0 48 48" aria-hidden="true" className="size-full -rotate-90">
        <circle cx="24" cy="24" r={radius} fill="none" strokeWidth="4" className="stroke-raised" />
        <circle
          cx="24"
          cy="24"
          r={radius}
          fill="none"
          strokeWidth="4"
          strokeDasharray={circumference}
          strokeDashoffset={circumference * (1 - share / 100)}
          className={stroke}
        />
      </svg>
      <span className="absolute inset-0 flex items-center justify-center font-mono text-xs leading-none font-medium">
        {Math.round(value)}%
      </span>
    </div>
  )
}

/** The four speed bands as a share of the group's calls. */
function SpeedBand({
  label,
  value,
  total,
  bar,
}: {
  label: string
  value: number
  total: number
  bar: string
}) {
  const share = total ? (value / total) * 100 : 0
  return (
    <div
      className={cn('flex min-w-0 flex-col gap-2 border-r border-b border-line px-3 py-3', RULE)}
    >
      <div className="flex items-baseline justify-between gap-2">
        <span className="min-w-0 truncate text-xs leading-4">{label}</span>
        <span className="font-mono text-sm leading-5 font-medium">{count(value)}</span>
      </div>
      <div className="h-1 overflow-hidden rounded-full bg-raised">
        <div className={cn('h-full rounded-full', bar)} style={{ width: `${share}%` }} />
      </div>
      <p className="font-mono text-xs leading-4 text-text-2">{share.toFixed(1)}%</p>
    </div>
  )
}

/** An average as a tag, toned on the scale only for a rated group. */
function AverageTag({ value, rated }: { value: number; rated: boolean }) {
  return (
    <Badge variant={rated ? speedRating(value).tag : UNRATED.tag} className="font-mono">
      {ms(value)}
    </Badge>
  )
}

/** A label and its figure inside a list row. */
function Pair({ label, children }: { label: string; children: ReactNode }) {
  return (
    <span className="whitespace-nowrap">
      <span className="text-text-3">{label}</span>{' '}
      <span className="font-mono text-foreground">{children}</span>
    </span>
  )
}

/** The endpoint groups, each with how many calls it holds. */
function GroupSelector({
  groups,
  selected,
  onSelect,
}: {
  groups: LatencyGroup[]
  selected: string
  onSelect: (key: string) => void
}) {
  // The band scrolls with its scrollbar hidden, so a fade at the right edge says
  // more groups lie past it. It goes once the last group is in view. The tabs are
  // watched too, because a count that grows widens the row without resizing the band.
  const [moreToRight, setMoreToRight] = useState(false)
  const watchOverflow = useCallback((band: HTMLDivElement | null) => {
    if (!band) return
    const measure = () => setMoreToRight(band.scrollLeft + band.clientWidth < band.scrollWidth - 1)
    measure()
    band.addEventListener('scroll', measure, { passive: true })
    const resize = new ResizeObserver(measure)
    resize.observe(band)
    for (const tab of band.children) resize.observe(tab)
    return () => {
      band.removeEventListener('scroll', measure)
      resize.disconnect()
    }
  }, [])

  // A server from before groups sends none. The figures still show.
  if (groups.length === 0) return null
  return (
    <div className="relative shrink-0">
      {/* biome-ignore lint/a11y/useSemanticElements: a fieldset draws a border and legend this row does not want; role="group" names the set for a screen reader */}
      <div
        ref={watchOverflow}
        role="group"
        aria-label="Endpoint group"
        className={cn(
          'flex h-11 items-stretch overflow-x-auto border-b border-line bg-surface [scrollbar-width:none] md:h-10 md:px-1 xl:px-2',
          RULE
        )}
      >
        {groups.map((item) => {
          const current = item.key === selected
          return (
            <button
              type="button"
              key={item.key}
              aria-pressed={current}
              onClick={() => onSelect(item.key)}
              className={cn(
                'relative inline-flex h-full shrink-0 items-center gap-1.5 rounded-md px-3 text-sm leading-5 font-medium whitespace-nowrap transition-colors',
                // The underline sits on the band's hairline, inside the scrolling row.
                'after:pointer-events-none after:absolute after:inset-x-0 after:bottom-0 after:h-0.5',
                current ? 'text-foreground after:bg-brand' : 'text-text-2 hover:text-foreground',
                'focus-visible:outline-2 focus-visible:-outline-offset-4 focus-visible:outline-ring'
              )}
            >
              {item.label}
              <span className="font-mono text-xs leading-4 text-text-3">{count(item.count)}</span>
            </button>
          )
        })}
      </div>
      <div
        aria-hidden="true"
        className={cn(
          // Stops above the hairline, so the band's rule runs on under it.
          'pointer-events-none absolute top-0 right-0 bottom-px w-12 bg-linear-to-l from-surface to-transparent transition-opacity',
          moreToRight ? 'opacity-100' : 'opacity-0'
        )}
      />
    </div>
  )
}

/** Placeholder bands and rows until the first figures answer. */
function LatencySkeleton() {
  return (
    <>
      <div className="overflow-hidden">
        <div className="-mr-px grid grid-cols-2 md:grid-cols-4">
          {[0, 1, 2, 3].map((cell) => (
            <div
              key={cell}
              className={cn(
                'flex flex-col gap-2 border-r border-b border-line px-3 py-3 xl:px-4',
                RULE
              )}
            >
              <Skeleton className="h-3 w-24" />
              <Skeleton className="h-4 w-16" />
              <Skeleton className="h-3 w-28" />
            </div>
          ))}
        </div>
      </div>
      <div className="flex flex-col">
        {Array.from({ length: 10 }, (_, row) => (
          // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- placeholder rows with no content of their own
          <div key={row} className="flex h-7 items-center gap-6 border-b border-grid px-3">
            <Skeleton className="h-3 w-40" />
            <Skeleton className="h-3 w-24" />
            <Skeleton className="h-3 w-20" />
            <Skeleton className="ml-auto h-3 w-16" />
            <Skeleton className="h-3 w-16" />
          </div>
        ))}
      </div>
    </>
  )
}

export default function LatencyDashboard() {
  const queryClient = useQueryClient()
  const [group, setGroup] = useState(DEFAULT_LATENCY_GROUP)
  const [selectedLog, setSelectedLog] = useState<LatencyLog | null>(null)
  const [isRefreshing, setIsRefreshing] = useState(false)
  const listRows = useMediaQuery(LIST_ROWS)

  // The last group's figures stay on screen while the next group loads, so the
  // selector does not vanish and reappear on every switch.
  const statsQuery = useQuery({
    queryKey: latencyKeys.stats(group),
    queryFn: () => latencyApi.stats(group),
    refetchInterval: REFRESH_MS,
    placeholderData: keepPreviousData,
  })
  const logsQuery = useQuery({
    queryKey: latencyKeys.logs(group),
    queryFn: () => latencyApi.logs(group),
    refetchInterval: REFRESH_MS,
    placeholderData: keepPreviousData,
  })

  const stats = statsQuery.data
  const logs = logsQuery.data ?? []

  const handleRefresh = async () => {
    setIsRefreshing(true)
    try {
      await queryClient.invalidateQueries({ queryKey: latencyKeys.all })
    } finally {
      setIsRefreshing(false)
    }
    showToast.success('Data refreshed', 'monitoring')
  }

  const handleExport = () => {
    window.open(latencyApi.exportUrl(group), '_blank', 'noopener,noreferrer')
  }

  // Before the first figures arrive the band is drawn with its actions held.
  const band = (ready: boolean) => (
    <PageBand
      heading="Latency Monitor"
      description="How long each kind of call takes, one group of endpoints at a time"
      back={{ to: '/dashboard', label: 'Back to Dashboard' }}
      actions={
        <>
          <Button
            variant="outline"
            onClick={handleRefresh}
            disabled={!ready || isRefreshing}
            className="max-md:h-11"
          >
            <RefreshCw className={cn(isRefreshing && 'animate-spin')} />
            Refresh
          </Button>
          <Button onClick={handleExport} disabled={!ready} className="max-md:h-11">
            <Download />
            Export to CSV
          </Button>
        </>
      }
    />
  )

  if (!stats) {
    return (
      <div data-page-flush className="flex min-w-0 flex-col">
        {band(false)}
        {statsQuery.isError ? (
          <div className="flex flex-col items-center gap-3 px-6 py-16 text-center">
            <CircleAlert aria-hidden="true" className="size-5 text-loss" />
            <p className="text-sm leading-5 text-foreground">
              The latency figures could not be loaded. Check that OpenAlgo is running and try again.
            </p>
            <Button
              variant="secondary"
              size="sm"
              className="max-md:h-11 max-md:px-[15px] max-md:text-sm"
              onClick={() => statsQuery.refetch()}
            >
              <RefreshCw />
              Try again
            </Button>
          </div>
        ) : (
          <LatencySkeleton />
        )}
      </div>
    )
  }

  // What is on screen. While another group loads this is still the last one.
  const rated = stats.rated
  const isSwitching = stats.group !== group || logsQuery.isPlaceholderData
  const ratedGroups = new Set(stats.groups.filter((item) => item.rated).map((item) => item.key))
  const rate = (log: LatencyLog) =>
    ratedGroups.has(log.group) ? speedRating(log.total_latency_ms || 0) : UNRATED
  const elsewhere = stats.groups.some(
    (item) => item.key !== stats.group && item.key !== 'all' && item.count > 0
  )
  const selectedRated = selectedLog ? ratedGroups.has(selectedLog.group) : false

  return (
    <div data-page-flush className="flex min-w-0 flex-col">
      {band(true)}

      {/* Which endpoints the figures below are for */}
      <GroupSelector groups={stats.groups} selected={group} onSelect={setGroup} />
      {stats.description && (
        <p
          className={cn(
            'border-b border-line bg-surface px-3 py-1.5 text-sm leading-5 text-text-2 xl:px-4',
            RULE
          )}
        >
          {stats.description}
        </p>
      )}

      <div
        className={cn('flex flex-col transition-opacity', isSwitching && 'opacity-60')}
        aria-busy={isSwitching}
      >
        <LatencyStatStrip stats={stats} />

        {stats.total_orders === 0 && (
          <div className={cn('border-b border-line px-3 py-3 xl:px-4', RULE)}>
            <div className="flex items-start gap-2 rounded-md border border-line bg-raised px-3 py-2.5 text-text-2">
              <Info aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
              <p className="text-sm leading-5 text-foreground">
                {rated ? 'No orders have been recorded yet.' : 'No calls have been recorded here.'}
                {elsewhere && ' Other calls have been: choose a group above to see them.'}
              </p>
            </div>
          </div>
        )}

        {/* The scale and the spread across it: orders only */}
        {rated && stats.total_orders > 0 && <SpeedScale stats={stats} />}

        {/* Each endpoint of the group on its own */}
        {stats.endpoints.length > 0 && <EndpointPanel stats={stats} listRows={listRows} />}

        {/* Broker Performance Comparison */}
        {Object.keys(stats.broker_stats).length > 0 && (
          <BrokerPanel stats={stats} listRows={listRows} />
        )}

        {/* The newest records of the group */}
        <RecentPanel
          stats={stats}
          logs={logs}
          listRows={listRows}
          rate={rate}
          selectedLog={selectedLog}
          setSelectedLog={setSelectedLog}
        />
      </div>

      {/* Where the time of one call went */}
      <BreakdownDialog
        selectedLog={selectedLog}
        selectedRated={selectedRated}
        rate={rate}
        setSelectedLog={setSelectedLog}
      />
    </div>
  )
}

/** How far under 400ms a broker's average sits, filled in the band's tone. */
function PerformanceBar({ avg, className }: { avg: number; className?: string }) {
  const fill = speedRating(avg).bar
  return (
    <div className={cn('h-1 overflow-hidden rounded-full bg-raised', className)}>
      <div
        className={cn('h-full rounded-full', fill)}
        style={{ width: `${Math.max(0, Math.min(100, ((400 - avg) / 400) * 100))}%` }}
      />
    </div>
  )
}

/** The four figures of the group. */
function LatencyStatStrip({ stats }: { stats: LatencyStats }) {
  const kept = stats.retention_days === null ? 'All time' : `Kept for ${stats.retention_days} days`
  // With nothing recorded the server's zeros describe no call, so the figures read as missing.
  const recorded = stats.total_orders > 0
  return (
    <div className="overflow-hidden">
      <div className="-mr-px grid grid-cols-2 md:grid-cols-4">
        <StatCell
          label={`${stats.rated ? 'Orders' : 'Calls'} Tracked`}
          value={count(stats.total_orders)}
          caption={kept}
        />
        <StatCell
          label="Success Rate"
          value={recorded ? `${stats.success_rate.toFixed(1)}%` : <Missing />}
          caption={`${count(stats.failed_orders)} failed`}
        />
        {stats.rated ? (
          <OrderTimeCells stats={stats} recorded={recorded} />
        ) : (
          <CallTimeCells stats={stats} recorded={recorded} />
        )}
      </div>
    </div>
  )
}

/** An order group's average, toned on the scale, and its share under 150ms. */
function OrderTimeCells({ stats, recorded }: { stats: LatencyStats; recorded: boolean }) {
  const fast = fastTone(stats.sla_150ms)
  if (!recorded) {
    return (
      <>
        <StatCell
          label="Average Confirmation Time"
          value={<Missing />}
          caption="End-to-end order confirmation"
        />
        <StatCell label="Fast Orders" value={<Missing />} caption="Under 150ms (Target: 95%)" />
      </>
    )
  }
  return (
    <>
      <StatCell
        label="Average Confirmation Time"
        value={ms(stats.avg_total)}
        tone={speedRating(stats.avg_total).text}
        caption="End-to-end order confirmation"
      />
      <StatCell
        label="Fast Orders"
        value={`${stats.sla_150ms.toFixed(1)}%`}
        tone={fast.text}
        caption="Under 150ms (Target: 95%)"
        aside={<RingMeter value={stats.sla_150ms} stroke={fast.stroke} />}
      />
    </>
  )
}

/** Any other group's average and median, with no scale. */
function CallTimeCells({ stats, recorded }: { stats: LatencyStats; recorded: boolean }) {
  return (
    <>
      <StatCell
        label="Average Response Time"
        value={recorded ? ms(stats.avg_total) : <Missing />}
        caption="From request to response"
      />
      <StatCell
        label="Typical Call (Median)"
        value={recorded ? ms(stats.p50_total) : <Missing />}
        caption={recorded ? `Slowest 1% took ${ms(stats.p99_total)} or more` : undefined}
      />
    </>
  )
}

/** The Excellent to Slow scale and how the group's orders spread across it. */
function SpeedScale({ stats }: { stats: LatencyStats }) {
  const distribution = stats.distribution
  const banded =
    distribution.excellent + distribution.good + distribution.acceptable + distribution.slow > 0
  return (
    <div
      className={cn(
        'grid border-b border-line',
        banded && 'lg:grid-cols-[minmax(0,3fr)_minmax(0,7fr)]',
        RULE
      )}
    >
      <Card
        className={cn(
          'gap-0 rounded-none border-0 bg-surface',
          banded && 'max-lg:border-b lg:border-r',
          RULE
        )}
      >
        <CardHeader className="gap-0.5 py-2.5">
          <CardTitle>Performance Levels</CardTitle>
          <CardDescription className="text-xs leading-4">
            Total end-to-end time from order submission to confirmation
          </CardDescription>
        </CardHeader>
        <CardContent className="px-0 py-0 lg:px-(--card-pad) lg:py-1.5">
          <ul className="grid grid-cols-2 lg:grid-cols-1">
            {[
              { band: speedRating(0), range: 'Under 150ms' },
              { band: speedRating(200), range: '150-250ms' },
              { band: speedRating(300), range: '250-400ms' },
              { band: speedRating(500), range: 'Over 400ms' },
            ].map(({ band: level, range }) => (
              <li
                key={level.label}
                className={cn(
                  'flex flex-col items-start gap-1 border-line px-3 py-2 max-lg:odd:border-r max-lg:[&:nth-child(-n+2)]:border-b lg:h-7 lg:flex-row lg:items-center lg:justify-between lg:px-0 lg:py-0',
                  RULE
                )}
              >
                <Badge variant={level.tag}>{level.label}</Badge>
                <span className="font-mono text-xs leading-4 text-text-2">{range}</span>
              </li>
            ))}
          </ul>
        </CardContent>
      </Card>

      {banded && (
        <Card className="gap-0 rounded-none border-0 bg-surface">
          <CardHeader className="gap-0.5 py-2.5">
            <CardTitle>Latency Distribution</CardTitle>
            <CardDescription className="text-xs leading-4">
              Every order recorded, by how fast it was confirmed
            </CardDescription>
          </CardHeader>
          <CardContent className="overflow-hidden p-0">
            <div className="-mr-px -mb-px grid grid-cols-2 xl:grid-cols-4">
              <SpeedBand
                label="Excellent (<150ms)"
                value={distribution.excellent}
                total={stats.total_orders}
                bar="bg-profit"
              />
              <SpeedBand
                label="Good (150-250ms)"
                value={distribution.good}
                total={stats.total_orders}
                bar="bg-info"
              />
              <SpeedBand
                label="Acceptable (250-400ms)"
                value={distribution.acceptable}
                total={stats.total_orders}
                bar="bg-warning"
              />
              <SpeedBand
                label="Slow (>400ms)"
                value={distribution.slow}
                total={stats.total_orders}
                bar="bg-loss"
              />
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  )
}

/** Each endpoint of the group on its own. */
function EndpointPanel({ stats, listRows }: { stats: LatencyStats; listRows: boolean }) {
  const rated = stats.rated
  const Noun = rated ? 'Orders' : 'Calls'
  return (
    <Card className={PANEL}>
      <CardHeader className={PANEL_HEADER}>
        <CardTitle>By Endpoint</CardTitle>
        <CardDescription className={PANEL_META}>
          Each endpoint in {stats.label} on its own. The median and the slowest 1% cover the last{' '}
          {stats.percentile_window_days} days.
        </CardDescription>
      </CardHeader>
      <CardContent className="p-0">
        {listRows ? (
          <ul className="flex flex-col">
            {stats.endpoints.map((endpoint) => (
              <li
                key={endpoint.type ?? 'untagged'}
                className="flex flex-col gap-1 border-b border-grid px-3 py-2.5 last:border-b-0"
              >
                <div className="flex items-center gap-2">
                  <span className="min-w-0 flex-1 truncate text-sm leading-5 font-medium">
                    {endpoint.label}
                  </span>
                  <AverageTag value={endpoint.avg_total} rated={rated} />
                </div>
                <div className="flex flex-wrap gap-x-3 gap-y-1 text-xs leading-4">
                  <Pair label={Noun}>{count(endpoint.total_orders)}</Pair>
                  <Pair label="Failed">{count(endpoint.failed_orders)}</Pair>
                  <Pair label="Median (P50)">{ms(endpoint.p50_total)}</Pair>
                  <Pair label="Slowest 1% (P99)">{ms(endpoint.p99_total)}</Pair>
                  <Pair label="Broker">{ms(endpoint.avg_rtt)}</Pair>
                  <Pair label="Waiting for limit">
                    <Wait value={endpoint.avg_queue_wait} />
                  </Pair>
                  <Pair label="OpenAlgo">{ms(endpoint.avg_overhead)}</Pair>
                </div>
              </li>
            ))}
          </ul>
        ) : (
          <Table>
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead className={cn(HEAD, 'w-44')}>Endpoint</TableHead>
                <TableHead className={cn(HEAD, 'w-24 text-right')}>{Noun}</TableHead>
                <TableHead className={cn(HEAD, 'w-20 text-right')}>Failed</TableHead>
                <TableHead className={cn(HEAD, 'w-28 text-right')}>Average</TableHead>
                <TableHead className={cn(HEAD, 'w-28 text-right')}>Median (P50)</TableHead>
                <TableHead className={cn(HEAD, 'w-32 text-right')}>Slowest 1% (P99)</TableHead>
                <TableHead className={cn(HEAD, 'w-28 text-right')}>Broker</TableHead>
                <TableHead className={cn(HEAD, 'w-32 text-right')}>Waiting for limit</TableHead>
                <TableHead className={cn(HEAD, 'w-28 text-right')}>OpenAlgo</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {stats.endpoints.map((endpoint) => (
                <TableRow key={endpoint.type ?? 'untagged'}>
                  <TableCell className={cn(MONITOR_CELL, 'font-medium')}>
                    {endpoint.label}
                  </TableCell>
                  <TableCell className={cn(MONITOR_CELL, 'text-right font-mono')}>
                    {count(endpoint.total_orders)}
                  </TableCell>
                  <TableCell className={cn(MONITOR_CELL, 'text-right font-mono')}>
                    {count(endpoint.failed_orders)}
                  </TableCell>
                  <TableCell className={cn(MONITOR_CELL, 'text-right')}>
                    <AverageTag value={endpoint.avg_total} rated={rated} />
                  </TableCell>
                  <TableCell className={cn(MONITOR_CELL, 'text-right font-mono')}>
                    {ms(endpoint.p50_total)}
                  </TableCell>
                  <TableCell className={cn(MONITOR_CELL, 'text-right font-mono')}>
                    {ms(endpoint.p99_total)}
                  </TableCell>
                  <TableCell className={cn(MONITOR_CELL, 'text-right font-mono')}>
                    {ms(endpoint.avg_rtt)}
                  </TableCell>
                  <TableCell className={cn(MONITOR_CELL, 'text-right font-mono')}>
                    <Wait value={endpoint.avg_queue_wait} />
                  </TableCell>
                  <TableCell className={cn(MONITOR_CELL, 'text-right font-mono')}>
                    {ms(endpoint.avg_overhead)}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </CardContent>
    </Card>
  )
}

/** The group's figures by broker. */
function BrokerPanel({ stats, listRows }: { stats: LatencyStats; listRows: boolean }) {
  const rated = stats.rated
  const Noun = rated ? 'Orders' : 'Calls'
  const brokers = Object.entries(stats.broker_stats)
  return (
    <Card className={PANEL}>
      <CardHeader className={PANEL_HEADER}>
        <CardTitle>Broker Performance Comparison</CardTitle>
        <CardDescription className={PANEL_META}>{stats.label} by broker</CardDescription>
      </CardHeader>
      <CardContent className="p-0">
        {listRows ? (
          <ul className="flex flex-col">
            {brokers.map(([broker, data]) => (
              <li
                key={broker}
                className="flex flex-col gap-1 border-b border-grid px-3 py-2.5 last:border-b-0"
              >
                <div className="flex items-center gap-2">
                  <span className="min-w-0 flex-1 truncate text-sm leading-5 font-medium">
                    {broker}
                  </span>
                  <AverageTag value={data.avg_total} rated={rated} />
                </div>
                <div className="flex flex-wrap gap-x-3 gap-y-1 text-xs leading-4">
                  <Pair label="Median (P50)">{ms(data.p50_total)}</Pair>
                  <Pair label="Slowest 1% (P99)">{ms(data.p99_total)}</Pair>
                  {rated && <Pair label="Fast Orders %">{data.sla_150ms.toFixed(1)}%</Pair>}
                  <Pair label={`Total ${Noun}`}>{count(data.total_orders)}</Pair>
                </div>
                {rated && (
                  <div className="flex items-center gap-3 text-xs leading-4">
                    <span className="text-text-3">Performance</span>
                    <PerformanceBar avg={data.avg_total} className="flex-1" />
                  </div>
                )}
              </li>
            ))}
          </ul>
        ) : (
          <Table>
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead className={cn(HEAD, 'w-40')}>Broker</TableHead>
                <TableHead className={cn(HEAD, 'w-28 text-right')}>Avg Latency</TableHead>
                <TableHead className={cn(HEAD, 'w-28 text-right')}>Median (P50)</TableHead>
                <TableHead className={cn(HEAD, 'w-32 text-right')}>Slowest 1% (P99)</TableHead>
                {rated && (
                  <TableHead className={cn(HEAD, 'w-28 text-right')}>Fast Orders %</TableHead>
                )}
                <TableHead className={cn(HEAD, 'w-28 text-right')}>Total {Noun}</TableHead>
                {rated && <TableHead className={cn(HEAD, 'w-32')}>Performance</TableHead>}
              </TableRow>
            </TableHeader>
            <TableBody>
              {brokers.map(([broker, data]) => (
                <TableRow key={broker}>
                  <TableCell className={cn(MONITOR_CELL, 'font-medium')}>{broker}</TableCell>
                  <TableCell className={cn(MONITOR_CELL, 'text-right')}>
                    <AverageTag value={data.avg_total} rated={rated} />
                  </TableCell>
                  <TableCell className={cn(MONITOR_CELL, 'text-right font-mono')}>
                    {ms(data.p50_total)}
                  </TableCell>
                  <TableCell className={cn(MONITOR_CELL, 'text-right font-mono')}>
                    {ms(data.p99_total)}
                  </TableCell>
                  {rated && (
                    <TableCell className={cn(MONITOR_CELL, 'text-right font-mono')}>
                      {data.sla_150ms.toFixed(1)}%
                    </TableCell>
                  )}
                  <TableCell className={cn(MONITOR_CELL, 'text-right font-mono')}>
                    {count(data.total_orders)}
                  </TableCell>
                  {rated && (
                    <TableCell className={MONITOR_CELL}>
                      <PerformanceBar avg={data.avg_total} className="w-24" />
                    </TableCell>
                  )}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </CardContent>
    </Card>
  )
}

/** The newest records of the group. */
function RecentPanel({
  stats,
  logs,
  listRows,
  rate,
  selectedLog,
  setSelectedLog,
}: {
  stats: LatencyStats
  logs: LatencyLog[]
  listRows: boolean
  rate: (log: LatencyLog) => SpeedRating
  selectedLog: LatencyLog | null
  setSelectedLog: (log: LatencyLog) => void
}) {
  const rated = stats.rated
  const noun = rated ? 'orders' : 'calls'
  const Noun = rated ? 'Orders' : 'Calls'
  return (
    <Card className={PANEL}>
      <CardHeader className={PANEL_HEADER}>
        <CardTitle>Recent {Noun}</CardTitle>
        <CardDescription className={PANEL_META}>
          The {count(logs.length)} most recent {noun} in {stats.label}
        </CardDescription>
      </CardHeader>
      <CardContent className="p-0">
        {listRows ? (
          logs.length === 0 ? (
            <p className="px-3 py-8 text-center text-sm leading-5 text-text-2">
              {rated ? 'No orders recorded yet' : 'No calls recorded here'}
            </p>
          ) : (
            <ul className="flex flex-col">
              {logs.map((log) => (
                <li
                  key={log.id}
                  className="flex flex-col gap-1 border-b border-grid px-3 py-2.5 last:border-b-0"
                >
                  <div className="flex items-center gap-2">
                    <span className="min-w-0 font-mono text-sm leading-5 font-medium break-all">
                      {log.symbol || 'N/A'}
                    </span>
                    <Badge variant="outline" className="min-w-0">
                      <span className="truncate">{log.endpoint}</span>
                    </Badge>
                    <Badge variant={rate(log).tag} className="ml-auto font-mono">
                      {ms(log.total_latency_ms)}
                    </Badge>
                  </div>
                  <div className="flex flex-wrap gap-x-3 gap-y-1 text-xs leading-4">
                    <span className="font-mono text-text-3">{formatTimestamp(log.timestamp)}</span>
                    <Pair label={rated ? 'Order ID' : 'Reference'}>{log.order_id}</Pair>
                  </div>
                  <div className="flex items-center gap-3 text-xs leading-4">
                    <span className="text-text-2">{log.broker || 'N/A'}</span>
                    <Badge variant={log.status === 'SUCCESS' ? 'status-done' : 'status-failed'}>
                      {log.status}
                    </Badge>
                    <Button
                      size="sm"
                      variant="ghost"
                      className="-my-2 ml-auto max-md:h-11"
                      onClick={() => setSelectedLog(log)}
                    >
                      Details
                    </Button>
                  </div>
                </li>
              ))}
            </ul>
          )
        ) : (
          <Table>
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead className={cn(HEAD, 'w-46')}>Time</TableHead>
                {/* Narrower below 1280, so Symbol keeps room. */}
                <TableHead className={cn(HEAD, 'w-34 xl:w-38')}>
                  {rated ? 'Order ID' : 'Reference'}
                </TableHead>
                <TableHead className={cn(HEAD, 'w-20 xl:w-32')}>Broker</TableHead>
                <TableHead className={cn(HEAD, '2xl:w-40')}>Symbol</TableHead>
                <TableHead className={cn(HEAD, 'w-44')}>Endpoint</TableHead>
                <TableHead className={cn(HEAD, 'w-24 text-right xl:w-28')}>Latency</TableHead>
                <TableHead className={cn(HEAD, 'w-24 xl:w-26')}>Status</TableHead>
                <TableHead className={cn(HEAD, 'w-[80px]')}></TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {logs.length === 0 ? (
                <TableRow className="hover:bg-transparent">
                  <TableCell colSpan={8} className="py-8 text-center text-text-2">
                    {rated ? 'No orders recorded yet' : 'No calls recorded here'}
                  </TableCell>
                </TableRow>
              ) : (
                logs.map((log) => (
                  <TableRow
                    key={log.id}
                    data-state={selectedLog?.id === log.id ? 'selected' : undefined}
                  >
                    <TableCell className={cn(MONITOR_CELL, 'font-mono')}>
                      {formatTimestamp(log.timestamp)}
                    </TableCell>
                    <TableCell className={cn(MONITOR_CELL, 'font-mono')}>{log.order_id}</TableCell>
                    <TableCell className={MONITOR_CELL}>{log.broker || 'N/A'}</TableCell>
                    {/* A long option symbol wraps rather than hide its strike and side, so
                        the whole symbol reads on touch and by keyboard as well as by mouse. */}
                    <TableCell className={cn(MONITOR_CELL, 'py-1.5 font-mono font-medium')}>
                      <span className="block min-w-[10ch] break-all whitespace-normal">
                        {log.symbol || 'N/A'}
                      </span>
                    </TableCell>
                    <TableCell className={cn(MONITOR_CELL, 'max-w-44')}>
                      <Badge variant="outline" className="max-w-full" title={log.endpoint}>
                        <span className="truncate">{log.endpoint}</span>
                      </Badge>
                    </TableCell>
                    <TableCell className={cn(MONITOR_CELL, 'text-right')}>
                      <Badge variant={rate(log).tag} className="font-mono">
                        {ms(log.total_latency_ms)}
                      </Badge>
                    </TableCell>
                    <TableCell className={MONITOR_CELL}>
                      <Badge variant={log.status === 'SUCCESS' ? 'status-done' : 'status-failed'}>
                        {log.status}
                      </Badge>
                    </TableCell>
                    <TableCell className={MONITOR_CELL}>
                      <Button size="xs" variant="ghost" onClick={() => setSelectedLog(log)}>
                        Details
                      </Button>
                    </TableCell>
                  </TableRow>
                ))
              )}
            </TableBody>
          </Table>
        )}
      </CardContent>
    </Card>
  )
}

/** Where the time of one call went. */
function BreakdownDialog({
  selectedLog,
  selectedRated,
  rate,
  setSelectedLog,
}: {
  selectedLog: LatencyLog | null
  selectedRated: boolean
  rate: (log: LatencyLog) => SpeedRating
  setSelectedLog: (log: LatencyLog | null) => void
}) {
  return (
    <Dialog open={!!selectedLog} onOpenChange={() => setSelectedLog(null)}>
      <DialogContent
        className={cn(
          'max-h-[calc(100dvh-2rem)] overflow-y-auto sm:max-w-[640px]',
          // On a phone the breakdown rises from the bottom edge as a sheet.
          'max-md:top-auto max-md:bottom-0 max-md:max-h-[92dvh] max-md:max-w-full max-md:translate-y-0 max-md:rounded-b-none max-md:border-x-0 max-md:border-b-0'
        )}
      >
        <DialogHeader>
          <DialogTitle>
            {selectedRated ? 'Order Latency Breakdown' : 'Latency Breakdown'}
          </DialogTitle>
          <DialogDescription>
            {selectedRated
              ? `Detailed latency analysis for order ${selectedLog?.order_id}`
              : `Where the time of this ${selectedLog?.endpoint} call went`}
          </DialogDescription>
        </DialogHeader>

        {selectedLog && (
          <div className="flex flex-col gap-4">
            <div className={cn('grid grid-cols-2 rounded-md border border-line', RULE)}>
              <div className="flex min-w-0 flex-col gap-1 px-3 py-2.5">
                <p className={MICRO}>{selectedRated ? 'Order ID' : 'Endpoint'}</p>
                <p
                  className={cn(
                    'truncate text-sm leading-5 font-medium',
                    selectedRated && 'font-mono'
                  )}
                >
                  {selectedRated ? selectedLog.order_id : selectedLog.endpoint}
                </p>
              </div>
              <div
                className={cn('flex min-w-0 flex-col gap-1 border-l border-line px-3 py-2.5', RULE)}
              >
                {selectedRated ? (
                  <>
                    <p className={MICRO}>Performance</p>
                    <p className={cn('text-lg leading-6 font-semibold', rate(selectedLog).text)}>
                      {rate(selectedLog).label}
                    </p>
                  </>
                ) : (
                  <>
                    <p className={MICRO}>Result</p>
                    <p className="text-sm leading-5 font-medium">{selectedLog.status}</p>
                  </>
                )}
              </div>
            </div>

            <div className="flex flex-col gap-3">
              <h4 className="text-sm leading-5 font-semibold">Where the time went</h4>

              <div className="rounded-md bg-raised p-3">
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <span className="text-sm leading-5 font-medium">
                      {selectedRated ? 'Total Confirmation Time' : 'Total Response Time'}
                    </span>
                    <p className="text-xs leading-4 text-text-2">What you experience end-to-end</p>
                  </div>
                  <span className="font-mono text-lg leading-6 font-medium">
                    {ms(selectedLog.total_latency_ms)}
                  </span>
                </div>
                {selectedRated && (
                  <Progress
                    className={cn('mt-3', rate(selectedLog).progressClass)}
                    tone={rate(selectedLog).progress}
                    value={Math.min(100, ((selectedLog.total_latency_ms || 0) / 500) * 100)}
                  />
                )}
              </div>

              <p className="text-xs leading-4 text-text-2">This consists of:</p>

              <div className="ml-4 rounded-md bg-raised p-3">
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <span className="text-sm leading-5 font-medium">Broker API Call</span>
                    <Badge variant="outline" className="ml-2">
                      HTTP
                    </Badge>
                    <p className="mt-0.5 text-xs leading-4 text-text-2">
                      {selectedLog.broker_calls
                        ? `Network and broker time, calls to the broker: ${selectedLog.broker_calls}`
                        : 'Network latency + broker processing'}
                    </p>
                  </div>
                  <span className="font-mono text-sm leading-5 font-medium">
                    {ms(selectedLog.rtt_ms)}
                  </span>
                </div>
                {selectedRated && (
                  <div className="mt-1.5 flex flex-col gap-0.5 pl-3 text-xs leading-4 text-text-2">
                    <p>Network round-trip time</p>
                    <p>Broker risk checks & validation</p>
                    <p>Exchange order submission</p>
                  </div>
                )}
              </div>

              <div className="ml-4 rounded-md bg-raised p-3">
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <span className="text-sm leading-5 font-medium">
                      Waiting for the broker&apos;s limit
                    </span>
                    <p className="mt-0.5 text-xs leading-4 text-text-2">
                      Your broker allows only so many requests a second and a minute
                    </p>
                  </div>
                  <span className="font-mono text-sm leading-5 font-medium">
                    <Wait value={selectedLog.queue_wait_ms} />
                  </span>
                </div>
              </div>

              <div className="ml-4 rounded-md bg-raised p-3">
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <span className="text-sm leading-5 font-medium">Platform Processing</span>
                    <Badge variant="outline" className="ml-2">
                      OpenAlgo
                    </Badge>
                    <p className="mt-0.5 text-xs leading-4 text-text-2">
                      Authentication, validation & response formatting
                    </p>
                  </div>
                  <span className="font-mono text-sm leading-5 font-medium">
                    {ms(selectedLog.overhead_ms)}
                  </span>
                </div>
              </div>

              <div className="flex items-center justify-between gap-3 rounded-md border border-line-strong p-4">
                <span className="text-sm leading-5 font-semibold">Total Latency</span>
                <span className="font-mono text-2xl leading-8 font-medium">
                  {ms(selectedLog.total_latency_ms)}
                </span>
              </div>

              {selectedLog.error && (
                <div className="flex items-center gap-3 rounded-md border border-loss/40 bg-loss-soft p-3">
                  <XCircle aria-hidden="true" className="size-4 shrink-0 text-loss" />
                  <span className="text-sm leading-5">{selectedLog.error}</span>
                </div>
              )}
            </div>
          </div>
        )}
      </DialogContent>
    </Dialog>
  )
}
