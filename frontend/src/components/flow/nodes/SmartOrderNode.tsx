/**
 * Smart Order Node
 * Position-aware order placement
 */

import { Handle, Position } from '@xyflow/react'
import { Zap } from 'lucide-react'
import { memo } from 'react'
import { defaultProductForExchange } from '@/lib/flow/constants'
import { cn } from '@/lib/utils'
import type { SmartOrderNodeData } from '@/types/flow'

interface SmartOrderNodeProps {
  data: SmartOrderNodeData
  selected?: boolean
}

export const SmartOrderNode = memo(({ data, selected }: SmartOrderNodeProps) => {
  return (
    <div className={cn('workflow-node node-action', selected && 'selected')}>
      <Handle type="target" position={Position.Top} className="!top-0 !-translate-y-1/2" />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <Zap className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">Smart Order</div>
            <div className="text-xs text-text-2">{data.exchange || 'NSE'}</div>
          </div>
        </div>
        <div className="space-y-1">
          <div className="flex items-center justify-between gap-3">
            <span className="text-xs text-text-2">Symbol</span>
            <span className="mono-data text-xs font-medium">{data.symbol || '--'}</span>
          </div>
          <div className="flex items-center justify-between">
            <span
              className={cn(
                'rounded-sm px-1.5 py-px font-mono text-xs font-medium',
                data.action === 'BUY' ? 'bg-buy-soft text-buy' : 'bg-sell-soft text-sell'
              )}
            >
              {data.action || 'BUY'}
            </span>
            <div className="flex items-center gap-1 text-xs">
              <span className="text-text-2">Qty:</span>
              <span className="mono-data font-medium">{data.quantity || 0}</span>
            </div>
          </div>
          <div className="flex items-center justify-between gap-3">
            <span className="text-xs text-text-2">Target Pos</span>
            <span className="mono-data text-xs font-medium">{data.positionSize ?? 0}</span>
          </div>
          <div className="flex items-center justify-between text-xs text-text-2">
            <span>{data.priceType || 'MARKET'}</span>
            <span>{data.product || defaultProductForExchange(data.exchange)}</span>
          </div>
        </div>
      </div>
      <Handle type="source" position={Position.Bottom} className="!bottom-0 !translate-y-1/2" />
    </div>
  )
})

SmartOrderNode.displayName = 'SmartOrderNode'
