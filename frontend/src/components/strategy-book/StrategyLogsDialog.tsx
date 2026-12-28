import {
  ArrowDown,
  Clock,
  Copy,
  Download,
  ExternalLink,
  FileText,
  HardDrive,
  Loader2,
  PanelLeftClose,
  PanelLeftOpen,
  RefreshCw,
  ScrollText,
  Search,
  Trash2,
} from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router'
import { pythonStrategyApi } from '@/api/python-strategy'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { cn } from '@/lib/utils'
import type { LogContent, LogFile } from '@/types/python-strategy'
import { showToast } from '@/utils/toast'

export interface StrategyLogsTarget {
  pythonId: string
  strategyName: string
  runtimeStatus: 'running' | 'scheduled' | 'stopped' | null
}

interface StrategyLogsDialogProps {
  target: StrategyLogsTarget | null
  onClose: () => void
}

function formatLogName(name: string): string {
  const parts = name.split('_')
  if (parts.length > 1) {
    return parts
      .slice(1)
      .join('_')
      .replace(/\.log$/i, '')
  }
  return name.replace(/\.log$/i, '')
}

function lineToneClass(line: string): string {
  if (/\b(ERROR|CRITICAL|FATAL|EXCEPTION|TRACEBACK)\b/i.test(line)) {
    return 'text-red-400 bg-red-500/5'
  }
  if (/\b(WARN|WARNING)\b/i.test(line)) {
    return 'text-amber-300 bg-amber-500/5'
  }
  if (/\b(SUCCESS|FILLED|COMPLETE|EXECUTED|PROFIT)\b/i.test(line)) {
    return 'text-emerald-400'
  }
  if (/\b(INFO)\b/.test(line)) {
    return 'text-sky-300'
  }
  if (/\b(DEBUG)\b/.test(line)) {
    return 'text-slate-400'
  }
  return 'text-slate-200'
}

export function StrategyLogsDialog({ target, onClose }: StrategyLogsDialogProps) {
  const [logFiles, setLogFiles] = useState<LogFile[]>([])
  const [selectedLog, setSelectedLog] = useState<string | null>(null)
  const [logContent, setLogContent] = useState<LogContent | null>(null)
  const [loadingFiles, setLoadingFiles] = useState(false)
  const [loadingContent, setLoadingContent] = useState(false)
  const [autoRefresh, setAutoRefresh] = useState(true)
  const [wrapLines, setWrapLines] = useState(true)
  const [filesPanelOpen, setFilesPanelOpen] = useState(false)
  const [searchQuery, setSearchQuery] = useState('')
  const [clearConfirmOpen, setClearConfirmOpen] = useState(false)
  const [clearing, setClearing] = useState(false)
  const [isUserScrolledUp, setIsUserScrolledUp] = useState(false)

  const scrollContainerRef = useRef<HTMLDivElement>(null)
  const contentRequestRef = useRef(0)
  const loadingRequestRef = useRef(0)
  const initialLoadScrollDoneRef = useRef(false)

  const strategyId = target?.pythonId ?? null
  const isRunning = target?.runtimeStatus === 'running'

  const fetchLogContent = useCallback(async (sid: string, logName: string, showSpinner = true) => {
    const reqId = ++contentRequestRef.current
    if (showSpinner) {
      loadingRequestRef.current = reqId
      setLoadingContent(true)
    }
    try {
      const content = await pythonStrategyApi.getLogContent(sid, logName)
      if (reqId !== contentRequestRef.current) return
      setLogContent(content)
    } catch {
      if (showSpinner && reqId === contentRequestRef.current) {
        showToast.error('Could not load strategy log content.')
      }
    } finally {
      if (showSpinner && reqId === loadingRequestRef.current) {
        setLoadingContent(false)
      }
    }
  }, [])

  const fetchLogFiles = useCallback(async (sid: string) => {
    setLoadingFiles(true)
    setLogFiles([])
    setSelectedLog(null)
    setLogContent(null)
    setSearchQuery('')
    setIsUserScrolledUp(false)
    initialLoadScrollDoneRef.current = false
    try {
      const files = await pythonStrategyApi.getLogFiles(sid)
      setLogFiles(files)
      if (files.length > 0) {
        setSelectedLog(files[0].name)
      }
    } catch {
      showToast.error('Could not load strategy log files.')
    } finally {
      setLoadingFiles(false)
    }
  }, [])

  // Load files whenever the modal opens for a strategy
  useEffect(() => {
    if (!strategyId) {
      contentRequestRef.current += 1
      return
    }
    void fetchLogFiles(strategyId)
  }, [strategyId, fetchLogFiles])

  // Load content whenever selected log file changes
  useEffect(() => {
    if (!strategyId || !selectedLog) return
    initialLoadScrollDoneRef.current = false
    setIsUserScrolledUp(false)
    void fetchLogContent(strategyId, selectedLog, true)
  }, [strategyId, selectedLog, fetchLogContent])

  // Auto-refresh every 3s while dialog is open and auto-refresh is checked
  useEffect(() => {
    if (!strategyId || !selectedLog || !autoRefresh) return
    const timer = setInterval(() => {
      void fetchLogContent(strategyId, selectedLog, false)
    }, 3000)
    return () => clearInterval(timer)
  }, [strategyId, selectedLog, autoRefresh, fetchLogContent])

  const parsedLines = useMemo(() => {
    const raw = logContent?.content ?? ''
    if (!raw) return []
    const all = raw.split(/\r?\n/).map((text, idx) => ({ num: idx + 1, text }))
    const q = searchQuery.trim().toLowerCase()
    if (!q) return all
    return all.filter((line) => line.text.toLowerCase().includes(q))
  }, [logContent?.content, searchQuery])

  // Scroll to bottom on initial load or while following live tail (unless user scrolled up)
  useEffect(() => {
    const el = scrollContainerRef.current
    if (!el || !logContent?.content) return
    if (!initialLoadScrollDoneRef.current) {
      el.scrollTop = el.scrollHeight
      initialLoadScrollDoneRef.current = true
      setIsUserScrolledUp(false)
      return
    }
    if (isRunning && autoRefresh && !isUserScrolledUp && !searchQuery.trim()) {
      el.scrollTop = el.scrollHeight
    }
  }, [logContent?.content, isRunning, autoRefresh, isUserScrolledUp, searchQuery])

  const handleLogScroll = () => {
    const el = scrollContainerRef.current
    if (!el) return
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight
    setIsUserScrolledUp(distanceFromBottom > 40)
  }

  const scrollToBottom = () => {
    const el = scrollContainerRef.current
    if (!el) return
    el.scrollTop = el.scrollHeight
    setIsUserScrolledUp(false)
  }

  const handleCopy = async () => {
    if (!logContent?.content) return
    try {
      await navigator.clipboard.writeText(logContent.content)
      showToast.success('Log content copied to clipboard.')
    } catch {
      showToast.error('Could not copy log content.')
    }
  }

  const handleDownload = () => {
    if (!logContent?.content || !selectedLog) return
    const blob = new Blob([logContent.content], { type: 'text/plain;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = selectedLog
    link.click()
    URL.revokeObjectURL(url)
  }

  const handleClearLogs = async () => {
    if (!strategyId) return
    setClearing(true)
    try {
      const res = await pythonStrategyApi.clearLogs(strategyId)
      if (res.status === 'success') {
        showToast.success('Strategy logs cleared.')
        setLogFiles([])
        setSelectedLog(null)
        setLogContent(null)
      } else {
        showToast.error(res.message || 'Could not clear strategy logs.')
      }
    } catch {
      showToast.error('Could not clear strategy logs.')
    } finally {
      setClearing(false)
      setClearConfirmOpen(false)
    }
  }

  return (
    <>
      <Dialog
        open={target !== null}
        onOpenChange={(open) => {
          if (!open) onClose()
        }}
      >
        <DialogContent className="w-[96vw] max-w-[96vw] sm:max-w-[94vw] xl:max-w-[1440px] h-[88vh] max-h-[88vh] flex flex-col gap-2.5 p-4 overflow-hidden">
          <DialogHeader className="space-y-0.5 pr-8 shrink-0">
            <div className="flex flex-wrap items-center gap-2">
              <ScrollText className="h-5 w-5 text-primary" aria-hidden="true" />
              <DialogTitle className="text-base sm:text-lg">
                {target?.strategyName ?? 'Strategy'} Logs
              </DialogTitle>
              {isRunning && (
                <Badge className="bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border-emerald-500/30">
                  Running
                </Badge>
              )}
              {target?.runtimeStatus === 'scheduled' && (
                <Badge variant="secondary">Scheduled</Badge>
              )}
              {selectedLog && (
                <span className="truncate max-w-[260px] rounded bg-muted px-1.5 py-0.5 font-mono text-[11px] text-muted-foreground">
                  {formatLogName(selectedLog)}
                </span>
              )}
              {logContent && (
                <span className="text-xs text-muted-foreground tabular-nums">
                  {searchQuery.trim()
                    ? `${parsedLines.length} / ${logContent.lines} lines`
                    : `${logContent.lines} lines`}{' '}
                  · {logContent.size_kb.toFixed(2)} KB
                </span>
              )}
            </div>
            <DialogDescription className="sr-only">
              Python strategy log viewer with collapsible log files sidebar, search filter, and live
              auto-refresh.
            </DialogDescription>
          </DialogHeader>

          {/* Controls Toolbar */}
          <div className="flex flex-wrap items-center justify-between gap-2 border-y py-2 shrink-0">
            <div className="flex flex-wrap items-center gap-2.5">
              <Button
                type="button"
                variant={filesPanelOpen ? 'secondary' : 'outline'}
                size="sm"
                className="h-7 px-2.5 text-xs"
                aria-expanded={filesPanelOpen}
                aria-label={filesPanelOpen ? 'Collapse log files panel' : 'Expand log files panel'}
                onClick={() => setFilesPanelOpen((prev) => !prev)}
              >
                {filesPanelOpen ? (
                  <PanelLeftClose className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                ) : (
                  <PanelLeftOpen className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                )}
                Log Files ({logFiles.length})
              </Button>

              <div className="relative w-44 sm:w-60">
                <Search
                  className="pointer-events-none absolute left-2 top-1.5 h-3.5 w-3.5 text-muted-foreground"
                  aria-hidden="true"
                />
                <Input
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Filter log lines..."
                  className="h-7 pl-7 text-xs"
                  aria-label="Filter log lines"
                />
              </div>

              <div className="flex items-center gap-1.5">
                <Checkbox
                  id="strategy-book-logs-autorefresh"
                  checked={autoRefresh}
                  onCheckedChange={(checked) => setAutoRefresh(checked === true)}
                />
                <Label htmlFor="strategy-book-logs-autorefresh" className="text-xs cursor-pointer">
                  Auto (3s)
                </Label>
              </div>

              <div className="flex items-center gap-1.5">
                <Checkbox
                  id="strategy-book-logs-wrap"
                  checked={wrapLines}
                  onCheckedChange={(checked) => setWrapLines(checked === true)}
                />
                <Label htmlFor="strategy-book-logs-wrap" className="text-xs cursor-pointer">
                  Wrap
                </Label>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-7 px-2.5 text-xs"
                disabled={!strategyId || loadingFiles}
                onClick={() => {
                  if (!strategyId) return
                  if (selectedLog) {
                    void fetchLogContent(strategyId, selectedLog, true)
                  } else {
                    void fetchLogFiles(strategyId)
                  }
                }}
              >
                <RefreshCw className="mr-1 h-3.5 w-3.5" aria-hidden="true" />
                Refresh
              </Button>

              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-7 px-2.5 text-xs"
                disabled={!logContent?.content}
                onClick={() => void handleCopy()}
              >
                <Copy className="mr-1 h-3.5 w-3.5" aria-hidden="true" />
                Copy
              </Button>

              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-7 px-2.5 text-xs"
                disabled={!logContent?.content || !selectedLog}
                onClick={handleDownload}
              >
                <Download className="mr-1 h-3.5 w-3.5" aria-hidden="true" />
                Download
              </Button>

              <Button
                type="button"
                variant="destructive"
                size="sm"
                className="h-7 px-2.5 text-xs"
                disabled={logFiles.length === 0 || isRunning}
                title={isRunning ? 'Stop the strategy before clearing logs' : 'Clear all logs'}
                onClick={() => setClearConfirmOpen(true)}
              >
                <Trash2 className="mr-1 h-3.5 w-3.5" aria-hidden="true" />
                Clear
              </Button>

              {strategyId && (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="h-7 px-2 text-xs"
                  asChild
                >
                  <Link to={`/python/${strategyId}/logs`} onClick={onClose}>
                    <ExternalLink className="mr-1 h-3.5 w-3.5" aria-hidden="true" />
                    Full Page
                  </Link>
                </Button>
              )}
            </div>
          </div>

          {/* Body: Collapsible Log Files Sidebar + Full-Height Scrollable Log Viewer */}
          <div className="flex flex-col lg:flex-row gap-3 min-h-0 flex-1">
            {filesPanelOpen && (
              <aside
                aria-label="Strategy log files"
                className="w-full lg:w-60 shrink-0 rounded-md border bg-muted/20 p-2 flex flex-col min-h-0"
              >
                <div className="flex items-center justify-between px-1 pb-2 text-xs font-medium text-muted-foreground shrink-0">
                  <span className="flex items-center gap-1.5">
                    <FileText className="h-3.5 w-3.5" aria-hidden="true" />
                    Log Files
                  </span>
                  <span>{logFiles.length}</span>
                </div>

                {loadingFiles ? (
                  <div className="flex items-center justify-center py-8 text-xs text-muted-foreground">
                    <Loader2 className="mr-1.5 h-4 w-4 animate-spin" aria-hidden="true" />
                    Loading...
                  </div>
                ) : logFiles.length === 0 ? (
                  <p className="py-6 text-center text-xs text-muted-foreground">
                    No log files yet.
                  </p>
                ) : (
                  <div className="max-h-36 lg:max-h-none flex-1 overflow-y-auto overscroll-contain space-y-1.5 pr-1">
                    {logFiles.map((file) => (
                      <button
                        type="button"
                        key={file.name}
                        onClick={() => setSelectedLog(file.name)}
                        className={`w-full rounded-md p-2 text-left transition-colors ${
                          selectedLog === file.name
                            ? 'bg-primary text-primary-foreground'
                            : 'bg-background hover:bg-muted'
                        }`}
                      >
                        <div className="truncate text-xs font-medium">
                          {formatLogName(file.name)}
                        </div>
                        <div className="mt-1 flex items-center gap-2 text-[11px] opacity-80">
                          <Clock className="h-3 w-3 shrink-0" aria-hidden="true" />
                          <span className="truncate">
                            {new Date(file.last_modified).toLocaleString('en-IN', {
                              day: '2-digit',
                              month: 'short',
                              hour: '2-digit',
                              minute: '2-digit',
                            })}
                          </span>
                        </div>
                        <div className="mt-0.5 flex items-center gap-1.5 text-[11px] opacity-80">
                          <HardDrive className="h-3 w-3 shrink-0" aria-hidden="true" />
                          <span>{file.size_kb.toFixed(2)} KB</span>
                        </div>
                      </button>
                    ))}
                  </div>
                )}
              </aside>
            )}

            {/* Main Scrollable Log Viewer */}
            <div className="relative min-w-0 min-h-0 flex-1">
              {!selectedLog ? (
                <div className="flex h-full items-center justify-center rounded-md border text-sm text-muted-foreground">
                  {loadingFiles
                    ? 'Loading log files...'
                    : 'No log files yet. Start the strategy to generate logs.'}
                </div>
              ) : loadingContent ? (
                <div className="flex h-full items-center justify-center rounded-md border text-sm text-muted-foreground">
                  <Loader2 className="mr-2 h-5 w-5 animate-spin" aria-hidden="true" />
                  Loading log content...
                </div>
              ) : logContent ? (
                <>
                  <div
                    ref={scrollContainerRef}
                    onScroll={handleLogScroll}
                    data-testid="strategy-log-viewer"
                    className="h-full w-full overflow-y-auto overflow-x-auto overscroll-contain rounded-md border bg-slate-950 p-3 font-mono text-xs leading-5 text-slate-200 select-text"
                  >
                    {parsedLines.length === 0 ? (
                      <div className="py-10 text-center text-slate-400">
                        {searchQuery.trim()
                          ? `No log lines match "${searchQuery}".`
                          : 'Log file is empty.'}
                      </div>
                    ) : (
                      <div className={wrapLines ? 'w-full' : 'min-w-max'}>
                        {parsedLines.map((line) => (
                          <div
                            key={line.num}
                            className={cn(
                              'flex gap-3 px-1.5 py-0.5 rounded-sm hover:bg-white/5',
                              lineToneClass(line.text)
                            )}
                          >
                            <span className="w-10 shrink-0 select-none text-right text-slate-500 tabular-nums">
                              {line.num}
                            </span>
                            <span
                              className={
                                wrapLines
                                  ? 'min-w-0 flex-1 whitespace-pre-wrap break-words'
                                  : 'whitespace-pre'
                              }
                            >
                              {line.text || ' '}
                            </span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  {isUserScrolledUp && (
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      onClick={scrollToBottom}
                      className="absolute bottom-3 right-4 h-7 px-2.5 text-xs shadow-md"
                    >
                      <ArrowDown className="mr-1 h-3.5 w-3.5" aria-hidden="true" />
                      Jump to latest
                    </Button>
                  )}
                </>
              ) : (
                <div className="flex h-full items-center justify-center rounded-md border text-sm text-muted-foreground">
                  No log output available.
                </div>
              )}
            </div>
          </div>
        </DialogContent>
      </Dialog>

      <AlertDialog open={clearConfirmOpen} onOpenChange={setClearConfirmOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Clear all logs for {target?.strategyName}?</AlertDialogTitle>
            <AlertDialogDescription>
              This permanently deletes all saved log files for this Python strategy.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={clearing}>Cancel</AlertDialogCancel>
            <AlertDialogAction
              disabled={clearing}
              className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
              onClick={(e) => {
                e.preventDefault()
                void handleClearLogs()
              }}
            >
              {clearing ? 'Clearing...' : 'Clear All Logs'}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  )
}
