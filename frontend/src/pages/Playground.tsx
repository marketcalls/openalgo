import {
  BarChart3,
  BookOpen,
  Home,
  Key,
  LogOut,
  Moon,
  PanelLeft,
  Plus,
  Send,
  Sun,
  X,
  Zap,
} from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { authApi } from '@/api/auth'
import { fetchCSRFToken } from '@/api/client'
import { LogoutConfirmDialog } from '@/components/auth/LogoutConfirmDialog'
import { PlaygroundResponse } from '@/components/developer/PlaygroundResponse'
import { PlaygroundSidebar } from '@/components/developer/PlaygroundSidebar'
import { MD_UP } from '@/components/developer/streamStyles'
import { WebSocketTesterPanel } from '@/components/playground/WebSocketTesterPanel'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { JsonEditor } from '@/components/ui/json-editor'
import { Spinner } from '@/components/ui/page-loader'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import { useProfileMenuItems } from '@/hooks/useProfileMenuItems'
import { cn } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'
import { useThemeStore } from '@/stores/themeStore'
import { showToast } from '@/utils/toast'

interface Endpoint {
  name: string
  path: string
  method: 'GET' | 'POST' | 'WS'
  body?: Record<string, unknown>
  params?: Record<string, unknown>
  description?: string
}

interface EndpointsByCategory {
  [category: string]: Endpoint[]
}

interface OpenTab {
  id: string
  endpoint: Endpoint
  requestBody: string
  modified: boolean
}

/*
 * The mode plate as the app's top bar draws it (AccountControls): ink in
 * Live, the soft accent with a dashed edge in Analyzer, from the look's class.
 */
const MODE_PLATE =
  'inline-flex shrink-0 items-center rounded-sm border border-ink bg-ink font-mono text-xs leading-4 font-medium tracking-[0.06em] whitespace-nowrap text-on-ink uppercase [.analyzer_&]:border-dashed [.analyzer_&]:border-brand [.analyzer_&]:bg-brand-soft [.analyzer_&]:text-brand'

function isValidApiUrl(url: string, method?: string): { valid: boolean; error?: string } {
  // Allow WebSocket URLs for WS method
  if (method === 'WS' && (url.startsWith('ws://') || url.startsWith('wss://'))) {
    return { valid: true }
  }

  if (url.startsWith('/api/') || url.startsWith('/playground/')) {
    return { valid: true }
  }

  try {
    const parsed = new URL(url, window.location.origin)

    if (parsed.origin !== window.location.origin) {
      return { valid: false, error: 'Only same-origin requests are allowed' }
    }

    if (!parsed.pathname.startsWith('/api/') && !parsed.pathname.startsWith('/playground/')) {
      return {
        valid: false,
        error: 'Only /api/ and /playground/ endpoints are allowed',
      }
    }

    return { valid: true }
  } catch {
    return { valid: false, error: 'Invalid URL format' }
  }
}

export default function Playground() {
  const navigate = useNavigate()
  // Theme store
  const { mode, appMode, toggleMode, toggleAppMode, isTogglingMode } = useThemeStore()
  const { user, logout } = useAuthStore()
  // Filtered by broker capabilities (hides crypto-only Leverage on Indian brokers, issue #1480)
  const profileMenuItems = useProfileMenuItems()

  const handleLogout = async () => {
    try {
      await authApi.logout()
      logout()
      navigate('/login')
      showToast.success('Logged out successfully', 'analyzer')
    } catch {
      logout()
      navigate('/login')
    }
  }

  const [apiKey, setApiKey] = useState('')
  const [showApiKey, setShowApiKey] = useState(false)
  const [showLogoutDialog, setShowLogoutDialog] = useState(false)
  const [endpoints, setEndpoints] = useState<EndpointsByCategory>({})
  const [collapsedCategories, setCollapsedCategories] = useState<Set<string>>(
    new Set(['data', 'utilities', 'websocket'])
  )
  const [searchQuery, setSearchQuery] = useState('')

  // Tabs state
  const [openTabs, setOpenTabs] = useState<OpenTab[]>([])
  const [activeTabId, setActiveTabId] = useState<string | null>(null)

  // Request state
  const [method, setMethod] = useState<'GET' | 'POST' | 'WS'>('POST')
  const [url, setUrl] = useState('')
  const [requestBody, setRequestBody] = useState('')

  // Response state
  const [isLoading, setIsLoading] = useState(false)
  const [responseStatus, setResponseStatus] = useState<number | null>(null)
  const [responseTime, setResponseTime] = useState<number | null>(null)
  const [responseSize, setResponseSize] = useState<number | null>(null)
  const [responseData, setResponseData] = useState<string | null>(null)
  const [responseHeaders, setResponseHeaders] = useState<Record<string, string>>({})

  // Mobile sidebar
  const [isSidebarOpen, setIsSidebarOpen] = useState(true)
  const wide = useMediaQuery(MD_UP)

  // Host server URL for display
  const [hostServer, setHostServer] = useState(window.location.origin)

  // Playground mode - REST API or WebSocket
  const [playgroundMode, setPlaygroundMode] = useState<'rest' | 'websocket'>('rest')
  const [wsInitialMessage, setWsInitialMessage] = useState<string>('')

  // react-doctor-disable-next-line react-doctor/no-fetch-in-effect -- runs once on mount with no dependencies, so no stale reply can land, and a failure keeps the page's own address
  useEffect(() => {
    // Fetch host server config
    fetch('/api/config/host', { credentials: 'include' })
      .then((res) => {
        if (!res.ok) throw new Error('host config unavailable')
        return res.json()
      })
      .then((data) => {
        if (data.host_server) {
          setHostServer(data.host_server)
        }
      })
      .catch(() => {
        // Fallback to window.location.origin (already set as default)
      })
  }, [])

  // biome-ignore lint/correctness/useExhaustiveDependencies: one-time load on mount; loadApiKey/loadEndpoints are stable per-render fetchers and must not refire when their closures are recreated. // react-doctor-disable-next-line react-doctor/no-fetch-in-effect -- runs once on mount with no dependencies, so no stale reply can land; both loaders check response.ok
  useEffect(() => {
    loadApiKey()
    loadEndpoints()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const loadApiKey = async () => {
    try {
      const response = await fetch('/playground/api-key', {
        credentials: 'include',
      })
      if (response.ok) {
        const data = await response.json()
        setApiKey(data.api_key || '')
      }
    } catch {
      // Silently fail - API key may not exist yet
    }
  }

  const loadEndpoints = async () => {
    try {
      const response = await fetch('/playground/endpoints', {
        credentials: 'include',
      })
      if (response.ok) {
        const data = await response.json()
        setEndpoints(data)
      }
    } catch {
      showToast.error('Failed to load endpoints', 'analyzer')
    }
  }

  const getDefaultBody = useCallback(
    (endpoint: Endpoint): string => {
      let body: Record<string, unknown> = {}
      if (endpoint.method === 'GET' && endpoint.params) {
        body = { ...endpoint.params }
      } else if (endpoint.body) {
        body = { ...endpoint.body }
      }

      if (apiKey && !body.apikey) {
        body.apikey = apiKey
      }

      return JSON.stringify(body, null, 2)
    },
    [apiKey]
  )

  const selectEndpoint = (endpoint: Endpoint) => {
    // Handle WebSocket endpoints - switch to WebSocket mode
    if (endpoint.method === 'WS') {
      const body = endpoint.body ? JSON.stringify(endpoint.body, null, 2) : ''
      // Replace apikey placeholder with actual API key
      const bodyWithApiKey = apiKey ? body.replace(/"apikey":\s*""/, `"apikey": "${apiKey}"`) : body
      setWsInitialMessage(bodyWithApiKey)
      setPlaygroundMode('websocket')
      return
    }

    // Check if tab already exists (match by both path AND name for endpoints sharing same path)
    const existingTab = openTabs.find(
      (t) => t.endpoint.path === endpoint.path && t.endpoint.name === endpoint.name
    )

    if (existingTab) {
      setActiveTabId(existingTab.id)
      setMethod(existingTab.endpoint.method)
      setUrl(existingTab.endpoint.path)
      setRequestBody(existingTab.requestBody)
    } else {
      // Create new tab
      const newTab: OpenTab = {
        id: `${endpoint.name}-${Date.now()}`,
        endpoint,
        requestBody: getDefaultBody(endpoint),
        modified: false,
      }

      setOpenTabs((prev) => [...prev, newTab])
      setActiveTabId(newTab.id)
      setMethod(endpoint.method)
      setUrl(endpoint.path)
      setRequestBody(newTab.requestBody)
    }

    // Clear response when switching
    setResponseData(null)
    setResponseStatus(null)
    setResponseTime(null)
    setResponseSize(null)
  }

  const closeTab = (tabId: string, e: React.MouseEvent) => {
    e.stopPropagation()
    const tabIndex = openTabs.findIndex((t) => t.id === tabId)
    const newTabs = openTabs.filter((t) => t.id !== tabId)
    setOpenTabs(newTabs)

    if (activeTabId === tabId) {
      // Select adjacent tab or clear
      if (newTabs.length > 0) {
        const newIndex = Math.min(tabIndex, newTabs.length - 1)
        const newActiveTab = newTabs[newIndex]
        setActiveTabId(newActiveTab.id)
        setMethod(newActiveTab.endpoint.method)
        setUrl(newActiveTab.endpoint.path)
        setRequestBody(newActiveTab.requestBody)
      } else {
        setActiveTabId(null)
        setMethod('POST')
        setUrl('')
        setRequestBody('')
      }
    }
  }

  const switchTab = (tab: OpenTab) => {
    setActiveTabId(tab.id)
    setMethod(tab.endpoint.method)
    setUrl(tab.endpoint.path)
    setRequestBody(tab.requestBody)
    setResponseData(null)
    setResponseStatus(null)
  }

  const updateCurrentTabBody = (newBody: string) => {
    setRequestBody(newBody)
    if (activeTabId) {
      setOpenTabs((prev) =>
        prev.map((t) =>
          t.id === activeTabId
            ? {
                ...t,
                requestBody: newBody,
                modified: newBody !== getDefaultBody(t.endpoint),
              }
            : t
        )
      )
    }
  }

  const toggleCategory = (category: string) => {
    setCollapsedCategories((prev) => {
      const next = new Set(prev)
      if (next.has(category)) {
        next.delete(category)
      } else {
        next.add(category)
      }
      return next
    })
  }

  const prettifyBody = () => {
    try {
      const parsed = JSON.parse(requestBody)
      const prettified = JSON.stringify(parsed, null, 2)
      updateCurrentTabBody(prettified)
      showToast.success('JSON prettified', 'analyzer')
    } catch {
      showToast.error('Invalid JSON - cannot prettify', 'analyzer')
    }
  }

  const sendRequest = async () => {
    if (!url) {
      showToast.warning('Please select an endpoint', 'analyzer')
      return
    }

    const validation = isValidApiUrl(url, method)
    if (!validation.valid) {
      showToast.error(validation.error || 'Validation error', 'analyzer')
      return
    }

    setIsLoading(true)
    setResponseData(null)
    setResponseStatus(null)
    setResponseTime(null)
    setResponseSize(null)
    setResponseHeaders({})

    let startTime = Date.now()

    try {
      const options: RequestInit = {
        method,
        credentials: 'include',
        headers: {
          Accept: 'application/json',
        },
      }

      let fetchUrl = url

      if (method === 'GET') {
        if (requestBody.trim()) {
          try {
            const params = JSON.parse(requestBody)
            const urlObj = new URL(url, window.location.origin)
            Object.entries(params).forEach(([key, value]) => {
              if (value !== null && value !== undefined && value !== '') {
                urlObj.searchParams.append(key, String(value))
              }
            })
            fetchUrl = urlObj.toString()
          } catch {
            showToast.error('Invalid JSON for query parameters', 'analyzer')
            setIsLoading(false)
            return
          }
        }
      } else {
        const csrfToken = await fetchCSRFToken()
        ;(options.headers as Record<string, string>)['Content-Type'] = 'application/json'
        ;(options.headers as Record<string, string>)['X-CSRFToken'] = csrfToken
        if (requestBody.trim()) {
          options.body = requestBody
        }
      }

      // Restart the clock here so the displayed time covers only the API
      // request itself, not the CSRF token fetch above.
      startTime = Date.now()
      // react-doctor-disable-next-line react-doctor/no-fetch-response-used-without-status-check -- the playground shows whatever the endpoint answered, failures included, next to its status code (setResponseStatus below); reading an error body is its purpose
      const response = await fetch(fetchUrl, options)
      const elapsed = Date.now() - startTime

      // Capture headers
      const headers: Record<string, string> = {}
      response.headers.forEach((value, key) => {
        headers[key] = value
      })
      setResponseHeaders(headers)

      let data
      const contentType = response.headers.get('content-type')
      if (contentType?.includes('application/json')) {
        data = await response.json()
      } else {
        data = { text: await response.text(), contentType }
      }

      const responseText = JSON.stringify(data, null, 2)
      setResponseStatus(response.status)
      setResponseTime(elapsed)
      setResponseSize(new Blob([responseText]).size)
      setResponseData(responseText)
    } catch (error) {
      const elapsed = Date.now() - startTime
      setResponseStatus(0)
      setResponseTime(elapsed)
      setResponseData(
        JSON.stringify({ error: error instanceof Error ? error.message : 'Unknown error' }, null, 2)
      )
    } finally {
      setIsLoading(false)
    }
  }

  const copyResponse = () => {
    if (responseData) {
      navigator.clipboard.writeText(responseData)
      showToast.success('Response copied!', 'clipboard')
    }
  }

  const copyApiKey = () => {
    if (apiKey) {
      navigator.clipboard.writeText(apiKey)
      showToast.success('API key copied!', 'clipboard')
    }
  }

  const handleModeToggle = async () => {
    const result = await toggleAppMode()
    if (result.success) {
      const newMode = useThemeStore.getState().appMode
      showToast.success(`Switched to ${newMode === 'live' ? 'Live' : 'Analyze'} mode`, 'analyzer')

      if (newMode === 'analyzer') {
        setTimeout(() => {
          showToast.warning('Analyzer (Sandbox) mode is for testing purposes only', 'analyzer', {
            duration: 10000,
          })
        }, 2000)
      }
    } else {
      showToast.error(result.message || 'Failed to toggle mode', 'analyzer')
    }
  }

  const copyCurl = () => {
    if (!url) return

    let curlUrl = url

    if (method === 'GET' && requestBody.trim()) {
      try {
        const params = JSON.parse(requestBody)
        const urlObj = new URL(url, window.location.origin)
        Object.entries(params).forEach(([key, value]) => {
          if (value !== null && value !== undefined && value !== '') {
            urlObj.searchParams.append(key, String(value))
          }
        })
        curlUrl = urlObj.toString()
      } catch {
        showToast.error('Invalid JSON for query parameters', 'analyzer')
        return
      }
    }

    const absoluteUrl = new URL(curlUrl, window.location.origin).href
    let curl = `curl -X ${method} "${absoluteUrl}"`
    curl += ' \\\n  -H "Accept: application/json"'

    if (method !== 'GET' && requestBody.trim()) {
      curl += ' \\\n  -H "Content-Type: application/json"'
      curl += ` \\\n  -d '${requestBody.replace(/'/g, "'\\''")}'`
    }

    navigator.clipboard.writeText(curl)
    showToast.success('Copied as cURL', 'clipboard')
  }

  // Filter endpoints by search
  const filteredEndpoints = Object.entries(endpoints).reduce((acc, [category, eps]) => {
    if (!searchQuery) {
      acc[category] = eps
    } else {
      const filtered = eps.filter(
        (ep) =>
          ep.name.toLowerCase().includes(searchQuery.toLowerCase()) ||
          ep.path.toLowerCase().includes(searchQuery.toLowerCase())
      )
      if (filtered.length) acc[category] = filtered
    }
    return acc
  }, {} as EndpointsByCategory)

  const activeTab = openTabs.find((t) => t.id === activeTabId)

  // The top band's parts. From 768 they sit in one row: left, tabs, mode,
  // account. A phone draws three rows (left and account; mode; tabs), and
  // the band renders them in that order there, so focus follows the rows.
  const bandLeft = (
    <div key="left" className="flex items-center gap-1 max-md:h-14 max-md:pl-1.5">
      <Button
        variant="ghost"
        size="icon-sm"
        className={cn(
          'max-md:size-11 max-md:[&_svg:not([class*=size-])]:size-5',
          // On a phone the toggle shows its on state while the endpoint sheet is open.
          isSidebarOpen &&
            playgroundMode === 'rest' &&
            'max-md:bg-brand-soft max-md:text-brand max-md:hover:bg-brand-soft'
        )}
        onClick={() => setIsSidebarOpen(!isSidebarOpen)}
        aria-label={isSidebarOpen ? 'Close sidebar' : 'Open sidebar'}
      >
        <PanelLeft />
      </Button>
      <div className="flex items-center gap-2 px-1.5 max-md:hidden">
        <img src="/images/android-chrome-192x192.png" alt="OpenAlgo" className="size-5" />
        <span className="text-sm font-semibold">openalgo</span>
      </div>
      {/* Below 1280 the label collapses to the house icon; it stays the link's name. */}
      <Button
        variant="ghost"
        size="sm"
        className="max-xl:size-7 max-xl:px-0 max-md:size-11 max-md:[&_svg:not([class*=size-])]:size-5"
        asChild
      >
        <Link to="/dashboard" title="Dashboard">
          <Home />
          <span className="max-xl:sr-only">Dashboard</span>
        </Link>
      </Button>
    </div>
  )

  // Center: Tabs
  const bandTabs = (
    <div
      key="tabs"
      className="flex min-w-0 flex-1 items-stretch self-stretch overflow-x-auto [--tw-border-style:var(--rule-style)] max-md:h-12 max-md:basis-full max-md:border-t max-md:border-line md:ml-1 md:border-l md:border-line"
    >
      {openTabs.map((tab) => {
        const isActive = tab.id === activeTabId
        return (
          <div
            key={tab.id}
            className={cn(
              'group relative flex shrink-0 cursor-pointer items-center gap-2 border-r border-line pr-1.5 pl-3 text-xs transition-colors [--tw-border-style:var(--rule-style)] hover:bg-raised',
              'after:pointer-events-none after:absolute after:inset-x-0 after:-bottom-px after:h-0.5',
              isActive ? 'text-foreground after:bg-brand' : 'text-text-2'
            )}
            onClick={() => switchTab(tab)}
          >
            <Badge variant="secondary" className="font-mono">
              {tab.endpoint.method}
            </Badge>
            <span className="max-w-[100px] truncate">{tab.endpoint.name}</span>
            {tab.modified && <span className="size-1.5 shrink-0 rounded-full bg-warning" />}
            <button
              type="button"
              className={cn(
                'flex size-5 items-center justify-center rounded-sm text-text-2 outline-ring transition-[opacity,color] hover:bg-pressed hover:text-foreground focus-visible:opacity-100 focus-visible:outline-2 max-md:size-11',
                isActive
                  ? 'opacity-100'
                  : 'opacity-0 group-hover:opacity-100 pointer-coarse:opacity-100'
              )}
              onClick={(e) => closeTab(tab.id, e)}
            >
              <X className="size-3.5 max-md:size-4" />
            </button>
          </div>
        )
      })}
      <Button
        variant="ghost"
        size="icon-xs"
        className="mx-1 self-center max-md:size-11"
        onClick={() => {
          // Select first available endpoint
          const firstCat = Object.keys(endpoints)[0]
          if (firstCat && endpoints[firstCat]?.[0]) {
            selectEndpoint(endpoints[firstCat][0])
          }
        }}
        aria-label="New request tab"
      >
        <Plus />
      </Button>
    </div>
  )

  // REST API or WebSocket
  const bandMode = (
    <div
      key="mode"
      className="flex shrink-0 items-stretch rounded-md bg-raised p-0.5 max-md:mx-3 max-md:mb-2 max-md:h-12 max-md:basis-[calc(100%-1.5rem)] md:h-7"
    >
      {(
        [
          ['rest', 'REST API'],
          ['websocket', 'WebSocket'],
        ] as const
      ).map(([value, label]) => (
        <Button
          key={value}
          variant="ghost"
          size="xs"
          className={cn(
            'h-full rounded-sm border px-[11px] max-md:flex-1 max-md:text-base',
            playgroundMode === value
              ? 'border-line bg-surface text-foreground hover:bg-surface'
              : 'border-transparent hover:bg-transparent'
          )}
          onClick={() => setPlaygroundMode(value)}
        >
          {label}
        </Button>
      ))}
    </div>
  )

  // Right: account controls
  const bandAccount = (
    <div
      key="account"
      className="ml-auto flex shrink-0 items-center gap-1 max-md:h-14 max-md:pr-1.5 md:pl-2"
    >
      {/* Broker: shown from 1024, as in the app's top bar */}
      {user?.broker && (
        <Badge variant="outline" className="mr-1 hidden font-mono lg:flex">
          {user.broker}
        </Badge>
      )}

      {/* Mode Badge */}
      <span
        className={cn(MODE_PLATE, 'h-6 px-2 max-md:mr-1 max-md:h-8 max-md:px-2.5 max-md:text-sm')}
      >
        <span className="hidden 2xl:inline">
          {appMode === 'live' ? 'Live Mode' : 'Analyze Mode'}
        </span>
        <span className="2xl:hidden">{appMode === 'live' ? 'Live' : 'Analyze'}</span>
      </span>

      {/* Mode Toggle */}
      <Button
        variant="ghost"
        size="icon"
        className="max-md:size-11 max-md:[&_svg:not([class*=size-])]:size-5"
        onClick={handleModeToggle}
        disabled={isTogglingMode}
        title={`Switch to ${appMode === 'live' ? 'Analyze' : 'Live'} mode`}
        aria-label={`Switch to ${appMode === 'live' ? 'Analyze' : 'Live'} mode`}
      >
        {isTogglingMode ? <Spinner /> : appMode === 'live' ? <Zap /> : <BarChart3 />}
      </Button>

      {/* Theme Toggle */}
      <Button
        variant="ghost"
        size="icon"
        className="max-md:size-11 max-md:[&_svg:not([class*=size-])]:size-5"
        onClick={toggleMode}
        disabled={appMode !== 'live'}
        title={mode === 'light' ? 'Switch to dark mode' : 'Switch to light mode'}
        aria-label={mode === 'light' ? 'Switch to dark mode' : 'Switch to light mode'}
      >
        {mode === 'light' ? <Sun /> : <Moon />}
      </Button>

      {/* Profile Dropdown */}
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button
            variant="ghost"
            size="icon"
            className="group rounded-full hover:bg-transparent active:bg-transparent data-[state=open]:bg-transparent max-md:size-11"
            aria-label="Open profile menu"
          >
            <span className="flex size-7 items-center justify-center rounded-full bg-ink text-xs leading-4 font-semibold text-on-ink uppercase outline-brand outline-offset-2 group-hover:bg-ink/88 group-data-[state=open]:outline-2 max-md:size-9 max-md:text-sm">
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
              <item.icon />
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
              <BookOpen />
              Docs
            </a>
          </DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem variant="destructive" onClick={() => setShowLogoutDialog(true)}>
            <LogOut />
            Logout
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  )

  return (
    <div className="flex h-full flex-col bg-canvas text-foreground">
      {/* Top band. From 768 it is one 40 row: the sidebar toggle, the logo,
          Dashboard, the request tabs, REST API or WebSocket and the account
          controls. On a phone the same items wrap into three rows: the
          toggle, Dashboard and the account controls; then REST API or
          WebSocket; then the tabs. Each width renders its own order. */}
      <div className="flex shrink-0 flex-wrap items-center border-b border-line bg-surface [--tw-border-style:var(--rule-style)] md:h-10 md:flex-nowrap md:gap-1 md:px-2">
        {wide
          ? [bandLeft, bandTabs, bandMode, bandAccount]
          : [bandLeft, bandAccount, bandMode, bandTabs]}
      </div>

      <LogoutConfirmDialog
        open={showLogoutDialog}
        onOpenChange={setShowLogoutDialog}
        onConfirm={handleLogout}
      />

      {/* Main Content */}
      <div className="relative flex min-h-0 flex-1 overflow-hidden">
        {playgroundMode === 'websocket' ? (
          /* WebSocket Mode */
          <WebSocketTesterPanel apiKey={apiKey} initialMessage={wsInitialMessage} />
        ) : (
          <>
            {/* Sidebar: a 224 column from 768; on a phone a 320 sheet over the page */}
            <PlaygroundSidebar
              isSidebarOpen={isSidebarOpen}
              searchQuery={searchQuery}
              onSearchQueryChange={setSearchQuery}
              filteredEndpoints={filteredEndpoints}
              collapsedCategories={collapsedCategories}
              onToggleCategory={toggleCategory}
              activePath={activeTab?.endpoint.path}
              onSelectEndpoint={selectEndpoint}
              apiKey={apiKey}
              showApiKey={showApiKey}
              onToggleApiKey={() => setShowApiKey(!showApiKey)}
              onCopyApiKey={copyApiKey}
            />

            {/* Main Panels */}
            <div className="flex min-w-0 flex-1 flex-col overflow-hidden max-md:overflow-y-auto">
              {activeTab ? (
                <>
                  {/* URL Bar */}
                  <div className="flex h-12 shrink-0 items-center gap-2 border-b border-line bg-surface px-3 [--tw-border-style:var(--rule-style)] max-md:h-auto max-md:min-h-16 max-md:py-2">
                    <Badge variant="secondary" className="shrink-0 font-mono">
                      {method}
                    </Badge>
                    {/* From 768 the URL keeps one line and the path is cut; a phone wraps it,
                        the path under the host when both do not fit, so none of it is lost.
                        The full URL also stays in the field's title. */}
                    <div
                      className="relative flex h-8 min-w-0 flex-1 items-center overflow-hidden rounded-md bg-raised px-3 font-mono text-sm whitespace-nowrap max-md:h-auto max-md:min-h-11 max-md:flex-wrap max-md:py-1.5 max-md:whitespace-normal"
                      title={method === 'WS' ? url : `${hostServer}${url}`}
                    >
                      {method === 'WS' ? (
                        <span className="text-foreground max-md:min-w-0 max-md:[overflow-wrap:anywhere] md:truncate">
                          {url}
                        </span>
                      ) : (
                        <>
                          <span className="text-text-3 max-md:min-w-0 max-md:[overflow-wrap:anywhere] md:shrink-0">
                            {hostServer}
                          </span>
                          <span className="text-foreground max-md:min-w-0 max-md:[overflow-wrap:anywhere] md:truncate">
                            {url}
                          </span>
                        </>
                      )}
                    </div>
                    <Button
                      className="shrink-0 max-md:h-11 max-md:px-[15px] max-md:text-base"
                      onClick={sendRequest}
                      disabled={isLoading}
                    >
                      {isLoading ? (
                        <Spinner />
                      ) : (
                        <>
                          <Send />
                          Send
                        </>
                      )}
                    </Button>
                  </div>

                  {/* Request/Response Panels: side by side from 768, stacked on a phone */}
                  <div className="flex min-h-0 flex-1 overflow-hidden max-md:flex-none max-md:flex-col max-md:overflow-visible">
                    {/* Request Panel */}
                    <div className="flex min-w-0 flex-1 flex-col border-line [--tw-border-style:var(--rule-style)] max-md:h-[300px] max-md:flex-none max-md:border-b md:border-r">
                      {/* Request Tabs */}
                      <Tabs defaultValue="body" className="flex min-h-0 flex-1 flex-col gap-0">
                        <div className="flex h-9 shrink-0 items-center justify-between border-b border-line bg-surface pr-2 [--tw-border-style:var(--rule-style)] max-md:h-12">
                          <TabsList className="h-full border-b-0">
                            <TabsTrigger
                              value="body"
                              className="flex-none max-md:px-4 max-md:text-base"
                            >
                              Body
                            </TabsTrigger>
                            <TabsTrigger
                              value="headers"
                              className="flex-none max-md:px-4 max-md:text-base"
                            >
                              Headers
                            </TabsTrigger>
                          </TabsList>
                          <div className="flex items-center gap-1">
                            <span className="mr-1 font-mono text-xs text-text-3 max-md:hidden">
                              JSON
                            </span>
                            <Button
                              variant="ghost"
                              size="xs"
                              className="max-md:h-11 max-md:px-3 max-md:text-base"
                              onClick={prettifyBody}
                            >
                              Prettify
                            </Button>
                          </div>
                        </div>

                        <TabsContent value="body" className="m-0 flex-1 overflow-hidden">
                          <div className="flex h-full bg-surface">
                            <JsonEditor
                              value={requestBody}
                              onChange={updateCurrentTabBody}
                              placeholder='{"apikey": ""}'
                              className="min-h-0 flex-1"
                            />
                          </div>
                        </TabsContent>

                        <TabsContent
                          value="headers"
                          className="m-0 flex-1 overflow-auto bg-surface p-4"
                        >
                          <div className="space-y-2 font-mono text-xs">
                            <div className="flex gap-2">
                              <span className="text-text-2">Content-Type:</span>
                              <span className="text-foreground">application/json</span>
                            </div>
                            <div className="flex gap-2">
                              <span className="text-text-2">Accept:</span>
                              <span className="text-foreground">application/json</span>
                            </div>
                          </div>
                        </TabsContent>
                      </Tabs>
                    </div>

                    {/* Response Panel */}
                    <PlaygroundResponse
                      isLoading={isLoading}
                      responseStatus={responseStatus}
                      responseTime={responseTime}
                      responseSize={responseSize}
                      responseData={responseData}
                      responseHeaders={responseHeaders}
                      onCopyCurl={copyCurl}
                      onCopyResponse={copyResponse}
                    />
                  </div>
                </>
              ) : (
                /* Empty State */
                <div className="flex flex-1 flex-col items-center justify-center bg-surface px-4 text-center">
                  <img
                    src="/images/android-chrome-192x192.png"
                    alt="OpenAlgo"
                    className="mb-4 size-10"
                  />
                  <h2 className="mb-1 text-base font-semibold text-foreground">
                    API Playground [WS-TEST]
                  </h2>
                  <p className="mb-4 text-sm text-text-2">
                    Select an endpoint from the sidebar to get started
                  </p>
                  {!apiKey && (
                    <Button
                      variant="outline"
                      size="sm"
                      className="max-md:h-11 max-md:px-[15px] max-md:text-sm"
                      asChild
                    >
                      <Link to="/apikey">
                        <Key />
                        Generate API Key
                      </Link>
                    </Button>
                  )}
                </div>
              )}
            </div>
          </>
        )}
      </div>
    </div>
  )
}
