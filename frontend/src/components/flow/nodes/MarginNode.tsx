import { Handle, Position } from '@xyflow/react'
import { Calculator } from 'lucide-react'
import { memo } from 'react'
import { parseLegs } from '@/lib/flow/marginPositions'
import { cn } from '@/lib/utils'

interface MarginNodeData {
  label?: string
  // The editor stores the basket as a raw JSON string under positionsJson; the
  // `positions` array this used to declare was never written by anything, so
  // the node badge read "Positions: 0" for every margin node.
  positionsJson?: string
  outputVariable?: string
}

interface MarginNodeProps {
  data: MarginNodeData
  selected?: boolean
}

export const MarginNode = memo(({ data, selected }: MarginNodeProps) => {
  const { legs } = parseLegs(data.positionsJson ?? '')
  const positionCount = legs.length

  return (
    <div className={cn('workflow-node', selected && 'selected')}>
      <Handle type="target" position={Position.Top} />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <Calculator className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">Margin Calc</div>
            <div className="text-xs text-text-2">Risk Check</div>
          </div>
        </div>
        <div className="mt-1 space-y-0.5 text-xs">
          <div className="flex items-center justify-between">
            <span className="text-text-2">Positions:</span>
            <span className="mono-data font-medium">{positionCount}</span>
          </div>
          {data.outputVariable && (
            <div className="flex items-center justify-between">
              <span className="text-text-2">Output:</span>
              <span className="mono-data text-text-2">{`{{${data.outputVariable}}}`}</span>
            </div>
          )}
        </div>
      </div>
      <Handle type="source" position={Position.Bottom} />
    </div>
  )
})

MarginNode.displayName = 'MarginNode'
