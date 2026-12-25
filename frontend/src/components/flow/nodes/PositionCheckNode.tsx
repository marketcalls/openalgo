/**
 * Position Check Node
 * Check position status before action
 */

import { Handle, Position } from '@xyflow/react'
import { Briefcase } from 'lucide-react'
import { memo } from 'react'
import { cn } from '@/lib/utils'
import type { PositionCheckNodeData } from '@/types/flow'

interface PositionCheckNodeProps {
  data: PositionCheckNodeData
  selected?: boolean
}

const conditionLabels: Record<string, string> = {
  exists: 'Has Position',
  not_exists: 'No Position',
  quantity_above: 'Qty Above',
  quantity_below: 'Qty Below',
  pnl_above: 'P&L Above',
  pnl_below: 'P&L Below',
}

export const PositionCheckNode = memo(({ data, selected }: PositionCheckNodeProps) => {
  return (
    <div className={cn('workflow-node node-condition', selected && 'selected')}>
      <Handle type="target" position={Position.Top} className="!top-0 !-translate-y-1/2" />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <Briefcase className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">Position</div>
            <div className="text-xs text-text-2">Check</div>
          </div>
        </div>
        <div className="space-y-1">
          <div className="flex items-center justify-between gap-3">
            <span className="text-xs text-text-2">Symbol</span>
            <span className="mono-data text-xs font-medium">{data.symbol || '--'}</span>
          </div>
          <div className="flex items-center justify-between gap-3">
            <span className="text-xs text-text-2">Check</span>
            <span className="text-xs font-medium">
              {conditionLabels[data.condition] || data.condition}
            </span>
          </div>
          {(data.condition?.includes('above') || data.condition?.includes('below')) && (
            <div className="flex items-center justify-between text-xs text-text-2">
              <span>Threshold:</span>
              <span className="mono-data">{data.threshold ?? 0}</span>
            </div>
          )}
        </div>
        {/* Handle labels */}
        <div className="mt-2 flex justify-between px-1 text-xs">
          <span className="text-text-2">True</span>
          <span className="text-text-2">False</span>
        </div>
      </div>
      {/* True output (left) */}
      <Handle
        type="source"
        position={Position.Bottom}
        id="true"
        className="!bottom-0 !translate-y-1/2"
        style={{ left: '25%' }}
      />
      {/* False output (right) */}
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

PositionCheckNode.displayName = 'PositionCheckNode'
