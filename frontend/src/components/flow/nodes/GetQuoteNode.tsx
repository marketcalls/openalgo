/**
 * Get Quote Node
 * Fetch real-time quote for a symbol
 */

import { Handle, Position } from '@xyflow/react'
import { BarChart3 } from 'lucide-react'
import { memo } from 'react'
import { cn } from '@/lib/utils'
import type { GetQuoteNodeData } from '@/types/flow'

interface GetQuoteNodeProps {
  data: GetQuoteNodeData
  selected?: boolean
}

export const GetQuoteNode = memo(({ data, selected }: GetQuoteNodeProps) => {
  return (
    <div className={cn('workflow-node', selected && 'selected')}>
      <Handle type="target" position={Position.Top} className="!top-0 !-translate-y-1/2" />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <BarChart3 className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">Get Quote</div>
            <div className="text-xs text-text-2">{data.exchange || 'NSE'}</div>
          </div>
        </div>
        <div>
          <div className="flex items-center justify-between">
            <span className="text-xs text-text-2">Symbol</span>
            <span className="mono-data text-xs font-medium">{data.symbol || '--'}</span>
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

GetQuoteNode.displayName = 'GetQuoteNode'
