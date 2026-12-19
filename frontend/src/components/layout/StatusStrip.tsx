import { useQuery } from '@tanstack/react-query'
import { getUpdateStatus, UPDATE_STATUS_KEY } from '@/api/updateCheck'
import { cn } from '@/lib/utils'
import { useAuthStore } from '@/stores/authStore'
import { useSessionStore } from '@/stores/sessionStore'

const LINK = 'rounded-sm outline-ring hover:text-foreground focus-visible:outline-2'

const COMMUNITY = [
  { href: 'https://github.com/marketcalls/openalgo', label: 'GitHub' },
  { href: 'https://openalgo.in/discord', label: 'Discord' },
  { href: 'https://x.com/openalgoHQ', label: 'X' },
  { href: 'https://www.youtube.com/@openalgo', label: 'YouTube' },
]

function Rule({ className }: { className?: string }) {
  return <span aria-hidden="true" className={cn('h-3 w-px shrink-0 bg-line', className)} />
}

/**
 * The 28px strip under the page, in place of the footer on signed-in pages.
 * It shows only what the app already holds: the broker and session count from
 * their stores, and the version the update badge's status reply carried.
 * There is no connection entry, because nothing in the app keeps the socket's
 * state where a component can read it.
 */
export function StatusStrip({ className }: { className?: string }) {
  const broker = useAuthStore((state) => state.user?.broker)
  const sessions = useSessionStore((state) => state.activeSessionCount)
  // Disabled, so this reads the update badge's cached reply and never asks the
  // server itself; the version is simply absent until that reply exists.
  const { data: status } = useQuery({
    queryKey: UPDATE_STATUS_KEY,
    queryFn: getUpdateStatus,
    enabled: false,
  })
  const version = status?.current_version

  return (
    <footer
      className={cn(
        'flex h-7 shrink-0 items-center gap-3 overflow-hidden border-t border-line bg-canvas px-3 font-mono text-xs leading-4 whitespace-nowrap text-text-3',
        '[--tw-border-style:var(--rule-style)]',
        className
      )}
    >
      {broker && <span>{broker}</span>}
      {broker && sessions > 0 && <Rule />}
      {sessions > 0 && (
        <span>
          {sessions} {sessions === 1 ? 'session' : 'sessions'}
        </span>
      )}

      <span className="min-w-0 flex-1" />

      <span className="hidden xl:inline">Open Source Algo Platform for Everyone</span>
      <Rule className="hidden xl:block" />
      <a href="https://www.openalgo.in" target="_blank" rel="noopener noreferrer" className={LINK}>
        www.openalgo.in
      </a>
      {COMMUNITY.map((link) => (
        <a
          key={link.href}
          href={link.href}
          target="_blank"
          rel="noopener noreferrer"
          className={LINK}
        >
          {link.label}
        </a>
      ))}
      {version && (
        <>
          <Rule />
          <span>v{version}</span>
        </>
      )}
      <Rule className="hidden xl:block" />
      <span className="hidden xl:inline">Copyright 2026</span>
    </footer>
  )
}
