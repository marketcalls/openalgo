/**
 * TradeBook Node
 * Fetch trade book with executed trades
 */

import { Handle, Position } from '@xyflow/react'
import { Receipt } from 'lucide-react'
import { memo } from 'react'
import { cn } from '@/lib/utils'
import type { TradeBookNodeData } from '@/types/flow'

interface TradeBookNodeProps {
  data: TradeBookNodeData
  selected?: boolean
}

export const TradeBookNode = memo(({ data, selected }: TradeBookNodeProps) => {
  return (
    <div className={cn('workflow-node', selected && 'selected')}>
      <Handle type="target" position={Position.Top} className="!top-0 !-translate-y-1/2" />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <Receipt className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">Trade Book</div>
            <div className="text-xs text-text-2">Executed trades</div>
          </div>
        </div>
        {data.outputVariable && (
          <div className="text-center">
            <span className="text-xs text-text-2">{data.outputVariable}</span>
          </div>
        )}
      </div>
      <Handle type="source" position={Position.Bottom} className="!bottom-0 !translate-y-1/2" />
    </div>
  )
})

TradeBookNode.displayName = 'TradeBookNode'
