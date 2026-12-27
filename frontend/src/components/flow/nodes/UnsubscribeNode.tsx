import { Handle, Position } from '@xyflow/react'
import { WifiOff } from 'lucide-react'
import { memo } from 'react'
import { cn } from '@/lib/utils'

interface UnsubscribeNodeData {
  label?: string
  symbol?: string
  exchange?: string
  streamType?: 'ltp' | 'quote' | 'depth' | 'all'
}

interface UnsubscribeNodeProps {
  data: UnsubscribeNodeData
  selected?: boolean
}

export const UnsubscribeNode = memo(({ data, selected }: UnsubscribeNodeProps) => {
  const streamLabels = {
    ltp: 'LTP',
    quote: 'Quote',
    depth: 'Depth',
    all: 'All Streams',
  }

  return (
    <div className={cn('workflow-node', selected && 'selected')}>
      <Handle type="target" position={Position.Top} />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <WifiOff className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">Unsubscribe</div>
            <div className="text-xs text-text-2">Stop Stream</div>
          </div>
        </div>
        <div className="mt-1 space-y-0.5 text-xs">
          {data.symbol && (
            <div className="flex items-center justify-between">
              <span className="text-text-2">Symbol:</span>
              <span className="mono-data font-medium">{data.symbol}</span>
            </div>
          )}
          <div className="flex items-center justify-between">
            <span className="text-text-2">Type:</span>
            <span className="mono-data text-text-2">{streamLabels[data.streamType || 'all']}</span>
          </div>
        </div>
      </div>
      <Handle type="source" position={Position.Bottom} />
    </div>
  )
})

UnsubscribeNode.displayName = 'UnsubscribeNode'
