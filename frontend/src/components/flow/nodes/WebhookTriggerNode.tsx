/**
 * Webhook Trigger Node
 * Triggers workflow from external HTTP requests.
 *
 * The node carries no instrument of its own. Everything the workflow acts on
 * arrives in the request and is read downstream as `{{webhook.<field>}}`, so a
 * symbol configured here would be a second source of truth that nothing reads.
 */

import { Handle, Position } from '@xyflow/react'
import { Webhook } from 'lucide-react'
import { memo } from 'react'
import { cn } from '@/lib/utils'

interface WebhookTriggerNodeProps {
  data: {
    label?: string
  }
  selected?: boolean
}

export const WebhookTriggerNode = memo(({ data, selected }: WebhookTriggerNodeProps) => {
  return (
    <div className={cn('workflow-node node-trigger', selected && 'selected')}>
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <Webhook className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">Webhook</div>
            <div className="text-xs text-text-2">External Trigger</div>
          </div>
        </div>
        {data.label && (
          <div className="text-center">
            <span className="text-xs text-text-2">{data.label}</span>
          </div>
        )}
      </div>
      <Handle type="source" position={Position.Bottom} className="!bottom-0 !translate-y-1/2" />
    </div>
  )
})

WebhookTriggerNode.displayName = 'WebhookTriggerNode'
