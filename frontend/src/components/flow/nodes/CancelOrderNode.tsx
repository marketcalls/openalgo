/**
 * Cancel Order Node
 * Cancel a specific order by ID
 */

import { Handle, Position } from '@xyflow/react'
import { XCircle } from 'lucide-react'
import { memo } from 'react'
import { cn } from '@/lib/utils'
import type { CancelOrderNodeData } from '@/types/flow'

interface CancelOrderNodeProps {
  data: CancelOrderNodeData
  selected?: boolean
}

export const CancelOrderNode = memo(({ data, selected }: CancelOrderNodeProps) => {
  return (
    <div className={cn('workflow-node node-action', selected && 'selected')}>
      <Handle type="target" position={Position.Top} className="!top-0 !-translate-y-1/2" />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <XCircle className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">Cancel Order</div>
            <div className="text-xs text-text-2">By Order ID</div>
          </div>
        </div>
        <div>
          <div className="flex items-center justify-between">
            <span className="text-xs text-text-2">Order ID</span>
            <span className="mono-data text-xs font-medium">
              {data.orderId ? `...${data.orderId.slice(-6)}` : 'Variable'}
            </span>
          </div>
        </div>
      </div>
      <Handle type="source" position={Position.Bottom} className="!bottom-0 !translate-y-1/2" />
    </div>
  )
})

CancelOrderNode.displayName = 'CancelOrderNode'
