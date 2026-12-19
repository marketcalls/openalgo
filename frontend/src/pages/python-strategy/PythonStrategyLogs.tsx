import { Clock, Code2, Copy, Download, FileText, HardDrive, RefreshCw, Trash2 } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link, useParams } from 'react-router'
import { pythonStrategyApi } from '@/api/python-strategy'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Label } from '@/components/ui/label'
import { LogViewer } from '@/components/ui/log-viewer'
import { ScrollArea } from '@/components/ui/scroll-area'
import { Skeleton } from '@/components/ui/skeleton'
import { cn } from '@/lib/utils'
import { type NavStyle, useThemeStore } from '@/stores/themeStore'
import type { LogContent, LogFile, PythonStrategy } from '@/types/python-strategy'
import { showToast } from '@/utils/toast'
import { PyBand } from './parts/PyBand'
import { BAND_BUTTON, INSET, RULE } from './parts/styles'

// Copy and Download: two equal 44 targets on a phone, 36 on a tablet, 24 on desktop.
const LOG_ACTION = 'h-11 flex-1 px-3 text-sm md:h-9 md:flex-none xl:h-6 xl:px-[7px] xl:text-xs'

/**
 * From 1024 the page fills to the status strip. The frame above it is 76 high
 * with the side rail and 117 with the top bar, which adds the page heading row.
 */
function fillHeight(nav: NavStyle) {
  return nav === 'top' ? 'lg:h-[calc(100dvh-117px)]' : 'lg:h-[calc(100dvh-76px)]'
}

export default function PythonStrategyLogs() {
  const { strategyId } = useParams<{ strategyId: string }>()
  const [strategy, setStrategy] = useState<PythonStrategy | null>(null)
  const [logFiles, setLogFiles] = useState<LogFile[]>([])
  const [selectedLog, setSelectedLog] = useState<string | null>(null)
  const [logContent, setLogContent] = useState<LogContent | null>(null)
  const [loading, setLoading] = useState(true)
  const [loadingContent, setLoadingContent] = useState(false)
  const [clearing, setClearing] = useState(false)
  const [clearDialogOpen, setClearDialogOpen] = useState(false)
  const [autoRefresh, setAutoRefresh] = useState(true)
  const nav = useThemeStore((s) => s.nav)

  const fetchData = async () => {
    if (!strategyId) return
    try {
      setLoading(true)
      const [strategyData, logsData] = await Promise.all([
        pythonStrategyApi.getStrategy(strategyId),
        pythonStrategyApi.getLogFiles(strategyId),
      ])
      setStrategy(strategyData)
      setLogFiles(logsData)

      // Auto-select first log if available
      if (logsData.length > 0 && !selectedLog) {
        setSelectedLog(logsData[0].name)
      }
    } catch (_error) {
      showToast.error('Failed to load logs', 'pythonStrategy')
    } finally {
      setLoading(false)
    }
  }

  // Only the newest read may fill the viewer: a slow read of the log open
  // before, or an auto-refresh overtaken by a switch, would otherwise show that
  // log's lines under the one now selected.
  const contentRequest = useRef(0)
  // The newest read that raised the loading flag. Only it lowers the flag, so
  // an earlier read finishing first cannot drop the spinner over a newer one,
  // and an auto-refresh (which never raises it) cannot leave it up.
  const loadingRequest = useRef(0)
  const fetchLogContent = async (logName: string, showLoading = true) => {
    if (!strategyId) return
    const request = ++contentRequest.current
    try {
      // Only show loading state for initial load, not auto-refresh
      if (showLoading) {
        loadingRequest.current = request
        setLoadingContent(true)
      }
      const content = await pythonStrategyApi.getLogContent(strategyId, logName)
      if (request !== contentRequest.current) return
      setLogContent(content)
    } catch (_error) {
      // Only show toast for manual fetch, not auto-refresh
      if (showLoading && request === contentRequest.current) {
        showToast.error('Failed to load log content', 'pythonStrategy')
      }
    } finally {
      if (showLoading && request === loadingRequest.current) {
        // react-doctor-disable-next-line react-doctor/no-loading-flag-reset-outside-finally -- this is the finally; the condition limits it to the newest read that raised the flag, and an auto-refresh never raises it
        setLoadingContent(false)
      }
    }
  }

  // biome-ignore lint/correctness/useExhaustiveDependencies: one-time initial load on mount; fetchData is recreated every render and must not retrigger this effect
  useEffect(() => {
    fetchData()
    // react-doctor-disable-next-line react-doctor/exhaustive-deps -- a one-time load on mount; fetchData is rebuilt every render and must not run it again
  }, [])

  // biome-ignore lint/correctness/useExhaustiveDependencies: re-fetch only when the selected log changes; fetchLogContent is recreated every render and adding it would refetch on every render // react-doctor-disable-next-line react-doctor/no-set-state-after-await-in-effect -- fetchLogContent applies a reply only for the newest read (contentRequest) and lowers the loading flag only for the newest read that raised it (loadingRequest)
  useEffect(() => {
    if (selectedLog) {
      fetchLogContent(selectedLog)
    }
    // react-doctor-disable-next-line react-doctor/exhaustive-deps -- reads again only when the selected log changes; fetchLogContent is rebuilt every render, and its newest-request guard drops a reply for a log no longer selected
  }, [selectedLog])

  // Auto-refresh if strategy is running and auto-refresh is enabled
  // biome-ignore lint/correctness/useExhaustiveDependencies: interval should reset only on status/selection/autoRefresh changes; fetchLogContent is recreated every render and adding it would tear down and recreate the 3s interval each render
  useEffect(() => {
    if (strategy?.status === 'running' && selectedLog && autoRefresh) {
      const interval = setInterval(() => {
        // Pass false to avoid showing loading spinner during auto-refresh
        fetchLogContent(selectedLog, false)
      }, 3000)
      return () => clearInterval(interval)
    }
    // react-doctor-disable-next-line react-doctor/exhaustive-deps -- the interval restarts only on status, selection or auto-refresh changes; fetchLogContent is rebuilt every render and would recreate the 3s interval each time
  }, [strategy?.status, selectedLog, autoRefresh])

  const handleClearLogs = async () => {
    if (!strategyId) return
    try {
      // Disable auto-refresh to prevent race conditions during clear
      setAutoRefresh(false)
      setClearing(true)

      const response = await pythonStrategyApi.clearLogs(strategyId)
      if (response.status === 'success') {
        showToast.success('Logs cleared', 'pythonStrategy')
        setLogFiles([])
        setSelectedLog(null)
        setLogContent(null)
      } else {
        showToast.error(response.message || 'Failed to clear logs', 'pythonStrategy')
      }
    } catch (_error) {
      showToast.error('Failed to clear logs', 'pythonStrategy')
    } finally {
      setClearing(false)
      setClearDialogOpen(false)
      // Re-enable auto-refresh after operation completes
      setAutoRefresh(true)
    }
  }

  const handleCopyLog = async () => {
    if (!logContent?.content) return
    try {
      await navigator.clipboard.writeText(logContent.content)
      showToast.success('Log content copied to clipboard', 'pythonStrategy')
    } catch {
      showToast.error('Failed to copy to clipboard', 'pythonStrategy')
    }
  }

  const handleDownloadLog = () => {
    if (!logContent?.content || !selectedLog) return
    const blob = new Blob([logContent.content], { type: 'text/plain;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = selectedLog
    document.body.appendChild(a)
    a.click()
    document.body.removeChild(a)
    URL.revokeObjectURL(url)
  }

  const formatLogName = (name: string) => {
    // Remove strategy ID prefix if present
    const parts = name.split('_')
    if (parts.length > 1) {
      return parts.slice(1).join('_').replace('.log', '')
    }
    return name.replace('.log', '')
  }

  if (loading) {
    return (
      <div data-page-flush className={cn('flex min-w-0 flex-col', fillHeight(nav))}>
        <PyBand title="Strategy Logs" back context={<Skeleton className="h-4 w-40" />} />
        <div
          aria-hidden="true"
          className="grid min-h-0 flex-1 gap-3 p-3 lg:grid-cols-[20rem_minmax(0,1fr)] xl:p-4"
        >
          <Skeleton className="h-40 lg:h-auto" />
          <Skeleton className="h-[500px] lg:h-auto" />
        </div>
      </div>
    )
  }

  if (!strategy) {
    return null
  }

  return (
    <div data-page-flush className={cn('flex min-w-0 flex-col lg:min-h-[32rem]', fillHeight(nav))}>
      {/* The name wraps rather than hiding; below 1024 the actions take a row of their own
          so the name always has the width of the band. */}
      <PyBand
        title="Strategy Logs"
        back
        context={
          <span className="text-foreground min-w-0 text-lg leading-7 font-semibold [overflow-wrap:anywhere] md:text-sm md:leading-5 md:font-medium">
            {strategy.name}
          </span>
        }
        actionsClassName="flex-wrap md:flex-nowrap md:max-lg:basis-full md:max-lg:justify-end"
        actions={
          <>
            <div className="flex min-h-11 items-center gap-2 pr-1 max-md:grow md:min-h-9">
              <Checkbox
                id="auto-refresh"
                checked={autoRefresh}
                onCheckedChange={(checked) => setAutoRefresh(checked as boolean)}
              />
              {/* The label carries the 44 row, so a tap anywhere on it toggles the box. */}
              <Label htmlFor="auto-refresh" className="min-h-11 grow font-normal md:min-h-9">
                Auto-refresh
              </Label>
            </div>
            <Button
              variant="outline"
              className={BAND_BUTTON}
              onClick={() => selectedLog && fetchLogContent(selectedLog)}
            >
              <RefreshCw className="h-4 w-4" />
              Refresh
            </Button>
            <Button
              variant="outline"
              asChild
              className={cn(BAND_BUTTON, 'max-md:grow max-md:basis-[calc(50%-0.25rem)]')}
            >
              <Link to={`/python/${strategy.id}/edit`}>
                <Code2 className="h-4 w-4" />
                Edit Code
              </Link>
            </Button>
            <Button
              variant="danger-outline"
              className={cn(BAND_BUTTON, 'max-md:grow max-md:basis-[calc(50%-0.25rem)]')}
              onClick={() => setClearDialogOpen(true)}
              disabled={logFiles.length === 0 || strategy.status === 'running'}
              title={
                strategy.status === 'running' ? 'Stop strategy first to clear logs' : undefined
              }
            >
              <Trash2 className="h-4 w-4" />
              Clear All
            </Button>
          </>
        }
      />

      <div className="bg-surface grid min-h-0 flex-1 lg:grid-cols-[20rem_minmax(0,1fr)]">
        {/* Log Files List */}
        <section
          className={cn(
            'flex min-h-0 min-w-0 flex-col border-b border-line lg:border-r lg:border-b-0',
            RULE
          )}
        >
          <div
            className={cn(
              'flex h-11 shrink-0 items-baseline gap-2 border-b border-line pt-3 md:h-10 md:pt-[11px]',
              INSET,
              RULE
            )}
          >
            <h2 className="text-foreground text-sm leading-5 font-semibold">Log Files</h2>
            <span className="text-text-2 text-xs leading-4">{logFiles.length} file(s)</span>
          </div>
          {logFiles.length === 0 ? (
            <div className="flex flex-col items-center gap-2 px-3 py-10">
              <FileText aria-hidden="true" className="text-text-3 h-5 w-5" />
              <p className="text-foreground text-sm leading-5">No log files found</p>
            </div>
          ) : (
            <ScrollArea className="lg:min-h-0 lg:flex-1">
              <div>
                {logFiles.map((log) => (
                  <button
                    type="button"
                    key={log.name}
                    onClick={() => setSelectedLog(log.name)}
                    className={cn(
                      'relative flex min-h-14 w-full flex-col justify-center gap-1 border-b border-grid py-2 text-left transition-colors duration-120 ease-out motion-reduce:transition-none',
                      'focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring',
                      INSET,
                      selectedLog === log.name
                        ? 'bg-pressed before:bg-brand before:absolute before:inset-y-0 before:left-0 before:w-0.5'
                        : 'hover:bg-raised'
                    )}
                  >
                    <span className="text-foreground font-mono text-xs leading-4 font-medium [overflow-wrap:anywhere]">
                      {formatLogName(log.name)}
                    </span>
                    <span className="text-text-2 flex items-center gap-4 font-mono text-xs leading-4">
                      <span className="flex items-center gap-1.5">
                        <Clock aria-hidden="true" className="h-3.5 w-3.5" />
                        {new Date(log.last_modified).toLocaleString('en-IN', {
                          day: '2-digit',
                          month: 'short',
                          hour: '2-digit',
                          minute: '2-digit',
                        })}
                      </span>
                      <span className="flex items-center gap-1.5">
                        <HardDrive aria-hidden="true" className="h-3.5 w-3.5" />
                        {log.size_kb.toFixed(2)} KB
                      </span>
                    </span>
                  </button>
                ))}
              </div>
            </ScrollArea>
          )}
        </section>

        {/* Log Content */}
        <section className="flex min-h-0 min-w-0 flex-col">
          <div
            className={cn(
              'flex shrink-0 flex-col gap-2 border-b border-line py-2.5 xl:h-10 xl:flex-row xl:items-center xl:gap-3 xl:py-0',
              INSET,
              RULE
            )}
          >
            <div className="flex min-h-6 items-center justify-between gap-3 xl:contents">
              <h2 className="text-foreground text-sm leading-5 font-semibold xl:order-1">
                Log Content
              </h2>
              {strategy.status === 'running' && (
                <Badge variant="outline" className="gap-1.5 xl:order-4">
                  <span
                    aria-hidden="true"
                    className="bg-profit size-1.5 rounded-full motion-safe:animate-pulse"
                  />
                  Live
                </Badge>
              )}
            </div>
            {logContent && (
              <div className="flex flex-col gap-2 md:flex-row md:items-center md:justify-between md:gap-3 xl:contents">
                <p className="text-text-2 min-w-0 text-xs leading-4 xl:order-2 xl:truncate">
                  <span className="font-mono">{logContent.lines}</span> lines •{' '}
                  <span className="font-mono">{logContent.size_kb.toFixed(2)}</span> KB • Last
                  updated:{' '}
                  <span className="font-mono">
                    {new Date(logContent.last_updated).toLocaleString()}
                  </span>
                </p>
                <span className="flex shrink-0 gap-2 xl:order-3 xl:ml-auto">
                  <Button
                    variant="outline"
                    size="xs"
                    className={LOG_ACTION}
                    onClick={handleCopyLog}
                    title="Copy log content"
                  >
                    <Copy className="h-3.5 w-3.5" />
                    Copy
                  </Button>
                  <Button
                    variant="outline"
                    size="xs"
                    className={LOG_ACTION}
                    onClick={handleDownloadLog}
                    title="Download log file"
                  >
                    <Download className="h-3.5 w-3.5" />
                    Download
                  </Button>
                </span>
              </div>
            )}
          </div>
          <div className="relative h-[500px] min-h-0 lg:h-auto lg:flex-1">
            {!selectedLog ? (
              <div className="text-text-3 flex h-full items-center justify-center px-3 text-center text-sm leading-5">
                Select a log file to view its contents
              </div>
            ) : loadingContent ? (
              <div className="text-text-3 flex h-full items-center justify-center">
                <RefreshCw className="h-5 w-5 animate-spin motion-reduce:animate-none" />
              </div>
            ) : logContent ? (
              // Flush with the panel: the viewer's own edge and corners give way to its hairlines.
              <LogViewer
                value={logContent.content}
                height="100%"
                className="absolute inset-0 rounded-none! border-0! [&>div]:h-full"
                followTail={strategy?.status === 'running' && autoRefresh}
              />
            ) : (
              <div className="text-text-3 flex h-full items-center justify-center px-3 text-center text-sm leading-5">
                No content available
              </div>
            )}
          </div>
        </section>
      </div>

      {/* Clear Logs Dialog */}
      <Dialog open={clearDialogOpen} onOpenChange={setClearDialogOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Clear All Logs</DialogTitle>
            <DialogDescription>
              Are you sure you want to clear all log files for "{strategy.name}"? This action cannot
              be undone.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button
              variant="outline"
              className="max-sm:h-11"
              onClick={() => setClearDialogOpen(false)}
            >
              Cancel
            </Button>
            <Button
              variant="destructive"
              className="max-sm:h-11"
              onClick={handleClearLogs}
              disabled={clearing}
            >
              {clearing ? 'Clearing...' : 'Clear All Logs'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
