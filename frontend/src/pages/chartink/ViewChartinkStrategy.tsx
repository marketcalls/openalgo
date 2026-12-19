import { AlertTriangle, Check, Clock, Copy, Info, Power, Settings, Trash2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router'
import { chartinkApi } from '@/api/chartink'
import { PageBand, PageRoot, PanelHeader, RULE, TABLET } from '@/components/platforms/parts'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Spinner } from '@/components/ui/page-loader'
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
import type { ChartinkStrategy, ChartinkSymbolMapping } from '@/types/chartink'
import { showToast } from '@/utils/toast'

/** The band's two buttons share the row below 768. */
const PHONE_SHARE = cn('max-md:h-11 max-md:flex-1 max-md:px-[15px]', TABLET)

/** Below 768 a mapping row stacks: the symbol, then its tags and quantity, the delete at the right. */
const PHONE_ROW =
  'max-md:grid max-md:grid-cols-[auto_auto_minmax(0,1fr)_auto] max-md:items-center max-md:gap-x-2 max-md:gap-y-1 max-md:px-3 max-md:py-2'

const DELETE = 'text-loss hover:bg-loss-soft hover:text-loss max-md:size-11'

const DETAIL = cn('space-y-1 border-line p-3 text-sm leading-5 xl:p-4', RULE)

const DETAIL_LABEL = 'text-xs leading-4 text-text-3'

const HOURS = cn('border-line px-3 py-2', RULE)

const HOURS_LABEL = 'text-xs leading-4 tracking-[0.06em] text-text-3 uppercase font-stretch-[90%]'

const HOURS_VALUE = 'font-mono text-lg leading-7 text-foreground'

export default function ViewChartinkStrategy() {
  const { strategyId } = useParams<{ strategyId: string }>()
  const navigate = useNavigate()
  const [strategy, setStrategy] = useState<ChartinkStrategy | null>(null)
  const [mappings, setMappings] = useState<ChartinkSymbolMapping[]>([])
  const [loading, setLoading] = useState(true)
  const [toggling, setToggling] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false)
  const [copiedField, setCopiedField] = useState<string | null>(null)
  const [hostConfig, setHostConfig] = useState<{
    host_server: string
    is_localhost: boolean
  } | null>(null)

  const fetchStrategy = async () => {
    if (!strategyId) return
    try {
      setLoading(true)
      const data = await chartinkApi.getStrategy(Number(strategyId))
      setStrategy(data.strategy)
      setMappings(data.mappings || [])
    } catch (_error) {
      showToast.error('Failed to load strategy', 'chartink')
      navigate('/chartink')
    } finally {
      setLoading(false)
    }
  }

  // Fetch host configuration on mount
  // react-doctor-disable-next-line react-doctor/no-fetch-in-effect -- runs once on mount with no dependencies, so no reply can race another, and a reply after unmount only sets state React ignores
  useEffect(() => {
    const fetchHostConfig = async () => {
      try {
        const response = await fetch('/api/config/host', { credentials: 'include' })
        // A failed reply carries no host, and the webhook address would be
        // built from it: fall back to this page's own origin instead.
        if (!response.ok) throw new Error('Host configuration unavailable')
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

  // biome-ignore lint/correctness/useExhaustiveDependencies: one-time fetch of the strategy on mount; fetchStrategy is recreated each render and adding it would re-run the fetch on every render
  useEffect(() => {
    fetchStrategy()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const copyToClipboard = async (text: string, field: string) => {
    try {
      await navigator.clipboard.writeText(text)
      setCopiedField(field)
      showToast.success('Copied to clipboard', 'clipboard')
      setTimeout(() => setCopiedField(null), 2000)
    } catch {
      showToast.error('Failed to copy', 'clipboard')
    }
  }

  const handleToggle = async () => {
    if (!strategy) return
    try {
      setToggling(true)
      const response = await chartinkApi.toggleStrategy(strategy.id)
      if (response.status === 'success') {
        setStrategy({ ...strategy, is_active: response.data?.is_active ?? !strategy.is_active })
        showToast.success(
          response.data?.is_active ? 'Strategy activated' : 'Strategy deactivated',
          'chartink'
        )
      } else {
        showToast.error(response.message || 'Failed to toggle strategy', 'chartink')
      }
    } catch (_error) {
      showToast.error('Failed to toggle strategy', 'chartink')
    } finally {
      setToggling(false)
    }
  }

  const handleDelete = async () => {
    if (!strategy) return
    try {
      setDeleting(true)
      const response = await chartinkApi.deleteStrategy(strategy.id)
      if (response.status === 'success') {
        showToast.success('Strategy deleted successfully', 'chartink')
        navigate('/chartink')
      } else {
        showToast.error(response.message || 'Failed to delete strategy', 'chartink')
      }
    } catch (_error) {
      showToast.error('Failed to delete strategy', 'chartink')
    } finally {
      setDeleting(false)
      setDeleteDialogOpen(false)
    }
  }

  const handleDeleteMapping = async (mappingId: number) => {
    if (!strategy) return
    try {
      const response = await chartinkApi.deleteSymbolMapping(strategy.id, mappingId)
      if (response.status === 'success') {
        setMappings(mappings.filter((m) => m.id !== mappingId))
        showToast.success('Symbol mapping deleted', 'chartink')
      } else {
        showToast.error(response.message || 'Failed to delete mapping', 'chartink')
      }
    } catch (_error) {
      showToast.error('Failed to delete mapping', 'chartink')
    }
  }

  if (loading) {
    return (
      <PageRoot>
        <div className={cn('flex h-14 items-center border-b border-line px-3 xl:px-4', RULE)}>
          <Skeleton className="h-4 w-48" />
        </div>
        <div className="grid gap-4 p-3 lg:grid-cols-[minmax(0,1fr)_384px] xl:grid-cols-[minmax(0,1fr)_456px] xl:p-4">
          <Skeleton className="h-48" />
          <Skeleton className="h-64" />
        </div>
      </PageRoot>
    )
  }

  if (!strategy) {
    return null
  }

  // Get webhook URL using host config
  const baseUrl = hostConfig?.host_server || window.location.origin
  const webhookUrl = `${baseUrl}/chartink/webhook/${strategy.webhook_id}`

  const setupSteps = (
    <Alert>
      <Info />
      <AlertDescription>
        <p className="mb-1 font-medium">Chartink Setup:</p>
        <ol className="list-inside list-decimal space-y-1 text-sm">
          <li>Go to your Chartink screener settings</li>
          <li>Add this webhook URL</li>
          <li>Include BUY/SELL/SHORT/COVER in alert name</li>
          <li>Save and enable alerts</li>
        </ol>
      </AlertDescription>
    </Alert>
  )

  const status = (
    <Badge variant={strategy.is_active ? 'status-done' : 'status-off'}>
      {strategy.is_active ? 'Active' : 'Inactive'}
    </Badge>
  )

  return (
    <PageRoot fill>
      <PageBand
        title={strategy.name}
        titleVisible
        back={{ to: '/chartink', label: 'Back to Chartink Strategies' }}
        status={<span className="shrink-0 rounded-full border border-line px-2">{status}</span>}
        description={`Chartink • Created ${new Date(strategy.created_at).toLocaleDateString()}`}
        actions={
          <>
            <Button
              variant={strategy.is_active ? 'secondary' : 'default'}
              className={PHONE_SHARE}
              onClick={handleToggle}
              disabled={toggling}
            >
              {toggling ? <Spinner /> : <Power />}
              {toggling ? 'Updating...' : strategy.is_active ? 'Deactivate' : 'Activate'}
            </Button>
            <Button
              variant="danger-outline"
              className={PHONE_SHARE}
              onClick={() => setDeleteDialogOpen(true)}
            >
              <Trash2 />
              Delete
            </Button>
          </>
        }
      />

      {/* Two columns from 1024. Below it one column: the URL, the mappings, the details,
          then the setup steps and the notes. The setup steps are drawn in both places, each
          shown at its own widths, so the DOM order follows the screen without CSS order. */}
      <div className="flex flex-1 flex-col lg:flex-row">
        <div
          className={cn(
            'max-lg:contents lg:flex lg:min-w-0 lg:flex-1 lg:flex-col lg:border-r lg:border-line',
            RULE
          )}
        >
          {/* Webhook Configuration */}
          <PanelHeader
            title="Webhook Configuration"
            meta="Use this URL in your Chartink screener"
          />
          <div className={cn('space-y-2 border-line p-3 max-lg:border-b xl:p-4', RULE)}>
            <p className="text-sm leading-5 font-medium text-foreground">Webhook URL</p>
            <div className="flex gap-2">
              <code className="min-w-0 flex-1 rounded-md border border-edge bg-raised px-3 py-2 font-mono text-xs leading-4 break-all text-foreground">
                {webhookUrl}
              </code>
              <Button
                variant="outline"
                size="icon-lg"
                className="max-md:size-11"
                onClick={() => copyToClipboard(webhookUrl, 'url')}
                aria-label={copiedField === 'url' ? 'Webhook URL copied' : 'Copy webhook URL'}
              >
                {copiedField === 'url' ? <Check className="text-profit" /> : <Copy />}
              </Button>
            </div>
          </div>

          {/* Setup Instructions, under the URL from 1024 */}
          <div className={cn('border-b border-line px-3 pb-3 max-lg:hidden xl:px-4 xl:pb-4', RULE)}>
            {setupSteps}
          </div>

          {/* Symbol Mappings */}
          <section className={cn('border-b border-line lg:border-b-0', RULE)}>
            <PanelHeader
              title="Symbol Mappings"
              meta={`Chartink symbols configured for this strategy (${mappings.length} total)`}
              action={
                <Button
                  size="sm"
                  className={cn('max-md:h-11 max-md:w-full max-md:text-sm', TABLET)}
                  asChild
                >
                  <Link to={`/chartink/${strategy.id}/configure`}>
                    <Settings />
                    Configure Symbols
                  </Link>
                </Button>
              }
            />
            {mappings.length === 0 ? (
              <div className="py-8 text-center text-sm leading-5 text-text-2">
                <p>No symbols configured yet.</p>
                <Button variant="link" className="mt-1 max-md:h-11" asChild>
                  <Link to={`/chartink/${strategy.id}/configure`}>Add your first symbol</Link>
                </Button>
              </div>
            ) : (
              <Table className="max-md:block">
                <TableHeader className="max-md:sr-only">
                  <TableRow className="hover:bg-transparent">
                    <TableHead>Chartink Symbol</TableHead>
                    <TableHead className="w-24">Exchange</TableHead>
                    <TableHead className="w-28 text-right">Quantity</TableHead>
                    <TableHead className="w-24">Product</TableHead>
                    <TableHead className="w-16"></TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody className="max-md:block">
                  {mappings.map((mapping) => (
                    <TableRow key={mapping.id} className={PHONE_ROW}>
                      <TableCell className="font-mono font-medium max-md:col-span-3 max-md:p-0 max-md:first:pl-0">
                        {mapping.chartink_symbol}
                      </TableCell>
                      <TableCell className="max-md:col-start-1 max-md:row-start-2 max-md:p-0">
                        <Badge variant="secondary" className="font-mono">
                          {mapping.exchange}
                        </Badge>
                      </TableCell>
                      <TableCell className="text-right font-mono max-md:col-start-3 max-md:row-start-2 max-md:p-0 max-md:text-left">
                        <span className="font-sans text-text-2 md:hidden">Quantity </span>
                        {mapping.quantity}
                      </TableCell>
                      <TableCell className="max-md:col-start-2 max-md:row-start-2 max-md:p-0">
                        <Badge variant="outline" className="font-mono">
                          {mapping.product_type}
                        </Badge>
                      </TableCell>
                      <TableCell className="text-right md:py-1 max-md:col-start-4 max-md:row-span-2 max-md:row-start-1 max-md:p-0 max-md:last:pr-0">
                        <Button
                          variant="ghost"
                          size="icon-sm"
                          className={DELETE}
                          onClick={() => handleDeleteMapping(mapping.id)}
                          aria-label="Delete symbol mapping"
                        >
                          <Trash2 />
                        </Button>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </section>
        </div>

        <div className="max-lg:contents lg:flex lg:w-[384px] lg:shrink-0 lg:flex-col xl:w-[456px]">
          {/* Strategy Details */}
          <section className={cn('border-b border-line', RULE)}>
            <PanelHeader title="Strategy Details" meta="Configuration and settings" />
            <div className="grid grid-cols-2">
              <div className={cn(DETAIL, 'border-r border-b')}>
                <p className={DETAIL_LABEL}>Status</p>
                {status}
              </div>
              <div className={cn(DETAIL, 'border-b')}>
                <p className={DETAIL_LABEL}>Type</p>
                <Badge variant="outline">{strategy.is_intraday ? 'Intraday' : 'Positional'}</Badge>
              </div>
              <div className={cn(DETAIL, 'border-r')}>
                <p className={DETAIL_LABEL}>Exchanges</p>
                <p>NSE, BSE only</p>
              </div>
              <div className={DETAIL}>
                <p className={DETAIL_LABEL}>Products</p>
                <p>MIS, CNC only</p>
              </div>
            </div>

            {strategy.is_intraday && strategy.start_time && (
              <div className={cn('space-y-2 border-t border-line p-3 xl:p-4', RULE)}>
                <p className="flex items-center gap-2 text-sm leading-5 text-text-2">
                  <Clock className="size-4" />
                  Trading Hours
                </p>
                <div className="grid grid-cols-3 rounded-md border border-line">
                  <div className={HOURS}>
                    <p className={HOURS_LABEL}>Start</p>
                    <p className={HOURS_VALUE}>{strategy.start_time}</p>
                  </div>
                  <div className={cn(HOURS, 'border-l')}>
                    <p className={HOURS_LABEL}>End</p>
                    <p className={HOURS_VALUE}>{strategy.end_time}</p>
                  </div>
                  <div className={cn(HOURS, 'border-l')}>
                    <p className={HOURS_LABEL}>Square Off</p>
                    <p className={HOURS_VALUE}>{strategy.squareoff_time}</p>
                  </div>
                </div>
              </div>
            )}
          </section>

          {/* Setup Instructions, after the details below 1024 */}
          <div className={cn('border-b border-line p-3 lg:hidden', RULE)}>{setupSteps}</div>

          {/* Important Notes */}
          <div className={cn('border-b border-line p-3 lg:border-b-0 xl:p-4', RULE)}>
            <Alert>
              <AlertTriangle />
              <AlertTitle>Important Notes</AlertTitle>
              <AlertDescription>
                <ul className="mt-1 list-disc space-y-1 pl-4 text-sm">
                  <li>
                    Orders are processed only when the strategy is <strong>active</strong>
                  </li>
                  {strategy.is_intraday && (
                    <li>
                      Orders are processed only during trading hours ({strategy.start_time} -{' '}
                      {strategy.end_time})
                    </li>
                  )}
                  <li>Chartink symbol must be configured in the mappings below</li>
                  <li>Only NSE and BSE exchanges are supported</li>
                  <li>Only MIS and CNC product types are supported</li>
                </ul>
              </AlertDescription>
            </Alert>
          </div>
        </div>
      </div>

      {/* Delete Dialog */}
      <Dialog open={deleteDialogOpen} onOpenChange={setDeleteDialogOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Delete Strategy</DialogTitle>
            <DialogDescription>
              Are you sure you want to delete "<span className="font-mono">{strategy.name}</span>
              "? This action cannot be undone. All symbol mappings will also be deleted.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button
              variant="secondary"
              className="max-md:h-11"
              onClick={() => setDeleteDialogOpen(false)}
            >
              Cancel
            </Button>
            <Button
              variant="destructive"
              className="max-md:h-11"
              onClick={handleDelete}
              disabled={deleting}
            >
              {deleting ? 'Deleting...' : 'Delete Strategy'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </PageRoot>
  )
}
