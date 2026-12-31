/**
 * Price Condition Node
 * Check price conditions for branching logic
 */

import { Handle, Position } from '@xyflow/react'
import { TrendingUp } from 'lucide-react'
import { memo } from 'react'
import { cn } from '@/lib/utils'
import type { PriceConditionNodeData } from '@/types/flow'

interface PriceConditionNodeProps {
  data: PriceConditionNodeData
  selected?: boolean
}

const operatorLabels: Record<string, string> = {
  '>': '>',
  '<': '<',
  '==': '=',
  '>=': '>=',
  '<=': '<=',
  '!=': '!=',
}

const fieldLabels: Record<string, string> = {
  ltp: 'LTP',
  open: 'Open',
  high: 'High',
  low: 'Low',
  prev_close: 'Prev Close',
  change_percent: 'Change %',
}

export const PriceConditionNode = memo(({ data, selected }: PriceConditionNodeProps) => {
  return (
    <div className={cn('workflow-node node-condition', selected && 'selected')}>
      <Handle type="target" position={Position.Top} className="!top-0 !-translate-y-1/2" />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <TrendingUp className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">Price</div>
            <div className="text-xs text-text-2">Condition</div>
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
              {fieldLabels[data.field] || 'LTP'} {operatorLabels[data.operator] || '>'}{' '}
              {data.value || 0}
            </span>
          </div>
        </div>
        {/* Handle labels */}
        <div className="mt-2 flex justify-between px-1 text-xs">
          <span className="text-text-2">True</span>
          <span className="text-text-2">False</span>
        </div>
      </div>
      {/* True output (left) - Condition met */}
      <Handle
        type="source"
        position={Position.Bottom}
        id="true"
        className="!bottom-0 !translate-y-1/2"
        style={{ left: '25%' }}
      />
      {/* False output (right) - Condition not met */}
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

PriceConditionNode.displayName = 'PriceConditionNode'
