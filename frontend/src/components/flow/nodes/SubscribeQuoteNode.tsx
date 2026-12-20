import { Handle, Position } from '@xyflow/react'
import { RadioTower } from 'lucide-react'
import { memo } from 'react'
import { cn } from '@/lib/utils'
import type { SubscribeQuoteNodeData } from '@/types/flow'

interface SubscribeQuoteNodeProps {
  data: SubscribeQuoteNodeData
  selected?: boolean
}

export const SubscribeQuoteNode = memo(({ data, selected }: SubscribeQuoteNodeProps) => {
  return (
    <div className={cn('workflow-node', selected && 'selected')}>
      <Handle type="target" position={Position.Top} />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <RadioTower className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">Subscribe Quote</div>
            <div className="text-xs text-text-2">Real-time OHLC</div>
          </div>
        </div>
        {data.symbol && (
          <div className="mt-1 space-y-0.5 text-xs">
            <div className="flex items-center justify-between">
              <span className="text-text-2">Symbol:</span>
              <span className="mono-data font-medium">{data.symbol}</span>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-text-2">Exchange:</span>
              <span className="mono-data">{data.exchange || 'NSE'}</span>
            </div>
            {data.outputVariable && (
              <div className="flex items-center justify-between">
                <span className="text-text-2">Output:</span>
                <span className="mono-data text-text-2">{`{{${data.outputVariable}}}`}</span>
              </div>
            )}
          </div>
        )}
      </div>
      <Handle type="source" position={Position.Bottom} />
    </div>
  )
})

SubscribeQuoteNode.displayName = 'SubscribeQuoteNode'
