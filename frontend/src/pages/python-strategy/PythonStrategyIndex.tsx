import {
  AlertTriangle,
  BookMarked,
  Clock,
  Download,
  FileCode,
  FileText,
  HelpCircle,
  MoreVertical,
  Pencil,
  Play,
  Plus,
  RefreshCw,
  ShieldAlert,
  Square,
  Trash2,
} from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { pythonStrategyApi } from '@/api/python-strategy'
import {
  type ExecutionMode,
  type StrategyDeploymentMode,
  strategyBookApi,
} from '@/api/strategyBook'
import { Alert, AlertDescription } from '@/components/ui/alert'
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
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { EmptyState } from '@/components/ui/empty-state'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { XL_UP_QUERY } from '@/lib/breakpoints'
import { cn } from '@/lib/utils'
import type { MasterContractStatus, PythonStrategy } from '@/types/python-strategy'
import { CRYPTO_EXCHANGE_VALUE, SCHEDULE_DAYS, STATUS_LABELS } from '@/types/python-strategy'
import { showToast } from '@/utils/toast'
import { PyBand } from './parts/PyBand'
import { StrategyStatusPill } from './parts/StrategyStatusPill'
import { BAND_BUTTON, INSET, MICRO, RULE } from './parts/styles'

/*
 * One strategy's cells. A block below 1024 (name and status, the status
 * message, the schedule, the two times, the error band, the actions); from
 * 1024 a row whose actions take a second line; from 1280 one row with the
 * actions at its end. The error band always spans the full width.
 */
const ROW_GRID = cn(
  "grid-cols-[minmax(0,1fr)_auto] [grid-template-areas:'name_pill'_'msg_msg'_'sched_sched'_'times_times'_'exec_exec'_'error_error'_'actions_actions']",
  "lg:grid-cols-[minmax(0,1fr)_15rem_11rem_7.5rem] lg:gap-x-4 lg:[grid-template-areas:'name_status_sched_times'_'exec_exec_exec_exec'_'error_error_error_error'_'actions_actions_actions_actions']",
  "xl:grid-cols-[minmax(0,1fr)_15rem_12rem_8.5rem_16.5rem] xl:gap-x-3 xl:[grid-template-areas:'name_status_sched_times_actions'_'exec_exec_exec_exec_exec'_'error_error_error_error_error']"
)

/*
 * From 1280 the actions end the first line and the error band runs under it;
 * below that the band sits above the actions. The band is placed in the
 * document where it is drawn, so its Clear follows the screen for Tab.
 */
const ONE_LINE_ROWS = XL_UP_QUERY

// Row actions: 44 on a phone, 36 on a tablet, 24 on desktop.
const ROW_BUTTON = 'h-11 px-4 text-sm md:h-9 md:px-3 xl:h-6 xl:px-[7px] xl:text-xs'
const ROW_RUN_BUTTON = cn(ROW_BUTTON, 'min-w-24 max-md:flex-1 xl:w-20 xl:min-w-0')
const ROW_ICON_BUTTON = 'size-11 md:size-9 xl:size-6'

/**
 * The schedule as a trader reads it. A strategy saved with no stop time is a
 * crypto strategy running around the clock; filling in a stop time it does
 * not have would say it stops when it never does.
 */
function scheduleWindow(strategy: PythonStrategy): string {
  const start = strategy.schedule_start_time || '09:00'
  if (strategy.schedule_stop_time) return `${start} - ${strategy.schedule_stop_time}`
  const everyDay = new Set(strategy.schedule_days ?? []).size === 7
  if (strategy.exchange === CRYPTO_EXCHANGE_VALUE && everyDay && start === '00:00') return '24/7'
  return `From ${start}, no stop time`
}

export default function PythonStrategyIndex() {
  const navigate = useNavigate()
  const [strategies, setStrategies] = useState<PythonStrategy[]>([])
  const [masterStatus, setMasterStatus] = useState<MasterContractStatus | null>(null)
  const [loading, setLoading] = useState(true)
  const [actionLoading, setActionLoading] = useState<string | null>(null)
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false)
  const [strategyToDelete, setStrategyToDelete] = useState<PythonStrategy | null>(null)
  const [currentTime, setCurrentTime] = useState(new Date())
  const oneLineRows = useMediaQuery(ONE_LINE_ROWS)
  const [deploymentModes, setDeploymentModes] = useState<Record<string, StrategyDeploymentMode>>({})
  const [globalExecMode, setGlobalExecMode] = useState<ExecutionMode>('sandbox')
  const [savingModeFor, setSavingModeFor] = useState<string | null>(null)
  const [liveConfirmStrategy, setLiveConfirmStrategy] = useState<string | null>(null)

  const fetchData = async (silent = false) => {
    try {
      if (!silent) setLoading(true)
      const [strategiesData, statusData, bookData] = await Promise.all([
        pythonStrategyApi.getStrategies(),
        pythonStrategyApi.getMasterContractStatus(),
        strategyBookApi.getData('all').catch(() => null),
      ])
      setStrategies(strategiesData)
      setMasterStatus(statusData)
      if (bookData && bookData.status === 'success') {
        setGlobalExecMode(bookData.global_mode)
        const modeMap: Record<string, StrategyDeploymentMode> = {}
        for (const item of bookData.strategies) {
          modeMap[item.strategy] = item.deployment_mode
        }
        setDeploymentModes(modeMap)
      }
    } catch (_error) {
      if (!silent) showToast.error('Failed to load strategies', 'pythonStrategy')
    } finally {
      // react-doctor-disable-next-line react-doctor/no-loading-flag-reset-outside-finally -- the reset is in finally, under the same !silent condition that set the flag; an unconditional reset would let a silent refresh clear the spinner of a visible load still in flight
      if (!silent) setLoading(false)
    }
  }

  // biome-ignore lint/correctness/useExhaustiveDependencies: mount-only init of the 1s timer and SSE subscription; adding fetchData would tear down and recreate the EventSource on every render
  useEffect(() => {
    fetchData()
    // Update current time every second
    const timer = setInterval(() => setCurrentTime(new Date()), 1000)

    // Subscribe to SSE for real-time status updates
    const eventSource = new EventSource('/python/api/events')

    eventSource.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data)
        if (data.type === 'connected') {
          return
        }

        // Refresh data silently when we receive a status update
        if (data.strategy_id && data.status) {
          fetchData(true) // Silent refresh
        }
      } catch (_e) {
        // Ignore parse errors (heartbeat messages)
      }
    }

    eventSource.onerror = () => {}

    return () => {
      clearInterval(timer)
      eventSource.close()
    }
  }, [])

  const applyExecutionMode = async (strategyName: string, mode: StrategyDeploymentMode) => {
    setSavingModeFor(strategyName)
    try {
      const res = await strategyBookApi.setDeployment(strategyName, mode)
      if (res.status === 'success') {
        setDeploymentModes((prev) => ({ ...prev, [strategyName]: mode }))
        showToast.success(
          res.message || `Updated ${strategyName} to ${mode} mode`,
          'pythonStrategy'
        )
      } else {
        showToast.error(res.message || 'Could not update execution mode', 'pythonStrategy')
      }
    } catch {
      showToast.error('Could not save execution mode', 'pythonStrategy')
    } finally {
      setSavingModeFor(null)
    }
  }

  const handleExecutionModeSelect = (strategyName: string, mode: StrategyDeploymentMode) => {
    if (mode === 'live') {
      setLiveConfirmStrategy(strategyName)
      return
    }
    void applyExecutionMode(strategyName, mode)
  }

  const handleStart = async (strategy: PythonStrategy) => {
    try {
      setActionLoading(strategy.id)
      const response = await pythonStrategyApi.startStrategy(strategy.id)
      if (response.status === 'success') {
        // Use response message which differs for immediate start vs armed for schedule
        showToast.success(response.message || `Strategy ${strategy.name} started`, 'pythonStrategy')
        fetchData()
      } else {
        showToast.error(response.message || 'Failed to start strategy', 'pythonStrategy')
      }
    } catch (error: unknown) {
      // Extract error message from Axios response
      const axiosError = error as { response?: { data?: { message?: string } } }
      const errorMessage = axiosError.response?.data?.message || 'Failed to start strategy'
      showToast.error(errorMessage, 'pythonStrategy')
    } finally {
      setActionLoading(null)
    }
  }

  const handleStop = async (strategy: PythonStrategy) => {
    try {
      setActionLoading(strategy.id)
      const response = await pythonStrategyApi.stopStrategy(strategy.id)
      if (response.status === 'success') {
        // Use response message which differs for running vs scheduled strategies
        showToast.success(response.message || `Strategy ${strategy.name} stopped`, 'pythonStrategy')
        fetchData()
      } else {
        showToast.error(response.message || 'Failed to stop strategy', 'pythonStrategy')
      }
    } catch (_error) {
      showToast.error('Failed to stop strategy', 'pythonStrategy')
    } finally {
      setActionLoading(null)
    }
  }

  const handleClearError = async (strategy: PythonStrategy) => {
    try {
      setActionLoading(strategy.id)
      const response = await pythonStrategyApi.clearError(strategy.id)
      if (response.status === 'success') {
        showToast.success('Error cleared', 'pythonStrategy')
        fetchData()
      } else {
        showToast.error(response.message || 'Failed to clear error', 'pythonStrategy')
      }
    } catch (_error) {
      showToast.error('Failed to clear error', 'pythonStrategy')
    } finally {
      setActionLoading(null)
    }
  }

  const handleDelete = async () => {
    if (!strategyToDelete) return
    try {
      setActionLoading(strategyToDelete.id)
      const response = await pythonStrategyApi.deleteStrategy(strategyToDelete.id)
      if (response.status === 'success') {
        showToast.success('Strategy deleted', 'pythonStrategy')
        setStrategies(strategies.filter((s) => s.id !== strategyToDelete.id))
      } else {
        showToast.error(response.message || 'Failed to delete strategy', 'pythonStrategy')
      }
    } catch (_error) {
      showToast.error('Failed to delete strategy', 'pythonStrategy')
    } finally {
      setActionLoading(null)
      setDeleteDialogOpen(false)
      setStrategyToDelete(null)
    }
  }

  const handleExport = async (strategy: PythonStrategy) => {
    try {
      const blob = await pythonStrategyApi.exportStrategy(strategy.id)
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = strategy.file_name
      document.body.appendChild(a)
      a.click()
      document.body.removeChild(a)
      URL.revokeObjectURL(url)
      showToast.success('Strategy exported', 'pythonStrategy')
    } catch (_error) {
      showToast.error('Failed to export strategy', 'pythonStrategy')
    }
  }

  const handleCheckContracts = async () => {
    try {
      setActionLoading('master')
      const response = await pythonStrategyApi.checkAndStartPending()
      if (response.status === 'success') {
        const started = response.data?.started || 0
        showToast.success(`Started ${started} pending strategies`, 'pythonStrategy')
        fetchData()
      } else {
        showToast.error(response.message || 'Failed to check contracts', 'pythonStrategy')
      }
    } catch (_error) {
      showToast.error('Failed to check contracts', 'pythonStrategy')
    } finally {
      setActionLoading(null)
    }
  }

  const formatScheduleDays = (days: string[]) => {
    if (!days || days.length === 0) return ''
    if (days.length === 7) return 'Every day'
    if (days.length === 5 && !days.includes('sat') && !days.includes('sun')) return 'Weekdays'
    return days
      .map((d) => SCHEDULE_DAYS.find((sd) => sd.value === d)?.label.slice(0, 3) || d)
      .join(', ')
  }

  const formatTime = (timeStr: string | null) => {
    if (!timeStr) return '--'
    return new Date(timeStr).toLocaleString('en-IN', {
      day: '2-digit',
      month: 'short',
      hour: '2-digit',
      minute: '2-digit',
    })
  }

  // Stats
  const stats = {
    total: strategies.length,
    running: strategies.filter((s) => s.status === 'running').length,
    scheduled: strategies.filter((s) => s.is_scheduled).length,
  }

  const band = (
    <PyBand
      title="Python Strategies"
      context={
        <p className="text-text-2 min-w-0 text-sm leading-5 md:truncate">
          Manage and run your Python trading scripts
        </p>
      }
      actions={
        <>
          <Button
            variant="outline"
            className={cn(BAND_BUTTON, 'max-md:flex-1')}
            onClick={() => navigate('/python/guide')}
          >
            <HelpCircle className="h-4 w-4" />
            Guide
          </Button>
          <Button
            variant="outline"
            className={cn(BAND_BUTTON, 'max-md:flex-1')}
            onClick={() => fetchData()}
          >
            <RefreshCw className="h-4 w-4" />
            Refresh
          </Button>
          <Button
            className={cn(BAND_BUTTON, 'max-md:flex-[1.4]')}
            onClick={() => navigate('/python/new')}
          >
            <Plus className="h-4 w-4" />
            Add Strategy
          </Button>
        </>
      }
    />
  )

  return (
    <div data-page-flush className="flex min-w-0 flex-col">
      {band}

      {/* Summary: three counts, the master contract state and the host's clock */}
      <div
        className={cn(
          'bg-surface grid grid-cols-3 border-b border-line lg:grid-cols-[repeat(3,minmax(0,8.5rem))_minmax(0,16rem)_minmax(0,1fr)]',
          RULE
        )}
      >
        <StatCell label="Total" value={stats.total} loading={loading} />
        <StatCell label="Running" value={stats.running} loading={loading} />
        <StatCell label="Scheduled" value={stats.scheduled} loading={loading} last />
        <div
          className={cn(
            'col-span-3 flex min-h-14 items-center justify-between gap-3 border-t border-line py-2 lg:col-span-1 lg:flex-col lg:items-start lg:justify-center lg:gap-1 lg:border-t-0 lg:border-r',
            INSET,
            RULE
          )}
        >
          <span className={MICRO}>Master Contract</span>
          {loading ? (
            <Skeleton className="h-6 w-24" />
          ) : (
            <div className="flex items-center gap-3">
              <span className="text-foreground flex items-center gap-2 text-base leading-6">
                <span
                  aria-hidden="true"
                  className={cn(
                    'size-2 shrink-0 rounded-full',
                    masterStatus?.ready ? 'bg-profit' : 'bg-warning'
                  )}
                />
                {masterStatus?.ready ? 'Ready' : 'Not Ready'}
              </span>
              {!masterStatus?.ready && (
                <Button
                  size="xs"
                  variant="outline"
                  className="h-11 px-4 text-sm md:h-9 md:px-3 xl:h-6 xl:px-[7px] xl:text-xs"
                  onClick={handleCheckContracts}
                  disabled={actionLoading === 'master'}
                >
                  Check
                </Button>
              )}
            </div>
          )}
        </div>
        <div
          className={cn(
            'col-span-3 flex min-h-14 items-center justify-between gap-3 border-t border-line py-2 lg:col-span-1 lg:flex-col lg:items-end lg:justify-center lg:gap-1 lg:border-t-0',
            INSET,
            RULE
          )}
        >
          <span className={MICRO}>Current IST:</span>
          <span className="text-foreground flex items-center gap-2 font-mono text-sm leading-5 tabular-nums md:text-base md:leading-6">
            <Clock aria-hidden="true" className="text-text-2 h-4 w-4" />
            {currentTime.toLocaleString('en-IN', { timeZone: 'Asia/Kolkata' })}
          </span>
        </div>
      </div>

      {/* Strategies: one row per strategy from 1024, a block per strategy below */}
      <div className="bg-surface">
        <div
          className={cn(
            'bg-raised hidden h-10 items-center border-b border-line lg:grid xl:h-8',
            ROW_GRID,
            INSET,
            RULE
          )}
        >
          <span className={cn(MICRO, '[grid-area:name]')}>Strategy</span>
          <span className={cn(MICRO, '[grid-area:status]')}>Status</span>
          <span className={cn(MICRO, '[grid-area:sched]')}>Schedule</span>
          <span className={cn(MICRO, 'flex flex-col [grid-area:times]')}>
            <span>Last Started</span>
            <span>Last Stopped</span>
          </span>
        </div>

        {loading ? (
          <div aria-hidden="true">
            {[1, 2, 3].map((i) => (
              <div
                key={i}
                className={cn(
                  'grid items-center border-b border-grid py-3 xl:py-2',
                  ROW_GRID,
                  INSET
                )}
              >
                <div className="flex flex-col gap-1.5 [grid-area:name]">
                  <Skeleton className="h-4 w-40" />
                  <Skeleton className="h-3 w-56 max-w-full" />
                </div>
                <div className="flex flex-col gap-1.5 max-lg:hidden lg:[grid-area:status]">
                  <Skeleton className="h-4 w-20" />
                  <Skeleton className="h-3 w-36" />
                </div>
                <div className="flex flex-col gap-1.5 [grid-area:sched] max-lg:mt-3">
                  <Skeleton className="h-4 w-28" />
                  <Skeleton className="h-3 w-16" />
                </div>
                <div className="flex flex-col gap-1.5 max-lg:hidden lg:[grid-area:times]">
                  <Skeleton className="h-3 w-24" />
                  <Skeleton className="h-3 w-24" />
                </div>
                <div className="mt-3 flex gap-2 [grid-area:actions] lg:mt-2 xl:mt-0 xl:justify-end">
                  <Skeleton className="h-11 w-24 md:h-9 xl:h-6 xl:w-20" />
                  <Skeleton className="h-11 w-24 md:h-9 xl:h-6 xl:w-20" />
                  <Skeleton className="h-11 w-11 md:h-9 md:w-9 xl:h-6 xl:w-6" />
                </div>
              </div>
            ))}
          </div>
        ) : strategies.length === 0 ? (
          <div className={cn('border-b border-line py-8', RULE)}>
            <EmptyState
              icon={FileCode}
              title="No Python Strategies"
              description="Upload your first Python trading script to get started."
              action={
                <Button
                  variant="secondary"
                  className={BAND_BUTTON}
                  onClick={() => navigate('/python/new')}
                >
                  <Plus className="h-4 w-4" />
                  Add Strategy
                </Button>
              }
            />
          </div>
        ) : (
          <ul>
            {strategies.map((strategy) => {
              const label = STATUS_LABELS[strategy.status] || strategy.status
              const message = strategy.status_message
              // The message under the pill, unless it only repeats the pill or the error band.
              const showMessage = Boolean(
                message && message !== label && message !== strategy.error_message
              )
              const errorBand = strategy.status === 'error' && strategy.error_message && (
                <Alert variant="destructive" className="mt-3 [grid-area:error] lg:mt-2">
                  <AlertTriangle className="h-4 w-4" />
                  <AlertDescription className="flex items-start justify-between gap-3">
                    <span className="min-w-0 break-words">{strategy.error_message}</span>
                    <Button
                      variant="link"
                      size="xs"
                      className="-my-1 h-11 shrink-0 text-sm md:h-7 md:text-xs"
                      onClick={() => handleClearError(strategy)}
                    >
                      Clear
                    </Button>
                  </AlertDescription>
                </Alert>
              )
              return (
                <li
                  key={strategy.id}
                  className={cn('grid border-b border-grid py-3 xl:py-2', ROW_GRID, INSET)}
                >
                  <div className="flex min-w-0 flex-col [grid-area:name] lg:justify-center">
                    <span className="text-foreground text-sm leading-5 font-medium [overflow-wrap:anywhere]">
                      {strategy.name}
                    </span>
                    <span className="text-text-3 font-mono text-xs leading-4 [overflow-wrap:anywhere]">
                      {strategy.file_name}
                    </span>
                  </div>

                  <div className="max-lg:contents lg:flex lg:min-w-0 lg:flex-col lg:justify-center lg:[grid-area:status]">
                    <Tooltip>
                      <TooltipTrigger className="w-fit self-start rounded-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring max-lg:[grid-area:pill] max-lg:justify-self-end">
                        <StrategyStatusPill status={strategy.status} />
                      </TooltipTrigger>
                      <TooltipContent>
                        {strategy.status_message || STATUS_LABELS[strategy.status]}
                      </TooltipContent>
                    </Tooltip>
                    {showMessage && (
                      <span className="text-text-2 min-w-0 text-xs leading-4 max-lg:mt-1 max-lg:[grid-area:msg] lg:truncate">
                        {message}
                      </span>
                    )}
                  </div>

                  <div className="flex min-w-0 flex-wrap items-baseline gap-x-2 [grid-area:sched] max-lg:mt-3 lg:flex-col lg:flex-nowrap lg:justify-center lg:gap-0">
                    <div className="flex min-w-0 items-baseline gap-2 max-lg:contents">
                      <span className="text-foreground font-mono text-sm leading-5 whitespace-nowrap tabular-nums">
                        {scheduleWindow(strategy)}
                      </span>
                      {strategy.exchange && (
                        <Badge
                          variant="secondary"
                          className="font-mono max-lg:order-last max-lg:ml-auto"
                        >
                          {strategy.exchange}
                        </Badge>
                      )}
                    </div>
                    <span className="text-text-2 text-xs leading-4">
                      {formatScheduleDays(
                        strategy.schedule_days?.length
                          ? strategy.schedule_days
                          : ['mon', 'tue', 'wed', 'thu', 'fri']
                      )}
                    </span>
                  </div>

                  <dl className="grid grid-cols-2 gap-x-3 [grid-area:times] max-lg:mt-3 lg:grid-cols-1 lg:content-center">
                    <div className="flex min-w-0 flex-col">
                      <dt className={cn(MICRO, 'lg:sr-only')}>Last Started</dt>
                      <dd className="text-text-2 font-mono text-xs leading-4 whitespace-nowrap">
                        {formatTime(strategy.last_started)}
                      </dd>
                    </div>
                    <div className="flex min-w-0 flex-col">
                      <dt className={cn(MICRO, 'lg:sr-only')}>Last Stopped</dt>
                      <dd className="text-text-2 font-mono text-xs leading-4 whitespace-nowrap">
                        {formatTime(strategy.last_stopped)}
                      </dd>
                    </div>
                  </dl>

                  {/* Error Message, above the actions below 1280 */}
                  {oneLineRows ? null : errorBand}

                  {/* Action Buttons */}
                  <div className="mt-3 flex items-center gap-2 [grid-area:actions] lg:mt-2 xl:mt-0 xl:justify-end xl:gap-1.5 xl:self-center">
                    {strategy.status === 'running' || strategy.status === 'scheduled' ? (
                      <Tooltip>
                        <TooltipTrigger asChild>
                          <Button
                            variant={strategy.status === 'running' ? 'danger-outline' : 'outline'}
                            size="xs"
                            className={ROW_RUN_BUTTON}
                            onClick={() => handleStop(strategy)}
                            disabled={actionLoading === strategy.id}
                          >
                            <Square className="h-4 w-4 xl:size-3.5" />
                            {strategy.status === 'running' ? 'Stop' : 'Cancel'}
                          </Button>
                        </TooltipTrigger>
                        <TooltipContent>
                          {strategy.status === 'running'
                            ? 'Stop running strategy'
                            : 'Cancel scheduled auto-start'}
                        </TooltipContent>
                      </Tooltip>
                    ) : (
                      <Tooltip>
                        <TooltipTrigger asChild>
                          <Button
                            variant="secondary"
                            size="xs"
                            className={ROW_RUN_BUTTON}
                            onClick={() => handleStart(strategy)}
                            disabled={actionLoading === strategy.id}
                          >
                            <Play className="h-4 w-4 xl:size-3.5" />
                            Start
                          </Button>
                        </TooltipTrigger>
                        <TooltipContent>Start strategy</TooltipContent>
                      </Tooltip>
                    )}

                    <Tooltip>
                      <TooltipTrigger asChild>
                        <Button
                          variant="outline"
                          size="xs"
                          className={ROW_BUTTON}
                          asChild
                          disabled={strategy.status === 'running'}
                        >
                          <Link to={`/python/${strategy.id}/schedule`}>
                            <Pencil className="h-4 w-4 xl:size-3.5" />
                            <span>Schedule</span>
                          </Link>
                        </Button>
                      </TooltipTrigger>
                      <TooltipContent>
                        {strategy.schedule_start_time ? scheduleWindow(strategy) : 'Edit schedule'}
                      </TooltipContent>
                    </Tooltip>

                    <Tooltip>
                      <TooltipTrigger asChild>
                        <Button variant="ghost" size="icon-xs" className={ROW_ICON_BUTTON} asChild>
                          <Link to={`/python/${strategy.id}/logs`} aria-label="View logs">
                            <FileText className="h-4 w-4" />
                          </Link>
                        </Button>
                      </TooltipTrigger>
                      <TooltipContent>View logs</TooltipContent>
                    </Tooltip>

                    <Tooltip>
                      <TooltipTrigger asChild>
                        <Button variant="ghost" size="icon-xs" className={ROW_ICON_BUTTON} asChild>
                          <Link to={`/python/${strategy.id}/edit`} aria-label="Edit code">
                            <FileCode className="h-4 w-4" />
                          </Link>
                        </Button>
                      </TooltipTrigger>
                      <TooltipContent>Edit code</TooltipContent>
                    </Tooltip>

                    <DropdownMenu>
                      <DropdownMenuTrigger asChild>
                        <Button
                          variant="ghost"
                          size="icon-xs"
                          className={cn(ROW_ICON_BUTTON, 'ml-auto xl:ml-0')}
                          aria-label="Strategy actions menu"
                        >
                          <MoreVertical className="h-4 w-4" />
                        </Button>
                      </DropdownMenuTrigger>
                      <DropdownMenuContent align="end">
                        <DropdownMenuItem
                          className="max-md:min-h-11"
                          onClick={() => handleExport(strategy)}
                        >
                          <Download className="h-4 w-4" />
                          Export
                        </DropdownMenuItem>
                        <DropdownMenuSeparator />
                        <DropdownMenuItem
                          variant="destructive"
                          className="max-md:min-h-11"
                          disabled={strategy.status === 'running'}
                          onClick={() => {
                            setStrategyToDelete(strategy)
                            setDeleteDialogOpen(true)
                          }}
                        >
                          <Trash2 className="h-4 w-4" />
                          Delete
                        </DropdownMenuItem>
                      </DropdownMenuContent>
                    </DropdownMenu>
                  </div>

                  {/* Per-strategy Live / Sandbox Execution Selector */}
                  <div className="mt-2 flex items-center justify-between gap-2 rounded border border-grid bg-muted/25 px-2.5 py-1.5 [grid-area:exec] sm:w-fit">
                    <span className="text-text-2 text-xs font-medium">Execution</span>
                    <div className="flex items-center gap-1.5">
                      <Select
                        value={deploymentModes[strategy.name] ?? 'default'}
                        disabled={savingModeFor === strategy.name}
                        onValueChange={(val) =>
                          handleExecutionModeSelect(strategy.name, val as StrategyDeploymentMode)
                        }
                      >
                        <SelectTrigger
                          className={cn(
                            'h-7 w-[170px] text-xs font-medium xl:h-6',
                            (deploymentModes[strategy.name] ?? 'default') === 'live' ||
                              ((deploymentModes[strategy.name] ?? 'default') === 'default' &&
                                globalExecMode === 'live')
                              ? 'border-emerald-500/50 text-emerald-700 dark:text-emerald-300'
                              : 'border-violet-500/50 text-violet-700 dark:text-violet-300'
                          )}
                          aria-label={`Execution mode for ${strategy.name}`}
                        >
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="sandbox">SANDBOX</SelectItem>
                          <SelectItem value="live">LIVE</SelectItem>
                          <SelectItem value="default">
                            DEFAULT ({globalExecMode.toUpperCase()})
                          </SelectItem>
                        </SelectContent>
                      </Select>
                      <Tooltip>
                        <TooltipTrigger asChild>
                          <Button
                            variant="ghost"
                            size="icon-xs"
                            className={ROW_ICON_BUTTON}
                            asChild
                          >
                            <Link
                              to="/strategy-book"
                              aria-label={`Open ${strategy.name} in Strategy Book`}
                            >
                              <BookMarked className="h-3.5 w-3.5" />
                            </Link>
                          </Button>
                        </TooltipTrigger>
                        <TooltipContent>
                          View positions, orders &amp; P&amp;L in Strategy Book
                        </TooltipContent>
                      </Tooltip>
                    </div>
                  </div>

                  {/* Error Message, under the row's one line from 1280 */}
                  {oneLineRows ? errorBand : null}
                </li>
              )
            })}
          </ul>
        )}
      </div>

      {/* Delete Dialog */}
      <Dialog open={deleteDialogOpen} onOpenChange={setDeleteDialogOpen}>
        <DialogContent className="sm:max-w-[400px]">
          <DialogHeader>
            <DialogTitle>Delete Strategy</DialogTitle>
            <DialogDescription>
              Are you sure you want to delete "{strategyToDelete?.name}"? This will remove the
              strategy file and all associated logs.
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button
              variant="outline"
              className="max-sm:h-11"
              onClick={() => setDeleteDialogOpen(false)}
            >
              Cancel
            </Button>
            <Button variant="destructive" className="max-sm:h-11" onClick={handleDelete}>
              Delete Strategy
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Confirm Live Deployment Dialog */}
      <AlertDialog
        open={liveConfirmStrategy !== null}
        onOpenChange={(open) => {
          if (!open) setLiveConfirmStrategy(null)
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle className="flex items-center gap-2">
              <ShieldAlert className="h-5 w-5 text-destructive" aria-hidden="true" />
              Deploy {liveConfirmStrategy} to Live?
            </AlertDialogTitle>
            <AlertDialogDescription>
              Future orders from &quot;{liveConfirmStrategy}&quot; will be sent directly to your
              Live broker with real money, even if the global OpenAlgo switch is set to Sandbox.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              className="bg-destructive text-destructive-foreground hover:bg-destructive/90"
              onClick={() => {
                if (liveConfirmStrategy) {
                  const target = liveConfirmStrategy
                  setLiveConfirmStrategy(null)
                  void applyExecutionMode(target, 'live')
                }
              }}
            >
              Deploy to Live
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}

/** One count in the summary strip: a micro label over the figure in mono. */
function StatCell({
  label,
  value,
  loading,
  last = false,
}: {
  label: string
  value: number
  loading: boolean
  /** The third count closes the phone's row, so it draws no right hairline there. */
  last?: boolean
}) {
  return (
    <div
      className={cn(
        'flex min-w-0 flex-col gap-1 border-line py-3',
        last ? 'lg:border-r' : 'border-r',
        INSET,
        RULE
      )}
    >
      <span className={cn(MICRO, 'truncate')}>{label}</span>
      {loading ? (
        <Skeleton className="h-7 w-10" />
      ) : (
        <span className="text-foreground font-mono text-lg leading-7 font-medium tabular-nums xl:text-xl">
          {value}
        </span>
      )}
    </div>
  )
}
