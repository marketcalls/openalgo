/**
 * Strategy P&L Node
 * Realized / unrealized / total P&L for one strategy, so a workflow can exit
 * on its own performance rather than the whole account's
 */

import { Handle, Position } from '@xyflow/react'
import { Wallet } from 'lucide-react'
import { memo } from 'react'
import { cn } from '@/lib/utils'
import type { StrategyPnlNodeData } from '@/types/flow'

interface StrategyPnlNodeProps {
  data: StrategyPnlNodeData
  selected?: boolean
}

export const StrategyPnlNode = memo(({ data, selected }: StrategyPnlNodeProps) => {
  return (
    <div className={cn('workflow-node', selected && 'selected')}>
      <Handle type="target" position={Position.Top} className="!top-0 !-translate-y-1/2" />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <Wallet className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">Strategy P&amp;L</div>
            <div className="text-xs text-text-2">realized + unrealized</div>
          </div>
        </div>
        <div>
          <div className="flex items-center justify-between">
            <span className="text-xs text-text-2">Strategy</span>
            <span className="mono-data truncate text-xs font-medium" style={{ maxWidth: 76 }}>
              {data.strategy || 'this workflow'}
            </span>
          </div>
        </div>
        {data.outputVariable && (
          <div className="mt-1 text-center text-xs text-text-2">{data.outputVariable}</div>
        )}
      </div>
      <Handle type="source" position={Position.Bottom} className="!bottom-0 !translate-y-1/2" />
    </div>
  )
})

StrategyPnlNode.displayName = 'StrategyPnlNode'
