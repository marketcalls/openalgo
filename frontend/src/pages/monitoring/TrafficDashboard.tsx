import { Activity, ArrowLeft, Download, Filter, RefreshCw } from 'lucide-react'
import { type ReactNode, useEffect, useState } from 'react'
import { Link } from 'react-router'
import { webClient } from '@/api/client'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardAction,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { BELOW_LG_QUERY } from '@/lib/breakpoints'
import { cn } from '@/lib/utils'
import { showToast } from '@/utils/toast'

interface TrafficLog {
  timestamp: string
  client_ip: string
  method: string
  path: string
  status_code: number
  duration_ms: number
  host: string
  error: string | null
}

interface TrafficStats {
  overall: {
    total_requests: number
    error_requests: number
    avg_duration: number
  }
  api: {
    total_requests: number
    error_requests: number
    avg_duration: number
  }
  endpoints: Record<
    string,
    {
      total: number
      errors: number
      avg_duration: number
    }
  >
}

// A panel hairline, dashed in Analyzer.
const RULE = '[--tw-border-style:var(--rule-style)]'
// Below 1024 the tables become list rows. The test setup's matchMedia answers
// false, so tests keep reading the tables.
const LIST_QUERY = BELOW_LG_QUERY
// Density 28 with a 12 inset.
const HEAD = 'h-7 first:pl-3 last:pr-3'
const CELL = 'h-7 py-0 text-xs leading-4 first:pl-3 last:pr-3'
const MICRO =
  'text-xs leading-4 font-medium tracking-[0.06em] text-text-3 uppercase font-stretch-[90%]'

const Missing = () => <span className="text-text-3">--</span>

function PageBand({
  heading,
  description,
  back,
  actions,
}: {
  heading: string
  description: string
  back?: { to: string; label: string }
  actions?: ReactNode
}) {
  return (
    <div
      className={cn(
        'flex flex-col gap-3 border-b border-line bg-surface px-3 py-3 md:min-h-12 md:flex-row md:items-center md:gap-4 md:py-2 xl:px-4',
        RULE
      )}
    >
      <h1 className="sr-only">{heading}</h1>
      <div className="flex min-w-0 flex-1 items-center gap-2">
        {back && (
          <Button asChild variant="ghost" size="icon-sm" className="-ml-1 max-md:size-11">
            <Link to={back.to} aria-label={back.label}>
              <ArrowLeft />
            </Link>
          </Button>
        )}
        <p className="min-w-0 text-sm leading-5 text-text-2 md:truncate">{description}</p>
      </div>
      {actions && (
        <div className="grid auto-cols-fr grid-flow-col gap-2 md:flex md:shrink-0 md:items-center">
          {actions}
        </div>
      )}
    </div>
  )
}

function StatCell({ label, value, tone }: { label: string; value: ReactNode; tone?: string }) {
  return (
    <div
      className={cn(
        'flex min-w-0 flex-col gap-1 border-r border-b border-line px-3 py-3 xl:px-4',
        RULE
      )}
    >
      <span className={cn('truncate', MICRO)}>{label}</span>
      <span className={cn('font-mono text-lg leading-6 font-medium text-foreground', tone)}>
        {value}
      </span>
    </div>
  )
}

function StatusTag({ code }: { code: number }) {
  return (
    <Badge variant={code >= 400 ? 'loss' : 'secondary'} className="font-mono">
      {code}
    </Badge>
  )
}

/** The share of an endpoint's calls that did not fail, toned as the source bands it. */
function successRate(data: { total: number; errors: number }) {
  if (data.total === 0) return { text: 'N/A', variant: 'outline' as const }
  const share = (data.total - data.errors) / data.total
  return {
    text: (share * 100).toFixed(1),
    variant:
      share >= 0.95
        ? ('secondary' as const)
        : share >= 0.8
          ? ('outline' as const)
          : ('loss' as const),
  }
}

export default function TrafficDashboard() {
  const [isLoading, setIsLoading] = useState(true)
  const [logs, setLogs] = useState<TrafficLog[]>([])
  const [stats, setStats] = useState<TrafficStats | null>(null)
  const [activeTab, setActiveTab] = useState<'all' | 'api'>('all')
  const [filter, setFilter] = useState<'all' | 'error' | 'success'>('all')
  const [isRefreshing, setIsRefreshing] = useState(false)
  const listRows = useMediaQuery(LIST_QUERY)

  // biome-ignore lint/correctness/useExhaustiveDependencies: mount-only initial fetch + fixed 30s auto-refresh interval; fetchData is recreated each render and adding it would tear down/recreate the interval on every render
  useEffect(() => {
    fetchData()
    // Auto-refresh every 30 seconds
    const interval = setInterval(fetchData, 30000)
    return () => clearInterval(interval)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const fetchData = async () => {
    try {
      const [logsResponse, statsResponse] = await Promise.all([
        webClient.get<TrafficLog[]>('/traffic/api/logs'),
        webClient.get<TrafficStats>('/traffic/api/stats'),
      ])

      setLogs(Array.isArray(logsResponse.data) ? logsResponse.data : [])
      setStats(statsResponse.data)
    } catch (_error) {
      showToast.error('Failed to load traffic data', 'monitoring')
    } finally {
      setIsLoading(false)
    }
  }

  const handleRefresh = async () => {
    setIsRefreshing(true)
    try {
      await fetchData()
    } finally {
      setIsRefreshing(false)
    }
    showToast.success('Data refreshed', 'monitoring')
  }

  const handleExport = () => {
    // Open export URL in new tab
    window.open('/traffic/export', '_blank')
  }

  const filteredLogs = logs.filter((log) => {
    // Filter by tab
    if (activeTab === 'api' && !log.path.startsWith('/api/v1/')) {
      return false
    }
    // Filter by status
    if (filter === 'error') {
      return log.status_code >= 400
    } else if (filter === 'success') {
      return log.status_code < 400
    }
    return true
  })

  const currentStats = activeTab === 'api' ? stats?.api : stats?.overall
  const hasEndpoints = !!stats?.endpoints && Object.keys(stats.endpoints).length > 0
  const endpointRows = hasEndpoints
    ? Object.entries(stats.endpoints)
        .filter(([, data]) => data.total > 0)
        .sort((a, b) => b[1].total - a[1].total)
    : []

  const statValue = (render: () => ReactNode) =>
    isLoading ? <Skeleton className="my-1 h-4 w-20" /> : render()

  const endpointPanel = hasEndpoints && (
    <EndpointStatistics endpointRows={endpointRows} listRows={listRows} />
  )

  return (
    <div data-page-flush className="flex min-w-0 flex-col">
      <PageBand
        heading="Traffic Dashboard"
        description="Monitor HTTP traffic and API requests"
        back={{ to: '/dashboard', label: 'Back to Dashboard' }}
        actions={
          <>
            <Button
              variant="outline"
              onClick={handleRefresh}
              disabled={isLoading || isRefreshing}
              className="max-md:h-11"
            >
              <RefreshCw className={cn(isRefreshing && 'animate-spin')} />
              Refresh
            </Button>
            <Button onClick={handleExport} disabled={isLoading} className="max-md:h-11">
              <Download />
              Export to CSV
            </Button>
          </>
        }
      />

      <Tabs
        value={activeTab}
        onValueChange={(v) => setActiveTab(v as typeof activeTab)}
        className="gap-0"
      >
        {/* The scope sits above the counts it drives. */}
        <TabsList className="h-11 w-full bg-surface px-0 md:h-10 md:px-1 xl:px-2">
          <TabsTrigger value="all" disabled={isLoading} className="md:flex-none">
            All Traffic
          </TabsTrigger>
          <TabsTrigger value="api" disabled={isLoading} className="md:flex-none">
            API Traffic
          </TabsTrigger>
        </TabsList>

        <TabsContent value={activeTab} className="flex flex-col">
          <div className="overflow-hidden">
            <div className="-mr-px grid grid-cols-3">
              <StatCell
                label="Total Requests"
                value={statValue(() =>
                  currentStats?.total_requests == null ? <Missing /> : currentStats.total_requests
                )}
              />
              <StatCell
                label="Error Requests"
                tone={currentStats?.error_requests ? 'text-loss' : undefined}
                value={statValue(() =>
                  currentStats?.error_requests == null ? <Missing /> : currentStats.error_requests
                )}
              />
              <StatCell
                label="Avg Duration"
                value={statValue(() =>
                  currentStats?.avg_duration == null ? (
                    <Missing />
                  ) : (
                    `${currentStats.avg_duration.toFixed(2)}ms`
                  )
                )}
              />
            </div>
          </div>

          {/* On a narrow screen the short endpoint summary comes before the long request list. */}
          {listRows && endpointPanel}

          <Card className="gap-0 rounded-none border-x-0 border-t-0 bg-surface">
            <CardHeader className="flex min-h-10 flex-row items-center gap-3 py-1.5">
              <div className="flex min-w-0 flex-1 flex-col gap-0.5 md:flex-row md:items-baseline md:gap-3">
                <CardTitle>Traffic Logs</CardTitle>
                {!isLoading && (
                  <CardDescription className="text-xs leading-4 text-text-3">
                    {filteredLogs.length} requests
                  </CardDescription>
                )}
              </div>
              <CardAction className="flex items-center gap-2">
                <Filter aria-hidden="true" className="size-4 text-text-2 max-md:hidden" />
                <Select
                  value={filter}
                  onValueChange={(v) => setFilter(v as typeof filter)}
                  disabled={isLoading}
                >
                  <SelectTrigger size="sm" className="w-[140px] max-md:h-11 max-md:text-sm">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">All</SelectItem>
                    <SelectItem value="error">Errors Only</SelectItem>
                    <SelectItem value="success">Success Only</SelectItem>
                  </SelectContent>
                </Select>
              </CardAction>
            </CardHeader>
            <CardContent className="p-0">
              <TrafficLogsBody isLoading={isLoading} listRows={listRows} logs={filteredLogs} />
            </CardContent>
          </Card>

          {!listRows && endpointPanel}
        </TabsContent>
      </Tabs>
    </div>
  )
}

function TrafficHeader() {
  return (
    <TableHeader>
      <TableRow className="hover:bg-transparent">
        <TableHead className={cn(HEAD, 'w-44')}>Timestamp</TableHead>
        <TableHead className={cn(HEAD, 'w-18')}>Method</TableHead>
        <TableHead className={HEAD}>Path</TableHead>
        <TableHead className={cn(HEAD, 'w-16')}>Status</TableHead>
        <TableHead className={cn(HEAD, 'w-24 text-right')}>Duration</TableHead>
        <TableHead className={cn(HEAD, 'w-34')}>Client IP</TableHead>
        <TableHead className={cn(HEAD, 'w-42')}>Host</TableHead>
      </TableRow>
    </TableHeader>
  )
}

/** The request list: a table from 1024 up, rows below it. */
function TrafficLogsBody({
  isLoading,
  listRows,
  logs,
}: {
  isLoading: boolean
  listRows: boolean
  logs: TrafficLog[]
}) {
  const noLogs = (
    <div className="flex flex-col items-center gap-3 px-6 py-10 text-center">
      <Activity aria-hidden="true" className="size-6 text-text-3" />
      <p className="text-sm leading-5 font-medium">No traffic logs found</p>
    </div>
  )
  if (isLoading && listRows) {
    return (
      <div className="flex flex-col">
        {Array.from({ length: 8 }, (_, row) => (
          // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- placeholder rows with no content of their own
          <div key={row} className="flex flex-col gap-2 border-b border-grid px-3 py-3">
            <Skeleton className="h-3 w-40" />
            <Skeleton className="h-3 w-56" />
            <Skeleton className="h-3 w-32" />
          </div>
        ))}
      </div>
    )
  }
  return isLoading ? (
    <Table>
      <TrafficHeader />
      <TableBody>
        {Array.from({ length: 12 }, (_, row) => (
          // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- placeholder rows with no content of their own
          <TableRow key={row} className="hover:bg-transparent">
            {[28, 10, 48, 8, 14, 20, 24].map((width, cell) => (
              // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- placeholder cells with no content of their own
              <TableCell key={cell} className={CELL}>
                <Skeleton className="h-3" style={{ width: `${width * 4}px` }} />
              </TableCell>
            ))}
          </TableRow>
        ))}
      </TableBody>
    </Table>
  ) : listRows ? (
    logs.length === 0 ? (
      noLogs
    ) : (
      <ul className="flex flex-col">
        {logs.map((log, index) => (
          // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- the server sends these rows with no id, and a row holds no state: every cell renders from its log line
          <li
            key={index}
            className="flex flex-col gap-1.5 border-b border-grid px-3 py-2.5 last:border-b-0"
          >
            <div className="flex items-center gap-2">
              <span className="min-w-0 flex-1 truncate font-mono text-sm leading-5 font-medium">
                {log.path}
              </span>
              <StatusTag code={log.status_code} />
            </div>
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs leading-4">
              <Badge variant="secondary" className="font-mono">
                {log.method}
              </Badge>
              <span className="font-mono">{log.duration_ms.toFixed(2)}ms</span>
              <span className="font-mono text-text-3">{log.timestamp}</span>
            </div>
            <div className="flex flex-wrap gap-x-3 gap-y-1 text-xs leading-4">
              <span>
                <span className="text-text-3">Client IP</span>{' '}
                <span className="font-mono">{log.client_ip}</span>
              </span>
              <span className="min-w-0 truncate">
                <span className="text-text-3">Host</span>{' '}
                {log.host ? <span className="font-mono">{log.host}</span> : <Missing />}
              </span>
            </div>
          </li>
        ))}
      </ul>
    )
  ) : (
    // The panel ends at the fold and scrolls inside, so the endpoint figures are one scroll away.
    <div className="[&_thead]:sticky [&_thead]:top-0 [&_thead]:z-10 [&_[data-slot=table-container]]:max-h-[max(20rem,calc(100dvh-var(--frame-h)-13.25rem))]">
      <Table>
        <TrafficHeader />
        <TableBody>
          {logs.length === 0 ? (
            <TableRow className="hover:bg-transparent">
              <TableCell colSpan={7} className="p-0">
                {noLogs}
              </TableCell>
            </TableRow>
          ) : (
            logs.map((log, index) => (
              // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- the server sends these rows with no id, and a row holds no state: every cell renders from its log line
              <TableRow key={index}>
                <TableCell className={cn(CELL, 'font-mono')}>{log.timestamp}</TableCell>
                <TableCell className={CELL}>
                  <Badge variant="secondary" className="font-mono">
                    {log.method}
                  </Badge>
                </TableCell>
                <TableCell className={cn(CELL, 'w-full max-w-0 font-mono')}>
                  <span className="block truncate" title={log.path}>
                    {log.path}
                  </span>
                </TableCell>
                <TableCell className={CELL}>
                  <StatusTag code={log.status_code} />
                </TableCell>
                <TableCell className={cn(CELL, 'text-right font-mono')}>
                  {log.duration_ms.toFixed(2)}ms
                </TableCell>
                <TableCell className={cn(CELL, 'font-mono')}>{log.client_ip}</TableCell>
                <TableCell className={cn(CELL, 'max-w-[168px] font-mono text-text-2')}>
                  {log.host ? (
                    <span className="block truncate" title={log.host}>
                      {log.host}
                    </span>
                  ) : (
                    <Missing />
                  )}
                </TableCell>
              </TableRow>
            ))
          )}
        </TableBody>
      </Table>
    </div>
  )
}

/** Each /api/v1 endpoint with its count, errors, average and success rate. */
function EndpointStatistics({
  endpointRows,
  listRows,
}: {
  endpointRows: [string, TrafficStats['endpoints'][string]][]
  listRows: boolean
}) {
  return (
    <Card className="gap-0 rounded-none border-x-0 border-t-0 bg-surface">
      <CardHeader className="flex min-h-10 flex-col gap-0.5 py-2.5 md:flex-row md:items-baseline md:gap-3">
        <CardTitle>API Endpoint Statistics</CardTitle>
        <CardDescription className="text-xs leading-4 text-text-3">
          Performance breakdown by endpoint
        </CardDescription>
      </CardHeader>
      <CardContent className="p-0">
        {listRows ? (
          <ul className="flex flex-col">
            {endpointRows.map(([endpoint, data]) => {
              const rate = successRate(data)
              return (
                <li
                  key={endpoint}
                  className="flex flex-col gap-1 border-b border-grid px-3 py-2.5 last:border-b-0"
                >
                  <div className="flex items-center gap-2">
                    <span className="min-w-0 flex-1 truncate font-mono text-sm leading-5">
                      /api/v1/{endpoint}
                    </span>
                    <Badge variant={rate.variant} className="font-mono">
                      {rate.text}%
                    </Badge>
                  </div>
                  <div className="flex flex-wrap gap-x-3 gap-y-1 text-xs leading-4">
                    <span>
                      <span className="text-text-3">Total Requests</span>{' '}
                      <span className="font-mono">{data.total}</span>
                    </span>
                    <span>
                      <span className="text-text-3">Errors</span>{' '}
                      <span
                        className={cn('font-mono', data.errors > 0 ? 'text-loss' : 'text-text-3')}
                      >
                        {data.errors}
                      </span>
                    </span>
                    <span>
                      <span className="text-text-3">Avg Duration</span>{' '}
                      <span className="font-mono">{data.avg_duration.toFixed(2)}ms</span>
                    </span>
                  </div>
                </li>
              )
            })}
          </ul>
        ) : (
          <Table>
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead className={HEAD}>Endpoint</TableHead>
                <TableHead className={cn(HEAD, 'w-32 text-right')}>Total Requests</TableHead>
                <TableHead className={cn(HEAD, 'w-24 text-right')}>Errors</TableHead>
                <TableHead className={cn(HEAD, 'w-32 text-right')}>Avg Duration</TableHead>
                <TableHead className={cn(HEAD, 'w-32 text-right')}>Success Rate</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {endpointRows.map(([endpoint, data]) => {
                const rate = successRate(data)
                return (
                  <TableRow key={endpoint}>
                    <TableCell className={cn(CELL, 'font-mono')}>/api/v1/{endpoint}</TableCell>
                    <TableCell className={cn(CELL, 'text-right font-mono')}>{data.total}</TableCell>
                    <TableCell className={cn(CELL, 'text-right')}>
                      {data.errors > 0 ? (
                        <Badge variant="loss" className="font-mono">
                          {data.errors}
                        </Badge>
                      ) : (
                        <span className="font-mono text-text-3">0</span>
                      )}
                    </TableCell>
                    <TableCell className={cn(CELL, 'text-right font-mono')}>
                      {data.avg_duration.toFixed(2)}ms
                    </TableCell>
                    <TableCell className={cn(CELL, 'text-right')}>
                      <Badge variant={rate.variant} className="font-mono">
                        {rate.text}%
                      </Badge>
                    </TableCell>
                  </TableRow>
                )
              })}
            </TableBody>
          </Table>
        )}
      </CardContent>
    </Card>
  )
}
