/**
 * Group Node
 * Container for grouping related nodes together
 */

import { Handle, NodeResizer, Position } from '@xyflow/react'
import { Layers } from 'lucide-react'
import { memo } from 'react'
import { cn } from '@/lib/utils'

interface GroupNodeData {
  label?: string
  color?: string
}

interface GroupNodeProps {
  data: GroupNodeData
  selected?: boolean
}

// The trader's own group colours, drawn in the series tones so they never read as buy,
// sell, profit or loss.
const colorClasses: Record<string, string> = {
  blue: 'border-series-cyan/50 bg-series-cyan/5',
  green: 'border-series-lime/50 bg-series-lime/5',
  red: 'border-series-pink/50 bg-series-pink/5',
  purple: 'border-series-violet/50 bg-series-violet/5',
  orange: 'border-series-amber/50 bg-series-amber/5',
  default: 'border-line-strong bg-raised/40',
}

export const GroupNode = memo(({ data, selected }: GroupNodeProps) => {
  const colorClass = colorClasses[data.color || 'default'] || colorClasses.default

  return (
    <div
      className={cn(
        'min-h-[150px] min-w-[200px] rounded-md border-2 border-dashed',
        colorClass,
        selected && 'outline-brand outline-2 outline-offset-2'
      )}
    >
      <NodeResizer
        minWidth={200}
        minHeight={150}
        isVisible={selected}
        lineClassName="!border-brand"
        handleClassName="!h-2 !w-2 !rounded-full !border-2 !border-brand !bg-surface"
      />
      <Handle type="target" position={Position.Top} className="!top-0 !-translate-y-1/2" />
      <div className="absolute -top-3 left-3 flex items-center gap-1.5 rounded-sm bg-surface px-2 py-0.5">
        <Layers className="h-3 w-3 text-text-2" />
        <span className="text-xs font-medium">{data.label || 'Group'}</span>
      </div>
      <Handle type="source" position={Position.Bottom} className="!bottom-0 !translate-y-1/2" />
    </div>
  )
})

GroupNode.displayName = 'GroupNode'
