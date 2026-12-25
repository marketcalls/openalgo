import { Link } from 'react-router'
import type { McpConnector } from '@/api/agentMcp'
import { cn } from '@/lib/utils'
import { ConnectorLogo } from './ConnectorLogo'
import { type ConnectorBadge, type ConnectorEntry, entryBadge } from './mcpConnectors'

const TONE: Record<ConnectorBadge['tone'], string> = {
  ready: 'bg-profit-soft text-profit',
  attention: 'bg-warning-soft text-warning',
  muted: 'bg-raised text-text-2',
}

export function ConnectorBadgeView({ badge }: { badge: ConnectorBadge }) {
  return (
    <span className={cn('shrink-0 rounded px-1.5 py-0.5 text-xs font-medium', TONE[badge.tone])}>
      {badge.text}
    </span>
  )
}

export function ReviewedBadge() {
  return (
    <span className="shrink-0 rounded border border-border px-1.5 py-0.5 text-xs text-muted-foreground">
      Reviewed by OpenAlgo
    </span>
  )
}

/** One connector on the connectors page; the whole card opens its page. */
export function McpConnectorCard({ entry }: { entry: ConnectorEntry }) {
  const first = entry.servers[0] as McpConnector
  return (
    <li>
      <Link
        to={entry.path}
        className="flex h-full items-start gap-3 rounded-md border border-line px-4 py-3 transition-colors hover:bg-raised focus-visible:outline-2 focus-visible:outline-ring motion-reduce:transition-none"
      >
        <ConnectorLogo connector={first} />
        <span className="flex min-w-0 flex-1 flex-col gap-1">
          <span className="flex items-start gap-2">
            <span className="min-w-0 flex-1 text-sm font-medium break-words">{entry.title}</span>
            <ConnectorBadgeView badge={entryBadge(entry)} />
          </span>
          <span className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
            <span className="break-all">{entry.subline}</span>
            {entry.reviewed ? <ReviewedBadge /> : null}
          </span>
          {entry.summary ? (
            <span className="line-clamp-2 text-xs text-muted-foreground">{entry.summary}</span>
          ) : null}
        </span>
      </Link>
    </li>
  )
}
