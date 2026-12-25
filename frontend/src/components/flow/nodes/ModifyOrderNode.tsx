/**
 * Modify Order Node
 * Modify an existing order's price, quantity, or trigger price
 */

import { Handle, Position } from '@xyflow/react'
import { Pencil } from 'lucide-react'
import { memo } from 'react'
import { cn } from '@/lib/utils'
import type { ModifyOrderNodeData } from '@/types/flow'

interface ModifyOrderNodeProps {
  data: ModifyOrderNodeData
  selected?: boolean
}

export const ModifyOrderNode = memo(({ data, selected }: ModifyOrderNodeProps) => {
  return (
    <div className={cn('workflow-node node-action', selected && 'selected')}>
      <Handle type="target" position={Position.Top} className="!top-0 !-translate-y-1/2" />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <Pencil className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">Modify Order</div>
            <div className="text-xs text-text-2">Edit order</div>
          </div>
        </div>
        <div className="space-y-1">
          <div className="flex items-center justify-between gap-3">
            <span className="text-xs text-text-2">Order ID</span>
            <span className="mono-data text-xs font-medium">
              {data.orderId ? `...${data.orderId.slice(-6)}` : 'Variable'}
            </span>
          </div>
          {data.newPrice && (
            <div className="flex items-center justify-between text-xs text-text-2">
              <span>New Price</span>
              <span className="mono-data">{data.newPrice}</span>
            </div>
          )}
          {data.newQuantity && (
            <div className="flex items-center justify-between text-xs text-text-2">
              <span>New Qty</span>
              <span className="mono-data">{data.newQuantity}</span>
            </div>
          )}
        </div>
      </div>
      <Handle type="source" position={Position.Bottom} className="!bottom-0 !translate-y-1/2" />
    </div>
  )
})

ModifyOrderNode.displayName = 'ModifyOrderNode'
