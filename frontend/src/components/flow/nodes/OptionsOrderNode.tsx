/**
 * Options Order Node
 * Place ATM/ITM/OTM options orders
 */

import { Handle, Position } from '@xyflow/react'
import { TrendingUp } from 'lucide-react'
import { memo } from 'react'
import { OPTION_NODE_PRODUCT } from '@/lib/flow/constants'
import { cn } from '@/lib/utils'
import type { OptionsOrderNodeData } from '@/types/flow'

interface OptionsOrderNodeProps {
  data: OptionsOrderNodeData
  selected?: boolean
}

const expiryLabels: Record<string, string> = {
  current_week: 'This Week',
  next_week: 'Next Week',
  current_month: 'This Month',
  next_month: 'Next Month',
}

export const OptionsOrderNode = memo(({ data, selected }: OptionsOrderNodeProps) => {
  const nodeData = data as unknown as Record<string, unknown>
  const expiryType = (nodeData.expiryType as string) || 'current_week'

  return (
    <div className={cn('workflow-node node-action', selected && 'selected')}>
      <Handle type="target" position={Position.Top} className="!top-0 !-translate-y-1/2" />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <TrendingUp className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">Options</div>
            <div className="text-xs text-text-2">{data.underlying || 'NIFTY'}</div>
          </div>
        </div>
        <div className="space-y-1">
          <div className="flex items-center justify-between gap-3">
            <span className="text-xs text-text-2">Strike</span>
            <span className="mono-data text-xs font-medium">
              {data.offset || 'ATM'} {data.optionType || 'CE'}
            </span>
          </div>
          <div className="flex items-center justify-between gap-3">
            <span className="text-xs text-text-2">Expiry</span>
            <span className="text-xs font-medium">{expiryLabels[expiryType] || 'This Week'}</span>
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
          <div className="flex items-center justify-between text-xs text-text-2">
            <span>{data.product || OPTION_NODE_PRODUCT}</span>
            <span>{data.priceType || 'MARKET'}</span>
          </div>
          {data.ltp !== undefined && (
            <div className="mt-0.5 flex items-center justify-between rounded border border-line bg-surface px-1.5 py-0.5">
              <span className="text-xs text-text-2">LTP</span>
              <span className="mono-data text-xs font-semibold text-foreground">
                {data.ltp.toFixed(2)}
              </span>
            </div>
          )}
        </div>
      </div>
      <Handle type="source" position={Position.Bottom} className="!bottom-0 !translate-y-1/2" />
    </div>
  )
})

OptionsOrderNode.displayName = 'OptionsOrderNode'
