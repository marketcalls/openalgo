/**
 * Wait Until Node
 * Pauses workflow execution until a specific time is reached
 */

import { Handle, Position } from '@xyflow/react'
import { Hourglass } from 'lucide-react'
import { memo } from 'react'
import { cn } from '@/lib/utils'
import type { WaitUntilNodeData } from '@/types/flow'

interface WaitUntilNodeProps {
  data: WaitUntilNodeData
  selected?: boolean
}

export const WaitUntilNode = memo(({ data, selected }: WaitUntilNodeProps) => {
  return (
    <div className={cn('workflow-node node-utility', selected && 'selected')}>
      <Handle type="target" position={Position.Top} className="!top-0 !-translate-y-1/2" />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <Hourglass className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">Wait Until</div>
            <div className="text-xs text-text-2">Pause execution</div>
          </div>
        </div>
        <div className="space-y-1">
          <div className="flex items-center justify-between gap-3">
            <span className="text-xs text-text-2">Time</span>
            <span className="mono-data text-xs font-medium text-foreground">
              {data.targetTime || '09:30'}
            </span>
          </div>
          {data.label && (
            <div className="text-center text-xs text-text-2 truncate">{data.label}</div>
          )}
        </div>
      </div>
      <Handle type="source" position={Position.Bottom} className="!bottom-0 !translate-y-1/2" />
    </div>
  )
})

WaitUntilNode.displayName = 'WaitUntilNode'
