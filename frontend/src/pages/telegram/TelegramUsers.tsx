import { ArrowLeft, Search, Send, Trash2 } from 'lucide-react'
import { useEffect, useState } from 'react'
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
import { Card, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { FilterBar } from '@/components/ui/filter-bar'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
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
import type { CommandStats, TelegramUser } from '@/types/telegram'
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

/** Every control reaches 44 on a phone. */
const TOUCH = 'max-md:h-11 max-md:px-[15px]'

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

export default function TelegramUsers() {
  const [users, setUsers] = useState<TelegramUser[]>([])
  const [filteredUsers, setFilteredUsers] = useState<TelegramUser[]>([])
  const [stats, setStats] = useState<CommandStats[]>([])
  const [searchQuery, setSearchQuery] = useState('')
  const [isLoading, setIsLoading] = useState(true)

  // Message dialog state
  const [messageUser, setMessageUser] = useState<TelegramUser | null>(null)
  const [messageText, setMessageText] = useState('')
  const [isSending, setIsSending] = useState(false)

  // Unlink dialog state
  const [unlinkUser, setUnlinkUser] = useState<TelegramUser | null>(null)
  const [isUnlinking, setIsUnlinking] = useState(false)

  // biome-ignore lint/correctness/useExhaustiveDependencies: one-time fetch on mount; fetchUsers should not re-run on every render
  useEffect(() => {
    fetchUsers()
  }, [])

  useEffect(() => {
    if (searchQuery) {
      const filtered = users.filter(
        (user) =>
          user.telegram_username?.toLowerCase().includes(searchQuery.toLowerCase()) ||
          user.openalgo_username?.toLowerCase().includes(searchQuery.toLowerCase()) ||
          user.first_name?.toLowerCase().includes(searchQuery.toLowerCase())
      )
      setFilteredUsers(filtered)
    } else {
      setFilteredUsers(users)
    }
  }, [searchQuery, users])

  const fetchUsers = async () => {
    try {
      const response = await webClient.get<{
        status: string
        data: { users: TelegramUser[]; stats: CommandStats[] }
      }>('/telegram/api/users')
      const fetchedUsers = Array.isArray(response.data.data?.users) ? response.data.data.users : []
      const fetchedStats = Array.isArray(response.data.data?.stats) ? response.data.data.stats : []
      setUsers(fetchedUsers)
      setFilteredUsers(fetchedUsers)
      setStats(fetchedStats)
    } catch (_error) {
      showToast.error('Failed to load users', 'telegram')
    } finally {
      setIsLoading(false)
    }
  }

  const handleSendMessage = async () => {
    if (!messageUser || !messageText.trim()) {
      showToast.error('Please enter a message', 'telegram')
      return
    }

    setIsSending(true)
    try {
      const response = await webClient.post<{ status: string; message: string }>(
        '/telegram/send-message',
        {
          telegram_id: messageUser.telegram_id,
          message: messageText,
        }
      )

      if (response.data.status === 'success') {
        showToast.success('Message sent successfully', 'telegram')
        setMessageUser(null)
        setMessageText('')
      } else {
        showToast.error(response.data.message || 'Failed to send message', 'telegram')
      }
    } catch (error: unknown) {
      const err = error as { response?: { data?: { message?: string } } }
      showToast.error(err.response?.data?.message || 'Failed to send message', 'telegram')
    } finally {
      setIsSending(false)
    }
  }

  const handleUnlink = async () => {
    if (!unlinkUser) return

    setIsUnlinking(true)
    try {
      const response = await webClient.post<{ status: string; message: string }>(
        `/telegram/user/${unlinkUser.telegram_id}/unlink`
      )

      if (response.data.status === 'success') {
        showToast.success('User unlinked successfully', 'telegram')
        setUnlinkUser(null)
        fetchUsers()
      } else {
        showToast.error(response.data.message || 'Failed to unlink user', 'telegram')
      }
    } catch (error: unknown) {
      const err = error as { response?: { data?: { message?: string } } }
      showToast.error(err.response?.data?.message || 'Failed to unlink user', 'telegram')
    } finally {
      setIsUnlinking(false)
    }
  }

  // A date the server did not send reads as the missing-value dash (decision 12).
  const formatDate = (dateString: string | null) => {
    if (!dateString) return '--'
    return new Date(dateString).toLocaleString()
  }

  const handle = (user: TelegramUser) =>
    user.telegram_username ? `@${user.telegram_username}` : user.first_name || 'Unknown'

  const emptyText = searchQuery ? 'No matching users found' : 'No users registered yet'

  const account = (user: TelegramUser) =>
    user.openalgo_username ? (
      <Badge variant="secondary" className="font-mono">
        {user.openalgo_username}
      </Badge>
    ) : (
      <span className="text-text-3">Not linked</span>
    )

  const notifications = (user: TelegramUser) =>
    user.notifications_enabled ? (
      <Badge variant="profit">On</Badge>
    ) : (
      <Badge variant="secondary">Off</Badge>
    )

  const actions = (user: TelegramUser, size: 'icon-xs' | 'icon-touch') => (
    <>
      <Button
        size={size}
        variant="ghost"
        // A 36 target on a tablet around the 24 desktop button.
        className={cn(size === 'icon-xs' && 'max-xl:size-9')}
        onClick={() => {
          setMessageUser(user)
          setMessageText('')
        }}
        title="Send message"
        aria-label="Send message"
      >
        <Send />
      </Button>
      <Button
        size={size}
        variant="ghost"
        className={cn('text-loss hover:text-loss', size === 'icon-xs' && 'max-xl:size-9')}
        onClick={() => setUnlinkUser(user)}
        title="Unlink user"
        aria-label="Unlink user"
      >
        <Trash2 />
      </Button>
    </>
  )

  if (isLoading) {
    return (
      <div className="flex items-center justify-center py-16 text-text-2">
        <Spinner size={20} />
      </div>
    )
  }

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
        <h1 className="sr-only">Telegram Users</h1>
        <p className="text-sm leading-5 text-text-2">Manage users linked to the Telegram bot</p>
      </div>

      {/* Stats */}
      <div className="grid grid-cols-2 md:grid-cols-4">
        <Figure label="Total Users" value={users.length} />
        <Figure
          label="Notifications On"
          value={users.filter((u) => u.notifications_enabled).length}
        />
        <Figure label="Linked Accounts" value={users.filter((u) => u.openalgo_username).length} />
        <Figure label="Commands (30d)" value={stats.reduce((sum, s) => sum + s.count, 0)} />
      </div>

      {/* Users Table */}
      <Card className="flex-1 border-0">
        <CardHeader className="flex flex-col gap-0.5 md:flex-row md:items-baseline md:gap-2">
          <CardTitle>User List</CardTitle>
          <CardDescription className="md:text-xs md:leading-4">
            {filteredUsers.length} users total
          </CardDescription>
        </CardHeader>

        {/* Search */}
        <FilterBar className="[&_[data-slot=filter-bar-filters]]:flex-1">
          <div className="relative w-full md:w-96">
            <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-text-3" />
            <Input
              placeholder="Search by username..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="pl-8 max-md:h-11 max-md:pl-9"
            />
          </div>
        </FilterBar>

        {/* Table, from 768 */}
        <Table className="max-md:hidden md:max-lg:text-xs md:max-lg:[&_th]:whitespace-normal">
          <TableHeader>
            <TableRow>
              <TableHead className="first:pl-3 xl:first:pl-4">Telegram User</TableHead>
              <TableHead className="lg:w-50">OpenAlgo Account</TableHead>
              <TableHead className="lg:w-35">Notifications</TableHead>
              <TableHead className="lg:w-45 xl:w-55">Joined</TableHead>
              <TableHead className="lg:w-45 xl:w-55">Last Active</TableHead>
              <TableHead className="w-22 text-right last:pr-3 xl:last:pr-4">Actions</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {filteredUsers.length === 0 ? (
              <TableRow className="hover:bg-transparent">
                <TableCell colSpan={6} className="h-14 text-center text-sm text-text-2">
                  {emptyText}
                </TableCell>
              </TableRow>
            ) : (
              filteredUsers.map((user) => (
                <TableRow key={user.telegram_id}>
                  <TableCell className="py-1.5 first:pl-3 xl:first:pl-4">
                    <p className="font-mono text-sm leading-5 font-medium md:max-lg:text-xs">
                      {handle(user)}
                    </p>
                    <p className="font-mono text-xs leading-4 text-text-3">
                      ID: {user.telegram_id}
                    </p>
                  </TableCell>
                  <TableCell>{account(user)}</TableCell>
                  <TableCell>{notifications(user)}</TableCell>
                  <TableCell className="font-mono text-xs">{formatDate(user.created_at)}</TableCell>
                  <TableCell
                    className={cn('font-mono text-xs', !user.last_active && 'text-text-3')}
                  >
                    {formatDate(user.last_active)}
                  </TableCell>
                  <TableCell className="last:pr-3 xl:last:pr-4">
                    <div className="flex items-center justify-end gap-1">
                      {actions(user, 'icon-xs')}
                    </div>
                  </TableCell>
                </TableRow>
              ))
            )}
          </TableBody>
        </Table>

        {/* Rows, below 768 */}
        <ul className="md:hidden">
          {filteredUsers.length === 0 ? (
            <li className="px-3 py-8 text-center text-sm leading-5 text-text-2">{emptyText}</li>
          ) : (
            filteredUsers.map((user) => (
              <li key={user.telegram_id} className="border-b border-grid px-3 py-2">
                <div className="flex items-center gap-2">
                  <span className="truncate font-mono text-sm leading-5 font-medium">
                    {handle(user)}
                  </span>
                  {account(user)}
                  <div className="-mr-2 ml-auto flex shrink-0">{actions(user, 'icon-touch')}</div>
                </div>
                <div className="flex items-center justify-between gap-2 text-xs leading-4">
                  <span className="font-mono text-text-3">ID: {user.telegram_id}</span>
                  <span className="flex items-center gap-2 text-text-2">
                    Notifications {notifications(user)}
                  </span>
                </div>
                <div className="mt-1 flex flex-wrap gap-x-4 text-xs leading-5 text-text-2">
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
      </Card>

      {/* Send Message Dialog */}
      <Dialog open={!!messageUser} onOpenChange={() => setMessageUser(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Send Message</DialogTitle>
            <DialogDescription>
              Send a message to{' '}
              {messageUser?.telegram_username
                ? `@${messageUser.telegram_username}`
                : messageUser?.first_name}
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-4">
            <div className="space-y-2">
              <Label>Message</Label>
              <Textarea
                placeholder="Enter your message..."
                value={messageText}
                onChange={(e) => setMessageText(e.target.value)}
                rows={4}
              />
              <p className="font-mono text-xs leading-4 text-text-2">
                {messageText.length}/4096 characters
              </p>
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" className={TOUCH} onClick={() => setMessageUser(null)}>
              Cancel
            </Button>
            <Button
              className={TOUCH}
              onClick={handleSendMessage}
              disabled={isSending || !messageText.trim()}
            >
              {isSending ? 'Sending...' : 'Send Message'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* Unlink Confirmation Dialog */}
      <AlertDialog open={!!unlinkUser} onOpenChange={() => setUnlinkUser(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Unlink User?</AlertDialogTitle>
            <AlertDialogDescription>
              Are you sure you want to unlink{' '}
              {unlinkUser?.telegram_username
                ? `@${unlinkUser.telegram_username}`
                : unlinkUser?.first_name}
              ? They will need to re-register with /start to receive notifications again.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className={TOUCH}>Cancel</AlertDialogCancel>
            <AlertDialogAction
              className={cn(buttonVariants({ variant: 'destructive' }), TOUCH)}
              onClick={handleUnlink}
              disabled={isUnlinking}
            >
              {isUnlinking ? 'Unlinking...' : 'Unlink'}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}
