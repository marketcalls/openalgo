/**
 * Split Order Node
 * Split large orders into smaller chunks
 */

import { Handle, Position } from '@xyflow/react'
import { Split } from 'lucide-react'
import { memo } from 'react'
import { cn } from '@/lib/utils'
import type { SplitOrderNodeData } from '@/types/flow'

interface SplitOrderNodeProps {
  data: SplitOrderNodeData
  selected?: boolean
}

export const SplitOrderNode = memo(({ data, selected }: SplitOrderNodeProps) => {
  const actionClass = data.action === 'BUY' ? 'text-buy' : 'text-sell'

  return (
    <div className={cn('workflow-node node-action', selected && 'selected')}>
      <Handle type="target" position={Position.Top} className="!top-0 !-translate-y-1/2" />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <Split className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">Split Order</div>
            <div className="text-xs text-text-2">{data.exchange || 'NSE'}</div>
          </div>
        </div>
        <div className="space-y-1">
          <div className="flex items-center justify-between gap-3">
            <span className="text-xs text-text-2">Symbol</span>
            <span className="mono-data text-xs font-medium">{data.symbol || '--'}</span>
          </div>
          <div className="flex items-center justify-between text-xs">
            <span className={cn('font-medium', actionClass)}>{data.action || 'BUY'}</span>
            <span className="text-text-2">
              {data.quantity || 0} / {data.splitSize || 50}
            </span>
          </div>
          {data.delayMs && (
            <div className="text-center text-xs text-text-2">{data.delayMs}ms delay</div>
          )}
        </div>
      </div>
      <Handle type="source" position={Position.Bottom} className="!bottom-0 !translate-y-1/2" />
    </div>
  )
})

SplitOrderNode.displayName = 'SplitOrderNode'
