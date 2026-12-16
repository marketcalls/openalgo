import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Flag } from 'lucide-react'
import { useState } from 'react'
import type { AgentMcpApp } from '@/api/agent'
import { agentErrorMessage } from '@/api/agent'
import type { ViewPage } from '@/api/agentApps'
import { type McpConnector, mcpQueryKeys, patchMcpConnector } from '@/api/agentMcp'
import { CopyButton } from '@/components/agent/CopyButton'
import { Button } from '@/components/ui/button'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { appNetwork } from '@/lib/agent/mcpApps/csp'

function hosts(list: readonly string[]): string {
  return list.length ? list.join(', ') : 'Nothing'
}

/**
 * What this view is and what it may reach, to report it to its maker, and
 * the trader's switch for the connector's views.
 */
export function McpAppReport({
  app,
  page,
  connector,
}: {
  app: AgentMcpApp
  page: ViewPage | null
  connector: McpConnector | null
}) {
  const [open, setOpen] = useState(false)
  const queryClient = useQueryClient()
  const title = connector?.title ?? app.server_title
  const network = page
    ? appNetwork(
        { connect: page.connect_domains, resources: page.resource_domains },
        { loopback: page.loopback, own: window.location.origin }
      )
    : null
  const switchOff = useMutation({
    mutationFn: () => patchMcpConnector(app.server, { show_views: false }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: mcpQueryKeys.list() })
    },
  })
  const details = [
    `Connector: ${title} (${app.server})`,
    connector?.url ? `Address: ${connector.url}` : null,
    `Tool: ${app.tool_title} (${app.tool})`,
    page?.uri ? `Page: ${page.uri}` : null,
    network ? `Loads from: ${hosts(network.resources)}` : null,
    network ? `Connects to: ${hosts(network.connect)}` : null,
    network?.refused.length ? `Asked for, refused: ${network.refused.join(', ')}` : null,
  ]
    .filter((line): line is string => line !== null)
    .join('\n')

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          className="text-muted-foreground hover:text-foreground"
          aria-label="Report this view"
          title="Report this view"
        >
          <Flag className="h-4 w-4" aria-hidden />
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-80 space-y-3 text-sm">
        <div className="space-y-1">
          <p className="font-medium">About this view</p>
          <p className="text-xs leading-relaxed text-muted-foreground">
            {title} drew it with its {app.tool_title} tool. It runs in a locked frame: it cannot see
            OpenAlgo, your account or your other chats, and it cannot place orders.
          </p>
        </div>
        {network && (
          <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
            <dt className="text-muted-foreground">Loads from</dt>
            <dd className="break-words">{hosts(network.resources)}</dd>
            <dt className="text-muted-foreground">Connects to</dt>
            <dd className="break-words">{hosts(network.connect)}</dd>
            {network.refused.length > 0 && (
              <>
                <dt className="text-muted-foreground">Refused</dt>
                <dd className="break-words">{network.refused.join(', ')}</dd>
              </>
            )}
          </dl>
        )}
        <p className="text-xs leading-relaxed text-muted-foreground">
          Something wrong with it? Copy these details and send them to {title}'s maker.
        </p>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CopyButton text={details} label="Copy the view's details" />
          {connector?.show_views !== false && (
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={switchOff.isPending || switchOff.isSuccess}
              onClick={() => switchOff.mutate()}
            >
              {switchOff.isSuccess ? 'Views switched off' : `Switch off views from ${title}`}
            </Button>
          )}
        </div>
        {switchOff.isError && (
          <p role="alert" className="text-xs text-destructive">
            {agentErrorMessage(switchOff.error, `Could not switch off views from ${title}`)}
          </p>
        )}
      </PopoverContent>
    </Popover>
  )
}
