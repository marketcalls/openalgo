import {
  AlertCircle,
  AlertTriangle,
  ArrowLeft,
  Bell,
  Bug,
  Check,
  CheckCircle2,
  Copy,
  FileWarning,
  FolderCheck,
  Key,
  Lock,
  Mail,
  Moon,
  Palette,
  PanelLeft,
  PanelTop,
  RefreshCw,
  RotateCcw,
  Send,
  Shield,
  Sun,
  Volume2,
  VolumeX,
  Wrench,
  X,
  XCircle,
} from 'lucide-react'
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Link } from 'react-router'
import { type BrokerList, brokerConfigApi } from '@/api/broker-config'
import { webClient } from '@/api/client'
import {
  AccentMiniature,
  ChartMiniature,
  NavStyleMiniature,
} from '@/components/account/ThemeMiniatures'
import TwoFactorEnforcement from '@/components/auth/TwoFactorEnforcement'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { KeyValueList } from '@/components/ui/key-value-list'
import { Label } from '@/components/ui/label'
import { Progress } from '@/components/ui/progress'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Switch } from '@/components/ui/switch'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { BROKER_SETUP_PATH, initialProfileTab } from '@/lib/brokerProfiles'
import { cn } from '@/lib/utils'
import { type AlertCategories, type ToastPosition, useAlertStore } from '@/stores/alertStore'
import { useAuthStore } from '@/stores/authStore'
import { type NavStyle, type ThemeColor, type ThemeMode, useThemeStore } from '@/stores/themeStore'
import { showToast, toast } from '@/utils/toast'

// Professional themes suitable for trading terminals
const THEME_MODES: { value: ThemeMode; label: string; icon: typeof Sun; description: string }[] = [
  {
    value: 'light',
    label: 'Light',
    icon: Sun,
    description: 'Clean, bright interface for daytime trading',
  },
  {
    value: 'dark',
    label: 'Dark',
    icon: Moon,
    description: 'Reduced eye strain for extended sessions',
  },
]

// Where the menu sits on desktop and tablet; phones keep the bottom bar in both.
const NAV_STYLES: { value: NavStyle; label: string; icon: typeof Sun; description: string }[] = [
  {
    value: 'rail',
    label: 'Side rail',
    icon: PanelLeft,
    description:
      'Menu in a rail on the left that folds to icons. Keeps the most height for charts and tables.',
  },
  {
    value: 'top',
    label: 'Top bar',
    icon: PanelTop,
    description:
      'Menu across the top, as in earlier versions of OpenAlgo. Pages use the full width.',
  },
]

// Accent colors for customization
// Each swatch shows its accent as the current Live look would draw it, and the
// hex beside it names that colour: the light value, the dark one (which the
// swatch also shows in Analyzer), and Ink's own in Analyzer.
const ACCENT_COLORS: {
  value: ThemeColor
  label: string
  color: string
  hex: { light: string; dark: string; analyzer?: string }
}[] = [
  {
    value: 'magenta',
    label: 'Magenta',
    color: 'bg-[#C003A0] dark:bg-[#F94AD3]',
    hex: { light: '#C003A0', dark: '#F94AD3' },
  },
  {
    value: 'violet',
    label: 'Violet',
    color: 'bg-[#7A3FE0] dark:bg-[#B58CFF]',
    hex: { light: '#7A3FE0', dark: '#B58CFF' },
  },
  {
    value: 'ink',
    label: 'Ink',
    color: 'bg-ink',
    hex: { light: '#0F0F0F', dark: '#F3F3F3', analyzer: '#E6F7FA' },
  },
]

// The seven sections, in the order the tabs have always had.
const SECTIONS = [
  { value: 'account', label: 'Account', icon: Lock },
  { value: 'broker', label: 'Broker', icon: Key },
  { value: 'alerts', label: 'Alerts', icon: Bell },
  { value: 'permissions', label: 'System', icon: FolderCheck },
  { value: 'theme', label: 'Theme', icon: Palette },
  { value: 'smtp', label: 'SMTP', icon: Mail },
  { value: 'totp', label: 'TOTP', icon: Shield },
] as const

// Hairlines turn dashed in Analyzer.
const RULE = '[--tw-border-style:var(--rule-style)]'

// Below 1280 a band and a scrolling tab strip sit above the content; from 1280
// the same Tabs list stands as a 240 column beside it. The list keeps its
// horizontal orientation, so the arrow keys move between sections as before.
const SECTION_COLUMN = `shrink-0 xl:w-60 xl:border-r xl:border-line ${RULE}`
const SECTION_BAND = `flex h-11 items-center gap-1 border-b border-line pr-3 md:gap-2 md:px-2 xl:h-auto xl:flex-col xl:items-start xl:gap-3 xl:p-4 ${RULE}`
const SECTION_STRIP = `flex h-11 w-full items-stretch justify-start gap-6 overflow-x-auto border-b border-line px-3 [scrollbar-width:none] md:h-10 md:gap-8 xl:h-auto xl:flex-col xl:gap-0.5 xl:overflow-visible xl:border-b-0 xl:px-0 xl:py-2 ${RULE}`
const SECTION_TRIGGER = cn(
  'flex-none rounded-none px-0',
  'xl:mx-2 xl:h-9 xl:justify-start xl:gap-3 xl:rounded-md xl:px-2 xl:font-normal xl:hover:bg-raised',
  'xl:data-[state=active]:bg-pressed xl:data-[state=active]:font-medium',
  // From 1280 the underline becomes a 2px rule at the column's left edge.
  'xl:after:inset-y-0 xl:after:-left-2 xl:after:right-auto xl:after:h-auto xl:after:w-0.5'
)

// Panels tile on hairlines: no gaps and no rounded boxes, one rule below each.
const PANEL = 'border-0 border-b'
const ASIDE = `lg:border-l lg:border-line ${RULE}`
// The lead band and the two explanation alerts are text on the surface, not boxes.
const LEAD = `rounded-none border-0 border-b border-line bg-surface p-3 xl:p-4 ${RULE}`
const LEAD_TITLE = 'mb-0.5 text-sm leading-5 font-semibold'
const ALERT_PANEL = `rounded-none border-0 border-b border-line bg-surface p-0 [--card-pad:12px] xl:[--card-pad:16px] ${RULE}`
const ALERT_PANEL_TITLE = `mb-0 flex min-h-10 items-center border-b border-line px-(--card-pad) py-2 text-sm leading-5 font-semibold ${RULE}`
const BODY_LEAD = 'p-(--card-pad)'
const PAD = 'px-(--card-pad)'
// Issue and warning lines line up with the path, past the 16 icon and its 12 gap.
const STRIP = 'pr-(--card-pad) pl-[calc(var(--card-pad)+28px)]'
const MICRO =
  'text-text-3 text-xs leading-4 font-medium tracking-[0.06em] uppercase font-stretch-[90%]'

// Controls are 36 on desktop and tablet, 44 on a phone.
const FIELD = 'h-11 md:h-9'
const ACTION = 'h-11 w-full md:h-9 md:w-auto'
const HEADER_ACTION = 'h-11 flex-1 md:h-7 md:flex-none'
// The "Changed from:" badge sits at the right of its field's label row.
const URL_FIELD =
  'grid min-w-0 grid-cols-[auto_minmax(0,1fr)] content-start items-center gap-x-3 gap-y-2'
const CHANGED_FROM =
  'col-start-2 row-start-1 h-auto max-w-full justify-self-end text-right whitespace-normal break-all'

const SETTING_ROW = `flex min-h-14 items-center justify-between gap-4 border-t border-line px-(--card-pad) py-3 ${RULE}`
const SETTING_HELP = 'text-xs leading-4 text-text-2'
const NUMBER_ROW = `grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-0.5 border-t border-line px-(--card-pad) py-3 ${RULE}`
const NUMBER_INPUT = 'col-start-2 row-span-2 row-start-1 h-11 w-20 text-right font-mono md:h-9'

const HELP_HEADING = 'mb-2 text-sm leading-5 font-medium text-foreground'
const HELP_LEAD = 'font-medium text-foreground'
const HELP_CODE = 'rounded-sm bg-raised px-1 font-mono text-foreground'

function tileClass(isSelected: boolean): string {
  return cn(
    'flex w-full items-start gap-3 rounded-md border p-3 text-left transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring',
    isSelected ? 'border-brand ring-1 ring-brand ring-inset' : 'border-line hover:border-text-3'
  )
}

// A tile with its picture above the words (decision 43).
const TILE_WITH_PICTURE = 'flex-col items-stretch'

function tileIconClass(isSelected: boolean): string {
  return cn(
    'flex size-8 shrink-0 items-center justify-center rounded-md',
    isSelected ? 'bg-brand-soft text-brand' : 'bg-raised text-text-2'
  )
}

interface ProfileData {
  username: string
  smtp_settings: {
    smtp_server: string
    smtp_port: number
    smtp_username: string
    smtp_password: boolean
    smtp_use_tls: boolean
    smtp_from_email: string
    smtp_helo_hostname: string
  } | null
  qr_code: string | null
  totp_secret: string | null
}

interface PasswordRequirements {
  length: boolean
  uppercase: boolean
  lowercase: boolean
  number: boolean
  special: boolean
}

interface BrokerCredentials {
  broker_api_key: string
  broker_api_key_raw_length: number
  broker_api_secret: string
  broker_api_secret_raw_length: number
  broker_api_key_market: string
  broker_api_key_market_raw_length: number
  broker_api_secret_market: string
  broker_api_secret_market_raw_length: number
  redirect_url: string
  current_broker: string
  valid_brokers: string[]
  ngrok_allow: boolean
  host_server: string
  websocket_url: string
  server_status?: {
    flask: { host: string; port: string }
    websocket: { host: string; port: string }
    zmq: { host: string; port: string }
  }
}

interface PermissionCheck {
  path: string
  full_path: string
  description: string
  exists: boolean
  expected_mode: string
  expected_rwx: string
  actual_mode: string | null
  actual_rwx: string | null
  is_correct: boolean
  is_sensitive: boolean
  is_directory?: boolean
  issue: string | null
  warning: string | null
}

interface PermissionsData {
  platform: string
  base_path: string
  is_windows: boolean
  all_correct: boolean
  checks: PermissionCheck[]
}

// Toast position options
const TOAST_POSITIONS: { value: ToastPosition; label: string }[] = [
  { value: 'top-left', label: 'Top Left' },
  { value: 'top-center', label: 'Top Center' },
  { value: 'top-right', label: 'Top Right' },
  { value: 'bottom-left', label: 'Bottom Left' },
  { value: 'bottom-center', label: 'Bottom Center' },
  { value: 'bottom-right', label: 'Bottom Right' },
]

// Alert category descriptions - organized by groups
const ALERT_CATEGORIES_REALTIME: {
  key: keyof AlertCategories
  label: string
  description: string
}[] = [
  {
    key: 'orders',
    label: 'Order Notifications',
    description: 'Real-time BUY/SELL order placement, cancellation, and modification alerts',
  },
  {
    key: 'analyzer',
    label: 'Analyzer Mode',
    description: 'Real-time sandbox/analyzer mode operation notifications',
  },
  {
    key: 'system',
    label: 'System Alerts',
    description: 'Password changes, master contract downloads, and system events',
  },
  {
    key: 'actionCenter',
    label: 'Action Center',
    description: 'Pending order notifications in semi-auto mode',
  },
]

const ALERT_CATEGORIES_TRADING: {
  key: keyof AlertCategories
  label: string
  description: string
}[] = [
  {
    key: 'positions',
    label: 'Positions',
    description: 'Position close/update operations and P&L notifications',
  },
  {
    key: 'chartink',
    label: 'Chartink',
    description: 'Chartink strategy operations and scanner integrations',
  },
]

const ALERT_CATEGORIES_DATA: {
  key: keyof AlertCategories
  label: string
  description: string
}[] = [
  {
    key: 'historify',
    label: 'Historify',
    description: 'Historical data jobs, file uploads, downloads, and schedules',
  },
  {
    key: 'pythonStrategy',
    label: 'Python Strategy',
    description: 'Python strategy uploads, execution, logs, and scheduling',
  },
  {
    key: 'flow',
    label: 'Flow Workflows',
    description: 'Visual workflow creation, execution, and management',
  },
]

const ALERT_CATEGORIES_ADMIN: {
  key: keyof AlertCategories
  label: string
  description: string
}[] = [
  {
    key: 'telegram',
    label: 'Telegram Bot',
    description: 'Telegram bot operations, broadcasts, and user management',
  },
  {
    key: 'admin',
    label: 'Admin Panel',
    description: 'Market timings, holidays, freeze quantities, and admin settings',
  },
  {
    key: 'monitoring',
    label: 'Monitoring',
    description: 'Health monitor, latency dashboard, and security alerts',
  },
  {
    key: 'clipboard',
    label: 'Clipboard',
    description: 'Copy to clipboard confirmation messages',
  },
]

export default function ProfilePage() {
  const user = useAuthStore((s) => s.user)
  const { mode, color, appMode, nav, setMode, setColor, setNav } = useThemeStore()
  const alertStore = useAlertStore()
  // The broker page links here with ?tab=broker.
  const [activeTab, setActiveTab] = useState(() => initialProfileTab('account'))
  const [isLoading, setIsLoading] = useState(true)
  const sectionStrip = useRef<HTMLDivElement>(null)
  const sectionStripPlaced = useRef(false)

  // Below 768 the seven sections scroll sideways, so the open one is brought
  // into view: at once on first paint (a link to ?tab=totp), smoothly after a
  // change. Only the strip scrolls; focus and the page stay where they are.
  useLayoutEffect(() => {
    if (isLoading) return
    const strip = sectionStrip.current
    // Matched by value, not a selector: ?tab= is whatever the address says.
    const current = Array.from(strip?.querySelectorAll<HTMLElement>('[data-section]') ?? []).find(
      (tab) => tab.dataset.section === activeTab
    )
    if (!strip || !current) return
    const first = !sectionStripPlaced.current
    sectionStripPlaced.current = true
    if (strip.scrollWidth <= strip.clientWidth) return
    const edge = Number.parseFloat(getComputedStyle(strip).paddingLeft) || 0
    const box = strip.getBoundingClientRect()
    const tab = current.getBoundingClientRect()
    let shift = 0
    if (tab.left < box.left + edge) shift = tab.left - box.left - edge
    else if (tab.right > box.right - edge) shift = tab.right - box.right + edge
    if (shift === 0) return
    const still = first || window.matchMedia('(prefers-reduced-motion: reduce)').matches
    strip.scrollTo({ left: strip.scrollLeft + shift, behavior: still ? 'auto' : 'smooth' })
  }, [activeTab, isLoading])
  const [profileData, setProfileData] = useState<ProfileData | null>(null)

  // Password form state
  const [oldPassword, setOldPassword] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [passwordRequirements, setPasswordRequirements] = useState<PasswordRequirements>({
    length: false,
    uppercase: false,
    lowercase: false,
    number: false,
    special: false,
  })
  const [isChangingPassword, setIsChangingPassword] = useState(false)

  // SMTP form state
  const [smtpServer, setSmtpServer] = useState('smtp.gmail.com')
  const [smtpPort, setSmtpPort] = useState('587')
  const [smtpUsername, setSmtpUsername] = useState('')
  const [smtpPassword, setSmtpPassword] = useState('')
  const [smtpFromEmail, setSmtpFromEmail] = useState('')
  const [smtpHeloHostname, setSmtpHeloHostname] = useState('smtp.gmail.com')
  const [smtpUseTls, setSmtpUseTls] = useState(true)
  const [isSavingSmtp, setIsSavingSmtp] = useState(false)
  const [testEmail, setTestEmail] = useState('')
  const [isSendingTest, setIsSendingTest] = useState(false)
  const [isDebugging, setIsDebugging] = useState(false)
  const [debugResult, setDebugResult] = useState<{
    success: boolean
    message: string
    details?: string[]
  } | null>(null)

  // Server settings state (ngrok, host server, WebSocket URL)
  const [brokerCredentials, setBrokerCredentials] = useState<BrokerCredentials | null>(null)
  // The brokers with saved keys and the one logged in, for the Broker tab's
  // summary. Keys are edited on the Broker Configuration page.
  const [brokerList, setBrokerList] = useState<BrokerList | null>(null)
  const [brokerListError, setBrokerListError] = useState<string | null>(null)
  const [ngrokEnabled, setNgrokEnabled] = useState(false)
  const [hostServer, setHostServer] = useState('')
  const [websocketUrl, setWebsocketUrl] = useState('')
  const [isSavingNgrok, setIsSavingNgrok] = useState(false)
  const [showRestartDialog, setShowRestartDialog] = useState(false)

  // Permissions state
  const [permissionsData, setPermissionsData] = useState<PermissionsData | null>(null)
  const [isLoadingPermissions, setIsLoadingPermissions] = useState(false)
  const [isFixingPermissions, setIsFixingPermissions] = useState(false)

  // Check if in analyzer mode (theme changes blocked)
  const isAnalyzerMode = appMode === 'analyzer'
  // The Theme tab's pictures: the trader's initial in the chart's avatar, and
  // the look whose hex each accent tile names.
  const initial = user?.username?.charAt(0).toUpperCase()
  const accentLook = isAnalyzerMode ? 'analyzer' : mode

  // biome-ignore lint/correctness/useExhaustiveDependencies: one-time data load on mount; fetchProfileData/fetchBrokerCredentials are stable per-render fetchers and must not refire when their closures are recreated.
  useEffect(() => {
    fetchProfileData()
    fetchBrokerCredentials()
    fetchBrokerList()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const fetchProfileData = async () => {
    try {
      const response = await webClient.get<{ status: string; data: ProfileData }>(
        '/auth/profile-data'
      )
      if (response.data.status === 'success') {
        setProfileData(response.data.data)

        // Populate SMTP form with existing settings
        const smtp = response.data.data.smtp_settings
        if (smtp) {
          setSmtpServer(smtp.smtp_server || 'smtp.gmail.com')
          setSmtpPort(String(smtp.smtp_port || 587))
          setSmtpUsername(smtp.smtp_username || '')
          setSmtpFromEmail(smtp.smtp_from_email || '')
          setSmtpHeloHostname(smtp.smtp_helo_hostname || 'smtp.gmail.com')
          setSmtpUseTls(smtp.smtp_use_tls !== false)
          setTestEmail(smtp.smtp_username || '')
        }
      }
    } catch (_error) {
      showToast.error('Failed to load profile data', 'admin')
    } finally {
      setIsLoading(false)
    }
  }

  const fetchBrokerCredentials = async () => {
    try {
      const response = await webClient.get<{ status: string; data: BrokerCredentials }>(
        '/api/broker/credentials'
      )
      if (response.data.status === 'success') {
        setBrokerCredentials(response.data.data)
        setNgrokEnabled(response.data.data.ngrok_allow)
        setHostServer(response.data.data.host_server)
        setWebsocketUrl(response.data.data.websocket_url || '')
      }
    } catch (_error) {}
  }

  const fetchBrokerList = async () => {
    try {
      setBrokerList(await brokerConfigApi.list())
      setBrokerListError(null)
    } catch (e) {
      setBrokerListError(e instanceof Error ? e.message : 'Could not load your brokers.')
    }
  }

  const fetchPermissions = async () => {
    setIsLoadingPermissions(true)
    try {
      const response = await webClient.get<{ status: string; data: PermissionsData }>(
        '/api/system/permissions'
      )
      if (response.data.status === 'success') {
        setPermissionsData(response.data.data)
      }
    } catch (_error) {
      showToast.error('Failed to load permission status', 'admin')
    } finally {
      setIsLoadingPermissions(false)
    }
  }

  const handleFixPermissions = async () => {
    setIsFixingPermissions(true)
    try {
      const response = await webClient.post<{
        status: string
        data: {
          fixed: Array<{ path: string; action: string }>
          failed: Array<{ path: string; error: string }>
          message: string
        }
      }>('/api/system/permissions/fix')

      if (response.data.status === 'success') {
        const { fixed, failed, message } = response.data.data
        if (fixed.length > 0) {
          showToast.success(`Fixed ${fixed.length} permission issues`, 'admin')
        }
        if (failed.length > 0) {
          showToast.warning(`${failed.length} issues could not be fixed automatically`, 'admin')
        }
        if (fixed.length === 0 && failed.length === 0) {
          showToast.info(message, 'admin')
        }
        // Refresh permissions after fix
        await fetchPermissions()
      } else {
        showToast.error('Failed to fix permissions', 'admin')
      }
    } catch (_error) {
      showToast.error('Failed to fix permissions', 'admin')
    } finally {
      setIsFixingPermissions(false)
    }
  }

  const hasNgrokChanges = Boolean(
    ngrokEnabled !== brokerCredentials?.ngrok_allow ||
      (hostServer && hostServer !== brokerCredentials?.host_server) ||
      (websocketUrl && websocketUrl !== brokerCredentials?.websocket_url)
  )

  const handleNgrokSave = async () => {
    setIsSavingNgrok(true)
    try {
      // Send as JSON for more reliable handling
      const payload: {
        ngrok_allow: string
        host_server?: string
        websocket_url?: string
      } = {
        ngrok_allow: ngrokEnabled ? 'TRUE' : 'FALSE',
      }
      if (hostServer) {
        payload.host_server = hostServer
      }
      if (websocketUrl) {
        payload.websocket_url = websocketUrl
      }

      const response = await webClient.post<{
        status: string
        message: string
        restart_required?: boolean
      }>('/api/broker/credentials', payload)

      if (response.data.status === 'success') {
        showToast.success(response.data.message, 'admin')
        // Update local brokerCredentials state to reflect saved values
        // Don't re-fetch from server since env vars won't update until restart
        if (brokerCredentials) {
          setBrokerCredentials({
            ...brokerCredentials,
            ngrok_allow: ngrokEnabled,
            host_server: hostServer || brokerCredentials.host_server,
            websocket_url: websocketUrl || brokerCredentials.websocket_url,
          })
        }
        // Show restart dialog
        setShowRestartDialog(true)
      } else {
        showToast.error(response.data.message || 'Failed to save settings', 'admin')
      }
    } catch (error: unknown) {
      const err = error as { response?: { data?: { message?: string } } }
      showToast.error(err.response?.data?.message || 'Failed to save settings', 'admin')
    } finally {
      setIsSavingNgrok(false)
    }
  }

  // Password validation
  const checkPasswordRequirements = useCallback((password: string) => {
    const requirements: PasswordRequirements = {
      length: password.length >= 8,
      uppercase: /[A-Z]/.test(password),
      lowercase: /[a-z]/.test(password),
      number: /[0-9]/.test(password),
      special: /[!@#$%^&*]/.test(password),
    }
    setPasswordRequirements(requirements)
    return Object.values(requirements).every(Boolean)
  }, [])

  useEffect(() => {
    checkPasswordRequirements(newPassword)
  }, [newPassword, checkPasswordRequirements])

  const getPasswordStrength = () => {
    const metCount = Object.values(passwordRequirements).filter(Boolean).length
    if (metCount === 0) return { percentage: 0, label: 'None', tone: 'loss' as const }
    if (metCount <= 2) return { percentage: 40, label: 'Weak', tone: 'loss' as const }
    if (metCount <= 3) return { percentage: 60, label: 'Fair', tone: 'warning' as const }
    if (metCount <= 4) return { percentage: 80, label: 'Good', tone: 'profit' as const }
    return { percentage: 100, label: 'Strong', tone: 'profit' as const }
  }

  const passwordsMatch = newPassword === confirmPassword && confirmPassword !== ''
  const meetsAllRequirements = Object.values(passwordRequirements).every(Boolean)
  const canSubmitPassword = passwordsMatch && meetsAllRequirements && oldPassword !== ''

  // Set before the first await, so a second Enter pressed before the page has
  // re-rendered cannot send the change twice.
  const changingPassword = useRef(false)
  const handleChangePassword = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!canSubmitPassword || changingPassword.current) return

    changingPassword.current = true
    setIsChangingPassword(true)
    try {
      const formData = new FormData()
      formData.append('old_password', oldPassword)
      formData.append('new_password', newPassword)
      formData.append('confirm_password', confirmPassword)

      const response = await webClient.post<{ status: string; message: string }>(
        '/auth/change-password',
        formData
      )

      if (response.data.status === 'success') {
        showToast.success(response.data.message || 'Password changed successfully', 'system')
        setOldPassword('')
        setNewPassword('')
        setConfirmPassword('')
      } else {
        showToast.error(response.data.message || 'Failed to change password', 'system')
      }
    } catch (error: unknown) {
      const err = error as { response?: { data?: { message?: string } } }
      showToast.error(err.response?.data?.message || 'Failed to change password', 'system')
    } finally {
      changingPassword.current = false
      setIsChangingPassword(false)
    }
  }

  const handleSaveSmtp = async (e: React.FormEvent) => {
    e.preventDefault()
    setIsSavingSmtp(true)
    try {
      const formData = new FormData()
      formData.append('smtp_server', smtpServer)
      formData.append('smtp_port', smtpPort)
      formData.append('smtp_username', smtpUsername)
      if (smtpPassword) {
        formData.append('smtp_password', smtpPassword)
      }
      formData.append('smtp_from_email', smtpFromEmail)
      formData.append('smtp_helo_hostname', smtpHeloHostname)
      if (smtpUseTls) {
        formData.append('smtp_use_tls', 'on')
      }

      const response = await webClient.post<{ status: string; message: string }>(
        '/auth/smtp-config',
        formData
      )

      if (response.data.status === 'success') {
        showToast.success(response.data.message || 'SMTP settings saved successfully', 'admin')
        setSmtpPassword('') // Clear password field after save
      } else {
        showToast.error(response.data.message || 'Failed to save SMTP settings', 'admin')
      }
    } catch (error: unknown) {
      const err = error as { response?: { data?: { message?: string } } }
      showToast.error(err.response?.data?.message || 'Failed to save SMTP settings', 'admin')
    } finally {
      setIsSavingSmtp(false)
    }
  }

  const handleTestEmail = async () => {
    if (!testEmail) {
      showToast.error('Please enter an email address to test', 'admin')
      return
    }

    setIsSendingTest(true)
    setDebugResult(null)
    try {
      const formData = new FormData()
      formData.append('test_email', testEmail)

      const response = await webClient.post<{ success: boolean; message: string }>(
        '/auth/test-smtp',
        formData
      )

      if (response.data.success) {
        showToast.success(response.data.message || 'Test email sent successfully', 'admin')
      } else {
        showToast.error(response.data.message || 'Failed to send test email', 'admin')
      }
    } catch (error: unknown) {
      const err = error as { response?: { data?: { message?: string } } }
      showToast.error(err.response?.data?.message || 'Failed to send test email', 'admin')
    } finally {
      setIsSendingTest(false)
    }
  }

  const handleDebugSmtp = async () => {
    setIsDebugging(true)
    setDebugResult(null)
    try {
      const response = await webClient.post<{
        success: boolean
        message: string
        details?: string[]
      }>('/auth/debug-smtp', {})
      setDebugResult(response.data)
    } catch (error: unknown) {
      const err = error as { response?: { data?: { message?: string } } }
      setDebugResult({
        success: false,
        message: err.response?.data?.message || 'Failed to debug SMTP',
        details: [],
      })
    } finally {
      setIsDebugging(false)
    }
  }

  // Layout, not colour, so it stays open in Analyzer Mode.
  const handleNavStyleChange = (style: (typeof NAV_STYLES)[number]) => {
    setNav(style.value)
    showToast.success(`Navigation set to ${style.label}`, 'system')
  }

  const handleThemeModeChange = (newMode: ThemeMode) => {
    if (isAnalyzerMode) {
      showToast.error('Cannot change theme while in Analyzer Mode', 'system')
      return
    }
    setMode(newMode)
    showToast.success(`Theme changed to ${newMode}`, 'system')
  }

  const handleAccentColorChange = (newColor: ThemeColor) => {
    if (isAnalyzerMode) {
      showToast.error('Cannot change theme while in Analyzer Mode', 'system')
      return
    }
    setColor(newColor)
    showToast.success(`Accent color changed to ${newColor}`, 'system')
  }

  const handleResetTheme = () => {
    if (isAnalyzerMode) {
      showToast.error('Cannot change theme while in Analyzer Mode', 'system')
      return
    }
    setMode('light')
    setColor('magenta')
    showToast.success('Theme reset to default', 'system')
  }

  const copyToClipboard = (text: string) => {
    navigator.clipboard
      .writeText(text)
      .then(() => {
        showToast.success('Copied to clipboard', 'clipboard')
      })
      .catch(() => {
        showToast.error('Failed to copy', 'clipboard')
      })
  }

  const strength = getPasswordStrength()

  // From 1280 the section list runs the full height between the top bar and the
  // status strip: the 48 top bar and 28 strip in the side rail frame; the 48 bar
  // with its 1 rule, the 40 title row and the strip under the classic top bar.
  const pageFrame = cn(
    'flex flex-col',
    nav === 'top' ? 'xl:min-h-[calc(100dvh-117px)]' : 'xl:min-h-[calc(100dvh-76px)]'
  )

  if (isLoading) {
    return (
      <div data-page-flush className={pageFrame}>
        <div className="flex flex-1 flex-col xl:flex-row">
          <div aria-hidden="true" className={SECTION_COLUMN}>
            <div className={SECTION_BAND}>
              <span className="inline-flex size-11 shrink-0 items-center justify-center text-text-2 md:size-8 xl:-m-1.5 xl:size-7">
                <ArrowLeft className="size-4" />
              </span>
              <Skeleton className="h-3 w-56 xl:w-40" />
            </div>
            <div className={cn(SECTION_STRIP, 'items-center xl:items-stretch')}>
              {SECTIONS.map(({ value, label, icon: Icon }) => (
                <span
                  key={value}
                  className="flex shrink-0 items-center gap-3 text-sm text-text-2 xl:mx-2 xl:h-9 xl:px-2"
                >
                  <Icon className="hidden size-4 xl:block" />
                  {label}
                </span>
              ))}
            </div>
          </div>
          <div className="min-w-0 flex-1 lg:grid lg:grid-cols-[minmax(0,1fr)_320px] lg:items-start">
            <div className="space-y-4 border-b border-line p-3 xl:p-4">
              <Skeleton className="h-4 w-40" />
              <Skeleton className="h-9 w-full" />
              <Skeleton className="h-9 w-full" />
              <Skeleton className="h-9 w-full" />
            </div>
            <div className="hidden space-y-4 border-b border-l border-line p-3 lg:block xl:p-4">
              <Skeleton className="h-4 w-32" />
              <Skeleton className="h-9 w-full" />
            </div>
          </div>
        </div>
      </div>
    )
  }

  return (
    <div data-page-flush className={pageFrame}>
      {/* The top bar shows the page title; the heading stays for assistive tech. */}
      <h1 className="sr-only">Profile Settings</h1>

      <Tabs
        value={activeTab}
        onValueChange={(value) => {
          setActiveTab(value)
          // Fetch permissions when tab is selected
          if (value === 'permissions' && !permissionsData) {
            fetchPermissions()
          }
        }}
        className="flex-1 gap-0 xl:flex-row"
      >
        {/* A band and a tab strip below 1280, the 240 section list beside the content above it. */}
        <div className={SECTION_COLUMN}>
          <div className={SECTION_BAND}>
            <Link
              to="/dashboard"
              aria-label="Back to Dashboard"
              className="inline-flex size-11 shrink-0 items-center justify-center rounded-md text-text-2 transition-colors hover:bg-raised hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring md:size-8 xl:-m-1.5 xl:size-7"
            >
              <ArrowLeft className="h-4 w-4" />
            </Link>
            <p className="min-w-0 truncate text-xs leading-4 text-text-2 md:text-sm md:leading-5 xl:text-xs xl:leading-4 xl:whitespace-normal">
              Manage your account settings and security preferences
            </p>
          </div>
          <TabsList ref={sectionStrip} className={SECTION_STRIP}>
            {SECTIONS.map(({ value, label, icon: Icon }) => (
              <TabsTrigger
                key={value}
                value={value}
                data-section={value}
                className={SECTION_TRIGGER}
              >
                <Icon className="hidden xl:block" />
                <span>{label}</span>
              </TabsTrigger>
            ))}
          </TabsList>
        </div>

        <div className="min-w-0 flex-1">
          {/* Account Tab */}
          <TabsContent value="account" className="lg:grid lg:grid-cols-[minmax(0,1fr)_320px]">
            {/* Account Info: first in the one-column layout, the aside beside Change Password from 1024. */}
            <Card className={cn(PANEL, ASIDE, 'lg:col-start-2 lg:row-start-1')}>
              <CardHeader>
                <CardTitle>Account Information</CardTitle>
              </CardHeader>
              <CardContent className="grid grid-cols-2 gap-4 lg:grid-cols-1">
                <div className="space-y-2">
                  <Label>Username</Label>
                  <Input
                    className={FIELD}
                    value={user?.username || profileData?.username || ''}
                    disabled
                  />
                </div>
                <div className="space-y-2">
                  <Label>Account Type</Label>
                  <div className="flex min-h-11 items-center md:min-h-9 lg:min-h-0">
                    <Badge variant="secondary">Administrator</Badge>
                  </div>
                </div>
              </CardContent>
            </Card>

            {/* Password Change */}
            <Card className={cn(PANEL, 'lg:col-start-1 lg:row-start-1')}>
              <CardHeader>
                <CardTitle>Change Password</CardTitle>
              </CardHeader>
              <CardContent>
                <form onSubmit={handleChangePassword} className="space-y-4">
                  <div className="space-y-2">
                    <Label>Current Password</Label>
                    <Input
                      className={FIELD}
                      type="password"
                      placeholder="Enter your current password"
                      value={oldPassword}
                      onChange={(e) => setOldPassword(e.target.value)}
                    />
                  </div>

                  <div className="space-y-2">
                    <Label>New Password</Label>
                    <Input
                      className={FIELD}
                      type="password"
                      placeholder="Enter your new password"
                      value={newPassword}
                      onChange={(e) => setNewPassword(e.target.value)}
                    />
                  </div>

                  <div className="space-y-2">
                    <Label>Confirm New Password</Label>
                    <Input
                      className={FIELD}
                      type="password"
                      placeholder="Confirm your new password"
                      value={confirmPassword}
                      onChange={(e) => setConfirmPassword(e.target.value)}
                    />
                    {confirmPassword && (
                      <p className={cn('text-xs', passwordsMatch ? 'text-profit' : 'text-loss')}>
                        {passwordsMatch ? 'Passwords match' : 'Passwords do not match'}
                      </p>
                    )}
                  </div>

                  {/* Password Strength */}
                  <div className="space-y-3 rounded-md border border-line p-3 md:p-4">
                    <div className="flex justify-between text-sm">
                      <span>Strength</span>
                      <span className="font-medium">{strength.label}</span>
                    </div>
                    <Progress value={strength.percentage} tone={strength.tone} />

                    <div className="grid grid-cols-2 gap-x-4 gap-y-2 text-xs">
                      {Object.entries(passwordRequirements).map(([key, met]) => (
                        <div
                          key={key}
                          className={cn(
                            'flex items-center gap-2',
                            met ? 'text-foreground' : 'text-text-2'
                          )}
                        >
                          {met ? (
                            <Check className="size-3.5 text-profit" />
                          ) : (
                            <X className="size-3.5 text-text-3" />
                          )}
                          <span>
                            {key === 'length' && '8+ chars'}
                            {key === 'uppercase' && 'A-Z'}
                            {key === 'lowercase' && 'a-z'}
                            {key === 'number' && '0-9'}
                            {key === 'special' && 'Special (@#$%^&*)'}
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>

                  <Button
                    type="submit"
                    size="lg"
                    className={ACTION}
                    disabled={!canSubmitPassword || isChangingPassword}
                  >
                    {isChangingPassword ? (
                      <>
                        <RefreshCw className="h-4 w-4 animate-spin" />
                        Changing...
                      </>
                    ) : (
                      <>
                        <Lock className="h-4 w-4" />
                        Change Password
                      </>
                    )}
                  </Button>
                </form>
              </CardContent>
            </Card>
          </TabsContent>

          {/* Broker Tab: OpenAlgo Desktop's screen, so its cards, order and words stay. */}
          <TabsContent value="broker">
            {/* One place to edit broker keys (Broker Configuration); this tab
                shows a summary and links to it and to Select Broker. */}
            <Alert className={LEAD}>
              <AlertTitle className={LEAD_TITLE}>Broker API Credentials</AlertTitle>
              <AlertDescription className="text-text-2">
                Keys are saved per broker, for as many brokers as you like, and one broker is logged
                in at a time. Changes apply as soon as you save them on the Broker Configuration
                page.
              </AlertDescription>
            </Alert>

            <Card className={PANEL}>
              <CardHeader>
                <CardTitle>Brokers</CardTitle>
              </CardHeader>
              <CardContent className="space-y-4">
                <CardDescription>
                  The broker logged in now and the brokers with saved keys
                </CardDescription>
                {brokerListError && (
                  <Alert variant="destructive">
                    <AlertDescription>{brokerListError}</AlertDescription>
                  </Alert>
                )}
                <div className="flex flex-col gap-4 md:flex-row md:flex-wrap md:items-end md:gap-x-10">
                  <div className="space-y-2">
                    <Label className={MICRO}>Logged in</Label>
                    <div data-testid="broker-logged-in">
                      {(() => {
                        const live = brokerList?.brokers.find((b) => b.active)
                        return live ? (
                          <Badge variant="profit">{live.name}</Badge>
                        ) : (
                          <span className="text-sm text-text-2">No broker logged in</span>
                        )
                      })()}
                    </div>
                  </div>
                  <div className="min-w-0 space-y-2">
                    <Label className={MICRO}>Configured brokers</Label>
                    <div className="flex flex-wrap gap-2" data-testid="broker-configured">
                      {(brokerList?.brokers ?? []).filter((b) => b.configured).length === 0 ? (
                        <span className="text-sm text-text-2">None yet</span>
                      ) : (
                        (brokerList?.brokers ?? [])
                          .filter((b) => b.configured)
                          .sort((a, b) => a.name.localeCompare(b.name))
                          .map((b) => (
                            <Badge key={b.id} variant={b.active ? 'profit' : 'secondary'}>
                              {b.name}
                            </Badge>
                          ))
                      )}
                    </div>
                  </div>
                  <div className="flex flex-col gap-2 md:ml-auto md:flex-row md:flex-wrap">
                    <Button asChild variant="secondary" size="lg" className={ACTION}>
                      <Link to="/broker">Select Broker</Link>
                    </Button>
                    <Button asChild variant="outline" size="lg" className={ACTION}>
                      <Link to={BROKER_SETUP_PATH}>Broker Configuration</Link>
                    </Button>
                  </div>
                </div>
              </CardContent>
            </Card>

            {/* Server Status Card */}
            {brokerCredentials?.server_status && (
              <Card className={PANEL}>
                <CardHeader>
                  <CardTitle>Server Status</CardTitle>
                </CardHeader>
                <CardContent className="p-0">
                  <CardDescription className={BODY_LEAD}>
                    Running services and their configured ports
                  </CardDescription>
                  <div className="grid md:grid-cols-3">
                    {[
                      { name: 'Flask App', ...brokerCredentials.server_status.flask },
                      { name: 'WebSocket', ...brokerCredentials.server_status.websocket },
                      { name: 'ZeroMQ', ...brokerCredentials.server_status.zmq },
                    ].map((service) => (
                      <div
                        key={service.name}
                        className={cn(
                          'flex items-center justify-between gap-3 border-t border-line py-3 md:flex-col md:items-start md:justify-start md:gap-1.5 md:border-l md:first:border-l-0',
                          PAD,
                          RULE
                        )}
                      >
                        {/* "Running" is fixed text, not a health check: a status pill, not a green badge. */}
                        <Badge
                          variant="status-done"
                          className="order-last bg-raised px-2 md:order-none"
                        >
                          Running
                        </Badge>
                        <div className="min-w-0">
                          <span className="block text-sm font-medium">{service.name}</span>
                          <span className="block font-mono text-xs text-text-2">
                            {service.host}:{service.port}
                          </span>
                        </div>
                      </div>
                    ))}
                  </div>
                </CardContent>
              </Card>
            )}

            {/* Ngrok Configuration - Separate Card */}
            <Card className={PANEL}>
              <CardHeader>
                <CardTitle>Server Configuration</CardTitle>
              </CardHeader>
              <CardContent className="space-y-4">
                <CardDescription>
                  Configure ngrok for receiving webhook alerts from external services like
                  TradingView, Chartink, GoCharting, etc.
                </CardDescription>
                <div className="flex min-h-11 items-center gap-2 md:min-h-0">
                  <Checkbox
                    id="ngrok_enabled"
                    checked={ngrokEnabled}
                    onCheckedChange={(checked) => setNgrokEnabled(checked === true)}
                  />
                  <Label htmlFor="ngrok_enabled">Enable Ngrok Tunnel</Label>
                  {ngrokEnabled !== brokerCredentials?.ngrok_allow && (
                    <Badge variant="warning">Changed</Badge>
                  )}
                </div>

                <div className="grid gap-4 md:grid-cols-2">
                  <div className={URL_FIELD}>
                    <Label>Host Server URL</Label>
                    <Input
                      className={cn(FIELD, 'col-span-2 font-mono')}
                      value={hostServer}
                      onChange={(e) => setHostServer(e.target.value)}
                      placeholder="https://your-domain.ngrok-free.app"
                    />
                    <p className="col-span-2 text-xs text-text-2">
                      Your ngrok domain or custom domain for receiving webhooks.
                    </p>
                    {hostServer !== brokerCredentials?.host_server && hostServer && (
                      <Badge variant="warning" className={CHANGED_FROM}>
                        Changed from: {brokerCredentials?.host_server}
                      </Badge>
                    )}
                  </div>

                  <div className={URL_FIELD}>
                    <Label>WebSocket URL</Label>
                    <Input
                      className={cn(FIELD, 'col-span-2 font-mono')}
                      value={websocketUrl}
                      onChange={(e) => setWebsocketUrl(e.target.value)}
                      placeholder="ws://127.0.0.1:8765"
                    />
                    <p className="col-span-2 text-xs text-text-2">
                      WebSocket server URL for real-time market data streaming.
                    </p>
                    {websocketUrl !== brokerCredentials?.websocket_url && websocketUrl && (
                      <Badge variant="warning" className={CHANGED_FROM}>
                        Changed from: {brokerCredentials?.websocket_url}
                      </Badge>
                    )}
                  </div>
                </div>

                <Button
                  onClick={handleNgrokSave}
                  disabled={!hasNgrokChanges || isSavingNgrok}
                  size="lg"
                  className={ACTION}
                >
                  {isSavingNgrok ? (
                    <>
                      <RefreshCw className="h-4 w-4 animate-spin" />
                      Saving...
                    </>
                  ) : (
                    <>
                      <RefreshCw className="h-4 w-4" />
                      Save Ngrok Settings
                    </>
                  )}
                </Button>
              </CardContent>
            </Card>
          </TabsContent>

          {/* Alerts Tab: one column in source order; from 1024 the controls and
              actions on the left, the four category panels on the right, and
              the last row stretches so the left panels keep their own heights. */}
          <TabsContent
            value="alerts"
            className="lg:grid lg:grid-cols-2 lg:grid-rows-[auto_auto_auto_auto_auto_1fr_auto]"
          >
            <Alert className={cn(LEAD, 'lg:col-span-2')}>
              <AlertTitle className={LEAD_TITLE}>Toast Notification Settings</AlertTitle>
              <AlertDescription className="text-text-2">
                Configure how toast notifications appear. Useful for power users running multiple
                strategies who want to reduce notification spam.
              </AlertDescription>
            </Alert>

            {/* Master Controls */}
            <Card className={cn(PANEL, 'lg:col-start-1 lg:row-start-2')}>
              <CardHeader>
                <CardTitle>Master Controls</CardTitle>
              </CardHeader>
              <CardContent className="p-0">
                <CardDescription className={BODY_LEAD}>
                  Enable or disable all toast notifications and sounds
                </CardDescription>
                {/* Toasts Enabled */}
                <div className={SETTING_ROW}>
                  <div className="space-y-0.5">
                    <Label htmlFor="toasts-enabled">Toast Notifications</Label>
                    <p className={SETTING_HELP}>Show popup notifications for events</p>
                  </div>
                  <Switch
                    id="toasts-enabled"
                    checked={alertStore.toastsEnabled}
                    onCheckedChange={alertStore.setToastsEnabled}
                  />
                </div>

                {/* Sound Enabled */}
                <div className={SETTING_ROW}>
                  <div className="space-y-0.5">
                    <Label htmlFor="sound-enabled" className="flex items-center gap-2">
                      {alertStore.soundEnabled ? (
                        <Volume2 className="h-4 w-4" />
                      ) : (
                        <VolumeX className="h-4 w-4" />
                      )}
                      Sound Alerts
                    </Label>
                    <p className={SETTING_HELP}>Play audio alert for important events</p>
                  </div>
                  <Switch
                    id="sound-enabled"
                    checked={alertStore.soundEnabled}
                    onCheckedChange={alertStore.setSoundEnabled}
                  />
                </div>
              </CardContent>
            </Card>

            {/* Display Settings */}
            <Card
              className={cn(
                PANEL,
                'lg:col-start-1 lg:row-start-3',
                !alertStore.toastsEnabled && 'opacity-60'
              )}
            >
              <CardHeader>
                <CardTitle>Display Settings</CardTitle>
              </CardHeader>
              <CardContent className="p-0">
                <CardDescription className={BODY_LEAD}>
                  Customize toast appearance and behavior
                </CardDescription>
                {/* Position */}
                <div className={SETTING_ROW}>
                  <Label>Toast Position</Label>
                  <Select
                    value={alertStore.position}
                    onValueChange={(value) => alertStore.setPosition(value as ToastPosition)}
                    disabled={!alertStore.toastsEnabled}
                  >
                    <SelectTrigger className="w-40 shrink-0 data-[size=default]:h-11 md:w-[200px] md:data-[size=default]:h-9">
                      <SelectValue placeholder="Select position" />
                    </SelectTrigger>
                    <SelectContent>
                      {TOAST_POSITIONS.map((pos) => (
                        <SelectItem key={pos.value} value={pos.value}>
                          {pos.label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>

                {/* Max Visible Toasts */}
                <div className={NUMBER_ROW}>
                  <Label>Maximum Visible Toasts</Label>
                  <Input
                    type="number"
                    min={1}
                    max={10}
                    value={alertStore.maxVisibleToasts}
                    onChange={(e) => alertStore.setMaxVisibleToasts(Number(e.target.value))}
                    disabled={!alertStore.toastsEnabled}
                    className={NUMBER_INPUT}
                  />
                  <span className={SETTING_HELP}>(1-10) Additional toasts will be queued</span>
                </div>

                {/* Duration */}
                <div className={NUMBER_ROW}>
                  <Label>Auto-dismiss Duration</Label>
                  <Input
                    type="number"
                    min={1}
                    max={15}
                    value={alertStore.duration / 1000}
                    onChange={(e) => alertStore.setDuration(Number(e.target.value) * 1000)}
                    disabled={!alertStore.toastsEnabled}
                    className={NUMBER_INPUT}
                  />
                  <span className={SETTING_HELP}>seconds (1-15)</span>
                </div>
              </CardContent>
            </Card>

            <div
              className={cn(
                'lg:col-start-2 lg:row-span-5 lg:row-start-2 lg:border-l lg:border-line',
                RULE
              )}
            >
              {(
                [
                  {
                    title: 'Real-time Notifications',
                    description:
                      'High-frequency alerts from Socket.IO events. Disable these to reduce notification spam during active trading.',
                    categories: ALERT_CATEGORIES_REALTIME,
                  },
                  {
                    title: 'Trading Operations',
                    description:
                      'Notifications from position management, strategies, and Chartink integrations',
                    categories: ALERT_CATEGORIES_TRADING,
                  },
                  {
                    title: 'Data & Automation',
                    description:
                      'Notifications from historical data, Python strategies, and workflow automation',
                    categories: ALERT_CATEGORIES_DATA,
                  },
                  {
                    title: 'Admin & Utilities',
                    description:
                      'Notifications from admin panel, Telegram bot, monitoring, and clipboard operations',
                    categories: ALERT_CATEGORIES_ADMIN,
                  },
                ] as const
              ).map((group) => (
                <Card
                  key={group.title}
                  className={cn(PANEL, !alertStore.toastsEnabled && 'opacity-60')}
                >
                  <CardHeader>
                    <CardTitle>{group.title}</CardTitle>
                  </CardHeader>
                  <CardContent className="p-0">
                    <CardDescription className={BODY_LEAD}>{group.description}</CardDescription>
                    {group.categories.map((category) => (
                      <div key={category.key} className={SETTING_ROW}>
                        <div className="space-y-0.5">
                          <Label htmlFor={`category-${category.key}`}>{category.label}</Label>
                          <p className={SETTING_HELP}>{category.description}</p>
                        </div>
                        <Switch
                          id={`category-${category.key}`}
                          checked={alertStore.categories[category.key]}
                          onCheckedChange={(checked) =>
                            alertStore.setCategoryEnabled(category.key, checked)
                          }
                          disabled={!alertStore.toastsEnabled}
                        />
                      </div>
                    ))}
                  </CardContent>
                </Card>
              ))}
            </div>

            {/* Actions */}
            <Card className={cn(PANEL, 'lg:col-start-1 lg:row-start-4')}>
              <CardHeader>
                <CardTitle>Actions</CardTitle>
              </CardHeader>
              <CardContent className="space-y-4">
                <CardDescription>Test and manage notifications</CardDescription>
                <div className="flex flex-wrap gap-2">
                  <Button
                    variant="outline"
                    className="h-11 md:h-8"
                    onClick={() => {
                      toast.success('This is a test success notification')
                    }}
                    disabled={!alertStore.toastsEnabled}
                  >
                    Test Toast
                  </Button>
                  <Button
                    variant="outline"
                    className="h-11 md:h-8"
                    onClick={() => {
                      toast.dismiss()
                      toast.success('All notifications cleared')
                    }}
                  >
                    Clear All Toasts
                  </Button>
                  <Button
                    variant="outline"
                    className="h-11 md:h-8"
                    onClick={() => {
                      alertStore.resetToDefaults()
                      toast.success('Settings reset to defaults')
                    }}
                  >
                    <RotateCcw className="h-4 w-4" />
                    Reset to Defaults
                  </Button>
                </div>

                {/* Current Settings Summary */}
                <div className="space-y-1">
                  <h4 className={MICRO}>Current Configuration</h4>
                  <KeyValueList
                    density={28}
                    items={[
                      {
                        label: 'Toasts:',
                        value: alertStore.toastsEnabled ? 'Enabled' : 'Disabled',
                        mono: false,
                      },
                      {
                        label: 'Sound:',
                        value: alertStore.soundEnabled ? 'Enabled' : 'Disabled',
                        mono: false,
                      },
                      {
                        label: 'Position:',
                        value: (
                          <span className="capitalize">
                            {alertStore.position.replace('-', ' ')}
                          </span>
                        ),
                        mono: false,
                      },
                      {
                        label: 'Max Visible:',
                        value: `${alertStore.maxVisibleToasts} toasts`,
                        mono: false,
                      },
                      {
                        label: 'Duration:',
                        value: `${alertStore.duration / 1000} seconds`,
                        mono: false,
                      },
                    ]}
                  />
                </div>
              </CardContent>
            </Card>

            {/* Help Card */}
            <Card className={cn(PANEL, 'lg:col-span-2 lg:row-start-7')}>
              <CardHeader>
                <CardTitle>Understanding Notification Categories</CardTitle>
              </CardHeader>
              <CardContent className="grid gap-4 text-xs leading-4 text-text-2 md:grid-cols-2 lg:grid-cols-4">
                <div>
                  <p className={HELP_HEADING}>Real-time Notifications (High Priority)</p>
                  <ul className="space-y-1.5">
                    <li>
                      <strong className={HELP_LEAD}>Orders:</strong> BUY/SELL alerts from Socket.IO
                      - highest frequency during trading
                    </li>
                    <li>
                      <strong className={HELP_LEAD}>Analyzer:</strong> Sandbox mode operations - can
                      spam during sandbox trading
                    </li>
                    <li>
                      <strong className={HELP_LEAD}>System:</strong> Password changes, master
                      contracts - infrequent but important
                    </li>
                    <li>
                      <strong className={HELP_LEAD}>Action Center:</strong> Semi-auto pending orders
                      - high frequency in managed accounts
                    </li>
                  </ul>
                </div>
                <div>
                  <p className={HELP_HEADING}>Trading Operations</p>
                  <ul className="space-y-1.5">
                    <li>
                      <strong className={HELP_LEAD}>Positions:</strong> Position close/update
                      notifications
                    </li>
                    <li>
                      <strong className={HELP_LEAD}>Chartink:</strong> Chartink scanner and strategy
                      integrations
                    </li>
                  </ul>
                </div>
                <div>
                  <p className={HELP_HEADING}>Data & Automation</p>
                  <ul className="space-y-1.5">
                    <li>
                      <strong className={HELP_LEAD}>Historify:</strong> Historical data jobs,
                      uploads, downloads (67 toasts - highest volume)
                    </li>
                    <li>
                      <strong className={HELP_LEAD}>Python Strategy:</strong> Strategy uploads,
                      execution logs, scheduling
                    </li>
                    <li>
                      <strong className={HELP_LEAD}>Flow:</strong> Visual workflow execution and
                      management
                    </li>
                  </ul>
                </div>
                <div>
                  <p className={HELP_HEADING}>Admin & Utilities</p>
                  <ul className="space-y-1.5">
                    <li>
                      <strong className={HELP_LEAD}>Telegram:</strong> Bot operations, broadcasts,
                      user management
                    </li>
                    <li>
                      <strong className={HELP_LEAD}>Admin:</strong> Market timings, holidays, freeze
                      quantities
                    </li>
                    <li>
                      <strong className={HELP_LEAD}>Monitoring:</strong> Health, latency, and
                      security dashboards
                    </li>
                    <li>
                      <strong className={HELP_LEAD}>Clipboard:</strong> Copy-to-clipboard
                      confirmations
                    </li>
                  </ul>
                </div>
              </CardContent>
            </Card>

            {/* Tips: their own panel, under Actions from 1280 and last below it. */}
            <Card className={cn(PANEL, 'xl:col-start-1 xl:row-start-5')}>
              <CardHeader>
                <CardTitle>Tips for Power Users</CardTitle>
              </CardHeader>
              <CardContent className="text-sm text-text-2">
                <ul className="list-disc space-y-1.5 pl-4 marker:text-text-3">
                  <li>
                    Running 5+ strategies? Set max visible to{' '}
                    <strong className={HELP_LEAD}>2-3</strong> and duration to{' '}
                    <strong className={HELP_LEAD}>2 seconds</strong>
                  </li>
                  <li>
                    Disable <strong className={HELP_LEAD}>Analyzer</strong> when not sandbox trading
                    to reduce spam
                  </li>
                  <li>
                    Disable <strong className={HELP_LEAD}>Orders</strong> if you prefer checking the
                    order book manually
                  </li>
                  <li>
                    Disable <strong className={HELP_LEAD}>Historify</strong> during large data
                    imports to avoid notification flood
                  </li>
                  <li>
                    Keep <strong className={HELP_LEAD}>System</strong> enabled for critical security
                    alerts
                  </li>
                </ul>
              </CardContent>
            </Card>
          </TabsContent>

          {/* Permissions Tab */}
          <TabsContent value="permissions">
            <Alert className={LEAD}>
              <AlertTitle className={LEAD_TITLE}>File Permissions Monitor</AlertTitle>
              <AlertDescription className="text-text-2">
                Check file and directory permissions for OpenAlgo components. Incorrect permissions
                may cause the application to malfunction.
              </AlertDescription>
            </Alert>

            {/* System Info */}
            {permissionsData && (
              <Card className={PANEL}>
                <CardHeader className="flex flex-wrap items-center gap-x-3 gap-y-2">
                  <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-3 gap-y-1">
                    <CardTitle className="flex items-center gap-2">
                      System Status
                      {permissionsData.all_correct ? (
                        <Badge variant="profit">All OK</Badge>
                      ) : (
                        <Badge variant="loss">Issues Found</Badge>
                      )}
                    </CardTitle>
                    <CardDescription className="text-xs">
                      Platform: {permissionsData.platform}
                      {permissionsData.is_windows && ' (Windows uses access-based checks)'}
                    </CardDescription>
                  </div>
                  <div className="flex w-full gap-2 md:w-auto">
                    <Button
                      variant="outline"
                      size="sm"
                      className={HEADER_ACTION}
                      onClick={fetchPermissions}
                      disabled={isLoadingPermissions}
                    >
                      {isLoadingPermissions ? (
                        <RefreshCw className="h-4 w-4 animate-spin" />
                      ) : (
                        <>
                          <RefreshCw className="h-4 w-4" />
                          Refresh
                        </>
                      )}
                    </Button>
                    {!permissionsData.all_correct && !permissionsData.is_windows && (
                      <Button
                        size="sm"
                        className={HEADER_ACTION}
                        onClick={handleFixPermissions}
                        disabled={isFixingPermissions}
                      >
                        {isFixingPermissions ? (
                          <RefreshCw className="h-4 w-4 animate-spin" />
                        ) : (
                          <>
                            <Wrench className="h-4 w-4" />
                            Fix Issues
                          </>
                        )}
                      </Button>
                    )}
                  </div>
                </CardHeader>
              </Card>
            )}

            {/* Loading State */}
            {isLoadingPermissions && !permissionsData && (
              <Card className={PANEL}>
                <CardContent className="flex items-center justify-center py-12">
                  <div className="flex items-center gap-2 text-sm text-text-2">
                    <RefreshCw className="h-4 w-4 animate-spin" />
                    <span>Checking permissions...</span>
                  </div>
                </CardContent>
              </Card>
            )}

            {/* Permissions List */}
            {permissionsData && (
              <Card className={PANEL}>
                <CardHeader>
                  <CardTitle>Permission Details</CardTitle>
                </CardHeader>
                <CardContent className="p-0">
                  <CardDescription className={BODY_LEAD}>
                    Click on items with issues to see recommended fixes
                  </CardDescription>
                  <div>
                    {permissionsData.checks.map((check) => (
                      <div key={check.path} className={cn('border-t border-line', RULE)}>
                        <div
                          className={cn(
                            'grid grid-cols-[16px_minmax(0,1fr)] items-start gap-x-3 gap-y-1 py-3 lg:min-h-11 lg:grid-cols-[16px_minmax(0,240px)_minmax(0,1fr)_200px_200px] lg:items-center lg:py-2',
                            PAD
                          )}
                        >
                          {/* Status Icon */}
                          <div className="pt-0.5 lg:pt-0">
                            {check.is_correct ? (
                              <CheckCircle2 className="size-4 text-profit" />
                            ) : check.exists ? (
                              <FileWarning className="size-4 text-loss" />
                            ) : (
                              <XCircle className="size-4 text-loss" />
                            )}
                          </div>

                          {/* Details */}
                          <div className="flex min-w-0 flex-wrap items-center gap-2">
                            <span className="font-mono text-sm font-medium break-all">
                              {check.path}
                            </span>
                            {check.is_sensitive && <Badge variant="outline">Sensitive</Badge>}
                            {check.is_directory && <Badge variant="outline">Directory</Badge>}
                          </div>
                          <p className="col-start-2 text-sm text-text-2 lg:col-start-auto">
                            {check.description}
                          </p>

                          {/* Permission Details: one cell each from 1024. */}
                          <div className="col-start-2 flex flex-wrap gap-x-4 gap-y-1 text-xs lg:contents">
                            <span className="text-text-2">
                              Expected:{' '}
                              <code className="font-mono text-foreground">
                                {check.expected_mode}
                              </code>
                              <span className="ml-1 font-mono text-text-3">
                                ({check.expected_rwx})
                              </span>
                            </span>
                            {check.exists && check.actual_mode && (
                              <span className={check.is_correct ? 'text-text-2' : 'text-loss'}>
                                Actual:{' '}
                                <code
                                  className={cn(
                                    'font-mono',
                                    check.is_correct ? 'text-foreground' : 'text-loss'
                                  )}
                                >
                                  {check.actual_mode}
                                </code>
                                <span
                                  className={cn(
                                    'ml-1 font-mono',
                                    check.is_correct ? 'text-text-3' : 'text-loss'
                                  )}
                                >
                                  ({check.actual_rwx})
                                </span>
                              </span>
                            )}
                          </div>
                        </div>

                        {/* Issue Message */}
                        {check.issue && (
                          <div className={cn('bg-loss-soft py-2 text-sm', STRIP)}>
                            <p className="font-medium text-loss">{check.issue}</p>
                            {!permissionsData.is_windows && !check.exists && (
                              <p className="mt-0.5 text-xs text-loss">
                                Fix: Create the directory or file
                              </p>
                            )}
                            {!permissionsData.is_windows &&
                              check.exists &&
                              check.actual_mode !== check.expected_mode && (
                                <p className="mt-0.5 text-xs text-loss">
                                  Fix:{' '}
                                  <code className="font-mono">
                                    chmod {check.expected_mode} {check.path}
                                  </code>
                                </p>
                              )}
                          </div>
                        )}

                        {/* Warning Message (doesn't affect is_correct status) */}
                        {check.warning && !check.issue && (
                          <div className={cn('bg-warning-soft py-2 text-sm', STRIP)}>
                            <p className="font-medium text-warning">{check.warning}</p>
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                </CardContent>
              </Card>
            )}

            {/* Help Card */}
            <Card className={PANEL}>
              <CardHeader>
                <CardTitle>Understanding Permissions</CardTitle>
              </CardHeader>
              <CardContent className="grid gap-4 text-xs leading-4 text-text-2 lg:grid-cols-3">
                <div className="space-y-1">
                  <p className={HELP_HEADING}>Permission Format (Unix/Linux/macOS)</p>
                  <p>Permissions are shown as a 3-digit number (e.g., 755) where:</p>
                  <ul className="mt-1 space-y-1">
                    <li>
                      <code className={HELP_CODE}>7</code> = Read + Write + Execute (rwx)
                    </li>
                    <li>
                      <code className={HELP_CODE}>5</code> = Read + Execute (r-x)
                    </li>
                    <li>
                      <code className={HELP_CODE}>6</code> = Read + Write (rw-)
                    </li>
                    <li>
                      <code className={HELP_CODE}>4</code> = Read only (r--)
                    </li>
                    <li>
                      <code className={HELP_CODE}>0</code> = No permission (---)
                    </li>
                  </ul>
                </div>
                <div className="space-y-1">
                  <p className={HELP_HEADING}>Sensitive Files</p>
                  <p>
                    Files marked as sensitive (like <code className={HELP_CODE}>.env</code> and{' '}
                    <code className={HELP_CODE}>keys/</code>) should have restricted permissions
                    (600 or 700) to prevent unauthorized access.
                  </p>
                </div>
                <div className="space-y-1">
                  <p className={HELP_HEADING}>Windows</p>
                  <p>
                    On Windows, the system checks if files/directories are readable and writable
                    instead of Unix-style permissions.
                  </p>
                </div>
              </CardContent>
            </Card>
          </TabsContent>

          {/* Theme Tab */}
          <TabsContent value="theme">
            {/* Analyzer Mode notice: the tab is locked, nothing is wrong, so the info tone. */}
            {isAnalyzerMode && (
              <Alert
                variant="info"
                className={cn('rounded-none border-x-0 border-t-0 xl:px-4 xl:[&>svg]:left-4', RULE)}
              >
                <AlertCircle className="h-4 w-4" />
                <AlertTitle>Theme Changes Disabled</AlertTitle>
                <AlertDescription>
                  Theme and accent changes are disabled while in Analyzer Mode. The Analyzer look is
                  applied automatically for visual distinction. Switch back to Live Mode to change
                  them. Navigation stays available.
                </AlertDescription>
              </Alert>
            )}

            {/* Current Theme Status */}
            <Card className={PANEL}>
              <CardHeader>
                <CardTitle>Current Theme</CardTitle>
              </CardHeader>
              <CardContent className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
                <CardDescription className="font-medium text-foreground">
                  {isAnalyzerMode
                    ? 'Analyzer Mode (petrol and cyan)'
                    : `${mode.charAt(0).toUpperCase() + mode.slice(1)} Mode with ${color.charAt(0).toUpperCase() + color.slice(1)} accent`}
                </CardDescription>
                <div className="flex flex-wrap items-center gap-x-4 gap-y-3">
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
                    {(
                      [
                        ['Primary', 'bg-primary'],
                        ['Secondary', 'bg-secondary'],
                        ['Accent', 'bg-brand'],
                        ['Muted', 'bg-muted'],
                      ] as const
                    ).map(([name, fill]) => (
                      <div key={name} className="flex items-center gap-1.5">
                        <div
                          className={cn('size-5 rounded-sm border border-line', fill)}
                          title={name}
                        />
                        <span className="text-xs text-text-2">{name}</span>
                      </div>
                    ))}
                  </div>
                  <Button
                    variant="outline"
                    className="h-11 md:h-8"
                    onClick={handleResetTheme}
                    disabled={isAnalyzerMode || (mode === 'light' && color === 'magenta')}
                  >
                    <RefreshCw className="h-4 w-4" />
                    Reset
                  </Button>
                </div>
              </CardContent>
            </Card>

            {/* Theme Mode Selection */}
            <Card className={cn(PANEL, isAnalyzerMode && 'opacity-60')}>
              <CardHeader>
                <CardTitle>Theme Mode</CardTitle>
              </CardHeader>
              <CardContent className="space-y-3">
                <CardDescription>Choose between light and dark interface</CardDescription>
                <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                  {THEME_MODES.map((themeOption) => {
                    const Icon = themeOption.icon
                    const isSelected = mode === themeOption.value && !isAnalyzerMode
                    return (
                      <button
                        type="button"
                        key={themeOption.value}
                        onClick={() => handleThemeModeChange(themeOption.value)}
                        disabled={isAnalyzerMode}
                        className={cn(
                          tileClass(isSelected),
                          TILE_WITH_PICTURE,
                          isAnalyzerMode ? 'cursor-not-allowed' : 'cursor-pointer'
                        )}
                      >
                        <ChartMiniature look={themeOption.value} initial={initial} />
                        <div className="flex items-start gap-3">
                          <div className={tileIconClass(isSelected)}>
                            <Icon className="size-4" />
                          </div>
                          <div className="flex-1">
                            <div className="flex items-center gap-2">
                              <span className="text-sm font-medium">{themeOption.label}</span>
                              {isSelected && <Check className="size-4 text-brand" />}
                            </div>
                            <p className="mt-0.5 text-sm text-text-2">{themeOption.description}</p>
                          </div>
                        </div>
                      </button>
                    )
                  })}
                </div>
              </CardContent>
            </Card>

            {/* Navigation Style Selection */}
            <Card className={PANEL}>
              <CardHeader>
                <CardTitle>Navigation</CardTitle>
              </CardHeader>
              <CardContent className="space-y-3">
                <CardDescription>Choose where the menu sits</CardDescription>
                <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
                  {NAV_STYLES.map((style) => {
                    const Icon = style.icon
                    const isSelected = nav === style.value
                    return (
                      <button
                        type="button"
                        key={style.value}
                        onClick={() => handleNavStyleChange(style)}
                        aria-pressed={isSelected}
                        className={cn(tileClass(isSelected), TILE_WITH_PICTURE, 'cursor-pointer')}
                      >
                        <NavStyleMiniature style={style.value} />
                        <div className="flex items-start gap-3">
                          <div className={tileIconClass(isSelected)}>
                            <Icon className="size-4" />
                          </div>
                          <div className="flex-1">
                            <div className="flex items-center gap-2">
                              <span className="text-sm font-medium">{style.label}</span>
                              {style.value === 'rail' && <Badge variant="secondary">Default</Badge>}
                              {isSelected && <Check className="size-4 text-brand" />}
                            </div>
                            <p className="mt-0.5 text-sm text-text-2">{style.description}</p>
                          </div>
                        </div>
                      </button>
                    )
                  })}
                </div>
                <p className="text-xs text-text-2">
                  Applies on desktop and tablet. Phones keep the bottom bar. Stays available in
                  Analyze mode.
                </p>
              </CardContent>
            </Card>

            {/* Accent Color Selection */}
            <Card className={cn(PANEL, isAnalyzerMode && 'opacity-60')}>
              <CardHeader>
                <CardTitle>Accent Color</CardTitle>
              </CardHeader>
              <CardContent className="space-y-3">
                <CardDescription>Customize the primary accent color</CardDescription>
                <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
                  {ACCENT_COLORS.map((accentColor) => {
                    const isSelected = color === accentColor.value && !isAnalyzerMode
                    return (
                      <button
                        type="button"
                        key={accentColor.value}
                        onClick={() => handleAccentColorChange(accentColor.value)}
                        disabled={isAnalyzerMode}
                        className={cn(
                          tileClass(isSelected),
                          TILE_WITH_PICTURE,
                          isAnalyzerMode ? 'cursor-not-allowed' : 'cursor-pointer'
                        )}
                        title={accentColor.label}
                      >
                        <AccentMiniature swatch={accentColor.color} />
                        <div className="flex items-center gap-3">
                          <div
                            className={`size-5 shrink-0 rounded-full ${accentColor.color} ring-2 ring-offset-2 ring-offset-surface ${isSelected ? 'ring-brand' : 'ring-transparent'}`}
                          />
                          <span className="text-sm font-medium">{accentColor.label}</span>
                          {/* The colour's code beside its name; the tile's name stays the word. */}
                          <span
                            aria-hidden="true"
                            className="ml-auto font-mono text-xs text-text-2"
                          >
                            {accentColor.hex[accentLook] ?? accentColor.hex.dark}
                          </span>
                        </div>
                      </button>
                    )
                  })}
                </div>
              </CardContent>
            </Card>

            {/* Theme Info */}
            <Card className={PANEL}>
              <CardHeader>
                <CardTitle>About Themes</CardTitle>
              </CardHeader>
              <CardContent className="grid gap-3 text-sm text-text-2 lg:grid-cols-3 lg:gap-6">
                <p>
                  <strong className={HELP_LEAD}>Light Mode:</strong> Optimized for daytime use with
                  high contrast and readability.
                </p>
                <p>
                  <strong className={HELP_LEAD}>Dark Mode:</strong> Reduces eye strain during
                  extended trading sessions, especially in low-light environments.
                </p>
                <p>
                  <strong className={HELP_LEAD}>Analyzer Mode:</strong> When in sandbox/analyzer
                  mode, a distinct petrol and cyan theme with dashed lines is applied automatically
                  to clearly indicate you are not trading with real funds.
                </p>
              </CardContent>
            </Card>
          </TabsContent>

          {/* SMTP Tab: the form and its test on the left, the Gmail tips aside
              from 1024 and after the test on narrower screens. */}
          <TabsContent value="smtp" className="lg:grid lg:grid-cols-[minmax(0,1fr)_320px]">
            {/* The test row stays inside the form, as it always was, so Enter in
                its field still submits the form. */}
            <form onSubmit={handleSaveSmtp} className="lg:col-start-1 lg:row-start-1 lg:self-start">
              <Card className={PANEL}>
                <CardHeader>
                  <CardTitle>SMTP Configuration</CardTitle>
                </CardHeader>
                <CardContent className="space-y-4">
                  <CardDescription>
                    Configure email settings for password reset notifications
                  </CardDescription>
                  <div className="grid gap-4 md:grid-cols-[minmax(0,1fr)_200px]">
                    <div className="space-y-2">
                      <Label>SMTP Server</Label>
                      <Input
                        className={cn(FIELD, 'font-mono')}
                        value={smtpServer}
                        onChange={(e) => setSmtpServer(e.target.value)}
                        placeholder="smtp.gmail.com"
                      />
                    </div>
                    <div className="space-y-2">
                      <Label>SMTP Port</Label>
                      <Input
                        className={cn(FIELD, 'font-mono md:text-right')}
                        type="number"
                        value={smtpPort}
                        onChange={(e) => setSmtpPort(e.target.value)}
                        placeholder="587"
                      />
                      <p className="text-xs text-text-2">587 (STARTTLS) or 465 (SSL/TLS)</p>
                    </div>
                  </div>

                  <div className="grid gap-4 md:grid-cols-2">
                    <div className="space-y-2">
                      <Label>Username/Email</Label>
                      <Input
                        className={FIELD}
                        type="email"
                        value={smtpUsername}
                        onChange={(e) => setSmtpUsername(e.target.value)}
                        placeholder="your-email@gmail.com"
                      />
                    </div>

                    <div className="space-y-2">
                      <Label>Password/App Password</Label>
                      <Input
                        className={FIELD}
                        type="password"
                        value={smtpPassword}
                        onChange={(e) => setSmtpPassword(e.target.value)}
                        placeholder={
                          profileData?.smtp_settings?.smtp_password
                            ? 'Password is set (enter new to change)'
                            : 'Enter your App Password'
                        }
                      />
                    </div>
                  </div>

                  <div className="grid gap-4 md:grid-cols-2">
                    <div className="space-y-2">
                      <Label>From Email</Label>
                      <Input
                        className={FIELD}
                        type="email"
                        value={smtpFromEmail}
                        onChange={(e) => setSmtpFromEmail(e.target.value)}
                        placeholder="your-email@gmail.com"
                      />
                    </div>

                    <div className="space-y-2">
                      <Label>HELO Hostname</Label>
                      <Input
                        className={cn(FIELD, 'font-mono')}
                        value={smtpHeloHostname}
                        onChange={(e) => setSmtpHeloHostname(e.target.value)}
                        placeholder="smtp.gmail.com"
                      />
                    </div>
                  </div>

                  <div className="flex min-h-11 items-center gap-2 md:min-h-0">
                    <Checkbox
                      id="smtp_tls"
                      checked={smtpUseTls}
                      onCheckedChange={(checked) => setSmtpUseTls(checked === true)}
                    />
                    <Label htmlFor="smtp_tls">Use TLS/SSL</Label>
                  </div>

                  <Button type="submit" size="lg" className={ACTION} disabled={isSavingSmtp}>
                    {isSavingSmtp ? (
                      <>
                        <RefreshCw className="h-4 w-4 animate-spin" />
                        Saving...
                      </>
                    ) : (
                      <>
                        <Mail className="h-4 w-4" />
                        Save SMTP Settings
                      </>
                    )}
                  </Button>
                </CardContent>
              </Card>

              {/* Test Configuration */}
              <Card className={PANEL}>
                <CardHeader>
                  <h4 className="text-sm leading-5 font-semibold">Test Configuration</h4>
                </CardHeader>
                <CardContent className="space-y-3">
                  <p className="text-sm text-text-2">
                    Send a test email to verify your SMTP settings.
                  </p>
                  <div className="flex flex-col gap-2 md:flex-row">
                    <Input
                      type="email"
                      value={testEmail}
                      onChange={(e) => setTestEmail(e.target.value)}
                      placeholder="Enter email address to test"
                      className={cn(FIELD, 'md:flex-1')}
                    />
                    <div className="flex gap-2">
                      <Button
                        type="button"
                        variant="outline"
                        size="lg"
                        className="h-11 flex-1 md:h-9 md:flex-none"
                        onClick={handleTestEmail}
                        disabled={isSendingTest}
                      >
                        {isSendingTest ? (
                          <RefreshCw className="h-4 w-4 animate-spin" />
                        ) : (
                          <>
                            <Send className="h-4 w-4" />
                            Send Test
                          </>
                        )}
                      </Button>
                      <Button
                        type="button"
                        variant="ghost"
                        size="lg"
                        className="h-11 flex-1 md:h-9 md:flex-none"
                        onClick={handleDebugSmtp}
                        disabled={isDebugging}
                      >
                        {isDebugging ? (
                          <RefreshCw className="h-4 w-4 animate-spin" />
                        ) : (
                          <>
                            <Bug className="h-4 w-4" />
                            Debug
                          </>
                        )}
                      </Button>
                    </div>
                  </div>

                  {debugResult && (
                    <Alert variant={debugResult.success ? 'profit' : 'warning'}>
                      {debugResult.success ? <CheckCircle2 /> : <AlertTriangle />}
                      <AlertTitle>
                        {debugResult.success ? 'SMTP Debug Complete' : 'SMTP Connection Issues'}
                      </AlertTitle>
                      <AlertDescription>
                        <p>{debugResult.message}</p>
                        {debugResult.details && debugResult.details.length > 0 && (
                          <ul className="mt-2 space-y-0.5 font-mono text-xs leading-4 break-all text-text-2">
                            {debugResult.details.map((detail, i) => (
                              // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- the debug lines are the server's text for one run, replaced whole on the next, never reordered, and two lines can read the same
                              <li key={i}>{detail}</li>
                            ))}
                          </ul>
                        )}
                      </AlertDescription>
                    </Alert>
                  )}
                </CardContent>
              </Card>
            </form>

            <div className={cn('lg:col-start-2 lg:row-start-1', ASIDE)}>
              <Alert className={ALERT_PANEL}>
                <AlertTitle className={ALERT_PANEL_TITLE}>Gmail Configuration Tips</AlertTitle>
                <AlertDescription className="p-(--card-pad)">
                  <ul className="space-y-2 text-sm">
                    <li>
                      <strong className="font-medium">Personal Gmail:</strong> Server:{' '}
                      <span className="font-mono">smtp.gmail.com:587</span>
                    </li>
                    <li>
                      <strong className="font-medium">Password:</strong> Use App Password (not your
                      regular password)
                    </li>
                    <li>
                      <strong className="font-medium">Setup:</strong> Google Account - Security -
                      2-Step Verification - App passwords
                    </li>
                  </ul>
                </AlertDescription>
              </Alert>
            </div>
          </TabsContent>

          {/* TOTP Tab: 2FA Enforcement first, the QR aside from 1024 and under
              it on narrower screens, then About TOTP. */}
          <TabsContent value="totp">
            <div className={LEAD}>
              <CardTitle>TOTP Authentication</CardTitle>
              <CardDescription>Manage your Two-Factor Authentication settings</CardDescription>
            </div>

            <div className="lg:grid lg:grid-cols-[minmax(0,1fr)_320px] lg:grid-rows-[auto_1fr]">
              <div className="lg:col-start-1 lg:row-start-1">
                <TwoFactorEnforcement />
              </div>

              <div className={cn('lg:col-start-2 lg:row-span-2 lg:row-start-1', ASIDE)}>
                {profileData?.qr_code && profileData?.totp_secret ? (
                  <Card className={PANEL}>
                    <CardHeader>
                      <h3 className="text-sm leading-5 font-semibold">Your TOTP QR Code</h3>
                    </CardHeader>
                    <CardContent className="flex flex-col gap-4">
                      {/* QR Code: scanners need dark modules on light, so the tile is white in every
                          look; its 1px edge keeps it from melting into the white Live light panel. */}
                      <div className="flex justify-center">
                        <div className="rounded-lg border border-line bg-white p-4">
                          <img
                            src={`data:image/png;base64,${profileData.qr_code}`}
                            alt="TOTP QR Code"
                            className="h-48 w-48"
                          />
                        </div>
                      </div>

                      {/* Manual Entry: first on a phone, where the key is added to an app on the same screen. */}
                      <div className="order-first space-y-2 md:order-none">
                        <h4 className={MICRO}>Manual Entry</h4>
                        <p className="text-xs text-text-2">Secret key for manual entry:</p>
                        <div className="flex items-center gap-2 rounded-md border border-line bg-raised py-0.5 pr-0.5 pl-3">
                          <code className="min-w-0 flex-1 font-mono text-xs break-all">
                            {profileData.totp_secret}
                          </code>
                          <Button
                            size="icon"
                            variant="ghost"
                            className="size-11 md:size-8"
                            onClick={() => copyToClipboard(profileData.totp_secret!)}
                            aria-label="Copy TOTP secret"
                          >
                            <Copy className="h-4 w-4" />
                          </Button>
                        </div>
                      </div>

                      {/* Instructions */}
                      <div className="space-y-2">
                        <p className="text-sm font-medium">Setup Instructions:</p>
                        <ol className="list-decimal space-y-1 pl-5 text-xs leading-4 text-text-2 marker:font-mono marker:text-text-3">
                          <li>Install an authenticator app (Google Authenticator, Authy, etc.)</li>
                          <li>Scan the QR code above or enter the secret key manually</li>
                          <li>Save your backup codes in a safe place</li>
                          <li>
                            You&apos;ll need the TOTP code to reset your password if you forget it
                          </li>
                        </ol>
                      </div>
                    </CardContent>
                  </Card>
                ) : (
                  <div className={cn('border-b border-line p-3 xl:p-4', RULE)}>
                    <Alert variant="destructive">
                      <AlertTitle>TOTP Not Available</AlertTitle>
                      <AlertDescription>
                        Unable to load TOTP setup. Please contact your administrator.
                      </AlertDescription>
                    </Alert>
                  </div>
                )}
              </div>

              <div className="lg:col-start-1 lg:row-start-2 lg:self-start">
                <Alert className={ALERT_PANEL}>
                  <AlertTitle className={ALERT_PANEL_TITLE}>About TOTP Authentication</AlertTitle>
                  <AlertDescription className="p-(--card-pad) text-text-2">
                    TOTP (Time-based One-Time Password) provides an additional layer of security.
                    You&apos;ll need an authenticator app like Google Authenticator or Authy to
                    generate codes for password recovery.
                  </AlertDescription>
                </Alert>
              </div>
            </div>
          </TabsContent>
        </div>
      </Tabs>

      {/* Restart Required Dialog */}
      <AlertDialog open={showRestartDialog} onOpenChange={setShowRestartDialog}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle className="flex items-center gap-2">
              <AlertTriangle className="size-4 text-warning" />
              Restart Required
            </AlertDialogTitle>
            <AlertDialogDescription className="space-y-3">
              <p>
                Your configuration has been saved to the{' '}
                <code className="rounded-sm bg-raised px-1 font-mono">.env</code> file.
              </p>
              <p>
                To apply these changes, please restart the OpenAlgo application using your usual
                method (terminal, service manager, or container orchestrator).
              </p>
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogAction className="h-11 md:h-8" onClick={() => setShowRestartDialog(false)}>
              Got it
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}
