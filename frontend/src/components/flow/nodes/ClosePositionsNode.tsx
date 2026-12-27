/**
 * Close Positions Node
 * Square off all open positions
 */

import { Handle, Position } from '@xyflow/react'
import { Square } from 'lucide-react'
import { memo } from 'react'
import { cn } from '@/lib/utils'
import type { ClosePositionsNodeData } from '@/types/flow'

interface ClosePositionsNodeProps {
  data: ClosePositionsNodeData
  selected?: boolean
}

export const ClosePositionsNode = memo(({ data, selected }: ClosePositionsNodeProps) => {
  // Keyed on symbol, because that is what makes the executor scope the close.
  // exchange ships pre-filled (NSE), so keying on it made this always true and
  // every node advertised a scoped square-off it did not perform.
  const hasFilter = Boolean(data.symbol)

  return (
    <div className={cn('workflow-node node-action', selected && 'selected')}>
      <Handle type="target" position={Position.Top} className="!top-0 !-translate-y-1/2" />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <Square className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">{hasFilter ? 'Close' : 'Close All'}</div>
            <div className="text-xs text-text-2">Positions</div>
          </div>
        </div>
        {hasFilter ? (
          <div className="space-y-1">
            <div className="flex items-center justify-between gap-3">
              <span className="text-xs text-text-2">Symbol</span>
              <span className="text-xs font-medium">{data.symbol}</span>
            </div>
            {data.exchange && (
              <div className="flex items-center justify-between gap-3">
                <span className="text-xs text-text-2">Exchange</span>
                <span className="text-xs font-medium">{data.exchange}</span>
              </div>
            )}
            {data.product && (
              <div className="flex items-center justify-between gap-3">
                <span className="text-xs text-text-2">Product</span>
                <span className="text-xs font-medium">{data.product}</span>
              </div>
            )}
          </div>
        ) : (
          <div className="rounded-sm bg-pressed px-2 py-1 text-center">
            <span className="text-xs text-text-2">Squares off all positions</span>
          </div>
        )}
      </div>
      <Handle type="source" position={Position.Bottom} className="!bottom-0 !translate-y-1/2" />
    </div>
  )
})

ClosePositionsNode.displayName = 'ClosePositionsNode'
