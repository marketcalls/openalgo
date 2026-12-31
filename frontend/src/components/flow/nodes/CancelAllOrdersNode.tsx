/**
 * Cancel All Orders Node
 * Cancel all open orders
 */

import { Handle, Position } from '@xyflow/react'
import { XCircle } from 'lucide-react'
import { memo } from 'react'
import { cn } from '@/lib/utils'

interface CancelAllOrdersNodeProps {
  selected?: boolean
}

export const CancelAllOrdersNode = memo(({ selected }: CancelAllOrdersNodeProps) => {
  return (
    <div className={cn('workflow-node node-action', selected && 'selected')}>
      <Handle type="target" position={Position.Top} className="!top-0 !-translate-y-1/2" />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <XCircle className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">Cancel All</div>
            <div className="text-xs text-text-2">Orders</div>
          </div>
        </div>
        <div className="rounded-sm bg-pressed px-2 py-1 text-center">
          <span className="text-xs text-text-2">Cancels all open orders</span>
        </div>
      </div>
      <Handle type="source" position={Position.Bottom} className="!bottom-0 !translate-y-1/2" />
    </div>
  )
})

CancelAllOrdersNode.displayName = 'CancelAllOrdersNode'
