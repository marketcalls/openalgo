import {
  ArrowDown,
  ArrowLeft,
  ArrowUp,
  ArrowUpDown,
  Eye,
  EyeOff,
  RefreshCw,
  Save,
  Trash2,
  TriangleAlert,
} from 'lucide-react'
import { type ReactNode, useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router'
import { webClient } from '@/api/client'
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
import { Button, buttonVariants } from '@/components/ui/button'
import {
  Card,
  CardAction,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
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

interface SecuritySettings {
  auto_ban_enabled: boolean
  '404_threshold': number
  '404_ban_duration': number
  api_threshold: number
  api_ban_duration: number
  repeat_offender_limit: number
}

interface SecurityStats {
  total_bans: number
  permanent_bans: number
  temporary_bans: number
  suspicious_ips: number
  near_threshold: number
}

interface BannedIP {
  ip_address: string
  ban_reason: string
  banned_at: string
  expires_at: string
  is_permanent: boolean
  ban_count: number
  created_by: string
}

interface SuspiciousIP {
  ip_address: string
  error_count: number
  first_error_at: string
  last_error_at: string
  paths_attempted: string
}

interface APIAbuseIP {
  ip_address: string
  attempt_count: number
  first_attempt_at: string
  last_attempt_at: string
  api_keys_tried: string
}

interface LoginAttemptEntry {
  username: string
  ip_address: string | null
  device_info: string | null
  status: string
  login_type: string | null
  broker: string | null
  failure_reason: string | null
  timestamp: string | null
}

interface ActiveSessionEntry {
  session_id: string
  device_info: string | null
  ip_address: string | null
  broker: string | null
  login_time: string | null
  last_seen: string | null
}

type SortDir = 'asc' | 'desc'
type SortState = { key: string; dir: SortDir }

function SortIcon({ column, sort }: { column: string; sort: SortState }) {
  if (sort.key !== column) return <ArrowUpDown className="size-3 shrink-0 text-text-3" />
  return sort.dir === 'asc' ? (
    <ArrowUp className="size-3 shrink-0 text-foreground" />
  ) : (
    <ArrowDown className="size-3 shrink-0 text-foreground" />
  )
}

// Panel hairlines turn dashed in Analyzer; body row lines stay solid grid.
const RULE = '[--tw-border-style:var(--rule-style)]'
const MICRO =
  'text-xs leading-4 font-medium tracking-[0.06em] text-text-3 uppercase font-stretch-[90%]'
// Below 1024 (tablet portrait and phone) the tables become list rows. The test setup's
// matchMedia answers false, so a test sees the tables.
const LIST_ROWS = BELOW_LG_QUERY
const MISSING = <span className="text-text-3">--</span>
// A row near its threshold keeps its tint under the pointer.
const TINT = 'bg-loss-soft hover:bg-loss-soft'
// Rows of 28 with 12/16 text below 1280 and rows of 32 with 14/20 text from 1280; the first and
// last columns sit 12 in, 16 from 1280.
const TABLE =
  '[&_td]:py-1.5 [&_td]:text-xs [&_td]:leading-4 xl:[&_td]:text-sm xl:[&_td]:leading-5 [&_th]:h-7 xl:[&_th]:h-8 [&_tr>*:first-child]:pl-3 [&_tr>*:last-child]:pr-3 xl:[&_tr>*:first-child]:pl-4 xl:[&_tr>*:last-child]:pr-4'

function PageBand({
  heading,
  description,
  back,
}: {
  heading: string
  description: string
  back: { to: string; label: string }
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
        <Button asChild variant="ghost" size="icon-sm" className="-ml-1 max-md:size-11">
          <Link to={back.to} aria-label={back.label}>
            <ArrowLeft />
          </Link>
        </Button>
        <p className="min-w-0 text-sm leading-5 text-text-2 md:truncate">{description}</p>
      </div>
    </div>
  )
}

function StatCell({ label, value, loading }: { label: string; value: number; loading: boolean }) {
  return (
    <div
      className={cn(
        'flex min-w-0 flex-col gap-1 border-r border-b border-line px-3 py-3 xl:px-4',
        RULE
      )}
    >
      <span className={cn(MICRO, 'truncate')}>{label}</span>
      {loading ? (
        <Skeleton className="my-1 h-4 w-10" />
      ) : (
        <span className="font-mono text-lg leading-6 font-medium text-foreground">{value}</span>
      )}
    </div>
  )
}

/** A section on hairlines: title and its count line in one 40 band, then the body. */
function Panel({
  title,
  meta,
  actions,
  children,
}: {
  title: string
  meta?: ReactNode
  actions?: ReactNode
  children: ReactNode
}) {
  return (
    <Card className="gap-0 rounded-none border-x-0 border-t-0 bg-surface">
      <CardHeader className="flex min-h-10 flex-wrap items-baseline gap-x-3 gap-y-0.5 py-2.5">
        <CardTitle>{title}</CardTitle>
        {meta !== undefined && (
          <CardDescription className="text-xs leading-4 text-text-3">{meta}</CardDescription>
        )}
        {actions && (
          <CardAction className="ml-auto self-center max-md:mt-1.5 max-md:basis-full">
            {actions}
          </CardAction>
        )}
      </CardHeader>
      <CardContent className="p-0">{children}</CardContent>
    </Card>
  )
}

function SortableHead({
  label,
  column,
  sort,
  onSort,
  align = 'left',
}: {
  label: string
  column: string
  sort: SortState
  onSort: (column: string) => void
  align?: 'left' | 'right'
}) {
  return (
    <TableHead
      className={cn('cursor-pointer select-none', align === 'right' && 'text-right')}
      onClick={() => onSort(column)}
    >
      <span
        className={cn(
          'inline-flex items-center gap-1',
          align === 'right' && 'flex-row-reverse',
          sort.key === column && 'text-foreground'
        )}
      >
        {label}
        <SortIcon column={column} sort={sort} />
      </span>
    </TableHead>
  )
}

/** The phone form of the sortable headers: the same columns and the same sort state. */
function ListSortHeader({
  label,
  columns,
  sort,
  onSort,
}: {
  label: string
  columns: { key: string; label: string }[]
  sort: SortState
  onSort: (column: string) => void
}) {
  const current = columns.find((column) => column.key === sort.key)
  return (
    <div
      className={cn(
        'flex min-h-9 items-center justify-between gap-3 border-b border-line bg-raised pl-3 max-md:min-h-11',
        RULE
      )}
    >
      <span className={MICRO}>{label}</span>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="ghost" size="sm" className="max-md:h-11">
            {sort.dir === 'asc' ? <ArrowUp /> : <ArrowDown />}
            Sort: {current?.label}
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          <DropdownMenuRadioGroup value={sort.key} onValueChange={onSort}>
            {columns.map((column) => (
              <DropdownMenuRadioItem key={column.key} value={column.key}>
                {column.label}
              </DropdownMenuRadioItem>
            ))}
          </DropdownMenuRadioGroup>
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  )
}

/** A micro label and its value on a list row. */
function Pair({
  label,
  children,
  mono = true,
}: {
  label: string
  children: ReactNode
  mono?: boolean
}) {
  return (
    <span className="inline-flex min-w-0 items-baseline gap-1.5">
      <span className="shrink-0 text-text-3">{label}</span>
      <span className={cn('min-w-0 truncate text-foreground', mono && 'font-mono')}>
        {children}
      </span>
    </span>
  )
}

function EmptyRow({ colSpan, children }: { colSpan: number; children: string }) {
  return (
    <TableRow className="hover:bg-transparent">
      <TableCell colSpan={colSpan} className="py-8 text-center text-sm text-text-2">
        {children}
      </TableCell>
    </TableRow>
  )
}

function SkeletonRows({ rows, columns }: { rows: number; columns: number }) {
  return Array.from({ length: rows }, (_, row) => (
    // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- placeholder rows hold no data or state
    <TableRow key={row} className="hover:bg-transparent">
      {Array.from({ length: columns }, (_, column) => (
        // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- placeholder cells hold no data or state
        <TableCell key={column} className="py-2.5">
          <Skeleton className="h-3 w-20" />
        </TableCell>
      ))}
    </TableRow>
  ))
}

const BANNED_SORT_COLUMNS = [
  { key: 'ip_address', label: 'IP Address' },
  { key: 'ban_reason', label: 'Reason' },
  { key: 'banned_at', label: 'Banned At' },
  { key: 'expires_at', label: 'Expires At' },
  { key: 'ban_count', label: 'Ban Count' },
  { key: 'created_by', label: 'Created By' },
]
const API_SORT_COLUMNS = [
  { key: 'ip_address', label: 'IP Address' },
  { key: 'attempt_count', label: 'Attempts' },
  { key: 'first_attempt_at', label: 'First Attempt' },
  { key: 'last_attempt_at', label: 'Last Attempt' },
]
const SUSPICIOUS_SORT_COLUMNS = [
  { key: 'ip_address', label: 'IP Address' },
  { key: 'error_count', label: '404 Count' },
  { key: 'first_error_at', label: 'First Error' },
  { key: 'last_error_at', label: 'Last Error' },
]

const DURATION_OPTIONS = (
  <SelectContent>
    <SelectItem value="24">24 Hours</SelectItem>
    <SelectItem value="48">48 Hours</SelectItem>
    <SelectItem value="72">72 Hours</SelectItem>
    <SelectItem value="168">1 Week</SelectItem>
    <SelectItem value="720">30 Days</SelectItem>
    <SelectItem value="8760">1 Year</SelectItem>
    <SelectItem value="0">Permanent</SelectItem>
  </SelectContent>
)

function SettingField({
  label,
  hint,
  children,
}: {
  label: string
  hint: string
  children: ReactNode
}) {
  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <Label className="block text-foreground">
        {label} <span className="text-xs leading-4 font-normal text-text-3">{hint}</span>
      </Label>
      {children}
    </div>
  )
}

/** The OR between the two ban forms: a vertical rule beside them from 1280, a level one below. */
function OrRule() {
  return (
    <div className="flex items-center gap-2 px-3 xl:flex-col xl:px-0">
      <span
        className={cn(
          'h-px flex-1 border-t border-line xl:h-auto xl:w-px xl:border-t-0 xl:border-l',
          RULE
        )}
      />
      <span
        className={cn(
          MICRO,
          'flex size-6 shrink-0 items-center justify-center rounded-full bg-raised tracking-normal'
        )}
      >
        OR
      </span>
      <span
        className={cn(
          'h-px flex-1 border-t border-line xl:h-auto xl:w-px xl:border-t-0 xl:border-l',
          RULE
        )}
      />
    </div>
  )
}

/** The link-look toggle that opens the hashed keys or sample paths under it. */
function RevealList({
  open,
  onToggle,
  label,
  text,
}: {
  open: boolean
  onToggle: () => void
  label: string
  text: string
}) {
  return (
    <Collapsible open={open} onOpenChange={onToggle}>
      <CollapsibleTrigger className="inline-flex items-center gap-1.5 rounded-sm text-xs leading-4 text-foreground underline decoration-current/45 underline-offset-4 hover:decoration-current focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring max-md:min-h-11">
        {open ? <EyeOff className="size-4 text-text-2" /> : <Eye className="size-4 text-text-2" />}
        {label}
      </CollapsibleTrigger>
      <CollapsibleContent>
        <div className="mt-2 max-h-32 overflow-y-auto rounded-sm border border-line bg-raised p-2 font-mono text-xs leading-4 break-all whitespace-pre-wrap text-foreground">
          {text}
        </div>
      </CollapsibleContent>
    </Collapsible>
  )
}

/**
 * A key per login attempt that survives filtering: its time, user, address and
 * outcome, numbered among exact repeats over the whole list.
 */
function loginAttemptKeys(attempts: LoginAttemptEntry[]): Map<LoginAttemptEntry, string> {
  const keys = new Map<LoginAttemptEntry, string>()
  const seen = new Map<string, number>()
  for (const attempt of attempts) {
    const base = `${attempt.timestamp ?? ''}|${attempt.username}|${attempt.ip_address ?? ''}|${attempt.status}`
    const repeat = seen.get(base) ?? 0
    seen.set(base, repeat + 1)
    keys.set(attempt, repeat === 0 ? base : `${base}#${repeat}`)
  }
  return keys
}

export default function SecurityDashboard() {
  const [isLoading, setIsLoading] = useState(true)
  const [settings, setSettings] = useState<SecuritySettings>({
    auto_ban_enabled: false,
    '404_threshold': 100,
    '404_ban_duration': 0,
    api_threshold: 100,
    api_ban_duration: 0,
    repeat_offender_limit: 2,
  })
  const [stats, setStats] = useState<SecurityStats>({
    total_bans: 0,
    permanent_bans: 0,
    temporary_bans: 0,
    suspicious_ips: 0,
    near_threshold: 0,
  })
  const [bannedIPs, setBannedIPs] = useState<BannedIP[]>([])
  const [suspiciousIPs, setSuspiciousIPs] = useState<SuspiciousIP[]>([])
  const [apiAbuseIPs, setAPIAbuseIPs] = useState<APIAbuseIP[]>([])

  // Login activity & active sessions state
  const [loginAttempts, setLoginAttempts] = useState<LoginAttemptEntry[]>([])
  const attemptKeys = useMemo(() => loginAttemptKeys(loginAttempts), [loginAttempts])
  const [activeSessions, setActiveSessions] = useState<ActiveSessionEntry[]>([])
  const [currentSessionId, setCurrentSessionId] = useState<string | null>(null)
  const [loginFilter, setLoginFilter] = useState<string>('all')

  // Settings form state
  const [formSettings, setFormSettings] = useState<SecuritySettings>(settings)
  const [isSavingSettings, setIsSavingSettings] = useState(false)

  // Manual ban form state
  const [banIP, setBanIP] = useState('')
  const [banReason, setBanReason] = useState('')
  const [banDuration, setBanDuration] = useState('24')
  const [isBanning, setIsBanning] = useState(false)

  // Host ban form state
  const [banHost, setBanHost] = useState('')
  const [hostPermanent, setHostPermanent] = useState(false)
  const [isBanningHost, setIsBanningHost] = useState(false)

  // Unban dialog state
  const [unbanIP, setUnbanIP] = useState<string | null>(null)
  const [isUnbanning, setIsUnbanning] = useState(false)

  // Clear tracker dialog state
  const [clearIP, setClearIP] = useState<string | null>(null)
  const [isClearing, setIsClearing] = useState(false)

  // Expanded rows state
  const [expandedPaths, setExpandedPaths] = useState<Set<string>>(new Set())
  const [expandedKeys, setExpandedKeys] = useState<Set<string>>(new Set())

  // Sorting state
  const [bannedSort, setBannedSort] = useState<{ key: string; dir: SortDir }>({
    key: 'banned_at',
    dir: 'desc',
  })
  const [suspiciousSort, setSuspiciousSort] = useState<{ key: string; dir: SortDir }>({
    key: 'error_count',
    dir: 'desc',
  })
  const [apiSort, setApiSort] = useState<{ key: string; dir: SortDir }>({
    key: 'attempt_count',
    dir: 'desc',
  })

  const toggleSort = (
    current: { key: string; dir: SortDir },
    setter: (v: { key: string; dir: SortDir }) => void,
    key: string
  ) => {
    if (current.key === key) {
      setter({ key, dir: current.dir === 'asc' ? 'desc' : 'asc' })
    } else {
      setter({ key, dir: 'desc' })
    }
  }

  // Parse DD-MM-YYYY HH:MM:SS AM/PM to comparable value
  const parseDate = useCallback((dateStr: string): number => {
    if (!dateStr || dateStr === 'Unknown' || dateStr === 'Permanent') return 0
    const [datePart, timePart, ampm] = dateStr.split(' ')
    if (!datePart || !timePart) return 0
    const [dd, mm, yyyy] = datePart.split('-')
    const [hh, min, ss] = timePart.split(':')
    let hour = parseInt(hh, 10)
    if (ampm?.toUpperCase() === 'PM' && hour !== 12) hour += 12
    if (ampm?.toUpperCase() === 'AM' && hour === 12) hour = 0
    return new Date(
      parseInt(yyyy, 10),
      parseInt(mm, 10) - 1,
      parseInt(dd, 10),
      hour,
      parseInt(min, 10),
      parseInt(ss, 10)
    ).getTime()
  }, [])

  const sortedBannedIPs = useMemo(() => {
    const sorted = [...bannedIPs]
    const { key, dir } = bannedSort
    sorted.sort((a, b) => {
      let cmp = 0
      if (key === 'ip_address' || key === 'ban_reason' || key === 'created_by') {
        cmp = (a[key as keyof BannedIP] as string).localeCompare(b[key as keyof BannedIP] as string)
      } else if (key === 'ban_count') {
        cmp = a.ban_count - b.ban_count
      } else if (key === 'banned_at') {
        cmp = parseDate(a.banned_at) - parseDate(b.banned_at)
      } else if (key === 'expires_at') {
        const aVal = a.is_permanent ? Number.MAX_SAFE_INTEGER : parseDate(a.expires_at)
        const bVal = b.is_permanent ? Number.MAX_SAFE_INTEGER : parseDate(b.expires_at)
        cmp = aVal - bVal
      }
      return dir === 'asc' ? cmp : -cmp
    })
    return sorted
  }, [bannedIPs, bannedSort, parseDate])

  const sortedSuspiciousIPs = useMemo(() => {
    const sorted = [...suspiciousIPs]
    const { key, dir } = suspiciousSort
    sorted.sort((a, b) => {
      let cmp = 0
      if (key === 'ip_address') {
        cmp = a.ip_address.localeCompare(b.ip_address)
      } else if (key === 'error_count') {
        cmp = a.error_count - b.error_count
      } else if (key === 'first_error_at') {
        cmp = parseDate(a.first_error_at) - parseDate(b.first_error_at)
      } else if (key === 'last_error_at') {
        cmp = parseDate(a.last_error_at) - parseDate(b.last_error_at)
      }
      return dir === 'asc' ? cmp : -cmp
    })
    return sorted
  }, [suspiciousIPs, suspiciousSort, parseDate])

  const sortedAPIAbuseIPs = useMemo(() => {
    const sorted = [...apiAbuseIPs]
    const { key, dir } = apiSort
    sorted.sort((a, b) => {
      let cmp = 0
      if (key === 'ip_address') {
        cmp = a.ip_address.localeCompare(b.ip_address)
      } else if (key === 'attempt_count') {
        cmp = a.attempt_count - b.attempt_count
      } else if (key === 'first_attempt_at') {
        cmp = parseDate(a.first_attempt_at) - parseDate(b.first_attempt_at)
      } else if (key === 'last_attempt_at') {
        cmp = parseDate(a.last_attempt_at) - parseDate(b.last_attempt_at)
      }
      return dir === 'asc' ? cmp : -cmp
    })
    return sorted
  }, [apiAbuseIPs, apiSort, parseDate])

  // biome-ignore lint/correctness/useExhaustiveDependencies: mount-only one-time dashboard load plus a 30s stats refresh interval; the fetch* helpers are stable closures and must not re-trigger the effect.
  useEffect(() => {
    fetchDashboardData()
    fetchStats()
    fetchLoginActivity()
    fetchActiveSessions()
    // Refresh stats every 30 seconds
    const interval = setInterval(fetchStats, 30000)
    return () => clearInterval(interval)
  }, [])

  const fetchDashboardData = async () => {
    try {
      const response = await webClient.get<{
        banned_ips: BannedIP[]
        suspicious_ips: SuspiciousIP[]
        api_abuse_ips: APIAbuseIP[]
        security_settings: SecuritySettings
      }>('/security/api/data')

      setBannedIPs(Array.isArray(response.data.banned_ips) ? response.data.banned_ips : [])
      setSuspiciousIPs(
        Array.isArray(response.data.suspicious_ips) ? response.data.suspicious_ips : []
      )
      setAPIAbuseIPs(Array.isArray(response.data.api_abuse_ips) ? response.data.api_abuse_ips : [])

      if (response.data.security_settings) {
        setSettings(response.data.security_settings)
        setFormSettings(response.data.security_settings)
      }
    } catch (_error) {
      showToast.error('Failed to load security data', 'monitoring')
    } finally {
      setIsLoading(false)
    }
  }

  const fetchStats = async () => {
    try {
      const response = await webClient.get<SecurityStats>('/security/stats')
      setStats(response.data)
    } catch (_error) {}
  }

  const fetchLoginActivity = async () => {
    try {
      const response = await webClient.get<{
        status: string
        attempts: LoginAttemptEntry[]
      }>('/security/api/login-activity')
      setLoginAttempts(Array.isArray(response.data.attempts) ? response.data.attempts : [])
    } catch (_error) {}
  }

  const fetchActiveSessions = async () => {
    try {
      const response = await webClient.get<{
        status: string
        current_session_id: string | null
        sessions: ActiveSessionEntry[]
      }>('/security/api/active-sessions')
      setActiveSessions(Array.isArray(response.data.sessions) ? response.data.sessions : [])
      setCurrentSessionId(response.data.current_session_id || null)
    } catch (_error) {}
  }

  const handleClearLoginHistory = async () => {
    try {
      await webClient.post('/security/api/login-activity/clear')
      setLoginAttempts([])
      showToast.success('Login history cleared', 'monitoring')
    } catch (_error) {
      showToast.error('Failed to clear login history', 'monitoring')
    }
  }

  const handleSaveSettings = async () => {
    setIsSavingSettings(true)
    try {
      const response = await webClient.post<{ success: boolean; message: string }>(
        '/security/settings',
        {
          auto_ban_enabled: formSettings.auto_ban_enabled,
          threshold_404: formSettings['404_threshold'],
          ban_duration_404: formSettings['404_ban_duration'],
          threshold_api: formSettings.api_threshold,
          ban_duration_api: formSettings.api_ban_duration,
          repeat_offender_limit: formSettings.repeat_offender_limit,
        }
      )

      if (response.data.success) {
        showToast.success(response.data.message || 'Settings saved successfully', 'monitoring')
        setSettings(formSettings)
        fetchStats()
      } else {
        showToast.error(response.data.message || 'Failed to save settings', 'monitoring')
      }
    } catch (error: unknown) {
      const err = error as { response?: { data?: { error?: string } } }
      showToast.error(err.response?.data?.error || 'Failed to save settings', 'monitoring')
    } finally {
      setIsSavingSettings(false)
    }
  }

  const handleBanIP = async () => {
    if (!banIP.trim()) {
      showToast.error('Please enter an IP address', 'monitoring')
      return
    }

    setIsBanning(true)
    try {
      const response = await webClient.post<{ success: boolean; message: string; error?: string }>(
        '/security/ban',
        {
          ip_address: banIP.trim(),
          reason: banReason.trim() || 'Manual ban',
          permanent: banDuration === 'permanent',
          duration_hours: banDuration === 'permanent' ? 0 : parseInt(banDuration, 10),
        }
      )

      if (response.data.success) {
        showToast.success(response.data.message || 'IP banned successfully', 'monitoring')
        setBanIP('')
        setBanReason('')
        setBanDuration('24')
        fetchDashboardData()
        fetchStats()
      } else {
        showToast.error(response.data.error || 'Failed to ban IP', 'monitoring')
      }
    } catch (error: unknown) {
      const err = error as { response?: { data?: { error?: string } } }
      showToast.error(err.response?.data?.error || 'Failed to ban IP', 'monitoring')
    } finally {
      setIsBanning(false)
    }
  }

  const handleBanHost = async () => {
    if (!banHost.trim()) {
      showToast.error('Please enter a host/domain', 'monitoring')
      return
    }

    setIsBanningHost(true)
    try {
      const response = await webClient.post<{ success: boolean; message: string; error?: string }>(
        '/security/ban-host',
        {
          host: banHost.trim(),
          reason: `Banned host: ${banHost.trim()}`,
          permanent: hostPermanent,
        }
      )

      if (response.data.success) {
        showToast.success(response.data.message || 'Host banned successfully', 'monitoring')
        setBanHost('')
        setHostPermanent(false)
        fetchDashboardData()
        fetchStats()
      } else {
        showToast.error(response.data.error || 'Failed to ban host', 'monitoring')
      }
    } catch (error: unknown) {
      const err = error as { response?: { data?: { error?: string; suggestion?: string } } }
      showToast.error(err.response?.data?.error || 'Failed to ban host', 'monitoring')
    } finally {
      setIsBanningHost(false)
    }
  }

  const handleUnban = async () => {
    if (!unbanIP) return

    setIsUnbanning(true)
    try {
      const response = await webClient.post<{ success: boolean; message: string; error?: string }>(
        '/security/unban',
        {
          ip_address: unbanIP,
        }
      )

      if (response.data.success) {
        showToast.success(response.data.message || 'IP unbanned successfully', 'monitoring')
        setUnbanIP(null)
        fetchDashboardData()
        fetchStats()
      } else {
        showToast.error(response.data.error || 'Failed to unban IP', 'monitoring')
      }
    } catch (error: unknown) {
      const err = error as { response?: { data?: { error?: string } } }
      showToast.error(err.response?.data?.error || 'Failed to unban IP', 'monitoring')
    } finally {
      setIsUnbanning(false)
    }
  }

  const handleClearTracker = async () => {
    if (!clearIP) return

    setIsClearing(true)
    try {
      const response = await webClient.post<{ success: boolean; message: string; error?: string }>(
        '/security/clear-404',
        {
          ip_address: clearIP,
        }
      )

      if (response.data.success) {
        showToast.success(response.data.message || 'Tracker cleared successfully', 'monitoring')
        setClearIP(null)
        fetchDashboardData()
        fetchStats()
      } else {
        showToast.error(response.data.error || 'Failed to clear tracker', 'monitoring')
      }
    } catch (error: unknown) {
      const err = error as { response?: { data?: { error?: string } } }
      showToast.error(err.response?.data?.error || 'Failed to clear tracker', 'monitoring')
    } finally {
      setIsClearing(false)
    }
  }

  const handleQuickBan = async (ip: string) => {
    try {
      const response = await webClient.post<{ success: boolean; message: string; error?: string }>(
        '/security/ban',
        {
          ip_address: ip,
          reason: 'Quick ban from dashboard',
          permanent: false,
          duration_hours: 24,
        }
      )

      if (response.data.success) {
        showToast.success(response.data.message || 'IP banned successfully', 'monitoring')
        fetchDashboardData()
        fetchStats()
      } else {
        showToast.error(response.data.error || 'Failed to ban IP', 'monitoring')
      }
    } catch (error: unknown) {
      const err = error as { response?: { data?: { error?: string } } }
      showToast.error(err.response?.data?.error || 'Failed to ban IP', 'monitoring')
    }
  }

  const togglePathsExpanded = (ip: string) => {
    setExpandedPaths((prev) => {
      const newSet = new Set(prev)
      if (newSet.has(ip)) {
        newSet.delete(ip)
      } else {
        newSet.add(ip)
      }
      return newSet
    })
  }

  const toggleKeysExpanded = (ip: string) => {
    setExpandedKeys((prev) => {
      const newSet = new Set(prev)
      if (newSet.has(ip)) {
        newSet.delete(ip)
      } else {
        newSet.add(ip)
      }
      return newSet
    })
  }

  const getBadgeVariant = (count: number, threshold: number): 'loss' | 'warning' | 'outline' => {
    const ratio = count / threshold
    if (ratio >= 0.8) return 'loss'
    if (ratio >= 0.5) return 'warning'
    return 'outline'
  }

  const listRows = useMediaQuery(LIST_ROWS)
  const sortBanned = (column: string) => toggleSort(bannedSort, setBannedSort, column)
  const sortApi = (column: string) => toggleSort(apiSort, setApiSort, column)
  const sortSuspicious = (column: string) => toggleSort(suspiciousSort, setSuspiciousSort, column)
  const shownAttempts =
    loginFilter === 'all' ? loginAttempts : loginAttempts.filter((a) => a.status === loginFilter)
  const istTime = (value: string | null) =>
    value ? new Date(value).toLocaleString('en-IN', { timeZone: 'Asia/Kolkata' }) : null
  const loginStatusVariant = (status: string) =>
    status === 'success' ? 'status-done' : status === 'failed' ? 'status-failed' : 'status-off'
  const shortDevice = (device: string | null, length: number) =>
    device ? device.replace(/^Mozilla\/5\.0\s*/, '').slice(0, length) : null

  const touch = 'max-md:h-11'
  // The trigger sets its height through data-size, so the phone height has to match that selector.
  const selectTouch = 'max-md:data-[size=default]:h-11 max-md:data-[size=sm]:h-11'
  const listEmpty = (text: string) => (
    <p className="border-b border-grid px-3 py-8 text-center text-sm text-text-2">{text}</p>
  )
  const listLoading = (rows: number) => (
    <div aria-hidden="true">
      {Array.from({ length: rows }, (_, row) => (
        // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- placeholder rows hold no data or state
        <div key={row} className="flex flex-col gap-2 border-b border-grid px-3 py-3">
          <Skeleton className="h-3.5 w-32" />
          <Skeleton className="h-3 w-48" />
        </div>
      ))}
    </div>
  )

  return (
    <div data-page-flush className="flex min-w-0 flex-col">
      <PageBand
        heading="Security Dashboard"
        description="Monitor and manage IP bans, suspicious activity, and security settings"
        back={{ to: '/dashboard', label: 'Back to Dashboard' }}
      />

      {/* Until the first answer the page shows its frame with nothing it can act on. */}
      <fieldset disabled={isLoading} aria-busy={isLoading} className="m-0 min-w-0 border-0 p-0">
        <Tabs defaultValue="threats" className="gap-0">
          <TabsList className="h-10 w-full px-0.5 max-md:h-11 xl:px-1">
            <TabsTrigger value="threats" className="flex-none">
              Threats
            </TabsTrigger>
            <TabsTrigger value="login-activity" className="flex-none">
              Login Activity
            </TabsTrigger>
            <TabsTrigger value="active-sessions" className="flex-none">
              Active Sessions
            </TabsTrigger>
          </TabsList>

          <TabsContent value="threats" className="flex flex-col">
            {/* Counts */}
            <div className="overflow-hidden">
              <div className="-mr-px grid grid-cols-2 md:grid-cols-4">
                <StatCell label="Total Bans" value={stats.total_bans} loading={isLoading} />
                <StatCell label="Permanent Bans" value={stats.permanent_bans} loading={isLoading} />
                <StatCell label="Suspicious IPs" value={stats.suspicious_ips} loading={isLoading} />
                <StatCell label="Near Threshold" value={stats.near_threshold} loading={isLoading} />
              </div>
            </div>

            {/* Manual ban: by address and by host, side by side from 1280 */}
            <div className={cn('flex flex-col border-b border-line xl:flex-row', RULE)}>
              <div className="flex min-w-0 flex-col gap-2 px-3 py-3 md:flex-row md:items-center md:gap-4 xl:flex-[576] xl:flex-col xl:items-stretch xl:gap-0 xl:px-4 xl:pt-0">
                <h2 className="text-sm leading-5 font-semibold text-foreground md:w-40 md:shrink-0 xl:flex xl:h-10 xl:w-auto xl:items-center">
                  Manual IP Ban
                </h2>
                <div className="grid min-w-0 grid-cols-[minmax(0,1fr)_minmax(0,9rem)] gap-2 md:flex md:flex-1 md:items-center">
                  <Input
                    placeholder="IP Address"
                    value={banIP}
                    onChange={(e) => setBanIP(e.target.value)}
                    className={cn(
                      'font-mono max-md:col-start-1 max-md:row-start-1 md:w-[152px] md:flex-none',
                      touch
                    )}
                  />
                  <Input
                    placeholder="Reason"
                    value={banReason}
                    onChange={(e) => setBanReason(e.target.value)}
                    className={cn(
                      'max-md:col-span-2 max-md:row-start-2 md:min-w-0 md:flex-1',
                      touch
                    )}
                  />
                  <Select value={banDuration} onValueChange={setBanDuration}>
                    <SelectTrigger
                      className={cn(
                        'max-md:col-start-2 max-md:row-start-1 md:w-[120px] md:flex-none',
                        selectTouch
                      )}
                    >
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="24">24 Hours</SelectItem>
                      <SelectItem value="48">48 Hours</SelectItem>
                      <SelectItem value="168">1 Week</SelectItem>
                      <SelectItem value="permanent">Permanent</SelectItem>
                    </SelectContent>
                  </Select>
                  <Button
                    variant="danger-outline"
                    onClick={handleBanIP}
                    disabled={isBanning}
                    className={cn('max-md:col-span-2 max-md:row-start-3', touch)}
                  >
                    {isBanning ? 'Banning...' : 'Ban IP'}
                  </Button>
                </div>
              </div>

              <OrRule />

              <div className="flex min-w-0 flex-col gap-2 px-3 py-3 md:flex-row md:items-center md:gap-4 xl:flex-[464] xl:flex-col xl:items-stretch xl:gap-0 xl:px-4 xl:pt-0">
                <h2 className="text-sm leading-5 font-semibold text-foreground md:w-40 md:shrink-0 xl:flex xl:h-10 xl:w-auto xl:items-center">
                  Ban by Host/Domain
                </h2>
                <div className="flex min-w-0 flex-col gap-2 md:flex-1 md:flex-row md:items-center md:gap-4">
                  <Input
                    placeholder="Host/Domain (e.g., example.com)"
                    value={banHost}
                    onChange={(e) => setBanHost(e.target.value)}
                    className={cn('md:min-w-0 md:flex-1', touch)}
                  />
                  <div className="flex shrink-0 items-center gap-2 max-md:min-h-11">
                    <Checkbox
                      id="host-permanent"
                      checked={hostPermanent}
                      onCheckedChange={(checked) => setHostPermanent(checked === true)}
                    />
                    <label
                      htmlFor="host-permanent"
                      className="text-sm leading-5 whitespace-nowrap text-foreground peer-disabled:cursor-not-allowed peer-disabled:opacity-50"
                    >
                      Permanent Ban
                    </label>
                  </div>
                  <Button
                    variant="danger-outline"
                    onClick={handleBanHost}
                    disabled={isBanningHost}
                    className={cn('md:shrink-0', touch)}
                  >
                    {isBanningHost ? 'Banning...' : 'Ban Host'}
                  </Button>
                </div>
              </div>
            </div>

            {/* Banned IPs */}
            <Panel
              title="Banned IPs"
              meta={isLoading ? undefined : `${bannedIPs.length} IPs currently banned`}
            >
              {listRows ? (
                <>
                  <ListSortHeader
                    label="IP Address"
                    columns={BANNED_SORT_COLUMNS}
                    sort={bannedSort}
                    onSort={sortBanned}
                  />
                  {isLoading ? (
                    listLoading(3)
                  ) : sortedBannedIPs.length === 0 ? (
                    listEmpty('No banned IPs')
                  ) : (
                    <ul>
                      {sortedBannedIPs.map((ban) => (
                        <li
                          key={ban.ip_address}
                          className="flex flex-col gap-1 border-b border-grid px-3 py-2.5 text-xs leading-4"
                        >
                          <div className="flex items-baseline justify-between gap-3">
                            <span className="truncate font-mono text-sm leading-5 font-medium text-foreground">
                              {ban.ip_address}
                            </span>
                            <span className="inline-flex shrink-0 items-center gap-1.5">
                              <span className="text-text-3">Ban Count</span>
                              <Badge
                                variant={ban.ban_count >= 3 ? 'loss' : 'secondary'}
                                className="font-mono"
                              >
                                {ban.ban_count}
                              </Badge>
                            </span>
                          </div>
                          <span className="text-foreground">{ban.ban_reason}</span>
                          <Pair label="Banned At">{ban.banned_at}</Pair>
                          <span className="inline-flex items-center gap-1.5">
                            <span className="text-text-3">Expires At</span>
                            {ban.is_permanent ? (
                              <Badge variant="loss">Permanent</Badge>
                            ) : (
                              <span className="font-mono text-foreground">{ban.expires_at}</span>
                            )}
                          </span>
                          <div className="flex items-center justify-between gap-3">
                            <Pair label="Created By" mono={false}>
                              {ban.created_by}
                            </Pair>
                            <Button
                              size="sm"
                              variant="outline"
                              className={touch}
                              onClick={() => setUnbanIP(ban.ip_address)}
                            >
                              Unban
                            </Button>
                          </div>
                        </li>
                      ))}
                    </ul>
                  )}
                </>
              ) : (
                <Table className={TABLE}>
                  <TableHeader>
                    <TableRow>
                      <SortableHead
                        label="IP Address"
                        column="ip_address"
                        sort={bannedSort}
                        onSort={sortBanned}
                      />
                      <SortableHead
                        label="Reason"
                        column="ban_reason"
                        sort={bannedSort}
                        onSort={sortBanned}
                      />
                      <SortableHead
                        label="Banned At"
                        column="banned_at"
                        sort={bannedSort}
                        onSort={sortBanned}
                      />
                      <SortableHead
                        label="Expires At"
                        column="expires_at"
                        sort={bannedSort}
                        onSort={sortBanned}
                      />
                      <SortableHead
                        label="Ban Count"
                        column="ban_count"
                        sort={bannedSort}
                        onSort={sortBanned}
                        align="right"
                      />
                      <SortableHead
                        label="Created By"
                        column="created_by"
                        sort={bannedSort}
                        onSort={sortBanned}
                      />
                      <TableHead className="w-[88px]">Action</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {isLoading ? (
                      <SkeletonRows rows={3} columns={7} />
                    ) : sortedBannedIPs.length === 0 ? (
                      <EmptyRow colSpan={7}>No banned IPs</EmptyRow>
                    ) : (
                      sortedBannedIPs.map((ban) => (
                        <TableRow key={ban.ip_address}>
                          <TableCell className="font-mono">{ban.ip_address}</TableCell>
                          {/* Banned IPs has no detail view, so a long reason wraps here
                              rather than hide behind a hover title touch cannot reach. */}
                          <TableCell className="max-w-[160px] whitespace-normal xl:max-w-[240px]">
                            {ban.ban_reason}
                          </TableCell>
                          <TableCell className="font-mono">{ban.banned_at}</TableCell>
                          <TableCell className="font-mono">
                            {ban.is_permanent ? (
                              <Badge variant="loss" className="font-sans">
                                Permanent
                              </Badge>
                            ) : (
                              ban.expires_at
                            )}
                          </TableCell>
                          <TableCell className="text-right">
                            <Badge
                              variant={ban.ban_count >= 3 ? 'loss' : 'secondary'}
                              className="font-mono"
                            >
                              {ban.ban_count}
                            </Badge>
                          </TableCell>
                          <TableCell>{ban.created_by}</TableCell>
                          <TableCell>
                            <Button
                              size="xs"
                              variant="outline"
                              onClick={() => setUnbanIP(ban.ip_address)}
                            >
                              Unban
                            </Button>
                          </TableCell>
                        </TableRow>
                      ))
                    )}
                  </TableBody>
                </Table>
              )}
            </Panel>

            {/* Invalid API Key Attempts */}
            <Panel
              title="Invalid API Key Attempts"
              meta={isLoading ? undefined : `${apiAbuseIPs.length} IPs with invalid API attempts`}
            >
              {listRows ? (
                <>
                  <ListSortHeader
                    label="IP Address"
                    columns={API_SORT_COLUMNS}
                    sort={apiSort}
                    onSort={sortApi}
                  />
                  {isLoading ? (
                    listLoading(2)
                  ) : sortedAPIAbuseIPs.length === 0 ? (
                    listEmpty('No invalid API key attempts detected')
                  ) : (
                    <ul>
                      {sortedAPIAbuseIPs.map((tracker) => (
                        <li
                          key={tracker.ip_address}
                          className={cn(
                            'flex flex-col gap-1 border-b border-grid px-3 py-2.5 text-xs leading-4',
                            tracker.attempt_count >= 8 && 'bg-loss-soft'
                          )}
                        >
                          <div className="flex items-baseline justify-between gap-3">
                            <span className="truncate font-mono text-sm leading-5 font-medium text-foreground">
                              {tracker.ip_address}
                            </span>
                            <Badge
                              variant={getBadgeVariant(
                                tracker.attempt_count,
                                settings.api_threshold
                              )}
                              className="font-mono"
                            >
                              {tracker.attempt_count}/{settings.api_threshold}
                            </Badge>
                          </div>
                          <Pair label="First Attempt">{tracker.first_attempt_at}</Pair>
                          <Pair label="Last Attempt">{tracker.last_attempt_at}</Pair>
                          <div className="flex items-start justify-between gap-3">
                            <div className="min-w-0 flex-1">
                              <RevealList
                                open={expandedKeys.has(tracker.ip_address)}
                                onToggle={() => toggleKeysExpanded(tracker.ip_address)}
                                label="View Keys (Hashed)"
                                text={tracker.api_keys_tried}
                              />
                            </div>
                            <Button
                              size="sm"
                              variant="danger-outline"
                              className={touch}
                              onClick={() => handleQuickBan(tracker.ip_address)}
                            >
                              Ban
                            </Button>
                          </div>
                        </li>
                      ))}
                    </ul>
                  )}
                </>
              ) : (
                <Table className={TABLE}>
                  <TableHeader>
                    <TableRow>
                      <SortableHead
                        label="IP Address"
                        column="ip_address"
                        sort={apiSort}
                        onSort={sortApi}
                      />
                      <SortableHead
                        label="Attempts"
                        column="attempt_count"
                        sort={apiSort}
                        onSort={sortApi}
                        align="right"
                      />
                      <SortableHead
                        label="First Attempt"
                        column="first_attempt_at"
                        sort={apiSort}
                        onSort={sortApi}
                      />
                      <SortableHead
                        label="Last Attempt"
                        column="last_attempt_at"
                        sort={apiSort}
                        onSort={sortApi}
                      />
                      <TableHead>API Keys Tried</TableHead>
                      <TableHead className="w-[88px]">Action</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {isLoading ? (
                      <SkeletonRows rows={2} columns={6} />
                    ) : sortedAPIAbuseIPs.length === 0 ? (
                      <EmptyRow colSpan={6}>No invalid API key attempts detected</EmptyRow>
                    ) : (
                      sortedAPIAbuseIPs.map((tracker) => (
                        <TableRow
                          key={tracker.ip_address}
                          className={tracker.attempt_count >= 8 ? TINT : ''}
                        >
                          <TableCell className="font-mono">{tracker.ip_address}</TableCell>
                          <TableCell className="text-right">
                            <Badge
                              variant={getBadgeVariant(
                                tracker.attempt_count,
                                settings.api_threshold
                              )}
                              className="font-mono"
                            >
                              {tracker.attempt_count}/{settings.api_threshold}
                            </Badge>
                          </TableCell>
                          <TableCell className="font-mono">{tracker.first_attempt_at}</TableCell>
                          <TableCell className="font-mono">{tracker.last_attempt_at}</TableCell>
                          <TableCell className="max-w-[420px] whitespace-normal">
                            <RevealList
                              open={expandedKeys.has(tracker.ip_address)}
                              onToggle={() => toggleKeysExpanded(tracker.ip_address)}
                              label="View Keys (Hashed)"
                              text={tracker.api_keys_tried}
                            />
                          </TableCell>
                          <TableCell>
                            <Button
                              size="xs"
                              variant="danger-outline"
                              onClick={() => handleQuickBan(tracker.ip_address)}
                            >
                              Ban
                            </Button>
                          </TableCell>
                        </TableRow>
                      ))
                    )}
                  </TableBody>
                </Table>
              )}
            </Panel>

            {/* Suspicious IPs (404 Tracker) */}
            <Panel
              title="Suspicious IPs (404 Tracker)"
              meta={isLoading ? undefined : `${suspiciousIPs.length} IPs with 404 errors tracked`}
            >
              {listRows ? (
                <>
                  <ListSortHeader
                    label="IP Address"
                    columns={SUSPICIOUS_SORT_COLUMNS}
                    sort={suspiciousSort}
                    onSort={sortSuspicious}
                  />
                  {isLoading ? (
                    listLoading(4)
                  ) : sortedSuspiciousIPs.length === 0 ? (
                    listEmpty('No suspicious IPs detected')
                  ) : (
                    <ul>
                      {sortedSuspiciousIPs.map((tracker) => (
                        <li
                          key={tracker.ip_address}
                          className={cn(
                            'flex flex-col gap-1 border-b border-grid px-3 py-2.5 text-xs leading-4',
                            tracker.error_count >= 15 && 'bg-loss-soft'
                          )}
                        >
                          <div className="flex items-baseline justify-between gap-3">
                            <span className="truncate font-mono text-sm leading-5 font-medium text-foreground">
                              {tracker.ip_address}
                            </span>
                            <Badge
                              variant={getBadgeVariant(
                                tracker.error_count,
                                settings['404_threshold']
                              )}
                              className="font-mono"
                            >
                              {tracker.error_count}/{settings['404_threshold']}
                            </Badge>
                          </div>
                          <Pair label="First Error">{tracker.first_error_at}</Pair>
                          <Pair label="Last Error">{tracker.last_error_at}</Pair>
                          <div className="flex items-start justify-between gap-3">
                            <div className="min-w-0 flex-1">
                              <RevealList
                                open={expandedPaths.has(tracker.ip_address)}
                                onToggle={() => togglePathsExpanded(tracker.ip_address)}
                                label="View Paths"
                                text={tracker.paths_attempted}
                              />
                            </div>
                            <div className="flex shrink-0 items-center gap-1">
                              <Button
                                size="sm"
                                variant="danger-outline"
                                className={touch}
                                onClick={() => handleQuickBan(tracker.ip_address)}
                              >
                                Ban
                              </Button>
                              <Button
                                size="icon-sm"
                                variant="ghost"
                                aria-label="Clear 404 Tracker"
                                className="max-md:size-11"
                                onClick={() => setClearIP(tracker.ip_address)}
                              >
                                <Trash2 />
                              </Button>
                            </div>
                          </div>
                        </li>
                      ))}
                    </ul>
                  )}
                </>
              ) : (
                <Table className={TABLE}>
                  <TableHeader>
                    <TableRow>
                      <SortableHead
                        label="IP Address"
                        column="ip_address"
                        sort={suspiciousSort}
                        onSort={sortSuspicious}
                      />
                      <SortableHead
                        label="404 Count"
                        column="error_count"
                        sort={suspiciousSort}
                        onSort={sortSuspicious}
                        align="right"
                      />
                      <SortableHead
                        label="First Error"
                        column="first_error_at"
                        sort={suspiciousSort}
                        onSort={sortSuspicious}
                      />
                      <SortableHead
                        label="Last Error"
                        column="last_error_at"
                        sort={suspiciousSort}
                        onSort={sortSuspicious}
                      />
                      <TableHead>Sample Paths</TableHead>
                      <TableHead className="w-[112px]">Actions</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {isLoading ? (
                      <SkeletonRows rows={4} columns={6} />
                    ) : sortedSuspiciousIPs.length === 0 ? (
                      <EmptyRow colSpan={6}>No suspicious IPs detected</EmptyRow>
                    ) : (
                      sortedSuspiciousIPs.map((tracker) => (
                        <TableRow
                          key={tracker.ip_address}
                          className={tracker.error_count >= 15 ? TINT : ''}
                        >
                          <TableCell className="font-mono">{tracker.ip_address}</TableCell>
                          <TableCell className="text-right">
                            <Badge
                              variant={getBadgeVariant(
                                tracker.error_count,
                                settings['404_threshold']
                              )}
                              className="font-mono"
                            >
                              {tracker.error_count}/{settings['404_threshold']}
                            </Badge>
                          </TableCell>
                          <TableCell className="font-mono">{tracker.first_error_at}</TableCell>
                          <TableCell className="font-mono">{tracker.last_error_at}</TableCell>
                          <TableCell className="max-w-[400px] whitespace-normal">
                            <RevealList
                              open={expandedPaths.has(tracker.ip_address)}
                              onToggle={() => togglePathsExpanded(tracker.ip_address)}
                              label="View Paths"
                              text={tracker.paths_attempted}
                            />
                          </TableCell>
                          <TableCell>
                            <div className="flex items-center gap-1">
                              <Button
                                size="xs"
                                variant="danger-outline"
                                onClick={() => handleQuickBan(tracker.ip_address)}
                              >
                                Ban
                              </Button>
                              <Button
                                size="icon-xs"
                                variant="ghost"
                                aria-label="Clear 404 Tracker"
                                onClick={() => setClearIP(tracker.ip_address)}
                              >
                                <Trash2 />
                              </Button>
                            </div>
                          </TableCell>
                        </TableRow>
                      ))
                    )}
                  </TableBody>
                </Table>
              )}
            </Panel>

            {/* Security Threshold Settings */}
            <Panel
              title="Security Threshold Settings"
              meta="Configure auto-ban thresholds and durations"
            >
              <div className="flex flex-col gap-4 p-3 xl:p-4">
                <div className="flex items-center justify-between gap-4 rounded-md bg-raised p-3">
                  <div className="flex min-w-0 flex-col gap-0.5">
                    <Label className="text-sm leading-5 font-semibold text-foreground">
                      Auto-Ban
                    </Label>
                    <p className="text-sm leading-5 text-text-2">
                      {formSettings.auto_ban_enabled
                        ? 'IPs exceeding thresholds will be automatically banned'
                        : 'Automatic banning is disabled — use manual ban only'}
                    </p>
                  </div>
                  <div className="flex shrink-0 items-center gap-2">
                    <span
                      className={cn(
                        'text-sm leading-5',
                        formSettings.auto_ban_enabled ? 'text-text-3' : 'text-foreground'
                      )}
                    >
                      Off
                    </span>
                    <button
                      type="button"
                      role="switch"
                      aria-label="Auto-Ban"
                      aria-checked={formSettings.auto_ban_enabled}
                      onClick={() =>
                        setFormSettings({
                          ...formSettings,
                          auto_ban_enabled: !formSettings.auto_ban_enabled,
                        })
                      }
                      className={cn(
                        // The Switch primitive's look on the page's own button, whose handler stays as it is.
                        'relative inline-flex h-4 w-7 shrink-0 cursor-pointer items-center rounded-full border p-px transition-colors outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring focus-visible:outline-solid disabled:cursor-not-allowed disabled:opacity-50 max-md:before:absolute max-md:before:-inset-3.5',
                        formSettings.auto_ban_enabled
                          ? 'border-brand bg-brand'
                          : 'border-edge bg-raised'
                      )}
                    >
                      <span
                        className={cn(
                          'pointer-events-none block size-3 rounded-full transition-transform',
                          formSettings.auto_ban_enabled
                            ? 'translate-x-3 bg-on-brand'
                            : 'translate-x-0 bg-text-3'
                        )}
                      />
                    </button>
                    <span
                      className={cn(
                        'text-sm leading-5',
                        formSettings.auto_ban_enabled ? 'text-foreground' : 'text-text-3'
                      )}
                    >
                      On
                    </span>
                  </div>
                </div>
                <div
                  className={cn(
                    'grid grid-cols-1 items-end gap-3 md:grid-cols-3 xl:grid-cols-5',
                    !formSettings.auto_ban_enabled && 'pointer-events-none opacity-50'
                  )}
                >
                  <SettingField label="404 Error Threshold" hint="(per day)">
                    <Input
                      type="number"
                      value={formSettings['404_threshold']}
                      onChange={(e) =>
                        setFormSettings({
                          ...formSettings,
                          '404_threshold': parseInt(e.target.value, 10) || 20,
                        })
                      }
                      min={1}
                      max={1000}
                      className={cn('text-right font-mono', touch)}
                    />
                  </SettingField>
                  <SettingField label="404 Ban Duration" hint="(hours)">
                    <Select
                      value={String(formSettings['404_ban_duration'])}
                      onValueChange={(val) =>
                        setFormSettings({
                          ...formSettings,
                          '404_ban_duration': parseInt(val, 10),
                        })
                      }
                    >
                      <SelectTrigger className={selectTouch}>
                        <SelectValue />
                      </SelectTrigger>
                      {DURATION_OPTIONS}
                    </Select>
                  </SettingField>
                  <SettingField label="Invalid API Threshold" hint="(per day)">
                    <Input
                      type="number"
                      value={formSettings.api_threshold}
                      onChange={(e) =>
                        setFormSettings({
                          ...formSettings,
                          api_threshold: parseInt(e.target.value, 10) || 10,
                        })
                      }
                      min={1}
                      max={100}
                      className={cn('text-right font-mono', touch)}
                    />
                  </SettingField>
                  <SettingField label="API Ban Duration" hint="(hours)">
                    <Select
                      value={String(formSettings.api_ban_duration)}
                      onValueChange={(val) =>
                        setFormSettings({
                          ...formSettings,
                          api_ban_duration: parseInt(val, 10),
                        })
                      }
                    >
                      <SelectTrigger className={selectTouch}>
                        <SelectValue />
                      </SelectTrigger>
                      {DURATION_OPTIONS}
                    </Select>
                  </SettingField>
                  <SettingField label="Repeat Offender Limit" hint="(before permanent)">
                    <Input
                      type="number"
                      value={formSettings.repeat_offender_limit}
                      onChange={(e) =>
                        setFormSettings({
                          ...formSettings,
                          repeat_offender_limit: parseInt(e.target.value, 10) || 3,
                        })
                      }
                      min={1}
                      max={10}
                      className={cn('text-right font-mono', touch)}
                    />
                  </SettingField>
                </div>
                <div className="flex flex-col gap-3 md:flex-row md:items-center md:gap-5">
                  <Button
                    onClick={handleSaveSettings}
                    disabled={isSavingSettings}
                    className={cn('md:self-center', touch)}
                  >
                    <Save />
                    {isSavingSettings ? 'Saving...' : 'Save Settings'}
                  </Button>
                  <div className="flex flex-col gap-0.5 text-xs leading-4 text-text-2">
                    <p>
                      <strong className="font-medium text-foreground">404 Threshold:</strong> Number
                      of 404 errors per day before auto-ban
                    </p>
                    <p>
                      <strong className="font-medium text-foreground">API Threshold:</strong> Number
                      of invalid API attempts per day before auto-ban
                    </p>
                    <p>
                      <strong className="font-medium text-foreground">Repeat Limit:</strong> Number
                      of bans before permanent ban
                    </p>
                  </div>
                </div>
              </div>
            </Panel>
          </TabsContent>

          {/* Login Activity Tab */}
          <TabsContent value="login-activity">
            <Panel
              title="Login Activity"
              meta={`${loginAttempts.length} login attempts recorded`}
              actions={
                <div className="grid w-full grid-cols-[minmax(0,1fr)_auto_auto] items-center gap-2 md:flex md:w-auto">
                  <Select value={loginFilter} onValueChange={(v) => setLoginFilter(v)}>
                    <SelectTrigger size="sm" className={cn('md:w-[140px]', selectTouch)}>
                      <SelectValue placeholder="Filter" />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="all">All</SelectItem>
                      <SelectItem value="success">Success</SelectItem>
                      <SelectItem value="failed">Failed</SelectItem>
                      <SelectItem value="resumed">Resumed</SelectItem>
                    </SelectContent>
                  </Select>
                  <Button
                    variant="outline"
                    size="sm"
                    className={touch}
                    onClick={fetchLoginActivity}
                  >
                    <RefreshCw />
                    Refresh
                  </Button>
                  {loginAttempts.length > 0 && (
                    <Button
                      variant="danger-outline"
                      size="sm"
                      className={touch}
                      onClick={handleClearLoginHistory}
                    >
                      <Trash2 />
                      Clear
                    </Button>
                  )}
                </div>
              }
            >
              {listRows ? (
                shownAttempts.length === 0 ? (
                  listEmpty('No login attempts recorded')
                ) : (
                  <ul>
                    {shownAttempts.map((attempt) => (
                      <li
                        key={attemptKeys.get(attempt)}
                        className="flex flex-col gap-1 border-b border-grid px-3 py-2.5 text-xs leading-4"
                      >
                        <div className="flex items-center justify-between gap-3">
                          <span className="inline-flex min-w-0 items-center gap-2">
                            <Badge variant={loginStatusVariant(attempt.status)}>
                              {attempt.status}
                            </Badge>
                            {attempt.login_type ? (
                              <Badge variant="outline" className="font-mono">
                                {attempt.login_type}
                              </Badge>
                            ) : (
                              MISSING
                            )}
                          </span>
                          <span className="shrink-0 font-mono text-text-2">
                            {istTime(attempt.timestamp) ?? MISSING}
                          </span>
                        </div>
                        <div className="flex flex-wrap gap-x-3 gap-y-1">
                          <Pair label="Username">{attempt.username}</Pair>
                          <Pair label="IP Address">{attempt.ip_address || MISSING}</Pair>
                          <Pair label="Broker" mono={false}>
                            {attempt.broker || MISSING}
                          </Pair>
                        </div>
                        <span className="truncate text-text-2" title={attempt.device_info || ''}>
                          {shortDevice(attempt.device_info, 60) ?? MISSING}
                        </span>
                        {attempt.failure_reason && (
                          <Pair label="Details" mono={false}>
                            <span className="text-loss">{attempt.failure_reason}</span>
                          </Pair>
                        )}
                      </li>
                    ))}
                  </ul>
                )
              ) : (
                <Table className={TABLE}>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Time</TableHead>
                      <TableHead>Status</TableHead>
                      <TableHead>Type</TableHead>
                      <TableHead>Username</TableHead>
                      <TableHead>IP Address</TableHead>
                      <TableHead>Broker</TableHead>
                      <TableHead>Device</TableHead>
                      <TableHead>Details</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {shownAttempts.length === 0 ? (
                      <EmptyRow colSpan={8}>No login attempts recorded</EmptyRow>
                    ) : (
                      shownAttempts.map((attempt) => (
                        <TableRow key={attemptKeys.get(attempt)}>
                          <TableCell className="font-mono">
                            {istTime(attempt.timestamp) ?? MISSING}
                          </TableCell>
                          <TableCell>
                            <Badge variant={loginStatusVariant(attempt.status)}>
                              {attempt.status}
                            </Badge>
                          </TableCell>
                          <TableCell>
                            {attempt.login_type ? (
                              <Badge variant="outline" className="font-mono">
                                {attempt.login_type}
                              </Badge>
                            ) : (
                              MISSING
                            )}
                          </TableCell>
                          <TableCell className="font-mono">{attempt.username}</TableCell>
                          <TableCell className="font-mono">
                            {attempt.ip_address || MISSING}
                          </TableCell>
                          <TableCell>{attempt.broker || MISSING}</TableCell>
                          <TableCell
                            className="max-w-[200px] truncate"
                            title={attempt.device_info || ''}
                          >
                            {shortDevice(attempt.device_info, 60) ?? MISSING}
                          </TableCell>
                          <TableCell className="text-text-2">
                            {attempt.failure_reason || ''}
                          </TableCell>
                        </TableRow>
                      ))
                    )}
                  </TableBody>
                </Table>
              )}
            </Panel>
          </TabsContent>

          {/* Active Sessions Tab */}
          <TabsContent value="active-sessions">
            <Panel
              title="Active Sessions"
              meta={`${activeSessions.length} device${activeSessions.length !== 1 ? 's' : ''} currently logged in`}
              actions={
                <Button variant="outline" size="sm" className={touch} onClick={fetchActiveSessions}>
                  <RefreshCw />
                  Refresh
                </Button>
              }
            >
              {listRows ? (
                activeSessions.length === 0 ? (
                  listEmpty('No active sessions')
                ) : (
                  <ul>
                    {activeSessions.map((s) => (
                      <li
                        key={s.session_id}
                        className="flex flex-col gap-1 border-b border-grid px-3 py-2.5 text-xs leading-4"
                      >
                        <div className="flex items-baseline justify-between gap-3">
                          <span className="inline-flex min-w-0 items-baseline gap-2">
                            <span className="truncate font-mono text-sm leading-5 font-medium text-foreground">
                              {s.ip_address || MISSING}
                            </span>
                            <span className="text-text-2">{s.broker || MISSING}</span>
                          </span>
                          {s.session_id === currentSessionId ? (
                            <Badge variant="accent">This device</Badge>
                          ) : (
                            <Badge variant="outline">Active</Badge>
                          )}
                        </div>
                        <Pair label="Login Time">{istTime(s.login_time) ?? MISSING}</Pair>
                        <Pair label="Last Seen">{istTime(s.last_seen) ?? MISSING}</Pair>
                        <span className="truncate text-text-2" title={s.device_info || ''}>
                          {shortDevice(s.device_info, 80) ?? MISSING}
                        </span>
                      </li>
                    ))}
                  </ul>
                )
              ) : (
                <Table className={TABLE}>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Login Time</TableHead>
                      <TableHead>IP Address</TableHead>
                      <TableHead>Broker</TableHead>
                      <TableHead>Device</TableHead>
                      <TableHead>Last Seen</TableHead>
                      <TableHead>Status</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {activeSessions.length === 0 ? (
                      <EmptyRow colSpan={6}>No active sessions</EmptyRow>
                    ) : (
                      activeSessions.map((s) => (
                        <TableRow key={s.session_id}>
                          <TableCell className="font-mono">
                            {istTime(s.login_time) ?? MISSING}
                          </TableCell>
                          <TableCell className="font-mono">{s.ip_address || MISSING}</TableCell>
                          <TableCell>{s.broker || MISSING}</TableCell>
                          <TableCell className="max-w-[250px] truncate" title={s.device_info || ''}>
                            {shortDevice(s.device_info, 80) ?? MISSING}
                          </TableCell>
                          <TableCell className="font-mono">
                            {istTime(s.last_seen) ?? MISSING}
                          </TableCell>
                          <TableCell>
                            {s.session_id === currentSessionId ? (
                              <Badge variant="accent">This device</Badge>
                            ) : (
                              <Badge variant="outline">Active</Badge>
                            )}
                          </TableCell>
                        </TableRow>
                      ))
                    )}
                  </TableBody>
                </Table>
              )}
            </Panel>
          </TabsContent>
        </Tabs>
      </fieldset>

      {/* Unban Confirmation Dialog */}
      <AlertDialog open={!!unbanIP} onOpenChange={() => setUnbanIP(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Confirm Unban</AlertDialogTitle>
            <AlertDialogDescription>
              Are you sure you want to unban IP address{' '}
              <span className="font-mono font-medium text-foreground">{unbanIP}</span>?
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className={touch}>Cancel</AlertDialogCancel>
            <AlertDialogAction onClick={handleUnban} disabled={isUnbanning} className={touch}>
              {isUnbanning ? 'Unbanning...' : 'Unban'}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {/* Clear Tracker Confirmation Dialog */}
      <AlertDialog open={!!clearIP} onOpenChange={() => setClearIP(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Clear 404 Tracker</AlertDialogTitle>
            <AlertDialogDescription>
              Clear 404 tracking data for IP address{' '}
              <span className="font-mono font-medium text-foreground">{clearIP}</span>?
              <span className="mt-2 flex items-center gap-1.5 text-xs leading-4 text-warning">
                <TriangleAlert className="size-4 shrink-0" />
                This will reset the 404 error count for this IP.
              </span>
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className={touch}>Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={handleClearTracker}
              disabled={isClearing}
              className={cn(buttonVariants({ variant: 'destructive' }), touch)}
            >
              {isClearing ? 'Clearing...' : 'Clear'}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}
