/**
 * Math Expression Node
 * Evaluates mathematical expressions with variable interpolation
 * Supports: +, -, *, /, %, ^, parentheses, and {{variables}}
 */

import { Handle, Position } from '@xyflow/react'
import { Sigma } from 'lucide-react'
import { memo } from 'react'
import { cn } from '@/lib/utils'

interface MathExpressionNodeProps {
  data: {
    label?: string
    expression?: string
    outputVariable?: string
  }
  selected?: boolean
}

export const MathExpressionNode = memo(({ data, selected }: MathExpressionNodeProps) => {
  const expression = data.expression || ''
  const outputVar = data.outputVariable || 'result'

  // Truncate expression for display
  const displayExpr = expression.length > 25 ? `${expression.substring(0, 22)}...` : expression

  return (
    <div className={cn('workflow-node', selected && 'selected')}>
      <Handle type="target" position={Position.Top} />
      <div className="p-3">
        <div className="mb-2 flex items-center gap-2">
          <div className="node-icon flex h-5 w-5 items-center justify-center rounded">
            <Sigma className="h-3 w-3" />
          </div>
          <span className="text-sm leading-5 font-medium">Math</span>
        </div>

        {expression ? (
          <div className="space-y-1">
            <div className="rounded-sm bg-pressed px-2 py-1">
              <code className="text-xs text-foreground font-mono">{displayExpr}</code>
            </div>
            <div className="text-xs text-text-2 text-center">{outputVar} = ...</div>
          </div>
        ) : (
          <div className="rounded-sm bg-pressed px-2 py-1 text-center">
            <span className="text-xs text-text-2">Configure expression</span>
          </div>
        )}
      </div>
      <Handle type="source" position={Position.Bottom} />
    </div>
  )
})

MathExpressionNode.displayName = 'MathExpressionNode'
