/**
 * Log Node
 * Log messages for debugging workflows
 * Supports variable interpolation with {{variableName}}
 */

import { Handle, Position } from '@xyflow/react'
import { FileText } from 'lucide-react'
import { memo } from 'react'
import { cn } from '@/lib/utils'
import type { LogNodeData } from '@/types/flow'

interface LogNodeProps {
  data: LogNodeData
  selected?: boolean
}

const levelColors: Record<string, string> = {
  info: 'text-text-2',
  warn: 'text-warning',
  error: 'text-loss',
}

const levelLabels: Record<string, string> = {
  info: 'INFO',
  warn: 'WARN',
  error: 'ERROR',
}

export const LogNode = memo(({ data, selected }: LogNodeProps) => {
  const truncatedMessage = (data.message || 'Log message').slice(0, 30)
  const hasMore = (data.message || '').length > 30

  return (
    <div className={cn('workflow-node node-utility', selected && 'selected')}>
      <Handle type="target" position={Position.Top} className="!top-0 !-translate-y-1/2" />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <FileText className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">Log</div>
            <div className={cn('text-xs', levelColors[data.level] || 'text-text-2')}>
              {levelLabels[data.level] || 'INFO'}
            </div>
          </div>
        </div>
        <div>
          <span className="text-xs text-text-2">
            {truncatedMessage}
            {hasMore && '...'}
          </span>
        </div>
      </div>
      <Handle type="source" position={Position.Bottom} className="!bottom-0 !translate-y-1/2" />
    </div>
  )
})

LogNode.displayName = 'LogNode'
