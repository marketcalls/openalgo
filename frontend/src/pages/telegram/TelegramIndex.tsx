import {
  BarChart3,
  Bot,
  ChevronRight,
  type LucideIcon,
  Power,
  PowerOff,
  Send,
  Settings,
  Users,
} from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link } from 'react-router'
import { webClient } from '@/api/client'
import { telegramApi } from '@/api/telegram'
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
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Spinner } from '@/components/ui/page-loader'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { Textarea } from '@/components/ui/textarea'
import { cn } from '@/lib/utils'
import type { CommandStats, TelegramBotStatus, TelegramUser } from '@/types/telegram'
import { showToast } from '@/utils/toast'

/** A hairline that turns dashed in Analyzer. */
const RULE = '[--tw-border-style:var(--rule-style)]'

/**
 * The page reaches the frame's edges so its panels tile on hairlines (decision 9): the
 * margins undo the frame's padding, and the height keeps the column rule running to the
 * status strip.
 */
const PAGE =
  '-mx-3 -mt-3 flex min-h-[calc(100%+0.75rem)] flex-col md:-mb-3 md:min-h-[calc(100%+1.5rem)] xl:-m-4 xl:min-h-[calc(100%+2rem)]'

/** Labels over figures and table columns. */
const MICRO =
  'text-xs leading-4 font-medium tracking-[0.06em] text-text-3 uppercase font-stretch-[90%]'

/** Every control reaches 44 on a phone. */
const TOUCH = 'max-md:h-11 max-md:px-[15px] max-md:text-sm'

/** A panel title with its one-line note beside it, or under it on a phone. */
const PANEL_HEADER = 'flex flex-col gap-0.5 md:flex-row md:items-baseline md:gap-2'
const PANEL_NOTE = 'md:text-xs md:leading-4'

/** The bot's pages, each a row with its chevron always shown. */
const BOT_PAGES: { to: string; icon: LucideIcon; title: string; description: string }[] = [
  {
    to: '/telegram/config',
    icon: Settings,
    title: 'Configuration',
    description: 'Configure bot settings',
  },
  { to: '/telegram/users', icon: Users, title: 'Users', description: 'Manage linked users' },
  {
    to: '/telegram/analytics',
    icon: BarChart3,
    title: 'Analytics',
    description: 'View usage statistics',
  },
]

/** One figure under its label; four make a strip, two by two on a phone. */
function Figure({ label, value }: { label: string; value: number }) {
  return (
    <div
      className={cn(
        'border-b border-line p-3 max-md:odd:border-r md:not-last:border-r xl:p-4',
        RULE
      )}
    >
      <p className={MICRO}>{label}</p>
      <p className="mt-1 font-mono text-base leading-6 text-foreground">{value}</p>
    </div>
  )
}

/** How often the page reads the bot status while the bot is reaching Telegram or stopping. */
const STATUS_REFRESH_MS = 2000

function isSettling(status: TelegramBotStatus): boolean {
  const state = status.connection?.state
  return (
    state === 'connecting' ||
    state === 'retrying' ||
    state === 'flood_control' ||
    state === 'stopping'
  )
}

function connectionLine(status: TelegramBotStatus): string {
  const connection = status.connection
  if (connection?.state === 'stopping') return 'Stopping the bot...'
  if (status.is_running) return 'Bot is running'
  if (connection?.state === 'retrying') {
    return `Reconnecting to Telegram. Next attempt in ${connection.retry_in_seconds ?? 0} s; Start Bot tries now.`
  }
  if (connection?.state === 'flood_control') {
    return `Telegram asked the bot to wait. Next attempt in ${connection.retry_in_seconds ?? 0} s.`
  }
  if (connection?.state === 'connecting') return 'Connecting to Telegram...'
  if (connection?.state === 'token_rejected') {
    return 'Telegram did not accept the bot token. Copy it again from BotFather, save it under Configuration, then press Start Bot.'
  }
  return 'Bot is stopped'
}

interface TelegramIndexData {
  bot_status: TelegramBotStatus
  config: {
    bot_username: string | null
    broadcast_enabled: boolean
    rate_limit_per_minute: number
    is_active: boolean
  }
  users: TelegramUser[]
  stats: CommandStats[]
  telegram_user: TelegramUser | null
}

export default function TelegramIndex() {
  const [data, setData] = useState<TelegramIndexData | null>(null)
  const [isLoading, setIsLoading] = useState(true)
  const [isStarting, setIsStarting] = useState(false)
  const [isStopping, setIsStopping] = useState(false)
  const [isSendingTest, setIsSendingTest] = useState(false)

  // Broadcast state
  const [broadcastMessage, setBroadcastMessage] = useState('')
  const [showBroadcastConfirm, setShowBroadcastConfirm] = useState(false)
  const [isBroadcasting, setIsBroadcasting] = useState(false)

  // biome-ignore lint/correctness/useExhaustiveDependencies: one-time fetch on mount; fetchData should not re-run on every render
  useEffect(() => {
    fetchData()
  }, [])

  const settling = data !== null && isSettling(data.bot_status)
  const stopping = data?.bot_status.connection?.state === 'stopping'

  useEffect(() => {
    if (!settling) return
    let cancelled = false
    let reading = false
    const refresh = async () => {
      if (reading) return
      reading = true
      try {
        const status = await telegramApi.getBotStatus()
        if (!cancelled) {
          setData((current) => (current ? { ...current, bot_status: status } : current))
        }
      } catch {
        // A missed read changes nothing on screen; the next one follows.
      } finally {
        reading = false
      }
    }
    const interval = setInterval(refresh, STATUS_REFRESH_MS)
    return () => {
      cancelled = true
      clearInterval(interval)
    }
  }, [settling])

  const fetchData = async () => {
    try {
      const response = await webClient.get<{ status: string; data: TelegramIndexData }>(
        '/telegram/api/index'
      )
      setData(response.data.data)
    } catch (_error) {
      showToast.error('Failed to load Telegram data', 'telegram')
    } finally {
      setIsLoading(false)
    }
  }

  const handleStartBot = async () => {
    setIsStarting(true)
    try {
      const response = await webClient.post<{ status: string; message: string }>(
        '/telegram/bot/start'
      )
      if (response.data.status === 'success') {
        showToast.success(response.data.message || 'Bot started successfully', 'telegram')
      } else {
        showToast.error(response.data.message || 'Failed to start bot', 'telegram')
      }
    } catch (error: unknown) {
      const err = error as { response?: { data?: { message?: string } } }
      showToast.error(err.response?.data?.message || 'Failed to start bot', 'telegram')
    } finally {
      setIsStarting(false)
    }
    // A start that did not get through yet leaves the bot trying, which the
    // status card shows.
    fetchData()
  }

  const handleStopBot = async () => {
    setIsStopping(true)
    try {
      const response = await webClient.post<{ status: string; message: string }>(
        '/telegram/bot/stop'
      )
      if (response.data.status === 'success') {
        showToast.success(response.data.message || 'Bot stopped successfully', 'telegram')
        fetchData()
      } else {
        showToast.error(response.data.message || 'Failed to stop bot', 'telegram')
      }
    } catch (error: unknown) {
      const err = error as { response?: { data?: { message?: string } } }
      showToast.error(err.response?.data?.message || 'Failed to stop bot', 'telegram')
    } finally {
      setIsStopping(false)
    }
  }

  const handleSendTest = async () => {
    setIsSendingTest(true)
    try {
      const response = await webClient.post<{ status: string; message: string }>(
        '/telegram/test-message'
      )
      if (response.data.status === 'success') {
        showToast.success(response.data.message || 'Test message sent', 'telegram')
      } else {
        showToast.error(response.data.message || 'Failed to send test message', 'telegram')
      }
    } catch (error: unknown) {
      const err = error as { response?: { data?: { message?: string } } }
      showToast.error(err.response?.data?.message || 'Failed to send test message', 'telegram')
    } finally {
      setIsSendingTest(false)
    }
  }

  const handleBroadcast = async () => {
    if (!broadcastMessage.trim()) {
      showToast.error('Please enter a message to broadcast', 'telegram')
      return
    }
    setShowBroadcastConfirm(true)
  }

  const confirmBroadcast = async () => {
    setShowBroadcastConfirm(false)
    setIsBroadcasting(true)
    try {
      const response = await webClient.post<{
        status: string
        message: string
        success_count?: number
        fail_count?: number
      }>('/telegram/broadcast', { message: broadcastMessage })

      if (response.data.status === 'success') {
        showToast.success(response.data.message || 'Broadcast sent successfully', 'telegram')
        setBroadcastMessage('')
      } else {
        showToast.error(response.data.message || 'Failed to send broadcast', 'telegram')
      }
    } catch (error: unknown) {
      const err = error as { response?: { data?: { message?: string } } }
      showToast.error(err.response?.data?.message || 'Failed to send broadcast', 'telegram')
    } finally {
      setIsBroadcasting(false)
    }
  }

  if (isLoading) {
    return (
      <div className="flex items-center justify-center py-16 text-text-2">
        <Spinner size={20} />
      </div>
    )
  }

  if (!data) {
    return (
      <div className="flex items-center justify-center py-16">
        <p className="text-sm leading-5 text-text-2">Failed to load Telegram data</p>
      </div>
    )
  }

  const { bot_status, config, users = [], stats = [] } = data
  const safeUsers = Array.isArray(users) ? users : []
  const safeStats = Array.isArray(stats) ? stats : []
  const activeUsers = safeUsers.filter((u) => u.notifications_enabled).length

  return (
    <div className={PAGE}>
      {/* Header */}
      <div
        className={cn(
          'flex min-h-14 flex-col gap-3 border-b border-line bg-surface p-3 md:flex-row md:items-center md:justify-between xl:px-4',
          RULE
        )}
      >
        <h1 className="sr-only">Telegram Bot</h1>
        <p className="text-sm leading-5 text-text-2">
          Manage your Telegram bot for trade notifications
        </p>
        <div className="flex flex-wrap gap-2">
          {!bot_status.is_running && (
            <Button
              className={cn(TOUCH, 'max-md:flex-1')}
              onClick={handleStartBot}
              disabled={isStarting || !bot_status.is_configured}
            >
              <Power />
              {isStarting ? 'Starting...' : 'Start Bot'}
            </Button>
          )}
          {(bot_status.is_running || settling) && !stopping && (
            <Button
              // Decision 18: an action on the page is outlined; solid red is
              // only a confirm dialog's final button.
              variant="danger-outline"
              className={cn(TOUCH, 'max-md:flex-1')}
              onClick={handleStopBot}
              disabled={isStopping}
            >
              <PowerOff />
              {isStopping ? 'Stopping...' : 'Stop Bot'}
            </Button>
          )}
          <Button variant="secondary" className={TOUCH} asChild>
            <Link to="/telegram/config">
              <Settings />
              Configuration
            </Link>
          </Button>
        </div>
      </div>

      <div className="grid flex-1 content-start lg:grid-cols-[360px_minmax(0,1fr)] lg:grid-rows-[auto_1fr] lg:content-stretch xl:grid-cols-[400px_minmax(0,1fr)]">
        {/* Status */}
        <div
          className={cn('flex items-start gap-3 border-b border-line p-3 lg:border-r xl:p-4', RULE)}
        >
          <div
            className={cn(
              'flex size-10 shrink-0 items-center justify-center rounded-full',
              bot_status.is_running ? 'bg-profit-soft text-profit' : 'bg-raised text-text-3'
            )}
          >
            <Bot className="size-5" />
          </div>
          <div className="min-w-0 flex-1">
            <p
              className={cn(
                'truncate text-sm leading-5 font-medium text-foreground',
                config.bot_username && 'font-mono'
              )}
            >
              {config.bot_username ? `@${config.bot_username}` : 'Bot Not Configured'}
            </p>
            <p className="text-xs leading-4 text-text-2">{connectionLine(bot_status)}</p>
          </div>
          {settling ? (
            <Badge variant="warning">{stopping ? 'Stopping' : 'Reconnecting'}</Badge>
          ) : (
            <Badge variant={bot_status.is_running ? 'profit' : 'secondary'}>
              {bot_status.is_running ? 'Online' : 'Offline'}
            </Badge>
          )}
        </div>

        {/* Figures */}
        <div className="grid grid-cols-2 md:grid-cols-4">
          <Figure label="Total Users" value={safeUsers.length} />
          <Figure label="Active Users" value={activeUsers} />
          <Figure label="Commands (7d)" value={safeStats.reduce((sum, s) => sum + s.count, 0)} />
          <Figure label="Rate Limit/min" value={config.rate_limit_per_minute} />
        </div>

        {/* Quick Actions */}
        <div className={cn('flex flex-col lg:border-r lg:border-line', RULE)}>
          {BOT_PAGES.map(({ to, icon: Icon, title, description }) => (
            <Link
              key={to}
              to={to}
              className={cn(
                'flex min-h-14 items-center gap-3 border-b border-line px-3 py-2 transition-colors hover:bg-raised focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring xl:px-4',
                RULE
              )}
            >
              <Icon className="size-5 shrink-0 text-text-2" />
              <div className="min-w-0 flex-1">
                <h3 className="text-sm leading-5 font-medium text-foreground">{title}</h3>
                <p className="text-xs leading-4 text-text-2">{description}</p>
              </div>
              <ChevronRight className="size-4 shrink-0 text-text-3" />
            </Link>
          ))}

          <div
            className={cn(
              'flex min-h-14 items-center gap-3 border-b border-line px-3 py-2 xl:px-4',
              RULE
            )}
          >
            <Send className="size-5 shrink-0 text-text-2" />
            <div className="min-w-0 flex-1">
              <h3 className="text-sm leading-5 font-medium text-foreground">Test Message</h3>
              <p className="text-xs leading-4 text-text-2">Send a test notification</p>
            </div>
            <Button
              size="sm"
              variant="secondary"
              className={TOUCH}
              onClick={handleSendTest}
              disabled={isSendingTest || !bot_status.is_running}
            >
              {isSendingTest ? 'Sending...' : 'Send Test'}
            </Button>
          </div>

          {/* Your Telegram Link Status */}
          {data.telegram_user && (
            <Card className={cn('border-0 border-b', RULE)}>
              <CardHeader>
                <CardTitle>Your Telegram Link</CardTitle>
              </CardHeader>
              <CardContent className="flex items-center justify-between gap-3">
                <div className="min-w-0">
                  <p className="truncate font-mono text-sm leading-5 font-medium text-foreground">
                    @{data.telegram_user.telegram_username || data.telegram_user.first_name}
                  </p>
                  <p className="text-xs leading-4 text-text-2">
                    Notifications:{' '}
                    {data.telegram_user.notifications_enabled ? 'Enabled' : 'Disabled'}
                  </p>
                </div>
                <Badge variant={data.telegram_user.notifications_enabled ? 'profit' : 'secondary'}>
                  {data.telegram_user.notifications_enabled ? 'Active' : 'Inactive'}
                </Badge>
              </CardContent>
            </Card>
          )}
        </div>

        <div className="min-w-0">
          {/* Broadcast Message */}
          <Card className={cn('border-0 border-b', RULE)}>
            <CardHeader className={PANEL_HEADER}>
              <CardTitle>Broadcast Message</CardTitle>
              <CardDescription className={PANEL_NOTE}>Send a message to all users</CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              <Textarea
                placeholder="Enter your message here..."
                value={broadcastMessage}
                onChange={(e) => setBroadcastMessage(e.target.value)}
                rows={4}
              />
              <div className="flex flex-col gap-2 md:flex-row-reverse md:items-center md:justify-between">
                <Button
                  className={TOUCH}
                  onClick={handleBroadcast}
                  disabled={isBroadcasting || !bot_status.is_running || !config.broadcast_enabled}
                >
                  <Send />
                  {isBroadcasting ? 'Broadcasting...' : 'Send Broadcast'}
                </Button>
                {!config.broadcast_enabled && (
                  <p className="text-sm leading-5 text-text-2">
                    Broadcast is disabled. Enable it in Configuration.
                  </p>
                )}
              </div>
            </CardContent>
          </Card>

          {/* Popular Commands Table */}
          {safeStats.length > 0 && (
            <Card className="border-0">
              <CardHeader className={PANEL_HEADER}>
                <CardTitle>Popular Commands (Last 7 Days)</CardTitle>
                <CardDescription className={PANEL_NOTE}>Most used bot commands</CardDescription>
              </CardHeader>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead className="first:pl-3 xl:first:pl-4">Command</TableHead>
                    <TableHead className="w-20 text-right">Count</TableHead>
                    <TableHead className="w-40 last:pr-3 xl:last:pr-4 md:w-48">
                      Percentage
                    </TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {safeStats.map((stat) => {
                    const totalCommands = safeStats.reduce((sum, s) => sum + s.count, 0)
                    const percentage = totalCommands > 0 ? (stat.count / totalCommands) * 100 : 0
                    return (
                      <TableRow key={stat.command}>
                        <TableCell className="py-1.5 first:pl-3 xl:first:pl-4">
                          <Badge variant="secondary" className="font-mono">
                            /{stat.command}
                          </Badge>
                        </TableCell>
                        <TableCell className="py-1.5 text-right font-mono">{stat.count}</TableCell>
                        <TableCell className="py-1.5 last:pr-3 xl:last:pr-4">
                          <div className="flex items-center gap-2">
                            <div className="h-1 flex-1 rounded-full bg-line">
                              <div
                                className="h-1 rounded-full bg-text-2"
                                style={{ width: `${percentage}%` }}
                              />
                            </div>
                            <span className="w-14 text-right font-mono text-text-2">
                              {percentage.toFixed(1)}%
                            </span>
                          </div>
                        </TableCell>
                      </TableRow>
                    )
                  })}
                </TableBody>
              </Table>
            </Card>
          )}
        </div>
      </div>

      {/* Broadcast Confirmation Dialog */}
      <AlertDialog open={showBroadcastConfirm} onOpenChange={setShowBroadcastConfirm}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Confirm Broadcast</AlertDialogTitle>
            <AlertDialogDescription>
              Are you sure you want to send this message to all users?
            </AlertDialogDescription>
          </AlertDialogHeader>
          <div className="rounded-md bg-raised p-3">
            <p className="text-sm leading-5 whitespace-pre-wrap text-foreground">
              {broadcastMessage}
            </p>
          </div>
          <p className="text-xs leading-4 text-text-2">
            This will be sent to {activeUsers} active users ({safeUsers.length} total users)
          </p>
          <AlertDialogFooter>
            <AlertDialogCancel className="max-md:h-11">Cancel</AlertDialogCancel>
            <AlertDialogAction className="max-md:h-11" onClick={confirmBroadcast}>
              Send Broadcast
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}
