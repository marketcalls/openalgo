/**
 * Multi Quotes Node
 * Fetch quotes for multiple symbols at once
 */

import { Handle, Position } from '@xyflow/react'
import { BarChart3 } from 'lucide-react'
import { memo } from 'react'
import { cn } from '@/lib/utils'

interface MultiQuotesNodeData {
  symbols?: string
  exchange?: string
  outputVariable?: string
}

interface MultiQuotesNodeProps {
  data: MultiQuotesNodeData
  selected?: boolean
}

export const MultiQuotesNode = memo(({ data, selected }: MultiQuotesNodeProps) => {
  const symbolList = (data.symbols || '').split(',').filter((s) => s.trim())

  return (
    <div className={cn('workflow-node node-data', selected && 'selected')}>
      <Handle type="target" position={Position.Top} className="!top-0 !-translate-y-1/2" />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <BarChart3 className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">Multi Quotes</div>
            <div className="text-xs text-text-2">{data.exchange || 'NSE'}</div>
          </div>
        </div>
        <div className="space-y-1">
          <div>
            <span className="text-xs text-text-2">Symbols: </span>
            <span className="mono-data text-xs font-medium">
              {symbolList.length > 0 ? symbolList.length : 0}
            </span>
          </div>
          {symbolList.length > 0 && (
            <div>
              <span className="mono-data text-xs text-text-2 truncate block">
                {symbolList.slice(0, 3).join(', ')}
                {symbolList.length > 3 && '...'}
              </span>
            </div>
          )}
          {data.outputVariable && (
            <div className="rounded border border-line bg-surface px-1.5 py-0.5">
              <span className="text-xs text-text-2">Output: </span>
              <span className="mono-data text-xs font-medium text-foreground">
                {data.outputVariable}
              </span>
            </div>
          )}
        </div>
      </div>
      <Handle type="source" position={Position.Bottom} className="!bottom-0 !translate-y-1/2" />
    </div>
  )
})

MultiQuotesNode.displayName = 'MultiQuotesNode'
