/**
 * OptionChain Node
 * Fetch option chain data
 */

import { Handle, Position } from '@xyflow/react'
import { Grid3X3 } from 'lucide-react'
import { memo } from 'react'
import { cn } from '@/lib/utils'
import type { OptionChainNodeData } from '@/types/flow'

interface OptionChainNodeProps {
  data: OptionChainNodeData
  selected?: boolean
}

export const OptionChainNode = memo(({ data, selected }: OptionChainNodeProps) => {
  return (
    <div className={cn('workflow-node', selected && 'selected')}>
      <Handle type="target" position={Position.Top} className="!top-0 !-translate-y-1/2" />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <Grid3X3 className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">Option Chain</div>
            <div className="text-xs text-text-2">{data.exchange || 'NSE_INDEX'}</div>
          </div>
        </div>
        <div className="space-y-0.5">
          <div className="flex items-center justify-between">
            <span className="text-xs text-text-2">Underlying</span>
            <span className="mono-data text-xs font-medium">{data.underlying || '--'}</span>
          </div>
          <div className="flex items-center justify-between">
            <span className="text-xs text-text-2">Expiry</span>
            <span className="mono-data text-xs font-medium">{data.expiryDate || '--'}</span>
          </div>
          {data.strikeCount && (
            <div className="flex items-center justify-between">
              <span className="text-xs text-text-2">Strikes</span>
              <span className="mono-data text-xs font-medium">{data.strikeCount}</span>
            </div>
          )}
        </div>
        {data.outputVariable && (
          <div className="mt-1 text-center text-xs text-text-2">{data.outputVariable}</div>
        )}
      </div>
      <Handle type="source" position={Position.Bottom} className="!bottom-0 !translate-y-1/2" />
    </div>
  )
})

OptionChainNode.displayName = 'OptionChainNode'
