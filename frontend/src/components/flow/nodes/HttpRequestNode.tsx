/**
 * HTTP Request Node
 * Make external API calls with configurable method, headers, and body
 */

import { Handle, Position } from '@xyflow/react'
import { Globe } from 'lucide-react'
import { memo } from 'react'
import { cn } from '@/lib/utils'

interface HttpRequestNodeProps {
  data: {
    label?: string
    method?: string
    url?: string
    outputVariable?: string
  }
  selected?: boolean
}

export const HttpRequestNode = memo(({ data, selected }: HttpRequestNodeProps) => {
  const method = data.method || 'GET'
  const url = data.url || ''
  const displayUrl = url.length > 20 ? `${url.substring(0, 20)}...` : url

  return (
    <div className={cn('workflow-node', selected && 'selected')}>
      <Handle type="target" position={Position.Top} className="!top-0 !-translate-y-1/2" />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <Globe className="h-3 w-3" />
          </div>
          <div>
            <div className="text-sm leading-5 font-medium">HTTP Request</div>
            <div className="text-xs text-text-2">API Call</div>
          </div>
        </div>
        <div className="space-y-1">
          <div className="flex items-center gap-1.5">
            <span className="text-foreground font-mono text-xs font-medium">{method}</span>
            {displayUrl && <span className="truncate text-xs text-text-2">{displayUrl}</span>}
          </div>
          {data.outputVariable && (
            <div>
              <span className="text-xs text-text-2">{`{{${data.outputVariable}}}`}</span>
            </div>
          )}
        </div>
      </div>
      <Handle type="source" position={Position.Bottom} className="!bottom-0 !translate-y-1/2" />
    </div>
  )
})

HttpRequestNode.displayName = 'HttpRequestNode'
