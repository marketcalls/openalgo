// Partly ported from OpenMausBot (src/components/McpAppsSwitch.tsx), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: OpenAlgo's connector API and settings components.

import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Loader2 } from 'lucide-react'
import { useId } from 'react'
import { type McpConnector, mcpErrorMessage, mcpQueryKeys, patchMcpConnector } from '@/api/agentMcp'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'

/**
 * "Show its views in chat": shown for a connector whose tools ship their own
 * view, and for one whose views the trader switched off, so it can go back on.
 */
export function McpViewsSwitch({ connector }: { connector: McpConnector }) {
  const queryClient = useQueryClient()
  const switchId = useId()
  const save = useMutation({
    mutationFn: (on: boolean) => patchMcpConnector(connector.key, { show_views: on }),
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: mcpQueryKeys.list() })
    },
  })
  if (connector.show_views && !connector.has_views) return null
  const on = save.isPending ? save.variables === true : connector.show_views
  return (
    <div className="flex items-center gap-3 px-4 py-3" data-mcp-views={connector.key}>
      <div className="min-w-0 flex-1 space-y-0.5">
        <Label htmlFor={switchId} className="text-sm">
          Show its views in chat
        </Label>
        <p
          role={save.isError ? 'alert' : undefined}
          className={save.isError ? 'text-xs text-destructive' : 'text-xs text-muted-foreground'}
        >
          {save.isError
            ? mcpErrorMessage(save.error, `OpenAlgo could not change ${connector.title}'s views.`)
            : 'When one of its tools has its own view, the view shows in the chat in place of the step.'}
        </p>
      </div>
      {save.isPending && (
        <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" aria-hidden />
      )}
      <Switch
        id={switchId}
        checked={on}
        disabled={save.isPending}
        onCheckedChange={(next) => save.mutate(next)}
        aria-label={`Show views from ${connector.title} in chat`}
      />
    </div>
  )
}
