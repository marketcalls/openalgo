import { Check, Copy, Eye, Plus, RefreshCw, Settings, Webhook, Zap } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { chartinkApi } from '@/api/chartink'
import {
  LocalhostWarning,
  PageBand,
  PageRoot,
  PanelHeader,
  RULE,
  TABLET,
  TOUCH,
} from '@/components/platforms/parts'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { EmptyState } from '@/components/ui/empty-state'
import { Skeleton } from '@/components/ui/skeleton'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { cn } from '@/lib/utils'
import type { ChartinkStrategy } from '@/types/chartink'
import { showToast } from '@/utils/toast'

/** The order each keyword sends: BUY and COVER buy, SELL and SHORT sell. */
const KEYWORDS = [
  { word: 'BUY', tone: 'buy', meaning: 'Open long position' },
  { word: 'SELL', tone: 'sell', meaning: 'Close long position' },
  { word: 'SHORT', tone: 'sell', meaning: 'Open short position' },
  { word: 'COVER', tone: 'buy', meaning: 'Close short position' },
] as const

const KEYWORD = 'mx-1 rounded-sm bg-pressed px-1 font-mono text-xs'

const ALERT_NAME = 'font-mono text-xs text-foreground'

/** The band's two buttons share the row below 768. */
const PHONE_SHARE = cn('max-md:h-11 max-md:flex-1 max-md:px-[15px]', TABLET)

/** From 1024 to 1279 the table's controls are 36, as the tablet boards draw them; 24 from 1280. */
const TABLE_TABLET = 'lg:max-xl:h-9 lg:max-xl:rounded-md lg:max-xl:text-sm'

export default function ChartinkIndex() {
  const navigate = useNavigate()
  const [strategies, setStrategies] = useState<ChartinkStrategy[]>([])
  const [loading, setLoading] = useState(true)
  const [copiedId, setCopiedId] = useState<string | null>(null)
  const [hostConfig, setHostConfig] = useState<{
    host_server: string
    is_localhost: boolean
  } | null>(null)

  const fetchStrategies = async () => {
    try {
      setLoading(true)
      const data = await chartinkApi.getStrategies()
      setStrategies(data)
    } catch (_error) {
      showToast.error('Failed to load Chartink strategies', 'chartink')
    } finally {
      setLoading(false)
    }
  }

  // Fetch host configuration on mount
  // react-doctor-disable-next-line react-doctor/no-fetch-in-effect -- runs once on mount with no dependencies, so no stale reply can overwrite a newer one, and a reply after unmount only sets state that is gone
  useEffect(() => {
    const fetchHostConfig = async () => {
      try {
        const response = await fetch('/api/config/host', { credentials: 'include' })
        // A failed reply carries no host: take the fallback below rather than
        // building webhook addresses from an error body.
        if (!response.ok) throw new Error('host configuration unavailable')
        const data = await response.json()
        setHostConfig(data)
      } catch (_error) {
        // Fallback to window.location.origin if config fetch fails
        setHostConfig({
          host_server: window.location.origin,
          is_localhost:
            window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1',
        })
      }
    }
    fetchHostConfig()
  }, [])

  // biome-ignore lint/correctness/useExhaustiveDependencies: one-time fetch of strategies on mount; fetchStrategies is recreated each render and adding it would re-run the fetch on every render
  useEffect(() => {
    fetchStrategies()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // Get webhook URL using host config
  const getWebhookUrl = (webhookId: string): string => {
    const baseUrl = hostConfig?.host_server || window.location.origin
    return `${baseUrl}/chartink/webhook/${webhookId}`
  }

  const copyWebhookUrl = async (webhookId: string) => {
    const url = getWebhookUrl(webhookId)
    try {
      await navigator.clipboard.writeText(url)
      setCopiedId(webhookId)
      showToast.success('Webhook URL copied to clipboard', 'clipboard')
      setTimeout(() => setCopiedId(null), 2000)
    } catch {
      showToast.error('Failed to copy URL', 'clipboard')
    }
  }

  const hoursOf = (strategy: ChartinkStrategy) =>
    strategy.is_intraday && strategy.start_time ? (
      <>
        {strategy.start_time} - {strategy.end_time}
        {strategy.squareoff_time && ` (SqOff: ${strategy.squareoff_time})`}
      </>
    ) : null

  const statusOf = (strategy: ChartinkStrategy) => (
    <Badge variant={strategy.is_active ? 'status-done' : 'status-off'}>
      {strategy.is_active ? 'Active' : 'Inactive'}
    </Badge>
  )

  const copyChip = (strategy: ChartinkStrategy, className: string) => (
    <Button
      variant="outline"
      size="xs"
      className={cn('min-w-0 justify-start font-mono', className)}
      onClick={() => copyWebhookUrl(strategy.webhook_id)}
    >
      {copiedId === strategy.webhook_id ? (
        <Check className="size-3 text-profit lg:max-xl:size-4" />
      ) : (
        <Copy className="size-3 lg:max-xl:size-4" />
      )}
      <span className="truncate">.../{strategy.webhook_id.slice(0, 8)}...</span>
    </Button>
  )

  const rowActions = (strategy: ChartinkStrategy, size: string) => (
    <>
      <Button variant="outline" size="xs" className={size} asChild>
        <Link to={`/chartink/${strategy.id}/configure`}>
          <Settings />
          Symbols
        </Link>
      </Button>
      <Button variant="secondary" size="xs" className={size} asChild>
        <Link to={`/chartink/${strategy.id}`}>
          <Eye />
          View
        </Link>
      </Button>
    </>
  )

  const webhookInfo = (
    <Alert>
      <Webhook />
      <AlertTitle>Chartink Webhook</AlertTitle>
      <AlertDescription>
        Receive alerts from Chartink screeners. Use these keywords in your alert name:
        <code className={KEYWORD}>BUY</code>,<code className={KEYWORD}>SELL</code>,
        <code className={KEYWORD}>SHORT</code>,<code className={KEYWORD}>COVER</code>
      </AlertDescription>
    </Alert>
  )

  return (
    <PageRoot>
      <PageBand
        title="Chartink Strategies"
        description="Manage your Chartink webhook integrations"
        actions={
          <>
            <Button
              variant="secondary"
              className={PHONE_SHARE}
              onClick={fetchStrategies}
              disabled={loading}
            >
              <RefreshCw />
              Refresh
            </Button>
            <Button className={PHONE_SHARE} onClick={() => navigate('/chartink/new')}>
              <Plus />
              New Strategy
            </Button>
          </>
        }
      />

      <div className="flex flex-col">
        {/* Localhost Warning - only show if HOST_SERVER is not configured to external URL */}
        {hostConfig?.is_localhost && <LocalhostWarning platform="Chartink" />}

        {/* Webhook Info Alert: above the list from 768. Below it the list comes straight after
            the band and this note follows it, drawn there in the DOM too so the reading
            order follows the screen. */}
        <div className={cn('border-b border-line p-3 max-md:hidden xl:p-4', RULE)}>
          {webhookInfo}
        </div>

        {/* Strategies */}
        {!loading && strategies.length === 0 ? (
          <div className={cn('border-b border-line py-8', RULE)}>
            <EmptyState
              icon={Zap}
              title="No Chartink Strategies"
              description="Create your first Chartink strategy to receive screener alerts."
              action={
                <Button
                  variant="secondary"
                  className={TOUCH}
                  onClick={() => navigate('/chartink/new')}
                >
                  <Plus />
                  Create Strategy
                </Button>
              }
            />
          </div>
        ) : (
          <div className={cn('border-b border-line', RULE)}>
            {/* A table from 1024; below 1280 its column heads are for screen readers only. */}
            <div className="hidden lg:block">
              <Table>
                <TableHeader className="lg:max-xl:sr-only">
                  <TableRow className="hover:bg-transparent">
                    <TableHead>Strategy Name</TableHead>
                    <TableHead className="w-26">Status</TableHead>
                    <TableHead className="w-28">Type</TableHead>
                    <TableHead className="hidden w-60 xl:table-cell">Trading Hours</TableHead>
                    <TableHead className="w-40">Webhook URL</TableHead>
                    <TableHead className="w-44">
                      <span className="sr-only">Actions</span>
                    </TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {loading
                    ? [1, 2, 3].map((i) => (
                        <TableRow key={i} className="hover:bg-transparent">
                          <TableCell className="h-13">
                            <Skeleton className="h-3 w-3/5" />
                            <Skeleton className="mt-2 h-3 w-2/5" />
                          </TableCell>
                          <TableCell>
                            <Skeleton className="h-3 w-14" />
                          </TableCell>
                          <TableCell>
                            <Skeleton className="h-3 w-16" />
                          </TableCell>
                          <TableCell className="hidden xl:table-cell">
                            <Skeleton className="h-3 w-40" />
                          </TableCell>
                          <TableCell>
                            <Skeleton className="h-3 w-28" />
                          </TableCell>
                          <TableCell>
                            <Skeleton className="ml-auto h-3 w-32" />
                          </TableCell>
                        </TableRow>
                      ))
                    : strategies.map((strategy) => (
                        <TableRow key={strategy.id}>
                          <TableCell className="h-13 whitespace-normal">
                            <div className="leading-5 font-medium wrap-anywhere">
                              {strategy.name}
                            </div>
                            <div className="mt-0.5 flex items-center gap-2 text-xs leading-4 text-text-3">
                              Chartink
                              <Badge variant="outline">NSE/BSE Only</Badge>
                            </div>
                          </TableCell>
                          <TableCell>{statusOf(strategy)}</TableCell>
                          <TableCell>
                            <Badge variant="secondary">
                              {strategy.is_intraday ? 'Intraday' : 'Positional'}
                            </Badge>
                            {/* Below 1280 the hours sit under the type. */}
                            <div className="mt-1 font-mono text-xs leading-4 text-text-2 xl:hidden">
                              {hoursOf(strategy) ?? <span className="text-text-3">--</span>}
                            </div>
                          </TableCell>
                          <TableCell className="hidden font-mono text-xs xl:table-cell">
                            {hoursOf(strategy) ?? <span className="text-text-3">--</span>}
                          </TableCell>
                          <TableCell>
                            {copyChip(
                              strategy,
                              cn(
                                'w-full max-w-40 lg:max-xl:max-w-none lg:max-xl:px-[11px]',
                                TABLE_TABLET
                              )
                            )}
                          </TableCell>
                          <TableCell>
                            <div className="flex justify-end gap-2">
                              {rowActions(strategy, cn('lg:max-xl:px-[15px]', TABLE_TABLET))}
                            </div>
                          </TableCell>
                        </TableRow>
                      ))}
                </TableBody>
              </Table>
            </div>

            {/* Stacked rows below 1024 */}
            <ul className="lg:hidden">
              {loading
                ? [1, 2, 3].map((i) => (
                    <li key={i} className="space-y-3 border-b border-grid p-3 last:border-b-0">
                      <Skeleton className="h-4 w-1/2" />
                      <Skeleton className="h-3 w-2/3" />
                      <Skeleton className="h-9 w-full" />
                    </li>
                  ))
                : strategies.map((strategy) => (
                    <li
                      key={strategy.id}
                      className="space-y-2 border-b border-grid p-3 last:border-b-0"
                    >
                      <div className="flex items-start justify-between gap-3">
                        <div className="min-w-0 leading-5 font-medium break-words">
                          {strategy.name}
                        </div>
                        {statusOf(strategy)}
                      </div>
                      <div className="flex flex-wrap items-center gap-2 text-sm leading-5 text-text-3">
                        Chartink
                        <Badge variant="secondary">
                          {strategy.is_intraday ? 'Intraday' : 'Positional'}
                        </Badge>
                        <Badge variant="outline">NSE/BSE Only</Badge>
                      </div>
                      {hoursOf(strategy) && (
                        <div className="font-mono text-xs leading-4 text-text-2">
                          {hoursOf(strategy)}
                        </div>
                      )}
                      <div className="flex gap-2 pt-1 md:justify-end">
                        {copyChip(strategy, 'h-11 flex-1 text-sm md:h-9 md:w-44 md:flex-none')}
                        {rowActions(strategy, 'h-11 px-[15px] text-sm md:h-9 md:px-[11px]')}
                      </div>
                    </li>
                  ))}
            </ul>
          </div>
        )}

        <div className={cn('border-b border-line p-3 md:hidden', RULE)}>{webhookInfo}</div>

        {/* Keywords Reference */}
        <section className={cn('border-b border-line', RULE)}>
          <PanelHeader
            title="Alert Keywords Reference"
            meta="Include these keywords in your Chartink alert name to trigger orders"
          />
          <div className="grid xl:grid-cols-[720px_minmax(0,1fr)]">
            <div className="grid grid-cols-2 md:grid-cols-4">
              {KEYWORDS.map((keyword) => (
                <div
                  key={keyword.word}
                  className={cn(
                    'space-y-1 border-b border-line p-3 max-md:odd:border-r md:border-r md:last:border-r-0 xl:border-b-0 xl:p-4 xl:last:border-r',
                    RULE
                  )}
                >
                  <Badge variant={keyword.tone} className="font-mono">
                    {keyword.word}
                  </Badge>
                  <p className="text-sm leading-5 text-text-2">{keyword.meaning}</p>
                </div>
              ))}
            </div>
            <div className="p-3 xl:p-4">
              <p className="text-sm leading-5">
                <strong className="font-medium">Example Alert Names:</strong>
              </p>
              <ul className="mt-2 space-y-1 text-sm leading-5 text-text-2">
                <li>
                  • <span className={ALERT_NAME}>"BUY - RSI Oversold Stocks"</span> → triggers BUY
                  orders
                </li>
                <li>
                  • <span className={ALERT_NAME}>"SELL Signal - Moving Average Cross"</span> →
                  triggers SELL orders
                </li>
                <li>
                  • <span className={ALERT_NAME}>"SHORT - Bearish Breakout"</span> → triggers SHORT
                  orders
                </li>
              </ul>
            </div>
          </div>
        </section>
      </div>
    </PageRoot>
  )
}
