/**
 * Expiry Node
 * Get expiry dates for a symbol
 */

import { Handle, Position } from '@xyflow/react'
import { Calendar } from 'lucide-react'
import { memo } from 'react'
import { cn } from '@/lib/utils'
import type { ExpiryNodeData } from '@/types/flow'

interface ExpiryNodeProps {
  data: ExpiryNodeData
  selected?: boolean
}

export const ExpiryNode = memo(({ data, selected }: ExpiryNodeProps) => {
  return (
    <div className={cn('workflow-node', selected && 'selected')}>
      <Handle type="target" position={Position.Top} className="!top-0 !-translate-y-1/2" />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <Calendar className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">Expiry</div>
            <div className="text-xs text-text-2">{data.exchange || 'NFO'}</div>
          </div>
        </div>
        <div className="space-y-1">
          <div className="flex items-center justify-between gap-3">
            <span className="text-xs text-text-2">Symbol</span>
            <span className="mono-data text-xs font-medium">{data.symbol || 'NIFTY'}</span>
          </div>
          <div className="flex items-center justify-between gap-3">
            <span className="text-xs text-text-2">Type</span>
            <span className="mono-data text-xs font-medium uppercase">
              {data.instrumenttype || 'options'}
            </span>
          </div>
          {data.outputVariable && (
            <div className="text-center text-xs text-text-2">{data.outputVariable}</div>
          )}
        </div>
      </div>
      <Handle type="source" position={Position.Bottom} className="!bottom-0 !translate-y-1/2" />
    </div>
  )
})

ExpiryNode.displayName = 'ExpiryNode'
