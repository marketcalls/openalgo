/**
 * NOT Gate Node
 * Inverts a condition - Yes becomes No, No becomes Yes
 */

import { Handle, Position } from '@xyflow/react'
import { memo } from 'react'
import { cn } from '@/lib/utils'

interface NotGateNodeProps {
  data: {
    label?: string
  }
  selected?: boolean
}

export const NotGateNode = memo(({ selected }: NotGateNodeProps) => {
  return (
    <div className={cn('workflow-node node-condition', selected && 'selected')}>
      {/* Single input handle */}
      <Handle
        type="target"
        position={Position.Top}
        id="input"
        className="!top-0 !-translate-y-1/2"
      />
      <div className="p-3">
        <div className="mb-1.5 flex items-center justify-center gap-1.5">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <span className="text-xs font-bold text-node-condition">NOT</span>
          </div>
        </div>
        <div className="rounded-sm bg-pressed px-2 py-1 text-center">
          <div className="text-xs text-text-2">Inverts condition</div>
        </div>
        {/* Handle labels */}
        <div className="mt-2 flex justify-between px-1 text-xs">
          <span className="text-text-2">Yes</span>
          <span className="text-text-2">No</span>
        </div>
      </div>
      {/* Yes output (left) */}
      <Handle
        type="source"
        position={Position.Bottom}
        id="yes"
        className="!bottom-0 !translate-y-1/2"
        style={{ left: '25%' }}
      />
      {/* No output (right) */}
      <Handle
        type="source"
        position={Position.Bottom}
        id="no"
        className="!bottom-0 !translate-y-1/2 !bg-surface !border-edge"
        style={{ left: '75%' }}
      />
    </div>
  )
})

NotGateNode.displayName = 'NotGateNode'
