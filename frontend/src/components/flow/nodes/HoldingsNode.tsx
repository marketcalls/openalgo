import { Handle, Position } from '@xyflow/react'
import { Briefcase } from 'lucide-react'
import { memo } from 'react'
import { cn } from '@/lib/utils'

interface HoldingsNodeData {
  label?: string
  outputVariable?: string
}

interface HoldingsNodeProps {
  data: HoldingsNodeData
  selected?: boolean
}

export const HoldingsNode = memo(({ data, selected }: HoldingsNodeProps) => {
  return (
    <div className={cn('workflow-node', selected && 'selected')}>
      <Handle type="target" position={Position.Top} />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <Briefcase className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">Holdings</div>
            <div className="text-xs text-text-2">Portfolio</div>
          </div>
        </div>
        {data.outputVariable && (
          <div className="mt-1 text-xs">
            <div className="flex items-center justify-between">
              <span className="text-text-2">Output:</span>
              <span className="mono-data text-text-2">{`{{${data.outputVariable}}}`}</span>
            </div>
          </div>
        )}
      </div>
      <Handle type="source" position={Position.Bottom} />
    </div>
  )
})

HoldingsNode.displayName = 'HoldingsNode'
