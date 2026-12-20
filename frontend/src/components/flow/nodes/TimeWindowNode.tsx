/**
 * Time Window Node
 * Check if current time is within specified range
 */

import { Handle, Position } from '@xyflow/react'
import { Clock } from 'lucide-react'
import { memo } from 'react'
import { cn } from '@/lib/utils'
import type { TimeWindowNodeData } from '@/types/flow'

interface TimeWindowNodeProps {
  data: TimeWindowNodeData
  selected?: boolean
}

export const TimeWindowNode = memo(({ data, selected }: TimeWindowNodeProps) => {
  return (
    <div className={cn('workflow-node node-condition', selected && 'selected')}>
      <Handle type="target" position={Position.Top} className="!top-0 !-translate-y-1/2" />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <Clock className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">Time</div>
            <div className="text-xs text-text-2">Window</div>
          </div>
        </div>
        <div className="space-y-1">
          <div className="flex items-center justify-between gap-3">
            <span className="text-xs text-text-2">Start</span>
            <span className="mono-data text-xs font-medium">{data.startTime || '09:15'}</span>
          </div>
          <div className="flex items-center justify-between gap-3">
            <span className="text-xs text-text-2">End</span>
            <span className="mono-data text-xs font-medium">{data.endTime || '15:30'}</span>
          </div>
          {data.invertCondition && (
            <div className="text-center text-xs text-text-2">Outside window</div>
          )}
        </div>
        {/* Handle labels */}
        <div className="mt-2 flex justify-between px-1 text-xs">
          <span className="text-text-2">True</span>
          <span className="text-text-2">False</span>
        </div>
      </div>
      {/* True output (left) - Within time window */}
      <Handle
        type="source"
        position={Position.Bottom}
        id="true"
        className="!bottom-0 !translate-y-1/2"
        style={{ left: '25%' }}
      />
      {/* False output (right) - Outside time window */}
      <Handle
        type="source"
        position={Position.Bottom}
        id="false"
        className="!bottom-0 !translate-y-1/2 !bg-surface !border-edge"
        style={{ left: '75%' }}
      />
    </div>
  )
})

TimeWindowNode.displayName = 'TimeWindowNode'
