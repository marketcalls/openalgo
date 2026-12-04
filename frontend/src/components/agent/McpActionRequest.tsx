import { useQuery } from '@tanstack/react-query'
import type { ConfirmRequirement } from '@/api/agent'
import { getMcpConnectors, mcpQueryKeys } from '@/api/agentMcp'

function exactArguments(value: unknown): string {
  if (typeof value === 'string') {
    try {
      return JSON.stringify(JSON.parse(value), null, 2)
    } catch {
      return value
    }
  }
  return JSON.stringify(value ?? {}, null, 2)
}

/** One pending connector call: which connector, which tool, and the exact arguments that would leave this machine. */
export function McpActionRequest({ requirement }: { requirement: ConfirmRequirement }) {
  const args = requirement.args ?? {}
  const server = typeof args.server === 'string' ? args.server : ''
  const tool = typeof args.tool === 'string' ? args.tool : ''
  const listing = useQuery({
    queryKey: mcpQueryKeys.list(),
    queryFn: getMcpConnectors,
    enabled: server !== '',
    staleTime: 60_000,
    retry: false,
  })
  const connector = listing.data?.servers.find((row) => row.key === server)
  const name = connector?.title ?? server

  return (
    <li className="rounded-md border border-amber-500/40 bg-background/60 p-2 dark:border-amber-600/40">
      <p className="text-xs font-medium text-foreground">
        Send a request to {name || 'a connector'}
      </p>
      <dl className="mt-1 grid grid-cols-[auto_1fr] gap-x-2 gap-y-0.5 text-xs">
        <dt className="text-muted-foreground">Connector</dt>
        <dd className="break-all">
          {name || 'not named'}
          {connector && connector.title !== server ? (
            <span className="font-mono text-muted-foreground"> ({server})</span>
          ) : null}
        </dd>
        <dt className="text-muted-foreground">Tool</dt>
        <dd className="font-mono break-all">{tool || 'not named'}</dd>
      </dl>
      <p className="mt-2 text-[11px] text-muted-foreground">
        The exact arguments that will be sent to {name || 'the connector'}:
      </p>
      <pre className="mt-1 max-h-40 overflow-auto font-mono text-[11px] leading-relaxed whitespace-pre-wrap break-words text-muted-foreground">
        {exactArguments(args.arguments)}
      </pre>
    </li>
  )
}
