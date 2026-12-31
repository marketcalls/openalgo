/**
 * Discord Alert Node
 * Post a message to the webhook saved on the /discord page
 */

import { Handle, Position } from '@xyflow/react'
import { MessagesSquare } from 'lucide-react'
import { memo } from 'react'
import { cn } from '@/lib/utils'
import type { DiscordAlertNodeData } from '@/types/flow'

interface DiscordAlertNodeProps {
  data: DiscordAlertNodeData
  selected?: boolean
}

export const DiscordAlertNode = memo(({ data, selected }: DiscordAlertNodeProps) => {
  const truncatedMessage = data.message
    ? data.message.length > 25
      ? `${data.message.substring(0, 25)}...`
      : data.message
    : 'No message'

  return (
    <div className={cn('workflow-node', selected && 'selected')}>
      <Handle type="target" position={Position.Top} className="!top-0 !-translate-y-1/2" />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <MessagesSquare className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">Discord</div>
            <div className="text-xs text-text-2">Saved webhook</div>
          </div>
        </div>
        <div>
          <span className="text-xs text-text-2 line-clamp-2">{truncatedMessage}</span>
        </div>
      </div>
      <Handle type="source" position={Position.Bottom} className="!bottom-0 !translate-y-1/2" />
    </div>
  )
})

DiscordAlertNode.displayName = 'DiscordAlertNode'
