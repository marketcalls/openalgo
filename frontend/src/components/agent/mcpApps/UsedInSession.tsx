import { useQuery } from '@tanstack/react-query'
import { Blocks, BookOpen, Globe, ListChecks } from 'lucide-react'
import { useMemo } from 'react'
import type { ToolCall } from '@/api/agent'
import { getMcpConnectors, mcpQueryKeys } from '@/api/agentMcp'
import { Button } from '@/components/ui/button'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { usedAnything, usedInChat } from '@/lib/agent/mcpApps/app'
import { cn } from '@/lib/utils'

function Row({ icon: Icon, kind, names }: { icon: typeof Blocks; kind: string; names: string }) {
  return (
    <li className="flex min-h-8 items-center gap-2 text-sm">
      <Icon className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />
      <span className="text-muted-foreground">{kind}</span>
      <span className="ml-auto min-w-0 truncate pl-3 text-right" title={names}>
        {names}
      </span>
    </li>
  )
}

/**
 * The header button whose popover lists what this chat used, by kind, read
 * from the chat's own steps. Nothing shows until the chat used something.
 */
export function UsedInSession({
  turns,
  className,
}: {
  /** Each turn's tool calls, in order. */
  turns: ReadonlyArray<readonly ToolCall[]>
  className?: string
}) {
  const used = useMemo(() => usedInChat(turns), [turns])
  const any = usedAnything(used)
  const connectors = useQuery({
    queryKey: mcpQueryKeys.list(),
    queryFn: getMcpConnectors,
    enabled: used.connectors.length > 0,
  })
  if (!any) return null
  const titles = new Map(connectors.data?.servers.map((item) => [item.key, item.title]) ?? [])
  const connectorNames = used.connectors
    .map((item) => titles.get(item.key) ?? item.title ?? item.key)
    .join(', ')

  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          className={cn('shrink-0 text-muted-foreground hover:text-foreground', className)}
          aria-label="Used in this session"
          title="Used in this session"
        >
          <ListChecks className="h-4 w-4" aria-hidden />
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-72">
        <p className="mb-1 text-sm font-medium">Used in this session</p>
        <ul>
          {used.connectors.length > 0 && (
            <Row icon={Blocks} kind="Connectors" names={connectorNames} />
          )}
          {used.skills.length > 0 && (
            <Row icon={BookOpen} kind="Skills" names={used.skills.join(', ')} />
          )}
          {used.web && <Row icon={Globe} kind="Web" names="Search" />}
        </ul>
      </PopoverContent>
    </Popover>
  )
}
