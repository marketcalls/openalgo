/**
 * Calendar Node
 * Trading-day facts for a date: has a new day, week, month, quarter or year
 * started, and the surrounding trading days. Answered from the exchange
 * calendar, so it needs no state between runs.
 */

import { Handle, Position } from '@xyflow/react'
import { CalendarRange } from 'lucide-react'
import { memo } from 'react'
import { cn } from '@/lib/utils'
import type { CalendarNodeData } from '@/types/flow'

interface CalendarNodeProps {
  data: CalendarNodeData
  selected?: boolean
}

export const CalendarNode = memo(({ data, selected }: CalendarNodeProps) => {
  return (
    <div className={cn('workflow-node', selected && 'selected')}>
      <Handle type="target" position={Position.Top} className="!top-0 !-translate-y-1/2" />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <CalendarRange className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">Calendar</div>
            <div className="text-xs text-text-2">new day / week / month</div>
          </div>
        </div>
        <div>
          <div className="flex items-center justify-between">
            <span className="text-xs text-text-2">Date</span>
            <span className="mono-data text-xs font-medium">{data.date || 'today'}</span>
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

CalendarNode.displayName = 'CalendarNode'
