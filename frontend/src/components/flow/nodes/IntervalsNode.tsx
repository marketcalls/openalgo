/**
 * Intervals Node
 * Get available intervals for historical data
 */

import { Handle, Position } from '@xyflow/react'
import { Clock } from 'lucide-react'
import { memo } from 'react'
import { cn } from '@/lib/utils'
import type { IntervalsNodeData } from '@/types/flow'

interface IntervalsNodeProps {
  data: IntervalsNodeData
  selected?: boolean
}

export const IntervalsNode = memo(({ data, selected }: IntervalsNodeProps) => {
  return (
    <div className={cn('workflow-node', selected && 'selected')}>
      <Handle type="target" position={Position.Top} className="!top-0 !-translate-y-1/2" />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <Clock className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">Intervals</div>
            <div className="text-xs text-text-2">Time frames</div>
          </div>
        </div>
        <div className="text-center">
          <span className="text-xs text-text-2">Fetch available intervals</span>
        </div>
        {data.outputVariable && (
          <div className="mt-1 text-center text-xs text-text-2">{data.outputVariable}</div>
        )}
      </div>
      <Handle type="source" position={Position.Bottom} className="!bottom-0 !translate-y-1/2" />
    </div>
  )
})

IntervalsNode.displayName = 'IntervalsNode'
