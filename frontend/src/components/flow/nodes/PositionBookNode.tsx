/**
 * PositionBook Node
 * Fetch all open positions
 */

import { Handle, Position } from '@xyflow/react'
import { Briefcase } from 'lucide-react'
import { memo } from 'react'
import { cn } from '@/lib/utils'
import type { PositionBookNodeData } from '@/types/flow'

interface PositionBookNodeProps {
  data: PositionBookNodeData
  selected?: boolean
}

export const PositionBookNode = memo(({ data, selected }: PositionBookNodeProps) => {
  return (
    <div className={cn('workflow-node', selected && 'selected')}>
      <Handle type="target" position={Position.Top} className="!top-0 !-translate-y-1/2" />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <Briefcase className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">Position Book</div>
            <div className="text-xs text-text-2">All positions</div>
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

PositionBookNode.displayName = 'PositionBookNode'
