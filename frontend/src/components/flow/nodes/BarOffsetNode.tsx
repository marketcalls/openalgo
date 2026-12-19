/**
 * Bar Offset Node
 * OHLCV of the Nth closed bar back at any interval - covers "N bars/hours/
 * days back" style lookback without a separate node per time unit
 */

import { Handle, Position } from '@xyflow/react'
import { History } from 'lucide-react'
import { memo } from 'react'
import { cn } from '@/lib/utils'
import type { BarOffsetNodeData } from '@/types/flow'

interface BarOffsetNodeProps {
  data: BarOffsetNodeData
  selected?: boolean
}

export const BarOffsetNode = memo(({ data, selected }: BarOffsetNodeProps) => {
  return (
    <div className={cn('workflow-node', selected && 'selected')}>
      <Handle type="target" position={Position.Top} className="!top-0 !-translate-y-1/2" />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <History className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">Bar Offset</div>
            <div className="text-xs text-text-2">{data.interval || 'D'}</div>
          </div>
        </div>
        <div className="space-y-1">
          <div className="flex items-center justify-between gap-3">
            <span className="text-xs text-text-2">Symbol</span>
            <span className="mono-data text-xs font-medium">{data.symbol || '--'}</span>
          </div>
          <div className="flex items-center justify-between gap-3">
            <span className="text-xs text-text-2">Bars back</span>
            <span className="mono-data text-xs font-medium">{data.offsetBars ?? 0}</span>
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

BarOffsetNode.displayName = 'BarOffsetNode'
