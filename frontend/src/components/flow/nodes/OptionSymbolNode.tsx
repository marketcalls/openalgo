/**
 * OptionSymbol Node
 * Resolve option symbol from underlying, expiry, offset, option type
 */

import { Handle, Position } from '@xyflow/react'
import { Target } from 'lucide-react'
import { memo } from 'react'
import { cn } from '@/lib/utils'
import type { OptionSymbolNodeData } from '@/types/flow'

interface OptionSymbolNodeProps {
  data: OptionSymbolNodeData
  selected?: boolean
}

export const OptionSymbolNode = memo(({ data, selected }: OptionSymbolNodeProps) => {
  return (
    <div className={cn('workflow-node', selected && 'selected')}>
      <Handle type="target" position={Position.Top} className="!top-0 !-translate-y-1/2" />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <Target className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">Option Symbol</div>
            <div className="text-xs text-text-2">
              {data.optionType || 'CE'} {data.offset || 'ATM'}
            </div>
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
        </div>
        {data.outputVariable && (
          <div className="mt-1 text-center text-xs text-text-2">{data.outputVariable}</div>
        )}
      </div>
      <Handle type="source" position={Position.Bottom} className="!bottom-0 !translate-y-1/2" />
    </div>
  )
})

OptionSymbolNode.displayName = 'OptionSymbolNode'
