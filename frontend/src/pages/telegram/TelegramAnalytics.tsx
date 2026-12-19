import { ArrowLeft } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link } from 'react-router'
import { webClient } from '@/api/client'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Spinner } from '@/components/ui/page-loader'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table'
import { cn } from '@/lib/utils'
import type {
  CommandStats,
  TelegramAnalytics as TelegramAnalyticsType,
  TelegramUser,
} from '@/types/telegram'
import { showToast } from '@/utils/toast'

/** A hairline that turns dashed in Analyzer. */
const RULE = '[--tw-border-style:var(--rule-style)]'

/**
 * The page reaches the frame's edges so its panels tile on hairlines (decision 9): the
 * margins undo the frame's padding, and the height keeps the panel running to the status
 * strip.
 */
const PAGE =
  '-mx-3 -mt-3 flex min-h-[calc(100%+0.75rem)] flex-col md:-mb-3 md:min-h-[calc(100%+1.5rem)] xl:-m-4 xl:min-h-[calc(100%+2rem)]'

/** Labels over figures. */
const MICRO =
  'text-xs leading-4 font-medium tracking-[0.06em] text-text-3 uppercase font-stretch-[90%]'

/** A panel title with its one-line note beside it, or under it on a phone. */
const PANEL_HEADER = 'flex flex-col gap-0.5 md:flex-row md:items-baseline md:gap-2'
const PANEL_NOTE = 'md:text-xs md:leading-4'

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

/** A period's commands, most used first, each with its share as a neutral bar. */
function CommandShares({
  title,
  stats,
  top,
  total,
  emptyText,
  className,
}: {
  title: string
  stats: CommandStats[]
  top: CommandStats | null
  total: number
  emptyText: string
  className?: string
}) {
  return (
    <Card className={cn('border-0 border-b', RULE, className)}>
      <CardHeader className={PANEL_HEADER}>
        <CardTitle>{title}</CardTitle>
        <CardDescription className={PANEL_NOTE}>
          {top ? `Most used: /${top.command} (${top.count} times)` : 'No commands recorded'}
        </CardDescription>
      </CardHeader>
      {stats.length === 0 ? (
        <p className="py-12 text-center text-sm leading-5 text-text-2">{emptyText}</p>
      ) : (
        <div className="py-1">
          {stats.map((stat) => (
            <div
              key={stat.command}
              className="flex h-8 items-center justify-between gap-3 border-b border-grid px-3 last:border-0 xl:px-4"
            >
              <Badge variant="secondary" className="font-mono">
                /{stat.command}
              </Badge>
              <div className="flex items-center gap-4">
                <div className="h-1 w-32 rounded-full bg-line">
                  <div
                    className="h-1 rounded-full bg-text-2"
                    style={{ width: `${(stat.count / total) * 100}%` }}
                  />
                </div>
                <span className="w-12 text-right font-mono text-sm text-foreground">
                  {stat.count}
                </span>
              </div>
            </div>
          ))}
        </div>
      )}
    </Card>
  )
}

export default function TelegramAnalytics() {
  const [analytics, setAnalytics] = useState<TelegramAnalyticsType | null>(null)
  const [isLoading, setIsLoading] = useState(true)

  // biome-ignore lint/correctness/useExhaustiveDependencies: one-time fetch on mount; fetchAnalytics should not re-run on every render
  useEffect(() => {
    fetchAnalytics()
  }, [])

  const fetchAnalytics = async () => {
    try {
      const response = await webClient.get<{ status: string; data: TelegramAnalyticsType }>(
        '/telegram/api/analytics'
      )
      setAnalytics(response.data.data)
    } catch (_error) {
      showToast.error('Failed to load analytics', 'telegram')
    } finally {
      setIsLoading(false)
    }
  }

  const getTotalCommands = (stats: CommandStats[] | undefined | null) => {
    if (!Array.isArray(stats)) return 0
    return stats.reduce((sum, s) => sum + s.count, 0)
  }

  const getTopCommand = (stats: CommandStats[] | undefined | null) => {
    if (!Array.isArray(stats) || stats.length === 0) return null
    return stats.reduce((max, s) => (s.count > max.count ? s : max), stats[0])
  }

  // A date the server did not send reads as the missing-value dash (decision 12).
  const formatDate = (dateString: string | null) => {
    if (!dateString) return '--'
    return new Date(dateString).toLocaleString()
  }

  const handle = (user: TelegramUser) =>
    user.telegram_username ? `@${user.telegram_username}` : user.first_name || 'Unknown'

  const account = (user: TelegramUser) =>
    user.openalgo_username ? (
      <Badge variant="secondary" className="font-mono">
        {user.openalgo_username}
      </Badge>
    ) : (
      <span className="font-mono text-text-3">--</span>
    )

  const status = (user: TelegramUser) =>
    user.notifications_enabled ? (
      <Badge variant="profit">Active</Badge>
    ) : (
      <Badge variant="secondary">Inactive</Badge>
    )

  if (isLoading) {
    return (
      <div className="flex items-center justify-center py-16 text-text-2">
        <Spinner size={20} />
      </div>
    )
  }

  if (!analytics) {
    return (
      <div className="flex items-center justify-center py-16">
        <p className="text-sm leading-5 text-text-2">Failed to load analytics data</p>
      </div>
    )
  }

  // Ensure arrays are safe to use
  const safeStats7d = Array.isArray(analytics.stats_7d) ? analytics.stats_7d : []
  const safeStats30d = Array.isArray(analytics.stats_30d) ? analytics.stats_30d : []
  const safeUsers = Array.isArray(analytics.users) ? analytics.users : []

  const topCommand7d = getTopCommand(safeStats7d)
  const topCommand30d = getTopCommand(safeStats30d)
  const recentUsers = safeUsers.slice(0, 10)

  return (
    <div className={PAGE}>
      {/* Header */}
      <div
        className={cn(
          'flex min-h-14 items-center gap-2 border-b border-line bg-surface p-3 xl:px-4',
          RULE
        )}
      >
        <Link
          to="/telegram"
          className="-ml-1 inline-flex size-8 shrink-0 items-center justify-center rounded-md text-text-2 hover:bg-raised hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring max-md:size-11"
        >
          <ArrowLeft className="size-4" />
        </Link>
        <h1 className="sr-only">Bot Analytics</h1>
        <p className="text-sm leading-5 text-text-2">
          View usage statistics and trends for your Telegram bot
        </p>
      </div>

      {/* Overview Stats */}
      <div className="grid grid-cols-2 md:grid-cols-4">
        <Figure label="Total Users" value={analytics.total_users} />
        <Figure label="Active Users" value={analytics.active_users} />
        <Figure label="Commands (7d)" value={getTotalCommands(safeStats7d)} />
        <Figure label="Commands (30d)" value={getTotalCommands(safeStats30d)} />
      </div>

      <div className="grid md:grid-cols-2">
        <CommandShares
          title="Last 7 Days"
          stats={safeStats7d}
          top={topCommand7d}
          total={getTotalCommands(safeStats7d)}
          emptyText="No command data for the last 7 days"
          className="md:border-r"
        />
        <CommandShares
          title="Last 30 Days"
          stats={safeStats30d}
          top={topCommand30d}
          total={getTotalCommands(safeStats30d)}
          emptyText="No command data for the last 30 days"
        />
      </div>

      {/* User Activity */}
      <Card className="flex-1 border-0">
        <CardHeader className={PANEL_HEADER}>
          <CardTitle>User Activity</CardTitle>
          <CardDescription className={PANEL_NOTE}>Recent user activity overview</CardDescription>
        </CardHeader>

        {/* Table, from 768 */}
        <Table className="max-md:hidden md:max-lg:text-xs">
          <TableHeader>
            <TableRow>
              <TableHead className="first:pl-3 xl:first:pl-4">User</TableHead>
              <TableHead className="lg:w-50">OpenAlgo Account</TableHead>
              <TableHead className="lg:w-35">Status</TableHead>
              <TableHead className="lg:w-45 xl:w-55">Joined</TableHead>
              <TableHead className="last:pr-3 lg:w-45 xl:w-55 xl:last:pr-4">Last Active</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {safeUsers.length === 0 ? (
              <TableRow className="hover:bg-transparent">
                <TableCell colSpan={5} className="h-14 text-center text-sm text-text-2">
                  No users registered yet
                </TableCell>
              </TableRow>
            ) : (
              recentUsers.map((user: TelegramUser) => (
                <TableRow key={user.telegram_id}>
                  <TableCell className="font-mono font-medium first:pl-3 xl:first:pl-4">
                    {handle(user)}
                  </TableCell>
                  <TableCell>{account(user)}</TableCell>
                  <TableCell>{status(user)}</TableCell>
                  <TableCell className="font-mono text-xs">{formatDate(user.created_at)}</TableCell>
                  <TableCell
                    className={cn(
                      'font-mono text-xs last:pr-3 xl:last:pr-4',
                      !user.last_active && 'text-text-3'
                    )}
                  >
                    {formatDate(user.last_active)}
                  </TableCell>
                </TableRow>
              ))
            )}
          </TableBody>
        </Table>

        {/* Rows, below 768 */}
        <ul className="md:hidden">
          {safeUsers.length === 0 ? (
            <li className="px-3 py-8 text-center text-sm leading-5 text-text-2">
              No users registered yet
            </li>
          ) : (
            recentUsers.map((user) => (
              <li key={user.telegram_id} className="border-b border-grid px-3 py-2">
                <div className="flex min-h-7 items-center gap-2">
                  <span className="truncate font-mono text-sm leading-5 font-medium">
                    {handle(user)}
                  </span>
                  {account(user)}
                  <span className="ml-auto shrink-0">{status(user)}</span>
                </div>
                <div className="flex flex-wrap gap-x-4 text-xs leading-5 text-text-2">
                  <span>
                    Joined{' '}
                    <span className="font-mono text-foreground">{formatDate(user.created_at)}</span>
                  </span>
                  <span>
                    Last Active{' '}
                    <span
                      className={cn(
                        'font-mono',
                        user.last_active ? 'text-foreground' : 'text-text-3'
                      )}
                    >
                      {formatDate(user.last_active)}
                    </span>
                  </span>
                </div>
              </li>
            ))
          )}
        </ul>

        {safeUsers.length > 10 && (
          <div className="flex min-h-11 items-center justify-center border-t border-grid">
            <Button variant="link" className="max-md:h-11" asChild>
              <Link to="/telegram/users">View all {safeUsers.length} users</Link>
            </Button>
          </div>
        )}
      </Card>
    </div>
  )
}
