import {
  BarChart3,
  BookOpen,
  CheckCircle,
  Database,
  DownloadCloud,
  FileDown,
  HardDrive,
  Home,
  LineChart,
  ListPlus,
  Loader2,
  LogOut,
  Moon,
  Pause,
  Play,
  Plus,
  RefreshCw,
  Search,
  Settings,
  Square,
  Sun,
  Target,
  Trash2,
  TrendingUp,
  Upload,
  X,
  XCircle,
  Zap,
} from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { authApi } from '@/api/auth'
import { fetchCSRFToken } from '@/api/client'
import { LogoutConfirmDialog } from '@/components/auth/LogoutConfirmDialog'
import { MODE_PLATE } from '@/components/layout/AccountControls'
import { useSocketContext } from '@/components/socket/SocketProvider'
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
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Progress } from '@/components/ui/progress'
import { ScrollArea } from '@/components/ui/scroll-area'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Textarea } from '@/components/ui/textarea'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { useProfileMenuItems } from '@/hooks/useProfileMenuItems'
import { PHONE_QUERY } from '@/lib/breakpoints'
import { RULE } from '@/lib/classes'
import { readJsonReply } from '@/lib/jsonReply'
import { cn } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'
import { useThemeStore } from '@/stores/themeStore'
import { showToast } from '@/utils/toast'

// Types
interface SearchResult {
  symbol: string
  name: string
  exchange: string
  token: string
}

/** A symbol the bulk add could not add, with the server's reason. */
interface BulkAddFailure {
  symbol: string
  exchange: string
  error: string
}

/** A symbol the server added under its master contract spelling (M_M as M&M). */
interface BulkAddRename {
  from: string
  to: string
  exchange: string
}

interface WatchlistItem {
  id: number
  symbol: string
  exchange: string
  display_name?: string
  added_at: string
}

interface CatalogItem {
  symbol: string
  exchange: string
  interval: string
  first_timestamp: number
  last_timestamp: number
  record_count: number
  first_date?: string
  last_date?: string
}

// Grouped catalog item - groups all intervals for a symbol
interface GroupedCatalogItem {
  symbol: string
  exchange: string
  intervals: {
    interval: string
    record_count: number
    first_date?: string
    last_date?: string
  }[]
  total_records: number
  earliest_date?: string
  latest_date?: string
}

interface IntervalData {
  seconds: string[]
  minutes: string[]
  hours: string[]
  days: string[]
  weeks: string[]
  months: string[]
}

// FNOSymbol interface (will be used when FNO Discovery is enabled)
// interface FNOSymbol {
//   symbol: string
//   name: string
//   exchange: string
//   token: string
//   expiry?: string
//   strike?: number
//   lotsize?: number
//   instrumenttype?: string
//   tick_size?: number
// }

interface DownloadJob {
  id: string
  job_type: string
  status:
    | 'pending'
    | 'running'
    | 'paused'
    | 'completed'
    | 'completed_with_errors'
    | 'failed'
    | 'cancelled'
  total_symbols: number
  completed_symbols: number
  failed_symbols: number
  interval: string
  start_date: string
  end_date: string
  config?: string
  created_at: string
  started_at?: string
  completed_at?: string
  error_message?: string
}

interface JobProgress {
  job_id: string
  current: number
  total: number
  symbol: string
  percent: number
}

interface Stats {
  database_size_mb: number
  total_records: number
  total_symbols: number
  watchlist_count: number
}

interface Schedule {
  id: string
  name: string
  description?: string
  schedule_type: 'interval' | 'daily'
  interval_value?: number
  interval_unit?: 'minutes' | 'hours'
  time_of_day?: string
  download_source?: 'watchlist' // Always watchlist, kept for API compatibility
  data_interval: '1m' | 'D'
  lookback_days: number
  is_enabled: boolean
  is_paused: boolean
  status: 'idle' | 'running' | 'error'
  apscheduler_job_id?: string
  created_at: string
  last_run_at?: string
  next_run_at?: string
  last_run_status?: string
  total_runs: number
  successful_runs: number
  failed_runs: number
}

interface ScheduleExecution {
  id: number
  schedule_id: string
  download_job_id?: string
  status: 'running' | 'completed' | 'failed'
  started_at: string
  completed_at?: string
  symbols_processed: number
  symbols_success: number
  symbols_failed: number
  records_downloaded: number
  error_message?: string
}

// Date range presets
const DATE_PRESETS = [
  { label: '1M', months: 1 },
  { label: '3M', months: 3 },
  { label: '6M', months: 6 },
  { label: '1Y', months: 12 },
  { label: '2Y', months: 24 },
  { label: '5Y', months: 60 },
]

function getDateFromPreset(months: number): string {
  const d = new Date()
  d.setMonth(d.getMonth() - months)
  return d.toISOString().split('T')[0]
}

/** A job's status word with its dot: working is text-2, never the accent. */
const JOB_STATUS_PILL = {
  pending: 'status-working',
  running: 'status-working',
  paused: 'status-warning',
  completed: 'status-done',
  completed_with_errors: 'status-warning',
  failed: 'status-failed',
  cancelled: 'status-off',
} as const

function jobStatusPill(status: string) {
  return JOB_STATUS_PILL[status as keyof typeof JOB_STATUS_PILL] ?? 'status-unknown'
}

/** The symbol search's suggestions under an add field. */
function SymbolSuggestions({
  results,
  onPick,
  selectedKeys,
  onToggleKey,
  onAddSelected,
  isAddingSelected,
}: {
  results: SearchResult[]
  onPick: (result: SearchResult) => void
  selectedKeys?: Set<string>
  onToggleKey?: (key: string) => void
  onAddSelected?: () => void
  isAddingSelected?: boolean
}) {
  const showMultiSelect = Boolean(selectedKeys && onToggleKey && onAddSelected)
  const selectedCount = selectedKeys?.size ?? 0

  return (
    <div className="absolute top-full right-0 left-0 z-50 mt-1 max-h-60 overflow-auto rounded-md border border-line bg-popover shadow-overlay">
      {showMultiSelect && selectedCount > 0 && (
        <div className="sticky top-0 z-10 flex items-center justify-between border-b border-line bg-popover px-3 py-2">
          <span className="text-xs text-text-2">{selectedCount} selected</span>
          <Button
            size="sm"
            className="h-7 text-xs"
            disabled={isAddingSelected}
            onClick={(e) => {
              e.stopPropagation()
              onAddSelected?.()
            }}
          >
            {isAddingSelected ? 'Adding...' : `Add selected (${selectedCount})`}
          </Button>
        </div>
      )}
      {results.map((result) => {
        const key = `${result.symbol}-${result.exchange}`
        const isChecked = selectedKeys?.has(key) ?? false
        return (
          <div
            key={key}
            className="flex cursor-pointer items-center gap-2.5 px-3 py-2 hover:bg-raised max-md:py-2.5"
            onClick={() => onPick(result)}
          >
            {showMultiSelect && (
              <input
                type="checkbox"
                checked={isChecked}
                aria-label={`Select ${result.symbol} on ${result.exchange}`}
                className="h-3.5 w-3.5 shrink-0 cursor-pointer accent-primary"
                onClick={(e) => e.stopPropagation()}
                onChange={() => onToggleKey?.(key)}
              />
            )}
            <div className="min-w-0 flex-1">
              <div className="truncate font-mono text-sm font-medium">{result.symbol}</div>
              <div className="truncate text-xs text-text-2">
                {result.name} - {result.exchange}
              </div>
            </div>
          </div>
        )
      })}
    </div>
  )
}


export default function Historify() {
  const { appMode, toggleAppMode, mode, toggleMode, isTogglingMode } = useThemeStore()
  const { user, logout } = useAuthStore()
  // Filtered by broker capabilities (hides crypto-only Leverage on Indian brokers, issue #1480)
  const profileMenuItems = useProfileMenuItems()
  const navigate = useNavigate()
  const [showLogoutDialog, setShowLogoutDialog] = useState(false)
  // The Watchlist tab and its download bar are laid out differently on a
  // phone; each part is mounted in the order it is drawn so Tab follows the screen.
  // Below 768 the page is laid out for a phone.
  const phone = useMediaQuery(PHONE_QUERY)

  // Core state
  const [watchlist, setWatchlist] = useState<WatchlistItem[]>([])
  const [catalog, setCatalog] = useState<CatalogItem[]>([])
  const [_intervals, setIntervals] = useState<IntervalData | null>(null)
  const [historifyIntervals, setHistorifyIntervals] = useState<{
    storage_intervals: string[]
    computed_intervals: string[]
    all_intervals: string[]
  } | null>(null)
  const [exchanges, setExchanges] = useState<string[]>([
    'NSE',
    'BSE',
    'NFO',
    'BFO',
    'MCX',
    'NCO',
    'CDS',
    'BCD',
    'NSE_INDEX',
    'BSE_INDEX',
    'GLOBAL_INDEX',
    'CRYPTO',
  ])
  const [stats, setStats] = useState<Stats>({
    database_size_mb: 0,
    total_records: 0,
    total_symbols: 0,
    watchlist_count: 0,
  })

  // Tab state
  const [activeTab, setActiveTab] = useState<string>('watchlist')

  // Symbol search state
  const [newSymbol, setNewSymbol] = useState('')
  const [newExchange, setNewExchange] = useState('NSE')
  const [searchResults, setSearchResults] = useState<SearchResult[]>([])
  const [showSearchResults, setShowSearchResults] = useState(false)
  const searchContainerRef = useRef<HTMLDivElement>(null)
  const [selectedSearchKeys, setSelectedSearchKeys] = useState<Set<string>>(new Set())
  const [isAddingSelected, setIsAddingSelected] = useState(false)

  // Download settings
  const [selectedInterval, setSelectedInterval] = useState<string>('D')
  const [startDate, setStartDate] = useState(() => getDateFromPreset(1))
  const [endDate, setEndDate] = useState(() => new Date().toISOString().split('T')[0])
  const [incrementalDownload, setIncrementalDownload] = useState(false)

  // FNO Discovery state (disabled for now - will be added later)
  // const [fnoExchange, setFnoExchange] = useState<string>('NFO')
  // const [fnoUnderlyings, setFnoUnderlyings] = useState<string[]>([])
  // const [fnoSelectedUnderlying, setFnoSelectedUnderlying] = useState<string>('')
  // const [fnoExpiries, setFnoExpiries] = useState<string[]>([])
  // const [fnoSelectedExpiry, setFnoSelectedExpiry] = useState<string>('')
  // const [fnoInstrumentType, setFnoInstrumentType] = useState<string>('__all__')
  // const [fnoStrikeMin, setFnoStrikeMin] = useState<string>('')
  // const [fnoStrikeMax, setFnoStrikeMax] = useState<string>('')
  // const [fnoSymbols, setFnoSymbols] = useState<FNOSymbol[]>([])
  // const [fnoSelectedSymbols, setFnoSelectedSymbols] = useState<Set<string>>(new Set())
  // const [fnoLoading, setFnoLoading] = useState(false)

  // Job management state
  const [jobs, setJobs] = useState<DownloadJob[]>([])
  const [selectedJob, setSelectedJob] = useState<DownloadJob | null>(null)
  const [jobProgress, setJobProgress] = useState<Record<string, JobProgress>>({})
  const [jobsLoading, setJobsLoading] = useState(false)

  // Scheduler state
  const [schedules, setSchedules] = useState<Schedule[]>([])
  const [schedulesLoading, setSchedulesLoading] = useState(false)
  const [scheduleDialogOpen, setScheduleDialogOpen] = useState(false)
  const [editingSchedule, setEditingSchedule] = useState<Schedule | null>(null)
  const [scheduleExecutions, setScheduleExecutions] = useState<Record<string, ScheduleExecution[]>>(
    {}
  )
  const [expandedSchedule, setExpandedSchedule] = useState<string | null>(null)

  // Schedule form state
  const [scheduleName, setScheduleName] = useState('')
  const [scheduleDescription, setScheduleDescription] = useState('')
  const [scheduleType, setScheduleType] = useState<'interval' | 'daily'>('daily')
  const [scheduleIntervalValue, setScheduleIntervalValue] = useState(5)
  const [scheduleIntervalUnit, setScheduleIntervalUnit] = useState<'minutes' | 'hours'>('minutes')
  const [scheduleTimeOfDay, setScheduleTimeOfDay] = useState('09:15')
  const [scheduleDataInterval, setScheduleDataInterval] = useState<'1m' | 'D'>('D')
  const [scheduleLookbackDays, setScheduleLookbackDays] = useState(1)
  const [isCreatingSchedule, setIsCreatingSchedule] = useState(false)

  // Dialog states
  const [bulkAddDialogOpen, setBulkAddDialogOpen] = useState(false)
  const [bulkAddText, setBulkAddText] = useState('')
  const [bulkAddFailures, setBulkAddFailures] = useState<BulkAddFailure[]>([])
  const [isBulkAdding, setIsBulkAdding] = useState(false)
  const [uploadDialogOpen, setUploadDialogOpen] = useState(false)
  const [uploadSymbol, setUploadSymbol] = useState('')
  const [uploadExchange, setUploadExchange] = useState('NSE')
  const [uploadInterval, setUploadInterval] = useState('D')
  const [uploadFile, setUploadFile] = useState<File | null>(null)
  const [isUploading, setIsUploading] = useState(false)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const [deleteDialogOpen, setDeleteDialogOpen] = useState(false)
  const [deleteTarget, setDeleteTarget] = useState<{
    symbol: string
    exchange: string
    interval?: string
  } | null>(null)
  const [bulkDeleteDialogOpen, setBulkDeleteDialogOpen] = useState(false)
  const [isBulkDeleting, setIsBulkDeleting] = useState(false)
  const [bulkWatchlistDeleteDialogOpen, setBulkWatchlistDeleteDialogOpen] = useState(false)
  const [isBulkWatchlistDeleting, setIsBulkWatchlistDeleting] = useState(false)

  // Export dialog state
  const [exportDialogOpen, setExportDialogOpen] = useState(false)
  const [exportFormat, setExportFormat] = useState<'csv' | 'txt' | 'zip' | 'parquet'>('csv')
  const [exportSymbols, setExportSymbols] = useState<'all' | 'selected'>('all')
  const [exportIntervals, setExportIntervals] = useState<Set<string>>(new Set(['D'])) // Multi-select intervals
  const [catalogSelectedSymbols, setCatalogSelectedSymbols] = useState<Set<string>>(new Set())
  const [isExporting, setIsExporting] = useState(false)

  // Custom export interval state
  const [customExportValue, setCustomExportValue] = useState('25')
  const [customExportUnit, setCustomExportUnit] = useState<'m' | 'h' | 'W' | 'M' | 'Q' | 'Y'>('m')

  // Watchlist selection state (for downloading specific symbols)
  const [watchlistSelectedSymbols, setWatchlistSelectedSymbols] = useState<Set<string>>(new Set())

  // Catalog filtering
  const [catalogFilter, setCatalogFilter] = useState({ exchange: '', interval: '', search: '' })

  // Socket.IO for real-time progress, on the app-wide connection SocketProvider
  // owns. Calling useSocket() here opened a second connection for this page
  // and registered every global alert handler a second time, so each order
  // toast and sound played twice while this page was open.
  const { socket } = useSocketContext()

  // Computed values (allIntervals not needed for now since we use storage_intervals)
  // const allIntervals = intervals
  //   ? [...intervals.seconds, ...intervals.minutes, ...intervals.hours, ...intervals.days, ...intervals.weeks, ...intervals.months]
  //   : ['D']

  // Group catalog by symbol+exchange to show unique symbols with all their intervals
  const groupedCatalog = useMemo((): GroupedCatalogItem[] => {
    const groups = new Map<string, GroupedCatalogItem>()

    for (const item of catalog) {
      const key = `${item.symbol}:${item.exchange}`

      if (!groups.has(key)) {
        groups.set(key, {
          symbol: item.symbol,
          exchange: item.exchange,
          intervals: [],
          total_records: 0,
          earliest_date: item.first_date,
          latest_date: item.last_date,
        })
      }

      const group = groups.get(key)!
      group.intervals.push({
        interval: item.interval,
        record_count: item.record_count,
        first_date: item.first_date,
        last_date: item.last_date,
      })
      group.total_records += item.record_count

      // Update date range
      if (item.first_date && (!group.earliest_date || item.first_date < group.earliest_date)) {
        group.earliest_date = item.first_date
      }
      if (item.last_date && (!group.latest_date || item.last_date > group.latest_date)) {
        group.latest_date = item.last_date
      }
    }

    // Sort intervals within each group
    for (const group of groups.values()) {
      group.intervals.sort((a, b) => {
        const order = ['1m', '5m', '15m', '30m', '1h', 'D', 'W', 'M']
        return order.indexOf(a.interval) - order.indexOf(b.interval)
      })
    }

    return Array.from(groups.values()).sort((a, b) => a.symbol.localeCompare(b.symbol))
  }, [catalog])

  // Filter grouped catalog
  const filteredGroupedCatalog = useMemo(() => {
    return groupedCatalog.filter((item) => {
      if (
        catalogFilter.exchange &&
        catalogFilter.exchange !== '__all__' &&
        item.exchange !== catalogFilter.exchange
      )
        return false
      if (catalogFilter.interval && catalogFilter.interval !== '__all__') {
        // Show symbols that have the selected interval
        if (!item.intervals.some((i) => i.interval === catalogFilter.interval)) return false
      }
      if (
        catalogFilter.search &&
        !item.symbol.toLowerCase().includes(catalogFilter.search.toLowerCase())
      )
        return false
      return true
    })
  }, [groupedCatalog, catalogFilter])

  // Note: filteredCatalog not currently used - export uses catalogSelectedSymbols directly
  // const filteredCatalog = useMemo(() => {
  //   return catalog.filter((item) => {
  //     if (catalogFilter.exchange && catalogFilter.exchange !== '__all__' && item.exchange !== catalogFilter.exchange) return false
  //     if (catalogFilter.interval && catalogFilter.interval !== '__all__' && item.interval !== catalogFilter.interval) return false
  //     if (catalogFilter.search && !item.symbol.toLowerCase().includes(catalogFilter.search.toLowerCase())) return false
  //     return true
  //   })
  // }, [catalog, catalogFilter])

  // Load data on mount
  // biome-ignore lint/correctness/useExhaustiveDependencies: intentional one-time initial data load on mount; the loaders are recreated every render, so adding them would re-run all fetches on every render. // react-doctor-disable-next-line react-doctor/no-fetch-in-effect -- runs once on mount with no dependencies, so no stale reply can overwrite a newer one, and a reply after unmount only sets state that is gone
  useEffect(() => {
    loadWatchlist()
    loadCatalog()
    loadIntervals()
    loadHistorifyIntervals()
    loadStats()
    loadExchanges()
    loadJobs()
    loadSchedules()
  }, [])

  // Socket.IO event handlers
  // biome-ignore lint/correctness/useExhaustiveDependencies: loaders are invoked inside socket event callbacks at event-fire time (not at bind time); since they are recreated every render, including them would re-register all socket listeners on every render. Re-binding is intentionally limited to socket/expandedSchedule changes. // react-doctor-disable-next-line react-doctor/no-fetch-in-effect -- the effect only attaches socket listeners; the loaders fetch when an event fires, not when the effect runs
  useEffect(() => {
    if (!socket) return

    const handleProgress = (data: JobProgress) => {
      setJobProgress((prev) => ({ ...prev, [data.job_id]: data }))
      setJobs((prevJobs) =>
        prevJobs.map((job) =>
          job.id === data.job_id
            ? { ...job, completed_symbols: data.current, status: 'running' }
            : job
        )
      )
    }

    const handleJobComplete = (data: {
      job_id: string
      completed: number
      failed: number
      status: string
    }) => {
      setJobProgress((prev) => {
        const newProgress = { ...prev }
        delete newProgress[data.job_id]
        return newProgress
      })
      loadJobs()
      loadCatalog()
      loadStats()
      showToast.success(
        `Job completed: ${data.completed} success, ${data.failed} failed`,
        'historify'
      )
    }

    const handleJobPaused = (data: { job_id: string }) => {
      setJobs((prevJobs) =>
        prevJobs.map((job) => (job.id === data.job_id ? { ...job, status: 'paused' } : job))
      )
    }

    const handleJobCancelled = (data: { job_id: string }) => {
      setJobs((prevJobs) =>
        prevJobs.map((job) => (job.id === data.job_id ? { ...job, status: 'cancelled' } : job))
      )
      // Clear progress for cancelled job
      setJobProgress((prev) => {
        const newProgress = { ...prev }
        delete newProgress[data.job_id]
        return newProgress
      })
      showToast.info('Job cancelled', 'historify')
    }

    socket.on('historify_progress', handleProgress)
    socket.on('historify_job_complete', handleJobComplete)
    socket.on('historify_job_paused', handleJobPaused)
    socket.on('historify_job_cancelled', handleJobCancelled)

    // Scheduler event handlers
    const handleScheduleUpdated = () => {
      loadSchedules()
    }

    const handleScheduleExecutionStarted = (data: {
      schedule_id: string
      execution_id: number
      job_id: string
    }) => {
      showToast.info(`Schedule execution started`, 'historify')
      loadSchedules()
      loadJobs()
      if (expandedSchedule === data.schedule_id) {
        loadScheduleExecutions(data.schedule_id)
      }
    }

    const handleScheduleExecutionComplete = (data: {
      schedule_id: string
      execution_id: number
      status: string
    }) => {
      loadSchedules()
      if (expandedSchedule === data.schedule_id) {
        loadScheduleExecutions(data.schedule_id)
      }
    }

    socket.on('historify_schedule_created', handleScheduleUpdated)
    socket.on('historify_schedule_updated', handleScheduleUpdated)
    socket.on('historify_schedule_deleted', handleScheduleUpdated)
    socket.on('historify_schedule_execution_started', handleScheduleExecutionStarted)
    socket.on('historify_schedule_execution_complete', handleScheduleExecutionComplete)

    return () => {
      socket.off('historify_progress', handleProgress)
      socket.off('historify_job_complete', handleJobComplete)
      socket.off('historify_job_paused', handleJobPaused)
      socket.off('historify_job_cancelled', handleJobCancelled)
      socket.off('historify_schedule_created', handleScheduleUpdated)
      socket.off('historify_schedule_updated', handleScheduleUpdated)
      socket.off('historify_schedule_deleted', handleScheduleUpdated)
      socket.off('historify_schedule_execution_started', handleScheduleExecutionStarted)
      socket.off('historify_schedule_execution_complete', handleScheduleExecutionComplete)
    }
  }, [socket, expandedSchedule])

  // FNO data loading (disabled for now)
  // useEffect(() => {
  //   if (fnoExchange) loadFnoUnderlyings()
  // }, [fnoExchange])

  // useEffect(() => {
  //   if (fnoSelectedUnderlying && fnoExchange) loadFnoExpiries()
  // }, [fnoSelectedUnderlying, fnoExchange])

  // Click outside handler for search
  useEffect(() => {
    const handleClickOutside = (event: MouseEvent) => {
      if (
        searchContainerRef.current &&
        !searchContainerRef.current.contains(event.target as Node)
      ) {
        setShowSearchResults(false)
      }
    }
    document.addEventListener('mousedown', handleClickOutside)
    return () => document.removeEventListener('mousedown', handleClickOutside)
  }, [])

  // Symbol search. A reply for a query the box has moved on from is dropped,
  // so a slow answer for "REL" can never replace the one for "RELI".
  // biome-ignore lint/correctness/useExhaustiveDependencies: performSearch is recreated every render; the debounce must reset only when the search query (newSymbol) changes, not on every render, so it is intentionally excluded. // react-doctor-disable-next-line react-doctor/no-fetch-in-effect -- a reply for a superseded query is dropped through the cancelled flag the cleanup sets
  useEffect(() => {
    let cancelled = false
    const timer = setTimeout(() => {
      if (newSymbol.length >= 2) {
        performSearch(newSymbol, () => !cancelled)
      } else {
        setSearchResults([])
        setShowSearchResults(false)
      }
    }, 300)
    return () => {
      cancelled = true
      clearTimeout(timer)
    }
    // react-doctor-disable-next-line react-doctor/exhaustive-deps -- performSearch is recreated every render and reads the exchange at call time; the debounce resets only when the query changes
  }, [newSymbol])

  // API Functions
  const loadWatchlist = async () => {
    try {
      const response = await fetch('/historify/api/watchlist', { credentials: 'include' })
      const data = await readJsonReply(response)
      if (data.status === 'success') setWatchlist(data.data || [])
    } catch (_error) {}
  }

  const loadCatalog = async () => {
    try {
      const response = await fetch('/historify/api/catalog', { credentials: 'include' })
      const data = await readJsonReply(response)
      if (data.status === 'success') setCatalog(data.data || [])
    } catch (_error) {}
  }

  const loadIntervals = async () => {
    try {
      const response = await fetch('/historify/api/intervals', { credentials: 'include' })
      const data = await readJsonReply(response)
      if (data.status === 'success') setIntervals(data.data)
    } catch (_error) {}
  }

  const loadHistorifyIntervals = async () => {
    try {
      const response = await fetch('/historify/api/historify-intervals', { credentials: 'include' })
      const data = await readJsonReply(response)
      if (data.status === 'success') {
        setHistorifyIntervals({
          storage_intervals: data.storage_intervals,
          computed_intervals: data.computed_intervals,
          all_intervals: data.all_intervals,
        })
      }
    } catch (_error) {}
  }

  const loadStats = async () => {
    try {
      const response = await fetch('/historify/api/stats', { credentials: 'include' })
      const data = await readJsonReply(response)
      if (data.status === 'success') setStats(data.data)
    } catch (_error) {}
  }

  const loadExchanges = async () => {
    try {
      const response = await fetch('/historify/api/exchanges', { credentials: 'include' })
      const data = await readJsonReply(response)
      if (data.status === 'success' && data.data?.length > 0) setExchanges(data.data)
    } catch (_error) {}
  }

  const loadJobs = async () => {
    setJobsLoading(true)
    try {
      const response = await fetch('/historify/api/jobs?limit=50', { credentials: 'include' })
      const data = await readJsonReply(response)
      if (data.status === 'success') setJobs(data.data || [])
    } catch (_error) {
    } finally {
      setJobsLoading(false)
    }
  }

  // Scheduler API functions
  const loadSchedules = async () => {
    setSchedulesLoading(true)
    try {
      const response = await fetch('/historify/api/schedules', { credentials: 'include' })
      const data = await readJsonReply(response)
      if (data.status === 'success') setSchedules(data.data || [])
    } catch (_error) {
    } finally {
      setSchedulesLoading(false)
    }
  }

  const loadScheduleExecutions = async (scheduleId: string) => {
    try {
      const response = await fetch(`/historify/api/schedules/${scheduleId}/executions?limit=10`, {
        credentials: 'include',
      })
      const data = await readJsonReply(response)
      if (data.status === 'success') {
        setScheduleExecutions((prev) => ({ ...prev, [scheduleId]: data.data || [] }))
      }
    } catch (_error) {}
  }

  const resetScheduleForm = () => {
    setScheduleName('')
    setScheduleDescription('')
    setScheduleType('daily')
    setScheduleIntervalValue(5)
    setScheduleIntervalUnit('minutes')
    setScheduleTimeOfDay('09:15')
    setScheduleDataInterval('D')
    setScheduleLookbackDays(1)
    setEditingSchedule(null)
  }

  const openScheduleDialog = (schedule?: Schedule) => {
    if (schedule) {
      setEditingSchedule(schedule)
      setScheduleName(schedule.name)
      setScheduleDescription(schedule.description || '')
      setScheduleType(schedule.schedule_type)
      setScheduleIntervalValue(schedule.interval_value || 5)
      setScheduleIntervalUnit(schedule.interval_unit || 'minutes')
      setScheduleTimeOfDay(schedule.time_of_day || '09:15')
      setScheduleDataInterval(schedule.data_interval)
      setScheduleLookbackDays(schedule.lookback_days)
    } else {
      resetScheduleForm()
    }
    setScheduleDialogOpen(true)
  }

  const handleCreateOrUpdateSchedule = async () => {
    if (!scheduleName.trim()) {
      showToast.warning('Please enter a schedule name', 'historify')
      return
    }

    setIsCreatingSchedule(true)
    try {
      const csrfToken = await fetchCSRFToken()
      const payload: Record<string, unknown> = {
        name: scheduleName.trim(),
        description: scheduleDescription.trim() || undefined,
        schedule_type: scheduleType,
        data_interval: scheduleDataInterval,
        lookback_days: scheduleLookbackDays,
      }

      if (scheduleType === 'interval') {
        payload.interval_value = scheduleIntervalValue
        payload.interval_unit = scheduleIntervalUnit
      } else {
        payload.time_of_day = scheduleTimeOfDay
      }

      const url = editingSchedule
        ? `/historify/api/schedules/${editingSchedule.id}`
        : '/historify/api/schedules'
      const method = editingSchedule ? 'PUT' : 'POST'

      const response = await fetch(url, {
        method,
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken },
        credentials: 'include',
        body: JSON.stringify(payload),
      })
      const data = await readJsonReply(response)

      if (data.status === 'success') {
        showToast.success(editingSchedule ? 'Schedule updated' : 'Schedule created', 'historify')
        setScheduleDialogOpen(false)
        resetScheduleForm()
        loadSchedules()
      } else {
        showToast.error(data.message || 'Failed to save schedule', 'historify')
      }
    } catch (_error) {
      showToast.error('Failed to save schedule', 'historify')
    } finally {
      setIsCreatingSchedule(false)
    }
  }

  const handleDeleteSchedule = async (scheduleId: string) => {
    try {
      const csrfToken = await fetchCSRFToken()
      const response = await fetch(`/historify/api/schedules/${scheduleId}`, {
        method: 'DELETE',
        headers: { 'X-CSRFToken': csrfToken },
        credentials: 'include',
      })
      const data = await readJsonReply(response)
      if (data.status === 'success') {
        showToast.success('Schedule deleted', 'historify')
        loadSchedules()
      } else {
        showToast.error(data.message || 'Failed to delete schedule', 'historify')
      }
    } catch (_error) {
      showToast.error('Failed to delete schedule', 'historify')
    }
  }

  const handleToggleScheduleEnabled = async (schedule: Schedule) => {
    try {
      const csrfToken = await fetchCSRFToken()
      const endpoint = schedule.is_enabled ? 'disable' : 'enable'
      const response = await fetch(`/historify/api/schedules/${schedule.id}/${endpoint}`, {
        method: 'POST',
        headers: { 'X-CSRFToken': csrfToken },
        credentials: 'include',
      })
      const data = await readJsonReply(response)
      if (data.status === 'success') {
        showToast.success(`Schedule ${schedule.is_enabled ? 'disabled' : 'enabled'}`, 'historify')
        loadSchedules()
      } else {
        showToast.error(data.message || 'Failed to toggle schedule', 'historify')
      }
    } catch (_error) {
      showToast.error('Failed to toggle schedule', 'historify')
    }
  }

  const handlePauseResumeSchedule = async (schedule: Schedule) => {
    try {
      const csrfToken = await fetchCSRFToken()
      const endpoint = schedule.is_paused ? 'resume' : 'pause'
      const response = await fetch(`/historify/api/schedules/${schedule.id}/${endpoint}`, {
        method: 'POST',
        headers: { 'X-CSRFToken': csrfToken },
        credentials: 'include',
      })
      const data = await readJsonReply(response)
      if (data.status === 'success') {
        showToast.success(`Schedule ${schedule.is_paused ? 'resumed' : 'paused'}`, 'historify')
        loadSchedules()
      } else {
        showToast.error(data.message || 'Failed to pause/resume schedule', 'historify')
      }
    } catch (_error) {
      showToast.error('Failed to pause/resume schedule', 'historify')
    }
  }

  const handleTriggerSchedule = async (scheduleId: string) => {
    try {
      const csrfToken = await fetchCSRFToken()
      const response = await fetch(`/historify/api/schedules/${scheduleId}/trigger`, {
        method: 'POST',
        headers: { 'X-CSRFToken': csrfToken },
        credentials: 'include',
      })
      const data = await readJsonReply(response)
      if (data.status === 'success') {
        showToast.success('Schedule triggered', 'historify')
        loadSchedules()
        loadJobs()
      } else {
        showToast.error(data.message || 'Failed to trigger schedule', 'historify')
      }
    } catch (_error) {
      showToast.error('Failed to trigger schedule', 'historify')
    }
  }

  const getScheduleStatusBadge = (schedule: Schedule) => {
    if (!schedule.is_enabled) {
      return <Badge variant="status-off">Disabled</Badge>
    }
    if (schedule.is_paused) {
      return <Badge variant="status-warning">Paused</Badge>
    }
    if (schedule.status === 'running') {
      return <Badge variant="status-working">Running</Badge>
    }
    return <Badge variant="status-done">Active</Badge>
  }

  const formatScheduleFrequency = (schedule: Schedule) => {
    if (schedule.schedule_type === 'interval') {
      return `Every ${schedule.interval_value} ${schedule.interval_unit}`
    }
    // Convert 24-hour to 12-hour format with AM/PM
    const [h, m] = (schedule.time_of_day || '09:15').split(':').map(Number)
    const hour12 = h === 0 ? 12 : h > 12 ? h - 12 : h
    const ampm = h >= 12 ? 'PM' : 'AM'
    return `Daily at ${hour12}:${m.toString().padStart(2, '0')} ${ampm} IST`
  }

  /** `isCurrent` says whether the box still holds this query when the reply lands. */
  const performSearch = async (query: string, isCurrent: () => boolean = () => true) => {
    if (query.length < 2) return
    try {
      const params = new URLSearchParams({ q: query })
      if (newExchange) params.append('exchange', newExchange)
      const response = await fetch(`/search/api/search?${params}`, { credentials: 'include' })
      const data = await readJsonReply(response)
      if (!isCurrent()) return
      setSearchResults((data.results || []).slice(0, 10))
      setShowSearchResults(true)
    } catch (_error) {
      if (isCurrent()) setSearchResults([])
    }
  }

  // Watchlist operations
  const addToWatchlist = async () => {
    if (!newSymbol.trim()) {
      showToast.warning('Please enter a symbol', 'historify')
      return
    }
    try {
      const csrfToken = await fetchCSRFToken()
      const response = await fetch('/historify/api/watchlist', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken },
        credentials: 'include',
        body: JSON.stringify({ symbol: newSymbol.trim().toUpperCase(), exchange: newExchange }),
      })
      const data = await readJsonReply(response)
      if (data.status === 'success') {
        showToast.success(data.message, 'historify')
        setNewSymbol('')
        loadWatchlist()
        loadStats()
      } else {
        showToast.error(data.message || 'Failed to add symbol', 'historify')
      }
    } catch (_error) {
      showToast.error('Failed to add symbol', 'historify')
    }
  }

  const removeFromWatchlist = async (symbol: string, exchange: string) => {
    try {
      const csrfToken = await fetchCSRFToken()
      const response = await fetch('/historify/api/watchlist', {
        method: 'DELETE',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken },
        credentials: 'include',
        body: JSON.stringify({ symbol, exchange }),
      })
      const data = await readJsonReply(response)
      if (data.status === 'success') {
        showToast.success(data.message, 'historify')
        loadWatchlist()
        loadStats()
      } else {
        showToast.error(data.message || 'Failed to remove symbol', 'historify')
      }
    } catch (_error) {
      showToast.error('Failed to remove symbol', 'historify')
    }
  }

  const handleBulkAdd = async () => {
    const lines = bulkAddText.trim().split('\n')
    const symbols = lines
      .map((line) => {
        const [symbol, exchange] = line.split(',').map((s) => s.trim().toUpperCase())
        return { symbol, exchange: exchange || 'NSE' }
      })
      .filter((s) => s.symbol)

    if (symbols.length === 0) {
      showToast.warning('No valid symbols found', 'historify')
      return
    }

    setIsBulkAdding(true)
    setBulkAddFailures([])
    try {
      const csrfToken = await fetchCSRFToken()
      const response = await fetch('/historify/api/watchlist/bulk', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken },
        credentials: 'include',
        body: JSON.stringify({ symbols }),
      })
      const data = await readJsonReply(response)
      if (data.status === 'success') {
        const failed: BulkAddFailure[] = data.failed ?? []
        const renamed: BulkAddRename[] = data.renamed ?? []

        let summary = `Added ${data.added} symbol${data.added === 1 ? '' : 's'}`
        if (data.skipped > 0) summary += `, ${data.skipped} already in watchlist`
        const renamedNote =
          renamed.length > 0
            ? `Added as: ${renamed.map((r) => `${r.from} as ${r.to}`).join(', ')}`
            : undefined

        if (failed.length === 0) {
          showToast.success(summary, 'historify', { description: renamedNote })
          setBulkAddDialogOpen(false)
          setBulkAddText('')
        } else {
          // Keep the dialog open with only the symbols that were not added,
          // so they can be corrected and sent again.
          showToast.warning(`${summary}. ${failed.length} not added.`, 'historify', {
            description: renamedNote,
          })
          setBulkAddFailures(failed)
          setBulkAddText(failed.map((f) => `${f.symbol},${f.exchange}`).join('\n'))
        }
        if (data.added > 0) {
          loadWatchlist()
          loadStats()
        }
      } else {
        showToast.error(data.message || 'Failed to bulk add symbols', 'historify')
      }
    } catch (_error) {
      showToast.error('Failed to bulk add symbols', 'historify')
    } finally {
      setIsBulkAdding(false)
    }
  }
  const toggleSearchKey = (key: string) => {
    setSelectedSearchKeys((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }

  const handleAddSelectedSearch = async () => {
    const symbols = searchResults
      .filter((r) => selectedSearchKeys.has(`${r.symbol}-${r.exchange}`))
      .map((r) => ({ symbol: r.symbol, exchange: r.exchange }))

    if (symbols.length === 0) return

    setIsAddingSelected(true)
    try {
      const csrfToken = await fetchCSRFToken()
      const response = await fetch('/historify/api/watchlist/bulk', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken },
        credentials: 'include',
        body: JSON.stringify({ symbols }),
      })
      const data = await readJsonReply(response)
      if (data.status === 'success') {
        let summary = `Added ${data.added} symbol${data.added === 1 ? '' : 's'}`
        if (data.skipped > 0) summary += `, ${data.skipped} already in watchlist`
        showToast.success(summary, 'historify')
        setSelectedSearchKeys(new Set())
        setNewSymbol('')
        setShowSearchResults(false)
        if (data.added > 0) {
          loadWatchlist()
          loadStats()
        }
      } else {
        showToast.error(data.message || 'Failed to add selected symbols', 'historify')
      }
    } catch {
      showToast.error('Failed to add selected symbols', 'historify')
    } finally {
      setIsAddingSelected(false)
    }
  }


  
  // FNO Discovery functions (disabled for now)
  // const loadFnoUnderlyings = async () => {
  //   try {
  //     const response = await fetch(`/historify/api/fno/underlyings?exchange=${fnoExchange}`, { credentials: 'include' })
  //     const data = await response.json()
  //     if (data.status === 'success') {
  //       setFnoUnderlyings(data.data || [])
  //       setFnoSelectedUnderlying('')
  //       setFnoExpiries([])
  //       setFnoSelectedExpiry('')
  //       setFnoSymbols([])
  //     }
  //   } catch (error) {
  //     console.error('Error loading FNO underlyings:', error)
  //   }
  // }

  // const loadFnoExpiries = async () => {
  //   try {
  //     const params = new URLSearchParams({ underlying: fnoSelectedUnderlying, exchange: fnoExchange })
  //     const response = await fetch(`/historify/api/fno/expiries?${params}`, { credentials: 'include' })
  //     const data = await response.json()
  //     if (data.status === 'success') {
  //       setFnoExpiries(data.data || [])
  //       setFnoSelectedExpiry('')
  //     }
  //   } catch (error) {
  //     console.error('Error loading FNO expiries:', error)
  //   }
  // }

  // const loadFnoChain = async () => {
  //   if (!fnoSelectedUnderlying) {
  //     showToast.warning('Please select an underlying')
  //     return
  //   }
  //   setFnoLoading(true)
  //   try {
  //     const params = new URLSearchParams({ underlying: fnoSelectedUnderlying, exchange: fnoExchange, limit: '5000' })
  //     if (fnoSelectedExpiry) params.append('expiry', fnoSelectedExpiry)
  //     if (fnoInstrumentType && fnoInstrumentType !== '__all__') params.append('instrumenttype', fnoInstrumentType)
  //     if (fnoStrikeMin) params.append('strike_min', fnoStrikeMin)
  //     if (fnoStrikeMax) params.append('strike_max', fnoStrikeMax)

  //     const response = await fetch(`/historify/api/fno/chain?${params}`, { credentials: 'include' })
  //     const data = await response.json()
  //     if (data.status === 'success') {
  //       setFnoSymbols(data.data || [])
  //       setFnoSelectedSymbols(new Set())
  //       showToast.success(`Found ${data.count} symbols`)
  //     } else {
  //       showToast.error(data.message || 'Failed to load FNO chain')
  //     }
  //   } catch (error) {
  //     console.error('Error loading FNO chain:', error)
  //     showToast.error('Failed to load FNO chain')
  //   } finally {
  //     setFnoLoading(false)
  //   }
  // }

  // Job operations
  const createDownloadJob = async (
    symbols: { symbol: string; exchange: string }[],
    jobType: string = 'custom'
  ) => {
    if (symbols.length === 0) {
      showToast.warning('No symbols selected', 'historify')
      return
    }
    try {
      const csrfToken = await fetchCSRFToken()
      const response = await fetch('/historify/api/jobs', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken },
        credentials: 'include',
        body: JSON.stringify({
          job_type: jobType,
          symbols,
          interval: selectedInterval,
          start_date: startDate,
          end_date: endDate,
          incremental: incrementalDownload,
        }),
      })
      const data = await readJsonReply(response)
      if (data.status === 'success') {
        showToast.success(`Job started: ${data.total_symbols} symbols`, 'historify')
        loadJobs()
        setActiveTab('jobs')
      } else {
        showToast.error(data.message || 'Failed to create job', 'historify')
      }
    } catch (_error) {
      showToast.error('Failed to create job', 'historify')
    }
  }

  const downloadWatchlist = async () => {
    if (watchlist.length === 0) {
      showToast.warning('Watchlist is empty', 'historify')
      return
    }
    const symbols = watchlist.map((item) => ({ symbol: item.symbol, exchange: item.exchange }))
    await createDownloadJob(symbols, 'watchlist')
  }

  const pauseJob = async (jobId: string) => {
    try {
      const csrfToken = await fetchCSRFToken()
      const response = await fetch(`/historify/api/jobs/${jobId}/pause`, {
        method: 'POST',
        headers: { 'X-CSRFToken': csrfToken },
        credentials: 'include',
      })
      const data = await readJsonReply(response)
      if (data.status === 'success') {
        showToast.success('Job paused', 'historify')
        loadJobs()
      } else {
        showToast.error(data.message || 'Failed to pause job', 'historify')
      }
    } catch (_error) {
      showToast.error('Failed to pause job', 'historify')
    }
  }

  const resumeJob = async (jobId: string) => {
    try {
      const csrfToken = await fetchCSRFToken()
      const response = await fetch(`/historify/api/jobs/${jobId}/resume`, {
        method: 'POST',
        headers: { 'X-CSRFToken': csrfToken },
        credentials: 'include',
      })
      const data = await readJsonReply(response)
      if (data.status === 'success') {
        showToast.success('Job resumed', 'historify')
        loadJobs()
      } else {
        showToast.error(data.message || 'Failed to resume job', 'historify')
      }
    } catch (_error) {
      showToast.error('Failed to resume job', 'historify')
    }
  }

  const cancelJob = async (jobId: string) => {
    try {
      const csrfToken = await fetchCSRFToken()
      const response = await fetch(`/historify/api/jobs/${jobId}/cancel`, {
        method: 'POST',
        headers: { 'X-CSRFToken': csrfToken },
        credentials: 'include',
      })
      const data = await readJsonReply(response)
      if (data.status === 'success') {
        showToast.success('Job cancellation requested', 'historify')
        loadJobs()
      } else {
        showToast.error(data.message || 'Failed to cancel job', 'historify')
      }
    } catch (_error) {
      showToast.error('Failed to cancel job', 'historify')
    }
  }

  const retryJob = async (jobId: string) => {
    try {
      const csrfToken = await fetchCSRFToken()
      const response = await fetch(`/historify/api/jobs/${jobId}/retry`, {
        method: 'POST',
        headers: { 'X-CSRFToken': csrfToken },
        credentials: 'include',
      })
      const data = await readJsonReply(response)
      if (data.status === 'success') {
        showToast.success(`Retrying ${data.retry_count} failed items`, 'historify')
        loadJobs()
      } else {
        showToast.error(data.message || 'Failed to retry job', 'historify')
      }
    } catch (_error) {
      showToast.error('Failed to retry job', 'historify')
    }
  }

  const deleteJob = async (jobId: string) => {
    try {
      const csrfToken = await fetchCSRFToken()
      const response = await fetch(`/historify/api/jobs/${jobId}`, {
        method: 'DELETE',
        headers: { 'X-CSRFToken': csrfToken },
        credentials: 'include',
      })
      const data = await readJsonReply(response)
      if (data.status === 'success') {
        showToast.success('Job deleted', 'historify')
        loadJobs()
        if (selectedJob?.id === jobId) {
          setSelectedJob(null)
        }
      } else {
        showToast.error(data.message || 'Failed to delete job', 'historify')
      }
    } catch (_error) {
      showToast.error('Failed to delete job', 'historify')
    }
  }

  // Delete data
  const handleDeleteData = async () => {
    if (!deleteTarget) return
    try {
      const csrfToken = await fetchCSRFToken()
      const response = await fetch('/historify/api/delete', {
        method: 'DELETE',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken },
        credentials: 'include',
        body: JSON.stringify(deleteTarget),
      })
      const data = await readJsonReply(response)
      if (data.status === 'success') {
        showToast.success(data.message, 'historify')
        loadCatalog()
        loadStats()
      } else {
        showToast.error(data.message || 'Failed to delete data', 'historify')
      }
    } catch (_error) {
      showToast.error('Failed to delete data', 'historify')
    } finally {
      setDeleteDialogOpen(false)
      setDeleteTarget(null)
    }
  }

  // Bulk delete data
  const handleBulkDeleteData = async () => {
    if (catalogSelectedSymbols.size === 0) return
    setIsBulkDeleting(true)
    try {
      const csrfToken = await fetchCSRFToken()
      const symbols = Array.from(catalogSelectedSymbols).map((key) => {
        const [symbol, exchange] = key.split(':')
        return { symbol, exchange }
      })
      const response = await fetch('/historify/api/delete/bulk', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken },
        credentials: 'include',
        body: JSON.stringify({ symbols }),
      })
      const data = await readJsonReply(response)
      if (data.status === 'success') {
        showToast.success(data.message, 'historify')
        setCatalogSelectedSymbols(new Set())
        loadCatalog()
        loadStats()
      } else {
        showToast.error(data.message || 'Failed to delete data', 'historify')
      }
    } catch (_error) {
      showToast.error('Failed to delete data', 'historify')
    } finally {
      setIsBulkDeleting(false)
      setBulkDeleteDialogOpen(false)
    }
  }

  // Bulk delete watchlist
  const handleBulkWatchlistDelete = async () => {
    if (watchlistSelectedSymbols.size === 0) return
    setIsBulkWatchlistDeleting(true)
    try {
      const csrfToken = await fetchCSRFToken()
      const symbols = Array.from(watchlistSelectedSymbols).map((key) => {
        const [symbol, exchange] = key.split(':')
        return { symbol, exchange }
      })
      const response = await fetch('/historify/api/watchlist/bulk/delete', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken },
        credentials: 'include',
        body: JSON.stringify({ symbols }),
      })
      const data = await readJsonReply(response)
      if (data.status === 'success') {
        showToast.success(data.message, 'historify')
        setWatchlistSelectedSymbols(new Set())
        loadWatchlist()
      } else {
        showToast.error(data.message || 'Failed to remove from watchlist', 'historify')
      }
    } catch (_error) {
      showToast.error('Failed to remove from watchlist', 'historify')
    } finally {
      setIsBulkWatchlistDeleting(false)
      setBulkWatchlistDeleteDialogOpen(false)
    }
  }

  // CSV Upload
  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (file) {
      const fileName = file.name.toLowerCase()
      if (!fileName.endsWith('.csv') && !fileName.endsWith('.parquet')) {
        showToast.error('Please select a CSV or Parquet file', 'historify')
        return
      }
      setUploadFile(file)
    }
  }

  const uploadCSVData = async () => {
    if (!uploadFile) {
      showToast.warning('Please select a CSV or Parquet file', 'historify')
      return
    }
    if (!uploadSymbol.trim()) {
      showToast.warning('Please enter a symbol', 'historify')
      return
    }
    setIsUploading(true)
    try {
      const csrfToken = await fetchCSRFToken()
      const formData = new FormData()
      formData.append('file', uploadFile)
      formData.append('symbol', uploadSymbol.trim().toUpperCase())
      formData.append('exchange', uploadExchange)
      formData.append('interval', uploadInterval)

      const response = await fetch('/historify/api/upload', {
        method: 'POST',
        headers: { 'X-CSRFToken': csrfToken },
        credentials: 'include',
        body: formData,
      })
      const data = await readJsonReply(response)
      if (data.status === 'success') {
        showToast.success(`${data.message}`, 'historify')
        setUploadDialogOpen(false)
        setUploadFile(null)
        setUploadSymbol('')
        if (fileInputRef.current) fileInputRef.current.value = ''
        loadCatalog()
        loadStats()
      } else {
        showToast.error(data.message || 'Failed to upload data', 'historify')
      }
    } catch (_error) {
      showToast.error('Failed to upload CSV', 'historify')
    } finally {
      setIsUploading(false)
    }
  }

  // Export operations
  const handleBulkExport = async () => {
    setIsExporting(true)
    try {
      const csrfToken = await fetchCSRFToken()
      const symbols =
        exportSymbols === 'selected'
          ? Array.from(catalogSelectedSymbols).map((key) => {
              const [symbol, exchange] = key.split(':')
              return { symbol, exchange }
            })
          : null // null means export all symbols

      // Convert Set to array for API
      const intervalsArray = Array.from(exportIntervals)

      const response = await fetch('/historify/api/export/bulk', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken },
        credentials: 'include',
        body: JSON.stringify({
          format: exportFormat === 'csv' && intervalsArray.length > 1 ? 'zip' : exportFormat, // Force ZIP if multiple intervals
          symbols,
          intervals: intervalsArray, // Pass multiple intervals
          compression: 'zstd',
        }),
      })
      const data = await readJsonReply(response)
      if (data.status === 'success') {
        showToast.success(`${data.message}`, 'historify')
        window.location.href = '/historify/api/export/bulk/download'
        setExportDialogOpen(false)
      } else {
        showToast.error(data.message || 'Failed to export data', 'historify')
      }
    } catch (_error) {
      showToast.error('Failed to export data', 'historify')
    } finally {
      setIsExporting(false)
    }
  }

  // Helper functions
  const toggleCatalogSymbol = (symbol: string, exchange: string) => {
    const key = `${symbol}:${exchange}`
    setCatalogSelectedSymbols((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }

  // FNO toggle (disabled for now)
  // const toggleFnoSymbol = (symbol: string) => {
  //   setFnoSelectedSymbols((prev) => {
  //     const next = new Set(prev)
  //     if (next.has(symbol)) next.delete(symbol)
  //     else next.add(symbol)
  //     return next
  //   })
  // }

  const handleModeToggle = async () => {
    const result = await toggleAppMode()
    if (result.success) {
      const newMode = useThemeStore.getState().appMode
      showToast.success(`Switched to ${newMode === 'live' ? 'Live' : 'Analyze'} mode`, 'system')
    } else {
      showToast.error(result.message || 'Failed to toggle mode', 'system')
    }
  }

  const handleLogout = async () => {
    try {
      await authApi.logout()
      logout()
      navigate('/login')
      showToast.success('Logged out successfully', 'system')
    } catch {
      logout()
      navigate('/login')
    }
  }

  // The Watchlist tab's parts, each mounted once in the order it is drawn.
  const watchlistSettings = (
    <section className={cn('border-b border-line md:border-b-0', RULE)}>
      <div
        className={cn('flex min-h-11 items-center gap-2 border-b border-line px-3 xl:px-4', RULE)}
      >
        <Settings className="size-4 text-text-2 md:hidden" />
        <h2 className="text-sm leading-5 font-semibold">Download Settings</h2>
      </div>
      <div className="space-y-4 px-3 py-3 xl:px-4">
        {/* Date Range Quick Buttons */}
        <div>
          <Label className="mb-2 block text-sm text-text-2">Quick Date Range</Label>
          <div className="flex rounded-md bg-raised p-0.5">
            {DATE_PRESETS.map((preset) => {
              const isSelected = startDate === getDateFromPreset(preset.months)
              return (
                <Button
                  key={preset.label}
                  variant="ghost"
                  size="sm"
                  className={cn(
                    'min-w-0 flex-1 font-mono text-text-2 max-md:h-11',
                    isSelected && 'bg-surface text-foreground shadow-xs hover:bg-surface'
                  )}
                  onClick={() => {
                    setStartDate(getDateFromPreset(preset.months))
                    setEndDate(new Date().toISOString().split('T')[0])
                  }}
                >
                  {preset.label}
                </Button>
              )
            })}
          </div>
        </div>

        {/* Custom Date Range */}
        <div className="grid grid-cols-2 gap-3">
          <div>
            <Label className="text-sm text-text-2">From</Label>
            <Input
              type="date"
              value={startDate}
              onChange={(e) => setStartDate(e.target.value)}
              className="mt-1 font-mono max-md:h-11"
            />
          </div>
          <div>
            <Label className="text-sm text-text-2">To</Label>
            <Input
              type="date"
              value={endDate}
              onChange={(e) => setEndDate(e.target.value)}
              className="mt-1 font-mono max-md:h-11"
            />
          </div>
        </div>

        {/* Interval Selection */}
        <div>
          <Label className="text-sm text-text-2">Interval</Label>
          <Select value={selectedInterval} onValueChange={setSelectedInterval}>
            <SelectTrigger className="mt-1 w-full max-md:data-[size=default]:h-11">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {(historifyIntervals?.storage_intervals || ['1m', 'D']).map((int) => (
                <SelectItem key={int} value={int}>
                  {int === '1m' ? '1 Minute' : int === 'D' ? 'Daily' : int}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <p className="mt-1 text-xs leading-4 text-text-3">
            Other timeframes (5m, 15m, 30m, 1h) computed from 1m data
          </p>
        </div>

        {/* Incremental Download Toggle */}
        <div className="flex items-center justify-between gap-3 rounded-md border border-line p-3">
          <div>
            <Label className="font-medium">Incremental Download</Label>
            <p className="text-xs leading-4 text-text-2">
              Only download new data after last timestamp
            </p>
          </div>
          <Switch checked={incrementalDownload} onCheckedChange={setIncrementalDownload} />
        </div>
      </div>
    </section>
  )

  const watchlistDownloadButton = (
    <Button
      className={cn(
        'h-10 w-full max-md:h-11',
        phone && watchlistSelectedSymbols.size === 0 && 'col-span-2'
      )}
      onClick={() => {
        if (watchlistSelectedSymbols.size === 0) {
          downloadWatchlist()
        } else {
          const selectedSymbols = watchlist
            .filter((w) => watchlistSelectedSymbols.has(`${w.symbol}:${w.exchange}`))
            .map((w) => ({ symbol: w.symbol, exchange: w.exchange }))
          createDownloadJob(selectedSymbols, 'watchlist')
        }
      }}
      disabled={watchlist.length === 0}
    >
      <DownloadCloud />
      {watchlistSelectedSymbols.size > 0
        ? `Download Selected (${watchlistSelectedSymbols.size})`
        : `Download All (${watchlist.length})`}
    </Button>
  )
  const watchlistClearSelection =
    watchlistSelectedSymbols.size > 0 ? (
      <Button
        variant="outline"
        className="w-full max-md:h-11"
        onClick={() => setWatchlistSelectedSymbols(new Set())}
      >
        Clear Selection
      </Button>
    ) : null

  // Download Buttons: stacked under the settings from 768; on a phone one bar
  // pinned to the bottom, with Clear Selection beside the primary.
  const watchlistDownload = phone ? (
    <div
      className={cn(
        'sticky bottom-0 z-10 mt-auto grid grid-cols-2 gap-2 border-t border-line bg-surface p-3',
        RULE
      )}
    >
      {watchlistClearSelection}
      {watchlistDownloadButton}
    </div>
  ) : (
    <div className="space-y-2 px-3 pb-3 xl:px-4">
      {watchlistDownloadButton}
      {watchlistClearSelection}
    </div>
  )

  // The title wraps above its buttons when a selection leaves no room beside them.
  const watchlistHeader = (
    <div
      className={cn(
        'flex min-h-11 flex-wrap items-center justify-between gap-2 border-b border-line px-3 py-1.5 xl:px-4',
        RULE
      )}
    >
      <h2 className="flex items-center gap-2 text-sm leading-5 font-semibold">
        Symbols
        <Badge variant="count">{watchlist.length}</Badge>
        {watchlistSelectedSymbols.size > 0 && (
          <Badge variant="accent">{watchlistSelectedSymbols.size} selected</Badge>
        )}
      </h2>
      <div className="ml-auto flex gap-2">
        {watchlistSelectedSymbols.size > 0 && (
          <Button
            variant="danger-outline"
            size="sm"
            onClick={() => setBulkWatchlistDeleteDialogOpen(true)}
            className="max-md:h-11 max-md:text-sm"
          >
            <Trash2 />
            Delete ({watchlistSelectedSymbols.size})
          </Button>
        )}
        <Button
          variant="outline"
          size="sm"
          className="max-md:h-11 max-md:px-[15px] max-md:text-sm"
          onClick={() => {
            if (watchlistSelectedSymbols.size === watchlist.length) {
              setWatchlistSelectedSymbols(new Set())
            } else {
              setWatchlistSelectedSymbols(
                new Set(watchlist.map((w) => `${w.symbol}:${w.exchange}`))
              )
            }
          }}
        >
          {watchlistSelectedSymbols.size === watchlist.length ? 'Deselect All' : 'Select All'}
        </Button>
      </div>
    </div>
  )

  const watchlistAddRow = (
    <div className={cn('border-b border-line px-3 py-2.5 xl:px-4', RULE)}>
      <div className="flex flex-col gap-2 lg:flex-row">
        <div className="relative flex-1" ref={searchContainerRef}>
          <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-text-3" />
          <Input
            placeholder="Search symbol to add..."
            value={newSymbol}
            onChange={(e) => setNewSymbol(e.target.value.toUpperCase())}
            className="pl-8 max-md:h-11"
          />
          {showSearchResults && searchResults.length > 0 && (
            <SymbolSuggestions
              results={searchResults}
              onPick={(result) => {
                setNewSymbol(result.symbol)
                setNewExchange(result.exchange)
                setShowSearchResults(false)
              }}
            />
          )}
        </div>
        <div className="grid grid-cols-[minmax(0,1fr)_auto_auto] gap-2 lg:flex">
          <Select value={newExchange} onValueChange={setNewExchange}>
            <SelectTrigger className="w-full font-mono max-md:data-[size=default]:h-11 lg:w-28">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {exchanges.map((ex) => (
                <SelectItem key={ex} value={ex} className="font-mono">
                  {ex}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Button variant="secondary" onClick={addToWatchlist} className="max-md:h-11">
            <Plus />
            Add
          </Button>
          <Button
            variant="outline"
            onClick={() => setBulkAddDialogOpen(true)}
            className="max-md:h-11"
          >
            <ListPlus />
            Bulk
          </Button>
        </div>
      </div>
    </div>
  )

  const watchlistTable = (
    <ScrollArea className="md:min-h-0 md:flex-1">
      <Table className="md:[&_td]:py-0.5">
        <TableHeader className="max-md:sr-only max-md:focus-within:not-sr-only">
          <TableRow className="hover:bg-transparent">
            <TableHead className="w-10">
              <Checkbox
                checked={watchlistSelectedSymbols.size === watchlist.length && watchlist.length > 0}
                onCheckedChange={(checked) => {
                  if (checked) {
                    setWatchlistSelectedSymbols(
                      new Set(watchlist.map((w) => `${w.symbol}:${w.exchange}`))
                    )
                  } else {
                    setWatchlistSelectedSymbols(new Set())
                  }
                }}
              />
            </TableHead>
            <TableHead>Symbol</TableHead>
            <TableHead className="hidden sm:table-cell">Exchange</TableHead>
            <TableHead className="hidden md:table-cell">Added</TableHead>
            <TableHead className="w-20 text-right">Actions</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {watchlist.length === 0 ? (
            <TableRow className="hover:bg-transparent">
              <TableCell colSpan={5} className="py-12 text-center text-text-2">
                <Target className="mx-auto mb-3 size-6 text-text-3" />
                <p className="text-sm font-medium text-foreground">No symbols in watchlist</p>
                <p className="mt-1 text-sm">Add symbols using the search above</p>
              </TableCell>
            </TableRow>
          ) : (
            watchlist.map((item) => (
              <TableRow
                key={item.id}
                data-state={
                  watchlistSelectedSymbols.has(`${item.symbol}:${item.exchange}`)
                    ? 'selected'
                    : undefined
                }
              >
                <TableCell className="max-md:py-2">
                  <Checkbox
                    checked={watchlistSelectedSymbols.has(`${item.symbol}:${item.exchange}`)}
                    onCheckedChange={() => {
                      setWatchlistSelectedSymbols((prev) => {
                        const next = new Set(prev)
                        const key = `${item.symbol}:${item.exchange}`
                        if (next.has(key)) next.delete(key)
                        else next.add(key)
                        return next
                      })
                    }}
                  />
                </TableCell>
                <TableCell className="font-mono font-medium max-md:py-2">
                  {item.symbol}
                  <span className="block text-xs font-normal text-text-3 sm:hidden">
                    ({item.exchange})
                  </span>
                </TableCell>
                <TableCell className="hidden sm:table-cell">
                  <Badge variant="outline" className="font-mono">
                    {item.exchange}
                  </Badge>
                </TableCell>
                <TableCell className="hidden font-mono text-text-2 md:table-cell">
                  {new Date(item.added_at).toLocaleDateString()}
                </TableCell>
                <TableCell className="max-md:py-1">
                  <div className="flex items-center justify-end gap-1">
                    <Button
                      variant="ghost"
                      size="icon-sm"
                      className="text-text-2 max-md:size-11"
                      asChild
                      title="View chart"
                      aria-label="View chart"
                    >
                      <Link
                        to={`/historify/charts/${item.symbol}?exchange=${item.exchange}&interval=D`}
                      >
                        <LineChart />
                      </Link>
                    </Button>
                    <Button
                      variant="ghost"
                      size="icon-sm"
                      className="text-loss hover:text-loss max-md:size-11"
                      onClick={() => removeFromWatchlist(item.symbol, item.exchange)}
                      title="Remove from watchlist"
                      aria-label={`Remove ${item.symbol} from watchlist`}
                    >
                      <X />
                    </Button>
                  </div>
                </TableCell>
              </TableRow>
            ))
          )}
        </TableBody>
      </Table>
    </ScrollArea>
  )

  // Render
  return (
    <div className="flex min-h-0 flex-1 flex-col bg-surface">
      {/* Header: the page's own title and account controls, then its band */}
      <header
        className={cn(
          'flex min-h-12 shrink-0 flex-wrap items-center gap-x-3 gap-y-1 border-b border-line bg-canvas px-3 py-1 xl:px-4',
          RULE
        )}
      >
        <h1 className="flex-auto text-base leading-6 font-semibold">Historify</h1>

        {/* Right Controls */}
        <div className="ml-auto flex items-center gap-1 md:gap-2">
          {/* Broker Badge */}
          {user?.broker && (
            <Badge variant="outline" className="font-mono">
              {user.broker.toUpperCase()}
            </Badge>
          )}

          {/* Mode Badge */}
          <Badge
            className={cn(MODE_PLATE, 'h-6 cursor-pointer px-2 hover:bg-ink/88')}
            onClick={handleModeToggle}
          >
            <span className="hidden sm:inline">
              {appMode === 'live' ? 'Live Mode' : 'Analyze Mode'}
            </span>
            <span className="sm:hidden">{appMode === 'live' ? 'Live' : 'Analyze'}</span>
          </Badge>

          {/* Mode Toggle Button */}
          <Button
            variant="ghost"
            size="icon"
            className="max-md:size-11"
            onClick={handleModeToggle}
            disabled={isTogglingMode}
            title={`Switch to ${appMode === 'live' ? 'Analyze' : 'Live'} mode`}
            aria-label={`Switch to ${appMode === 'live' ? 'Analyze' : 'Live'} mode`}
          >
            {isTogglingMode ? (
              <Loader2 className="animate-spin" />
            ) : appMode === 'live' ? (
              <Zap />
            ) : (
              <BarChart3 />
            )}
          </Button>

          {/* Theme Toggle */}
          <Button
            variant="ghost"
            size="icon"
            className="max-md:size-11"
            onClick={toggleMode}
            disabled={appMode !== 'live'}
            title={mode === 'light' ? 'Switch to dark mode' : 'Switch to light mode'}
            aria-label={mode === 'light' ? 'Switch to dark mode' : 'Switch to light mode'}
          >
            {mode === 'light' ? <Sun /> : <Moon />}
          </Button>

          {/* Dashboard Link */}
          <Link to="/dashboard">
            <Button variant="outline" className="max-md:h-11 max-sm:w-11 max-sm:px-0">
              <Home />
              <span className="hidden sm:inline">Dashboard</span>
            </Button>
          </Link>

          {/* Profile Menu */}
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button
                variant="ghost"
                size="icon"
                className="group rounded-full hover:bg-transparent active:bg-transparent data-[state=open]:bg-transparent max-md:size-11"
                aria-label="Open profile menu"
              >
                <span className="flex size-7 items-center justify-center rounded-full bg-ink text-xs leading-4 font-semibold text-on-ink uppercase outline-brand outline-offset-2 group-hover:bg-ink/88 group-data-[state=open]:outline-2">
                  {user?.username?.[0]?.toUpperCase() || 'O'}
                </span>
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-56">
              {profileMenuItems.map((item) => (
                <DropdownMenuItem
                  key={item.href}
                  onSelect={() => navigate(item.href)}
                  className="cursor-pointer"
                >
                  <item.icon className="size-4" />
                  {item.label}
                </DropdownMenuItem>
              ))}
              <DropdownMenuItem asChild>
                <a
                  href="https://docs.openalgo.in"
                  target="_blank"
                  rel="noopener noreferrer"
                  className="flex items-center gap-2"
                >
                  <BookOpen className="size-4" />
                  Docs
                </a>
              </DropdownMenuItem>
              <DropdownMenuSeparator />
              <DropdownMenuItem variant="destructive" onClick={() => setShowLogoutDialog(true)}>
                <LogOut className="size-4" />
                Logout
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </header>

      <LogoutConfirmDialog
        open={showLogoutDialog}
        onOpenChange={setShowLogoutDialog}
        onConfirm={handleLogout}
      />

      {/* Band: the sub-line, the stats and Charts */}
      <div
        className={cn(
          'flex min-h-12 shrink-0 items-center gap-3 border-b border-line px-3 py-1.5 md:gap-4 xl:px-4',
          RULE
        )}
      >
        <p className="shrink-0 text-sm leading-5 text-text-2 max-sm:hidden">
          Historical Data Management
        </p>
        <span aria-hidden="true" className="h-5 w-px shrink-0 bg-line max-sm:hidden" />

        {/* Stats */}
        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-5 gap-y-1">
          <span className="flex items-center gap-1.5">
            <HardDrive className="size-4 text-text-3" />
            <span className="font-mono text-sm font-medium">
              {stats.database_size_mb.toFixed(1)} MB
            </span>
          </span>
          <span className="flex items-center gap-1.5">
            <BarChart3 className="size-4 text-text-3" />
            <span className="font-mono text-sm font-medium">
              {stats.total_records.toLocaleString()}
            </span>
          </span>
          <span className="flex items-center gap-1.5">
            <TrendingUp className="size-4 text-text-3" />
            <span className="font-mono text-sm font-medium">{stats.total_symbols}</span>
          </span>
        </div>

        {/* Charts Link - navigates with first available symbol */}
        <Link
          to={
            watchlist.length > 0
              ? `/historify/charts/${watchlist[0].symbol}?exchange=${watchlist[0].exchange}&interval=D`
              : groupedCatalog.length > 0
                ? `/historify/charts/${groupedCatalog[0].symbol}?exchange=${groupedCatalog[0].exchange}&interval=D`
                : '/historify/charts'
          }
          className="shrink-0"
        >
          <Button variant="outline" className="max-md:h-11 max-sm:w-11 max-sm:px-0">
            <LineChart />
            <span className="hidden sm:inline">Charts</span>
          </Button>
        </Link>
      </div>

      {/* Main Content */}
      <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
        <Tabs
          value={activeTab}
          onValueChange={setActiveTab}
          className="flex min-h-0 flex-1 flex-col gap-0"
        >
          {/* Tab Navigation - Scrollable on mobile */}
          <div
            className={cn(
              'shrink-0 overflow-x-auto border-b border-line px-1 [scrollbar-width:none] xl:px-2',
              RULE
            )}
          >
            <TabsList className="h-10 w-max border-b-0 max-md:h-11">
              <TabsTrigger value="watchlist" className="flex-none">
                <Target />
                <span className="hidden sm:inline">Watchlist</span>
                <span className="sm:hidden">Watch</span>
                {watchlist.length > 0 && <Badge variant="count">{watchlist.length}</Badge>}
              </TabsTrigger>
              <TabsTrigger value="scheduler" className="flex-none">
                <RefreshCw />
                <span className="hidden sm:inline">Scheduler</span>
                <span className="sm:hidden">Sched</span>
                {schedules.filter((s) => s.is_enabled && !s.is_paused).length > 0 && (
                  <Badge variant="count" className="bg-profit-soft text-profit">
                    {schedules.filter((s) => s.is_enabled && !s.is_paused).length}
                  </Badge>
                )}
              </TabsTrigger>
              <TabsTrigger value="jobs" className="flex-none">
                <DownloadCloud />
                <span className="hidden sm:inline">Download Jobs</span>
                <span className="sm:hidden">Jobs</span>
                {jobs.filter((j) => j.status === 'running' || j.status === 'paused').length > 0 && (
                  <Badge variant="count" className="bg-info/16 text-info">
                    {jobs.filter((j) => j.status === 'running' || j.status === 'paused').length}
                  </Badge>
                )}
              </TabsTrigger>
              <TabsTrigger value="catalog" className="flex-none">
                <Database />
                <span className="hidden sm:inline">Export/Import</span>
                <span className="sm:hidden">Export</span>
              </TabsTrigger>
            </TabsList>
          </div>

          {/* Tab Content */}
          <div className="min-h-0 flex-1 overflow-hidden">
            {/* Export/Import Tab */}
            <TabsContent
              value="catalog"
              className="m-0 flex h-full min-h-0 flex-col overflow-auto md:overflow-hidden"
            >
              {/* Quick Add Symbol */}
              <div className={cn('shrink-0 border-b border-line px-3 py-2.5 xl:px-4', RULE)}>
                <div className="flex flex-col gap-2 md:flex-row md:items-center">
                  <div className="relative md:w-[340px]" ref={searchContainerRef}>
                    <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-text-3" />
                    <Input
                      placeholder="Quick add symbol to watchlist..."
                      value={newSymbol}
                      onChange={(e) => setNewSymbol(e.target.value.toUpperCase())}
                      className="pl-8 max-md:h-11"
                    />
                    {showSearchResults && searchResults.length > 0 && (
                      <SymbolSuggestions
                        results={searchResults}
                        onPick={(result) => {
                          setNewSymbol(result.symbol)
                          setNewExchange(result.exchange)
                          setShowSearchResults(false)
                        }}
                        selectedKeys={selectedSearchKeys}
                        onToggleKey={toggleSearchKey}
                        onAddSelected={handleAddSelectedSearch}
                        isAddingSelected={isAddingSelected}
                      />
                    )}
                  </div>
                  <div className="grid grid-cols-[minmax(0,1fr)_auto_auto] gap-2 md:flex">

                    <Select value={newExchange} onValueChange={setNewExchange}>
                      <SelectTrigger className="w-full font-mono max-md:data-[size=default]:h-11 md:w-28">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        {exchanges.map((ex) => (
                          <SelectItem key={ex} value={ex} className="font-mono">
                            {ex}
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                    <Button onClick={addToWatchlist} className="max-md:h-11">
                      <Plus />
                      Add to Watchlist
                    </Button>
                    <Button
                      variant="outline"
                      onClick={() => setBulkAddDialogOpen(true)}
                      className="max-md:h-11"
                    >
                      <ListPlus />
                      Bulk
                    </Button>
                  </div>
                </div>
              </div>

              {/* Filters */}
              <div className={cn('shrink-0 border-b border-line px-3 py-2.5 xl:px-4', RULE)}>
                <div className="grid grid-cols-2 gap-2 md:flex md:items-center">
                  <div className="relative col-span-2 md:w-60">
                    <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-text-3" />
                    <Input
                      placeholder="Filter symbols..."
                      value={catalogFilter.search}
                      onChange={(e) =>
                        setCatalogFilter((prev) => ({ ...prev, search: e.target.value }))
                      }
                      className="pl-8 max-md:h-11"
                    />
                  </div>
                  <Select
                    value={catalogFilter.exchange || '__all__'}
                    onValueChange={(v) => setCatalogFilter((prev) => ({ ...prev, exchange: v }))}
                  >
                    <SelectTrigger className="w-full max-md:data-[size=default]:h-11 md:w-32">
                      <SelectValue placeholder="Exchange" />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="__all__">All</SelectItem>
                      {exchanges.map((ex) => (
                        <SelectItem key={ex} value={ex} className="font-mono">
                          {ex}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <Select
                    value={catalogFilter.interval || '__all__'}
                    onValueChange={(v) => setCatalogFilter((prev) => ({ ...prev, interval: v }))}
                  >
                    <SelectTrigger
                      className="w-full max-md:data-[size=default]:h-11 md:w-36"
                      title="Filter symbols that have this interval"
                    >
                      <SelectValue placeholder="Has Interval" />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="__all__">All Intervals</SelectItem>
                      {(historifyIntervals?.storage_intervals || ['1m', 'D']).map((int) => (
                        <SelectItem key={int} value={int}>
                          Has {int}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <div className="col-span-2 flex flex-wrap gap-2 max-md:grid max-md:grid-cols-2 md:ml-auto">
                    {catalogSelectedSymbols.size > 0 && (
                      <Button
                        variant="danger-outline"
                        onClick={() => setBulkDeleteDialogOpen(true)}
                        className="max-md:col-span-2 max-md:h-11"
                      >
                        <Trash2 />
                        Delete ({catalogSelectedSymbols.size})
                      </Button>
                    )}
                    <Button
                      variant="outline"
                      onClick={() => setExportDialogOpen(true)}
                      disabled={catalog.length === 0}
                      className="max-md:h-11"
                    >
                      <FileDown />
                      Export
                    </Button>
                    <Button
                      variant="outline"
                      onClick={() => setUploadDialogOpen(true)}
                      className="max-md:h-11"
                    >
                      <Upload />
                      Import
                    </Button>
                  </div>
                </div>
              </div>

              {/* Catalog Table - Grouped by Symbol */}
              <ScrollArea className="md:min-h-0 md:flex-1">
                <Table className="md:[&_td]:py-0.5">
                  <TableHeader>
                    <TableRow className="hover:bg-transparent">
                      <TableHead className="w-10">
                        <Checkbox
                          checked={
                            catalogSelectedSymbols.size === filteredGroupedCatalog.length &&
                            filteredGroupedCatalog.length > 0
                          }
                          onCheckedChange={(checked) => {
                            if (checked) {
                              setCatalogSelectedSymbols(
                                new Set(
                                  filteredGroupedCatalog.map((c) => `${c.symbol}:${c.exchange}`)
                                )
                              )
                            } else {
                              setCatalogSelectedSymbols(new Set())
                            }
                          }}
                        />
                      </TableHead>
                      <TableHead>Symbol</TableHead>
                      <TableHead className="hidden sm:table-cell">Exchange</TableHead>
                      <TableHead className="hidden sm:table-cell">Available Intervals</TableHead>
                      <TableHead className="text-right hidden sm:table-cell">
                        Total Records
                      </TableHead>
                      <TableHead className="hidden md:table-cell">Date Range</TableHead>
                      <TableHead className="w-20"></TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {filteredGroupedCatalog.length === 0 ? (
                      <TableRow className="hover:bg-transparent">
                        <TableCell colSpan={7} className="py-8 text-center text-text-2">
                          No data available. Add symbols to watchlist and download data.
                        </TableCell>
                      </TableRow>
                    ) : (
                      filteredGroupedCatalog.map((item) => {
                        const intervalChips = (
                          <div className="flex flex-wrap gap-1">
                            {item.intervals.map((int) => (
                              <Badge
                                key={int.interval}
                                variant={
                                  int.interval === '1m'
                                    ? 'default'
                                    : int.interval === 'D'
                                      ? 'secondary'
                                      : 'outline'
                                }
                                className="h-6 cursor-pointer px-2 font-mono hover:opacity-88 max-md:h-8"
                                title={`${int.record_count.toLocaleString()} records (${int.first_date} - ${int.last_date})`}
                                onClick={() => {
                                  // Navigate to charts with this interval
                                  window.location.href = `/historify/charts/${item.symbol}?exchange=${item.exchange}&interval=${int.interval}`
                                }}
                              >
                                {int.interval}
                                <span className="ml-1 opacity-70">
                                  {int.record_count > 1000
                                    ? `${Math.round(int.record_count / 1000)}k`
                                    : int.record_count}
                                </span>
                              </Badge>
                            ))}
                          </div>
                        )
                        return (
                          <TableRow
                            key={`${item.symbol}-${item.exchange}`}
                            data-state={
                              catalogSelectedSymbols.has(`${item.symbol}:${item.exchange}`)
                                ? 'selected'
                                : undefined
                            }
                          >
                            <TableCell>
                              <Checkbox
                                checked={catalogSelectedSymbols.has(
                                  `${item.symbol}:${item.exchange}`
                                )}
                                onCheckedChange={() =>
                                  toggleCatalogSymbol(item.symbol, item.exchange)
                                }
                              />
                            </TableCell>
                            {/* Below 640 the intervals stack under the symbol, so the row
                              actions stay in view. */}
                            <TableCell className="font-mono font-medium max-sm:whitespace-normal">
                              <div className="[overflow-wrap:anywhere]">
                                {item.symbol}
                                <span className="block text-xs font-normal text-text-3 sm:hidden">
                                  ({item.exchange})
                                </span>
                              </div>
                              <div className="mt-1.5 font-normal sm:hidden">{intervalChips}</div>
                            </TableCell>
                            <TableCell className="hidden sm:table-cell">
                              <Badge variant="outline" className="font-mono">
                                {item.exchange}
                              </Badge>
                            </TableCell>
                            <TableCell className="hidden sm:table-cell">{intervalChips}</TableCell>
                            <TableCell className="text-right font-mono hidden sm:table-cell">
                              {item.total_records.toLocaleString()}
                            </TableCell>
                            <TableCell className="hidden font-mono whitespace-normal text-text-2 md:table-cell">
                              {item.earliest_date} - {item.latest_date}
                            </TableCell>
                            <TableCell>
                              <div className="flex justify-end gap-1">
                                <Button
                                  variant="ghost"
                                  size="icon-sm"
                                  className="text-text-2 max-md:size-11"
                                  asChild
                                  aria-label={`View ${item.symbol} chart`}
                                >
                                  <Link
                                    to={`/historify/charts/${item.symbol}?exchange=${item.exchange}&interval=${item.intervals[0]?.interval || 'D'}`}
                                  >
                                    <LineChart />
                                  </Link>
                                </Button>
                                <Button
                                  variant="ghost"
                                  size="icon-sm"
                                  className="text-loss hover:text-loss max-md:size-11"
                                  onClick={() => {
                                    setDeleteTarget({
                                      symbol: item.symbol,
                                      exchange: item.exchange,
                                    })
                                    setDeleteDialogOpen(true)
                                  }}
                                  aria-label={`Delete ${item.symbol} from watchlist`}
                                >
                                  <Trash2 />
                                </Button>
                              </div>
                            </TableCell>
                          </TableRow>
                        )
                      })
                    )}
                  </TableBody>
                </Table>
              </ScrollArea>
            </TabsContent>

            {/* Watchlist Tab - Two Column Layout from 768. A phone stacks the add row,
                the settings, the symbols, then the download bar pinned last. The
                scroll padding keeps a focused row clear of that bar. */}
            <TabsContent
              value="watchlist"
              className="m-0 h-full overflow-auto max-md:scroll-pb-18 md:overflow-hidden"
            >
              {phone ? (
                <div className="flex min-h-full flex-col">
                  {watchlistAddRow}
                  {watchlistSettings}
                  {watchlistHeader}
                  {watchlistTable}
                  {watchlistDownload}
                </div>
              ) : (
                <div className="grid h-full grid-cols-[320px_minmax(0,1fr)] xl:grid-cols-[300px_minmax(0,1fr)]">
                  {/* Left Column - Download Settings */}
                  <div
                    className={cn('flex min-h-0 flex-col overflow-auto border-r border-line', RULE)}
                  >
                    {watchlistSettings}
                    {watchlistDownload}
                  </div>

                  {/* Right Column - Symbol List */}
                  <div className="flex min-h-0 flex-col">
                    {watchlistHeader}
                    {watchlistAddRow}
                    {watchlistTable}
                  </div>
                </div>
              )}
            </TabsContent>

            {/* Download Jobs Tab */}
            <TabsContent value="jobs" className="m-0 flex h-full min-h-0 flex-col overflow-hidden">
              {/* Jobs List */}
              <div
                className={cn(
                  'flex min-h-11 shrink-0 items-center justify-between gap-2 border-b border-line px-3 py-1.5 xl:px-4',
                  RULE
                )}
              >
                <h2 className="text-sm leading-5 font-semibold">Download Jobs</h2>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={loadJobs}
                  disabled={jobsLoading}
                  className="max-md:h-11 max-md:text-sm"
                >
                  <RefreshCw className={cn(jobsLoading && 'animate-spin')} />
                  Refresh
                </Button>
              </div>
              <ScrollArea className="min-h-0 flex-1">
                {jobs.length === 0 ? (
                  <div className="px-3 py-12 text-center text-text-2">
                    <DownloadCloud className="mx-auto mb-3 size-6 text-text-3" />
                    <p className="text-sm font-medium text-foreground">No download jobs yet</p>
                    <p className="mt-1 text-sm">Start a download from the Watchlist tab</p>
                  </div>
                ) : (
                  <div className="divide-y divide-line md:grid md:grid-cols-[minmax(0,1fr)_11rem_10rem_auto] md:gap-x-4 xl:grid-cols-[minmax(0,17rem)_12rem_10rem_minmax(0,1fr)_auto] [&>*]:[--tw-border-style:var(--rule-style)]">
                    {jobs.map((job) => {
                      const progress = jobProgress[job.id]
                      const percent =
                        progress?.percent ||
                        (job.total_symbols > 0
                          ? Math.round((job.completed_symbols / job.total_symbols) * 100)
                          : 0)
                      const progressBlock =
                        job.status === 'running' || job.status === 'paused' ? (
                          <>
                            <Progress value={percent} tone="accent" />
                            {progress && (
                              <div className="mt-1 text-xs text-text-2">
                                Downloading: {progress.symbol} ({percent}%)
                              </div>
                            )}
                          </>
                        ) : null

                      // One line per job from 768: the job, its status, the counts,
                      // the progress (its own column from 1280, a line under the row
                      // before that) and the actions. A phone stacks them. The list
                      // owns the column tracks and each row is a subgrid of them, so
                      // status and counts line up however many actions a row has.
                      return (
                        <div
                          key={job.id}
                          className="flex flex-col gap-2 px-3 py-3 transition-colors hover:bg-raised/60 md:col-span-full md:grid md:grid-cols-subgrid md:items-center md:gap-x-4 xl:px-4"
                        >
                          <div className="min-w-0">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="font-mono text-sm font-medium [overflow-wrap:anywhere]">
                                Job {job.id}
                              </span>
                              <Badge variant="outline" className="font-mono">
                                {job.job_type}
                              </Badge>
                            </div>
                            <div className="mt-0.5 font-mono text-xs leading-4 text-text-2">
                              {job.interval} | {job.start_date} to {job.end_date}
                            </div>
                          </div>

                          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 md:contents">
                            <Badge variant={jobStatusPill(job.status)} className="font-mono">
                              {job.status}
                            </Badge>
                            <div className="flex items-center gap-3 text-sm">
                              <span className="flex items-center gap-1 font-mono">
                                <CheckCircle className="size-3.5 text-profit" />
                                {job.completed_symbols}
                              </span>
                              {job.failed_symbols > 0 && (
                                <span className="flex items-center gap-1 font-mono text-loss">
                                  <XCircle className="size-3.5" />
                                  {job.failed_symbols}
                                </span>
                              )}
                              <span className="font-mono text-xs text-text-3">
                                / {job.total_symbols} total
                              </span>
                            </div>
                          </div>

                          <div className="min-w-0 max-md:empty:hidden md:max-xl:hidden xl:max-w-80">
                            {progressBlock}
                          </div>

                          {/* Job Actions */}
                          <div className="flex items-center gap-2 md:justify-end">
                            {job.status === 'running' && (
                              <>
                                <Button
                                  variant="outline"
                                  size="sm"
                                  onClick={() => pauseJob(job.id)}
                                  className="max-md:size-11"
                                  aria-label="Pause"
                                >
                                  <Pause />
                                </Button>
                                <Button
                                  variant="danger-outline"
                                  size="sm"
                                  onClick={() => cancelJob(job.id)}
                                  className="max-md:size-11"
                                  aria-label="Cancel"
                                >
                                  <Square />
                                </Button>
                              </>
                            )}
                            {job.status === 'paused' && (
                              <>
                                <Button
                                  variant="outline"
                                  size="sm"
                                  onClick={() => resumeJob(job.id)}
                                  className="max-md:size-11"
                                  aria-label="Resume"
                                >
                                  <Play />
                                </Button>
                                <Button
                                  variant="danger-outline"
                                  size="sm"
                                  onClick={() => cancelJob(job.id)}
                                  className="max-md:size-11"
                                  aria-label="Cancel"
                                >
                                  <Square />
                                </Button>
                              </>
                            )}
                            {(job.status === 'completed_with_errors' || job.status === 'failed') &&
                              job.failed_symbols > 0 && (
                                <Button
                                  variant="outline"
                                  size="sm"
                                  onClick={() => retryJob(job.id)}
                                  className="max-md:h-11 max-md:text-sm"
                                >
                                  <RefreshCw />
                                  Retry
                                </Button>
                              )}
                            {job.status !== 'running' && job.status !== 'paused' && (
                              <Button
                                variant="ghost"
                                size="sm"
                                className="text-loss hover:text-loss max-md:size-11"
                                onClick={() => deleteJob(job.id)}
                                aria-label="Delete"
                              >
                                <Trash2 />
                              </Button>
                            )}
                          </div>

                          {progressBlock && (
                            <div className="hidden min-w-0 md:col-span-full md:max-xl:block">
                              {progressBlock}
                            </div>
                          )}
                        </div>
                      )
                    })}
                  </div>
                )}
              </ScrollArea>
            </TabsContent>

            {/* Scheduler Tab */}
            <TabsContent value="scheduler" className="m-0 h-full overflow-auto">
              {/* Header with Create button */}
              <div
                className={cn(
                  'flex items-center justify-between gap-3 border-b border-line px-3 py-2.5 xl:px-4',
                  RULE
                )}
              >
                <div className="min-w-0">
                  <h2 className="text-base leading-6 font-semibold">Scheduled Downloads</h2>
                  <p className="text-xs leading-4 text-text-2">
                    Automate data downloads on a schedule
                  </p>
                </div>
                <Button onClick={() => openScheduleDialog()} className="shrink-0 max-md:h-11">
                  <Plus />
                  Create Schedule
                </Button>
              </div>

              {/* Schedules List */}
              {schedulesLoading ? (
                <div className="flex items-center justify-center py-12">
                  <Loader2 className="size-6 animate-spin text-text-2" />
                </div>
              ) : schedules.length === 0 ? (
                <div className="px-3 py-12 text-center text-text-2">
                  <RefreshCw className="mx-auto mb-3 size-6 text-text-3" />
                  <p className="text-sm font-medium text-foreground">No schedules created yet</p>
                  <p className="text-sm">Create a schedule to automate data downloads</p>
                </div>
              ) : (
                <div
                  className={cn(
                    'divide-y divide-line border-b border-line [&>*]:[--tw-border-style:var(--rule-style)]',
                    RULE
                  )}
                >
                  {schedules.map((schedule) => (
                    <div key={schedule.id} className="px-3 py-3 xl:px-4">
                      <div className="flex flex-col items-start justify-between gap-2 md:flex-row">
                        <div className="min-w-0 flex-1">
                          <div className="mb-1 flex flex-wrap items-center gap-2">
                            <h3 className="text-sm font-semibold">{schedule.name}</h3>
                            {getScheduleStatusBadge(schedule)}
                            <Badge variant="outline">
                              {schedule.data_interval === '1m' ? '1 Min' : 'Daily'}
                            </Badge>
                          </div>
                          <p className="text-sm text-text-2">
                            {formatScheduleFrequency(schedule)}
                            {schedule.description && ` - ${schedule.description}`}
                          </p>
                          <div className="mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-1 font-mono text-xs text-text-3">
                            {schedule.next_run_at && (
                              <span>Next: {new Date(schedule.next_run_at).toLocaleString()}</span>
                            )}
                            {schedule.last_run_at && (
                              <span>Last: {new Date(schedule.last_run_at).toLocaleString()}</span>
                            )}
                            <span>
                              Runs: {schedule.total_runs} ({schedule.successful_runs} ok,{' '}
                              {schedule.failed_runs} failed)
                            </span>
                          </div>
                        </div>
                        <div className="flex items-center gap-1 max-md:-ml-2">
                          {/* Enable/Disable Toggle */}
                          <Switch
                            checked={schedule.is_enabled}
                            onCheckedChange={() => handleToggleScheduleEnabled(schedule)}
                            title={schedule.is_enabled ? 'Disable schedule' : 'Enable schedule'}
                            className="mx-2"
                          />
                          {/* Pause/Resume */}
                          {schedule.is_enabled && (
                            <Button
                              variant="ghost"
                              size="icon"
                              className="text-text-2 max-md:size-11"
                              onClick={() => handlePauseResumeSchedule(schedule)}
                              title={schedule.is_paused ? 'Resume' : 'Pause'}
                              aria-label={schedule.is_paused ? 'Resume schedule' : 'Pause schedule'}
                            >
                              {schedule.is_paused ? <Play /> : <Pause />}
                            </Button>
                          )}
                          {/* Trigger Now */}
                          <Button
                            variant="ghost"
                            size="icon"
                            className="text-text-2 max-md:size-11"
                            onClick={() => handleTriggerSchedule(schedule.id)}
                            disabled={!schedule.is_enabled || schedule.status === 'running'}
                            title="Run now"
                            aria-label="Run schedule now"
                          >
                            <Zap />
                          </Button>
                          {/* Edit */}
                          <Button
                            variant="ghost"
                            size="icon"
                            className="text-text-2 max-md:size-11"
                            onClick={() => openScheduleDialog(schedule)}
                            title="Edit"
                            aria-label="Edit schedule"
                          >
                            <Settings />
                          </Button>
                          {/* View History */}
                          <Button
                            variant="ghost"
                            size="icon"
                            className={cn(
                              'text-text-2 max-md:size-11',
                              expandedSchedule === schedule.id && 'bg-pressed text-foreground'
                            )}
                            onClick={() => {
                              if (expandedSchedule === schedule.id) {
                                setExpandedSchedule(null)
                              } else {
                                setExpandedSchedule(schedule.id)
                                loadScheduleExecutions(schedule.id)
                              }
                            }}
                            title="View history"
                            aria-label={
                              expandedSchedule === schedule.id
                                ? 'Collapse schedule details'
                                : 'Expand schedule details'
                            }
                          >
                            {expandedSchedule === schedule.id ? <X /> : <BarChart3 />}
                          </Button>
                          {/* Delete */}
                          <Button
                            variant="ghost"
                            size="icon"
                            className="text-loss hover:text-loss max-md:size-11"
                            onClick={() => handleDeleteSchedule(schedule.id)}
                            title="Delete"
                            aria-label="Delete schedule"
                          >
                            <Trash2 />
                          </Button>
                        </div>
                      </div>

                      {/* Execution History (expandable) */}
                      {expandedSchedule === schedule.id && (
                        <div className="mt-3">
                          <h4 className="mb-2 text-xs leading-4 font-medium tracking-[0.06em] text-text-3 uppercase">
                            Recent Executions
                          </h4>
                          {!scheduleExecutions[schedule.id] ||
                          scheduleExecutions[schedule.id].length === 0 ? (
                            <p className="text-sm text-text-2">No executions yet</p>
                          ) : (
                            <>
                              {/* A phone lists each run: the time and status, then the counts and any error. */}
                              <ul
                                className={cn(
                                  'divide-y divide-line rounded-md border border-line md:hidden [&>*]:[--tw-border-style:var(--rule-style)]',
                                  RULE
                                )}
                              >
                                {scheduleExecutions[schedule.id].map((exec) => (
                                  <li key={exec.id} className="space-y-0.5 px-3 py-2">
                                    <div className="flex items-center justify-between gap-3">
                                      <span className="font-mono text-sm">
                                        {new Date(exec.started_at).toLocaleString()}
                                      </span>
                                      <Badge
                                        variant={jobStatusPill(exec.status)}
                                        className="font-mono"
                                      >
                                        {exec.status}
                                      </Badge>
                                    </div>
                                    <div className="flex flex-wrap gap-x-4 text-sm text-text-2">
                                      <span>
                                        Symbols{' '}
                                        <span className="font-mono text-foreground">
                                          {exec.symbols_success}/{exec.symbols_processed}
                                        </span>
                                        {exec.symbols_failed > 0 && (
                                          <span className="ml-1 font-mono text-loss">
                                            ({exec.symbols_failed} failed)
                                          </span>
                                        )}
                                      </span>
                                      <span>
                                        Records{' '}
                                        <span className="font-mono text-foreground">
                                          {exec.records_downloaded.toLocaleString()}
                                        </span>
                                      </span>
                                    </div>
                                    {exec.error_message && (
                                      <p className="text-sm text-loss [overflow-wrap:anywhere]">
                                        {exec.error_message}
                                      </p>
                                    )}
                                  </li>
                                ))}
                              </ul>
                              <div
                                className={cn(
                                  'overflow-x-auto rounded-md border border-line max-md:hidden',
                                  RULE
                                )}
                              >
                                <Table>
                                  <TableHeader>
                                    <TableRow className="hover:bg-transparent">
                                      <TableHead>Time</TableHead>
                                      <TableHead>Status</TableHead>
                                      <TableHead className="text-right">Symbols</TableHead>
                                      <TableHead className="text-right">Records</TableHead>
                                      <TableHead>Error</TableHead>
                                    </TableRow>
                                  </TableHeader>
                                  <TableBody>
                                    {scheduleExecutions[schedule.id].map((exec) => (
                                      <TableRow key={exec.id}>
                                        <TableCell className="font-mono">
                                          {new Date(exec.started_at).toLocaleString()}
                                        </TableCell>
                                        <TableCell>
                                          <Badge
                                            variant={jobStatusPill(exec.status)}
                                            className="font-mono"
                                          >
                                            {exec.status}
                                          </Badge>
                                        </TableCell>
                                        <TableCell className="text-right font-mono">
                                          {exec.symbols_success}/{exec.symbols_processed}
                                          {exec.symbols_failed > 0 && (
                                            <span className="ml-1 text-loss">
                                              ({exec.symbols_failed} failed)
                                            </span>
                                          )}
                                        </TableCell>
                                        <TableCell className="text-right font-mono">
                                          {exec.records_downloaded.toLocaleString()}
                                        </TableCell>
                                        <TableCell className="max-w-[200px] whitespace-normal text-loss [overflow-wrap:anywhere]">
                                          {exec.error_message}
                                        </TableCell>
                                      </TableRow>
                                    ))}
                                  </TableBody>
                                </Table>
                              </div>
                            </>
                          )}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </TabsContent>
          </div>
        </Tabs>
      </div>

      {/* Schedule Dialog */}
      <Dialog
        open={scheduleDialogOpen}
        onOpenChange={(open) => {
          setScheduleDialogOpen(open)
          if (!open) resetScheduleForm()
        }}
      >
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>{editingSchedule ? 'Edit Schedule' : 'Create Schedule'}</DialogTitle>
            <DialogDescription>
              {editingSchedule
                ? 'Update schedule configuration'
                : 'Set up automated data downloads'}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-4">
            <div>
              <Label>Name</Label>
              <Input
                value={scheduleName}
                onChange={(e) => setScheduleName(e.target.value)}
                placeholder="Daily Watchlist Update"
                className="mt-1 max-md:h-11"
              />
            </div>
            <div>
              <Label>Description (optional)</Label>
              <Input
                value={scheduleDescription}
                onChange={(e) => setScheduleDescription(e.target.value)}
                placeholder="Downloads daily data for all watchlist symbols"
                className="mt-1 max-md:h-11"
              />
            </div>
            <div className="grid grid-cols-2 gap-4">
              <div>
                <Label>Schedule Type</Label>
                <Select
                  value={scheduleType}
                  onValueChange={(v) => setScheduleType(v as 'interval' | 'daily')}
                >
                  <SelectTrigger className="mt-1 max-md:data-[size=default]:h-11">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="interval">Interval</SelectItem>
                    <SelectItem value="daily">Daily</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <div>
                <Label>Data Interval</Label>
                <Select
                  value={scheduleDataInterval}
                  onValueChange={(v) => setScheduleDataInterval(v as '1m' | 'D')}
                >
                  <SelectTrigger className="mt-1 max-md:data-[size=default]:h-11">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="1m">1 Minute</SelectItem>
                    <SelectItem value="D">Daily</SelectItem>
                  </SelectContent>
                </Select>
              </div>
            </div>

            {scheduleType === 'interval' ? (
              <div className="grid grid-cols-2 gap-4">
                <div>
                  <Label>Every</Label>
                  <Select
                    value={String(scheduleIntervalValue)}
                    onValueChange={(v) => setScheduleIntervalValue(parseInt(v, 10))}
                  >
                    <SelectTrigger className="mt-1 max-md:data-[size=default]:h-11">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="1">1</SelectItem>
                      <SelectItem value="5">5</SelectItem>
                      <SelectItem value="15">15</SelectItem>
                      <SelectItem value="30">30</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                <div>
                  <Label>Unit</Label>
                  <Select
                    value={scheduleIntervalUnit}
                    onValueChange={(v) => setScheduleIntervalUnit(v as 'minutes' | 'hours')}
                  >
                    <SelectTrigger className="mt-1 max-md:data-[size=default]:h-11">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="minutes">Minutes</SelectItem>
                      <SelectItem value="hours">Hours</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
              </div>
            ) : (
              <div>
                <Label>Time of Day (IST)</Label>
                <div className="flex gap-2 mt-1">
                  <Select
                    value={(() => {
                      const [h] = scheduleTimeOfDay.split(':').map(Number)
                      const hour12 = h === 0 ? 12 : h > 12 ? h - 12 : h
                      return hour12.toString()
                    })()}
                    onValueChange={(v) => {
                      const [h, m] = scheduleTimeOfDay.split(':').map(Number)
                      const isPM = h >= 12
                      let newHour = parseInt(v, 10)
                      if (isPM) {
                        newHour = newHour === 12 ? 12 : newHour + 12
                      } else {
                        newHour = newHour === 12 ? 0 : newHour
                      }
                      setScheduleTimeOfDay(
                        `${newHour.toString().padStart(2, '0')}:${m.toString().padStart(2, '0')}`
                      )
                    }}
                  >
                    <SelectTrigger className="w-20 max-md:data-[size=default]:h-11">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {[12, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11].map((h) => (
                        <SelectItem key={h} value={h.toString()}>
                          {h}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <span className="flex items-center">:</span>
                  <Select
                    value={scheduleTimeOfDay.split(':')[1] || '00'}
                    onValueChange={(v) => {
                      const [h] = scheduleTimeOfDay.split(':').map(Number)
                      setScheduleTimeOfDay(`${h.toString().padStart(2, '0')}:${v}`)
                    }}
                  >
                    <SelectTrigger className="w-20 max-md:data-[size=default]:h-11">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {['00', '15', '30', '45'].map((m) => (
                        <SelectItem key={m} value={m}>
                          {m}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <Select
                    value={parseInt(scheduleTimeOfDay.split(':')[0], 10) >= 12 ? 'PM' : 'AM'}
                    onValueChange={(v) => {
                      const [h, m] = scheduleTimeOfDay.split(':').map(Number)
                      const hour12 = h === 0 ? 12 : h > 12 ? h - 12 : h
                      let newHour: number
                      if (v === 'PM') {
                        newHour = hour12 === 12 ? 12 : hour12 + 12
                      } else {
                        newHour = hour12 === 12 ? 0 : hour12
                      }
                      setScheduleTimeOfDay(
                        `${newHour.toString().padStart(2, '0')}:${m.toString().padStart(2, '0')}`
                      )
                    }}
                  >
                    <SelectTrigger className="w-20 max-md:data-[size=default]:h-11">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="AM">AM</SelectItem>
                      <SelectItem value="PM">PM</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
              </div>
            )}

            <div>
              <Label>Lookback Days</Label>
              <Input
                type="number"
                min="1"
                max="30"
                value={scheduleLookbackDays}
                onChange={(e) => setScheduleLookbackDays(parseInt(e.target.value, 10) || 1)}
                className="mt-1 max-md:h-11"
              />
              <p className="text-xs text-text-2 mt-1">
                Incremental download from watchlist. Lookback used only for new symbols.
              </p>
            </div>
          </div>
          <DialogFooter>
            <Button
              variant="outline"
              onClick={() => {
                setScheduleDialogOpen(false)
                resetScheduleForm()
              }}
              className="max-md:h-11"
            >
              Cancel
            </Button>
            <Button
              onClick={handleCreateOrUpdateSchedule}
              disabled={isCreatingSchedule}
              className="max-md:h-11"
            >
              {isCreatingSchedule && <Loader2 className="h-4 w-4 animate-spin mr-1" />}
              {editingSchedule ? 'Update' : 'Create'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Bulk Add Dialog */}
      <Dialog
        open={bulkAddDialogOpen}
        onOpenChange={(open) => {
          setBulkAddDialogOpen(open)
          if (!open) setBulkAddFailures([])
        }}
      >
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>Bulk Add Symbols</DialogTitle>
            <DialogDescription>
              Add multiple symbols at once. One per line: SYMBOL,EXCHANGE
            </DialogDescription>
          </DialogHeader>
          <Textarea
            placeholder="RELIANCE,NSE
M&M,NSE
BAJAJ-AUTO,NSE
NIFTY24DEC25000CE,NFO"
            value={bulkAddText}
            onChange={(e) => setBulkAddText(e.target.value)}
            rows={8}
          />
          {bulkAddFailures.length > 0 && (
            <div className="rounded-md border border-loss/40 bg-loss-soft p-3 text-sm">
              <p className="font-medium text-loss">
                {bulkAddFailures.length} symbol{bulkAddFailures.length === 1 ? ' was' : 's were'}{' '}
                not added. Correct them above and add again.
              </p>
              <ul className="mt-2 max-h-32 space-y-1 overflow-y-auto text-text-2">
                {bulkAddFailures.map((f) => (
                  <li key={`${f.symbol}:${f.exchange}`}>
                    <span className="font-mono text-foreground">
                      {f.symbol},{f.exchange}
                    </span>
                    : {f.error}
                  </li>
                ))}
              </ul>
            </div>
          )}
          <DialogFooter>
            <Button
              variant="outline"
              onClick={() => {
                setBulkAddDialogOpen(false)
                setBulkAddFailures([])
              }}
              className="max-md:h-11"
            >
              Cancel
            </Button>
            <Button onClick={handleBulkAdd} disabled={isBulkAdding} className="max-md:h-11">
              {isBulkAdding && <Loader2 className="h-4 w-4 animate-spin mr-1" />}
              Add Symbols
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Upload Dialog */}
      <Dialog open={uploadDialogOpen} onOpenChange={setUploadDialogOpen}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>Import Data</DialogTitle>
            <DialogDescription>Upload a CSV or Parquet file with OHLCV data</DialogDescription>
          </DialogHeader>
          <div className="space-y-4">
            <div>
              <Label>Symbol</Label>
              <Input
                value={uploadSymbol}
                onChange={(e) => setUploadSymbol(e.target.value.toUpperCase())}
                placeholder="RELIANCE"
                className="mt-1 max-md:h-11"
              />
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <Label>Exchange</Label>
                <Select value={uploadExchange} onValueChange={setUploadExchange}>
                  <SelectTrigger className="mt-1 max-md:data-[size=default]:h-11">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {exchanges.map((ex) => (
                      <SelectItem key={ex} value={ex}>
                        {ex}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div>
                <Label>Interval</Label>
                <Select value={uploadInterval} onValueChange={setUploadInterval}>
                  <SelectTrigger className="mt-1 max-md:data-[size=default]:h-11">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {(historifyIntervals?.storage_intervals || ['1m', 'D']).map((int) => (
                      <SelectItem key={int} value={int}>
                        {int === '1m' ? '1 Minute' : int === 'D' ? 'Daily' : int}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <p className="text-xs text-text-2 mt-1">Only 1min and Daily data can be stored</p>
              </div>
            </div>
            <div>
              <Label>Data File</Label>
              <Input
                ref={fileInputRef}
                type="file"
                accept=".csv,.parquet"
                onChange={handleFileChange}
                className="mt-1 max-md:h-11"
              />
              {uploadFile && (
                <p className="text-sm text-text-2 mt-1">Selected: {uploadFile.name}</p>
              )}
              <p className="text-xs text-text-2 mt-2">
                Download sample:{' '}
                <a href="/historify/api/sample/csv" className="text-brand hover:underline">
                  CSV
                </a>
                {' | '}
                <a href="/historify/api/sample/parquet" className="text-brand hover:underline">
                  Parquet
                </a>
              </p>
            </div>
          </div>
          <DialogFooter>
            <Button
              variant="outline"
              onClick={() => setUploadDialogOpen(false)}
              className="max-md:h-11"
            >
              Cancel
            </Button>
            <Button onClick={uploadCSVData} disabled={isUploading} className="max-md:h-11">
              {isUploading && <Loader2 className="h-4 w-4 animate-spin mr-1" />}
              Upload
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Export Dialog */}
      <Dialog open={exportDialogOpen} onOpenChange={setExportDialogOpen}>
        <DialogContent className="sm:max-w-xl">
          <DialogHeader>
            <DialogTitle>Export Data</DialogTitle>
            <DialogDescription>Export historical data with multiple timeframes</DialogDescription>
          </DialogHeader>
          <div className="space-y-4">
            <div className="grid grid-cols-2 gap-4">
              <div>
                <Label>Export Format</Label>
                <Select value={exportFormat} onValueChange={(v: any) => setExportFormat(v)}>
                  <SelectTrigger className="mt-1 max-md:data-[size=default]:h-11">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="zip">ZIP Archive (Recommended)</SelectItem>
                    <SelectItem value="csv">CSV (Single file)</SelectItem>
                    <SelectItem value="parquet">Parquet (ZSTD)</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <div>
                <Label>Symbols to Export</Label>
                <Select value={exportSymbols} onValueChange={(v: any) => setExportSymbols(v)}>
                  <SelectTrigger className="mt-1 max-md:data-[size=default]:h-11">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">All ({groupedCatalog.length} symbols)</SelectItem>
                    <SelectItem value="selected">
                      Selected ({catalogSelectedSymbols.size})
                    </SelectItem>
                  </SelectContent>
                </Select>
              </div>
            </div>

            {/* Timeframe Selection */}
            <div>
              <Label className="mb-2 block">Select Timeframes to Export</Label>
              <p className="text-xs text-text-2 mb-3">
                Intraday computed from 1m data. W/M/Q/Y computed from Daily data.
              </p>
              <div className="grid grid-cols-5 gap-2">
                {['1m', '5m', '15m', '30m', '1h', 'D', 'W', 'M', 'Q', 'Y'].map((int) => {
                  const isIntradayComputed = ['5m', '15m', '30m', '1h'].includes(int)
                  const isDailyComputed = ['W', 'M', 'Q', 'Y'].includes(int)
                  const isComputed = isIntradayComputed || isDailyComputed
                  const isSelected = exportIntervals.has(int)
                  return (
                    <div
                      key={int}
                      className={cn(
                        'flex cursor-pointer flex-col items-center rounded-md border p-2 transition-colors',
                        isSelected
                          ? 'border-brand bg-brand-soft text-foreground'
                          : 'border-line bg-raised hover:bg-pressed'
                      )}
                      onClick={() => {
                        setExportIntervals((prev) => {
                          const next = new Set(prev)
                          if (next.has(int)) next.delete(int)
                          else next.add(int)
                          return next
                        })
                      }}
                    >
                      <Checkbox
                        checked={isSelected}
                        className="mb-1"
                        onClick={(e) => e.stopPropagation()}
                        onCheckedChange={() => {
                          setExportIntervals((prev) => {
                            const next = new Set(prev)
                            if (next.has(int)) next.delete(int)
                            else next.add(int)
                            return next
                          })
                        }}
                      />
                      <span className="font-mono text-sm font-medium">{int}</span>
                      <span className="text-xs text-text-2">
                        {isComputed ? 'Computed' : 'Stored'}
                      </span>
                    </div>
                  )
                })}
              </div>

              {/* Custom Interval Input */}
              <div className="mt-3 border-t border-line pt-3">
                <div className="flex items-center gap-2">
                  <span className="text-sm text-text-2">Custom:</span>
                  <Input
                    type="number"
                    min="1"
                    max="999"
                    value={customExportValue}
                    onChange={(e) => setCustomExportValue(e.target.value)}
                    className="h-8 w-14 text-center max-md:h-11"
                    placeholder="1"
                  />
                  <Select
                    value={customExportUnit}
                    onValueChange={(v) =>
                      setCustomExportUnit(v as 'm' | 'h' | 'W' | 'M' | 'Q' | 'Y')
                    }
                  >
                    <SelectTrigger className="h-8 w-20 max-md:data-[size=default]:h-11">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="m">min</SelectItem>
                      <SelectItem value="h">hr</SelectItem>
                      <SelectItem value="W">Week</SelectItem>
                      <SelectItem value="M">Month</SelectItem>
                      <SelectItem value="Q">Qtr</SelectItem>
                      <SelectItem value="Y">Year</SelectItem>
                    </SelectContent>
                  </Select>
                  <Button
                    variant="outline"
                    size="sm"
                    className="h-8 max-md:h-11"
                    onClick={() => {
                      const val = parseInt(customExportValue, 10) || 1
                      // For W, M, Q, Y with value 1, just use the unit
                      let customInterval: string
                      if (['W', 'M', 'Q', 'Y'].includes(customExportUnit)) {
                        customInterval = val === 1 ? customExportUnit : `${val}${customExportUnit}`
                      } else {
                        customInterval = `${customExportValue}${customExportUnit}`
                      }
                      if (val > 0) {
                        setExportIntervals((prev) => new Set([...prev, customInterval]))
                      }
                    }}
                  >
                    <Plus className="h-4 w-4 mr-1" />
                    Add
                  </Button>
                </div>
                {/* Show added custom intervals */}
                {Array.from(exportIntervals).filter(
                  (int) => !['1m', '5m', '15m', '30m', '1h', 'D', 'W', 'M', 'Q', 'Y'].includes(int)
                ).length > 0 && (
                  <div className="flex flex-wrap gap-1 mt-2">
                    {Array.from(exportIntervals)
                      .filter(
                        (int) =>
                          !['1m', '5m', '15m', '30m', '1h', 'D', 'W', 'M', 'Q', 'Y'].includes(int)
                      )
                      .map((int) => (
                        <Badge
                          key={int}
                          variant="secondary"
                          className="cursor-pointer hover:bg-loss hover:text-on-fill"
                          onClick={() => {
                            setExportIntervals((prev) => {
                              const next = new Set(prev)
                              next.delete(int)
                              return next
                            })
                          }}
                        >
                          {int} <X className="h-3 w-3 ml-1" />
                        </Badge>
                      ))}
                  </div>
                )}
              </div>
            </div>

            {/* Symbol Selection */}
            <div>
              <div className="flex items-center justify-between mb-2">
                <Label className="text-sm">
                  {exportSymbols === 'selected' ? 'Selected Symbols' : 'All Symbols'} (
                  {exportSymbols === 'selected'
                    ? catalogSelectedSymbols.size
                    : groupedCatalog.length}
                  )
                </Label>
                {exportSymbols === 'selected' && (
                  <div className="flex gap-2">
                    <Button
                      variant="ghost"
                      size="sm"
                      className="h-6 text-xs max-md:h-11 max-md:text-sm"
                      onClick={() => {
                        const allKeys = groupedCatalog.map(
                          (item) => `${item.symbol}:${item.exchange}`
                        )
                        setCatalogSelectedSymbols(new Set(allKeys))
                      }}
                    >
                      Select All
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      className="h-6 text-xs max-md:h-11 max-md:text-sm"
                      onClick={() => setCatalogSelectedSymbols(new Set())}
                    >
                      Clear
                    </Button>
                  </div>
                )}
              </div>
              <ScrollArea className="h-40 border rounded-md p-2">
                <div className="space-y-1">
                  {groupedCatalog.map((item) => {
                    const key = `${item.symbol}:${item.exchange}`
                    const isSelected = catalogSelectedSymbols.has(key)

                    if (exportSymbols === 'all') {
                      // Show all symbols (no selection UI in "all" mode)
                      return (
                        <div
                          key={key}
                          className="flex items-center justify-between text-sm py-1 border-b border-grid last:border-0"
                        >
                          <span className="font-medium">{item.symbol}</span>
                          <Badge variant="outline" className="text-xs">
                            {item.exchange}
                          </Badge>
                        </div>
                      )
                    } else {
                      // Show selectable list in "selected" mode
                      return (
                        <div
                          key={key}
                          className={cn(
                            'flex items-center gap-2 text-sm py-1.5 px-2 rounded cursor-pointer transition-colors border-b border-grid last:border-0',
                            isSelected ? 'bg-pressed' : 'hover:bg-raised'
                          )}
                          onClick={() => {
                            setCatalogSelectedSymbols((prev) => {
                              const next = new Set(prev)
                              if (next.has(key)) next.delete(key)
                              else next.add(key)
                              return next
                            })
                          }}
                        >
                          <Checkbox
                            checked={isSelected}
                            onCheckedChange={() => {
                              setCatalogSelectedSymbols((prev) => {
                                const next = new Set(prev)
                                if (next.has(key)) next.delete(key)
                                else next.add(key)
                                return next
                              })
                            }}
                            onClick={(e) => e.stopPropagation()}
                          />
                          <span className="font-medium flex-1">{item.symbol}</span>
                          <Badge variant="outline" className="text-xs">
                            {item.exchange}
                          </Badge>
                        </div>
                      )
                    }
                  })}
                </div>
              </ScrollArea>
            </div>

            {/* Export Summary */}
            <div className="rounded-md border border-line bg-raised p-3">
              <div className="flex items-center justify-between text-sm">
                <span className="text-text-2">Export Summary:</span>
                <span className="font-medium">
                  {exportSymbols === 'selected'
                    ? catalogSelectedSymbols.size
                    : groupedCatalog.length}{' '}
                  symbols x {exportIntervals.size} timeframe
                  {exportIntervals.size !== 1 ? 's' : ''}
                </span>
              </div>
              <div className="text-xs text-text-2 mt-1">
                Files: {Array.from(exportIntervals).sort().join(', ')}
              </div>
            </div>
          </div>
          <DialogFooter>
            <Button
              variant="outline"
              onClick={() => setExportDialogOpen(false)}
              className="max-md:h-11"
            >
              Cancel
            </Button>
            <Button
              onClick={handleBulkExport}
              className="max-md:h-11"
              disabled={
                isExporting ||
                exportIntervals.size === 0 ||
                (exportSymbols === 'selected' && catalogSelectedSymbols.size === 0)
              }
            >
              {isExporting && <Loader2 className="h-4 w-4 animate-spin mr-1" />}
              Export ({exportIntervals.size} timeframe{exportIntervals.size !== 1 ? 's' : ''})
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Delete Confirmation Dialog */}
      <AlertDialog open={deleteDialogOpen} onOpenChange={setDeleteDialogOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete Data</AlertDialogTitle>
            <AlertDialogDescription>
              Are you sure you want to delete all data for {deleteTarget?.symbol} (
              {deleteTarget?.exchange})? This action cannot be undone.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className="max-md:h-11">Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={handleDeleteData}
              className="bg-loss text-on-fill hover:bg-loss/88 max-md:h-11"
            >
              Delete
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {/* Bulk Delete Confirmation Dialog */}
      <AlertDialog open={bulkDeleteDialogOpen} onOpenChange={setBulkDeleteDialogOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete {catalogSelectedSymbols.size} Symbol(s)</AlertDialogTitle>
            <AlertDialogDescription>
              Are you sure you want to delete all data for the selected symbols? This will remove
              all historical data for:
              <div className="mt-2 max-h-32 overflow-y-auto rounded-md bg-raised p-2 font-mono text-sm">
                {Array.from(catalogSelectedSymbols)
                  .slice(0, 10)
                  .map((key) => (
                    <div key={key} className="text-foreground">
                      {key.replace(':', ' - ')}
                    </div>
                  ))}
                {catalogSelectedSymbols.size > 10 && (
                  <div className="text-text-2">...and {catalogSelectedSymbols.size - 10} more</div>
                )}
              </div>
              <div className="mt-2 font-medium text-loss">This action cannot be undone.</div>
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={isBulkDeleting} className="max-md:h-11">
              Cancel
            </AlertDialogCancel>
            <AlertDialogAction
              onClick={handleBulkDeleteData}
              className="bg-loss text-on-fill hover:bg-loss/88 max-md:h-11"
              disabled={isBulkDeleting}
            >
              {isBulkDeleting ? (
                <>
                  <Loader2 className="h-4 w-4 mr-2 animate-spin" />
                  Deleting...
                </>
              ) : (
                `Delete ${catalogSelectedSymbols.size} Symbol(s)`
              )}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {/* Bulk Watchlist Delete Confirmation Dialog */}
      <AlertDialog
        open={bulkWatchlistDeleteDialogOpen}
        onOpenChange={setBulkWatchlistDeleteDialogOpen}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              Remove {watchlistSelectedSymbols.size} Symbol(s) from Watchlist
            </AlertDialogTitle>
            <AlertDialogDescription>
              Are you sure you want to remove the selected symbols from your watchlist?
              <div className="mt-2 max-h-32 overflow-y-auto rounded-md bg-raised p-2 font-mono text-sm">
                {Array.from(watchlistSelectedSymbols)
                  .slice(0, 10)
                  .map((key) => (
                    <div key={key} className="text-foreground">
                      {key.replace(':', ' - ')}
                    </div>
                  ))}
                {watchlistSelectedSymbols.size > 10 && (
                  <div className="text-text-2">
                    ...and {watchlistSelectedSymbols.size - 10} more
                  </div>
                )}
              </div>
              <div className="mt-2 text-text-2 text-sm">
                This will not delete any downloaded historical data.
              </div>
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={isBulkWatchlistDeleting} className="max-md:h-11">
              Cancel
            </AlertDialogCancel>
            <AlertDialogAction
              onClick={handleBulkWatchlistDelete}
              className="bg-loss text-on-fill hover:bg-loss/88 max-md:h-11"
              disabled={isBulkWatchlistDeleting}
            >
              {isBulkWatchlistDeleting ? (
                <>
                  <Loader2 className="h-4 w-4 mr-2 animate-spin" />
                  Removing...
                </>
              ) : (
                `Remove ${watchlistSelectedSymbols.size} Symbol(s)`
              )}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}
