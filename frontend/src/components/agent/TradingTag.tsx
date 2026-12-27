import type { Conversation } from '@/api/agent'
import { Badge } from '@/components/ui/badge'
import { cn } from '@/lib/utils'

/** Marks a chat opened in the panel beside the chart on `/trading`; nothing for any other. */
export function TradingTag({
  conversation,
  className,
}: {
  conversation: Pick<Conversation, 'opened_on'>
  className?: string
}) {
  if (conversation.opened_on !== 'trading') return null
  return (
    <Badge
      variant="outline"
      title="Opened beside the chart on the trading page"
      className={cn(
        'px-1 py-px text-[11px] leading-none font-normal text-muted-foreground',
        className
      )}
    >
      Trading
    </Badge>
  )
}
