/**
 * Basket Order Node
 * Place multiple orders at once
 */

import { Handle, Position } from '@xyflow/react'
import { Package } from 'lucide-react'
import { memo } from 'react'
import { cn } from '@/lib/utils'
import type { BasketOrderNodeData } from '@/types/flow'

interface BasketOrderNodeProps {
  data: BasketOrderNodeData
  selected?: boolean
}

export const BasketOrderNode = memo(({ data, selected }: BasketOrderNodeProps) => {
  // Editor rows are CSV text; imported workflows may retain richer arrays.
  // Count either supported representation without rewriting the stored data.
  const ordersRaw = data.orders
  const orderCount =
    typeof ordersRaw === 'string'
      ? ordersRaw.split('\n').filter((line) => line.trim()).length
      : Array.isArray(ordersRaw)
        ? ordersRaw.length
        : 0

  return (
    <div className={cn('workflow-node node-action', selected && 'selected')}>
      <Handle type="target" position={Position.Top} className="!top-0 !-translate-y-1/2" />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <Package className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">Basket Order</div>
            <div className="text-xs text-text-2">Multi-order</div>
          </div>
        </div>
        <div className="space-y-1">
          <div className="flex items-center justify-between gap-3">
            <span className="text-xs text-text-2">Orders</span>
            <span className="mono-data text-xs font-medium">{orderCount}</span>
          </div>
          <div className="text-center text-xs text-text-2">
            {data.basketName || 'Batch execution'}
          </div>
        </div>
      </div>
      <Handle type="source" position={Position.Bottom} className="!bottom-0 !translate-y-1/2" />
    </div>
  )
})

BasketOrderNode.displayName = 'BasketOrderNode'
