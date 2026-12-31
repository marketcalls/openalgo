/**
 * Options Multi-Order Node
 * Multi-leg options strategies (Iron Condor, Straddle, etc.)
 */

import { Handle, Position } from '@xyflow/react'
import { Layers } from 'lucide-react'
import { memo } from 'react'
import { OPTION_NODE_PRODUCT } from '@/lib/flow/constants'
import { cn } from '@/lib/utils'
import type { OptionsMultiOrderNodeData } from '@/types/flow'
import { NodeBadge } from './BaseNode'

interface OptionsMultiOrderNodeProps {
  data: OptionsMultiOrderNodeData
  selected?: boolean
}

const strategyLabels: Record<string, string> = {
  iron_condor: 'Iron Condor',
  straddle: 'Straddle',
  strangle: 'Strangle',
  bull_call_spread: 'Bull Call',
  bear_put_spread: 'Bear Put',
  custom: 'Custom',
}

const expiryLabels: Record<string, string> = {
  current_week: 'This Week',
  next_week: 'Next Week',
  current_month: 'This Month',
  next_month: 'Next Month',
}

// Get strategy leg count
const getStrategyLegCount = (strategy: string): number => {
  switch (strategy) {
    case 'straddle':
    case 'strangle':
    case 'bull_call_spread':
    case 'bear_put_spread':
      return 2
    case 'iron_condor':
      return 4
    default:
      return 0
  }
}

export const OptionsMultiOrderNode = memo(({ data, selected }: OptionsMultiOrderNodeProps) => {
  const legCount = data.legs?.length || getStrategyLegCount(data.strategy)
  const nodeData = data as unknown as Record<string, unknown>

  return (
    <div className={cn('workflow-node node-action', selected && 'selected')}>
      <Handle type="target" position={Position.Top} className="!top-0 !-translate-y-1/2" />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <Layers className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">Multi-Leg</div>
            <div className="text-xs text-text-2">{data.underlying || 'NIFTY'}</div>
          </div>
        </div>
        <div className="space-y-1">
          <div className="flex items-center justify-between gap-3">
            <span className="text-xs text-text-2">Strategy</span>
            <span className="text-xs font-medium">
              {strategyLabels[data.strategy] || data.strategy}
            </span>
          </div>
          <div className="flex items-center justify-between gap-3">
            <span className="text-xs text-text-2">Legs</span>
            <span className="mono-data text-xs font-medium">{legCount}</span>
          </div>
          <div className="flex items-center justify-between gap-3">
            <span className="text-xs text-text-2">Expiry</span>
            <span className="text-xs font-medium">
              {expiryLabels[(nodeData.expiryType as string) || ''] || 'This Week'}
            </span>
          </div>
          {/* An order node shows its side as a tag; the product sits beside it, neutral. */}
          <div className="flex items-center gap-1 pt-0.5">
            <NodeBadge variant={(nodeData.action as string) === 'BUY' ? 'buy' : 'sell'}>
              {(nodeData.action as string) || 'SELL'}
            </NodeBadge>
            <NodeBadge variant="default">{data.product || OPTION_NODE_PRODUCT}</NodeBadge>
          </div>
        </div>
      </div>
      <Handle type="source" position={Position.Bottom} className="!bottom-0 !translate-y-1/2" />
    </div>
  )
})

OptionsMultiOrderNode.displayName = 'OptionsMultiOrderNode'
