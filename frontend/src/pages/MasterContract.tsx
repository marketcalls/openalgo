import { Download, Info, RefreshCw } from 'lucide-react'
import { type ReactNode, useCallback, useEffect, useRef, useState } from 'react'
import { fetchCSRFToken } from '@/api/client'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/page-loader'
import { Progress } from '@/components/ui/progress'
import { Skeleton } from '@/components/ui/skeleton'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { BELOW_XL_QUERY, PHONE_QUERY, TABLET_UP_QUERY } from '@/lib/breakpoints'
import { readJsonReply } from '@/lib/jsonReply'
import { cn } from '@/lib/utils'
import { showToast } from '@/utils/toast'

interface SmartDownload {
  should_download: boolean
  reason: string
  cutoff_time: string
  cutoff_timezone: string
}

interface ExchangeStats {
  [exchange: string]: number
}

interface MasterContractStatus {
  broker: string
  status: 'pending' | 'downloading' | 'success' | 'error' | 'unknown'
  message: string
  last_updated: string | null
  total_symbols: string
  is_ready: boolean
  last_download_time: string | null
  download_date: string | null
  exchange_stats: ExchangeStats | null
  download_duration_seconds: number | null
  smart_download?: SmartDownload
}

interface CacheHealth {
  health_score: number
  status: string
  message?: string
  cache_loaded?: boolean
  cache_valid?: boolean
  hit_rate?: string
  total_symbols?: number
  memory_usage_mb?: string
  recommendations?: string[]
  stats?: {
    total_symbols: number
    symbols_by_exchange: ExchangeStats
    cache_age_seconds: number
    hits?: number
    misses?: number
  }
}

function formatDateTime(isoString: string | null): string {
  if (!isoString) return 'Never'
  const date = new Date(isoString)
  return date.toLocaleString('en-IN', {
    dateStyle: 'medium',
    timeStyle: 'short',
    timeZone: 'Asia/Kolkata',
  })
}

function formatDuration(seconds: number | null): string {
  if (seconds === null) return 'N/A'
  if (seconds < 60) return `${seconds} seconds`
  const minutes = Math.floor(seconds / 60)
  const remainingSeconds = seconds % 60
  return `${minutes}m ${remainingSeconds}s`
}

/** A hairline that turns dashed in Analyzer. */
const RULE = '[--tw-border-style:var(--rule-style)]'

/** Below 768 is a phone; 768 to 1279 lays the panels two up. */
const TWO_UP = `${TABLET_UP_QUERY} and ${BELOW_XL_QUERY}`

/** Labels over figures. */
const MICRO =
  'text-xs leading-4 font-medium tracking-[0.06em] text-text-3 uppercase font-stretch-[90%]'

/** The download status word's tone; a word the map does not know keeps an empty ring. */
const STATUS_PILL = {
  success: 'status-done',
  downloading: 'status-working',
  error: 'status-failed',
  pending: 'status-warning',
} as const

function statusPill(status: string) {
  return STATUS_PILL[status as keyof typeof STATUS_PILL] ?? 'status-unknown'
}

/** The cache status word's tone: healthy, degraded, anything else. */
function cacheTone(status: string | undefined) {
  if (status === 'healthy') return 'profit'
  if (status === 'degraded') return 'warning'
  return 'loss'
}

/** One panel on the page's hairlines: its title with the description after it. */
function Panel({
  title,
  description,
  className,
  children,
}: {
  title: string
  description: string
  className?: string
  children: ReactNode
}) {
  return (
    <section className={cn('min-w-0 border-b border-line', RULE, className)}>
      <div
        className={cn(
          'flex min-h-10 flex-wrap items-baseline gap-x-2 border-b border-line px-3 py-2 xl:px-4',
          RULE
        )}
      >
        <h2 className="text-sm leading-5 font-semibold text-foreground">{title}</h2>
        <p className="text-xs leading-4 text-text-2">{description}</p>
      </div>
      {children}
    </section>
  )
}

/** One label and value: a row on a phone, a cell of the status strip from 768. */
function StripCell({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div
      className={cn(
        'flex min-h-11 min-w-0 items-center justify-between gap-3 border-b border-grid px-3 md:flex-col md:items-start md:justify-start md:gap-1.5 md:border-r md:border-b-0 md:border-line md:py-3 md:last:border-r-0 xl:px-4',
        RULE
      )}
    >
      <span className={MICRO}>{label}</span>
      <div className="flex min-w-0 items-center text-sm">{children}</div>
    </div>
  )
}

/** One row of a key and value list inside a panel. */
function ValueRow({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex min-h-8 items-center justify-between gap-4 border-b border-grid text-sm last:border-0 max-md:min-h-11">
      <span className="text-text-2">{label}</span>
      <span className="min-w-0 text-right [overflow-wrap:anywhere]">{children}</span>
    </div>
  )
}

export default function MasterContract() {
  const [status, setStatus] = useState<MasterContractStatus | null>(null)
  const [cacheHealth, setCacheHealth] = useState<CacheHealth | null>(null)
  const [isLoading, setIsLoading] = useState(true)
  const [isDownloading, setIsDownloading] = useState(false)
  const [isReloadingCache, setIsReloadingCache] = useState(false)
  const pollingTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const statusControllerRef = useRef<AbortController | null>(null)
  const pollingRequestedRef = useRef(false)
  const forceProbePendingRef = useRef(false)
  const refreshQueuedRef = useRef(false)
  const mountedRef = useRef(false)
  // The header buttons and the panels take a different order at each width;
  // each is mounted once in the order it is drawn, so Tab and a screen reader
  // follow the screen.
  const phone = useMediaQuery(PHONE_QUERY)
  const twoUp = useMediaQuery(TWO_UP)

  const fetchStatus = useCallback(async () => {
    if (!mountedRef.current) return
    if (statusControllerRef.current) {
      refreshQueuedRef.current = true
      return
    }
    if (pollingTimeoutRef.current) {
      clearTimeout(pollingTimeoutRef.current)
      pollingTimeoutRef.current = null
    }
    const controller = new AbortController()
    statusControllerRef.current = controller
    try {
      const response = await fetch('/api/master-contract/smart-status', {
        credentials: 'include',
        signal: controller.signal,
      })
      if (response.ok) {
        const data = await response.json()
        if (!mountedRef.current || statusControllerRef.current !== controller) return
        setStatus(data)
        if (data.status === 'downloading') {
          forceProbePendingRef.current = false
          pollingRequestedRef.current = true
        } else if (forceProbePendingRef.current) {
          // A new download may not yet appear in the immediate status response.
          forceProbePendingRef.current = false
          pollingRequestedRef.current = true
        } else {
          pollingRequestedRef.current = false
        }
      }
    } catch (_error) {
    } finally {
      if (statusControllerRef.current === controller && mountedRef.current) {
        statusControllerRef.current = null
        setIsLoading(false)
        if (refreshQueuedRef.current) {
          refreshQueuedRef.current = false
          void fetchStatus()
        } else if (pollingRequestedRef.current) {
          pollingTimeoutRef.current = setTimeout(() => {
            pollingTimeoutRef.current = null
            void fetchStatus()
          }, 2000)
        }
      }
    }
  }, [])

  const fetchCacheHealth = useCallback(async () => {
    try {
      const response = await fetch('/api/cache/health', {
        credentials: 'include',
      })
      if (response.ok) {
        const data = await response.json()
        setCacheHealth(data)
      }
    } catch (_error) {}
  }, [])

  // Each poll starts only after the previous response; leaving aborts that response.
  useEffect(() => {
    mountedRef.current = true
    fetchStatus()
    fetchCacheHealth()
    return () => {
      mountedRef.current = false
      pollingRequestedRef.current = false
      forceProbePendingRef.current = false
      refreshQueuedRef.current = false
      if (pollingTimeoutRef.current) {
        clearTimeout(pollingTimeoutRef.current)
        pollingTimeoutRef.current = null
      }
      statusControllerRef.current?.abort()
      statusControllerRef.current = null
    }
  }, [fetchStatus, fetchCacheHealth])

  const handleForceDownload = async () => {
    setIsDownloading(true)
    try {
      const csrfToken = await fetchCSRFToken()
      const response = await fetch('/api/master-contract/download', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': csrfToken,
        },
        credentials: 'include',
        body: JSON.stringify({ force: true }),
      })

      const data = await readJsonReply(response)

      if (data.status === 'success' || data.started) {
        showToast.success('Master contract download started')
        pollingRequestedRef.current = true
        forceProbePendingRef.current = true
        void fetchStatus()
      } else if (data.status === 'skipped') {
        showToast.info(data.message)
      } else {
        showToast.error(data.message || 'Failed to start download')
      }
    } catch (_error) {
      showToast.error('Failed to start download')
    } finally {
      setIsDownloading(false)
    }
  }

  const handleReloadCache = async () => {
    setIsReloadingCache(true)
    try {
      const csrfToken = await fetchCSRFToken()
      const response = await fetch('/api/cache/reload', {
        method: 'POST',
        headers: {
          'X-CSRFToken': csrfToken,
        },
        credentials: 'include',
      })

      const data = await readJsonReply(response)

      if (data.status === 'success') {
        showToast.success('Cache reloaded successfully')
        fetchCacheHealth()
      } else {
        showToast.error(data.message || 'Failed to reload cache')
      }
    } catch (_error) {
      showToast.error('Failed to reload cache')
    } finally {
      setIsReloadingCache(false)
    }
  }

  if (isLoading) {
    return (
      <div data-page-flush className="flex min-w-0 flex-col">
        <div className={cn('flex min-h-14 items-center border-b border-line px-3 xl:px-4', RULE)}>
          <Skeleton className="h-4 w-64" />
        </div>
        <div className="grid grid-cols-1 md:grid-cols-5">
          {['Status', 'Broker', 'Ready', 'Total Symbols', 'Last Updated'].map((label) => (
            <StripCell key={label} label={label}>
              <Skeleton className="h-4 w-20" />
            </StripCell>
          ))}
        </div>
        <div className={cn('border-y border-line px-3 py-3 xl:px-4', RULE)}>
          <Skeleton className="h-4 w-96 max-w-full" />
        </div>
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3">
          {[0, 1, 2].map((panel) => (
            <div
              key={panel}
              className={cn('space-y-3 border-b border-line p-3 md:not-last:border-r xl:p-4', RULE)}
            >
              {[0, 1, 2, 3].map((row) => (
                <div key={row} className="flex justify-between gap-4">
                  <Skeleton className="h-4 w-28" />
                  <Skeleton className="h-4 w-20" />
                </div>
              ))}
            </div>
          ))}
        </div>
      </div>
    )
  }

  const downloading = status?.status === 'downloading'

  const reloadCacheButton = (
    <Button
      key="reload-cache"
      variant="outline"
      onClick={handleReloadCache}
      disabled={isReloadingCache || downloading}
      className="max-md:h-11 max-md:px-[15px]"
    >
      {isReloadingCache ? <Spinner /> : <RefreshCw />}
      Reload Cache
    </Button>
  )
  const forceDownloadButton = (
    <Button
      key="force-download"
      onClick={handleForceDownload}
      disabled={isDownloading || downloading}
      className="max-md:h-11 max-md:px-[15px]"
    >
      {isDownloading || downloading ? <Spinner /> : <Download />}
      Force Download
    </Button>
  )
  const exchangeEntries = Object.entries(status?.exchange_stats ?? {}).sort(([, a], [, b]) => b - a)

  // Two columns filled top to bottom, so the list reads down each column.
  const exchangePanel = (
    <Panel
      title="Exchange Statistics"
      description="Symbol count per exchange"
      className="md:col-span-2 xl:col-span-1 xl:border-r"
    >
      {exchangeEntries.length > 0 ? (
        <div
          className="grid grid-flow-col grid-cols-2 gap-x-6 px-3 py-2 xl:px-4"
          style={{ gridTemplateRows: `repeat(${Math.ceil(exchangeEntries.length / 2)}, auto)` }}
        >
          {exchangeEntries.map(([exchange, count]) => (
            <div
              key={exchange}
              className="flex min-h-8 min-w-0 items-center justify-between gap-2 max-md:min-h-10"
            >
              <Badge variant="outline" className="font-mono">
                {exchange}
              </Badge>
              <span className="font-mono text-sm">{count.toLocaleString()}</span>
            </div>
          ))}
        </div>
      ) : (
        <p className="px-3 py-6 text-center text-sm text-text-2">
          No exchange statistics available
        </p>
      )}
    </Panel>
  )

  return (
    <div data-page-flush className="flex min-w-0 flex-col">
      {/* Header */}
      <div
        className={cn(
          'flex flex-col gap-3 border-b border-line px-3 py-3 md:min-h-14 md:flex-row md:items-center md:justify-between md:py-2 xl:px-4',
          RULE
        )}
      >
        <div className="min-w-0">
          <h1 className="sr-only">Master Contract</h1>
          <p className="text-sm leading-5 text-text-2">
            Manage master contract data and symbol cache
          </p>
        </div>
        <div className="grid grid-cols-2 gap-2 md:flex">
          {phone ? (
            <>
              {forceDownloadButton}
              {reloadCacheButton}
            </>
          ) : (
            <>
              {reloadCacheButton}
              {forceDownloadButton}
            </>
          )}
        </div>
      </div>

      {/* Smart Download Info */}
      {status?.smart_download && !status.smart_download.should_download && (
        <div className={cn('border-b border-line p-3 xl:px-4', RULE)}>
          <Alert variant="info">
            <Info />
            <AlertDescription>
              <strong className="font-medium">Smart Download:</strong>{' '}
              {status.smart_download.reason}
            </AlertDescription>
          </Alert>
        </div>
      )}

      {/* Status */}
      <Panel title="Download Status" description="Current master contract download status">
        <div className="grid grid-cols-1 md:grid-cols-5">
          <StripCell label="Status">
            <Badge variant={statusPill(status?.status || 'unknown')} className="text-sm capitalize">
              {status?.status || 'Unknown'}
            </Badge>
          </StripCell>
          <StripCell label="Broker">
            <Badge variant="outline" className="font-mono">
              {status?.broker || 'N/A'}
            </Badge>
          </StripCell>
          <StripCell label="Ready">
            <Badge variant={status?.is_ready ? 'profit' : 'secondary'}>
              {status?.is_ready ? 'Yes' : 'No'}
            </Badge>
          </StripCell>
          <StripCell label="Total Symbols">
            <span className="font-mono text-base leading-6 font-medium">
              {status?.total_symbols ? Number(status.total_symbols).toLocaleString() : 'N/A'}
            </span>
          </StripCell>
          <StripCell label="Last Updated">
            <span className="min-w-0 font-mono">
              {formatDateTime(status?.last_updated || null)}
            </span>
          </StripCell>
        </div>

        {downloading && (
          <div className={cn('space-y-1.5 border-t border-line px-3 py-2 xl:px-4', RULE)}>
            <Progress value={undefined} />
            <p className="text-xs leading-4 text-text-2">Downloading master contract data...</p>
          </div>
        )}

        {status?.message && (
          <div className={cn('border-t border-line px-3 py-2.5 xl:px-4', RULE)}>
            <p className="text-sm leading-5 text-text-2">{status.message}</p>
          </div>
        )}
      </Panel>

      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3">
        {/* Download History */}
        <Panel
          title="Download History"
          description="Last successful download information"
          className="md:border-r"
        >
          <div className="px-3 py-2 xl:px-4">
            <ValueRow label="Last Download">
              <span className="font-mono">
                {formatDateTime(status?.last_download_time || null)}
              </span>
            </ValueRow>
            <ValueRow label="Download Date">
              <span className="font-mono">{status?.download_date || 'N/A'}</span>
            </ValueRow>
            <ValueRow label="Download Duration">
              <span className="font-mono">
                {formatDuration(status?.download_duration_seconds || null)}
              </span>
            </ValueRow>
          </div>
          <div className={cn('mx-3 border-t border-line py-3 xl:mx-4', RULE)}>
            <p className="mb-1 text-sm leading-5 font-medium">Smart Download Cutoff</p>
            <p className="text-xs leading-4 text-text-2">
              Downloads after{' '}
              <span className="font-mono font-medium text-foreground">
                {status?.smart_download?.cutoff_time || '08:00'}{' '}
                {status?.smart_download?.cutoff_timezone || 'IST'}
              </span>{' '}
              are cached for the day. Login after cutoff reuses cached data.
            </p>
          </div>
        </Panel>

        {!twoUp && exchangePanel}

        {/* Cache Health */}
        <Panel title="Cache Health" description="In-memory symbol cache status">
          <div className="px-3 py-2 xl:px-4">
            <ValueRow label="Health Score">
              <span className="flex items-center gap-3">
                <Progress value={cacheHealth?.health_score || 0} className="w-24" />
                <span className="w-12 text-right font-mono">{cacheHealth?.health_score || 0}%</span>
              </span>
            </ValueRow>
            <ValueRow label="Status">
              <Badge variant={cacheTone(cacheHealth?.status)}>
                {cacheHealth?.status || 'Unknown'}
              </Badge>
            </ValueRow>
            <ValueRow label="Cached Symbols">
              <span className="font-mono">
                {cacheHealth?.total_symbols?.toLocaleString() || 'N/A'}
              </span>
            </ValueRow>
            {cacheHealth?.hit_rate && (
              <ValueRow label="Hit Rate">
                <span className="font-mono">{cacheHealth.hit_rate}</span>
              </ValueRow>
            )}
            {cacheHealth?.memory_usage_mb && (
              <ValueRow label="Memory Usage">
                <span className="font-mono">{cacheHealth.memory_usage_mb} MB</span>
              </ValueRow>
            )}
          </div>

          {cacheHealth?.recommendations && cacheHealth.recommendations.length > 0 && (
            <div className={cn('mx-3 border-t border-line py-2.5 xl:mx-4', RULE)}>
              <p className="text-sm leading-5 text-text-2">{cacheHealth.recommendations[0]}</p>
            </div>
          )}

          {cacheHealth?.message && (
            <div className={cn('mx-3 border-t border-line py-2.5 xl:mx-4', RULE)}>
              <p className="text-sm leading-5 text-text-2">{cacheHealth.message}</p>
            </div>
          )}
        </Panel>

        {twoUp && exchangePanel}
      </div>
    </div>
  )
}
